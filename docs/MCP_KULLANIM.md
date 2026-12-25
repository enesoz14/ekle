# EKLE'yi yapay zekâ uygulamanızla (MCP) kullanmak

EKLE, MCP modunda Claude Desktop, Claude Code, Codex (ChatGPT masaüstü), Antigravity, Cursor, VS Code, Gemini CLI gibi uygulamalara "araç" olarak bağlanır. Bu modda yapay zekâ uygulamanız dilekçeyi ve klasörü EKLE'nin araçlarıyla inceler; eşleştirme, numaralama ve çıktı üretimi yine EKLE'nin kendi motorunda yapılır.

## Verileriniz nereye gider? (önemli)

| Kullandığınız yapay zekâ | Belge metni nereye gider |
|---|---|
| Bilgisayarınızda çalışan yerel model (ör. Ollama/LM Studio ile bağlanan istemci) | Bilgisayardan çıkmaz |
| Bulut tabanlı yapay zekâ (Claude, ChatGPT, Gemini vb.) | Seçtiğiniz sayfaların metni hizmet sağlayıcıya gider |

- Onay vermeden EKLE yalnız **üst bilgi** döner (dosya sayısı, sayfa sayısı vb.); belge adları maskelenir (`belge_001.pdf`), sayfa metni verilmez.
- Metin yalnız istenen sayfalar için ve sayfa başına en çok 2000 karakter olarak verilir; görsel gönderilmez.
- Hangi belgenin hangi sayfası ne zaman verildi, `mcp_gunluk.jsonl` dosyasında kayıtlıdır (metin içermez).
- Avukatlık meslek sırrı ve KVKK bakımından uygunluğu değerlendirmek sizin sorumluluğunuzdadır.
- Onay kaydı, bilgisayarınızdaki kullanıcı profilinde imzalı tutulur; imza anahtarı aynı profildedir. Koruma, yapay zekâ araçlarının onay verememesine yöneliktir; aynı kullanıcıyla çalışan başka bir yerel programa karşı koruma sağlamaz.

## Bağlantı

Sabit komutlar (kurulu klasörden):

- **stdio** (çoğu uygulama): kurulu uygulamada `EKLE.exe` ile aynı klasördeki `EKLE-mcp.exe --mcp`; kaynaktan `python -m src.mcp_server`.
- **Yerel HTTP**: kaynaktan `python -m src.mcp_server --http` → `http://127.0.0.1:47654/mcp` (kapı numarası `EKLE_MCP_PORT` ile
  değiştirilebilir). Yalnız bu bilgisayardan erişilir; dış adres reddedilir.

Claude Desktop / Cursor tarzı yapılandırma parçası (kurulu uygulama için):

```json
{
  "mcpServers": {
    "ekle": {
      "command": "<kurulum klasörü>\\EKLE-mcp.exe",
      "args": ["--mcp"]
    }
  }
}
```

Uygulama bu parçayı sizin için üretir (aşağıdaki "Elle ekleme"); geliştirme ortamında komut `python -m src.mcp_server` olur.
İzinli kök klasörleri `EKLE_MCP_IZINLI_KOKLER` ortam değişkeniyle (`;` ile ayrılmış) kısıtlayabilirsiniz.

### Otomatik kurulum

1. EKLE'yi açın, üst çubuktan **Ayarlar…** düğmesine basın.
2. Listeden yapay zekâ uygulamanızı seçin.
3. **MCP olarak kur** düğmesine basın.

Kurulumdan önce hangi ayar dosyasının değişeceği size gösterilir; onaylarsanız EKLE önce o dosyanın bir yedeğini alır ve içine **yalnız EKLE kaydını** ekler. Uygulamanın diğer ayarlarına dokunulmaz. Kurulumdan sonra yapay zekâ uygulamasını kapatıp yeniden açın.

**Kaldır** düğmesi de yalnız EKLE kaydını siler; dosyanın geri kalanı olduğu gibi kalır.

Listedeki uygulamalar: Claude Desktop, Cursor, VS Code, Gemini CLI, **Codex / ChatGPT**, **Antigravity** ve (komutla bağlanan) Claude Code.
VS Code, Gemini CLI, Codex / ChatGPT ve Antigravity bağlantıları deneyseldir.

**Codex:** Codex CLI, Codex IDE eklentisi ve Codex masaüstü uygulaması aynı ayar dosyasını (`%USERPROFILE%\.codex\config.toml`) okur; tek kurulum üçünde de geçerlidir. EKLE bu TOML dosyasına yalnız `[mcp_servers.ekle]` bölümünü yazar; diğer ayarlarınız ve yorumlarınız aynen kalır. Sonuç doğrulanamazsa (ör. kayıt elle satır içi yazılmışsa) dosyaya dokunulmaz ve elle ekleme istenir. Paketli EKLE'nin ilk açılışı uzun sürebileceği için kayda `startup_timeout_sec = 60` eklenir. Elle ekleme örneği bu bölümün sonundadır.

**ChatGPT masaüstü:** Yayımlanan kaynaklara göre ChatGPT masaüstü uygulaması yerel (stdio) MCP'yi Codex ile aynı ayar dosyası üzerinden kullanır; bu yüzden "Codex / ChatGPT" satırı onu da kapsar. Bu bilgi üçüncü taraf kaynaklara dayanır ve gerçek uygulamayla doğrulanmamıştır; ayrıca Windows'ta yerel araçların bulunduğu ama sohbetlere verilmediğine dair açık bir hata kaydı vardır (OpenAI Codex deposu, #38162). Araçlar sohbette görünmüyorsa uygulamayı tamamen kapatıp açın; sürüyorsa "Elle ekleme" yolunu deneyin. **ChatGPT'nin web sürümü (chatgpt.com) bağlanamaz:** yalnız internetten erişilen adresleri kabul eder, EKLE ise bilerek yalnız bu bilgisayardan erişime açıktır.

**Antigravity:** Google'ın masaüstü kod editörü. Güncel belgeye göre ayar dosyası `%USERPROFILE%\.gemini\config\mcp_config.json`; eski kılavuzlar `%USERPROFILE%\.gemini\antigravity\mcp_config.json` der. EKLE güncel klasör varsa onu, yoksa eskisini kullanır (yalnız `~\.gemini` varsa bu Gemini CLI'dır, Antigravity sayılmaz). Antigravity'de "Manage MCP Servers ▸ View raw config" ekranı gerçek dosya yolunu gösterir; kayıt orada görünmüyorsa o yola elle ekleyin. Kurulumdan sonra Antigravity'yi yeniden başlatın.

```toml
[mcp_servers.ekle]
command = "<kurulum klasörü>\\EKLE-mcp.exe"
args = ["--mcp"]
startup_timeout_sec = 60
```

`CODEX_HOME` ortam değişkeniyle ayar klasörünü taşıdıysanız otomatik kurulum varsayılan klasöre yazar; bu durumda elle ekleyin.

### Kullanım rehberi

Bağlantı kurulunca **"Yapay zekâ ile nasıl kullanılır?"** sayfası açılır: beş adımda ne yazacağınızı gösterir, örnek cümleler **Kopyala** ile alınır. Kurulum sihirbazında bağladıysanız aynı sayfa bitişte açılır. Sonradan **Ayarlar…** ▸ **Nasıl kullanılır?** ile yeniden açabilirsiniz.

### Elle ekleme

Uygulamanız listede yoksa: **Ayarlar…** ▸ **Elle ekleme** ▸ **Kopyala**. Kopyalanan yapılandırmayı uygulamanızın kendi bağlantı ayarlarına yapıştırın.

### Veri onayı

EKLE'de davayı açıp analiz edin, sonra **Ayarlar…** penceresinde **Onayı görüntüle / ver…** düğmesine basın. Onay her dava için bir kez verilir; davanın belgeleri değişirse yeniden istenir. Onayı dilediğiniz zaman geri çekebilirsiniz. Onay yokken yapay zekâ uygulamasına yalnız genel bilgi (dosya ve sayfa sayısı gibi) verilir; belge metni verilmez.

### Adresle bağlantı

Varsayılan olarak **kapalıdır**. Gerekirse **Ayarlar…** ▸ **Adresle bağlantıya izin ver** ile açılır. Açıkken yalnız bu bilgisayardaki uygulamalar bağlanabilir; başka bilgisayarlar bağlanamaz ve yerel bağlantı yalnız EKLE penceresi açık olduğu sürece çalışır.

## Araçlar

Toplam 25 araç vardır.

| Araç | Ne yapar |
|---|---|
| `dava_ac` | Dilekçe + müvekkil klasörüyle davayı açar |
| `dilekce_analiz` | Ek atıflarını, listeyi ve numara tutarlılığını çıkarır; `ek_onerisi` ile kullanıcının "ek önerme yapılsın mı?" yanıtı verilir (şimdilik yalnız numaralı atıflar işlenir) |
| `kararlari_tamamla` | Dilekçede düzeltme/tablo gerekmiyorsa kararları "değişiklik yok" diyerek tamamlar |
| `veri_gonderme_onayi_iste` | Veri gönderme onay DURUMUNU ve sorumluluk reddini gösterir; onayı VERMEZ (onay masaüstü penceresinde verilir) |
| `onay_penceresini_ac` | EKLE masaüstünde onay penceresini açtırır (parametresiz; kimlik/sürüm sunucuda hesaplanır, çıktıda yol/kimlik yok; 30 sn içinde ikinci çağrı yeni pencere açmaz). Onayı VERMEZ: sorumluluk reddini okuyup kutuyu işaretleme kullanıcıya aittir. Dava açık ve klasör taranmış olmalı |
| `klasor_tara`, `tarama_durumu`, `belge_listesi` | Klasördeki belgeleri ve alt belgeleri listeler. **`klasor_tara` arka planda çalışır:** `bekle_sn` (isteğe bağlı, varsayılan 20, en çok 50) içinde biterse tam belge listesini döner; bitmezse hemen `{"durum": "taraniyor", "ilerleme": {islenen, toplam, yuzde, gecen_sn}}` döner (büyük klasörlerde tarama dakikalar sürebilir; istemci zaman aşımına takılmaz). Sonuç için `tarama_durumu` birkaç saniye arayla çağrılır: sürüyorsa yine `taraniyor`, bittiyse `klasor_tara`'nın tam çıktısı, hata olduysa Türkçe hata. Aynı dava için ikinci `klasor_tara` çalışan taramayı yeniden başlatmaz. **Tarama sürerken başka araçlar** "Tarama sürüyor, tarama_durumu ile bekleyin." hatası verir. Onay yokken `ilerleme` içinde dosya adı bulunmaz. Çıktıdaki `okunamayan_dosyalar` eklere alınamayan dosyaları nedeniyle verir (ör. parolalı, bozuk, boş); onay yokken gerçek ad yerine `belge_003.pdf` gibi bir ad yazar. `yazi_tanima_yok_okunamayan_sayisi`, Tesseract kurulu olmadığı için yazısı okunamayan taranmış belgelerin sayısıdır |
| `belge_adi_ver` | Belgeye daha anlamlı ad verir (yalnız kullanıcı veri gönderme onayından sonra) |
| `sayfa_metni` | Yalnız istenen sayfaların metnini verir |
| `ek_eslestir`, `ek_ata`, `ek_belge_degistir`, `acikta_kalanlar` | Eşleştirme, elle atama, belge değiştirme, açıkta kalanlar |
| `hakem_dosyasi` | Kararsız durumları (belge bulunamayan ekler, düşük güvenli eşleşmeler) atıf cümleleri ve adaylarla toplar; karar yapay zekâ + kullanıcıdadır |
| `numaralari_duzelt`, `delil_tablosu_ekle` | Numara düzeltme, delil tablosu (`numaralari_duzelt(delil_tablosu_da=true)` ikisini tek adımda yapar). Dilekçede hiç ek yoksa `delil_tablosu_ekle` çıktısında `uyari` alanı bulunur |
| `delil_ek_dizisi` | Dilekçede hem "Delil N" hem "Ek N" geçiyorsa (`dilekce_analiz`: `delil_ek_birlikte=true`, `delil_ek_sorusu`) bunların **iki ayrı dizi** (`ayri`) mi **tek dizi** (`tek`) mi olduğunu kaydeder; soruyu kullanıcıya siz sorun. `ayri`: Delil dizisi kendi içinde denetlenir (yalnız uyarı, numaraları değiştirilmez, ek listesine girmez); `tek`: Delil N = Ek N. `onayla=true` verilmedikçe uygulanmaz |
| `atif_cevapla` | Dilekçede ek olup olmadığı belirsiz atıflar (yabancı/şüpheli `S<paragraf>.<sıra>`, aday `A<paragraf>.<grup>`) `dilekce_analiz` çıktısındaki `bekleyen_sorular` / `bekleyen_soru_sayisi` alanlarında listelenir (metin yalnız veri gönderme onayından sonra). Soruyu kullanıcıya siz sorun, cevabı `cevaplar=[{kimlik, ek_mi}]` ile verin: araç cevapları işler, askıdaki numara önerisini yeniden hesaplar ve `oneri_duzeltme`, `oneri_askida`, kalan soruları döner. Kısmi cevap olur; geçersiz kimlik tüm çağrıyı reddeder. `onayla=true` verilmedikçe uygulanmaz (deneme) |
| `onceki_son_ek_no_belirle` | Dava ayarı **önceki dilekçenin son ek numarası** (uzun davalarda numaralar dilekçeden dilekçeye ardışık gider; `7` → bu dilekçenin ekleri EK-8'den başlar; `0` = yok). Numara denetimi ve okuma sırasına göre düzeltme önerisi N+1'den başlar, EK-1…EK-N atıfları bu dilekçenin eki sayılmaz (`yabanci_atiflar`'a düşer, sorulur). `dava_ac`'tan sonra ya da analizden sonra, eşleştirmeden ÖNCE çağrılır. `dilekce_analiz` çıktısında `onceki_son_ek_no`, `devam_cevabi` ve (ekler EK-k'dan tutarlı başlıyorsa) `devam_sorusu` bulunur: kullanıcıya sorun; Evet → `son_ek_no=k-1`, Hayır → `son_ek_no=0`. `onayla=true` verilmedikçe uygulanmaz |
| `cevir` | Bu sürümde yerel çeviri yoktur: araç yerel model çalıştırmaz, yönlendirme döner (aşağıdaki "Çeviri" bölümü) |
| `ceviri_bekleyenler`, `ceviri_ver`, `ceviri_geri_al` | Yabancı belgeleri listeler; kendi yapay zekânızın ürettiği Türkçe çeviriyi ilgili eke bağlar; `ceviri_geri_al` yalnız istemci çevirisini geri alır (aşağıdaki "Çeviri" bölümü) |
| `disa_aktar` | Tek PDF / ayrı PDF'ler / ikisi; UYAP sınırı (en çok 5 belge, her biri 10 MB altı). Eşleşen ek/sayfa yoksa "tamamlandı" denmez: çıktıda `uyari` ("Çıkarılacak ek yok: ..."), `uygulandi=false`, `tamamlandi=false` döner. UYAP paket modunda çıktılar alt klasörsüz doğrudan çıktı klasörüne yazılır; dilekçe eklenmişse ayrı PDF olur (5 ek dosyası sınırına girmez): `dilekce_ayri_dosya`, `dilekce_boyut_bayt` ve onay varsa `dilekce_pdf` |

Geri alınamaz sonuç doğuran işlemlerde yapay zekâ uygulamanız önce size sormalıdır.

## Çeviri

Yerel (bilgisayar içi) çeviri **ilk sürümde yoktur**; kalitesi yetersiz bulunduğu için askıya alındı. Yabancı dildeki belgeleri Türkçeye **kendi yapay zekâ uygulamanız** çevirir ve sonucu EKLE'ye `ceviri_ver` ile verir. Akış:

1. `ceviri_bekleyenler`: yabancı dilli (ya da çeviri işaretli) belgeleri ve alt belgeleri listeler (`belge_id`, `alt_belge_id`, `ek_no`, `belge_no`, `dil`, `sayfa_sayisi`, `cevrilmis`). `ek_no` verilirse yalnız o ek. Veri gönderme onayı yokken dosya adı yerine `belge_001.pdf` gibi kimlik döner; metin hiç dönmez.
2. `sayfa_metni`: çevrilecek sayfaların özgün metnini alır (onay gerekir).
3. `ceviri_ver(belge_id, sayfalar=[{"sayfa": 1, "metin": "Türkçe çeviri"}], onayla=false, alt_belge_id=...)`: çeviriyi ilgili ekin eşleşmesine bağlar.

`ceviri_ver` kuralları:

- **Onay şarttır:** müvekkil belgesine dokunduğu için veri gönderme onayı (masaüstü penceresinde verilir) yoksa hata döner; kuru çalışma da dahil.
- **Kuru çalışma varsayılandır:** `onayla=true` verilmedikçe hiçbir şey kaydedilmez, yalnız ne olacağı (alınan sayfa/karakter, eksik sayfalar) anlatılır.
- **Sınırlar:** sayfa başına en çok 8000 karakter, çağrı başına en çok 20 sayfa. Sayfa numaraları belgenin 1 tabanlı sayfalarıdır ve belgenin (alt belgenin) kendi aralığında olmalıdır. Uydurma `belge_id`/`alt_belge_id` reddedilir; belge bir eke eşleşmiş olmalıdır.
- **Parça parça verilebilir:** belgenin tüm sayfaları gelene kadar çeviri bağlanmaz (`tamamlandi=false`, `eksik_sayfalar` listelenir); tamamlanınca bağlanır. Tamponlanan metin yalnız bellekte tutulur.
- **Geri alma:** uygulanan çeviri uygulamanın "Geri Al" yığınına yazılmaz. Çeviriyi kaldırmak için `ceviri_geri_al(belge_id, alt_belge_id=..., onayla=false)` çağrılır: yalnız istemci üretimi (`model="istemci"`) çeviri silinir, yerel/başka çeviriye dokunulmaz. Onay şarttır (kuru çalışma dahil), varsayılan kuru çalışmadır; olmayan çeviri için Türkçe hata döner. Günlüğe yalnız `ceviri_geri_alindi` olayı ve sayılar yazılır.
- **Çıktı sırası ve damga değişmez:** önce Türkçe çeviri, hemen arkasından orijinal (`EK-1 Belge No. 1 TR` → `EK-1 Belge No. 1 Orijinal`); damga sağ üst köşede kırmızıdır. Çeviri gerektirmeyen/çevrilmeyen belge: tek belge `EK-X`, çok belge `EK-X Belge No. n`.
- **İstemci üretimi olarak işaretlenir:** çeviri PDF'inin üst notunda "yapay zekâ destekli, kullanıcı tarafından sağlandı" yazar. Çevirinin doğruluğundan avukat sorumludur; yeminli tercüman çevirisi yerine geçmez.
- **Günlük:** `mcp_gunluk.jsonl` dosyasına yalnız alan/sayfa/karakter sayısı yazılır; çeviri metni yazılmaz. Dönen metin alanları 500 karakterle sınırlıdır.

`cevir` aracı bu sürümde yerel modeli çalıştırmaz; "Bu sürümde yerel çeviri yok; çeviriyi kendi yapay zekânızla yapın: ceviri_bekleyenler → sayfa_metni → ceviri_ver" iletisini döner.

