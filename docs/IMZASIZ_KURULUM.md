# İmzasız kurulum dosyası: dosya denetimi, Windows uyarısı ve güncelleme

EKLE'nin kurulum dosyası (`EKLE_Kurulum_1.0.exe`) **dijital imzalı değildir**; kod imzalama sertifikası alınmamıştır.
Bu yüzden Windows ilk çalıştırmada uyarı gösterebilir. Uyarı, yayıncının Windows tarafından doğrulanamadığını söyler.
Dosyayı yalnız [EKLE'nin sürüm sayfasından](https://github.com/enesoz14/ekle/releases/latest) indirin.

## 1. Dosyayı denetleyin (çalıştırmadan önce, önerilir)

Her dosyanın bir "parmak izi" vardır (SHA-256 özeti). EKLE'nin yayımladığı dosyanın özeti sürüm sayfasında ve aynı
sayfadaki `latest.json` dosyasının `sha256` satırında yazar.

1. İndirdiğiniz klasörü açın.
2. Klasörün boş bir yerine sağ tıklayıp **Terminalde Aç** seçin.
3. Şunu yazıp Enter'a basın:

```powershell
Get-FileHash .\EKLE_Kurulum_1.0.exe -Algorithm SHA256
```

Çıkan `Hash` değeri sürüm sayfasındaki özetle aynı olmalıdır (büyük ya da küçük harf fark etmez).

Aynı değilse dosyayı **çalıştırmayın**; silip yeniden indirin. Yine aynı değilse
[bize bildirin](https://github.com/enesoz14/ekle/issues).

## 2. "Windows bilgisayarınızı korudu" uyarısı

1. Penceredeki **Ek bilgi** yazısına tıklayın.
2. Yayımcı "Bilinmeyen yayımcı" görünür; dosya imzasız olduğu için bu beklenir.
3. **Yine de çalıştır** düğmesine tıklayın.

İş yeri bilgisayarında bu düğme çıkmıyorsa bilgi işlem sorumlunuza danışın.

## 3. Virüs programı uyarırsa

İmzasız ve yeni programlar bazen yanlışlıkla zararlı sayılır. Uyarı görürseniz:

1. Önce yukarıdaki denetimi yapın. Özet aynı değilse dosyayı silin.
2. Özet aynıysa bile uyarıyı yok saymak zorunda değilsiniz. Emin değilseniz kurmayın ve
   [bize bildirin](https://github.com/enesoz14/ekle/issues). Müvekkil bilgisi yazmayın.

Virüs korumanızı kapatmanız gerekmez.

## Mac'te

Mac dosyasının (`EKLE_1.0_mac.dmg`) da Apple'a kayıtlı imzası yoktur. Dosyayı denetlemek için Terminal'de şunu
çalıştırıp sonucu sürüm sayfasındaki Mac özetiyle karşılaştırın:

```bash
shasum -a 256 ~/Downloads/EKLE_1.0_mac.dmg
```

İlk açılışta "EKLE açılmadı" uyarısı çıkarsa **Bitti**'ye basın. Sonra **Sistem Ayarları → Gizlilik ve Güvenlik**
sayfasının altında EKLE satırındaki **Yine de Aç**'a basın. EKLE Mac'te kendini güncellemez. Aşağıdaki bölümler
Windows içindir.

## 4. Kurulum ne yapar?

- Yalnız sizin kullanıcınız için kurar. Sihirbazda "tüm kullanıcılar" seçilirse yönetici onayı istenir.
- Eksikse Ollama ve Tesseract OCR programlarını, kendi yayıncılarından indirip kurmayı önerir. İnternet gerekir.
- Yapay zekâ modelleri EKLE ilk açıldığında indirilir.
- Dilekçeniz ve müvekkil belgeleriniz hiçbir adımda dışarı gönderilmez.

## 5. Güncelleme

- EKLE açılışta yeni sürüm olup olmadığına bakar. Bunun için yalnız sürüm sayfasındaki
  `https://github.com/enesoz14/ekle/releases/latest/download/latest.json` dosyasını okur. Sizden hiçbir veri
  gönderilmez.
- Yeni sürüm varsa size sorar. Onaylarsanız kurulum dosyasını indirir ve özetini `latest.json` içindeki değerle
  kendisi karşılaştırır. Aynı değilse dosyayı siler ve güncellemeyi iptal eder.
- Denetimi **EKLE Hakkında** penceresinden kapatabilirsiniz.
- İsterseniz yeni sürümü sürüm sayfasından kendiniz indirip yukarıdaki gibi denetleyerek de kurabilirsiniz.
  Güncelleme ayarlarınızı silmez.
