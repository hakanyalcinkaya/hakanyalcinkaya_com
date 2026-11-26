from datetime import date, datetime, time, timedelta
from io import StringIO

from django.contrib.auth import get_user_model
from django.core import mail
from django.core.management import call_command
from django.test import TestCase
from django.utils import timezone

from account.models import PageView
from core.models import Status
from course.models import Category, Course, Lesson, Section
from learning import weekly_report
from learning.models import Enrollment, LessonProgress, LessonView
from mailing.emails import render_email
from mailing.models import EmailBatch, EmailLog

# Rapor pazartesisi; kitle aralığı önceki 7 gün: 16 Kasım 00:00 - 23 Kasım 00:00 (yerel saat).
MONDAY = date(2026, 11, 23)


def local(day, hour=12):
    return timezone.make_aware(datetime.combine(day, time(hour)))


class ReportData:
    """Kurs, ders ve öğrenci kuran yardımcılar."""

    def make_course(self, title="Django", lessons=3):
        category = Category.objects.get_or_create(name="Back-End")[0]
        course = Course.objects.create(title=title, short_title=title, status=Status.PUBLISHED, price=100, category=category)
        section = Section.objects.create(course=course, title="Giriş", status=Status.PUBLISHED)
        for number in range(lessons):
            Lesson.objects.create(section=section, title=f"{title} ders {number + 1}", status=Status.PUBLISHED, sort_order=number)
        return course

    def lessons(self, course):
        return list(course.published_lessons().order_by("sort_order"))

    def make_student(self, email="ayse@example.com", **fields):
        return get_user_model().objects.create_user(email=email, password="x", first_name="Ayşe", **fields)

    def enroll(self, user, course, last_watched_at=None, last_lesson=None):
        return Enrollment.objects.create(user=user, course=course, last_watched_at=last_watched_at, last_lesson=last_lesson)

    def visit(self, user, when):
        view = PageView.objects.create(user=user, path="/my-courses/")
        PageView.objects.filter(pk=view.pk).update(created_at=when)

    def watch(self, user, lesson, day, completed=False):
        LessonView.objects.create(user=user, lesson=lesson, day=day, watched_seconds=60, max_position=60)
        if completed:
            progress = LessonProgress.set_completed(user, lesson, True)
            LessonProgress.objects.filter(pk=progress.pk).update(completed_at=local(day))

    def active_student(self, course, email="ayse@example.com", **fields):
        """Son 7 günde gelmiş, bir ders izlemiş, kursu bitmemiş öğrenci."""
        user = self.make_student(email, **fields)
        lesson = self.lessons(course)[0]
        self.enroll(user, course, last_watched_at=local(MONDAY - timedelta(days=3)), last_lesson=lesson)
        self.watch(user, lesson, MONDAY - timedelta(days=3))
        self.visit(user, local(MONDAY - timedelta(days=3)))
        return user


class AudienceTests(ReportData, TestCase):
    def setUp(self):
        self.course = self.make_course()

    def test_active_student_with_unfinished_course_gets_the_report(self):
        user = self.active_student(self.course)

        self.assertEqual(list(weekly_report.recipients(MONDAY)), [user])

    def test_visit_window_is_the_seven_days_before_monday(self):
        first_day = self.make_student("ilk@example.com")
        too_early = self.make_student("erken@example.com")
        on_monday = self.make_student("pazartesi@example.com")
        for user, when in (
            (first_day, local(MONDAY - timedelta(days=7), hour=0)),
            (too_early, local(MONDAY - timedelta(days=8), hour=23)),
            (on_monday, local(MONDAY, hour=0)),
        ):
            self.enroll(user, self.course)
            self.watch(user, self.lessons(self.course)[0], MONDAY - timedelta(days=30))
            self.visit(user, when)

        self.assertEqual(list(weekly_report.recipients(MONDAY)), [first_day])

    def test_login_or_opening_a_lesson_counts_as_a_visit(self):
        logged_in = self.make_student("giris@example.com", last_login=local(MONDAY - timedelta(days=2)))
        opened = self.make_student("ders@example.com")
        lesson = self.lessons(self.course)[0]
        for user in (logged_in, opened):
            self.enroll(user, self.course)
        self.watch(logged_in, lesson, MONDAY - timedelta(days=40))
        self.watch(opened, lesson, MONDAY - timedelta(days=1))

        self.assertCountEqual(weekly_report.recipients(MONDAY), [logged_in, opened])

    def test_only_opening_a_lesson_page_is_not_watching(self):
        user = self.make_student()
        self.enroll(user, self.course)
        LessonView.objects.create(user=user, lesson=self.lessons(self.course)[0], day=MONDAY - timedelta(days=2))

        self.assertEqual(list(weekly_report.recipients(MONDAY)), [])

    def test_watching_a_preview_of_a_course_without_enrollment_does_not_count(self):
        other = self.make_course("React")
        user = self.make_student()
        self.enroll(user, self.course)
        self.watch(user, self.lessons(other)[0], MONDAY - timedelta(days=2))
        self.visit(user, local(MONDAY - timedelta(days=2)))

        self.assertEqual(list(weekly_report.recipients(MONDAY)), [])

    def test_student_who_finished_every_course_is_left_out(self):
        user = self.active_student(self.course)
        for lesson in self.lessons(self.course):
            self.watch(user, lesson, MONDAY - timedelta(days=4), completed=True)

        self.assertEqual(list(weekly_report.recipients(MONDAY)), [])

    def test_new_lesson_makes_a_finished_course_unfinished(self):
        user = self.active_student(self.course)
        for lesson in self.lessons(self.course):
            self.watch(user, lesson, MONDAY - timedelta(days=4), completed=True)
        Lesson.objects.create(section=self.course.sections.get(), title="Yeni ders", status=Status.PUBLISHED, sort_order=9)

        self.assertEqual(list(weekly_report.recipients(MONDAY)), [user])

    def test_course_without_published_lessons_is_not_unfinished(self):
        empty = self.make_course("Taslak", lessons=0)
        user = self.active_student(self.course)
        for lesson in self.lessons(self.course):
            self.watch(user, lesson, MONDAY - timedelta(days=4), completed=True)
        self.enroll(user, empty)

        self.assertEqual(list(weekly_report.recipients(MONDAY)), [])

    def test_staff_inactive_and_turned_off_students_are_left_out(self):
        self.active_student(self.course, "personel@example.com", is_staff=True)
        self.active_student(self.course, "pasif@example.com", is_active=False)
        self.active_student(self.course, "kapali@example.com", weekly_progress_email=False)

        self.assertEqual(list(weekly_report.recipients(MONDAY)), [])

    def test_student_who_got_this_weeks_report_is_left_out(self):
        user = self.active_student(self.course)
        self.sent(user, local(MONDAY, hour=10), batch=EmailBatch.objects.create(template=weekly_report.TEMPLATE, subject="x", planned=1))
        self.visit(user, local(MONDAY + timedelta(days=2)))

        self.assertEqual(list(weekly_report.recipients(MONDAY)), [])
        self.assertEqual(list(weekly_report.recipients(MONDAY + timedelta(days=7))), [user])

    def test_test_send_does_not_count_as_this_weeks_report(self):
        user = self.active_student(self.course)
        self.sent(user, local(MONDAY, hour=9))

        self.assertEqual(list(weekly_report.recipients(MONDAY)), [user])

    def sent(self, user, when, batch=None):
        log = EmailLog.objects.create(batch=batch, template=weekly_report.TEMPLATE, to_email=user.email, delivered_to=user.email, user=user)
        EmailLog.objects.filter(pk=log.pk).update(created_at=when)


class ReportContentTests(ReportData, TestCase):
    def setUp(self):
        self.django = self.make_course("Django", lessons=4)
        self.user = self.active_student(self.django)

    def test_most_recently_watched_course_is_featured_with_its_progress(self):
        react = self.make_course("React")
        self.enroll(self.user, react, last_watched_at=local(MONDAY - timedelta(days=1)), last_lesson=self.lessons(react)[1])
        self.watch(self.user, self.lessons(react)[0], MONDAY - timedelta(days=20), completed=True)

        context = weekly_report.report_context(self.user, MONDAY)

        self.assertEqual(context["course_title"], "React")
        self.assertEqual(context["lesson_title"], "React ders 2")
        self.assertTrue(context["lesson_url"].endswith(self.lessons(react)[1].get_absolute_url()))
        self.assertEqual((context["completed_total"], context["lesson_total"], context["progress_percent"]), (1, 3, 33))
        self.assertTrue(context["is_started"])
        self.assertEqual(context["greeting_name"], "Ayşe")

    def test_lessons_completed_in_the_week_are_counted(self):
        lessons = self.lessons(self.django)
        self.watch(self.user, lessons[0], MONDAY - timedelta(days=9), completed=True)
        self.watch(self.user, lessons[1], MONDAY - timedelta(days=6), completed=True)
        self.watch(self.user, lessons[2], MONDAY - timedelta(days=1), completed=True)

        context = weekly_report.report_context(self.user, MONDAY)

        self.assertEqual(context["completed_this_week"], 2)
        self.assertEqual(context["completed_total"], 3)

    def test_other_courses_follow_last_watch_then_newest_enrollment_at_most_three(self):
        titles = ["Python", "React", "Vue", "Go"]
        courses = [self.make_course(title) for title in titles]
        self.enroll(self.user, courses[0], last_watched_at=local(MONDAY - timedelta(days=10)))
        for course in courses[1:]:
            enrollment = self.enroll(self.user, course)
            Enrollment.objects.filter(pk=enrollment.pk).update(created_at=local(MONDAY - timedelta(days=60 - titles.index(course.title))))
        finished = self.make_course("Bitti", lessons=1)
        self.enroll(self.user, finished, last_watched_at=local(MONDAY - timedelta(days=2)))
        self.watch(self.user, self.lessons(finished)[0], MONDAY - timedelta(days=2), completed=True)

        context = weekly_report.report_context(self.user, MONDAY)

        self.assertEqual(context["course_title"], "Django")
        self.assertEqual([course["title"] for course in context["other_courses"]], ["Python", "Go", "Vue"])
        self.assertEqual(context["other_courses"][1]["progress"], 0)

    def test_course_never_started_is_featured_with_its_first_lesson(self):
        user = self.make_student("mehmet@example.com")
        python = self.make_course("Python", lessons=1)
        self.enroll(user, python, last_watched_at=local(MONDAY - timedelta(days=3)))
        self.watch(user, self.lessons(python)[0], MONDAY - timedelta(days=3), completed=True)
        self.enroll(user, self.django)

        context = weekly_report.report_context(user, MONDAY)

        self.assertEqual(context["course_title"], "Django")
        self.assertFalse(context["is_started"])
        self.assertEqual(context["lesson_title"], "Django ders 1")
        self.assertEqual(context["other_courses"], [])

    def test_student_without_unfinished_course_has_no_report(self):
        for lesson in self.lessons(self.django):
            self.watch(self.user, lesson, MONDAY - timedelta(days=2), completed=True)

        self.assertIsNone(weekly_report.report_context(self.user, MONDAY))

    def test_subject_names_the_course_and_its_progress(self):
        started = weekly_report.report_context(self.user, MONDAY)
        never = self.make_student("mehmet@example.com")
        self.enroll(never, self.make_course("Python"))

        self.assertEqual(render_email(weekly_report.TEMPLATE, started)[0], "Bu haftaki ilerlemen: Django %0")
        subject, text, html = render_email(weekly_report.TEMPLATE, weekly_report.report_context(never, MONDAY))
        self.assertEqual(subject, "Python seni bekliyor")
        self.assertIn("Kursa başla", text)
        self.assertIn("Python ders 1", html)


class SendCommandTests(ReportData, TestCase):
    def setUp(self):
        self.course = self.make_course()
        self.user = self.active_student(self.course)

    def run_command(self, *args):
        out = StringIO()
        call_command("send_continue_emails", "--date", MONDAY.isoformat(), *args, stdout=out)
        return out.getvalue()

    def test_sends_the_weekly_batch_with_one_click_turn_off(self):
        self.run_command()

        self.assertEqual([message.to for message in mail.outbox], [[self.user.email]])
        log = EmailLog.objects.get(template=weekly_report.TEMPLATE)
        self.assertIsNotNone(log.batch)
        self.assertEqual(log.user, self.user)
        header = mail.outbox[0].extra_headers["List-Unsubscribe"]
        self.assertIn(self.user.get_weekly_report_url(), header)
        self.assertIn(f"e={log.token}", header)
        self.assertEqual(mail.outbox[0].extra_headers["List-Unsubscribe-Post"], "List-Unsubscribe=One-Click")

    def test_second_run_in_the_same_week_sends_nothing(self):
        self.run_command()
        self.run_command()

        self.assertEqual(len(mail.outbox), 1)

    def test_dry_run_lists_recipients_without_sending(self):
        out = self.run_command("--dry-run")

        self.assertIn(self.user.email, out)
        self.assertIn("Bu haftaki ilerlemen: Django", out)
        self.assertEqual(len(mail.outbox), 0)
        self.assertFalse(EmailLog.objects.exists())

    def test_test_send_goes_only_to_testers_with_their_own_data(self):
        tester = self.make_student("test@example.com", email_tester=True)
        self.enroll(tester, self.make_course("React"))
        self.make_student("bos@example.com", email_tester=True)

        out = self.run_command("--test")

        self.assertEqual([message.to for message in mail.outbox], [[tester.email]])
        self.assertIn("React seni bekliyor", mail.outbox[0].subject)
        self.assertIn("bos@example.com", out)
        self.assertIsNone(EmailLog.objects.get().batch)

        self.run_command()
        self.assertEqual(mail.outbox[-1].to, [self.user.email])
