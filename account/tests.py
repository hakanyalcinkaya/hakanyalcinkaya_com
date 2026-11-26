from django.contrib.auth import get_user_model
from django.test import Client, TestCase

from mailing.models import EmailEventKind, EmailLog


class WeeklyReportTurnOffTests(TestCase):
    """Haftalık ilerleme raporundaki "şimdilik kapat" bağlantısı: giriş gerektirmez, rapor yalnız POST ile kapanır."""

    def setUp(self):
        self.user = get_user_model().objects.create_user(email="ayse@example.com", password="x")
        self.url = self.user.get_weekly_report_url()

    def refresh(self):
        self.user.refresh_from_db()
        return self.user.weekly_progress_email

    def test_opening_the_link_does_not_turn_the_report_off(self):
        response = self.client.get(self.url)

        self.assertContains(response, "Kapat")
        self.assertTrue(self.refresh())

    def test_button_turns_the_report_off_and_back_on(self):
        response = self.client.post(self.url, {"action": "turn_off"}, follow=True)

        self.assertContains(response, "Haftalık ilerleme raporu kapatıldı")
        self.assertContains(response, "Geri aç")
        self.assertFalse(self.refresh())

        self.client.post(self.url, {"action": "turn_on"})
        self.assertTrue(self.refresh())

    def test_tampered_link_is_not_found(self):
        response = self.client.post(self.url[:-3] + "xyz/", {"action": "turn_off"})

        self.assertEqual(response.status_code, 404)
        self.assertTrue(self.refresh())

    def test_mail_client_one_click_turns_it_off_without_csrf_and_records_the_email(self):
        log = EmailLog.objects.create(template="continue_learning", to_email=self.user.email, delivered_to=self.user.email, user=self.user)

        response = Client(enforce_csrf_checks=True).post(f"{self.url}?e={log.token}", {"List-Unsubscribe": "One-Click"})

        self.assertLess(response.status_code, 400)
        self.assertFalse(self.refresh())
        self.assertTrue(log.events.filter(kind=EmailEventKind.UNSUBSCRIBED).exists())
