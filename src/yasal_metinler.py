# Hukuki metin taslaktır: kullanım öncesi hukukçu (kullanıcı) son kez gözden geçirir. Ajanlar metni DEĞİŞTİRMEZ.

"""Kullanıcıya gösterilen hukuki/onay metinleri (SIRA5A A2).

Yalnız sabit metinlerdir; kod içermez. Metinler harfi harfine korunur.
"""
from __future__ import annotations

import hashlib

SORUMLULUK_BASLIGI = "Önemli Uyarı"

SORUMLULUK_REDDI = (
    "MCP modunda EKLE, seçtiğiniz yapay zekâ uygulamasına dilekçenizden ve müvekkil belgelerinizden "
    "metin aktarabilir. Bu uygulama bulutta çalışıyorsa veriler bilgisayarınızdan çıkar ve ilgili "
    "hizmet sağlayıcının koşullarına tabi olur; bu, 6698 sayılı KVKK bakımından yurt içine veya yurt "
    "dışına veri aktarımı sayılabilir. Bu aktarımın avukatlık meslek sırrı, 6698 sayılı KVKK "
    "ve müvekkilinizle aranızdaki sözleşme bakımından uygunluğunu değerlendirmek ve gerekli izinleri "
    "almak tamamen sizin sorumluluğunuzdadır. Mümkünse kimlik bilgilerini maskeleyin ve özel nitelikli "
    "kişisel veri içeren belgeleri paylaşmayın. EKLE geliştiricisi, üçüncü taraf yapay zekâ hizmetlerine "
    "aktarılan verilerin işlenmesinden, saklanmasından, ifşasından ve yapay zekâ çıktılarının "
    "doğruluğundan sorumlu değildir. Üretilen tüm sonuçları sunmadan önce kontrol ediniz."
)



def metin_surumu_hesapla(metin: str) -> str:
    """Metnin sürümü: UTF-8 SHA-256 özetinin ilk 12 hanesi (otomatik; elle numara tutulmaz)."""
    return hashlib.sha256(metin.encode("utf-8")).hexdigest()[:12]


#: Sorumluluk reddi METNİNİN sürümü. Metin değişirse bu değer kendiliğinden değişir; MCP onay kaydı bu sürümle
#: birlikte saklanır ve farklıysa eski onay geçersiz sayılır (yeniden okuyup onaylamak gerekir).
SORUMLULUK_SURUMU = metin_surumu_hesapla(SORUMLULUK_REDDI)

YASAL_METIN_DEGISTI = "Sorumluluk metni güncellendi; devam etmek için metni yeniden okuyup onaylamanız gerekir."

ONAY_KUTUSU = "Okudum, anladım ve onaylıyorum."

ONAY_KAPSAMI = (
    "Onay yalnız bu dava içindir. Klasördeki belgeler değişirse yeniden onay istenir. "
    "Onayı istediğiniz zaman geri çekebilirsiniz."
)

MCP_BILGI_BASLIK = "Yapay zekâ uygulamanızla kullanma (MCP) — bilmeniz gerekenler"

MCP_BILGI_GIRIS = (
    "EKLE'yi bilgisayarınızdaki bir yapay zekâ uygulamasına (ör. Claude, Cursor, VS Code) "
    "bağlayabilirsiniz. Böylece eşleştirme ve adlandırma kararlarında o uygulamanın yapay zekâsından "
    "yardım alırsınız. Bağlantıyı istediğiniz zaman kaldırabilirsiniz."
)

MCP_AVANTAJLAR = (
    "Daha güçlü bir yapay zekâ, ekleri belgelerle daha isabetli eşleştirebilir, alt belgelere daha "
    "anlaşılır adlar verebilir ve dilekçede adı geçmeyen ama işe yarayabilecek belgeleri önerebilir.",
    "Ağır işi yapay zekâ uygulamanız üstlenir; bilgisayarınızın ekran kartına bağlı yavaşlık ortadan kalkar.",
    "Yabancı dildeki belgeleri yapay zekâ uygulamanıza çevirtebilirsiniz.",
    "Sohbet ederek yönlendirebilirsiniz; örneğin “3 numaralı eki şu belgeyle değiştir” diyebilirsiniz.",
    "Yapılan her değişiklik EKLE'de görünür ve geri alınabilir; son karar sizindir.",
)

MCP_DEZAVANTAJLAR = (
    "Yapay zekâ uygulamanız internet üzerinden çalışıyorsa belge metinleri bilgisayarınızdan çıkar ve "
    "o hizmetin koşullarına tabi olur. Bu yüzden metin yalnız her dava için ayrıca vereceğiniz onaydan "
    "sonra paylaşılır; onay vermezseniz yalnız belge ve sayfa sayısı gibi genel bilgiler gider.",
    "Yapay zekâ uygulamanızın aboneliği veya kullanım sınırı gerekebilir; sınır dolarsa iş yarıda kalabilir.",
    "Çok büyük dosyalarda yapay zekâ her sayfayı okuyamaz; metin kısaltılarak ve yalnız gereken sayfalar gönderilir.",
    "Sonucun kalitesi kullandığınız yapay zekâya bağlıdır ve yapay zekâ yanılabilir. Sunmadan önce tüm "
    "sonuçları kontrol edin.",
)

MCP_BILGI_NOTU = (
    "Bilgisayarınızda çalışan, internete bağlanmayan bir yapay zekâ uygulaması kullanırsanız veriler "
    "bilgisayarınızdan çıkmaz."
)
