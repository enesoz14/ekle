<h1 align="center">EKLE</h1>

<p align="center"><b>Dilekçenizdeki ekler için belge önerir; onayladıklarınızı sıralar, damgalar ve UYAP'a uygun dosyalar hâline getirir.</b><br>
Avukatlar için, kendi bilgisayarınızda çalışan bir Windows ve Mac uygulaması.</p>

<p align="center">
<a href="https://github.com/enesoz14/ekle/releases/latest"><b>⬇ Windows ve Mac için indir</b></a> ·
<a href="Tan%C4%B1t%C4%B1m/tanitim/EKLE_tanitim.mp4"><b>▶ Tanıtım videosu (46 sn)</b></a>
</p>

[![EKLE tanıtım videosunu izleyin](Tan%C4%B1t%C4%B1m/gorseller/video_kapak.png)](Tan%C4%B1t%C4%B1m/tanitim/EKLE_tanitim.mp4)

> Sürüm 1.0 · Windows 11 (64 bit; Windows 10'da denenmedi) · macOS 13 ve üstü (Intel ve Apple işlemci)

## Ne işe yarar?

Dilekçe bitti, sıra eklere geldi: müvekkilden gelen klasörde `IMG_9921.pdf`, `WhatsApp_Image.jpg`, `tarama_001.pdf`…
Hangisi EK-1, hangisi EK-4?

EKLE dilekçenizi ve klasörü okur, ekler için uygun belgeleri önerir, sağ üst köşeye ek numarasını basar ve dosyaları
hazırlar. Son kararı her zaman siz verirsiniz.

### Ekler için belge önerir

Belgeleri dilekçedeki ek atıflarıyla eşleştirir. Her önerinin yanında güven düzeyi (**Kesin**, **Muhtemel**,
**Kontrol edin**) ve gerekçesi yazar. Tek PDF'te taranmış birden fazla belgeyi ayırır, eğik ve ters taramaları
düzeltmeye çalışır.

![Ek eşleştirme ekranı](Tan%C4%B1t%C4%B1m/gorseller/1_ek_eslestirme.png)

### Ek numaralarını denetler

Atlanan, tekrarlanan ya da sırası kayan ek numarasını bulur ve düzeltmeden önce size sorar.

![Ek numaralandırma denetimi](Tan%C4%B1t%C4%B1m/gorseller/2_numara_denetimi.png)

### Unutulan belgeyi gösterir

Klasörde olup dilekçede geçmeyen belgeleri ayrıca listeler. Tek tıkla yeni ek yapabilirsiniz.

![Yeni ek olarak eklenen konşimento](Tan%C4%B1t%C4%B1m/gorseller/3_unutulan_belge.png)

### Damgalar ve dosyaları hazırlar

Sayfayı biraz küçültüp üstte boşluk açar, ek numarasını kırmızıyla basar. Dört çıktı seçeneği vardır:

- Tıklanabilir fihristli tek PDF
- Her ek için ayrı PDF
- İkisi birden
- UYAP paketi: en fazla 5 dosya, her biri 10 MB'ın altında

![Fihrist ve damgalı ekler](Tan%C4%B1t%C4%B1m/gorseller/4_damgali_cikti.png)

**Okuduğu dosyalar:** PDF, Word (`.docx`, `.doc`), UDF, ODT, RTF, JPG/PNG, e-posta (`.eml`, `.msg`) ve ZIP.

## Gizlilik

- EKLE tek başına kullanıldığında dilekçeniz ve müvekkil belgeleriniz hiçbir sunucuya gönderilmez. Yapay zekâ da
  bilgisayarınızda çalışır ([Ollama](https://ollama.com)).
- İnternet şu işler için kullanılır. Bunlarda dava bilgisi ya da belge gönderilmez:
  - **Güncelleme denetimi:** açılışta GitHub'daki sürüm bilgisi okunur, onaylarsanız yeni kurulum dosyası indirilir.
    "EKLE Hakkında" penceresinden kapatabilirsiniz.
  - **Kurulum indirmeleri:** eksik programlar ve yapay zekâ modelleri kendi yayıncılarından indirilir.
- **İstisna sizin bağladığınız yapay zekâ uygulamasıdır** (aşağıda). Buluttaki bir uygulamayı bağlarsanız belge
  metinleri bilgisayarınızdan çıkar.

## Gerekenler

| | |
|---|---|
| Windows | Windows 11 (64 bit). Windows 10'da denenmedi. |
| Mac | macOS 13 ve üstü, Intel ve Apple işlemci. Yapay zekâ macOS 14 ister ve Intel işlemcide yavaştır; kurmadan da EKLE çalışır. |
| Bellek | En az 16 GB önerilir |
| Disk | Ollama yaklaşık 1,9 GB, yapay zekâ modelleri yaklaşık 6 GB; ayrıca uygulamanın kendisi |
| Güçlü model (isteğe bağlı) | Ek olarak yaklaşık 9 GB |
| Ekran kartı | Zorunlu değil; NVIDIA kart işlemi hızlandırır. Kartsız bilgisayarda yapay zekâ adımları yavaştır |
| Word belgeleri için | Microsoft Word veya LibreOffice (yoksa belge düz metin olarak eklenir) |

## Kurulum

### Windows

1. [Sürümler sayfasından](https://github.com/enesoz14/ekle/releases/latest) `EKLE_Kurulum_1.0.exe` dosyasını indirip
   çalıştırın.
2. Kurulum dosyası dijital imzalı değildir. Windows "Windows bilgisayarınızı korudu" derse **Ek bilgi → Yine de
   çalıştır** deyin. Önce dosyanın size değişmeden ulaştığını denetlemek için:
   [İmzasız kurulum ve dosya denetimi](docs/IMZASIZ_KURULUM.md).
3. Sihirbazda ne kuracağınızı seçin (varsayılan: masaüstü uygulaması ve yapay zekâ uygulaması bağlantısı birlikte).
   Eksik bileşenler işaretli gelir. Tesseract kurulurken Windows yönetici izni isteyebilir.
4. EKLE'yi ilk açtığınızda yapay zekâ modelleri indirilir (boyutu ekranda yazar). İnternet hızına göre uzun
   sürebilir. İndirme takılırsa Başlat menüsünde "Yapay zeka modellerini indir" kısayolu vardır.
5. Dilekçeyi ve belge klasörünü seçin, **Analiz Et**'e basın.

### Mac

1. [Sürümler sayfasından](https://github.com/enesoz14/ekle/releases/latest) `EKLE_1.0_mac.dmg` dosyasını indirip çift
   tıklayın. EKLE simgesini **Applications** klasörünün üstüne sürükleyin ve EKLE'yi **Uygulamalar**'dan açın.
2. EKLE'nin Apple'a kayıtlı imzası yoktur, bu yüzden Mac ilk açılışta durdurur. Uyarıda **Bitti**'ye basın; sonra
   **Sistem Ayarları → Gizlilik ve Güvenlik** sayfasının altında EKLE satırındaki **Yine de Aç**'a basın.
3. EKLE klasör izni isterse **İzin Ver** deyin.
4. Yapay zekâ için EKLE'nin önerdiği **İndir ve kur** düğmesine basın. Ollama kurulur, ardından yaklaşık 6 GB'lık
   modeller iner.
5. Dilekçeyi ve belge klasörünü seçin, **Analiz Et**'e basın.

EKLE Mac'te kendini güncellemez; yeni sürümü buradan indirip eskisinin üzerine sürükleyin. Ayrıntılı adımlar dosyanın
içindeki "ÖNCE BENİ OKU" notundadır.

## İsterseniz yapay zekâ uygulamanızla da çalışır

EKLE'yi Claude Desktop, Cursor veya Claude Code'a bağlayıp işi yazarak yaptırabilirsiniz: *"Ekleri eşleştir, emin
olmadıklarını bana sor."* VS Code, Gemini CLI, Codex / ChatGPT ve Antigravity bağlantıları deneyseldir. Ayrıntı:
[Yapay zekâ uygulamanızla kullanım](docs/MCP_KULLANIM.md).

![Yapay zekâ uygulamasına bağlama penceresi](Tan%C4%B1t%C4%B1m/gorseller/5_yapay_zeka_baglantisi.png)

> [!WARNING]
> Bulutta çalışan bir yapay zekâ uygulaması bağlarsanız, onay verdiğiniz davanın belge metinleri bilgisayarınızdan
> çıkar ve **yurt dışına aktarılabilir**. EKLE bu aktarımdan sorumlu değildir. Aktarımın avukatlık meslek sırrı,
> 6698 sayılı KVKK ve müvekkilinizle sözleşmeniz bakımından uygunluğunu değerlendirmek size aittir. Onay vermezseniz
> belge içeriği paylaşılmaz. Bağlayıcı metin uygulamadaki onay penceresindedir.

## Bilmeniz gerekenler

- Eşleştirme öneridir ve yanılabilir. Başarısı davaya göre çok değişir: bazı davalarda belgelerin çoğunu doğru eke
  bağlar, bazılarında çoğunu sizin seçmeniz gerekir. **Sunmadan önce bütün çıktıları kontrol edin.**
- Yalnız numaralı ek atıfları (`EK-1`, `Ek 2: ...` gibi) işlenir.
- Bu sürümde yerel çeviri yoktur; yabancı dildeki belgeler orijinal hâliyle eklenir. Bağladığınız yapay zekâ
  uygulaması çeviri yapabilir.
- EKLE bağımsız bir uygulamadır; Adalet Bakanlığı veya UYAP ile bağlantısı yoktur.

Görsellerdeki ve videodaki dava, şirketler ve belgeler uydurmadır.

## Geliştiriciler için

Python 3.12, arayüz PyQt6, PDF işlemleri PyMuPDF, yerel yapay zekâ Ollama (`qwen2.5:7b`, `bge-m3`; isteğe bağlı
`qwen2.5:14b`). OCR için [Tesseract](https://github.com/UB-Mannheim/tesseract) gerekir
(`C:\Program Files\Tesseract-OCR`); Türkçe, İngilizce ve yön verisi `tessdata/` klasöründedir.

```powershell
python -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt

.venv\Scripts\python.exe -m src.main           # uygulama
.venv\Scripts\python.exe -m src.mcp_server     # MCP sunucusu (25 araç)
.venv\Scripts\python.exe -m pytest tests -q    # testler
```

- Ollama gerektiren testler mock'lanır ya da sunucu yoksa atlanır. Test verisi `test_data/` altındaki uydurma
  belgelerdir. **Depoya gerçek müvekkil verisi koymayın.**
- **Paket üretme:** ayrıca PyInstaller ve Inno Setup 6 gerekir; `packaging\build.ps1` çalıştırın. Paket değişince
  `.venv\Scripts\python.exe scripts\lisans_topla.py` ile üçüncü taraf lisans dosyasını yenileyin.
- **Kod sözleşmesi:** modüller arası veri yalnız `src/models/schemas.py` modelleriyle taşınır;
  Ollama'ya yalnız `src/ai_local/ollama_client.py` istek atar; dış ağa yalnız `src/updater.py` (GET) çıkar; sayfa
  indeksleri içeride 0 tabanlıdır. Ollama'ya ulaşılamazsa uygulama kural tabanlı yolla çalışmayı sürdürür.

## Geri bildirim

Hata ve önerileriniz için [Issues](https://github.com/enesoz14/ekle/issues) sayfasını veya uygulamadaki
**Geri Bildirim Gönder** düğmesini kullanın. Herkese açık alana müvekkil bilgisi ya da belge yüklemeyin.

## Lisans

EKLE, GNU Affero Genel Kamu Lisansı sürüm 3 ya da sonrası (AGPL-3.0-or-later) ile yayımlanır. © 2026 Enes Özhan.

Pratikte: programı ücretsiz kullanabilir, inceleyebilir, değiştirebilir ve dağıtabilirsiniz. Değiştirilmiş bir
sürümü dağıtır ya da ağ üzerinden başkalarına kullandırırsanız, onun kaynak kodunu da aynı lisansla vermeniz gerekir.

Program **hiçbir garanti verilmeden** sunulur. Tam metin [LICENSE](LICENSE) dosyasındadır; pakete giren üçüncü taraf
bileşenlerin lisansları [UCUNCU_TARAF_LISANSLARI.txt](UCUNCU_TARAF_LISANSLARI.txt) dosyasındadır.
