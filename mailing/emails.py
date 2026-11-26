"""Şablonlu e-postalar. Her e-posta `templates/emails/<anahtar>/` altında üç dosyadır: subject.txt, body.txt, body.html.

HTML gövde `emails/base.html` düzenini, düz metin `emails/base.txt` düzenini genişletir. Değişkenler Django şablon
sözdizimiyle yazılır ({{ first_name }}, {% for item in items %} ...). Hangi e-postanın hangi değişkenleri aldığı
EMAILS listesinde yazılıdır; stüdyodaki önizleme sayfası bu listeyi gösterir.
"""

from urllib.parse import urlencode

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.mail import EmailMultiAlternatives
from django.template.loader import render_to_string

# Her e-postada bulunan değişkenler
COMMON_VARIABLES = {
    "first_name": "Alıcının adı (boş olabilir)",
    "last_name": "Alıcının soyadı (boş olabilir)",
    "full_name": "Ad soyad; ikisi de boşsa boş",
    "greeting_name": "Selamlamada kullanılan ad: ad, yoksa boş (\"Merhaba,\")",
    "email": "Alıcının e-posta adresi",
    "site_url": "Sitenin adresi",
    "library_url": "Kurslarım sayfası",
    "login_url": "Giriş sayfası",
}
ITEM_VARIABLES = {
    "items": "Satın alınan ürünler listesi; her biri: title, url, price, paid_price, discount (biçimlendirilmiş tutarlar)",
    "product_title": "İlk ürünün adı (tek ürünlü e-postalar için kısayol)",
    "product_price": "İlk ürünün liste fiyatı (ör. 99,90 €)",
    "paid_price": "İlk ürün için ödenen tutar",
    "order_number": "Sipariş no (birden fazla siparişte ilki)",
    "order_total": "Sipariş(ler)de ödenen toplam",
    "currency": "Para birimi kodu (TRY, EUR)",
    "coupon": "Kullanılan indirim kodu (varsa)",
    "purchased_at": "Satın alma tarihi",
}

COURSE_VARIABLES = {
    "course_title": "Kursun adı",
    "course_url": "Kurs sayfası",
}


def _email(label, group, description, variables, recipient="user", unsubscribe=None):
    """unsubscribe: tek tıkla çıkma bağlantısını taşıyan değişken (List-Unsubscribe başlıkları ona konur); bülten
    e-postalarında unsubscribe_url'dir."""
    if unsubscribe is None and recipient == "subscriber":
        unsubscribe = "unsubscribe_url"
    return {
        "label": label, "group": group, "description": description, "variables": variables, "recipient": recipient,
        "unsubscribe": unsubscribe,
    }


# Sitenin gönderebileceği e-postalar. "recipient": user (öğrenci), subscriber (bülten), guest (hesabı olmayan), admin (yönetici).
EMAILS = {
    # Hesap
    "welcome": _email(
        "Hoş geldin", "Hesap", "Kayıt olunca: hesabın hazır, kurslara göz at.", {**COMMON_VARIABLES, "courses_url": "Tüm kurslar"}
    ),
    "account_migrated": _email(
        "Hesabın taşındı (Podia)",
        "Hesap",
        "Podia'dan aktarılan müşteriye, kişi başına bir e-posta: hesabına tanımlanan kurslar ve şifre belirleme bağlantısı.",
        {**COMMON_VARIABLES, **ITEM_VARIABLES, "set_password_url": "Şifre belirleme bağlantısı (tek kullanımlık, süreli)"},
    ),
    "password_reset": _email(
        "Şifremi unuttum",
        "Hesap",
        "\"Şifremi unuttum\" formundan istenen şifre sıfırlama bağlantısı.",
        {**COMMON_VARIABLES, "reset_url": "Şifre sıfırlama bağlantısı (tek kullanımlık, süreli)"},
    ),
    "password_changed": _email(
        "Şifren değiştirildi", "Hesap", "Şifre değişince güvenlik bildirimi.", {**COMMON_VARIABLES, "changed_at": "Değişiklik zamanı", "reset_page_url": "Şifremi unuttum sayfası"}
    ),
    "email_change": _email(
        "E-posta değişikliği onayı",
        "Hesap",
        "Yeni e-posta adresine gönderilen onay bağlantısı.",
        {**COMMON_VARIABLES, "new_email": "Yeni e-posta adresi", "confirm_url": "Onay bağlantısı"},
    ),
    # Satın alma
    "purchase_confirmation": _email(
        "Satın alma onayı",
        "Satın alma",
        "Ödemesi onaylanan sipariş (iyzico ile kartla ödeme, stüdyoda havale onayı): satın alınan kurslar, tutarlar, Kurslarım ve sözleşme bağlantısı.",
        {
            **COMMON_VARIABLES,
            **ITEM_VARIABLES,
            "agreement_url": "Mesafeli Satış Sözleşmesi sayfası",
            "thanks_url": "Siparişin teşekkür sayfası (sipariş özeti)",
            "set_password_url": "Şifre belirleme bağlantısı; yalnız ödemede açılan şifresiz hesapta (yoksa boş)",
        },
    ),
    "payment_failed": _email(
        "Ödeme başarısız",
        "Satın alma",
        "Ödeme tamamlanamayınca: sepetteki ürünler ve yeniden deneme bağlantısı.",
        {**COMMON_VARIABLES, **ITEM_VARIABLES, "retry_url": "Ödemeyi yeniden deneme (sepet)"},
    ),
    "refund_processed": _email(
        "İade yapıldı",
        "Satın alma",
        "Stüdyoda sipariş iade edilince (isteğe bağlı): iade tutarı ve kapanan erişim.",
        {
            **COMMON_VARIABLES,
            **ITEM_VARIABLES,
            "refund_amount": "İade edilen tutar",
            "access_revoked": "Bu siparişin açtığı erişimler kapatıldı mı (evet/hayır)",
        },
    ),
    "order_cancelled": _email(
        "Sipariş iptal edildi",
        "Satın alma",
        "Stüdyoda sipariş iptal edilince (isteğe bağlı): iptal edilen ürünler ve kapanan erişim.",
        {**COMMON_VARIABLES, **ITEM_VARIABLES, "access_revoked": "Bu siparişin açtığı erişimler kapatıldı mı (evet/hayır)"},
    ),
    "course_granted": _email(
        "Kurs hesabına tanımlandı",
        "Satın alma",
        "Hediye ya da manuel olarak kurs erişimi açılınca.",
        {**COMMON_VARIABLES, **COURSE_VARIABLES, "grant_reason": "Neden (ör. Hediye)", "sender_name": "Hediye eden (varsa)"},
    ),
    # İndirim
    "personal_discount": _email(
        "Sana özel indirim kodu",
        "İndirim",
        "Öğrenci / çalışan beyanıyla istenen kişiye özel indirim kodu (yeni ya da hâlâ geçerli kod); bağlantı kodu sepete uygular.",
        {
            "greeting_name": "Selamlamada ad (üyeyse)",
            "email": "İsteyen e-posta",
            "site_url": "Sitenin adresi",
            "code": "İndirim kodu (SPC…)",
            "discount_label": "İndirim (ör. %20)",
            "valid_until": "Son kullanma zamanı",
            "audience": "Beyan (Öğrenci / Çalışan)",
            "products": "Geçerli olduğu kurs ve paket adları; boşsa tüm kurslar",
            "courses_url": "Kurslar sayfası, kod uygulanmış (?coupon=)",
            "resent": "Geçerli kod yeniden mi gönderildi",
        },
        recipient="guest",
    ),
    # Kurs
    "course_completed": _email(
        "Tebrikler, kursu bitirdin",
        "Kurs",
        "Kurstaki tüm dersler tamamlanınca.",
        {
            **COMMON_VARIABLES,
            **COURSE_VARIABLES,
            "lesson_total": "Tamamlanan ders sayısı",
            "completed_at": "Bitirme tarihi",
            "review_url": "Kursu değerlendirme bağlantısı",
        },
    ),
    "continue_learning": _email(
        "Haftalık ilerleme raporu",
        "Kurs",
        "Her pazartesi 10:00, bitmemiş kursu olan aktif öğrenciye (son 7 günde gelmiş, en az bir ders izlemiş): öne çıkan "
        "kursun haftalık özeti, kaldığı derse düğme, diğer bitmemiş kursları (learning.weekly_report).",
        {
            **COMMON_VARIABLES,
            **COURSE_VARIABLES,
            "lesson_title": "Kaldığı ders; kursa hiç başlamadıysa ilk ders",
            "lesson_url": "O dersin sayfası",
            "is_started": "Kursa başlamış mı (düğme: Kaldığın yerden devam et / Kursa başla)",
            "completed_total": "Tamamlanan ders sayısı",
            "lesson_total": "Yayındaki ders sayısı",
            "progress_percent": "İlerleme (%0-100)",
            "completed_this_week": "Raporun 7 gününde tamamlanan ders sayısı",
            "other_courses": "Diğer bitmemiş kurslar (en çok 3); her biri: title, url, progress",
            "turn_off_url": "Raporu kapatma sayfası (imzalı, giriş gerektirmez)",
        },
        unsubscribe="turn_off_url",
    ),
    "review_approved": _email(
        "Yorumun yayınlandı",
        "Kurs",
        "Kullanıcının değerlendirmesi onaylanınca.",
        {**COMMON_VARIABLES, **COURSE_VARIABLES, "rating": "Puan (1-5)", "review_text": "Yorum metni"},
    ),
    # Bülten
    "newsletter_confirm": _email(
        "Bülten aboneliği onayı",
        "Bülten",
        "Abone olunca onay bağlantısı (çift onay).",
        {
            "name": "Abonenin adı",
            "email": "Abonenin e-postası",
            "confirm_url": "Onay bağlantısı",
            "unsubscribe_url": "Abonelikten çıkış bağlantısı",
            "site_url": "Sitenin adresi",
        },
        recipient="subscriber",
    ),
    "newsletter": _email(
        "Bülten",
        "Bülten",
        "Bülten sayısı: başlık, giriş, Markdown'dan içerik ve çıkış bağlantısı.",
        {
            "name": "Abonenin adı",
            "email": "Abonenin e-postası",
            "headline": "Bülten başlığı",
            "intro": "Giriş paragrafı",
            "content_html": "İçerik (Markdown'dan temizlenmiş HTML)",
            "content_text": "İçeriğin düz metin hâli",
            "cta_label": "Düğme yazısı (isteğe bağlı)",
            "cta_url": "Düğme bağlantısı (isteğe bağlı)",
            "unsubscribe_url": "Abonelikten çıkış bağlantısı (zorunlu)",
            "manage_url": "Aboneliği düzenleme bağlantısı",
            "site_url": "Sitenin adresi",
        },
        recipient="subscriber",
    ),
    # Destek
    "support_reply": _email(
        "Destek yanıtı (üye)",
        "Destek",
        "Yönetici yanıt verince hesabı olan kullanıcıya; yanıt panelde okunur ve yanıtlanır (no-reply'dan).",
        {**COMMON_VARIABLES, "subject": "Talebin konusu", "reply_text": "Yanıt metni", "ticket_url": "Panelde konuşma"},
    ),
    "support_reply_guest": _email(
        "Destek yanıtı (hesabı olmayan)",
        "Destek",
        "Hesabı olmayan kullanıcıya yanıtın kendisi; destek adresinden gider, yanıtlanınca oraya döner.",
        {
            "greeting_name": "Selamlamada ad",
            "full_name": "Formdaki ad soyad",
            "email": "Formdaki e-posta",
            "site_url": "Sitenin adresi",
            "subject": "Talebin konusu",
            "reply_text": "Yanıt metni",
            "original_text": "Kullanıcının son mesajı (alıntı)",
        },
        recipient="guest",
    ),
    # Yönetici
    "admin_support_message": _email(
        "Yeni destek mesajı (yönetici)",
        "Yönetici",
        "Yeni talep açılınca ya da kullanıcı panelden yanıt yazınca.",
        {
            "subject": "Talebin konusu",
            "sender_name": "Yazanın adı",
            "sender_email": "Yazanın e-postası",
            "is_member": "Talep bir hesaba bağlıysa True",
            "is_new": "Yeni talepse True",
            "message_text": "Mesaj",
            "studio_url": "Stüdyo → Destek'te konuşma",
        },
        recipient="admin",
    ),
    "admin_new_order": _email(
        "Yeni satış (yönetici)",
        "Yönetici",
        "Ödeme onaylanınca (hediye siparişi hariç) tüm personele (is_staff) özet; alıcının ad ve e-postası, ürünler, tutar.",
        {**COMMON_VARIABLES, **ITEM_VARIABLES, "admin_url": "Siparişin stüdyo sayfası"},
        recipient="admin",
    ),
    "admin_personal_discount": _email(
        "İndirim kodu istendi (yönetici)",
        "Yönetici",
        "Kişiye özel indirim kodu isteyene kod gönderilince (yeni ya da hâlâ geçerli kod) tüm personele (is_staff) bildirim.",
        {
            "email": "İsteyen e-posta",
            "full_name": "Üyeyse ad soyad (yoksa boş)",
            "is_member": "İsteyen bir hesaba bağlıysa True",
            "audience": "Beyan (Öğrenci / Çalışan)",
            "code": "Gönderilen kod",
            "discount_label": "İndirim (ör. %50, ₺3.490)",
            "valid_until": "Son kullanma zamanı",
            "resent": "Geçerli kod yeniden mi gönderildi",
            "requested_at": "İstek zamanı",
            "studio_url": "Stüdyo → Kişiye özel indirim, bu e-postanın istekleri",
        },
        recipient="admin",
    ),
    "admin_review_pending": _email(
        "Onay bekleyen yorum (yönetici)",
        "Yönetici",
        "Yeni ya da değiştirilmiş yorum onaya düşünce.",
        {
            **COURSE_VARIABLES,
            "reviewer_name": "Yorumu yazanın görünen adı",
            "rating": "Puan",
            "review_text": "Yorum metni",
            "is_edit": "Onaylı yorum değiştirildiyse True",
            "studio_url": "Stüdyo → Yorumlar",
        },
        recipient="admin",
    ),
    "daily_report": _email(
        "Günlük rapor (yönetici)",
        "Yönetici",
        "Her gece Türkiye saatiyle 00:00'da (send_daily_report komutu, cron) biten günün özeti: uyarılar, satış ve siparişler, "
        "giden e-postalar, üyeler ve girişler, izlenen kurslar, sepetler, destek, yorum ve bülten.",
        {
            "day_label": "Raporun günü (ör. 2 Kasım 2026, Pazartesi)",
            "alerts": "Dikkat isteyen durumlar (text, url); yoksa boş",
            "headline": "Özet sayılar ve dün / geçen hafta aynı günle kıyas (sales, revenue, members, enrollments, carts)",
            "orders": "Satış, ödeme yolları, sipariş durumları, iptal / iade, bekleyen, indirim kodları",
            "emails": "Giden e-postalar: toplamlar, şablon başına (neden gittiği), toplu gönderimler",
            "users": "Yeni üye, giriş yapan, ders açan, kaynağa göre yeni kurs kaydı",
            "courses": "Kurs başına günün izlemesi ve en çok açılan dersler",
            "carts": "Sepette bekleyenler ve günün sepet hareketleri",
            "community": "Destek talepleri, yorumlar, bülten aboneleri",
            "links": "Stüdyo sayfaları",
        },
        recipient="admin",
    ),
}


# Şablonların sabit içerikleri (bağlamda verilmezse kullanılır).
DEFAULTS = {
    "welcome": {
        "features": [
            {"title": "Projelerle öğren", "text": "Her bölüm, öğrendiklerini kullandığın bir projeyle biter."},
            {"title": "Kendi hızında", "text": "Dersleri istediğin zaman, istediğin cihazdan izle."},
            {"title": "Ücretsiz önizleme", "text": "Satın almadan önce önizleme derslerini izleyebilirsin."},
        ]
    }
}


def template_names(key):
    return {part: f"emails/{key}/{part}" for part in ("subject.txt", "body.txt", "body.html")}


def render_email(key, context):
    """(konu, düz metin, HTML) döner."""
    if key not in EMAILS:
        raise KeyError(f"Tanımsız e-posta: {key}")
    names = template_names(key)
    # site_url her e-postada olmalı: düzen (emails/base.html) onu filtre argümanı olarak kullanır ({{ x|default:site_url }}),
    # filtre argümanı eksik değişkende sessiz kalmaz, VariableDoesNotExist verir.
    context = {
        "site_name": "Hakan Yalçınkaya",
        "site_url": settings.SITE_URL.rstrip("/"),
        "email_key": key,
        **DEFAULTS.get(key, {}),
        **context,
    }
    subject = " ".join(render_to_string(names["subject.txt"], context).split())
    return subject, render_to_string(names["body.txt"], context).strip() + "\n", render_to_string(names["body.html"], context)


def _with_query(url, **params):
    return f"{url}{'&' if '?' in url else '?'}{urlencode(params)}"


def send_email(key, to, context, user=None, batch=None, from_email=None, reply_to=None):
    """E-postayı gönderir ve kaydeder (mailing.EmailLog): içerik gizli bağlantılar maskelenerek saklanır; HTML'e açılma
    görseli ve tıklama yönlendirmeleri eklenir. Bülten e-postalarına tek tıkla abonelikten çıkma başlıkları konur.

    from_email / reply_to: varsayılan gönderen (no-reply) yerine başka adres; ör. hesabı olmayana destek yanıtı admin@'den
    gider ve yanıtlanınca oraya döner."""
    from mailing.models import EmailLog
    from mailing.tracking import add_tracking, mask, sensitive_values

    if user is None:
        user = get_user_model().objects.filter(email__iexact=to).first()
    log = EmailLog(batch=batch, template=key, to_email=to, user=user, delivered_to=getattr(settings, "EMAIL_REDIRECT_TO", "") or to)
    unsubscribe_key = EMAILS[key]["unsubscribe"]
    unsubscribe_url = context.get(unsubscribe_key) if unsubscribe_key else None
    if unsubscribe_url:
        # Abonelikten çıkışın hangi e-postadan geldiği kaydedilsin.
        unsubscribe_url = _with_query(unsubscribe_url, e=log.token)
        context = {**context, unsubscribe_key: unsubscribe_url}
    subject, text, html = render_email(key, context)
    secrets = sensitive_values(context)
    message = EmailMultiAlternatives(subject, text, from_email or settings.DEFAULT_FROM_EMAIL, [to], reply_to=reply_to)
    message.attach_alternative(add_tracking(html, log.token, skip=[unsubscribe_url], secrets=secrets), "text/html")
    if unsubscribe_url:
        message.extra_headers["List-Unsubscribe"] = f"<{unsubscribe_url}>"
        message.extra_headers["List-Unsubscribe-Post"] = "List-Unsubscribe=One-Click"
    log.subject, log.text_body, log.html_body = subject[:300], mask(text, secrets), mask(html, secrets)
    log.save()
    try:
        message.send()
    except Exception as error:
        log.mark_failed(error)
        raise
    log.mark_sent()
    return message


def send_staff_email(key, context):
    """Yönetici bildirimini tüm personele (User.objects.staff()) ayrı ayrı gönderir; birine gönderilemezse diğerlerine
    yine gider (hata EmailLog'a ve loga yazılır). Gönderilen adres sayısını döner."""
    import logging

    sent, seen = 0, set()
    for staff in get_user_model().objects.staff().order_by("pk"):
        address = staff.email.strip().lower()
        if address in seen:
            continue
        seen.add(address)
        try:
            send_email(key, staff.email, context, user=staff)
            sent += 1
        except Exception:
            logging.getLogger(__name__).exception("Personel bildirimi gönderilemedi (%s, %s)", key, staff.email)
    return sent


def send_batch(key, recipients, subject="", batch=None):
    """Toplu gönderim: recipients (e-posta, bağlam) çiftleri; her alıcı ayrı kaydedilir, biri başarısız olsa da diğerlerine
    gönderilir. Önceden açılmış bir EmailBatch verilebilir. Uzun listede Celery görevinden çağrılır. EmailBatch döner."""
    from mailing.models import EmailBatch

    recipients = list(recipients)
    if batch is None:
        batch = EmailBatch.objects.create(template=key, subject=subject or EMAILS[key]["label"], planned=len(recipients))
    for to, context in recipients:
        try:
            send_email(key, to, context, batch=batch)
        except Exception:  # Hata EmailLog'a yazıldı; sıradaki alıcıya geçilir.
            continue
    batch.finish(subject=subject)
    return batch


def sample_context(key):
    """Önizleme için örnek veri (gerçek kişi değil)."""
    from datetime import datetime, timezone

    site = settings.SITE_URL.rstrip("/")
    when = datetime(2026, 3, 14, 10, 30, tzinfo=timezone.utc)
    items = [
        {
            "title": "Sıfırdan Projelerle Front-End ve React 18.x Öğren",
            "url": f"{site}/react/",
            "price": "₺1.999",
            "paid_price": "₺899",
            "discount": "₺1.100",
            "purchased_at": when,
        },
        {
            "title": "Sıfırdan Uçtan Uca Projelerle Python ve Django Öğren",
            "url": f"{site}/django/",
            "price": "₺1.999",
            "paid_price": "₺999",
            "discount": "₺1.000",
            "purchased_at": when,
        },
    ]
    base = {
        "first_name": "Ayşe",
        "last_name": "Yılmaz",
        "full_name": "Ayşe Yılmaz",
        "greeting_name": "Ayşe",
        "email": "ayse@example.com",
        "site_url": site,
        "library_url": f"{site}/my-courses/",
        "login_url": f"{site}/account/login/",
        "courses_url": f"{site}/courses/",
        "items": items,
        "product_title": items[0]["title"],
        "product_price": items[0]["price"],
        "paid_price": items[0]["paid_price"],
        "order_number": "HY-260314-A1B2C3",
        "order_total": "₺1.898",
        "currency": "TRY",
        "coupon": "BAHAR2026",
        "purchased_at": when,
        "course_title": items[0]["title"],
        "course_url": items[0]["url"],
        "name": "Ayşe",
    }
    extra = {
        "account_migrated": {
            "items": [dict(items[0], price="29,99 €", paid_price="14,99 €", discount="15,00 €")],
            "product_price": "29,99 €",
            "paid_price": "14,99 €",
            "order_total": "14,99 €",
            "currency": "EUR",
            "coupon": "KENDINIGELISTIRMEYEDEVAM",
            "set_password_url": f"{site}/account/password-reset/ornek/belirtec/",
        },
        "purchase_confirmation": {
            "agreement_url": f"{site}/distance-sales-agreement/",
            "thanks_url": f"{site}/thanks/HY-260314-A1B2C3/",
            "set_password_url": f"{site}/account/password-reset/ornek/belirtec/",
        },
        "personal_discount": {
            "code": "SPCK7M2QX",
            "discount_label": "%20",
            "valid_until": when,
            "audience": "Öğrenci",
            "products": [items[0]["title"], items[1]["title"]],
            "courses_url": f"{site}/courses/?coupon=SPCK7M2QX",
            "resent": False,
        },
        "password_reset": {"reset_url": f"{site}/account/password-reset/ornek/belirtec/"},
        "password_changed": {"changed_at": when, "reset_page_url": f"{site}/account/password-reset/"},
        "email_change": {"new_email": "ayse.yeni@example.com", "confirm_url": f"{site}/account/email/ornek-onay/"},
        "payment_failed": {"retry_url": f"{site}/cart/"},
        "refund_processed": {"items": items[:1], "refund_amount": "₺899", "order_total": "₺899", "access_revoked": True},
        "order_cancelled": {"items": items[:1], "order_total": "₺899", "access_revoked": False},
        "course_granted": {"grant_reason": "Hediye", "sender_name": "Mehmet K."},
        "course_completed": {"lesson_total": 335, "completed_at": when, "review_url": f"{site}/react/#yorumlar"},
        "continue_learning": {
            "lesson_title": "useEffect ile veri çekme",
            "lesson_url": f"{site}/courses/react/hooks/useeffect-ile-veri-cekme/",
            "is_started": True,
            "completed_total": 112,
            "lesson_total": 335,
            "progress_percent": 33,
            "completed_this_week": 4,
            "other_courses": [{"title": items[1]["title"], "url": items[1]["url"], "progress": 0}],
            "turn_off_url": f"{site}/my-courses/weekly-report/ornek/",
        },
        "review_approved": {"rating": 5, "review_text": "Projelerle ilerlemek konuları kalıcı hâle getirdi."},
        "newsletter_confirm": {"confirm_url": f"{site}/newsletter/confirm/?ornek"},
        "newsletter": {
            "headline": "Mart bülteni: React 19 ve yeni dersler",
            "intro": "Bu ay kursa eklenen dersleri ve öne çıkan yazıları derledim.",
            "content_html": "<h3 style=\"margin:18px 0 8px;font-size:18px;color:#151515;\">Yeni dersler</h3><ul style=\"padding-left:20px;margin:0 0 14px;\"><li>RTK Query ile veri yönetimi</li><li>React 19 ile gelen yenilikler</li></ul>",
            "content_text": "Yeni dersler\n- RTK Query ile veri yönetimi\n- React 19 ile gelen yenilikler",
            "cta_label": "Kurslara göz at",
            "cta_url": f"{site}/courses/",
            "unsubscribe_url": f"{site}/newsletter/unsubscribe/?ornek",
            "manage_url": f"{site}/newsletter/manage/?ornek",
        },
        "support_reply": {
            "subject": "Videolar açılmıyor",
            "reply_text": "Merhaba, tarayıcı önbelleğini temizleyip tekrar dener misin? Sorun sürerse buradan yaz.",
            "ticket_url": f"{site}/support/ornek/",
        },
        "support_reply_guest": {
            "subject": "Fatura talebi",
            "reply_text": "Merhaba, faturan e-posta adresine gönderildi. Başka bir şey olursa bu e-postayı yanıtlayabilirsin.",
            "original_text": "Geçen ay aldığım kurs için fatura alabilir miyim?",
        },
        "admin_support_message": {
            "subject": "Videolar açılmıyor",
            "sender_name": "Ayşe Yılmaz",
            "sender_email": "ayse@example.com",
            "is_member": True,
            "is_new": True,
            "message_text": "React kursunda 3. bölümdeki videolar açılmıyor.",
            "studio_url": f"{site}/studio/support/ornek/",
        },
        "admin_new_order": {"admin_url": f"{site}/studio/orders/ornek/"},
        "admin_personal_discount": {
            "is_member": False,
            "audience": "Öğrenci",
            "code": "SPCK7M2QX",
            "discount_label": "%50",
            "valid_until": when,
            "resent": False,
            "requested_at": when,
            "studio_url": f"{site}/studio/personal-discounts/?q=ayse%40example.com",
        },
        "admin_review_pending": {
            "reviewer_name": "Ayşe Y.",
            "rating": 4,
            "review_text": "Anlatım çok net, bazı bölümler biraz hızlı.",
            "is_edit": False,
            "studio_url": f"{site}/studio/reviews/",
        },
    }
    if key == "daily_report":
        # Rapor kişisel değil: önizlemede dünün gerçek raporu gösterilir.
        from studio.daily_report import build

        return {**base, **build()}
    return {**base, **extra.get(key, {})}
