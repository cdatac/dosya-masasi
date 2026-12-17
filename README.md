# Dosya Masası

Rekabet hukuku bürosu için dosya merkezli çalışma alanı. Outlook'a gelen her e-postayı ya mevcut bir dosyaya
bağlar ya da yeni dosya açar. Yazılardaki süreleri öneri olarak çıkarır. Geçmiş e-posta arşivini de dosyalara
dağıtıp aranabilir bir bilgi bankasına dönüştürür. Yapay zekâ çağrıları büronun kendi Gemini Enterprise
hesabına gider. Bağlantı, kullanıcının OAuth girişiyle kurulur.

## Kurulum (avukat için)

1. **Windows:** `DosyaMasasi-Kurulum-x.y.z.exe` dosyasını çalıştırın. Yönetici yetkisi gerekmez.
   Windows "bilinmeyen yayımcı" uyarısı gösterirse **Ek bilgi → Yine de çalıştır** deyin.
   **Mac:** `.dmg` dosyasını açıp Dosya Masası'nı Uygulamalar'a sürükleyin. İlk açılışta simgeye sağ tıklayıp
   **Aç**'ı seçin (uygulama Apple tarafından imzalı değil).
2. Uygulama açılınca **Bağlantılar → Ayarlar** bölümünü doldurun. Bu bilgileri büronun BT sorumlusu ya da
   Microsoft/Google yöneticisi verir (aşağıdaki **Yönetici kurulumu** bölümü).
3. **Microsoft ile giriş yap** ve **Gemini Enterprise ile bağlan** düğmeleriyle bağlanın.
4. Arşiv klasörünün yolunu yazıp **İçe aktar**'a basın.

Pencere kapatıldığında uygulama da yaklaşık bir dakika içinde kapanır. Arşiv içe aktarma sürüyorsa iş
bitene kadar arka planda çalışmaya devam eder. Veriler ve ayarlar `~/DosyaMasasi` klasöründe tutulur.
Uygulama kaldırıldığında bu klasör silinmez.

## Geliştirici olarak çalıştırma

`Baslat-Windows.bat` / `Baslat-Mac.command` dosyaları Python ile doğrudan çalıştırır. Komut satırından:

```
python -m dosyamasasi serve                     # uygulamayı başlat
python -m dosyamasasi import "D:\eposta-arsivi" # arşivi içe aktar (ilerleme ekranda görünür)
python -m dosyamasasi import "D:\arsiv" --no-llm   # yalnızca kaydet ve aranabilir yap
python -m dosyamasasi sync                      # Outlook'u bir kez eşitle
python -m dosyamasasi status
```

Gerçek hesaplara dokunmadan denemek için `python scripts/demo.py` çalıştırın. Komut kurgusal verilerle bir
deneme kurulumu açar: http://127.0.0.1:8766

**Yükleyicilerin derlenmesi:** `main` dalına yapılan her gönderimde GitHub Actions testleri çalıştırır,
Windows kurulum dosyasını (PyInstaller + Inno Setup) ve Mac `.dmg` dosyasını derler, derlenen uygulamayı
açıp çalıştığını doğrular. `v0.1.0` gibi bir etiket gönderildiğinde dosyalar bir GitHub Release'e eklenir.

## E-posta nasıl dosyaya gider?

Uygulama her yeni iletiye sırayla şu adımları uygular:

1. **Kesin kurallar.** Konu satırında ya da metinde büro dosya kodu (`2026/041`) veya Kurum dosya numarası
   geçiyorsa ileti doğrudan o dosyaya gider. Aynı yazışma zincirinden gelen iletiler, aynı konu ve aynı
   muhatapla gelen yanıtlar ve önceki düzeltmelerden öğrenilen adres ve alan adları da kural sayılır.
2. **Aday dosyalar.** Kural sonuç vermezse en olası 3 dosya metin benzerliğiyle seçilir.
3. **Gemini kararı.** Hızlı model (Flash) adaylardan birini seçer, yeni dosya önerir ya da iletiyi
   ilgisiz bulur (bülten, davet vb.). Kararının gerekçesini, tek satırlık bir özeti ve metinde geçen süreleri
   de döndürür.
4. **Eşikler.**
   - Güven %85'in üstündeyse ileti dosyaya kendiliğinden bağlanır.
   - Müvekkil talimatı ya da Kurum yazısı yeni bir iş başlatıyorsa ve güven %90'ın üstündeyse dosya
     kendiliğinden açılır. Böyle açılan dosyalar brifingde **doğrulanmadı** etiketiyle görünür.
   - Diğer tüm kararlar **Onay bekleyenler** kuyruğuna düşer.
5. **Süreler hiçbir zaman onaysız takvime girmez.** Onaylanan süre Outlook takvimine tüm gün etkinliği
   olarak yazılır ve 3 gün önceden hatırlatılır. "15 gün içinde" gibi göreli sürelerde hesaplama kuralı
   gösterilir. Tebliğ tarihi metinde yoksa uygulama bunu açıkça uyarır.

Avukat bir öneriyi onayladığında ya da düzelttiğinde, muhatabın adresi ve alan adı o dosya için öğrenilir.
Aynı kişiden gelen sonraki iletiler artık kuralla bağlanır.

## Birleşme-devralma bildirim modülü

Her dosyada **Bildirim çalışma alanı** (dosya sayfasındaki düğme) Rekabet Kurumu bildirim formunun hazırlanmasını
baştan sona destekler. Çekirdek, [Birleşme ve Devralma Bildirim Asistanı](https://github.com/cdatac/birlesme-bildirim-asistani)
iş mantığıdır (`dosyamasasi/bildirim/core.py`; kaynaklı olgu modeli, bilgi statüleri, çelişkiler, kontrol ve ciro
alternatifleri, koşullu eşik hesabı). O deponun kabul testleri burada da çalışır.

1. **Belgeler:** Müvekkilin gönderdiği PDF, Word, Excel ve e-postalar yüklenir; dosyadaki e-posta ekleri tek tıkla
   eklenir. Taranmış PDF'ler Gemini'ye doğrudan verilir.
2. **Olgular:** Gemini her olguyu sayfa numarası ve birebir alıntıyla çıkarır. Uygulama alıntının o sayfada gerçekten
   geçtiğini ve tutarın alıntıdaki sayıyla örtüştüğünü kendisi kontrol eder; geçmeyenler işaretlenir. Avukat belgeyi
   “İnceledim” diye işaretleyince doğrulanmış olgular *belgeli* olur. Müvekkil/avukat beyanları ayrı statüde eklenir.
3. **Çelişkiler:** Aynı şirket, alan, dönem ve kapsam için farklı değerler kendiliğinden bulunur; avukat hangisinin
   esas alınacağını gerekçesiyle seçer.
4. **Ciro ve kontrol:** Ekonomik bütünlükler, grup içi satış eliminasyonu alternatifleri ve tek/ortak kontrol
   senaryoları olgulardan önerilir. Eşik hesabı **koşullu** gösterilir ve insan incelemesi ister; bildirim tarihi
   hukuk kaydının son doğrulamasından sonraysa sonuç üretilmez (“Eşikleri bugün itibarıyla doğruladım”).
5. **Form:** Kurum'un 11/2/2026 tarihli resmî formu (RG 33165) hazır gelir: 52 soru + 6 ek alanı, Word'ün otomatik
   numaralandırdığı sorular dahil. Gemini her soruyu yalnız olgulara dayanarak yanıtlar; kaynakta olmayan bir rakam
   yanıtı “koşullu”ya düşürür. Formun kendi açıklamasındaki **kısaltılmış kapsam** seçilebilir. Form değişirse yeni
   .docx içe aktarılır.
6. **Kontrol:** Boş/koşullu yanıtlar, kaynaksız rakamlar, belgede bulunmayan alıntılar, çelişkiler, ciro yılı,
   dünya < Türkiye cirosu, pay oranları, incelenmemiş belgeler; isteğe bağlı Gemini tutarlılık denetimi. Başkasının
   doldurduğu bir form (.docx) da aynı kontrolden geçirilebilir.
7. **Çıktılar:** Resmî formun doldurulmuş hâli (çalışma sürümü: statü renkleri ve kaynak tablosu; temiz sürüm) ve
   müvekkile gönderilecek bilgi/belge talep listesi (.docx).

Hukuki sonuç (bildirime tabilik, kontrolün varlığı) üretilmez; nihai değerlendirme ve resmî başvuru avukattadır.

## Geçmiş arşiv

Arşiv klasöründe şu biçimler okunur (alt klasörler dahil, biçimler karışık olabilir):

- `.eml`: libratom, Outlook ya da Thunderbird dışa aktarımı (önerilen biçim)
- `.mbox`: Gmail Takeout, Thunderbird
- `.msg`: `pip install extract-msg` gerekir
- `.pst`: `pip install libpff-python` gerekir. Kurulamıyorsa dosyayı önce libratom ile `.eml`'e çevirin.

Arşiv işlenirken:

- Yinelenen iletiler atlanır, bu yüzden aynı klasörü tekrar içe aktarmak güvenlidir.
- Alıntılar, imzalar ve gizlilik uyarıları temizlenir. Türkçe karakter kodlamaları (windows-1254,
  iso-8859-9) düzeltilir.
- Gemini her ileti için değil, **her yazışma zinciri için bir kez** çağrılır. Bu, arşivi işleme maliyetini
  belirgin biçimde düşürür.
- 180 günden uzun süredir hareket görmeyen işler **arşiv** durumunda açılır. Arşivden süre çıkarılmaz.
- Gemini olmadan içe aktarılan iletiler dosyasız kalır ama Bilgi bankasında aranabilir.

## Yönetici kurulumu

Aşağıdaki değerler uygulamadaki **Bağlantılar → Ayarlar** formuna girilir (aynı değerler `config.toml`
dosyasına da yazılabilir).

### E-posta kaynağı

**Bağlantılar → 1 · E-posta** kartından seçilir (`app.mail_source`):

| Kaynak | Ne gerekir? | Takvim |
|---|---|---|
| `outlook` — bu bilgisayardaki Outlook | Windows'ta **klasik Outlook** açık olmalı. Yönetici izni ya da uygulama kaydı gerekmez. *Yeni Outlook* COM desteklemez. | Onaylanan süreler Outlook takvimine yazılır |
| `microsoft365` — Graph API | Entra ID uygulama kaydı (aşağıda) | Outlook takvimine yazılır |
| `yok` | Yalnızca izlenen klasör kullanılır | Yazılmaz |

- `outlook_store`: Outlook'ta birden fazla posta kutusu varsa okunacak olanın adı (ör. `elif@buro.av.tr`); boşsa varsayılan.
- `sync_folders`: `inbox`, `sentitems` ya da posta kutusu kökünden bir yol (`Gelen Kutusu/Müvekkiller`).
- `watch_folder`: Başka bir aracın `.eml`/`.msg` bıraktığı klasör. Her eşitlemede yeni dosyalar alınır, okunmuş
  dosyalar yeniden okunmaz, son 5 saniyede değişen (yazılmakta olan) dosyalar sonraki tura bırakılır.
  Herhangi bir kaynakla birlikte kullanılabilir.

Outlook bazı kurumlarda başka bir programın postaya eriştiğini bildiren bir güvenlik uyarısı gösterebilir;
bilgisayarda güncel bir virüs koruması varsa bu uyarı genellikle çıkmaz. Kurum ilkesi uyarıyı zorunlu kılıyorsa
BT, Outlook'un *Programlı Erişim* ayarından Dosya Masası'na izin verebilir.

### Müvekkil profilleri (Outlook klasörleri) — Outlook-Sync aracından geçiş

Büronun PowerShell tabanlı *Outlook Yerel Yazışma Senkronizasyon Aracı* (`sync-outlook.ps1`) Dosya Masası'na
taşındı; Görev Zamanlayıcı görevine gerek kalmaz (`manage-schedule.cmd -Action uninstall`).

- **Bağlantılar → Müvekkil profilleri → Outlook-Sync config.json içe aktar**: her profil bir dosyaya bağlanır
  (adla eşleşen dosya yoksa “doğrulanmadı” olarak açılır), `store_name` ve `output_dir` ayarlara aktarılır.
  `ofis-standart-talimat` gibi adında *standart/talimat* geçen profil, yanıt taslaklarında emsal kaynak olarak kullanılır.
- Profil klasörlerinden (alt klasörler dahil) gelen iletiler doğrudan dosyaya bağlanır; avukat bir iletiyi sonradan
  klasöre taşırsa ileti o dosyaya geçer (avukatın elle yaptığı bağlamalar korunur).
- Gelen Kutusu / Gönderilmiş Öğeler için alan adı, e-posta ve anahtar kelime filtreleri (`all` / `any`) aynen çalışır.
  Aracın güvenlik kuralı korunur: filtresiz genel klasör yok sayılır.
- Adında `/` geçen klasörler (ör. `B&D--WhiteCase-Edith/Rialto-AP Moller JV`) ve `Inbox\\Klasör` yazımları desteklenir.
- 14 günden eski iletiler arşiv kipinde işlenir: süre önerisi çıkarılmaz, Gemini özeti yapılmaz.

### Markdown dışa aktarım (NotebookLM)

`export_dir` doluysa her eşitlemeden sonra değişen dosyalar `INDEX.md`, `ALL_THREADS.md`, `threads/`, `attachments/`
olarak yazılır (Outlook-Sync çıktısıyla aynı düzen, klasör adı = profil adı). Yalnızca `.dosyamasasi.json`
listesindeki dosyalar güncellenir/silinir.

### Büro yazışma kuralları ve yanıt taslağı

**Bağlantılar → Büro yazışma kuralları → AGENTS.md içe aktar.** Dosya sayfasındaki **Yanıt taslağı** sekmesi
(ya da kronolojide bir iletinin altındaki bağlantı) kurallara, dosyanın önceki yazışmalarına ve ofis standartları
dosyasına dayanarak üç bölüm üretir: tutarlılık ve risk özeti (kaynak iletiyle), gönderime hazır taslak,
doğrulama uyarısı. Taslak kural tabanlı üslup denetiminden geçer (“uzmanlık”, “discussion”, “,00”,
“VAT (20%)”, “we are available”, “menfaat kontrolü”, “rekabet ekibi”, gizlilik başlığı, hitap/kapanış…).
Taslak gönderilmez; avukat kopyalayıp Outlook'ta kullanır.

### Yapay zekâ sağlayıcıları ve gizlilik

**Bağlantılar → Yapay zekâ ve gizlilik.** İki iş grubu ayrı sağlayıcıya yönlendirilir (`[ai]` bölümü):

| İş grubu | Ne içerir | Önerilen |
|---|---|---|
| `bulk_provider` — toplu işler | e-postayı dosyaya bağlama, özet, süre tespiti, arşiv | `yerel` (Ollama; veri ofisten çıkmaz) |
| `interactive_provider` — avukatın başlattığı | dosyaya soru, yanıt taslağı, olgu çıkarma, bildirim formu | ZDR'li bulut (`claude`, `vertex` ya da `openai` uyumlu uç) |

- **yerel:** Ollama sunucusu (ör. ofisteki Mac mini: `http://macmini.local:11434`), `gemma4:12b` / `gemma4:31b`.
  Sunucuda: `ollama pull gemma4:31b`. Ollama'nın kendi kimlik doğrulaması yoktur; yalnızca ofis ağına açın.
- **openai:** OpenAI uyumlu Chat Completions ucu: Amazon Bedrock (`bedrock-mantle` uç, veri saklama modu `none`),
  Azure OpenAI v1 (`api-key` başlığı otomatik), OpenAI, LM Studio, vLLM.
- **vertex:** Google Cloud Vertex AI (Google ile giriş ya da Vertex AI API anahtarı).
- **claude:** Anthropic Claude, üç yoldan biriyle (`claude_platform`):
  `google` (büronun Google Cloud projesinde Claude; Google ile giriş), `anthropic` (Claude API, API anahtarı),
  `bedrock` (Amazon Bedrock, Bedrock API anahtarı). Varsayılan modeller: toplu işler `claude-haiku-5-5`,
  avukatın işleri `claude-opus-5-5` (en güçlüsü `claude-fable-5-2`). Bölge `claude_region` ile seçilir.
  Sıfır veri saklama ve **Enterprise Frontier Safeguards (EFS)** hesap ya da çalışma alanı düzeyinde açılır;
  EFS'de kötüye kullanım izleme kayıtları büronun kendi bulut deposunda, büronun anahtarıyla tutulur ve
  Anthropic'te insan incelemesi yapılmaz.
  - *Büro kendi hesabıyla kullanıyorsa* (önerilen): başka ayar gerekmez.
  - *Yazılım sağlayıcısının Anthropic hesabı üzerinden sunuluyorsa*: sağlayıcı her büro için bir kullanıcı
    profili oluşturur (`scripts/claude_kullanici_profili.py`) ve `uprof_…` kimliği `claude_user_profile_id`
    alanına girilir. Uygulama bu kimliği her isteğe ekler (Claude API ve Google Cloud'da
    `anthropic-user-profile-id` başlığı, Bedrock'ta gövdedeki `user_profile_id`).
- API anahtarları `config.toml`'a yazılmaz; Windows DPAPI ile şifreli depoda tutulur.
- **Maskeleme** (`mask_cloud`): yerel olmayan sağlayıcıya giden metinde kişi adları (gönderen adlarından), e-posta,
  telefon, T.C. kimlik no (sağlama hanesiyle), IBAN, vergi no ve `mask_terms` ifadeleri yer tutucuya çevrilir,
  yanıtta geri konur. Maskeleme açıkken taranmış belge (görüntü) buluta gönderilmez.
- **Dosya bazında yasak:** dosya sayfasında “Yapay zekâyı kapat”; o dosya aday listelerine, bilgi bankası
  sorularına ve hiçbir yapay zekâ çağrısına girmez (kurallarla dosyaya bağlama sürer).
- **Gönderim kaydı:** her çağrı `ai_log` tablosuna yazılır (zaman, iş, dosya, sağlayıcı, yerel/bulut, karakter, maskelenen öğe).

### Microsoft 365 (Graph API)

Entra ID'de şu sırayla bir uygulama kaydı oluşturun:

1. **Uygulama kayıtları → Yeni kayıt** açın.
2. Platform olarak **Mobil ve masaüstü uygulamaları** seçin, yönlendirme URI'si olarak `http://localhost`
   yazın. Herkese açık istemci olduğu için gizli anahtar gerekmez.
3. Şu API izinlerini (Delegated) ekleyin: `User.Read`, `Mail.Read`, `Calendars.ReadWrite`, `offline_access`.
   Gerekirse yönetici onayı verin.
4. Kiracı kimliğini (tenant ID) ve uygulama (istemci) kimliğini Ayarlar'a girin.

### Gemini Enterprise

1. `google.project_id` alanına büronun Gemini Enterprise / Google Cloud projesini yazın. Projede
   Gemini Enterprise Agent Platform (Vertex AI) API'sinin açık olması gerekir.
2. Kullanıcılara projede model çağırma yetkisi verin (ör. *Vertex AI User* rolü).
3. Giriş yöntemlerinden birini seçin:
   - **`mode = "oauth"` (en kolayı).** Kimlik bilgileri → OAuth istemci kimliği → **Masaüstü uygulaması**
     yolunu izleyin. Çıkan `client_id` ve `client_secret` değerlerini yazın. Kullanıcı Google hesabıyla
     bir kez giriş yapar.
   - **`mode = "wif"` (tek giriş).** IAM → Workforce Identity Federation'da bir havuz ve Entra ID (OIDC)
     sağlayıcısı oluşturun. Sağlayıcının client ID'si `microsoft.client_id` ile aynı olmalı.
     `workforce_pool` ve `workforce_provider` alanlarını doldurun. Bu modda Microsoft girişi Google'a
     federasyonla taşınır ve ikinci bir parola gerekmez.
4. İsteğe bağlı olarak `enterprise_app_id` alanını doldurun. Bu durumda Bilgi bankası, büronun Gemini
   Enterprise uygulamasına bağlı veri kaynaklarında da arar (StreamAssist).

Model kademeleri: `gemini-3.5-flash` sınıflandırma ve arşiv işleme için, `gemini-3.1-pro-preview` kaynaklı
soru-cevap ve birleşme-devralma şeması çıkarımı için kullanılır. İkisi de `config.toml` dosyasından
değiştirilebilir.

### Ekip kullanımı (2–10 kişi)

Varsayılan veritabanı her bilgisayarda ayrı bir SQLite dosyasıdır. Ekip aynı dosyaları görecekse:

1. Büroda ya da GCP'de bir PostgreSQL sunucusu kurun.
2. Her kullanıcının `config.toml` dosyasına `database_url = "postgresql://..."` yazın.
3. `pip install "psycopg[binary]"` komutunu çalıştırın.

Her avukat kendi Outlook hesabıyla bağlanır. Herkesin postası aynı dosyalara dağıtılır.

## Güvenlik

- Uygulama yalnızca `127.0.0.1` üzerinde dinler. Her açılışta yeni bir oturum anahtarı üretilir, böylece
  başka web siteleri yerel API'yi çağıramaz.
- Girişler sistem tarayıcısında PKCE ile yapılır. Parolalar uygulamaya hiç girmez.
- Oturum anahtarları Windows'ta işletim sisteminin DPAPI şifrelemesiyle (yalnızca o Windows kullanıcısı
  açabilir), macOS'ta Anahtar Zinciri'nde saklanır.
- E-postalar, ekler ve veritabanı `~/DosyaMasasi` klasöründe kalır. Gemini'ye yalnızca ilgili iletinin
  metni ve aday dosya özetleri gönderilir.

## Geliştirme

```
pip install -r requirements.txt pytest
python -m pytest -q
```
