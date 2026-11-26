"""Haftalık ilerleme raporu (GLOSSARY.md): her pazartesi, en az bir bitmemiş kursu olan aktif öğrenciye giden e-posta.

Kitle aralığı rapor pazartesisinden önceki 7 gündür, yerel saatle [pazartesi 00:00 - 7 gün, pazartesi 00:00). Siteye
gelmek: o aralıkta şifreyle giriş (last_login), üye sayfa ziyareti (PageView) ya da ders sayfası açma (LessonView.day);
last_login tek başına yetmez, açık oturumla gelenin girişi haftalarca eski kalabilir. Ders izleme zamandan bağımsızdır:
erişimi olan bir kursta oynatılmış ya da tamamlanmış en az bir ders. Bkz. CONTINUE_EMAIL_PLAN.md.
"""

from datetime import datetime, time, timedelta

from django.contrib.auth import get_user_model
from django.db.models import Exists, F, OuterRef, Q
from django.utils import timezone

from account.models import PageView
from learning.models import WATCH_COMPLETED, WATCH_STARTED, Enrollment, LessonProgress, LessonView
from mailing.models import EmailLog
from order.emails import absolute, recipient_context

TEMPLATE = "continue_learning"
# Öne çıkan kursun altında listelenen diğer bitmemiş kurslar en çok bu kadar.
OTHER_COURSES = 3


def week_bounds(monday):
    """Kitle aralığı (başlangıç, bitiş): rapor pazartesisinden önceki 7 gün, yerel saat."""
    end = timezone.make_aware(datetime.combine(monday, time.min))
    return end - timedelta(days=7), end


def recipients(monday):
    """Raporu alacak aktif öğrenciler (bu hafta henüz almamış olanlar)."""
    start, end = week_bounds(monday)
    user = OuterRef("pk")
    visited = (
        Q(last_login__gte=start, last_login__lt=end)
        | Exists(PageView.objects.filter(user=user, created_at__gte=start, created_at__lt=end))
        | Exists(LessonView.objects.filter(user=user, day__gte=start.date(), day__lt=end.date()))
    )
    in_own_course = Q(lesson__section__course__enrollments__user=user)
    watched = Exists(LessonView.objects.filter(WATCH_STARTED | WATCH_COMPLETED, in_own_course, user=user)) | Exists(
        LessonProgress.objects.filter(Q(position_seconds__gt=0) | Q(completed_at__isnull=False), in_own_course, user=user)
    )
    unfinished = Exists(Enrollment.objects.unfinished().filter(user=user))
    # Bu haftanın toplu gönderiminde (EmailBatch) almış olan yeniden almaz; test gönderiminin batch'i yoktur, sayılmaz.
    received = Exists(
        EmailLog.objects.filter(template=TEMPLATE, user=user, batch__isnull=False, created_at__gte=end, created_at__lt=end + timedelta(days=7))
    )
    return (
        get_user_model()
        .objects.filter(visited, watched, unfinished, ~received, is_active=True, is_staff=False, weekly_progress_email=True)
        .order_by("pk")
    )


def unfinished_courses(user):
    """Bitmemiş kurslar raporun sırasıyla: son izlenen önce, hiç izlenmemişler sonda (kendi aralarında en yeni kayıt önce)."""
    return (
        Enrollment.objects.unfinished()
        .filter(user=user)
        .select_related("course")
        .order_by(F("last_watched_at").desc(nulls_last=True), "-created_at", "pk")
    )


def report_context(user, monday):
    """Öğrencinin rapor değişkenleri (mailing.emails.EMAILS["continue_learning"]); bitmemiş kursu yoksa None."""
    enrollments = list(unfinished_courses(user)[: OTHER_COURSES + 1])
    if not enrollments:
        return None
    featured, others = enrollments[0], enrollments[1:]
    course = featured.course
    is_started = featured.last_watched_at is not None
    lesson = featured.continue_lesson() if is_started else course.published_lessons().order_by("section__sort_order", "sort_order").first()
    start, end = week_bounds(monday)
    completed_this_week = LessonProgress.objects.filter(
        user=user, lesson__in=course.published_lessons(), completed_at__gte=start, completed_at__lt=end
    ).count()
    return {
        **recipient_context(user),
        "course_title": course.title,
        "course_url": absolute(course.get_absolute_url()),
        "lesson_title": lesson.title,
        "lesson_url": absolute(lesson.get_absolute_url()),
        "is_started": is_started,
        "completed_total": featured.completed_total,
        "lesson_total": featured.lesson_total,
        "progress_percent": featured.progress,
        "completed_this_week": completed_this_week,
        "other_courses": [
            {"title": other.course.title, "url": absolute(other.course.get_absolute_url()), "progress": other.progress} for other in others
        ],
        "turn_off_url": absolute(user.get_weekly_report_url()),
    }


def report_monday(day=None):
    """Raporun pazartesisi: verilen gün (yoksa bugün, yerel saat) ya da ondan önceki ilk pazartesi."""
    day = day or timezone.localdate()
    return day - timedelta(days=day.weekday())


def reports(monday):
    """(öğrenci, bağlam) çiftleri: bu haftanın kitlesi."""
    pairs = ((user, report_context(user, monday)) for user in recipients(monday))
    return [(user, context) for user, context in pairs if context is not None]


def send_week(monday):
    """Haftanın toplu gönderimi (tek EmailBatch, alıcı başına EmailLog); kitle boşsa gönderilmez, None döner."""
    from mailing.emails import send_batch

    pairs = reports(monday)
    if not pairs:
        return None
    return send_batch(TEMPLATE, [(user.email, context) for user, context in pairs])


def testers():
    """Test gönderiminin alıcıları (User.email_tester); kitle koşullarına bakılmaz, haftanın gönderimine sayılmaz."""
    return get_user_model().objects.filter(email_tester=True, is_active=True).order_by("pk")
