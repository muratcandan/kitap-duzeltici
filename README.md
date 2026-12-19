# Kitap Düzeltici

ABBYY FineReader ile PDF'ten üretilmiş Türkçe EPUB dosyalarındaki OCR hatalarını,
**kitabın yapısını (CSS, resim, bölüm, içindekiler) bozmadan** düzelten masaüstü uygulaması.
Windows ve macOS'ta çalışır.

## Neden bu yaklaşım?

300 sayfalık bir kitabı baştan sona bir dil modeline okutmak pahalı ve yavaştır.
Bu uygulama önce **yerel bir Türkçe sözlükle** (spylls + Hunspell `tr_TR`) tarama yapar,
sadece gerçekten şüpheli kelimeleri bağlamıyla birlikte modele gönderir.

Tipik bir 300 sayfalık romanda:

| Ölçüt | Değer |
|---|---|
| Kelime | ~90.000 |
| Yerel sözlükle elenen | ~%97 |
| OCR modeliyle yerelde düzeltilen | ~%60–80 (0 token) |
| LLM'e giden benzersiz bağlam | ~200–600 |
| API isteği | ~35–45 |
| Token (giriş/çıkış) | ~50.000 / ~10.000 |
| Süre (Gemini Flash-Lite) | 1–3 dakika |
| Maliyet | birkaç kuruş |

İkinci kez çalıştırdığınızda aynı hatalar SQLite önbelleğinden gelir: **0 token**.

## OCR karışıklık modeli (yerel, ücretsiz)

ABBYY FineReader'ın Türkçede en sık yaptığı hatalar `core/ocr_confusions.py` içinde
ağırlıklı bir karışıklık grafiği olarak tanımlı:

| Aile | Örnek |
|---|---|
| Noktalı/noktasız harf | `kıtap → kitap`, `kisi → kişi`, `ogretmen → öğretmen` |
| Dikey çizgi ailesi | `k1tap → kitap`, `geIiyor → geliyor`, `Iki → İki` |
| Şekil benzerliği | `Fandarma → Jandarma`, `kadm → kadın`, `gosterdi → gösterdi` |
| t + ı → h | `tıbbi → hbbi`, `tıraş → hraş`, `tıkanık → hkanık` |
| Rakam-harf | `kad1n → kadın`, `Y1L → YIL` |
| r/ı ↔ n/m | `kanarmıştı → kararmıştı` |

Sözlükte bulunmayan bir kelime için **tek** geçerli aday varsa düzeltme modeli hiç
çağırmadan uygulanır. Birden fazla aday varsa aday listesi modele "ipucu" olarak
gönderilir; bu hem doğruluğu artırır hem token sayısını düşürür.

Güvenlik kuralları:

* Büyük harf sınıfı korunur (`B1R → BIR`, asla `BiR`).
* Kodlar dokunulmadan bırakılır: `F16`, `MP3`, `B2B`, `1990`.
* `B1R` / `Y1L` gibi ALL-CAPS rakamlı kelimelerde `I` mi `İ` mi belirsiz olduğu için
  karar modele bırakılır.
* Kelimenin içine yayılan `<i>`/`<span>` etiketleri korunur:
  `k1ta<span>bı</span> → kita<span>bı</span>`.

## Başlatma

* **macOS:** `Kitap Düzeltici.app` dosyasına çift tıklayın (menü çubuğunda
  uygulama adı görünür).
* **Terminal:** `.venv/bin/python main.py`
* **Windows:** `.venv\Scripts\python main.py`

## Kurulum

```bash
python3 -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements.txt
```

## Kullanım — masaüstü arayüz

```bash
python main.py
```

1. **Ayarlar** → sağlayıcıyı seç, **API anahtarını yapıştır**. Model alanını boş
   bırakırsanız hesabınızdaki en uygun model otomatik seçilir; istersen
   **Modelleri Getir** ile listeyi görüp kendin seçebilirsin.
2. **Gözat…** ile EPUB seç, ya da **Klasör…** ile bir klasördeki tüm kitapları
   sırayla işle.
3. **Tara (bölümler dahil)** → önce tespit edilen başlıkları onaylayın, ardından
   şüpheli kelimeleri tarayın; hiçbir değişiklik kitaba yazılmaz.
4. **Düzelt ve Kaydet** → önce **önizleme penceresi** açılır, onayladıklarınız
   yazılır ve `kitap_fixed.epub` üretilir.

Uzun süren üç işlemde alt taraftaki ilerleme göstergesi hem tamamlanan yüzdeyi
hem de kalan yüzdeyi gösterir. Düzeltme onay penceresinde **Sıra** menüsünden
kitap/bölüm sırasını koruyabilir, önce kontrol edilmesi gereken düşük güvenli
model önerilerini öne alabilir veya önce en güvenli yerel düzeltmeleri
inceleyebilirsiniz.

Kaynak dosyanın yanına yazılır. Aynı ada sahip eski bir çıktı varsa önce
yedeklenir, sonra dosya **atomik** olarak (geçici dosya + takas) yenilenir;
böylece yarım kalmış EPUB oluşmaz ve Finder/Explorer dosyayı bugünün tarihiyle
gösterir. Bittiğinde açılan penceredeki **Klasörde göster** düğmesi (veya
**Dosya → Çıktıyı klasörde göster**, `Cmd+Shift+R`) çıktıyı seçili olarak açar.

İşlemden önce veya sonra **Oku** düğmesi (ya da **Görünüm → EPUB önizleme…**,
macOS'ta `Cmd+P`, Windows'ta `Ctrl+P`) kitabı uygulamanın içinde açar. Kitabın kendi CSS'i, görselleri ve
içindekiler tablosu kullanılır; düzeltilmiş sürüm varsa iki sürüm arasında
geçiş yapabilirsiniz. Önizleme JavaScript'i kapatır ve yalnızca yerel dosyaları
gösterir.

### Uygulama içi EPUB okuma

**EPUB önizleme** penceresi gerçek XHTML dosyalarını `QWebEngineView` ile
gösterir; metni kopyalamak, görselleri ve kitabın kendi tipografisini görmek
için yeterlidir. Sol taraftaki içindekiler listesinden bölüm seçilir, **Önceki /
Sonraki** ile sırayla okunur. **Okuma görünümü** açıkken yalnızca satır
genişliği, satır aralığı ve görsel boyutları okunaklı hâle getirilir; kitabın
renkleri ve vurguları korunur. QtWebEngine bulunmayan kurulumlarda aynı pencere
sade bir metin görünümüne düşer.

### Kişisel sözlük

**Sözlük** düğmesiyle açılan pencerede iki sekme var:

* **Korunan kelimeler** — özel isim, terim, seri adı. Hiç şüpheli sayılmaz,
  modele gitmez, yanlışlıkla "düzeltilmez" (ör. `Raskolnikov`).
* **Sabit düzeltmeler** — bildiğiniz OCR hataları (`kıtabı → kitabı`,
  `fandarma → jandarma`). 0 token ile uygulanır; büyük/küçük harf sınıfı
  korunur (`FANDARMA → JANDARMA`).

Önizlemede onaylanan model/önbellek düzeltmeleri kitabın yanına
`<kitap-adı>.dictionary.json` dosyasına öğrenilir. Aynı klasördeki
`dictionary.json` seri/yayınevi sözlüğü, uygulamanın genel sözlüğü ise temel
katmandır; daha özel dosyalar önceliklidir.

Sözlük `EpubOcrFixer/user_dictionary.json` dosyasında durur; yedekleyip
başka makineye taşıyabilirsiniz. CLI'da `--user-dict dosya.json` ile farklı
bir dosya kullanabilir, `--no-user-dict` ile kapatabilirsiniz.

### Kara liste (öğrenen ret)

Önizlemede işaretini kaldırdığınız veya güvenlik kontrolünde (Levenshtein)
reddedilen düzeltmeler `rejected` listesine eklenir ve bir daha asla
önerilmez. **Sözlük → Kara liste** sekmesinden tek tek silip yeniden
önerilmesini sağlayabilirsiniz.

### Toplu işlem

**Klasör…** seçtiğinizde klasördeki tüm EPUB'lar (daha önce üretilmiş
`_fixed.epub` dosyaları atlanır) sırayla işlenir. Her kitap kendi çıktı,
rapor ve yedeğini üretir. **Önizleme (kitap başına)** kutusu açıkken her
kitap için onay penceresi açılır; kapatırsanız tüm öneriler otomatik
uygulanır. CLI'da klasör vermek yeterli: `cli.py ./kitaplar/`.

### Yalnızca sözlükle çalışma

Arayüzde **Yalnızca sözlükle düzelt (LLM yok)** veya CLI'da `--local-only`
kullanılabilir. Bu mod kişisel/seri sözlüklerini, Hunspell'i, OCR
karışıklıklarını ve güvenli birleşik-kelime bölmelerini kullanır; belirsiz
kelimeleri olduğu gibi bırakır ve hiçbir model çağrısı yapmaz. `--dry-run`
yalnızca raporlar, çıktı yazmaz; gerçek LLM'siz çıktı için `--local-only`
kullanılmalıdır.

### Rapor ve geri alma

Her işten sonra kitabın yanına iki rapor yazılır:

* `<ad>.rapor.html` — taranan kelime, düzeltme sayısı, kaynak dağılımı ve
  her değişikliğin tablosu (tarayıcıda açılır).
* `<ad>.rapor.csv` — Excel/Sheets'te açılan ham tablo.

**Geri al** düğmesi (veya `cli.py --undo`) son işlemi — toplu işse tüm
kitapları birden — eski hâline döndürür: yedek varsa geri kopyalanır, yoksa
yeni oluşturulan dosya silinir. Kaynak EPUB'a hiçbir zaman dokunulmaz.

### Önizleme ve seçmeli uygulama

"Düzelt ve Kaydet" hiçbir şeyi doğrudan yazmaz. Önce her düzeltme "önce → sonra"
olarak listelenir:

| Sütun | Anlamı |
|---|---|
| Bölüm | Düzeltmenin ait olduğu başlık; soldaki listeden bölüm seçilir |
| Önce / Sonra | Kelimenin kitaptaki hâli ve önerilen hâli |
| Kaynak | `yerel` (0 token), `önbellek`, `model` |
| Adet | Aynı düzeltme o bölümde kaç kez geçiyor |

* Öneriler **bölüm bölüm** gruplanır. Soldaki bölüm kutusunu işaretlemek o
  bölümdeki tüm güvenli önerileri seçer; tekrar tıklamak hepsini bırakır.
* Bir satır seçildiğinde alt panelde **Önce / Sonra** bağlamı, değişen kelime
  kırmızı/yeşil vurguyla görünür.
* **Aynı düzeltmeleri tek satırda topla** açıkken (varsayılan) 300 sayfalık bir
  kitapta liste yüzlerce satır yerine onlarca satır olur; işareti kaldırdığınız
  satırın **tüm tekrarları** atlanır. Kapattığınızda her tekrar ayrı satırdır.
* **Tümünü seç / Hiçbirini seçme**, arama kutusuyla kelime veya bölüm filtreleme.
* Güvenlik kontrolünde elenen öneriler listede görünmez ve seçilemez.
* **Vazgeç** derseniz geçici dizin silinir, kitap dosyanıza hiç dokunulmaz.
* İş bittikten sonra **Fark görünümü** düğmesi orijinal ve düzeltilmiş metni
  yan yana gösterir (sarı: değiştirilen, kırmızı üstü çizili: silinen, yeşil: eklenen).
* **Seçilenleri uygula** dediğinizde yalnızca işaretli olanlar yazılır; bölüm
  yapısı bundan sonra kurulur ve EPUB paketlenir.

### Durdurma

İşlem sürerken alt çubukta **Durdur** düğmesi görünür. Basıldığında:

* Devam eden model isteği ~0,5 saniye içinde kesilir (yanıt beklenmez).
* Geçici çalışma dizini silinir, kitap dosyasına hiç dokunulmaz.
* Toplu işlemde kalan kitaplar atlanır; o ana kadar biten kitaplar korunur.
* Durum çubuğu "Durduruldu" olur ve yeni bir dosya/ayar seçip yeniden
  başlayabilirsiniz.

### Başlık onarımı

Başlıklar önce tamamen yerel kurallarla onarılır: sözlük + OCR karışıklık
aileleri (`I↔1`, `m↔ın`, `t↔ı`, `r+ı↔n/m` …) kullanılır, ücretsizdir ve
gövde metnine dokunmaz. `GiRiŞ`, `KAD1N`, `Tamamlay1c1` gibi kelimeler bu
aşamada düzelir.

**Başlıklarda yapay zeka onarımı** (arayüzde varsayılan açık, CLI'da
`--heading-llm`) yalnızca yerel kuralların çözemediği, OCR sinyali taşıyan
başlık kelimelerini modele sorar. Model yalnızca başlık metnini görür; özel
isimler, noktalama ve satır içi etiketler (`<i>`, `<span>`) korunur. Öneri
kelime sayısını değiştiriyorsa, sözlükte yoksa veya büyük/küçük harf sınıfını
bozuyorsa uygulanmaz. Ek maliyet genellikle birkaç küçük istektir.

### Dipnot ve iç bağlantı onarımı

**Dipnot ve iç bağlantıları onar** (varsayılan açık, CLI'da kapatmak için
`--no-link-fix`) OCR'dan sonra bozulan bağlantıları onarır:

* `href="#fn1"` hedefi varken kimlik `id="footnote-1"` olmuşsa numara eşleşmesiyle
  bağlantı yeniden yazılır.
* Not dosyası bölümleme sırasında taşınmışsa `dosya.xhtml#not` biçimindeki yol
  güncellenir.
* Hedef paragrafın kimliği tamamen kaybolmuşsa yalnızca **tek** ve metni `1. …`
  diye başlayan not bulunursa kimlik eklenir; iki aday varsa tahmin edilmez.
* Onarılan her nota `↩` biçiminde bir **geri dönüş bağlantısı** eklenir.
* Dış bağlantılar (`http`, `mailto`, `tel`), belirsiz hedefler ve yinelenen
  kimlikler değiştirilmez; raporda uyarı olarak görünür.

### Metadata tamamlama

**Metadata tamamla** (varsayılan açık) kutusu eksik başlık, yazar, dil,
tanımlayıcı ve kapak referansını tamamlar; mevcut değerler korunur. Başlık
için önce ilk başlık (h1/h2), yoksa dosya adı kullanılır; yazar bulunamazsa
`Bilinmeyen Yazar` yer tutucusu konur. Kapak görseli yoksa uyarı verilir.

**EPUB 3'e dönüştür (deneysel)** kutusu EPUB 2 kitapları EPUB 3 gezinme
belgesi (nav.xhtml) ile günceller ve OPF sürümünü 3.0 yapar. CLI'da
`--convert-epub3`, kapatmak için `--no-metadata`.

### Kindle önizleme

**Tara (bölümler dahil)** akışındaki bölüm onay penceresi her bölümün kelime sayısını ve tahmini
okuma süresini (200 kelime/dk) gösterir; çubuklar bölümlerin göreli
uzunluğunu görselleştirir. Toplam kelime, toplam süre ve ortalama bölüm
süresi üstte özetlenir. Böylece "zaman left in chapter" özelliğinin nasıl
davranacağını kitaba yazmadan önce görürsünüz.

### Yerel model (Ollama) sihirbazı

**Ollama sihirbazı** düğmesi adım adım rehberlik eder:

1. Ollama kurulu mu? (değilse indirme linki)
2. Sunucu çalışıyor mu? (tek tıkla başlatma)
3. Bir model seçin veya önerilen modellerden birini indirin
   (`qwen2.5:7b`, `llama3.2:3b`, `qwen2.5:14b`)
4. Ayarlar otomatik kaydedilir.

Tamamen ücretsiz ve çevrimdışı çalışır; hiçbir API anahtarı gerekmez.
Düşünme (thinking) modu otomatik kapatılır (`/api/chat` + `think: false`),
bu yüzden `qwen3` gibi modeller bile istek başına ~5-10 saniyede yanıt verir.

### Açık / koyu tema

**Görünüm → Tema** menüsünden üç seçenek vardır:

- **Sistemle aynı** (varsayılan): işletim sisteminin tercihine uyar.
- **Açık tema** / **Koyu tema**: zorla seçer.

Tercih `config.json`'a kaydedilir ve uygulama yeniden başlatıldığında da
korunur. Açık ve koyu temaların ikisi de tablolar, tablar, fark görünümü
ve rapor gibi tüm bileşenleri kapsar. macOS'ta başlık çubuğu da temaya göre
ayarlanır.

**İnternetten ara** düğmesi Open Library (anahtarsız) üzerinde arama yapar;
Google Books anahtarı varsa daha zengin sonuç (açıklama, sayfa sayısı) için
onu kullanır. Seçtiğiniz sonucun başlık/yazar/açıklama/dil bilgisi ve kapak
görseli EPUB'a eklenir. Arama başına ~20 KB, kapak ~100 KB; hiçbir şey
otomatik uygulanmaz, seçiminiz gerekir. Ağ erişimi gerektirir.

### İkinci geçiş (isteğe bağlı)

İlk geçiş her şüpheli kelimeyi ~17 kelimelik kısa bir pencereyle gönderir.
**İkinci geçiş**, ilk geçişte "değişmedi" kalan kelimeleri daha geniş bağlamla
yeniden değerlendirir. Dört seviye vardır:

| Seviye | Bağlam (yarıçap) | En fazla kelime | Yaklaşık istek |
|---|---|---|---|
| Kapalı (varsayılan) | — | — | 0 |
| Kısık | ±10 kelime | 40 | ~2 |
| Orta | ±20 kelime | 150 | ~11 |
| Geniş | ±40 kelime | 300 | ~43 |

- Kelimeler önceliklendirilir: gerçek-kelime karışıklıkları (`r/ı ↔ n/m`)
  önce, sözlük dışı kelimeler sonra.
- Kapsam sınırlıdır; 300 sayfalık bir kitapta bile kaç istek harcanacağı
  önceden kestirilebilir (istek başına ~600 kelime bağlam).
- Geniş seviye en isabetlidir ama yerel (Ollama) modelde yavaştır.

CLI: `--second-pass low|medium|high` (değer verilmezse `high`).
İnce ayar: `--second-pass-radius`, `--second-pass-limit`.

Arka planda bu iki fazlı bir iştir: 1. faz önerileri toplar ve metni
değiştirmeden bırakır, 2. faz yalnızca onaylananları yazar. Bu sayede yanlış bir
"düzeltme" kitaba girmeden yakalanır.

## Kullanım — komut satırı

```bash
# Sadece tara, hiç API'ye gitme
python cli.py kitap.epub --dry-run

# Bağlantı testi
python cli.py --check --provider gemini --key AIza...
python cli.py --check --provider deepseek --key sk-...

# Hesaptaki modelleri listele (önerilen modeli yıldızla işaretler)
python cli.py --list-models --provider gemini --key AIza...

# Düzelt
python cli.py kitap.epub --key AIza... --mode economic

# DeepSeek (OpenAI uyumlu, çok ucuz)
python cli.py kitap.epub --provider deepseek --key sk-...

# Derin mod: r/ı ↔ n/m gibi "sözlükte var ama yanlış" kelimeleri de denetler
python cli.py kitap.epub --key AIza... --mode deep

# Yerel model (Ollama), ücretsiz
python cli.py kitap.epub --provider ollama --model qwen2.5:7b

# İkinci geçiş: kısık / orta / geniş (değer yoksa geniş)
python cli.py kitap.epub --second-pass medium

# Başlıklarda yapay zeka onarımı (yalnızca şüpheli başlık kelimeleri)
python cli.py kitap.epub --provider ollama --model qwen2.5:7b --heading-llm

# Dipnot/iç bağlantı onarımını kapat
python cli.py kitap.epub --no-link-fix
```

## Mimari

```
core/
  epub_io.py        ZIP/OPF/NCX okuma, güvenli paketleme (mimetype ilk + sıkıştırmasız),
                    paket sonrası doğrulama (validate_packaged_epub)
  sanitizer.py      satır sonu tireleme onarımı, sayfa numarası temizliği,
                    bölünmüş <span> birleştirme
  spell_detector.py Türkçe sözlük taraması, özel isim beyaz listesi,
                    rakam-harf tokenları (B1R, Y1L), bağlam penceresi üretimi
  ocr_confusions.py OCR karışıklık grafiği: aday üretimi ve 0 token'lık yerel düzeltme
  chapter_engine.py başlık tespiti, XHTML bölme, content.opf / nav.xhtml / toc.ncx yeniden inşası
  llm_adapter.py    Gemini / Claude / OpenAI / Ollama ortak arayüzü, retry + 429 backoff
  corrector.py      öneri toplama (collect_proposals) / seçilenleri yazma
                    (apply_proposals), toplu istekler, Levenshtein güvenlik kilidi
  user_dictionary.py kişisel sözlük: korunan kelimeler + sabit düzeltmeler
  reporter.py       HTML + CSV rapor üretimi
  diff.py           orijinal/düzeltilmiş metin fark görünümü
  review.py         önerileri bölümlere ayırma + önce/sonra bağlam paneli
  link_fix.py       dipnot/endnote çapaları, eksik kimlikler ve geri dönüş bağlantıları
  backup.py         çıktı yedekleme ve tek tıkla geri alma
  batch.py          klasördeki EPUB'ları sırayla işleme
  paths.py          platforma göre veri klasörü (config, sözlük, yedekler)
                    etiket koruyan cerrahi metin değişimi
  storage.py        SQLite: kelime önbelleği + paket checkpoint'i (kaldığı yerden devam)
  pipeline.py       tüm adımları birleştiren tek giriş noktası (GUI ve CLI bunu kullanır)
ui/
  main_window.py    QThread tabanlı arayüz, sürükle-bırak, iki fazlı iş akışı,
                    toplu işlem, sözlük, geri alma, arka planda sözlük yükleme
  chapter_dialog.py bölüm onay listesi (canlı sayaç)
  proposals_dialog.py bölüm bazlı düzeltme önizlemesi: gruplama, arama, bağlam paneli
  epub_preview_dialog.py uygulama içi EPUB okuyucu (QtWebEngine, JavaScript kapalı)
  dictionary_dialog.py kişisel sözlük yönetimi
  settings_dialog.py sağlayıcı/anahtar/model seçimi
  theme.py          açık/koyu tema (sistem tercihine uyar)
  config_store.py   ayarların kalıcı saklanması (0600)
tests/
  make_sample_epub.py     test kitabı üretir
  run_local_pipeline.py   API'siz tarama testi
  run_e2e_mock.py         sahte LLM ile uçtan uca + önbellek + güvenlik testi
  run_chapter_test.py     bölümleme ve TOC testi
  run_model_list_test.py  model listeleme/otomatik seçim testi
  run_ocr_confusion_test.py OCR modeli + etiket koruma + 0 token testi
  run_preview_test.py     iki fazlı önizleme: yazmama + yalnızca seçileni uygulama
  run_links_review_test.py dipnot onarımı + bölüm bazlı öneri gruplaması
  run_user_dict_test.py   korunan kelime + sabit düzeltme + büyük/küçük harf
  run_batch_test.py       toplu işlem: _fixed atlanır, her kitap işlenir
  run_report_undo_test.py rapor üretimi + yedek geri yükleme + yeni dosya silme
```

### Tasarım kararları

* **`ebooklib` kullanılmıyor.** Doğrudan ZIP + lxml ile sadece metin düğümlerine
  dokunuyoruz; manifest, CSS, resim ve namespace'ler olduğu gibi kalıyor.
* **Sözlükte olmayan kelime** kuralı ekonomik modun temeli: yanlış pozitif neredeyse sıfır.
* **Özel isim beyaz listesi:** kitapta 2+ kez büyük harfle geçen kelimeler modele gitmez.
  Böylece "Raskolnikov" gibi isimler ne token yakar ne de değiştirilir.
* **Tekilleştirme:** aynı kelime 50 kez geçse de 1 kez sorulur; sonuç SQLite'a yazılır.
* **Levenshtein kilidi:** model orijinalden %55'ten fazla uzaklaşan bir kelime dönerse
  değişiklik reddedilir (halüsinasyon koruması).
* **Yerel önce:** sözlük + OCR karışıklık modeli bir kelimeyi tek adayla
  açıklayabiliyorsa model hiç çağrılmaz. Aynı kitap tekrar tarandığında maliyet 0.
* **Bölümleme opsiyonel ve onaylı:** her dosyada tek bölüm varsa dosya yeniden
  adlandırılmaz, sadece içindekiler tamamlanır.

## Kindle notları

* `mimetype` her zaman arşivin ilk girdisi ve sıkıştırılmamış (`ZIP_STORED`) yazılır;
  aksi halde "Send to Kindle" dosyayı bozuk sayar.
* "Bölümde kalan süre" yalnızca `spine` + `nav.xhtml`/`toc.ncx` tutarlıysa doğru çalışır.
  Bölümleme bunu sağlar.
* Bölüm başlığı hiç bulunamazsa uyarı verilir ve süre tahmini dosya bazında kalır.

## Sık karşılaşılan durumlar

| Hata | Sebep / çözüm |
|---|---|
| `invalid x-api-key` | Anahtar `x-api-key` başlığıyla ve doğru proje altında gönderilmeli. Claude için `--check` ile doğrulayın; anahtarı `.env`/ayarlar üzerinden verin, koda gömmeyin. |
| `models/... is not found` | Model adı tam olmalı: `gemini-3.1-flash-lite` (Gemini), `deepseek-chat` (DeepSeek), `claude-3-5-haiku-latest` (Claude), `gpt-4o-mini` (OpenAI). |
| DeepSeek `Authentication Fails` | Anahtar yanlış/eskimiş ya da bakiye yok. `platform.deepseek.com` → API Keys'ten yeni anahtar alın. |
| 429 / kota | `--concurrency` düşürün (varsayılan 4). Uygulama otomatik bekleyip yeniden dener. |
| Kindle "bozuk dosya" | Paketleme doğrulaması bunu yakalar; `--report rapor.json` ile hataları görün. |

## Testler

```bash
python tests/run_local_pipeline.py   # API'siz tarama
python tests/run_e2e_mock.py         # sahte LLM: düzeltme + önbellek + güvenlik
python tests/run_chapter_test.py     # bölümleme + TOC
python tests/run_model_list_test.py  # model listeleme + otomatik seçim
python tests/run_ocr_confusion_test.py  # OCR karışıklıkları + etiket koruma + 0 token
python tests/run_preview_test.py        # önizleme: 1. faz yazmaz, 2. faz seçileni yazar
python tests/run_links_review_test.py   # dipnot onarımı + bölüm bazlı öneri gruplaması
python tests/run_user_dict_test.py       # kişisel sözlük
python tests/run_batch_test.py           # toplu işlem
python tests/run_report_undo_test.py      # rapor + geri alma
python tests/run_second_pass_test.py       # ikinci geçiş
python tests/run_blacklist_test.py          # kara liste
python tests/run_metadata_test.py           # metadata + EPUB 3
python tests/run_cancel_test.py             # Durdur: çıktı yazılmadan iptal

# Hepsi birden:
python tests/run_all.py
```

## Paketleme (isteğe bağlı)

```bash
pip install pyinstaller
# Windows
pyinstaller --noconfirm --windowed --name EpubOcrFixer --add-data "assets;assets" main.py
# macOS
pyinstaller --noconfirm --windowed --name EpubOcrFixer --add-data "assets:assets" main.py
```
