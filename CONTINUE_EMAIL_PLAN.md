# Haftalık ilerleme raporu (plan)

Her pazartesi, bitmemiş kursu olan aktif öğrencilere kısa bir haftalık özet ve kaldıkları dersten devam etmeleri için
bir düğme gönderen mail. Terimler `GLOSSARY.md`'de. Plan 15 Kasım 2026'da yazıldı, açık sorular 26 Kasım 2026'da kapandı ve aynı gün uygulandı (`learning/weekly_report.py`,
`send_continue_emails`, testler `learning/tests.py`, `account/tests.py`).

İlgili: `FREE_PROGRAM_PLAN.md` içindeki akış motoru (`run_flows`, F2/P2 hatırlatmaları) ileride bu maili de
kapsayabilir. Bu plan motoru beklemeden, tek başına çalışan basit bir haftalık gönderimdir; ileride akışa
taşınabilecek şekilde yazılır.

## Amaç

- Kursa başlamış ama hafta içinde ilgisi dağılabilecek öğrenciyi pazartesi sabahı kaldığı derse geri çağırmak.
- Etkiyi ölçmek: gönderilen / açılan / tıklanan (`EmailLog`) ve mailden sonraki 7 günde ders izleyen oranı.

## Kararlar (15 Kasım 2026)

- **Aktiflik = siteye gelmiş olmak**, yalnız şifreyle giriş değil.
- **Ders izleme = herhangi bir zaman** en az bir ders oynatmış olmak.
- **Mail tercihi:** hesap ayarlarında "Haftalık ilerleme raporu" aç/kapa; mailin altında küçük yazıyla tek tıkla
  "Haftalık ilerleme raporunu şimdilik kapat" bağlantısı.
- **Gönderim:** her pazartesi 10:00 (Türkiye), kitledeki herkese; kontrol grubu yok.

## Kitle

Bir öğrenci, pazartesi gönderim anında şunların hepsini sağlıyorsa listeye girer:

1. **Son 7 günde siteye geldi.** `[pazartesi 00:00 - 7 gün, pazartesi 00:00)` aralığında (Europe/Istanbul) şunlardan
   biri: `last_login`, üye `PageView`, `LessonView.day`.
2. **En az bir ders izledi (herhangi bir zaman).** Erişimi olan bir kursta oynatılmış ya da tamamlanmış ders:
   `LessonView` `WATCH_STARTED | WATCH_COMPLETED` ya da `LessonProgress` (`position_seconds > 0` veya tamamlanmış).
   Yalnız ders sayfasını açmak sayılmaz.
3. **Bitmemiş kursu var.** En az bir `Enrollment` için yayındaki derslere göre ilerleme %100'ün altında
   (`with_progress()`: `lesson_total > 0` ve `completed_total < lesson_total`). `Enrollment.completed_at` /
   `in_progress()` kullanılmaz: kodda bu alanı dolduran yer yok, herkes bitmemiş görünür. Kursa yeni ders eklenince
   bitmiş kurs yeniden bitmemiş olur (bilinçli). Yayında dersi olmayan kurs sayılmaz.
4. Aktif kullanıcı (`is_active`), "Haftalık ilerleme raporu" açık.
5. Bu hafta bu maili henüz almadı (aynı haftada ikinci gönderim yok).

Neden `last_login` tek başına yetmez: projede `User.last_login` yalnız şifreyle giriş anını tutar
(`studio/daily_report.py` başındaki not); açık oturumla her gün gelen öğrencinin `last_login`'i haftalarca eski kalabilir.

Onaylı (26 Kasım 2026): tüm kurslarını bitiren hariç; hafta içinde zaten ders izlemiş olan da alır; personel
(`is_staff`) hariç.

## Mailin içeriği

- Yeni şablon: `templates/emails/continue_learning/` (subject.txt, body.txt, body.html), `mailing.emails.EMAILS`'e
  `continue_learning` anahtarı, grup "Kurs", alıcı `user`.
- **Öne çıkan kurs:** bitmemiş kurslar `last_watched_at` azalan sırada; hiç izlenmemişler (`last_watched_at` boş) en
  sonda, kendi aralarında en yeni kurs kaydı önce. İlk sıradaki öne çıkar.
- **Diğer kurslar:** kalan bitmemiş kurslar aynı sırayla, en çok 3 satır (kurs adı + %ilerleme); hiç başlanmamış
  kurslar %0 olarak girer.
- **Haftalık özet** (öne çıkan kurs için): "Bu hafta N ders tamamladın" satırı yalnız N > 0 ise; "Kursun %Y'si tamam
  (X / Z ders)" satırı her zaman. N = o kursta raporun 7 günlük aralığında tamamlanan ders sayısı.
- **Konu satırı:** `Bu haftaki ilerlemen: {kurs adı} %{Y}`; öne çıkan kurs hiç başlanmamışsa `{kurs adı} seni
  bekliyor`.
- Değişkenler: `COMMON_VARIABLES` + `COURSE_VARIABLES` + `lesson_title`, `lesson_url` (`Enrollment.continue_lesson()`),
  `progress_percent`, `completed_total` / `lesson_total`, `completed_this_week`, `is_started`, `other_courses`
  (title, url, progress).
- Düğme: başlanmış kursta "Kaldığın yerden devam et" → kaldığı ders; hiç başlanmamış kursta "Kursa başla" → ilk ders
  (tıklama takibi `mailing.tracking` ile otomatik, UTM `EmailLog.utm_params`).
- Metin dili: "kurs" (eğitim değil); kısa, tek çağrı.
- Stüdyodaki e-posta önizleme sayfası için `sample_context` örneği.

## Zamanlama ve çalıştırma

Projede Celery beat yok; zamanlanmış işler sunucu cron'u + yönetim komutuyla çalışıyor (`send_daily_report`,
`mask_visitor_ips`). Aynı kalıp:

- Yönetim komutu: `python manage.py send_continue_emails` — `--dry-run` (kişi listesi ve ilk mailin düz metni, gönderim
  yok), `--test` (yalnız `User.email_tester` işaretli kullanıcılara kendi verileriyle; haftanın gönderimine sayılmaz),
  `--date` (o haftanın pazartesisi).
- Gönderim `mailing.emails.send_batch` ile: tek `EmailBatch` (şablon `continue_learning`), her alıcı ayrı `EmailLog`.
  Gönderim şimdilik komutun içinde (kitle küçük); liste büyürse Celery görevine taşınır.
- Tekrar çalışırsa çift gönderim olmasın: o hafta (pazartesi 00:00'dan itibaren) bir `EmailBatch` içinde bu raporu almış
  olan kitleden çıkar; test gönderiminin batch'i yoktur, sayılmaz.
- Cron (sunucu UTC; Türkiye UTC+3): pazartesi 10:00 TR = `0 7 * * 1`. Kayıt `_server/README.md`'ye "Haftalık ilerleme
  raporu" başlığıyla eklenir, log `/var/www/hakanyalcinkaya/log/continue-email.log`.

## Kod yerleşimi (taslak)

- Kitle sorgusu `learning` app'inde: `EnrollmentQuerySet` metotları (ör. `active_since(start)`, `started()`) +
  `learning/weekly_report.py` içinde haftalık alıcıları ve bağlamı üreten fonksiyon (çok modelli: User, Enrollment,
  LessonView, LessonProgress, EmailLog). N+1 olmaması için `with_progress()` ve `select_related("course", "last_lesson")`.
- Bağlam üretimi kişi başına bir kez; `continue_lesson()` döngüde sorgu atıyor, toplu kullanımda önceden hesaplanmalı.
- Testler: kitle sınırları (7. gün kenarı, bitmiş kurs, izlememiş, maili kapatmış, aynı hafta ikinci çalışma),
  `--dry-run` çıktısı, şablon render. Test gönderimi için `setup_test_environment()` (MAILERS + SendGrid).

## Mail tercihi: "Haftalık ilerleme raporu"

Şu an üyelerin mail tercihi alanı yok; bülten aboneliği (`newsletter.Subscriber`) ayrı.

- **Hesap ayarlarında** "Haftalık ilerleme raporu" anahtarı (açık/kapalı, varsayılan açık).
- **Mailden kapatma:** altbilgide küçük, gri, sade metin bağlantısı "Haftalık ilerleme raporunu şimdilik kapat";
  düğme değil, ana çağrıdan uzakta.
  - Bağlantı imzalı ve kişiye özel (`django.core.signing` ya da token); giriş gerektirmez.
  - **Karar (26 Kasım 2026):** GET yalnız sayfayı gösterir, ayarı değiştirmez; sayfada tek "Kapat" düğmesi (POST).
    Neden: kurumsal mail tarayıcıları (ör. Outlook SafeLinks) bağlantıları önceden açar, GET ile kapatma öğrencinin
    haberi olmadan raporu kapatırdı. Mail istemcisinin kendi "abonelikten çık" düğmesi `List-Unsubscribe-Post`
    (RFC 8058) ile tek tıkla kapatır.
  - Kapatınca onay: "Haftalık ilerleme raporu kapatıldı" + "Geri aç" düğmesi + hesap ayarları bağlantısı.
  - `List-Unsubscribe` / `List-Unsubscribe-Post` başlıkları bu maile de eklenir (Gmail/Yahoo toplu gönderici kuralı);
    şu an `send_email` bu başlığı yalnız `recipient="subscriber"` maillerine koyuyor, `user` türü bir mail için de
    açılabilmeli. Çıkış `EmailLog.record_unsubscribe()` ile kaydedilir.
- Model: `account.User`'a `weekly_progress_email` (bool, varsayılan `True`). **Migration gerekir (`account`)** —
  onayınla alan yazılır, `makemigrations account` sende.
- `FREE_PROGRAM_PLAN.md` "program" ve "teklif" maillerini ayrı kapatmayı öngörüyor; bu mail "program" türü. Teklif /
  indirim içermediği sürece ticari ileti sayılmaması beklenir (hukuki teyit önerilir). İleride "program mailleri"
  tercihi gelirse bu alan onun altına taşınabilir.

## Ölçüm

- `EmailLog.stats_by_template()` ile `continue_learning` açılma/tıklama oranları Stüdyo'da zaten görünür.
- Kapatma sayısı (`EmailEventKind.UNSUBSCRIBED`) haftalık takip edilir; yükselirse sıklık/ton gözden geçirilir.
- Kontrol grubu yok (karar).

## Açık soru

Yok (26 Kasım 2026). Kullanıcıya görünen ad her yerde "Haftalık ilerleme raporu"; `continue_learning` ve
`send_continue_emails` yalnız kod tanımlayıcısı.

## Uygulama adımları

1. `account` modeline `weekly_progress_email` — onay, sonra `makemigrations account` senden; hesap ayarlarına anahtar.
2. `EnrollmentQuerySet` metotları + `learning/continue_email.py` kitle/bağlam.
3. `continue_learning` şablonu + `EMAILS` kaydı + önizleme örneği.
4. Tek tık kapatma: imzalı bağlantı, onay/geri aç sayfası, `List-Unsubscribe` başlıkları.
5. `send_continue_emails` komutu (+ Celery görevi), çift gönderim koruması.
6. Testler; yerelde `--dry-run` ve `--to` ile deneme gönderimi.
7. `_server/README.md`'ye cron satırı; sunucuda cron'u sen eklersin.
