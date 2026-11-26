# hakanyalcinkaya.com

Video kursların satıldığı ve izlendiği site. Ziyaretçiler kurs satın alır, öğrenciler dersleri izler ve kaldıkları
yerden devam eder.

## Öğrenme

**Kurs kaydı**:
Bir kullanıcının bir **Kurs**a erişimi; satın alma, paket, hediye ya da elle açılır.
_Avoid_: Kayıt, abonelik, erişim hakkı

**Öğrenci**:
En az bir **Kurs kaydı** olan kullanıcı.
_Avoid_: Üye, müşteri

**Ders izleme**:
Bir dersin oynatılmaya başlanması ya da tamamlanması. Yalnız ders sayfasını açmak ders izleme sayılmaz.
_Avoid_: Ders açma, ders görüntüleme

**Bitmemiş kurs**:
**Öğrenci**nin yayındaki derslerinin hepsini henüz tamamlamadığı **Kurs kaydı**. Kursa yeni ders eklenince bitmiş bir
kurs yeniden bitmemiş olur. Yayında dersi olmayan kurs bu tanıma girmez.
_Avoid_: Devam eden kurs, yarım kurs

**Kaldığı ders**:
**Öğrenci**nin bir **Bitmemiş kurs**ta en son izlediği ders; o ders artık yayında değilse tamamlamadığı ilk ders.
_Avoid_: Son ders, sıradaki ders

**Aktif öğrenci**:
Son 7 günde siteye gelmiş ve şimdiye kadar en az bir **Ders izleme**si olan **Öğrenci**. Personel bu tanıma girmez.
_Avoid_: Aktif kullanıcı, giriş yapmış öğrenci

## E-posta

**Haftalık ilerleme raporu**:
Her pazartesi, en az bir **Bitmemiş kurs**u olan **Aktif öğrenci**ye giden e-posta. Kısa bir haftalık özet verir ve
öğrenciyi **Kaldığı ders**e geri çağırır. Öğrenci istediği zaman kapatabilir.
_Avoid_: Hadi devam maili, devam maili, hatırlatma maili
