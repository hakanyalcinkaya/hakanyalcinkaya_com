"""Haftalık ilerleme raporu (learning.weekly_report): bitmemiş kursu olan aktif öğrencilere. Sunucuda cron her pazartesi
Türkiye saatiyle 10:00'da çalıştırır (_server/README.md, "Haftalık ilerleme raporu"). Aynı hafta yeniden çalışırsa raporu
almış olana ikinci kez göndermez. Örnek:
    python manage.py send_continue_emails                      # bu haftanın pazartesisi (yerel saat)
    python manage.py send_continue_emails --date 2026-11-23
    python manage.py send_continue_emails --dry-run            # göndermeden alıcıları ve ilk raporu yaz
    python manage.py send_continue_emails --test               # yalnız test alıcılarına (User.email_tester), kendi verileriyle
"""

import smtplib
from datetime import date

from django.core.management.base import BaseCommand

from learning import weekly_report
from mailing.emails import render_email, send_email
from mailing.models import EmailStatus


class Command(BaseCommand):
    help = "Haftalık ilerleme raporunu bitmemiş kursu olan aktif öğrencilere gönderir."

    def add_arguments(self, parser):
        parser.add_argument("--date", type=date.fromisoformat, help="Raporun günü (YYYY-AA-GG); o haftanın pazartesisi alınır. Verilmezse bugün.")
        parser.add_argument("--dry-run", action="store_true", help="Göndermeden alıcıları ve ilk raporun düz metnini yaz.")
        parser.add_argument("--test", action="store_true", help="Yalnız test alıcılarına gönder; haftanın gönderimine sayılmaz.")

    def handle(self, date, dry_run, test, **options):
        monday = weekly_report.report_monday(date)
        if test:
            return self.send_test(monday)
        if dry_run:
            return self.dry_run(monday)
        batch = weekly_report.send_week(monday)
        if batch is None:
            self.stdout.write(f"{monday}: rapor alacak öğrenci yok.")
            return
        sent = batch.logs.filter(status=EmailStatus.SENT).count()
        self.stdout.write(self.style.SUCCESS(f"{monday}: {sent} / {batch.planned} rapor gönderildi."))

    def dry_run(self, monday):
        pairs = weekly_report.reports(monday)
        self.stdout.write(f"{monday}: {len(pairs)} alıcı")
        for user, context in pairs:
            self.stdout.write(f"- {user.email}: {context['course_title']} %{context['progress_percent']}")
        if pairs:
            subject, text, _html = render_email(weekly_report.TEMPLATE, pairs[0][1])
            self.stdout.write(f"\nKonu: {subject}\n\n{text}")

    def send_test(self, monday):
        for user in weekly_report.testers():
            context = weekly_report.report_context(user, monday)
            if context is None:
                self.stdout.write(f"- {user.email}: bitmemiş kursu yok, gönderilmedi.")
                continue
            try:
                send_email(weekly_report.TEMPLATE, user.email, context, user=user)
            except (smtplib.SMTPException, OSError) as error:
                self.stderr.write(f"- {user.email}: gönderilemedi ({error})")
                continue
            self.stdout.write(self.style.SUCCESS(f"- {user.email}: gönderildi ({context['course_title']})."))
