"""Hukuk terimleri sözlüğü ve LLM'siz eşleyici (SIRA2 / D8).

Bu modül **tamamen yereldir**: ağa çıkmaz, Ollama'ya dokunmaz, dosya okumaz.
Yalnız iki şey yapar:

* ``TERIMLER`` — dil → {yabancı terim: Türkçe karşılık} sözlüğü (``en, de, fr, ru, ar, zh``).
* ``terms_for(text, lang)`` — metinde geçen terimleri (kaynak terim, Türkçe karşılık)
  çiftleri hâlinde döndürür. Çeviri istemini zenginleştirmek için kullanılır (D9);
  eşleşme saf alt dizgi aramasıdır, model çağrısı yapılmaz.

Sözlük yazılırken yalnız genel hukuk/ticaret terminolojisi kullanıldı; projedeki
sentetik sınav belgeleri (cevap anahtarları) GÖRÜLMEDİ.

Eşleşme kuralları:
    * metin projedeki normalize yardımcısıyla NFC'ye getirilir (NBSP, kontrol karakteri,
      yumuşak tire vb. temizlenir),
    * Latin/Kiril dillerde (``en, de, fr, ru``) büyük-küçük harf duyarsız ``casefold``
      alt dizgi araması, Arapça/Çince'de (``ar, zh``) düz alt dizgi araması yapılır,
    * uzun eşleşme önce gelir (ör. "notice of default" → ihtar, "notice" → bildirim'den önce),
    * aynı Türkçe karşılık sonuçta yalnız bir kez yer alır,
    * bilinmeyen dil → ``[]``.
"""

from __future__ import annotations

import unicodedata

# --------------------------------------------------------------------------- #
# Sözlük
# --------------------------------------------------------------------------- #

#: Desteklenen diller (``terms_for`` yalnız bunları tanır).
DILLER: tuple[str, ...] = ("en", "de", "fr", "ru", "ar", "zh")

#: Büyük-küçük harf duyarsız (casefold) aranan diller; diğerlerinde düz alt dizgi.
_CASEFOLD_DILLER = frozenset({"en", "de", "fr", "ru"})

#: dil → {kaynak terim: Türkçe karşılık}. Anahtarlar küçük harfle yazılıdır.
TERIMLER: dict[str, dict[str, str]] = {
    # ------------------------------------------------------------------ İngilizce
    "en": {
        "force majeure": "mücbir sebep",
        "penalty clause": "cezai şart",
        "liquidated damages": "cezai şart",
        "termination": "fesih",
        "expiration": "sona erme",
        "expiry": "sona erme",
        "notice of default": "ihtar",
        "notification": "bildirim",
        "notice": "bildirim",
        "confidentiality": "gizlilik",
        "damages": "tazminat",
        "compensation": "tazminat",
        "liability": "sorumluluk",
        "default": "temerrüt",
        "default interest": "gecikme faizi",
        "interest on late payment": "gecikme faizi",
        "security": "teminat",
        "suretyship": "kefalet",
        "performance": "ifa",
        "defect": "ayıp",
        "defects": "ayıp",
        "dispute": "uyuşmazlık",
        "disputes": "uyuşmazlık",
        "arbitration": "tahkim",
        "competent court": "yetkili mahkeme",
        "jurisdiction": "yetkili mahkeme",
        "governing law": "uygulanacak hukuk",
        "applicable law": "uygulanacak hukuk",
        "assignment": "temlik",
        "transfer": "devir",
        "power of attorney": "vekaletname",
        "tenant": "kiracı",
        "lessee": "kiracı",
        "landlord": "kiraya veren",
        "lessor": "kiraya veren",
        "seller": "satıcı",
        "vendor": "satıcı",
        "buyer": "alıcı",
        "purchaser": "alıcı",
        "delivery": "teslim",
        "payment": "ödeme",
        "entry into force": "yürürlük",
        "effective date": "yürürlük",
        "addendum": "ek protokol",
        "supplementary agreement": "ek protokol",
        "rights and obligations of the parties": "tarafların hak ve yükümlülükleri",
        "rights and obligations": "tarafların hak ve yükümlülükleri",
        "just cause": "haklı neden",
        "good cause": "haklı neden",
        "receivable": "alacak",
        "receivables": "alacak",
        "debtor": "borçlu",
        "creditor": "alacaklı",
        # D14b — kapanış sözlük ekleri (genel hukuk terminolojisi).
        "exclusive jurisdiction": "münhasır yetki",
        "letter of appointment": "atama mektubu",
        "registered owner": "kayıtlı malik",
        "registered proprietor": "kayıtlı malik",
        "counterparty": "karşı taraf",
        "counterpart": "nüsha",
    },
    # ------------------------------------------------------------------- Almanca
    "de": {
        "höhere gewalt": "mücbir sebep",
        "vertragsstrafe": "cezai şart",
        "konventionalstrafe": "cezai şart",
        "kündigung": "fesih",
        "vertragsende": "sona erme",
        "ablauf des vertrages": "sona erme",
        "mahnung": "ihtar",
        "abmahnung": "ihtar",
        "mitteilung": "bildirim",
        "benachrichtigung": "bildirim",
        "anzeige": "bildirim",
        "vertraulichkeit": "gizlilik",
        "geheimhaltung": "gizlilik",
        "schadensersatz": "tazminat",
        "schadenersatz": "tazminat",
        "haftung": "sorumluluk",
        "verzugszinsen": "gecikme faizi",
        "verzugszins": "gecikme faizi",
        "schuldnerverzug": "temerrüt",
        "verzug": "temerrüt",
        "sicherheitsleistung": "teminat",
        "sicherheit": "teminat",
        "bürgschaft": "kefalet",
        "erfüllung": "ifa",
        "sachmangel": "ayıp",
        "mangel": "ayıp",
        "streitigkeit": "uyuşmazlık",
        "streitigkeiten": "uyuşmazlık",
        "schiedsverfahren": "tahkim",
        "schiedsgericht": "tahkim",
        "zuständiges gericht": "yetkili mahkeme",
        "gerichtsstand": "yetkili mahkeme",
        "anwendbares recht": "uygulanacak hukuk",
        "anwendbarem recht": "uygulanacak hukuk",
        "abtretung": "temlik",
        "zession": "temlik",
        "übertragung": "devir",
        "vollmacht": "vekaletname",
        "mieter": "kiracı",
        "vermieter": "kiraya veren",
        "verkäufer": "satıcı",
        "käufer": "alıcı",
        "lieferung": "teslim",
        "zahlung": "ödeme",
        "inkrafttreten": "yürürlük",
        "in kraft treten": "yürürlük",
        "nachtragsvereinbarung": "ek protokol",
        "ergänzungsvereinbarung": "ek protokol",
        "nachtrag": "ek protokol",
        "rechte und pflichten der parteien": "tarafların hak ve yükümlülükleri",
        "rechte und pflichten": "tarafların hak ve yükümlülükleri",
        "wichtiger grund": "haklı neden",
        "forderung": "alacak",
        "schuldner": "borçlu",
        "gläubiger": "alacaklı",
        # D14b — kapanış sözlük ekleri (bitişik/ayrık biçim birlikte).
        "ausschließlicher gerichtsstand": "münhasır yetki",
        "ausschließliche gerichtsstand": "münhasır yetki",  # "der ausschließliche Gerichtsstand"
        "ausschliesslicher gerichtsstand": "münhasır yetki",
        "ernennungsschreiben": "atama mektubu",
        "eingetragener eigentümer": "kayıtlı malik",
        "eingetragene eigentümer": "kayıtlı malik",  # "der eingetragene Eigentümer"
        "gegenpartei": "karşı taraf",
        "ausfertigung": "nüsha",
    },
    # ----------------------------------------------------------------- Fransızca
    "fr": {
        "force majeure": "mücbir sebep",
        "clause pénale": "cezai şart",
        "résiliation": "fesih",
        "résolution": "fesih",
        "terme du contrat": "sona erme",
        "expiration": "sona erme",
        "mise en demeure": "ihtar",
        "notification": "bildirim",
        "avis": "bildirim",
        "confidentialité": "gizlilik",
        "dommages-intérêts": "tazminat",
        "dommages et intérêts": "tazminat",
        "indemnisation": "tazminat",
        "responsabilité": "sorumluluk",
        "intérêts de retard": "gecikme faizi",
        "intérêt de retard": "gecikme faizi",
        "demeure": "temerrüt",
        "défaillance": "temerrüt",
        "sûreté": "teminat",
        "garantie": "teminat",
        "cautionnement": "kefalet",
        "exécution": "ifa",
        "vice caché": "ayıp",
        "défaut": "ayıp",
        "vice": "ayıp",
        "litige": "uyuşmazlık",
        "différend": "uyuşmazlık",
        "arbitrage": "tahkim",
        "tribunal compétent": "yetkili mahkeme",
        "juridiction compétente": "yetkili mahkeme",
        "droit applicable": "uygulanacak hukuk",
        "loi applicable": "uygulanacak hukuk",
        "cession de créance": "temlik",
        "cession": "temlik",
        "transfert": "devir",
        "procuration": "vekaletname",
        "locataire": "kiracı",
        "preneur": "kiracı",
        "bailleur": "kiraya veren",
        "vendeur": "satıcı",
        "acheteur": "alıcı",
        "livraison": "teslim",
        "paiement": "ödeme",
        "entrée en vigueur": "yürürlük",
        "avenant": "ek protokol",
        "protocole additionnel": "ek protokol",
        "droits et obligations des parties": "tarafların hak ve yükümlülükleri",
        "droits et obligations": "tarafların hak ve yükümlülükleri",
        "motif légitime": "haklı neden",
        "juste motif": "haklı neden",
        "créance": "alacak",
        "débiteur": "borçlu",
        "créancier": "alacaklı",
        # D14b — kapanış sözlük ekleri.
        "compétence exclusive": "münhasır yetki",
        "lettre de nomination": "atama mektubu",
        "propriétaire inscrit": "kayıtlı malik",
        "contrepartie": "karşı taraf",
        "exemplaire": "nüsha",
    },
    # -------------------------------------------------------------------- Rusça
    # Çekim gövdeleri: "непреодолим" → непреодолимой силы, "неустойк" → неустойки vb.
    "ru": {
        "непреодолим": "mücbir sebep",
        "форс-мажор": "mücbir sebep",
        "неустойк": "cezai şart",
        "расторжени": "fesih",
        "прекращени": "sona erme",
        "истечени": "sona erme",
        "предупреждени": "ihtar",
        "претензи": "ihtar",
        "уведомлени": "bildirim",
        "извещени": "bildirim",
        "конфиденциальн": "gizlilik",
        "возмещени": "tazminat",
        "компенсаци": "tazminat",
        "ответственн": "sorumluluk",
        "проценты за просрочку": "gecikme faizi",
        "процентов за просрочку": "gecikme faizi",
        "просрочк": "temerrüt",
        "обеспечени": "teminat",
        "залог": "teminat",
        "поручительств": "kefalet",
        "порук": "kefalet",
        "исполнени": "ifa",
        "недостат": "ayıp",
        "дефект": "ayıp",
        "спор": "uyuşmazlık",
        "разногласи": "uyuşmazlık",
        "арбитраж": "tahkim",
        "третейск": "tahkim",
        "компетентный суд": "yetkili mahkeme",
        "подсудност": "yetkili mahkeme",
        "применимое право": "uygulanacak hukuk",
        "применимого права": "uygulanacak hukuk",
        "уступк": "temlik",
        "цесси": "temlik",
        "передач": "devir",
        "доверенност": "vekaletname",
        "арендатор": "kiracı",
        "арендодател": "kiraya veren",
        "продавец": "satıcı",
        "покупател": "alıcı",
        "поставк": "teslim",
        "платёж": "ödeme",
        "платеж": "ödeme",
        "оплат": "ödeme",
        "вступлени в силу": "yürürlük",
        "вступает в силу": "yürürlük",
        "дополнительн": "ek protokol",
        "права и обязанности сторон": "tarafların hak ve yükümlülükleri",
        "уважительн": "haklı neden",
        "дебиторская задолженность": "alacak",
        "требовани": "alacak",
        "должник": "borçlu",
        "кредитор": "alacaklı",
        # D14b — kapanış sözlük ekleri (çekim gövdesi + tam biçim).
        "исключительная подсудность": "münhasır yetki",
        "исключительную подсудность": "münhasır yetki",
        "письмо о назначении": "atama mektubu",
        "зарегистрированный собственник": "kayıtlı malik",
        "контрагент": "karşı taraf",
        "экземпляр": "nüsha",
    },
    # ------------------------------------------------------------------- Arapça
    # "ال"li ve "ال"siz biçim birlikte yazıldı (ikisi de alt dizgi olarak bulunur).
    "ar": {
        "القوة القاهرة": "mücbir sebep",
        "قوة قاهرة": "mücbir sebep",
        "الشرط الجزائي": "cezai şart",
        "شرط جزائي": "cezai şart",
        "الفسخ": "fesih",
        "فسخ": "fesih",
        # D10 canlı ölçümünde görüldü: sözleşme feshi için "إنهاء العقد" biçimi de geçiyor.
        "إنهاء العقد": "fesih",
        "فسخ العقد": "fesih",
        "الانتهاء": "sona erme",
        "انتهاء": "sona erme",
        "الإنذار": "ihtar",
        "إنذار": "ihtar",
        "الإشعار": "bildirim",
        "إشعار": "bildirim",
        "الإخطار": "bildirim",
        "إخطار": "bildirim",
        "السرية": "gizlilik",
        "سرية": "gizlilik",
        "التعويض": "tazminat",
        "تعويض": "tazminat",
        "المسؤولية": "sorumluluk",
        "مسؤولية": "sorumluluk",
        "المسئولية": "sorumluluk",
        "مسئولية": "sorumluluk",
        "فوائد التأخير": "gecikme faizi",
        "فائدة تأخير": "gecikme faizi",
        "التأخر في التنفيذ": "temerrüt",
        "مماطلة": "temerrüt",
        "الضمان": "teminat",
        "ضمان": "teminat",
        "الكفالة": "kefalet",
        "كفالة": "kefalet",
        "التنفيذ": "ifa",
        "تنفيذ": "ifa",
        "وفاء": "ifa",
        "العيوب": "ayıp",
        "عيب": "ayıp",
        "النزاع": "uyuşmazlık",
        "نزاع": "uyuşmazlık",
        "التحكيم": "tahkim",
        "تحكيم": "tahkim",
        "المحكمة المختصة": "yetkili mahkeme",
        "محكمة مختصة": "yetkili mahkeme",
        "القانون الواجب التطبيق": "uygulanacak hukuk",
        "القانون المطبق": "uygulanacak hukuk",
        "الحوالة": "temlik",
        "حوالة": "temlik",
        "الإحالة": "temlik",
        "النقل": "devir",
        "نقل": "devir",
        "التوكيل": "vekaletname",
        "توكيل": "vekaletname",
        "وكالة": "vekaletname",
        "المستأجر": "kiracı",
        "مستأجر": "kiracı",
        "المؤجر": "kiraya veren",
        "مؤجر": "kiraya veren",
        "البائع": "satıcı",
        "بائع": "satıcı",
        "المشتري": "alıcı",
        "مشتري": "alıcı",
        "التسليم": "teslim",
        "تسليم": "teslim",
        "الدفع": "ödeme",
        "دفع": "ödeme",
        "سداد": "ödeme",
        "دخول حيز التنفيذ": "yürürlük",
        "سريان": "yürürlük",
        "الملحق": "ek protokol",
        "ملحق": "ek protokol",
        "حقوق والتزامات الطرفين": "tarafların hak ve yükümlülükleri",
        "سبب مشروع": "haklı neden",
        "المستحقات": "alacak",
        "مستحقات": "alacak",
        "المدين": "borçlu",
        "مدين": "borçlu",
        "الدائن": "alacaklı",
        "دائن": "alacaklı",
    },
    # -------------------------------------------------------------------- Çince
    "zh": {
        "不可抗力": "mücbir sebep",
        "违约金": "cezai şart",
        "解除": "fesih",
        "终止": "sona erme",
        "期满": "sona erme",
        "催告": "ihtar",
        "通知": "bildirim",
        "保密": "gizlilik",
        "赔偿": "tazminat",
        "责任": "sorumluluk",
        "迟延履行": "temerrüt",
        "逾期利息": "gecikme faizi",
        "迟延利息": "gecikme faizi",
        "担保": "teminat",
        "保证": "kefalet",
        "履行合同": "ifa",
        "瑕疵": "ayıp",
        "缺陷": "ayıp",
        "争议": "uyuşmazlık",
        "仲裁": "tahkim",
        "管辖法院": "yetkili mahkeme",
        "有管辖权的法院": "yetkili mahkeme",
        "适用法律": "uygulanacak hukuk",
        "债权转让": "temlik",
        "移转": "devir",
        "授权委托书": "vekaletname",
        "委托书": "vekaletname",
        "承租人": "kiracı",
        "出租人": "kiraya veren",
        "卖方": "satıcı",
        "出卖人": "satıcı",
        "买方": "alıcı",
        "买受人": "alıcı",
        "交付": "teslim",
        "付款": "ödeme",
        "支付": "ödeme",
        "生效": "yürürlük",
        "补充协议": "ek protokol",
        "双方的权利和义务": "tarafların hak ve yükümlülükleri",
        "权利和义务": "tarafların hak ve yükümlülükleri",
        "正当理由": "haklı neden",
        "应收账款": "alacak",
        "债务人": "borçlu",
        "债权人": "alacaklı",
    },
}


# --------------------------------------------------------------------------- #
# Metin yardımcıları
# --------------------------------------------------------------------------- #


def _nfc(text: str) -> str:
    """Metni projedeki normalize yardımcısıyla NFC'ye getirir (NBSP, kontrol karakteri temizlenir).

    İçe aktarma FONKSİYON İÇİNDE yapılır: D9'da ``translator_stamper`` bu modülü içe aktaracak,
    modül düzeyinde içe aktarma döngüsel olurdu.
    """
    try:  # pragma: no cover - normal yolda her zaman başarılı
        from src.pdf_engine.translator_stamper import normalize_text
    except Exception:  # normalize yardımcısı yüklenemezse (ör. pymupdf yok) yalnız NFC
        return unicodedata.normalize("NFC", text or "")
    return normalize_text(text)


def _casefold_lu_mu(lang: str) -> bool:
    return lang in _CASEFOLD_DILLER


# --------------------------------------------------------------------------- #
# Eşleştirici
# --------------------------------------------------------------------------- #


def terms_for(text: str, lang: str, max_terms: int = 25) -> list[tuple[str, str]]:
    """Metinde geçen hukuk terimlerini ``(kaynak terim, Türkçe karşılık)`` çiftleri olarak döndürür.

    * Metin NFC'ye normalize edilir; Latin/Kiril dillerde büyük-küçük harf duyarsız
      ``casefold`` alt dizgi araması, Arapça/Çince'de düz alt dizgi araması yapılır.
    * Uzun eşleşme önce gelir (ör. "notice of default" → ihtar, sonra "notice" → bildirim).
    * Aynı Türkçe karşılık sonuçta bir kez yer alır.
    * Bilinmeyen dil, boş metin ya da ``max_terms <= 0`` → ``[]``.
    * Model çağrısı yapılmaz; fonksiyon saf ve hızlıdır.
    """
    if not isinstance(lang, str) or lang not in TERIMLER:
        return []
    if not isinstance(text, str) or not text.strip():
        return []
    if max_terms is None or max_terms <= 0:
        return []

    sozluk = TERIMLER[lang]
    kucult = _casefold_lu_mu(lang)
    metin = _nfc(text)
    if kucult:
        metin = metin.casefold()

    eslesenler: list[str] = []
    for kaynak in sozluk:
        aranan = kaynak.casefold() if kucult else kaynak
        if aranan and aranan in metin:
            eslesenler.append(kaynak)

    # Uzun eşleşme önce; eşit uzunlukta sözlük sırası korunur (sorted kararlı).
    eslesenler.sort(key=len, reverse=True)

    sonuc: list[tuple[str, str]] = []
    gorulen: set[str] = set()
    for kaynak in eslesenler:
        turkce = sozluk[kaynak]
        if turkce in gorulen:
            continue
        gorulen.add(turkce)
        sonuc.append((kaynak, turkce))
        if len(sonuc) >= max_terms:
            break
    return sonuc


def desteklenen_dil(lang: str) -> bool:
    """Dilin sözlükte olup olmadığını söyler (``terms_for`` ile aynı kural)."""
    return isinstance(lang, str) and lang in TERIMLER
