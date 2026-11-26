from django.contrib.auth.hashers import UNUSABLE_PASSWORD_PREFIX
from django.contrib.auth.models import AbstractUser, BaseUserManager
from django.contrib.postgres.indexes import GinIndex
from django.core import signing
from django.db import models
from django.db.models import OuterRef, Subquery
from django.db.models.functions import Lower
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import gettext_lazy as _

from core.models import BaseModel, BaseSortOrder, BaseStatus, BaseUUID, BaseVisitorEvent, SiteSettings
from core.text import slugify_tr


def lower_tr(text):
    """Türkçe küçük harf: İ → i, I → ı (str.lower() İ'yi "i̇" yapar)."""
    return text.replace("İ", "i").replace("I", "ı").lower()


# Şifresini belirlemiş hesap (User.has_usable_password() ile aynı kural); şifresiz açılanlar (Podia aktarımı, misafir
# siparişi) set_unusable_password ile "!" önekli tutulur.
PASSWORD_SET = ~models.Q(password__startswith=UNUSABLE_PASSWORD_PREFIX)

WEEKLY_REPORT_SALT = "account.weekly_report"


class UserQuerySet(models.QuerySet):
    def with_email(self, email):
        return self.filter(email__iexact=email.strip())

    def staff(self):
        """Personel (is_staff), e-postası olan etkin hesaplar: satış ve indirim kodu isteği bildirimlerinin alıcıları."""
        return self.filter(is_staff=True, is_active=True).exclude(email="")

    def with_password(self):
        return self.filter(PASSWORD_SET)

    def without_password(self):
        return self.exclude(PASSWORD_SET)

    def for_weekly_report_token(self, token):
        """Kapatma bağlantısındaki anahtarın sahibi; anahtar geçersizse boş."""
        try:
            pk = signing.loads(token, salt=WEEKLY_REPORT_SALT)
        except signing.BadSignature:
            return self.none()
        return self.filter(pk=pk)

    def with_visitor(self):
        """visitor: son kayıt ya da girişin ziyaretçi bilgileri (AccountEvent.data), yoksa None."""
        latest = AccountEvent.objects.filter(user=OuterRef("pk")).order_by("-created_at").values("data")[:1]
        return self.annotate(visitor=Subquery(latest, output_field=models.JSONField()))


class UserManager(BaseUserManager.from_queryset(UserQuerySet)):
    use_in_migrations = True

    def normalize_email(self, email):
        return super().normalize_email(email).strip().lower()

    def _create_user(self, email, password, **extra_fields):
        if not email:
            raise ValueError(_("E-posta adresi gerekli."))
        user = self.model(email=self.normalize_email(email), **extra_fields)
        user.set_password(password)
        user.save(using=self._db)
        return user

    def create_user(self, email, password=None, **extra_fields):
        extra_fields.setdefault("is_staff", False)
        extra_fields.setdefault("is_superuser", False)
        return self._create_user(email, password, **extra_fields)

    def create_superuser(self, email, password=None, **extra_fields):
        extra_fields.setdefault("is_staff", True)
        extra_fields.setdefault("is_superuser", True)
        if not extra_fields["is_staff"] or not extra_fields["is_superuser"]:
            raise ValueError(_("Yönetici hesabında is_staff ve is_superuser açık olmalı."))
        return self._create_user(email, password, **extra_fields)


class User(BaseUUID, AbstractUser):
    """Kullanıcı adı yerine e-posta ile giriş yapan hesap."""

    username = None
    email = models.EmailField(_("e-posta"), unique=True)
    cursor_spotlight = models.BooleanField(
        _("imleç ışık efekti"), default=True, help_text=_("Kartlarda ve sayfada imleci izleyen vurgu ışığı.")
    )
    weekly_progress_email = models.BooleanField(
        _("haftalık ilerleme raporu"), default=True, help_text=_("Her pazartesi bitmemiş kurslarındaki ilerlemeyi özetleyen e-posta.")
    )
    email_tester = models.BooleanField(
        _("e-posta test alıcısı"),
        default=False,
        help_text=_("Haftalık ilerleme raporunun test gönderimi yalnız bu kullanıcılara, kendi verileriyle gider."),
    )

    USERNAME_FIELD = "email"
    REQUIRED_FIELDS = []

    objects = UserManager()

    class Meta:
        verbose_name = _("kullanıcı")
        verbose_name_plural = _("kullanıcılar")
        ordering = ("email",)
        constraints = [
            models.UniqueConstraint(Lower("email"), name="account_user_email_ci_unique"),
        ]

    def __str__(self):
        return self.email

    def weekly_report_token(self):
        """Haftalık ilerleme raporunu kapatma bağlantısının imzalı anahtarı (süresiz; eski e-postalardaki bağlantı da çalışır)."""
        return signing.dumps(str(self.pk), salt=WEEKLY_REPORT_SALT)

    def get_weekly_report_url(self):
        return reverse("page:weekly_report", kwargs={"token": self.weekly_report_token()})

    def set_weekly_progress_email(self, on):
        self.weekly_progress_email = on
        self.save(update_fields=["weekly_progress_email"])

    def clean(self):
        super().clean()
        self.email = type(self).objects.normalize_email(self.email)

    @property
    def display_name(self):
        return self.get_full_name() or self.email

    @property
    def initials(self):
        """Hesap rozeti, küçük harfle: ad ve soyadın baş harfleri; ikisi de yoksa e-postanın ilk iki harfi."""
        letters = "".join(name.strip()[:1] for name in (self.first_name, self.last_name) if name.strip())
        return lower_tr(letters or self.email[:2])

    def has_welcome_page(self):
        """Hoş geldin sayfası üyeye açık mı: stüdyo ayarında açıksa ve üyenin en az bir kurs kaydı varsa (satın alma, paket,
        hediye, manuel ya da eski platformdan aktarım; iadede erişimi kaldırılan kurs sayılmaz)."""
        return SiteSettings.load().show_welcome_page and self.enrollments.exists()

    def can_view_welcome_page(self):
        """Sayfayı ve bağlantılarını görebilir mi: süper kullanıcı ayar kapalıyken ve kurs kaydı olmadan da görür (yayına
        açmadan önce bakmak için)."""
        return self.is_superuser or self.has_welcome_page()

    def get_start_url(self):
        """Giriş yapınca açılan sayfa: hoş geldin sayfası üyeye açıksa orası, değilse Kurslarım."""
        return reverse("page:welcome") if self.has_welcome_page() else reverse("page:library")


class InstructorProfile(BaseModel, BaseStatus, BaseSortOrder):
    """Eğitmen profili. Admin oluşturur ve bir kullanıcıya bağlar; kurslara birden fazla eğitmen atanabilir."""

    user = models.OneToOneField(User, on_delete=models.CASCADE, related_name="instructor_profile", verbose_name=_("kullanıcı"))
    display_name = models.CharField(_("görünen ad"), max_length=120)
    slug = models.SlugField(_("slug"), max_length=140, unique=True, blank=True)
    title = models.CharField(_("ünvan"), max_length=120, blank=True, help_text=_("Örn. Yazılım Geliştirici"))
    bio = models.TextField(_("biyografi"), blank=True)
    photo = models.ImageField(_("fotoğraf"), upload_to="instructors/", blank=True)
    website = models.URLField(_("web sitesi"), blank=True)
    youtube = models.URLField(_("YouTube"), blank=True)
    linkedin = models.URLField(_("LinkedIn"), blank=True)
    github = models.URLField(_("GitHub"), blank=True)

    class Meta:
        verbose_name = _("eğitmen profili")
        verbose_name_plural = _("eğitmen profilleri")
        ordering = ("sort_order", "display_name")

    def __str__(self):
        return self.display_name

    def save(self, *args, **kwargs):
        if not self.slug:
            self.slug = slugify_tr(self.display_name)
        super().save(*args, **kwargs)

    @property
    def initials(self):
        return lower_tr("".join(part[:1] for part in self.display_name.split()[:2]))



class AccountEventKind(models.TextChoices):
    SIGNUP = "signup", _("Kayıt")
    LOGIN = "login", _("Giriş")


class AccountEvent(BaseVisitorEvent):
    """Kayıt ve giriş (istatistik için, silinmez): o anki ağ, konum, cihaz, dil, tarayıcı ve geliş bilgileri data
    alanında (core.visitor.collect, account.tracking). Kayıt olan kullanıcı aynı anda giriş yapar; bu tek "signup"
    kaydıdır. IP, core.visitor.IP_RETENTION_DAYS gün sonra maskelenir."""

    user = models.ForeignKey(
        User, on_delete=models.SET_NULL, null=True, blank=True, related_name="account_events", verbose_name=_("kullanıcı")
    )
    kind = models.CharField(_("tür"), max_length=10, choices=AccountEventKind, db_index=True)

    class Meta(BaseVisitorEvent.Meta):
        verbose_name = _("kayıt / giriş")
        verbose_name_plural = _("kayıtlar ve girişler")
        indexes = [
            models.Index(fields=("kind", "created_at"), name="account_event_kind_created"),
            GinIndex(fields=("data",), name="account_event_data"),
        ]

    def __str__(self):
        return f"{self.user or '-'} · {self.get_kind_display()} · {timezone.localtime(self.created_at):%Y-%m-%d %H:%M}"


class PageView(BaseVisitorEvent):
    """Giriş yapmış üyenin tam sayfa ziyareti (istatistik için; account.middleware.MemberPageViewMiddleware): adres,
    görünüm adı ve ziyaretçi bilgileri (core.visitor, hafif). Personel, stüdyo, yönetim, HTMX parçaları, yönlendirmeler
    ve hatalar kaydedilmez. IP, core.visitor.IP_RETENTION_DAYS gün sonra maskelenir."""

    user = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name="page_views", verbose_name=_("kullanıcı"))
    path = models.CharField(_("adres"), max_length=300)
    view_name = models.CharField(_("görünüm"), max_length=100, blank=True, db_index=True)

    class Meta(BaseVisitorEvent.Meta):
        verbose_name = _("sayfa ziyareti")
        verbose_name_plural = _("sayfa ziyaretleri")
        indexes = [
            models.Index(fields=("created_at",), name="page_view_created"),
            models.Index(fields=("user", "created_at"), name="page_view_user_created"),
        ]

    def __str__(self):
        return f"{self.user or '-'} · {self.path}"
