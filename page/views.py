import json
import logging
from functools import wraps
from urllib.parse import urlencode, urlparse

from django.conf import settings
from django.contrib import messages
from django.contrib.auth import login as auth_login
from django.contrib.auth import logout as auth_logout
from django.contrib.auth import update_session_auth_hash
from django.contrib.auth import views as auth_views
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.http import Http404, HttpResponse, HttpResponseBadRequest, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST
from django_htmx.http import HttpResponseClientRedirect

from account.models import AccountEventKind, User
from account.tokens import ResetOrInviteTokenGenerator
from cart.models import CartAddSource
from cart.request_cart import current_cart
from discount import pending
from discount.models import PersonalDiscountRequest, PersonalDiscountRule
from core import ratelimit
from core.turnstile import client_ip
from core.visitor import collect
from course.models import Course, Lesson, Review, ReviewSource
from learning import tracking as learning_tracking
from learning.models import Enrollment, Favorite, LessonProgress, PlayerPreference
from mailing.models import EmailLog
from newsletter.models import Subscriber
from order import iyzico
from order.models import Order
from page import content
from page.catalog import (
    CART_OFFER_SEEN_SESSION_KEY,
    EXIT_OFFER_SEEN_SESSION_KEY,
    NEWSLETTER_SESSION_KEY,
    ORDERS_SESSION_KEY,
    PAYMENT_SESSION_KEY,
    PERSONAL_DISCOUNT_SENT_SESSION_KEY,
    RESET_SESSION_KEY,
    SELLER_ADDRESS,
    SELLER_TAX,
    TOPIC_FILTERS,
    UNSUBSCRIBED_SESSION_KEY,
    WELCOME_VIDEO_ID,
    catalog_stats,
    course_by_slug,
    course_page,
    filter_courses,
    find_lesson,
    legal_page,
    owns_course,
    purchase_steps,
    reviews,
)
from page.forms import (
    AppearanceForm,
    NotificationsForm,
    CheckoutForm,
    CouponForm,
    PersonalDiscountForm,
    EmailChangeForm,
    LessonPositionForm,
    LoginForm,
    NewsletterForm,
    NewsletterManageForm,
    NewsletterUnsubscribeForm,
    NewPasswordForm,
    PasswordChangeForm,
    PasswordResetForm,
    PlayerPreferenceAutoForm,
    ReviewForm,
    PlayerPreferenceForm,
    ProfileForm,
    SignupForm,
)

logger = logging.getLogger(__name__)


# IP başına saatlik istek sınırları. Adres başına sınır her e-posta türünde aynıdır: günde 5 (ratelimit.allow_email).
NEWSLETTER_IP_LIMIT = (5, 60 * 60)
PERSONAL_DISCOUNT_IP_LIMIT = (10, 60 * 60)


def _newsletter(request):
    if request.method == "POST":
        form = NewsletterForm(request.POST, remote_ip=client_ip(request))
        if form.is_valid() and not (
            ratelimit.allow("newsletter-ip", client_ip(request), *NEWSLETTER_IP_LIMIT)
            and ratelimit.allow_email("newsletter-email", form.cleaned_data["email"])
        ):
            form.add_error(None, "Çok fazla abonelik isteği geldi; lütfen bir süre sonra tekrar dene.")
        if form.is_valid():
            # Form her sayfadan ana sayfaya gönderilir; kaynak olarak geldiği sayfa saklanır.
            source = urlparse(request.META.get("HTTP_REFERER", "")).path or request.path
            Subscriber.subscribe(form.cleaned_data["email"], name=form.cleaned_data["name"], source=source[:200])
            request.session[NEWSLETTER_SESSION_KEY] = form.cleaned_data["email"]
            return form, redirect("page:newsletter_confirm")
        return form, None
    # Giriş yapmış kullanıcıda ad ve e-posta hazır gelir; tek tıkla abone olur.
    user = request.user
    initial = {"name": user.get_full_name(), "email": user.email} if user.is_authenticated else None
    return NewsletterForm(initial=initial), None


def index(request):
    cards = content.catalog_cards(request.user)
    form, done = _newsletter(request)
    if done:
        return done
    return render(
        request,
        "index.html",
        {
            "form": form,
            **content.home_reviews(),
            "courses": content.with_ratings(content.with_continue(cards, request.user)),
            "stats": catalog_stats(cards),
        },
    )


def course_list(request):
    cards = content.catalog_cards(request.user)
    # Konu filtresi şimdilik kapalı: düğmeler gösterilmez, eski ?topic= adresleri de tüm kursları listeler.
    # Açmak için: konu GET'ten okunur (request.GET.get("topic", "")) ve "filters" course_filters(topic, cards) olur.
    topic, courses = filter_courses("", cards)
    form, done = _newsletter(request)
    if done:
        return done
    count = len(courses)
    topic_label = dict(TOPIC_FILTERS).get(topic) if topic else ""
    context = {
        "form": form,
        "topic": topic,
        "page_title": f"{topic_label} kursları — Hakan Yalçınkaya" if topic_label else "Kurslar — Hakan Yalçınkaya",
        "course_list": content.with_ratings(content.with_continue(courses, request.user)),
        "filters": [],
        "result_text": f"{count} kurs",
        "empty": count == 0,
        "stats": catalog_stats(cards),
    }
    # Konu filtresi HTMX ile yalnız listeyi yeniler.
    if request.htmx and not request.htmx.boosted:
        return render(request, "page/partials/course_list.html", context)
    context.update(content.home_reviews())
    return render(request, "page/courses.html", context)


def _enrolled(request, slug):
    """Kursa erişim: personel her kursu görür; veritabanındaki kurslarda kurs kaydı (Enrollment) gerekir.

    Yalnız örnek veride olan kurslar (henüz veritabanında yok) örnek kuralla çalışır.
    """
    if request.user.is_staff:
        return True
    course = Course.objects.filter(slug=slug).first()
    if course is not None:
        return Enrollment.objects.has_access(request.user, course)
    return owns_course(request.user, request.session, slug)


def _course_page(request, course):
    """Veritabanındaki kursun sayfa verisi (kurs sayfası ve kursun yorum sayfasındaki satın alma kartı)."""
    page = content.course_page(course, enrolled=_enrolled(request, course.slug), staff=request.user.is_staff, user=request.user)
    # Personel dersleri izleyebilir (enrolled) ama satın alma düğmeleri yalnız gerçek kurs kaydına göre gizlenir.
    enrollment = Enrollment.objects.for_user(request.user).filter(course=course).select_related("last_lesson").first()
    page["course"]["owned"] = enrollment is not None
    page["course"]["coupon"] = None if enrollment else content.course_coupon_price(request, course)
    resume = enrollment.continue_lesson() if enrollment else None
    page["first_lesson_url"] = resume.get_absolute_url() if resume else (page["lessons"][0]["url"] if page["lessons"] else "")
    return page


def course_detail(request, slug):
    # Veritabanındaki kurs (müfredat, tanıtım videosu) önce gelir; yoksa örnek veri gösterilir.
    course = content.visible_course(slug, request.user)
    if course is None and (moved := content.moved_course(slug, request.user)) is not None:
        # Eski platformdaki kurs adresi: kurs sitede başka slug'la açıldı.
        return redirect(moved.get_absolute_url(), permanent=True)
    review_context = dict(reviews=reviews(), review_total=len(reviews()))
    site_rating = None
    if course is not None:
        site_rating = Review.objects.filter(course=course, source=ReviewSource.USER).rating_summary()
        page = _course_page(request, course)
        review_context = content.course_reviews(course)
        page["course"]["rating"] = review_context["rating"]
        # Kursu satın alan üye kendi puanını ve yorumunu burada verir ya da düzenler (personel erişimi yetmez).
        if page["course"]["owned"]:
            review_context.update(
                review_course=course, my_review=Review.objects.filter(course=course, user=request.user).first()
            )
    else:
        page = course_page(slug, enrolled=owns_course(request.user, request.session, slug))
    if page is None:
        raise Http404
    form, done = _newsletter(request)
    if done:
        return done
    return render(
        request,
        "page/course.html",
        {
            **page,
            **review_context,
            "form": form,
            "course_schema": content.course_schema(page["course"], page["detail"], site_rating),
        },
    )


def all_reviews(request):
    """Tüm onaylı yorumlar (pencerede, en yeni önce); ana sayfa ve kurs listesinden açılır. ?course=<slug> o kursa daraltır.
    Doğrudan açılınca tam sayfa; kurs seçiliyse kursun yorum sayfasına gider."""
    courses = Review.objects.course_counts()
    selected = request.GET.get("course", "")
    course = Course.objects.filter(slug=selected).first() if selected else None
    if not request.htmx and course is not None:
        return redirect("page:course_reviews", slug=course.slug)
    items = Review.objects.all_for(course).order_by("-approved_written_at", "id")[:ALL_REVIEWS_LIMIT]
    context = dict(
        reviews=[item.card() for item in items],
        show_course=course is None,
        link_course=True,
        course_filter=courses,
        total=sum(item["count"] for item in courses),
        selected=course.slug if course else "",
        course=course,
        rating=Review.objects.filter(course=course).rating_summary() if course else None,
    )
    if not request.htmx:
        return render(request, "page/reviews.html", context)
    return render(request, "page/partials/reviews_dialog.html", context)


def course_reviews(request, slug):
    """Kursun tüm onaylı yorumları: pencerede; doğrudan açılınca yanda satın alma kartıyla tam sayfa."""
    course = content.visible_course(slug, request.user)
    if course is None:
        raise Http404
    items = Review.objects.all_for(course).order_by("-approved_written_at", "id")[:ALL_REVIEWS_LIMIT]
    context = dict(
        reviews=[item.card() for item in items], course=course, rating=Review.objects.filter(course=course).rating_summary()
    )
    if not request.htmx:
        # Tam sayfada `course` kurs kartıdır (satın alma kartı ve mobil çubuk için).
        return render(request, "page/reviews.html", {**context, **_course_page(request, course)})
    return render(request, "page/partials/reviews_dialog.html", context)


def lesson(request, course_slug, section_slug, lesson_slug):
    course = content.visible_course(course_slug, request.user)
    if course is not None:
        enrolled = _enrolled(request, course_slug)
        staff = request.user.is_staff
        completed = (
            LessonProgress.completed_lesson_ids(request.user, content.visible_lessons(course, staff)) if enrolled else set()
        )
        page = content.find_lesson(course, section_slug, lesson_slug, enrolled=enrolled, staff=staff, completed=completed)
    elif (moved_course := content.moved_course(course_slug, request.user)) is not None:
        # Eski kurs slug'ıyla açılan ders: aynı ders (eski ya da yeni slug'larıyla) varsa ona, yoksa kursun sayfasına.
        moved = content.moved_lesson(*content.legacy_lesson_slugs(section_slug, lesson_slug), request.user, course=moved_course)
        return redirect((moved or moved_course).get_absolute_url(), permanent=moved is not None)
    else:
        enrolled = owns_course(request.user, request.session, course_slug)
        page = find_lesson(course_slug, section_slug, lesson_slug, enrolled=enrolled)
    if page is None:
        raise Http404
    if page.get("locked") and page.get("previews"):
        # Kursu almamış ziyaretçi kilitli derse gelirse sıradaki (yoksa ilk) önizleme dersine yönlenir; video başlar.
        target = next((item for item in page["previews"] if item["n"] > page["current"]["n"]), page["previews"][0])
        messages.info(request, f"“{page['current']['title']}” dersi kursu satın alınca açılır; şimdilik ücretsiz önizlemeyi izleyebilirsin.")
        return redirect(f"{target['url']}?play=1")
    if course is not None and not enrolled:
        # Önizleme ziyaretçisi: bağlantıyla gelen ya da sepetteki indirim kodu fiyatı düşürüyorsa düğmelerde indirimli fiyat.
        page["course"] = dict(page["course"], coupon=content.course_coupon_price(request, course))
    lesson = page["current"].get("object")
    # Favori ve tamamlama düğmeleri kursa erişimi olan üyeye; önizleme ziyaretçisine gösterilmez.
    favorite = None
    position = None
    review_course = None
    if lesson is not None and not page["preview"] and request.user.is_authenticated:
        favorite = dict(lesson_id=lesson.pk, is_favorite=Favorite.is_favorite(request.user, lesson))
        # Kaldığı yer: oynatıcı oradan başlar ve izlerken yazar.
        position = dict(lesson_id=lesson.pk, start=LessonProgress.resume_seconds(request.user, lesson))
        # Ders izleme istatistiği: bugünkü açılış ve ziyaretçi bilgileri (learning.tracking).
        learning_tracking.lesson_opened(request, lesson)
        enrollment = Enrollment.objects.for_user(request.user).filter(course=course).first()
        if enrollment is not None:
            # Kaldığı ders: Kurslarım'daki "Kaldığın dersten devam et", son izleme tarihi ve stüdyodaki izleme bilgisi.
            enrollment.record_visit(lesson)
            # Kursu satın alıp değerlendirmemişse ders sayfasında sorulur; değerlendirdiyse burada bir daha sorulmaz.
            if not Review.objects.filter(course=course, user=request.user).exists():
                review_course = course
    # Önizleme ziyaretçisine kursun yorumları, kurs sayfasındaki gibi kaydırmalı ve "Tüm yorumlar" ile (örnek kursta örnekler).
    review_context = {}
    if page["preview"]:
        review_context = content.course_reviews(course) if course is not None else dict(reviews=reviews(), review_total=len(reviews()))
    return render(
        request,
        "page/lesson.html",
        {
            **page,
            **review_context,
            "favorite": favorite,
            "position": position,
            "review_course": review_course,
            # Oynatıcı tercihleri (hız, kalite, altyazı, tam ekran); ziyaretçiye varsayılanlar.
            "player_preferences_json": json.dumps(PlayerPreference.for_user(request.user).player_options()),
        },
    )


def _root_course_known(slug):
    """Eski kök adresteki slug bir kursa mı ait (veritabanı ya da örnek veri)."""
    return Course.objects.filter(slug=slug).exists() or course_by_slug(slug) is not None


def _with_query(request, url):
    query = request.META.get("QUERY_STRING", "")
    return f"{url}?{query}" if query else url


def root_course(request, slug, target="page:course_detail"):
    """Eski kök kurs adresi (/<kurs>/, /<kurs>/reviews/, /<kurs>/buy/): /courses/ altındaki adrese kalıcı yönlenir.
    Eski platformun (Podia) kurs slug'ı doğrudan sitedeki kursa gider (örnek veride aynı slug olsa da); kurs yoksa 404."""
    if not Course.objects.filter(slug=slug).exists():
        moved = content.moved_course(slug, request.user)
        if moved is not None:
            slug = moved.slug
        elif course_by_slug(slug) is None:
            raise Http404
    return redirect(_with_query(request, reverse(target, kwargs={"slug": slug})), permanent=True)


def root_lesson(request, course_slug, section_slug, lesson_slug):
    """Eski kök ders adresi (/<kurs>/<bölüm>/<ders>/): /courses/ altındaki adrese kalıcı yönlenir; kurs yoksa 404."""
    if not _root_course_known(course_slug) and content.moved_course(course_slug, request.user) is None:
        raise Http404
    url = reverse("page:lesson", kwargs=dict(course_slug=course_slug, section_slug=section_slug, lesson_slug=lesson_slug))
    return redirect(_with_query(request, url), permanent=True)


def legacy_lesson(request, course_slug, section_slug, lesson_slug):
    """Eski platformun (Podia) ders adresi (/p/courses/kurs/bölüm/ders/): aynı derse kalıcı yönlenir. Ders yoksa ya da
    görünmüyorsa kursun sayfasına; kurs da yoksa 404."""
    course = content.visible_course(course_slug, request.user) or content.moved_course(course_slug, request.user)
    section, lesson = content.legacy_lesson_slugs(section_slug, lesson_slug)
    moved = content.moved_lesson(section, lesson, request.user, course=course) if course is not None else None
    if moved is not None:
        return redirect(moved.get_absolute_url(), permanent=True)
    if course is not None:
        return redirect(course.get_absolute_url())
    if find_lesson(course_slug, section_slug, lesson_slug) is not None:
        # Yalnız örnek veride olan kurs: örnek ders yeni adres yapısında açılır.
        return redirect(reverse("page:lesson", kwargs=dict(course_slug=course_slug, section_slug=section_slug, lesson_slug=lesson_slug)), permanent=True)
    raise Http404


def _member_lesson(request, lesson_id):
    """Kursa erişimi olan üyenin görebildiği ders; değilse 404."""
    lesson = get_object_or_404(Lesson.objects.select_related("section__course"), pk=lesson_id)
    course = content.visible_course(lesson.section.course.slug, request.user)
    if course is None or not content.lesson_visible(lesson, request.user.is_staff) or not _enrolled(request, course.slug):
        raise Http404
    return lesson


REVIEW_PLACES = ("lesson", "course", "library")
ALL_REVIEWS_LIMIT = 500


@login_required
def course_review(request, slug):
    """Kursu alan kullanıcının puan ve yorum kutusu (ders sayfası, kurs sayfası, Kurslarım).

    GET kutuyu, ?edit=1 formu döner; POST kaydeder ve yorum yeniden onaya gider. Ders sayfasından değerlendiren
    kullanıcıya orada bir daha sorulmaz; yorumunu Kurslarım'da görüp düzenler.
    """
    course = content.visible_course(slug, request.user)
    # Yalnız kursu satın alan (kurs kaydı olan) değerlendirir; personelin izleme erişimi yetmez.
    if course is None or not Enrollment.objects.has_access(request.user, course):
        raise Http404
    place = request.POST.get("place") or request.GET.get("place")
    place = place if place in REVIEW_PLACES else "course"
    review = Review.objects.filter(course=course, user=request.user).first()
    context = dict(course=course, review=review, place=place)
    if request.method == "POST":
        form = ReviewForm(request.POST, review=review)
        if form.is_valid():
            context.update(review=form.save(course, request.user, review), saved=True)
            return render(request, "page/partials/review_box.html", context)
        return render(request, "page/partials/review_form.html", dict(context, form=form))
    if request.GET.get("edit"):
        return render(request, "page/partials/review_form.html", dict(context, form=ReviewForm(review=review)))
    return render(request, "page/partials/review_box.html", context)


@login_required
@require_POST
def lesson_complete(request, lesson_id):
    """Dersi tamamlandı (done=1) ya da tamamlanmadı (done=0) olarak işaretler.

    Oynatıcı 5 sn kesintisiz oynayınca auto=1 ile çağırır: yalnız işaretler, kullanıcının kaldırdığı işareti geri koymaz
    (istemci o sayfada elle seçim yapıldıysa göndermez). Yanıt düğme ve (OOB) kenar listesi ile ilerleme çubuğudur.
    """
    lesson = _member_lesson(request, lesson_id)
    done = request.POST.get("done") == "1"
    LessonProgress.set_completed(request.user, lesson, done)
    learning_tracking.completed_changed(request.user, lesson, done)
    if not request.htmx:
        return redirect(lesson.get_absolute_url())
    context = dict(
        lesson_id=lesson.pk,
        is_done=done,
        manual=request.POST.get("auto") != "1",
        progress=content.progress_summary(lesson.section.course, request.user, request.user.is_staff),
    )
    return render(request, "page/partials/complete_response.html", context)


@login_required
@require_POST
def lesson_position(request, lesson_id):
    """Oynatıcı kaldığı saniyeyi arka planda yazar (kursa erişimi olan üye); ders bir dahaki açılışta oradan başlar."""
    lesson = _member_lesson(request, lesson_id)
    form = LessonPositionForm(request.POST)
    if not form.is_valid():
        return JsonResponse(dict(ok=False, errors=form.errors.get_json_data()), status=400)
    LessonProgress.save_position(request.user, lesson, form.cleaned_data["seconds"])
    learning_tracking.position_saved(request.user, lesson, form.cleaned_data["seconds"])
    return HttpResponse(status=204)


@login_required
@require_POST
def lesson_favorite(request, lesson_id):
    """Dersi favorilere ekler ya da çıkarır; yalnız kursa erişimi olan üye için."""
    lesson = _member_lesson(request, lesson_id)
    is_favorite = Favorite.toggle(request.user, lesson)
    if not request.htmx:
        return redirect(lesson.get_absolute_url())
    return render(request, "page/partials/favorite_button.html", dict(lesson_id=lesson.pk, is_favorite=is_favorite))


@require_POST
def add_to_cart(request, slug):
    """Herkes sepete ekleyebilir; sahip olunan kurs eklenmez, kursa yönlendirilir."""
    card = content.card_by_slug(slug, request.user)
    if card is None:
        raise Http404
    if card["owned"]:
        messages.info(request, "Bu kursa zaten sahipsin.")
        return redirect(card["url"])
    try:
        content.cart_add(request, slug)
    except ValidationError as error:
        messages.info(request, error.messages[0])
        return redirect("page:cart")
    return redirect(f"{reverse('page:cart')}?{urlencode({'added': slug})}")


@require_POST
def remove_from_cart(request, slug):
    content.cart_remove(request, slug)
    return redirect(f"{reverse('page:cart')}?{urlencode({'removed': slug})}")


def buy(request, slug):
    """"Kursu Hemen Satın Al": online ödeme açılana kadar kursu sepete ekler (sahip olunan kurs eklenmez)."""
    card = content.card_by_slug(slug, request.user)
    if card is None:
        raise Http404
    if card["owned"]:
        messages.info(request, "Bu kursa zaten sahipsin.")
        return redirect(card["url"])
    try:
        content.cart_add(request, slug, source=CartAddSource.BUY)
    except ValidationError as error:
        messages.info(request, error.messages[0])
        return redirect("page:cart")
    return redirect(f"{reverse('page:cart')}?{urlencode({'added': slug})}")


def course_coupon(request, slug):
    """Kurs sayfasında indirim kodu (satın alma kartı): GET kod alanını getirir; geçerli kodda kurs sepete eklenir,
    kod sepete uygulanır ve sepete gidilir. Geçersiz kodda hata kartın içinde gösterilir."""
    course = content.visible_course(slug, request.user)
    if course is None:
        raise Http404
    if not request.htmx and request.method != "POST":
        return redirect(course.get_absolute_url())
    form = CouponForm(request.POST if request.method == "POST" else None, user=request.user, course=course)
    if request.method == "POST" and form.is_valid():
        discount = form.cleaned_data["code"]
        try:
            content.cart_add(request, slug)
        except ValidationError as error:
            messages.info(request, error.messages[0])
        else:
            current_cart(request).apply_discount(discount, request.user)
            messages.success(request, f"{discount.code} indirim kodu uygulandı.")
        url = reverse("page:cart")
        return HttpResponseClientRedirect(url) if request.htmx else redirect(url)
    if not request.htmx:
        messages.error(request, form.errors["code"][0])
        return redirect(course.get_absolute_url())
    return render(request, "page/partials/course_coupon.html", dict(course=course, coupon_form=form))


def personal_discount(request):
    """Kişiye özel indirim kodu: e-posta ve öğrenci / çalışan beyanıyla kurala göre kod e-postayla gönderilir (yeni ya
    da hâlâ geçerli kod), kural izin vermiyorsa nedeni gösterilir (PersonalDiscountRequest.handle). Geçersiz indirim
    kodundan sonra buraya yönlendirilir. Sepetteki bant da buraya gönderir; sonuç mesajıyla sepete (next) dönülür."""
    done_url = _next_url(request, reverse("page:personal_discount"))
    rules = list(PersonalDiscountRule.objects.published())
    member = request.user.is_authenticated
    form = PersonalDiscountForm(
        request.POST if request.method == "POST" else None,
        rules=rules,
        remote_ip=client_ip(request),
        initial={"email": request.user.email} if member else None,
    )
    if request.method == "POST" and form.is_valid():
        email = form.cleaned_data["email"]
        if not (
            ratelimit.allow("personal-discount-ip", client_ip(request), *PERSONAL_DISCOUNT_IP_LIMIT)
            and ratelimit.allow_email("personal-discount-email", email)
        ):
            messages.error(request, "Bu adres için bugün çok fazla istek geldi; gelen kutunu kontrol et ya da yarın yeniden dene.")
            return redirect(done_url)
        user = request.user if member else User.objects.with_email(email).first()
        sent = PersonalDiscountRequest.handle(form.rule, email, form.cleaned_data["audience"], user=user, data=collect(request, user))
        if sent.is_sent:
            request.session[PERSONAL_DISCOUNT_SENT_SESSION_KEY] = True
            messages.success(request, f"Sana özel indirim kodunu {email} adresine gönderdik.")
        else:
            messages.error(request, sent.refusal_message)
        return redirect(done_url)
    return render(request, "page/personal_discount.html", dict(form=form, available=bool(rules)))


def _cart_offer_form(request, summary):
    """Sepetteki "sana özel indirim kodu" bandının formu (page:personal_discount'a gönderilir): giriş yapmamış, sepetinde
    kurs olan ve indirim kodu uygulamamış ziyaretçiye, yayında kural varsa. Bu tarayıcıdan kod gönderildiyse çıkmaz."""
    if (
        request.user.is_authenticated
        or not summary["items"]
        or summary["coupon"]
        or request.session.get(PERSONAL_DISCOUNT_SENT_SESSION_KEY)
    ):
        return None
    rules = list(PersonalDiscountRule.objects.published())
    return PersonalDiscountForm(rules=rules, remote_ip=client_ip(request)) if rules else None


def exit_offer(request):
    """Siteden çıkmaya yönelen giriş yapmamış ziyaretçiye (site.js) "sana özel indirim kodu" penceresi: teklif (oranlar
    yazılmaz), isteme bağlantısı ve kayan öğrenci yorumları. Yayında kural yoksa ya da üye girişliyse boş yanıt (pencere
    açılmaz); doğrudan açılınca istek sayfasına gider. Açıldığı oturumda alttaki hediye ikonu her sayfada görünür."""
    if not request.htmx:
        return redirect("page:personal_discount")
    rules = list(PersonalDiscountRule.objects.published())
    if request.user.is_authenticated or not rules:
        return HttpResponse(status=204)
    request.session[EXIT_OFFER_SEEN_SESSION_KEY] = True
    reviews = content.home_reviews()["reviews"]
    return render(
        request,
        "page/partials/exit_offer.html",
        dict(
            valid_days=max(rule.valid_days for rule in rules),
            review_rows=[row for row in (reviews[::2], reviews[1::2]) if row],
            rating=Review.objects.rating_summary(),
        ),
    )


@require_POST
def coupon_remove(request):
    """Bağlantıyla gelen ya da sepete uygulanan indirim kodunu kaldırır (kurs, ders ve liste sayfalarındaki "Kaldır");
    geldiği sayfaya kod parametresi olmadan döner."""
    pending.remove(request, current_cart(request))
    messages.info(request, "İndirim kodu kaldırıldı.")
    url = pending.without_code(_next_url(request, reverse("page:course_list")))
    return HttpResponseClientRedirect(url) if request.htmx else redirect(url)


def _coupon(request, cart, items, action, next_url):
    """Sepet ve ödeme sayfasındaki indirim kodu: uygula / kaldır (POST action); (form, yönlendirme ya da None).
    Sepetteki kurslarda hiçbir şey düşürmeyen kod sepette tutulmaz."""
    form = CouponForm(request.POST if action == "coupon" else None, user=request.user)
    if cart is None:
        return None, None
    if action == "coupon" and form.is_valid():
        discount = form.cleaned_data["code"]
        cart.apply_discount(discount, request.user)
        if content.order_summary(items, cart)["coupon_saving"]:
            messages.success(request, f"{discount.code} indirim kodu uygulandı.")
        else:
            cart.remove_discount()
            messages.info(request, "Bu indirim kodu sepetindeki kurslarda geçerli değil.")
        return form, redirect(next_url)
    if action == "coupon_remove":
        cart.remove_discount()
        return form, redirect(next_url)
    return form, None


def cart(request):
    cards = content.catalog_cards(request.user)
    items = content.cart_cards(request, cards)
    action = request.POST.get("action") if request.method == "POST" else None
    coupon_form, done = _coupon(request, current_cart(request), items, action, "page:cart")
    if done:
        return done
    added = content.card_by_slug(request.GET.get("added", ""), cards=cards)
    removed = content.card_by_slug(request.GET.get("removed", ""), cards=cards)
    in_cart = {item["slug"] for item in items}
    summary = content.order_summary(items, current_cart(request))
    offer_form = _cart_offer_form(request, summary)
    exit_offer_now = removed is not None and removed not in items
    # Bant teklifinin penceresi sepete ilk gelişte bir kez açılır (site.js); kurs çıkarılınca açılan pencereyle ve
    # geçersiz indirim kodu yanıtıyla çakışmaz.
    offer_popup = (
        offer_form is not None
        and action is None
        and not exit_offer_now
        and not request.session.get(CART_OFFER_SEEN_SESSION_KEY)
    )
    if offer_popup:
        request.session[CART_OFFER_SEEN_SESSION_KEY] = True
    return render(
        request,
        "page/cart.html",
        {
            "summary": summary,
            "offer_form": offer_form,
            "offer_popup": offer_popup,
            "steps": purchase_steps(0),
            "added_course": added if added in items else None,
            "removed_course": removed if removed not in items else None,
            # Sepetten kurs çıkarılınca "sana özel indirim kodu" penceresi kendiliğinden açılır (base.html, site.js).
            "exit_offer_now": exit_offer_now,
            "suggestions": [card for card in cards if card["slug"] not in in_cart and not card["owned"]],
            "checkout_open": True,
            "coupon_form": coupon_form,
        },
    )


def card_payment_open(request):
    """Kartla ödeme (iyzico) açık mı: settings.CARD_PAYMENT_OPEN "all" herkese, "staff" yalnız yöneticilere. Kapalıyken
    sipariş oluşturulmaz, sepet bekler."""
    mode = settings.CARD_PAYMENT_OPEN
    return iyzico.is_configured() and (mode == "all" or (mode == "staff" and request.user.is_staff))


def checkout(request):
    """Ödeme adımı, girişsiz: misafir yalnız e-posta yazar (doğrulanmaz). Giriş yapan üyenin e-postası hesabından gelir.
    Satın alma, e-postayla kayıtlı hesaba bağlanır; hesap yoksa ad soyad ödemeden sonra sorulur.
    Son kullanıcı yalnız kartla öder."""
    items = content.cart_cards(request)
    if not items:
        return redirect("page:cart")
    member = request.user.is_authenticated
    cart = current_cart(request)
    if cart is not None:
        cart.reach_checkout()
    action = request.POST.get("action", "pay") if request.method == "POST" else None
    coupon_form, done = _coupon(request, cart, items, action, "page:checkout")
    if done:
        return done
    payment_open = card_payment_open(request)
    initial = {"name": request.user.get_full_name()} if member else None
    form = CheckoutForm(request.POST if action == "pay" else None, member=member, initial=initial)
    if action == "pay" and form.is_valid():
        if not payment_open:
            messages.info(request, "Kartla online ödeme çok yakında açılıyor; sepetindeki kurslar seni bekliyor.")
            return redirect("page:checkout")
        email = request.user.email if member else form.cleaned_data["email"]
        order = content.create_card_order(request, email)
        if not order.total:
            # %100 indirim kodu: ödenecek tutar yok, kartsız tamamlanır.
            order.mark_paid()
            return redirect(order.get_thanks_url())
        try:
            content.start_card_payment(request, order, form.cleaned_data["name"], form.cleaned_data["phone"])
        except iyzico.IyzicoError:
            order.mark_failed()
            messages.error(request, "Ödeme sayfası şu an açılamadı; biraz sonra tekrar dene. Sorun sürerse bize yaz.")
            return redirect("page:checkout")
        return redirect(order.get_payment_url())
    return render(
        request,
        "page/checkout.html",
        {
            "summary": content.order_summary(items, cart),
            "steps": purchase_steps(1),
            "card_payment_open": payment_open,
            "checkout_form": form,
            # İndirim kodu yalnız veritabanındaki kursların sepetine uygulanır.
            "coupon_form": coupon_form,
        },
    )


def payment(request, number):
    """Kartla ödeme: müşteri iyzico'nun ödeme sayfasına gönderilir (adresi oturumda). iyzico tarayıcıyı callback'e
    döndürür; callback sonucu işleyip buraya ?result=ok ya da ?result=fail ile yönlendirir. Sonuç henüz kesinleşmediyse
    (incelemede ya da webhook bekleniyor) sayfa birkaç saniyede bir durumu sorar (HTMX), ödenince teşekkür sayfasına geçer."""
    orders = Order.objects.by_card().visible_to(request.user, request.session.get(ORDERS_SESSION_KEY, []))
    order = get_object_or_404(orders, number=number)
    go = HttpResponseClientRedirect if request.htmx else redirect
    if order.is_paid:
        return go(order.get_thanks_url())
    result = request.GET.get("result")
    if order.is_failed or result == "fail":
        messages.error(request, "Ödeme tamamlanamadı, kartından para çekilmedi. Bilgilerini kontrol edip tekrar deneyebilirsin.")
        return go(reverse("page:checkout"))
    if result == "ok":
        if request.htmx:
            return render(request, "page/partials/payment_status.html", dict(order=order))
        return render(request, "page/payment.html", dict(order=order, steps=purchase_steps(1)))
    page_url = request.session.get(PAYMENT_SESSION_KEY, {}).get(order.number)
    if not page_url:
        messages.info(request, "Ödeme oturumunun süresi doldu; kartla ödemeyi yeniden başlat.")
        return go(reverse("page:checkout"))
    return redirect(page_url)


@csrf_exempt
@require_POST
def iyzico_callback(request, number):
    """iyzico'nun ödemeden sonraki dönüşü: tarayıcı iyzico'nun sitesinden token ile POST eder (CSRF anahtarı taşıyamaz,
    oturum çerezi gelmeyebilir). Yetkiyi token ile iyzico'dan sorulan sonuç verir; sonuç işlenip ödeme sayfasına
    yönlenir. iyzico'ya ulaşılamazsa sipariş bekler, sonucu webhook işler."""
    token = request.POST.get("token", "")
    result = "unknown"
    if token:
        try:
            result = content.apply_card_payment(token, number)[1]
        except iyzico.IyzicoError:
            result = "error"
    outcome = "fail" if result in ("failed", "unknown") else "ok"
    return redirect(f"{reverse('page:payment', kwargs={'number': number})}?result={outcome}")


@csrf_exempt
@require_POST
def iyzico_webhook(request):
    """iyzico webhook'u (panelde: Ayarlar › Bildirimler). Gövdedeki token ile sonuç iyzico'dan sorulur, gövdenin geri
    kalanına güvenilmez; müşteri dönüşten önce sayfayı kapatsa ya da ödeme incelemeden sonra onaylansa da sipariş ödenir.
    Aynı bildirim birden çok gelebilir. İşlenemeyen bildirim günlüğe yazılıp 200 ile kapatılır; iyzico'ya ulaşılamazsa
    503 döner, iyzico yeniden dener."""
    try:
        data = json.loads(request.body)
    except ValueError:
        data = None
    token = data.get("token") if isinstance(data, dict) else ""
    if not token:
        logger.warning("iyzico webhook'u reddedildi: token yok")
        return HttpResponseBadRequest("missing token")
    try:
        content.apply_card_payment(token)
    except iyzico.IyzicoError:
        return HttpResponse("retry", status=503, content_type="text/plain")
    return HttpResponse("OK", content_type="text/plain")


def thanks(request, number):
    """Satın almadan sonra ödenmiş siparişin özeti. Yalnız siparişin sahibi ya da siparişi bu tarayıcıda veren görür;
    kartla ödeme sayfası iyzico onayı gelince buraya geçer (Order.get_thanks_url)."""
    orders = Order.objects.paid().visible_to(request.user, request.session.get(ORDERS_SESSION_KEY, []))
    order = get_object_or_404(orders, number=number)
    return render(request, "page/thanks.html", dict(order=order, steps=purchase_steps(2), **content.order_thanks(order, request.user)))


def _library_reviews(request):
    """Kurslarım → Değerlendirmelerim: satın alınan (kurs kaydı olan) her kurs ve kullanıcının değerlendirmesi (varsa)."""
    reviews = {review.course_id: review for review in Review.objects.filter(user=request.user)}
    courses = Course.objects.published().filter(enrollments__user=request.user).order_by("title")
    return [dict(course=course, review=reviews.get(course.pk)) for course in courses]


@login_required
def library(request):
    status = request.GET.get("status", "")
    if status not in {"in-progress", "done"}:
        status = ""
    return render(
        request,
        "page/library.html",
        {
            **content.library_page(request.user, status),
            "favorites": Favorite.objects.for_user(request.user).for_library(),
            "review_items": _library_reviews(request),
        },
    )


@login_required
def welcome(request):
    """Hoş geldin sayfası: stüdyo ayarında açıksa yalnız en az bir kursa kaydı olan üyeye; diğerlerine 404."""
    if not request.user.can_view_welcome_page():
        raise Http404
    return render(request, "page/welcome.html", dict(video=content.welcome_video(WELCOME_VIDEO_ID)))


def _next_url(request, fallback):
    target = request.POST.get("next") or request.GET.get("next")
    if target and url_has_allowed_host_and_scheme(target, allowed_hosts={request.get_host()}):
        return target
    return fallback


def anonymous_required(view):
    """Giriş yapmış kullanıcı giriş, kayıt ve şifremi unuttum sayfalarını açarsa (ör. eski bir sekmedeki bağlantıdan)
    gitmek istediği yere (?next=), yoksa Kurslarım'a gider; zaten giriş yaptığı bildirilir."""

    @wraps(view)
    def wrapper(request, *args, **kwargs):
        if request.user.is_authenticated:
            messages.info(request, f"Zaten {request.user.display_name} olarak giriş yaptın.")
            return redirect(_next_url(request, reverse("page:library")))
        return view(request, *args, **kwargs)

    return wrapper


@anonymous_required
def login(request):
    form = LoginForm(request.POST if request.method == "POST" else None, request=request, remote_ip=client_ip(request))
    if form.is_valid():
        auth_login(request, form.user)
        messages.success(request, f"Hoş geldin, {form.user.display_name}.")
        return redirect(_next_url(request, form.user.get_start_url()))
    return render(request, "page/account/login.html", {"form": form})


@anonymous_required
def signup(request):
    form = SignupForm(request.POST if request.method == "POST" else None, remote_ip=client_ip(request))
    if form.is_valid():
        user = form.save()
        request.account_event_kind = AccountEventKind.SIGNUP
        auth_login(request, user)
        messages.success(request, f"Hesabın oluşturuldu. Hoş geldin, {user.first_name}!")
        return redirect("page:index")
    return render(request, "page/account/signup.html", {"form": form})


@anonymous_required
def password_reset(request):
    form = PasswordResetForm(request.POST if request.method == "POST" else None, remote_ip=client_ip(request))
    # Adres başına günlük sınır hesap olsun olmasın sayılır; yanıt adresin kayıtlı olup olmadığını ele vermez.
    if form.is_valid() and not ratelimit.allow_email("password-reset-email", form.cleaned_data["email"]):
        form.add_error(None, "Bu adrese bugün çok fazla sıfırlama bağlantısı istendi; gelen kutunu kontrol et ya da yarın yeniden dene.")
    if form.is_valid():
        form.send_link(request)
        request.session[RESET_SESSION_KEY] = form.cleaned_data["email"]
        return redirect("page:password_reset_sent")
    return render(request, "page/account/password_reset.html", {"form": form})


def _reset_valid_for():
    """Şifre sıfırlama bağlantısının geçerlilik süresi (PASSWORD_RESET_TIMEOUT): "3 gün", "12 saat" ya da "30 dakika"."""
    seconds = settings.PASSWORD_RESET_TIMEOUT
    if seconds % 86400 == 0:
        return f"{seconds // 86400} gün"
    if seconds % 3600 == 0:
        return f"{seconds // 3600} saat"
    return f"{max(seconds // 60, 1)} dakika"


@anonymous_required
def password_reset_sent(request):
    return render(
        request,
        "page/account/password_reset_sent.html",
        {"email": request.session.get(RESET_SESSION_KEY, ""), "reset_valid_for": _reset_valid_for()},
    )


class PasswordResetConfirmView(auth_views.PasswordResetConfirmView):
    """Sıfırlama bağlantısındaki yeni şifre formu; şifre kaydedilince oturum açılır, giriş ekranına dönülmez."""

    template_name = "page/account/password_reset_confirm.html"
    form_class = NewPasswordForm
    # Şifremi unuttum (1 saat) ve Podia daveti (3 gün) bağlantıları aynı sayfaya gelir.
    token_generator = ResetOrInviteTokenGenerator()
    post_reset_login = True
    def get_success_url(self):
        return self.user.get_start_url()

    def form_valid(self, form):
        response = super().form_valid(form)
        messages.success(self.request, "Şifren değiştirildi ve giriş yaptın. Diğer cihazlardaki oturumların kapatıldı.")
        return response


@require_POST
def logout(request):
    auth_logout(request)
    messages.success(request, "Oturumun kapatıldı.")
    return redirect("page:index")


SETTINGS_FORMS = {
    "profile": (ProfileForm, "Profil bilgilerin kaydedildi."),
    "email": (EmailChangeForm, "E-posta adresin güncellendi."),
    "password": (PasswordChangeForm, "Şifren değiştirildi. Diğer cihazlardaki oturumların kapatıldı."),
    "player": (PlayerPreferenceForm, "Video oynatma tercihlerin kaydedildi."),
    "appearance": (AppearanceForm, "Görünüm tercihlerin kaydedildi."),
    "notifications": (NotificationsForm, "Bildirim tercihlerin kaydedildi."),
}


@login_required
def account_settings(request):
    user = request.user
    forms = {key: form_class(user=user) for key, (form_class, _message) in SETTINGS_FORMS.items()}
    action = request.POST.get("action")
    url = reverse("page:account_settings")
    if request.method == "POST" and action == "reset_link":
        # Şifresini unutan ama oturumu açık kullanıcı: "Şifremi unuttum" sayfası yalnız girişsize açık olduğu için bağlantı buradan.
        # "Şifremi unuttum" ile aynı sayaç: adrese iki yoldan toplam günde 5 bağlantı.
        if ratelimit.allow_email("password-reset-email", user.email):
            PasswordResetForm.send_to(request, user.email)
            messages.success(request, f"Şifre sıfırlama bağlantısı {user.email} adresine gönderildi; {_reset_valid_for()} geçerli.")
        else:
            messages.info(request, "Bugün çok fazla bağlantı istendi; gelen kutunu ve istenmeyen e-postaları kontrol et ya da yarın yeniden dene.")
        return redirect(f"{url}#password")
    if request.method == "POST" and action in SETTINGS_FORMS:
        form_class, message = SETTINGS_FORMS[action]
        form = form_class(request.POST, user=user)
        if form.is_valid():
            form.save()
            # Şifre değişince oturum kapanmasın.
            update_session_auth_hash(request, user)
            messages.success(request, message)
            return redirect(f"{reverse('page:account_settings')}#{action}")
        forms[action] = form
    # Her form kendi bölümüne gönderilir: hata varsa tarayıcı sayfayı o bölümde açar (hata ekranın dışında kalmaz).
    for key, form in forms.items():
        form.helper.form_action = f"{url}#{key}"
    return render(
        request,
        "page/account/settings.html",
        {
            "profile_form": forms["profile"],
            "email_form": forms["email"],
            "password_form": forms["password"],
            "player_form": forms["player"],
            "appearance_form": forms["appearance"],
            "notifications_form": forms["notifications"],
        },
    )


@login_required
@require_POST
def player_preferences(request):
    """Oynatıcıda hız, kalite ya da altyazı değişince arka planda çağrılır; yalnız gönderilen tercihler kaydedilir.
    Geçersiz alan atlanır (skipped), geçerli olanlar yine kaydedilir."""
    form, skipped = PlayerPreferenceAutoForm.valid_fields(request.POST, user=request.user)
    if form.errors:
        return JsonResponse(dict(ok=False, errors=form.errors.get_json_data()), status=400)
    form.save()
    return JsonResponse(dict(ok=True, preferences=form.instance.player_options(), skipped=skipped))


def newsletter_confirmed(request):
    return render(request, "page/newsletter_confirmed.html")


def newsletter_activate(request, token):
    """Onay e-postasındaki bağlantı: aboneliği başlatır. Bağlantı geçersizse açıklama gösterilir."""
    subscriber = Subscriber.objects.filter(confirm_token=token).first()
    if subscriber is None:
        return render(request, "page/newsletter_confirmed.html", {"invalid": True}, status=404)
    if not subscriber.is_confirmed:
        subscriber.confirm()
    return redirect("page:newsletter_confirmed")


def newsletter_unsubscribe(request):
    """E-posta adresiyle abonelikten çıkış. Adres listede olmasa da aynı sonuç gösterilir."""
    form = NewsletterUnsubscribeForm(request.POST if request.method == "POST" else None)
    if form.is_valid():
        subscriber = Subscriber.objects.by_email(form.cleaned_data["email"])
        if subscriber is not None:
            subscriber.unsubscribe()
        request.session[UNSUBSCRIBED_SESSION_KEY] = form.cleaned_data["email"]
        return redirect("page:newsletter_unsubscribe")
    return render(
        request,
        "page/newsletter_unsubscribe.html",
        {"form": form, "unsubscribed": request.session.pop(UNSUBSCRIBED_SESSION_KEY, "")},
    )


@login_required
@require_POST
def newsletter_resend(request):
    """Giriş yapmış ve onayı bekleyen kullanıcıya onay e-postasını yeniden gönderir (dakikada bir)."""
    _subscriber, sent = Subscriber.subscribe(request.user.email, name=request.user.get_full_name(), source="/tekrar-gonder/")
    if sent:
        messages.success(request, "Onay e-postasını yeniden gönderdik; gelen kutunu kontrol et.")
    else:
        messages.info(request, "Onay e-postasını az önce gönderdik; birkaç dakika sonra yeniden deneyebilirsin.")
    return redirect(f"{_next_url(request, reverse('page:index'))}#bulten")


@csrf_exempt
def newsletter_unsubscribe_link(request, token):
    """E-postalardaki "abonelikten çık" bağlantısı. Bağlantıyı önceden açan e-posta tarayıcıları yanlışlıkla çıkarmasın
    diye çıkış düğmeyle (POST) yapılır. E-posta istemcilerinin tek tıkla çıkışı (List-Unsubscribe-Post) da buraya POST
    eder; CSRF anahtarı taşıyamadığı için muaftır, yetkiyi bağlantıdaki tahmin edilemez anahtar verir.
    `?e=` hangi e-postadan çıkıldığını gösterir (mailing.EmailLog)."""
    subscriber = Subscriber.objects.filter(confirm_token=token).first()
    if subscriber is None:
        return redirect("page:newsletter_unsubscribe")
    if request.method == "POST":
        subscriber.unsubscribe()
        log = EmailLog.objects.for_token(request.GET.get("e", "")).filter(to_email__iexact=subscriber.email).first()
        if log is not None:
            log.record_unsubscribe()
        request.session[UNSUBSCRIBED_SESSION_KEY] = subscriber.email
        return redirect("page:newsletter_unsubscribe")
    return render(request, "page/newsletter_unsubscribe.html", {"link_subscriber": subscriber})


@csrf_exempt
def weekly_report(request, token):
    """Haftalık ilerleme raporundaki "şimdilik kapat" bağlantısı; giriş gerektirmez, yetkiyi imzalı anahtar verir.
    Bağlantıyı önceden açan e-posta tarayıcıları yanlışlıkla kapatmasın diye rapor düğmeyle (POST) kapanır; e-posta
    istemcilerinin tek tıkla kapatması (List-Unsubscribe-Post) CSRF anahtarı taşıyamadığı için muaftır. `?e=` hangi
    e-postadan kapatıldığını gösterir (mailing.EmailLog)."""
    user = User.objects.for_weekly_report_token(token).first()
    if user is None:
        raise Http404
    action = request.POST.get("action") if request.method == "POST" else None
    one_click = request.method == "POST" and request.POST.get("List-Unsubscribe") == "One-Click"
    if action == "turn_off" or one_click:
        user.set_weekly_progress_email(False)
        log = EmailLog.objects.for_token(request.GET.get("e", "")).filter(user=user).first()
        if log is not None:
            log.record_unsubscribe()
        if one_click:
            return HttpResponse()
        return redirect(request.get_full_path())
    if action == "turn_on":
        user.set_weekly_progress_email(True)
        messages.success(request, "Haftalık ilerleme raporu yeniden açıldı.")
        return redirect(request.get_full_path())
    return render(request, "page/weekly_report.html", {"report_user": user})


def newsletter_manage(request, token):
    """E-postalardaki "Aboneliği düzenle" bağlantısı: adı günceller, abonelikten çıkar ya da yeniden abone eder.
    Yetkiyi bağlantıdaki tahmin edilemez anahtar verir; adres değişikliği için yeni adresle abone olunur."""
    subscriber = Subscriber.objects.filter(confirm_token=token).first()
    if subscriber is None:
        return redirect("page:newsletter_unsubscribe")
    action = request.POST.get("action") if request.method == "POST" else None
    form = NewsletterManageForm(request.POST if action == "save" else None, initial={"name": subscriber.name})
    if action == "save" and form.is_valid():
        subscriber.update_name(form.cleaned_data["name"])
        messages.success(request, "Bilgilerin kaydedildi.")
        return redirect("page:newsletter_manage", token=token)
    if action == "unsubscribe":
        subscriber.unsubscribe()
        messages.success(request, "Abonelikten çıktın; artık bülten gönderilmeyecek.")
        return redirect("page:newsletter_manage", token=token)
    if action == "resubscribe":
        # Bağlantı adresin sahibine gittiği için ayrıca onay istenmez.
        subscriber.confirm()
        messages.success(request, "Yeniden abone oldun.")
        return redirect("page:newsletter_manage", token=token)
    return render(request, "page/newsletter_manage.html", {"subscriber": subscriber, "form": form})


def newsletter_confirm(request):
    return render(
        request,
        "page/newsletter_confirm.html",
        {"email": request.session.get(NEWSLETTER_SESSION_KEY, "")},
    )


def csrf_failure(request, reason=""):
    """Form güvenlik belirteci geçersiz (CSRF_FAILURE_VIEW): Django'nun İngilizce sayfası yerine site düzeninde Türkçe
    açıklama; "Sayfaya dön" geldiği sayfaya (aynı siteden geldiyse) gider."""
    referer = request.META.get("HTTP_REFERER", "")
    allowed = url_has_allowed_host_and_scheme(referer, allowed_hosts={request.get_host()}, require_https=request.is_secure())
    return render(request, "403_csrf.html", {"back_url": referer if referer and allowed else reverse("page:index")}, status=403)


def _legal(request, key):
    """Yasal metin: tam sayfa; HTMX isteğinde ortak pencerenin içeriği (ör. kayıt formundaki şart bağlantıları)."""
    template = "page/partials/legal_dialog.html" if request.htmx else "page/legal.html"
    return render(request, template, legal_page(key))


def privacy(request):
    return _legal(request, "privacy")


def terms(request):
    return _legal(request, "terms")


def cookies(request):
    return _legal(request, "cookies")


def delivery(request):
    return _legal(request, "delivery")


def distance_sales(request):
    return _legal(request, "distance_sales")


def about(request):
    return render(
        request,
        "page/about.html",
        {"support_email": settings.SUPPORT_EMAIL, "seller_address": SELLER_ADDRESS, "seller_tax": SELLER_TAX},
    )


def robots_txt(request):
    sitemap_url = request.build_absolute_uri(reverse("sitemap"))
    return render(request, "robots.txt", {"sitemap_url": sitemap_url}, content_type="text/plain; charset=utf-8")
