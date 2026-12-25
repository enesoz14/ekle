"""MCP araçları: dış istemcinin çağırdığı işlevler.

Tüm araçlar dava işlemlerini YALNIZ `CaseSession` üzerinden yürütür (UI'ya dokunulmaz).
Araç çıktıları JSON dostu sözlüklerdir; girdi/ön koşul hataları `AracHatasi` ile Türkçe
mesaj olarak istemciye döner (istemci ``isError`` olarak görür).

Not: Bu modül `src.ui` içe aktarmaz (mimari bekçi kuralı).
"""

from __future__ import annotations

import logging
import os
import re
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Callable, Optional

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from src import features, yasal_metinler
from src.gunluk_maske import gizli_hata
from src.models.schemas import (
    DELIL_EK_CEVAPLARI,
    ClientDocument,
    DecisionOutcome,
    DocumentSegment,
    ExternalDecision,
    ExternalDecisionKind,
    MatchResult,
    PetitionAnalysis,
    SessionStage,
    UnmatchedDocument,
)
from src.mcp_server import gunluk, onay
from src.parsers import client_folder_indexer as indeksleyici
from src.ai_local import atif_siniflayici
from src.parsers.docx_updater import hmk_194_2_uyarisi, ispat_konusu_bos_ekler
from src.parsers.petition_analyzer import candidate_key, foreign_key
from src.pdf_engine import translator_stamper as ts
from src.plat import dosya as plat_dosya, sistem as plat_sistem, yollar
from src.session import CaseSession

log = logging.getLogger("ekle.mcp.araclar")

#: Yeni oturum üretme işlevi (testler `use_llm=False, ocr=False` ile kurar).
OturumFabrikasi = Callable[[], CaseSession]

#: Araç girdilerinde (dış istemci) sayfa numaraları 1 tabanlıdır; içeride 0 tabanlı.
EN_COK_SAYFA = 10
#: Yerel çeviri askıdayken `cevir` aracının döndürdüğü yönlendirme.
CEVIRI_YONLENDIRME = ("Bu sürümde yerel çeviri yok; çeviriyi kendi yapay zekânızla yapın: "
                      "ceviri_bekleyenler → sayfa_metni → ceviri_ver")
#: `ceviri_ver` sınırları: sayfa başına en çok karakter ve çağrı başına en çok sayfa.
CEVIRI_SAYFA_KARAKTER_SINIRI = 8000
CEVIRI_KELIME_KARAKTER_SINIRI = 300      # boşluksuz tek kelime üst sınırı (sayfaya sığmayan diziler)
CEVIRI_EN_COK_SAYFA = 20
#: Onaylı akışta sayfa başına en çok gönderilen karakter (veri azaltma, 4.7).
SAYFA_KARAKTER_SINIRI = onay.SAYFA_KARAKTER_SINIRI

#: KUSUR-40 (SIRA4B B3): dış istemcinin erişebileceği izinli kök listesi (';' ayraçlı).
#: Tanımlıysa dilekçe/klasör/çıktı yolları bu köklerin altında olmak ZORUNDADIR.
IZINLI_KOKLER_DEGISKENI = "EKLE_MCP_IZINLI_KOKLER"


class AracHatasi(ToolError):
    """Araç ön koşulu/girdi hatası: Türkçe mesaj istemciye `isError` olarak döner."""


# ---------------------------------------------------------------- yardımcılar
def _asama_sirasi(asama: SessionStage) -> int:
    """Aşama sırası (NEW=0 ... EXPORTED=6); karşılaştırmalar tek yerde."""
    return list(SessionStage).index(asama)


def _en_az(oturum: CaseSession, asama: SessionStage, mesaj: str) -> None:
    """Oturum en az `asama`ya gelmemişse Türkçe `AracHatasi` verir."""
    if _asama_sirasi(oturum.stage) < _asama_sirasi(asama):
        raise AracHatasi(mesaj)


def _belge_bul(oturum: CaseSession, belge_id: str) -> ClientDocument:
    """Kimliğe göre belgeyi bulur; yoksa anlaşılır Türkçe hata verir."""
    for belge in oturum.engine.documents:
        if belge.id == belge_id:
            return belge
    raise AracHatasi(
        f"Belge bulunamadı: {belge_id}. Belge kimliklerini 'belge_listesi' aracıyla görebilirsiniz.")


def _sayfa_araligi(start: int, end: int) -> str:
    """0 tabanlı kapsayıcı aralığı 1 tabanlı gösterime çevirir ('2-4')."""
    return f"{start + 1}-{end + 1}"


# ------------------------------------------------------- yol kısıtı (KUSUR-40)
def _yol_normu(yol: Path) -> str:
    """Yolu karşılaştırılabilir biçime getirir (çözülmüş, eğik çizgi, küçük harf)."""
    try:
        if plat_dosya.uzun_mu(yol):     # 260+ yol öneksiz çözülemez (bağlantı/junction denetimi atlanmasın)
            tam = os.path.realpath(plat_dosya.onekli(yol))
            cozulmus = Path(tam.replace("\\\\?\\UNC\\", "\\\\").replace("\\\\?\\", ""))
        else:
            cozulmus = Path(yol).resolve()
    except OSError:                 # erişilemeyen yol: ham metin karşılaştırılır
        cozulmus = Path(yol)
    return str(cozulmus).replace("\\", "/").lower()


def _kok_mu(yol: Path) -> bool:
    """Sürücü/UNC kökü mü (ör. ``C:\\`` ya da ``\\\\sunucu\\pay``)?"""
    try:
        return len(Path(yol).parts) <= 1
    except (OSError, ValueError):
        return False


def _kapsar(kok: Path, yol: Path) -> bool:
    """`yol`, `kok`ün altında mı (kökün kendisi de kapsanır)?"""
    kok_n = _yol_normu(kok).rstrip("/")
    yol_n = _yol_normu(yol).rstrip("/")
    return yol_n == kok_n or yol_n.startswith(kok_n + "/")


def _sistem_kokleri() -> list[Path]:
    """Yasak sistem klasörleri (``C:\\Windows``, ``Program Files`` ...); yoksa liste kısa.

    Mac: /System, /Library … (src/plat/yollar.py).
    """
    return yollar.yasak_sistem_kokleri()


def _izinli_kokler() -> list[Path]:
    """`EKLE_MCP_IZINLI_KOKLER` (``;`` ayraçlı) kökleri; tanımsızsa boş liste (kısıt yok)."""
    ham = (os.environ.get(IZINLI_KOKLER_DEGISKENI) or "").strip()
    if not ham:
        return []
    return [Path(parca.strip()) for parca in ham.split(";") if parca.strip()]


def _yol_denetle(ham, ad: str, *, cikti: bool = False) -> Path:
    """Dış istemciden gelen yolu denetler; geçerliyse `Path`, değilse Türkçe `AracHatasi`.

    Kurallar (KUSUR-40): yol mutlak olmalı; sistem klasörleri ve sürücü kökü yasak;
    dilekçe/klasör MEVCUT olmalı (çıktı klasörü henüz oluşmamış olabilir);
    ``EKLE_MCP_IZINLI_KOKLER`` tanımlıysa yol bu köklerin altında olmalı.
    """
    metin = str(ham or "").strip()
    if not metin:
        raise AracHatasi(f"{ad} yolu boş olamaz; tam (mutlak) yol verin.")
    try:
        yol = Path(metin)
    except (OSError, ValueError) as hata:
        raise AracHatasi(f"{ad} yolu geçersiz: {metin!r}.") from hata
    normal = str(yol).replace("/", "\\")
    if metin.startswith(("\\\\", "//")) or normal.startswith("\\\\") \
            or yol.drive.startswith(("\\\\", "//")):     # karışık ayraçlar dahil; UNC, \\?\ ve \\.\ önekleri sistem denetimini aşar
        raise AracHatasi(
            f"{ad} yolu ağ paylaşımı ya da uzun yol öneki (\\\\...) olamaz: {metin!r}. "
            f"{yollar.yerel_yol_istegi()} (ör. {yollar.ornek_yol('Dava')}).")
    if any(p != p.strip() or (p.endswith(".") and p not in (".", "..")) for p in yol.parts[1:]):
        raise AracHatasi(                   # KUSUR-53c: boşluk/nokta ile biten bileşenler Windows'ta başka yola çözülür
            f"{ad} yolunda boşlukla başlayan/biten ya da noktayla biten klasör adı olamaz: {metin!r}.")
    if not yol.is_absolute():
        raise AracHatasi(
            f"{ad} yolu mutlak (tam yol) olmalı: {metin!r}. Örnek: {yollar.ornek_yol('Dava', ad.lower())}")
    if _kok_mu(yol):
        raise AracHatasi(f"{ad} yolu sürücü kökü olamaz: {metin!r}.")
    for kok in _sistem_kokleri():
        if _kapsar(kok, yol):
            raise AracHatasi(
                f"{ad} yolu sistem klasöründe olamaz ({metin!r}); dava dosyaları kullanıcı "
                "klasörlerinde tutulur.")
    erisim = plat_dosya.erisim_yolu(yol)       # 260+ karakterlik yol da denetlenip kabul edilsin
    if cikti and os.path.exists(erisim) and not os.path.isdir(erisim):
        raise AracHatasi(f"{ad} yolu bir klasör olmalı; mevcut bir dosya verildi: {metin!r}.")
    ham_izinli = (os.environ.get(IZINLI_KOKLER_DEGISKENI) or "")
    izinli = _izinli_kokler()
    if ham_izinli and not izinli:      # yalnız ayraç/boşluk: güvenli tarafta kal (reddet)
        raise AracHatasi(f"{IZINLI_KOKLER_DEGISKENI} yapılandırması geçersiz (boş kök listesi); "
                         "en az bir klasör yolu verin ya da değişkeni kaldırın.")
    if izinli and not any(_kapsar(kok, yol) for kok in izinli):
        raise AracHatasi(
            f"{ad} yolu izinli köklerin dışında: {metin!r}. Erişim, yerel yapılandırmadaki "
            f"{IZINLI_KOKLER_DEGISKENI} listesiyle sınırlanmıştır.")
    if not cikti and not os.path.exists(erisim):
        raise AracHatasi(f"{ad} bulunamadı: {metin}")
    return yol


# ------------------------------------------------------------- onay penceresi (S2, K1b)
#: İkinci `onay_penceresini_ac` çağrısı bu süre içinde yeni pencere AÇMAZ (kullanıcıyı bunaltmamak için).
ONAY_PENCERESI_BEKLEME_SN = 30.0
_ONAY_PENCERESI_SON = {"zaman": 0.0}


def _onay_penceresi_komutu(kimlik: str, surum: str, ozet: str) -> tuple[list[str], Optional[str]]:
    """Masaüstü onay penceresini başlatan komut + çalışma klasörü.

    Kimlik/sürüm/özeti SUNUCU SÜRECİ hesaplar; MCP istemcisi hiçbir değer veremez. Kurulu uygulamada
    komut ana `EKLE.exe`dir (Windows) / `.app` içindeki ikilidir (Mac); geliştirmede `python -m src.main`.
    """
    secenekler = ["--mcp-onay-penceresi", "--kimlik", kimlik, "--surum", surum, "--ozet", ozet]
    if getattr(sys, "frozen", False):
        return [yollar.donmus_masaustu_komutu(sys.executable)] + secenekler, None
    return [sys.executable, "-m", "src.main"] + secenekler, str(yollar.proje_koku())


# ------------------------------------------------------------- onay kapısı (4.6)
def _onay_durumu(oturum: CaseSession) -> dict:
    """Oturumun dava kimliği için onay durumu (JSON dostu sözlük; onay VERMEZ)."""
    motor = oturum.engine
    if motor.petition is None or motor.client_folder is None:
        raise AracHatasi("Önce dava_ac çağırın.")
    return onay.durum(onay.dava_kimligi(motor.petition, motor.client_folder),
                      onay.metin_surumu(oturum), motor.output_dir)


def _onay_bayraklari(durum: dict) -> dict:
    """Çıktılara eklenecek ortak onay alanları."""
    return {
        "onayli": bool(durum["onayli"]),
        "onay_gerekli": not bool(durum["onayli"]),
        "onay_kaynagi": durum["onay_kaynagi"],
    }


def _kisalt(metin: str) -> tuple[str, bool]:
    """Metni `SAYFA_KARAKTER_SINIRI` karaktere indirir; `(metin, kısaltıldı_mı)` döner.

    Veri azaltma (4.7): uzun sayfada İLK satırlar gönderilir; bayrak ("kisaltildi") istemciye
    metnin eksik olduğunu açıkça söyler.
    """
    if len(metin) <= SAYFA_KARAKTER_SINIRI:
        return metin, False
    kesik = metin[:SAYFA_KARAKTER_SINIRI]
    satir_sonu = kesik.rfind("\n")
    if satir_sonu > SAYFA_KARAKTER_SINIRI // 2:      # son satırı yarım bırakma
        kesik = kesik[:satir_sonu]
    return kesik, True


#: Onaylı modda belge/dilekçe kaynaklı serbest metin ALANLARI için alan başına en çok karakter.
ALAN_KARAKTER_SINIRI = 500


def _kes(metin: Optional[str]) -> str:
    """Serbest metin alanını `ALAN_KARAKTER_SINIRI` karaktere indirir (veri azaltma, KUSUR-45)."""
    metin = metin or ""
    return metin if len(metin) <= ALAN_KARAKTER_SINIRI else metin[:ALAN_KARAKTER_SINIRI - 1] + "…"


#: KUSUR-67a: ileti içindeki mutlak dosya yolu (sürücü harfi ya da UNC) — son parça dosya adıdır.
#: Dosya adında boşluk olabileceği için ad, nokta + 1-8 karakterlik uzantıya kadar okunur.
_MUTLAK_YOL = re.compile(
    r"(?:[A-Za-z]:[\\/]|\\\\)"
    r"(?:[^\r\n:*?\"<>|]*?[\\/])?"
    r"(?P<ad>[^\\/:*?\"<>|\r\n]*?\.[A-Za-z0-9]{1,8})"
)


def _hata_iletisi(metin: Optional[str]) -> str:
    """Hata iletisindeki mutlak dosya yollarını yalnız dosya adına indirir, sonra `_kes` uygular.

    KUSUR-67a: onaylı modda bile istemciye tam yerel yol verilmez (dosya adı ipucu olarak kalır).
    """
    metin = _MUTLAK_YOL.sub(lambda m: m.group("ad"), metin or "")
    return _kes(metin)


def _gizli_ad(ad: str, no: int, onayli: bool) -> str:
    """Onay yokken dosya adı yerine `belge_001.pdf` gibi kimlik (KUSUR-46)."""
    if onayli:
        return _kes(ad)                     # KUSUR-57: onaylı modda ad alanı da sınırlı
    return f"belge_{no:03d}{Path(ad).suffix.lower()}"


def _okunamayan_listesi(oturum: CaseSession, belgeler: list[ClientDocument], onayli: bool) -> list[dict]:
    """Okunamayan dosyalar: ad + sabit neden. Onay yokken ad yerine `belge_003.pdf` (belge listesindeki sıra) ya da,
    belge olmayan arşiv/e-posta girdisi ve açılamayan öğe için, `dosya_NNN.pdf`. Hata metni verilmez."""
    kayitlar = indeksleyici.okunamayanlar(belgeler)
    adlar = {o.ad for o in kayitlar}
    ogeler = [(o.ad, o.neden, o.belge_no) for o in kayitlar]
    ogeler += [(a, "okunamadı", None) for a in oturum.engine.acilamayanlar if a not in adlar]
    sira = len(oturum.engine.unsupported_files)      # `dosya_NNN` numaraları desteklenmeyenlerle çakışmasın
    out = []
    for ad, neden, belge_no in ogeler:
        if belge_no is None and not onayli:
            sira += 1
            gorunen = f"dosya_{sira:03d}{Path(ad).suffix.lower()}"
        else:
            gorunen = _gizli_ad(ad, belge_no or 0, onayli)
        out.append({"ad": gorunen, "neden": neden})
    return out


def _alanlari_gunlukle(oturum: CaseSession, arac: str, onay_durumu: dict, sonuc: object) -> None:
    """Onaylı modda dönen metin taşıyan alanları (alan adı → karakter sayısı) günlüğe yazar.

    Metnin kendisi yazılmaz. Günlük yazılamazsa metin VERİLMEZ (`AracHatasi`; KUSUR-45).
    """
    if not onay_durumu["onayli"]:
        return
    sayac: dict[str, int] = {}

    def gez(v: object, yol: str = "") -> None:
        if isinstance(v, dict):
            for k, x in v.items():
                gez(x, str(k))
        elif isinstance(v, list):
            for x in v:
                gez(x, yol)
        elif isinstance(v, str) and yol in METIN_ALANLARI and v:
            sayac[yol] = sayac.get(yol, 0) + len(v)

    gez(sonuc)
    if not sayac:
        return
    if gunluk.alan_kaydet(oturum.engine.output_dir, dava_kimligi=onay_durumu["dava_kimligi"],
                          arac=arac, alanlar=sayac) is None:
        raise AracHatasi("İşlem günlüğü yazılamadığı için metin içeren alanlar verilmedi; "
                         "çıktı klasörünün yazılabilir olduğunu denetleyin.")


#: Belge/dilekçe kaynaklı serbest metin taşıyan çıktı alanları (günlüğe ve sınıra bağlı).
METIN_ALANLARI = frozenset({"baslik", "ispat_konusu", "mesaj", "gerekce", "baglam", "ham",
                            # KUSUR-57: belge/dosya adı alanları da metin sayılır
                            "ad", "eski_ad", "yeni_ad", "desteklenmeyen_dosyalar",
                            # KUSUR-62: çeviri/dışa aktarma/belge listesi alanları
                            "uyarilar", "hatalar", "belge_adi", "atif_baglamlari",
                            "uyari", "hmk_uyarisi",
                            # KUSUR-67a: dışa aktarma çıktısındaki yol/içerik alanları
                            "ayri_dosyalar", "birlesik_pdf", "ceviri_pdf", "dosya", "icerik", "dilekce_pdf"})


def _segment_ozeti(segment: DocumentSegment, no: int, onayli: bool = True) -> dict:
    """Alt belgenin (parçanın) JSON dostu özeti.

    Onay yoksa parça BAŞLIĞI (metinden üretilir) gizlenir; yalnız tür/sayfa üst bilgisi döner.
    """
    ad = _kes(segment.title or segment.doc_type or f"Parça {no}") if onayli else f"Parça {no}"
    return {
        "alt_belge_id": segment.id,
        "alt_belge_no": no,
        "ad": ad,
        "tur": segment.doc_type if onayli else "",       # içerikten türetilmiş tür onaysızda gizli
        "baslik": _kes(segment.title) if onayli else "",
        "sayfa_araligi": _sayfa_araligi(segment.page_start, segment.page_end),
        "sayfa_sayisi": segment.page_end - segment.page_start + 1,
        "dil": segment.language,
        "sentetik": segment.is_virtual,
    }


def _belge_ozeti(belge: ClientDocument, no: int, onayli: bool = True) -> dict:
    """Belgenin alt belgeleriyle birlikte JSON dostu özeti (sayfa aralıkları 1 tabanlı)."""
    return {
        "belge_id": belge.id,
        "belge_no": no,
        "ad": _gizli_ad(belge.original_name, no, onayli),
        "tur": belge.file_type.value,
        "sayfa_sayisi": belge.page_count,
        "sayfa_araligi": _sayfa_araligi(0, max(belge.page_count - 1, 0)),
        "boyut_bayt": belge.size_bytes,
        "dil": belge.language,
        # KUSUR-67a: onaylı modda hata iletileri 500 karaktere sınırlanır; tam yol verilmez.
        "hatalar": [_hata_iletisi(h) for h in belge.errors] if onayli else [],
        "alt_belgeler": [_segment_ozeti(s, i, onayli)
                         for i, s in enumerate(belge.segments, 1)],
    }


def _ek_ozeti(annex, onayli: bool = True) -> dict:
    """Dilekçedeki bir ekin sözlük özeti (onay yoksa başlık/konu METNİ boş)."""
    return {
        "ek_no": annex.annex_number,
        "baslik": _kes(annex.title) if onayli else "",
        "ispat_konusu": _kes(annex.evidence_subject) if onayli else "",
        "delil_listesinde": annex.in_evidence_list,
        "kullanici_ekledi": annex.is_user_added,
        "atif_sayisi": len(annex.references),
        # P4 (S28): yabancı/tahkim etiketi ("Exhibit C-1"); olağan EK-N ekinde boş. ek_no yalnız dahili sıra numarasıdır
        "etiket": annex.etiket,
        "etiket_ailesi": annex.etiket_ailesi,
    }


def _yz_alanlari(v, onayli: bool = True) -> dict:
    """Y3/Y6: yerel yapay zekâ sınıflayıcı kararı (``bu_dilekce`` | ``baska_belge`` | ``atif_degil``; karar yoksa
    boş). Karar yalnız ÖNERİDİR; ek ancak avukat/istemci onayıyla eklenir. Gerekçe metindir: onaysızda boş."""
    if v is None:
        return {"yz_karar": "", "yz_gerekce": "", "yz_guven": None}
    return {"yz_karar": v.karar, "yz_gerekce": _kes(v.gerekce) if onayli else "", "yz_guven": v.guven}


# ------------------------------------------------- bekleyen atıf soruları (atif_cevapla)
#: `atif_cevapla` çağrısı başına en çok cevap.
ATIF_EN_COK_CEVAP = 200


def _atif_kimligi(tur: str, anahtar) -> str:
    """Atıf anahtarından istemciye verilen kimlik: şüpheli ``S<paragraf>.<sıra>``, aday ``A<paragraf>.<grup>``
    (paragraf 1 tabanlı, anahtarla birebir eşlenir; yol/dava kimliği taşımaz)."""
    p, k = int(anahtar[0]), int(anahtar[1])
    return f"S{p + 1}.{k + 1}" if tur == "supheli" else f"A{p + 1}.{-k}"


def _bekleyen_sorular(oturum: CaseSession, onayli: bool) -> list[dict]:
    """Cevap bekleyen şüpheli/aday atıf soruları (masaüstündeki sorularla AYNI kaynak:
    motorun ``bekleyen_atif_sorulari`` işlevi). Dilekçe metni (bağlam/ham) yalnız onaylı modda döner."""
    motor = oturum.engine
    analiz = motor.original_analysis
    if not onayli or analiz is None:
        return []
    suphe = {tuple(foreign_key(analiz, r)): r for r in analiz.foreign_references}
    aday: dict = {}
    for r in analiz.candidate_references:
        aday.setdefault(tuple(candidate_key(analiz, r)), r)
    sonuc = []
    for s in motor.bekleyen_atif_sorulari():
        anahtar = tuple(s["key"])
        ref = (suphe if s["tur"] == "supheli" else aday).get(anahtar)
        nolar = list(s.get("numbers") or ([ref.annex_number] if ref is not None and ref.annex_number is not None
                                         else []))
        sonuc.append({
            "kimlik": _atif_kimligi(s["tur"], anahtar),
            "tur": s["tur"],
            "etiket": s.get("label", ""),
            "ek_nolar": nolar,
            "paragraf": anahtar[0] + 1,
            "ham": _kes(s.get("ifade") or (ref.raw_text if ref is not None else "")),
            "baglam": _kes(s.get("context") or ""),
            "yz_karar": s.get("yz_karar", ""),
            "yz_gerekce": _kes(s.get("gerekce") or ""),
            "yz_guven": s.get("guven"),
        })
    return sonuc


def _atif_cevaplarini_coz(cevaplar, bekleyen: dict) -> tuple[set, set]:
    """İstemciden gelen `[{kimlik, ek_mi}]` listesini doğrular; `(evet_anahtarları, hayır_anahtarları)` döner.

    ``bekleyen``: kimlik → atıf anahtarı. Hepsi uygulanmadan ÖNCE denetlenir: tek geçersiz kimlik tüm çağrıyı
    reddeder, oturum bozulmaz.
    """
    if not isinstance(cevaplar, list) or not cevaplar:
        raise AracHatasi('cevaplar boş olmayan bir liste olmalı: [{"kimlik": "S2.1", "ek_mi": true}, ...].')
    if len(cevaplar) > ATIF_EN_COK_CEVAP:
        raise AracHatasi(f"Bir çağrıda en çok {ATIF_EN_COK_CEVAP} cevap verilebilir.")
    if not bekleyen:
        raise AracHatasi("Cevap bekleyen şüpheli/aday atıf sorusu yok (dilekce_analiz çıktısındaki "
                         "'bekleyen_sorular' boş).")
    gecerli = sorted(bekleyen)
    verilen: dict[str, bool] = {}
    for sira, c in enumerate(cevaplar, 1):
        if not isinstance(c, dict):
            raise AracHatasi(f'{sira}. cevap nesne olmalı: {{"kimlik": "S2.1", "ek_mi": true}}.')
        fazla = sorted(str(k)[:30] for k in c if k not in ("kimlik", "ek_mi"))
        if fazla:
            raise AracHatasi(f"{sira}. cevapta bilinmeyen alan: {fazla}. Yalnız 'kimlik' ve 'ek_mi' verilir.")
        kimlik, ek_mi = c.get("kimlik"), c.get("ek_mi")
        if not isinstance(kimlik, str) or not kimlik.strip():
            raise AracHatasi(f"{sira}. cevapta 'kimlik' (metin) eksik; bekleyen kimlikler: {gecerli}.")
        if not isinstance(ek_mi, bool):
            raise AracHatasi(f"{sira}. cevapta 'ek_mi' true ya da false olmalı (true = bu dilekçenin eki).")
        norm = kimlik.strip().upper()
        if norm not in bekleyen:
            raise AracHatasi(f"Geçersiz atıf kimliği: {kimlik.strip()[:30]!r}. Cevap bekleyen kimlikler: "
                             f"{gecerli}. Hiçbir cevap uygulanmadı.")
        if norm in verilen and verilen[norm] != ek_mi:
            raise AracHatasi(f"{norm} için çelişen iki cevap verildi; tek cevap verin.")
        verilen[norm] = ek_mi
    evet = {bekleyen[k] for k, v in verilen.items() if v}
    hayir = {bekleyen[k] for k, v in verilen.items() if not v}
    return evet, hayir


def _analiz_ozeti(oturum: CaseSession, analiz: PetitionAnalysis,
                  onayli: bool = True) -> dict:
    """Dilekçe analizinin dış istemciye dönen özeti (onay yoksa metin alanları boş)."""
    duzeltme = None
    if analiz.proposed_fix is not None:
        duzeltme = {
            "esleme": {str(k): v for k, v in analiz.proposed_fix.mapping.items()},
            "etkilenen_atif_sayisi": len(analiz.proposed_fix.affected_references),
        }
    vi = atif_siniflayici.verdict_index(analiz.reference_verdicts)
    return {
        "asama": oturum.stage.value,
        "dilekce": oturum.engine.petition.name if oturum.engine.petition else None,
        "dosya_turu": analiz.file_type.value,
        "paragraf_sayisi": len(analiz.paragraphs),
        "ek_sayisi": len(analiz.annexes),
        "ekler": [_ek_ozeti(a, onayli) for a in analiz.annexes],
        # P4 (S28): yabancı/tahkim etiket aileleri (Exhibit C-, Annex, Appendix …); aileler birbirine karışmaz, numara
        # düzeltme önerisi yoktur. Boş liste = dilekçede böyle bir etiket yok
        "etiket_aileleri": [
            {"anahtar": f.anahtar, "onek": f.onek, "harfli": f.harfli, "etiketler": list(f.etiketler),
             "ek_nolar": list(f.annex_numbers)}
            for f in analiz.etiket_aileleri],
        "onerilen_ekler": [
            {**_ek_ozeti(a, onayli), **_yz_alanlari(atif_siniflayici.verdict_for_suggestion(analiz, a), onayli)}
            for a in analiz.suggested_annexes],
        "tutarsizliklar": [
            {
                "tur": sorun.type.value,
                "ek_nolar": list(sorun.annex_numbers),
                "mesaj": _kes(sorun.message) if onayli else "",
            }
            for sorun in analiz.issues
        ],
        "oneri_duzeltme": duzeltme,
        "yabanci_atiflar": [
            {
                "kimlik": _atif_kimligi("supheli", foreign_key(analiz, a)),
                "ham": _kes(a.raw_text),
                "ek_no": a.annex_number,
                "baglam": _kes(a.context),
                **_yz_alanlari(vi.get((atif_siniflayici.KAYNAK_SUPHELI, tuple(foreign_key(analiz, a)))), onayli),
            }
            for a in analiz.foreign_references
        ] if onayli else [],
        # K3: kural yolunun almadığı ama ek atfına benzeyen ifadeler; varsayılan olarak ek sayılmaz. `anahtar`,
        # ExternalDecision(FOREIGN_ANSWER).foreign_keys içinde "bu dilekçenin eki" diye gönderilebilir.
        "aday_atiflar": [
            {
                "kimlik": _atif_kimligi("aday", candidate_key(analiz, a)),
                "ham": _kes(a.raw_text),
                "ek_no": a.annex_number,
                "baglam": _kes(a.context),
                "anahtar": list(candidate_key(analiz, a)),
                **_yz_alanlari(vi.get((atif_siniflayici.KAYNAK_ADAY, tuple(candidate_key(analiz, a)))), onayli),
            }
            for a in analiz.candidate_references
            if not (a.char_start == a.char_end and not a.raw_text)
        ] if onayli else [],
        # Cevap bekleyen şüpheli/aday atıf soruları: cevap `atif_cevapla` ile verilir (kimlik → ek_mi). Sayı onaysızda
        # da döner; liste (bağlam/ham metin içerir) yalnız onaylı modda.
        "bekleyen_soru_sayisi": len(oturum.engine.bekleyen_atif_sorulari()),
        "bekleyen_sorular": _bekleyen_sorular(oturum, onayli),
        "delil_tablosu_var": analiz.has_evidence_table,
        # "Delil N" ile "Ek N" aynı dilekçede: iki ayrı dizi mi, tek dizi mi? Soru yalnız numara içerir (dilekçe metni
        # yok). Cevap `delil_ek_dizisi` aracıyla verilir; cevaplanmazsa Delil ifadeleri `aday_atiflar`da sorulur.
        "delil_ek_birlikte": bool(analiz.delil_ek_birlikte),
        "delil_numaralari": list(analiz.delil_numaralari),
        "delil_ek_cevabi": oturum.engine.delil_modu,
        "delil_ek_sorusu": oturum.engine.delil_ek_question(),
        # Cevap 'ayri' iken uyarı (yalnız numaralar): Delil belgeleri ek paketine girmez. İstemci bunu kullanıcıya iletmeli.
        "delil_ayri_uyarisi": oturum.engine.delil_ayri_uyarisi(),
        # P1 (S25) numaralandırmayı sürdürme: dava ayarı "önceki dilekçenin son ek numarası" (0 = yok). N>0 iken ekler
        # N+1'den başlar, <=N atıflar `yabanci_atiflar`a düşer. Ayar 0 iken dilekçe EK-k'dan (k>1) tutarlı başlıyorsa
        # `devam_sorusu` dolar (yalnız numaralar): kullanıcıya sorun; Evet = `onceki_son_ek_no_belirle(k-1)`, Hayır =
        # `onceki_son_ek_no_belirle(0)`. Cevaplanana dek 1..k-1 için atlama uyarısı ve 1'den yeniden numaralandırma önerisi yoktur.
        "onceki_son_ek_no": oturum.engine.onceki_son_ek_no,
        "devam_cevabi": oturum.engine.devam_cevabi,
        "devam_sorusu": oturum.engine.devam_question(),
    }


def _unmatched_ozeti(u: UnmatchedDocument, oturum: CaseSession, onayli: bool = True) -> dict:
    """Çekmecedeki tek satırın özeti (dosya adı belgeden bulunur; onaysızda gizlenir)."""
    belgeler = list(oturum.engine.documents)
    sira = next((i for i, b in enumerate(belgeler, 1) if b.id == u.document_id), 0)
    ad = u.filename
    if not ad:
        ad = next((b.original_name for b in belgeler if b.id == u.document_id), "")
    return {
        "belge_id": u.document_id,
        "alt_belge_id": u.segment_id,
        "ad": _gizli_ad(ad, sira, onayli),
        "sayfa_araligi": (
            f"{u.page_range[0]}-{u.page_range[1]}" if u.page_range is not None else None),
        "en_iyi_ek_adayi": u.best_candidate_annex,
        "en_iyi_skor": u.best_candidate_score,
    }


# ------------------------------------------------- yazma araçları (4.3b/4.4) ortak
def _ek_no_coz(ek_no) -> int:
    """Dış istemciden gelen ek numarasını doğrular (1 tabanlı, tam sayı)."""
    try:
        ek = int(ek_no)
    except (TypeError, ValueError) as hata:
        raise AracHatasi(f"Ek numarası tam sayı olmalı: {ek_no!r}") from hata
    if ek < 1:
        raise AracHatasi(f"Ek numarası 1 veya daha büyük olmalı: {ek}")
    return ek


def _belge_kimligi_coz(oturum: CaseSession, ham) -> ClientDocument:
    """Belge kimliğini (ya da 1 tabanlı belge numarasını) MEVCUT belgeye çözer.

    Uydurma koruması: kimlik yalnız oturumdaki belgelerden biri olabilir; olmayan bir kimlik
    için yeni belge üretilmez, anlaşılır Türkçe hata döner.
    """
    metin = str(ham or "").strip()
    for belge in oturum.engine.documents:
        if belge.id == metin:
            return belge
    if metin.isdigit():                       # istemci belge numarası vermiş olabilir
        belgeler = oturum.engine.documents
        no = int(metin)
        if 1 <= no <= len(belgeler):
            return belgeler[no - 1]
    raise AracHatasi(
        f"Belge bulunamadı: {ham}. 'belge_listesi' aracındaki belge_id ya da 1 tabanlı "
        "belge_no verilmelidir.")


def _belge_no(oturum: CaseSession, belge_id: str) -> Optional[int]:
    """Belgenin 1 tabanlı sıra numarası (`belge_listesi` ile aynı gösterim)."""
    for i, belge in enumerate(oturum.engine.documents, 1):
        if belge.id == belge_id:
            return i
    return None


def _sayfa_araligi_coz(aralik) -> Optional[tuple[int, int]]:
    """`[ilk, son]` aralığını (1 tabanlı, kapsayıcı) doğrular; üst sınırı oturum denetler."""
    if aralik is None or aralik == []:
        return None
    if isinstance(aralik, (int, float, str)):
        raise AracHatasi("Sayfa aralığı [ilk, son] biçiminde iki sayı olmalı (ör. [1, 3]).")
    ogeler = list(aralik)
    if len(ogeler) != 2:
        raise AracHatasi(f"Sayfa aralığı iki sayı içermeli: {ogeler} (ör. [1, 3]).")
    try:
        ilk, son = int(ogeler[0]), int(ogeler[1])
    except (TypeError, ValueError) as hata:
        raise AracHatasi(f"Sayfa aralığı tam sayı olmalı: {ogeler}") from hata
    if ilk < 1 or son < ilk:
        raise AracHatasi(
            f"Sayfa aralığı geçersiz: {ilk}-{son} (1 tabanlı, ilk ≤ son olmalı).")
    return ilk, son


def _ek_eslesmeleri(oturum: CaseSession, ek_no: int) -> list[MatchResult]:
    """Ekin reddedilmemiş eşleşmeleri, ek içi sıraya göre ("belge_no" bu sıradır)."""
    rapor = oturum.engine.matching
    if rapor is None:
        raise AracHatasi("Eşleştirme verisi yok; önce ek_eslestir çağırın.")
    return sorted(
        (m for m in rapor.matches
         if m.annex_number == ek_no and m.status.value != "user_rejected"),
        key=lambda m: m.order_in_annex,
    )


def _kararlari_uygula(oturum: CaseSession, kararlar: list[ExternalDecision],
                      onayla: bool) -> DecisionOutcome:
    """Dış kararları uygular; `onayla=False` ise kopya oturumda dener (kuru çalışma).

    Gerçek uygulamada `CaseSession` geri alma adımını kendisi yazar (eşleşme düzeltmeleri);
    kararlardan biri hata verirse oturum kararlar öncesine döner ve Türkçe `AracHatasi` yükselir.
    """
    try:
        sonuclar = oturum.apply_external_decisions(kararlar, dry_run=not onayla)
    except ValueError as hata:
        raise AracHatasi(str(hata)) from hata
    sonuc = sonuclar[0]
    if not sonuc.ok:
        raise AracHatasi(sonuc.message or "Karar uygulanamadı.")
    return sonuc


def _alt_belge_coz(belge, alt_belge_id: Optional[str], aralik) -> Optional[str]:
    """`alt_belge_id` (belge_listesi çıktısındaki kimlik) doğrulanır; yoksa ``None``.

    Sayfa aralığıyla birlikte verilemez (hangisinin geçerli olduğu belirsiz olur).
    """
    if alt_belge_id is None or not str(alt_belge_id).strip():
        return None
    if aralik is not None:
        raise AracHatasi("alt_belge_id ile sayfa_araligi birlikte verilemez; yalnız birini verin.")
    kimlik = str(alt_belge_id).strip()
    if not any(s.id == kimlik for s in belge.segments):
        raise AracHatasi(f"Bu belgede '{kimlik}' kimlikli alt belge yok; belge_listesi çıktısındaki "
                         "alt_belge_id değerini kullanın.")
    return kimlik


def _gosterim_araligi(belge: ClientDocument, aralik, alt: Optional[str]) -> str:
    """Çıktıdaki 1 tabanlı sayfa aralığı: açık aralık > alt belgenin kendi aralığı > tüm belge (KUSUR-56)."""
    if aralik is not None:
        return f"{aralik[0]}-{aralik[1]}"
    if alt is not None:
        seg = next((s for s in belge.segments if s.id == alt), None)
        if seg is not None:
            return _sayfa_araligi(seg.page_start, seg.page_end)
    return _sayfa_araligi(0, max(belge.page_count - 1, 0))


def _tr_kucuk(metin: str) -> str:
    """Türkçe'ye duyarlı küçük harfe çevirme (I/İ/ı/i bozulmaz)."""
    return metin.replace("İ", "i").replace("I", "ı").lower()


def _karar(tur: ExternalDecisionKind, arac: str, **alanlar) -> ExternalDecision:
    """MCP aracından gelen tek dış kararı kurar (gerekçe/kaynak alanları doldurulur)."""
    return ExternalDecision(
        kind=tur, rationale=f"MCP istemcisi: {arac} (kullanıcı onaylı)", source=f"mcp/{arac}",
        confidence=100.0, **alanlar)


def _yazma_sonucu(oturum: CaseSession, islem: str, onayla: bool,
                  mesaj: str, **alanlar) -> dict:
    """Yazma araçlarının ortak JSON çıktısı (kuru çalışma ve onay bilgisi)."""
    sonuc = {
        "islem": islem,
        "uygulandi": bool(onayla),
        "dry_run": not onayla,
        "asama": oturum.stage.value,
        "mesaj": mesaj if onayla else f"Kuru çalışma — hiçbir değişiklik yapılmadı. {mesaj}",
    }
    sonuc.update(alanlar)
    if not onayla:
        sonuc["onay_bekliyor"] = True
        sonuc["onay_notu"] = ("İşlemi uygulamak için kullanıcı onayı gerekir: aynı çağrıyı "
                              "onayla=true ile yineleyin.")
    return _yazma_cikti(oturum, islem, sonuc)


_IS_PARCACIGI = threading.local()       # çağrı başındaki onay durumu (eşzamanlı HTTP çağrıları ezmesin)


def _yazma_cikti(oturum: CaseSession, arac: str, sonuc: dict) -> dict:
    """KUSUR-57: onaylı modda yazma araçlarının ad/mesaj alanlarını sınırlar ve günlüğe yazar."""
    # Onay durumu ÇAĞRI BAŞINDAKİ haliyle alınır (`PaylasilanOturum.al`): ad değişikliği metin
    # sürümünü değiştirip onayı düşürebilir; çıktı yine çağrı anındaki izne göre sınırlanır.
    onay_durumu = getattr(_IS_PARCACIGI, "onay_basta", None)       # KUSUR-63: iş parçacığına özel
    if onay_durumu is None:
        try:
            onay_durumu = _onay_durumu(oturum)
        except AracHatasi:
            return sonuc
    if not onay_durumu["onayli"]:
        return sonuc

    def sinirla(v: object, yol: str = "") -> object:
        if isinstance(v, dict):
            return {k: sinirla(x, str(k)) for k, x in v.items()}
        if isinstance(v, list):
            return [sinirla(x, yol) for x in v]
        if isinstance(v, str) and yol in METIN_ALANLARI:
            return _kes(v)
        return v

    sonuc = sinirla(sonuc)                       # type: ignore[assignment]
    _alanlari_gunlukle(oturum, arac, onay_durumu, sonuc)
    return sonuc


#: `klasor_tara` bekleme süresi (sn): varsayılan ve üst sınır (tipik istemci zaman aşımı 60 sn).
TARAMA_BEKLEME_VARSAYILAN = 20
TARAMA_BEKLEME_EN_COK = 50
TARAMA_MESGUL_MESAJI = "Tarama sürüyor, tarama_durumu ile bekleyin."


class _Tarama:
    """Arka plan indeksleme işinin durumu (yalnız sayılar; dosya adı TUTULMAZ)."""

    def __init__(self) -> None:
        self.bitti = threading.Event()
        self.hata: Optional[str] = None
        self.islenen = 0
        self.toplam = 0
        self.adim = "Ek belgeler okunuyor"
        self.baslangic = 0.0
        self.is_parcacigi: Optional[threading.Thread] = None


class PaylasilanOturum:
    """Sunucu ömrü boyunca TEK `CaseSession`; `dava_ac` çağrısı oturumu kurar/açar."""

    def __init__(self, fabrika: OturumFabrikasi) -> None:
        self._fabrika = fabrika
        self.oturum: Optional[CaseSession] = None
        self.tarama_kilidi = threading.Lock()       # tarama başlatma/durum geçişleri
        self.tarama: Optional[_Tarama] = None
        #: `ceviri_ver` ile parça parça gelen (henüz tamamlanmamış) istemci çevirileri:
        #: (belge_id, alt_belge_id) → {sayfa: metin}. Yalnız bellekte; diske/günlüğe yazılmaz.
        self.ceviri_tamponu: dict[tuple[str, Optional[str]], dict[int, str]] = {}

    def ceviri_tamponunu_temizle(self) -> None:
        """Yarım kalmış istemci çevirilerini atar (dava değişti ya da belgeler yeniden analiz/eşleştirildi)."""
        self.ceviri_tamponu = {}

    def tarama_suruyor(self) -> bool:
        t = self.tarama
        return t is not None and not t.bitti.is_set()

    def al(self, tarama_ok: bool = False) -> CaseSession:
        """Açılmış oturumu döner; dava henüz açılmamışsa Türkçe hata verir.

        `CaseSession` iş parçacığı güvenli değildir: arka plan taraması sürerken
        (`tarama_ok=False`) başka araçlar Türkçe hata alır.
        """
        if self.oturum is None:
            raise AracHatasi("Önce dava_ac çağırın.")
        if not tarama_ok and self.tarama_suruyor():
            raise AracHatasi(TARAMA_MESGUL_MESAJI)
        try:                                    # çağrı başındaki onay durumu (KUSUR-57)
            _IS_PARCACIGI.onay_basta = _onay_durumu(self.oturum)
        except AracHatasi:
            _IS_PARCACIGI.onay_basta = None
        return self.oturum

    def ac(self, dilekce: str, klasor: str, cikti: Optional[str] = None) -> CaseSession:
        """Oturumu (gerekiyorsa kurup) verilen dilekçe/klasörle açar."""
        if self.tarama_suruyor():
            raise AracHatasi(TARAMA_MESGUL_MESAJI)
        if self.oturum is None:
            self.oturum = self._fabrika()
        self.tarama = None
        self.ceviri_tamponunu_temizle()
        self.oturum.open_case(dilekce, klasor, cikti)
        return self.oturum


def _yol_ozeti(oturum: CaseSession) -> dict:
    """Oturumdaki dosya yollarının kısa (JSON dostu) özeti."""
    motor = oturum.engine
    return {
        "asama": oturum.stage.value,
        "dilekce": str(motor.petition) if motor.petition is not None else None,
        "klasor": str(motor.client_folder) if motor.client_folder is not None else None,
        "cikti": str(motor.output_dir) if motor.output_dir is not None else None,
    }


def arac_kaydet(server: MCPServer, oturum_fabrikasi: OturumFabrikasi) -> PaylasilanOturum:
    """Tüm MCP araçlarını sunucuya kaydeder; paylaşılan oturum kabını döner."""
    durum = PaylasilanOturum(oturum_fabrikasi)

    @server.tool(
        name="dava_ac",
        description=("Dilekçe dosyasını ve müvekkil klasörünü birbirine bağlar; dava oturumunu "
                     "açar. Diğer tüm araçlar bunun ardından çağrılmalıdır. Girdi yolları yerel "
                     "dosya sistemindedir; hiçbir veri dışarı gönderilmez."),
    )
    def dava_ac(dilekce: str, klasor: str, cikti: Optional[str] = None) -> dict:
        """Dilekçeyi ve müvekkil klasörünü bağlar (aşama: opened)."""
        # KUSUR-40: yollar denetlenir (mutlak/mevcut/sistem klasörü/izinli kök).
        dilekce_yolu = _yol_denetle(dilekce, "Dilekçe dosyası")
        klasor_yolu = _yol_denetle(klasor, "Müvekkil klasörü")
        cikti_yolu = (_yol_denetle(cikti, "Çıktı klasörü", cikti=True)
                      if cikti is not None and str(cikti).strip() else None)
        try:
            oturum = durum.ac(str(dilekce_yolu), str(klasor_yolu),
                              str(cikti_yolu) if cikti_yolu is not None else None)
        except ValueError as hata:          # dosya/klasör yok vb. (CaseSession Türkçe söyler)
            raise AracHatasi(str(hata)) from hata
        ozet = _yol_ozeti(oturum)
        ozet["mesaj"] = (f"Dava açıldı: dilekçe='{dilekce_yolu.name}', "
                         f"klasör='{klasor_yolu.name}'.")
        return ozet

    # ------------------------------------------------------------ okuma (4.3a)
    @server.tool(
        name="dilekce_analiz",
        description=("Dilekçeyi analiz eder: ekleri, ek numarası tutarsızlıklarını, önerilen "
                     "düzeltmeyi ve delil tablosu durumunu döner. İlk çağrıda analiz yapılır; "
                     "sonraki çağrılarda hazır analiz özetlenir."),
    )
    def dilekce_analiz(ek_onerisi: Optional[bool] = None) -> dict:
        """Dilekçe analizi özeti (gerekirse analizi çalıştırır).

        4.5: `ek_onerisi` kullanıcıya sorulan "Ek önerme yapılsın mı?" yanıtıdır; verilmezse
        kapalı sayılır ve çıktıdaki `ek_onerisi.soru` istemci tarafından kullanıcıya iletilir.
        """
        oturum = durum.al()
        analiz = oturum.engine.analysis
        if analiz is None:
            try:
                analiz = oturum.analyze()
            except ValueError as hata:
                raise AracHatasi(str(hata)) from hata
            durum.ceviri_tamponunu_temizle()
        onay_durumu = _onay_durumu(oturum)
        ozet = _analiz_ozeti(oturum, analiz, bool(onay_durumu["onayli"]))
        ozet.update(_onay_bayraklari(onay_durumu))
        ozet["ek_onerisi"] = {
            "secim": "acik" if ek_onerisi else ("kapali" if ek_onerisi is False else "sorulmadi"),
            "soru": ("Ek tespiti yapılsın mı, ayrıca dilekçede atıf yapılmamış ama paragrafı "
                     "destekleyen belgeler için ek önerisi de istenir mi?"),
            "aciklama": ("Yalnız numaralı ek atıfları (EK-1, Ek 2 ...) eşleştirilir. Ek önerisi "
                         "seçilirse dilekçe paragrafları ve klasördeki belgeler okunup atıf "
                         "yapılmamış destekleyici belgeler önerilir; seçilmezse bu tarama hiç "
                         "yapılmaz."),
            "durum": ("Ek önerme henüz kullanılabilir değil (Başlık 6); şimdilik yalnız numaralı "
                      "atıflar işlenir." if ek_onerisi else
                      "Ek önerme taraması yapılmıyor."),
        }
        _alanlari_gunlukle(oturum, "dilekce_analiz", onay_durumu, ozet)
        return ozet

    def _tarama_sonucu(oturum: CaseSession) -> dict:
        """Tamamlanmış taramanın tam çıktısı (eski senkron `klasor_tara` çıktısı)."""
        belgeler = list(oturum.engine.documents)
        onay_durumu = _onay_durumu(oturum)
        onayli = bool(onay_durumu["onayli"])
        sonuc = {
            "asama": oturum.stage.value,
            "belge_sayisi": len(belgeler),
            "alt_belge_sayisi": sum(len(b.segments) for b in belgeler),
            "belgeler": [
                {
                    "belge_id": b.id,
                    "belge_no": i,
                    "ad": _gizli_ad(b.original_name, i, onayli),
                    "tur": b.file_type.value,
                    "sayfa_sayisi": b.page_count,
                    "alt_belge_sayisi": len(b.segments),
                }
                for i, b in enumerate(belgeler, 1)
            ],
            "desteklenmeyen_dosyalar": (
                [_kes(p.name) for p in oturum.engine.unsupported_files] if onayli
                else [f"dosya_{i:03d}{Path(p.name).suffix.lower()}"
                      for i, p in enumerate(oturum.engine.unsupported_files, 1)]),
            "okunamayan_dosyalar": _okunamayan_listesi(oturum, belgeler, onayli),
            "yazi_tanima_yok_okunamayan_sayisi": (
                0 if indeksleyici.tesseract_available() else len(indeksleyici.yazisi_okunamayanlar(belgeler))),
        }
        _alanlari_gunlukle(oturum, "klasor_tara", onay_durumu, sonuc)
        return sonuc

    def _tarama_ilerleme(t: _Tarama) -> dict:
        """İlerleme özeti: yalnız sayılar ve sabit adım adı (dosya adı YOK)."""
        yuzde = int(round(100 * t.islenen / t.toplam)) if t.toplam > 0 else 0
        return {"adim": t.adim, "islenen": t.islenen, "toplam": t.toplam, "yuzde": yuzde,
                "gecen_sn": int(max(0.0, time.monotonic() - t.baslangic))}

    def _taraniyor_cikti(t: _Tarama) -> dict:
        return {
            "durum": "taraniyor",
            "ilerleme": _tarama_ilerleme(t),
            "mesaj": ("Klasör arka planda taranıyor; sonuç için tarama_durumu aracını birkaç "
                      "saniye arayla çağırın. Tarama sürerken başka araç çağrılmaz."),
        }

    def _tarama_baslat(oturum: CaseSession) -> _Tarama:
        t = _Tarama()
        t.baslangic = time.monotonic()

        def yuzde(adim: str, oran: float, ayrinti: str = "") -> None:
            m = re.match(r"\s*(\d+)\s*/\s*(\d+)", ayrinti or "")   # "i/n · ad": ad ATILIR
            if m:
                t.islenen, t.toplam = int(m.group(1)), int(m.group(2))
            elif t.toplam:
                t.islenen = int(round(oran * t.toplam))

        def is_() -> None:
            try:
                oturum.index(percent=yuzde)
            except ValueError as hata:      # ör. klasör bulunamadı
                t.hata = str(hata)
            except Exception as hata:       # noqa: BLE001 — tarama hatası sunucuyu düşürmesin
                t.hata = f"Tarama tamamlanamadı: {hata}"
            finally:
                t.bitti.set()

        t.is_parcacigi = threading.Thread(target=is_, name="ekle-tarama", daemon=True)
        durum.tarama = t
        t.is_parcacigi.start()
        return t

    def _tarama_bitir(oturum: CaseSession, t: _Tarama) -> dict:
        """Biten taramayı sonuçlandırır: hata → Türkçe hata (bir kez bildirilir), yoksa tam çıktı."""
        if t.hata:
            with durum.tarama_kilidi:
                if durum.tarama is t:
                    durum.tarama = None
            raise AracHatasi(t.hata)
        return _tarama_sonucu(oturum)

    @server.tool(
        name="klasor_tara",
        description=("Müvekkil klasörünü okur (indeksler): belgeleri, alt belgeleri, dosya "
                     "türlerini ve sayfa sayılarını döner. Metin döndürmez. Eşleştirmeden önce "
                     "analiz kararları verilmiş olmalıdır. Tarama ARKA PLANDA çalışır: 'bekle_sn' "
                     "(varsayılan 20, en çok 50) içinde biterse tam sonuç döner; bitmezse "
                     "{'durum': 'taraniyor', 'ilerleme': ...} döner ve sonuç tarama_durumu ile "
                     "alınır. Aynı dava için ikinci çağrı çalışan taramayı yeniden başlatmaz."),
    )
    def klasor_tara(bekle_sn: int = TARAMA_BEKLEME_VARSAYILAN) -> dict:
        """Klasörü arka planda indeksler; kısa sürede biterse belge listesini döner."""
        oturum = durum.al(tarama_ok=True)
        bekle = max(0, min(int(bekle_sn), TARAMA_BEKLEME_EN_COK))
        with durum.tarama_kilidi:
            t = durum.tarama
            calisiyor = t is not None and not t.bitti.is_set()
            if not calisiyor:
                if _asama_sirasi(oturum.stage) >= _asama_sirasi(SessionStage.INDEXED):
                    t = None                # zaten taranmış: bugünkü gibi hemen dön
                else:
                    _en_az(oturum, SessionStage.DECIDED,
                           "Ekleri taramak için önce dilekçe analizi yapılıp kararlar verilmeli "
                           "(dilekce_analiz).")
                    t = _tarama_baslat(oturum)
        if t is None:
            return _tarama_sonucu(oturum)
        t.bitti.wait(timeout=bekle)
        if not t.bitti.is_set():
            return _taraniyor_cikti(t)
        return _tarama_bitir(oturum, t)

    @server.tool(
        name="tarama_durumu",
        description=("Arka plandaki klasör taramasının (klasor_tara) durumunu verir: sürüyorsa "
                     "{'durum': 'taraniyor', 'ilerleme': ...}; bittiyse klasor_tara'nın tam "
                     "çıktısı; hata olduysa Türkçe hata. 'bekle_sn' (varsayılan 20, en çok 50) "
                     "kadar bitmesi beklenir."),
    )
    def tarama_durumu(bekle_sn: int = TARAMA_BEKLEME_VARSAYILAN) -> dict:
        """Taramanın ilerlemesini ya da (bittiyse) sonucunu döner."""
        oturum = durum.al(tarama_ok=True)
        bekle = max(0, min(int(bekle_sn), TARAMA_BEKLEME_EN_COK))
        t = durum.tarama
        if t is None:
            if _asama_sirasi(oturum.stage) >= _asama_sirasi(SessionStage.INDEXED):
                return _tarama_sonucu(oturum)
            return {"durum": "baslamadi",
                    "mesaj": "Çalışan bir tarama yok; önce klasor_tara çağırın."}
        t.bitti.wait(timeout=bekle)
        if not t.bitti.is_set():
            return _taraniyor_cikti(t)
        return _tarama_bitir(oturum, t)

    @server.tool(
        name="belge_listesi",
        description=("İndekslenmiş belgeleri alt belgeleriyle listeler: belge no, ad, tür ve "
                     "1 tabanlı sayfa aralığı. Metin döndürmez."),
    )
    def belge_listesi() -> dict:
        """Belgelerin alt belgelerle listesi (1 tabanlı sayfa aralıkları)."""
        oturum = durum.al()
        _en_az(oturum, SessionStage.INDEXED,
               "Belge listesi için önce klasör taranmalı (klasor_tara).")
        belgeler = oturum.engine.documents
        onay_durumu = _onay_durumu(oturum)
        sonuc = {
            "asama": oturum.stage.value,
            "belge_sayisi": len(belgeler),
            "alt_belge_sayisi": sum(len(b.segments) for b in belgeler),
            "belgeler": [_belge_ozeti(b, i, bool(onay_durumu["onayli"]))
                         for i, b in enumerate(belgeler, 1)],
            **_onay_bayraklari(onay_durumu),
        }
        _alanlari_gunlukle(oturum, "belge_listesi", onay_durumu, sonuc)
        return sonuc

    @server.tool(
        name="sayfa_metni",
        description=("Yalnız istenen sayfaların metnini döner (en çok 10 sayfa). Sayfa "
                     "numaraları 1 tabanlıdır. Metin, kullanıcı onayı yoksa boş döner."),
    )
    def sayfa_metni(belge_id: str, sayfalar: list[int]) -> dict:
        """İstenen sayfaların metni (sayfa numaraları dış istemcide 1 tabanlı)."""
        oturum = durum.al()
        _en_az(oturum, SessionStage.INDEXED,
               "Sayfa metni için önce klasör taranmalı (klasor_tara).")
        belge = _belge_bul(oturum, belge_id)

        istenen: list[int] = []
        for ham in sayfalar or []:
            try:
                no = int(ham)
            except (TypeError, ValueError) as hata:
                raise AracHatasi(f"Sayfa numarası tam sayı olmalı: {ham!r}") from hata
            if no not in istenen:
                istenen.append(no)
        if not istenen:
            raise AracHatasi("En az bir sayfa numarası verin (ör. sayfalar=[1, 2]).")
        if len(istenen) > EN_COK_SAYFA:
            raise AracHatasi(
                f"En çok {EN_COK_SAYFA} sayfa istenebilir; istenen sayı: {len(istenen)}.")
        toplam = len(belge.pages)
        gecersiz = [no for no in istenen if no < 1 or no > toplam]
        if gecersiz:
            raise AracHatasi(
                f"Sayfa aralık dışında: {gecersiz}. Bu belge {toplam} sayfa "
                f"(1-{toplam}) aralığındadır.")

        onay_durumu = _onay_durumu(oturum)
        onayli = bool(onay_durumu["onayli"])

        sayfalar_ozeti: list[dict] = []
        gonderilen_karakter = 0
        kisaltildi_mi = False
        for no in sorted(istenen):
            tam_metin = belge.pages[no - 1].text if onayli else ""
            metin, kisaltildi = _kisalt(tam_metin) if onayli else ("", False)
            gonderilen_karakter += len(metin)
            kisaltildi_mi = kisaltildi_mi or kisaltildi
            sayfalar_ozeti.append({
                "sayfa": no,
                "page_index": no - 1,
                "metin": metin,
                "ocr": belge.pages[no - 1].ocr_applied,
                "karakter": len(metin),
                "tam_karakter": len(tam_metin),
                "kisaltildi": kisaltildi,
            })

        sonuc = {
            "belge_id": belge.id,
            "ad": _gizli_ad(belge.original_name,
                            next((i for i, b in enumerate(oturum.engine.documents, 1)
                                  if b.id == belge.id), 0), onayli),
            "sayfa_sayisi": toplam,
            "karakter_siniri": SAYFA_KARAKTER_SINIRI,
            "gonderilen_karakter": gonderilen_karakter,
            "sayfalar": sayfalar_ozeti,
            **_onay_bayraklari(onay_durumu),
        }
        if not onayli:
            sonuc["mesaj"] = (
                "Müvekkil metni için kullanıcı onayı gerekli; onay yoksa yalnız üst bilgi döner "
                "(veri_gonderme_onayi_iste).")
            return sonuc

        # Onaylı akış: metin verildi → işlem günlüğüne yaz (metnin kendisi YAZILMAZ).
        if gunluk.metin_kaydet(
            oturum.engine.output_dir,
            dava_kimligi=onay_durumu["dava_kimligi"],
            belge_id=belge.id,
            sayfalar=istenen,
            karakter=gonderilen_karakter,
            kisaltildi=kisaltildi_mi,
        ) is None:      # KUSUR-45: günlük yazılamazsa metin VERİLMEZ
            raise AracHatasi("İşlem günlüğü yazılamadığı için sayfa metni verilmedi; çıktı "
                             "klasörünün yazılabilir olduğunu denetleyin.")
        return sonuc

    @server.tool(
        name="ek_eslestir",
        description=("Ek belgeleri dilekçedeki eklerle eşleştirir (gerekirse klasörü önce "
                     "tarar). Eşleşme listesi, güven skorları ve açıkta kalan sayısını döner."),
    )
    def ek_eslestir() -> dict:
        """İndeksleme + eşleştirme; eşleşme ve açıkta kalan özeti."""
        oturum = durum.al()
        _en_az(oturum, SessionStage.DECIDED,
               "Eşleştirmek için önce dilekçe analizi yapılıp kararlar verilmeli (dilekce_analiz).")
        try:
            if _asama_sirasi(oturum.stage) < _asama_sirasi(SessionStage.INDEXED):
                oturum.index()
                durum.ceviri_tamponunu_temizle()
            rapor = oturum.engine.matching
            if rapor is None:
                rapor = oturum.match()
                durum.ceviri_tamponunu_temizle()
        except ValueError as hata:
            raise AracHatasi(str(hata)) from hata

        onay_durumu = _onay_durumu(oturum)
        onayli = bool(onay_durumu["onayli"])
        belgeler = {b.id: b for b in oturum.engine.documents}
        sira = {b.id: i for i, b in enumerate(oturum.engine.documents, 1)}
        eslesmeler = []
        for m in rapor.matches:
            if m.status.value == "user_rejected":
                continue
            belge = belgeler.get(m.document_id)
            eslesmeler.append({
                "eslesme_id": m.id,
                "ek_no": m.annex_number,
                "belge_id": m.document_id,
                "alt_belge_id": m.segment_id,
                "belge_adi": (_gizli_ad(belge.original_name, sira.get(m.document_id, 0), onayli)
                              if belge else ""),
                "belge_no": rapor.doc_numbers(m.annex_number)[0].get(m.id, 1),
                "guven": m.confidence,
                "gerekce": _kes(m.rationale) if onayli else "",
                "durum": m.status.value,
            })
        sonuc = {
            "asama": oturum.stage.value,
            "esik": rapor.threshold,
            "eslesme_sayisi": len(eslesmeler),
            "acikta_kalan_sayisi": len(rapor.unmatched_documents),
            "belge_bulunamayan_ekler": list(rapor.unmatched_annexes),
            "eslesmeler": eslesmeler,
            **_onay_bayraklari(onay_durumu),
        }
        _alanlari_gunlukle(oturum, "ek_eslestir", onay_durumu, sonuc)
        return sonuc

    @server.tool(
        name="acikta_kalanlar",
        description=("Dilekçede hiçbir eke eşleşmeyen belgeleri (çekmece) ve belge bulunamayan "
                     "ek numaralarını döner. Önce ek_eslestir çağrılmış olmalıdır."),
    )
    def acikta_kalanlar() -> dict:
        """Eşleşmeyen belgeler ve ekler."""
        oturum = durum.al()
        _en_az(oturum, SessionStage.MATCHED,
               "Açıkta kalanlar için önce ek_eslestir çağırın.")
        rapor = oturum.engine.matching
        if rapor is None:
            raise AracHatasi("Eşleştirme verisi bulunamadı; önce ek_eslestir çağırın.")
        onay_durumu = _onay_durumu(oturum)
        onayli = bool(onay_durumu["onayli"])
        sonuc = {
            "asama": oturum.stage.value,
            "acikta_kalan_sayisi": len(rapor.unmatched_documents),
            "belge_bulunamayan_ekler": list(rapor.unmatched_annexes),
            "belgeler": [_unmatched_ozeti(u, oturum, onayli) for u in rapor.unmatched_documents],
        }
        _alanlari_gunlukle(oturum, "acikta_kalanlar", onay_durumu, sonuc)
        return sonuc

    @server.tool(
        name="hakem_dosyasi",
        description=("Güçlü yapay zekânın (istemcinin) karar vermesi gereken KARARSIZ durumları "
                     "tek yerde toplar: belge bulunamayan ekler (atıf cümleleriyle ve açıkta kalan "
                     "aday belgelerle), Kesin altı (<90) güvenli eşleşmeler. Karar için sayfa_metni ile "
                     "gerekli sayfaları okuyun, sonra ek_ata / ek_belge_degistir çağırın. Önce "
                     "ek_eslestir çağrılmış olmalıdır."),
    )
    def hakem_dosyasi() -> dict:
        """4.10: kararsız ek/belge durumlarının hakemlik dosyası (metin alanları onaya bağlı)."""
        oturum = durum.al()
        _en_az(oturum, SessionStage.MATCHED, "Hakem dosyası için önce ek_eslestir çağırın.")
        rapor = oturum.engine.matching
        analiz = oturum.engine.analysis
        if rapor is None or analiz is None:
            raise AracHatasi("Eşleştirme verisi bulunamadı; önce ek_eslestir çağırın.")
        onay_durumu = _onay_durumu(oturum)
        onayli = bool(onay_durumu["onayli"])
        ekler = {a.annex_number: a for a in analiz.annexes}
        adaylar = [_unmatched_ozeti(u, oturum, onayli) for u in rapor.unmatched_documents]
        belge_yok = []
        for no in rapor.unmatched_annexes:
            ek = ekler.get(no)
            baglamlar = ([_kes(r.context) for r in ek.references if r.context][:3]
                         if ek is not None and onayli else [])
            belge_yok.append({
                **(_ek_ozeti(ek, onayli) if ek is not None else {"ek_no": no}),
                "atif_baglamlari": baglamlar,
                # bu eke en iyi aday gösterilenler önce
                "adaylar": sorted(adaylar, key=lambda a: (a["en_iyi_ek_adayi"] != no,
                                                          -(a["en_iyi_skor"] or 0)))[:5],
            })
        belgeler = {b.id: i for i, b in enumerate(oturum.engine.documents, 1)}
        dusuk = [{
            "eslesme_id": m.id, "ek_no": m.annex_number, "belge_id": m.document_id,
            "alt_belge_id": m.segment_id, "guven": m.confidence,
            "belge_no": belgeler.get(m.document_id, 0),
            "gerekce": _kes(m.rationale) if onayli else "",
        } for m in rapor.matches
            if m.status.value != "user_rejected" and m.confidence < 90]   # Kesin altı (KUSUR-65)
        sonuc = {
            "asama": oturum.stage.value,
            "belge_bulunamayan_ekler": belge_yok,
            "dusuk_guvenli_eslesmeler": dusuk,
            "acikta_kalan_sayisi": len(adaylar),
            "karar_notu": ("Karar verirken yalnız gerekli sayfaları sayfa_metni ile okuyun; "
                           "uygulamadan önce kullanıcıya gösterin. Uydurma ek/belge oluşturmayın."),
            **_onay_bayraklari(onay_durumu),
        }
        _alanlari_gunlukle(oturum, "hakem_dosyasi", onay_durumu, sonuc)
        return sonuc

    # ------------------------------------------------------ onay kapısı (4.6)
    @server.tool(
        name="veri_gonderme_onayi_iste",
        description=("Müvekkil metninin istemciye gönderilmesi için onay DURUMUNU ve sorumluluk "
                     "reddi taslağını döner. Bu araç ONAY VERMEZ: onayı yalnız kullanıcı, "
                     "masaüstü uygulamasından ya da yerel yapılandırmadan verir."),
    )
    def veri_gonderme_onayi_iste() -> dict:
        """Onay durumu + sorumluluk reddi taslağı (onayı araç vermez)."""
        oturum = durum.al()
        bilgi = _onay_durumu(oturum)
        bilgi.update(_onay_bayraklari(bilgi))     # onay_gerekli bayrağı her araçta ortak
        bilgi.pop("dava_kimligi", None)           # KUSUR-39: istemci kimlik/yol öğrenemez
        yasal_degisti = bilgi.get("onay_kaynagi") == "yasal_metin_degisti"
        bilgi.update({
            "belge_sayisi": len(oturum.engine.documents),
            "sayfa_sayisi": sum(b.page_count for b in oturum.engine.documents),
            "sorumluluk_metni": yasal_metinler.SORUMLULUK_REDDI,
            "karakter_siniri": SAYFA_KARAKTER_SINIRI,
            "mesaj": yasal_metinler.YASAL_METIN_DEGISTI if yasal_degisti else (
                "Onay verilmeden hiçbir müvekkil metni gönderilmez; araçlar yalnız üst bilgi "
                "döner. Onayı yalnız kullanıcı verir: EKLE masaüstü uygulamasında bu davayı açıp "
                "Dava ▸ 'MCP veri onayı…' penceresinden. Onay dava başına bir kezdir; klasördeki "
                "belgeler değişirse yeniden istenir. Görsel/ham dosya hiçbir koşulda gönderilmez. "
                "Ya da onay_penceresini_ac aracıyla onay penceresini açtırabilirsiniz (araç onay vermez; "
                "kutuyu kullanıcı kendisi işaretler)."
            ),
        })
        return bilgi

    @server.tool(
        name="onay_penceresini_ac",
        description=("EKLE masaüstü uygulamasında veri gönderme ONAY penceresini açar (parametresiz). "
                     "Bu araç ONAY VERMEZ: pencerede sorumluluk reddini okuyup kutuyu işaretleme "
                     "kullanıcıya aittir. Dava açık ve klasör taranmış olmalı."),
    )
    def onay_penceresini_ac() -> dict:
        """Onay penceresini açtırır (kimlik/sürüm/özet sunucuda hesaplanır; çıktıda yol/kimlik yok)."""
        oturum = durum.al()
        motor = oturum.engine
        if motor.petition is None or motor.client_folder is None:
            raise AracHatasi("Önce dava_ac çağırın.")
        if not motor.documents:
            raise AracHatasi("Önce klasor_tara ile klasörü tarayın; onay, taranan belge kümesine "
                             "bağlıdır.")
        simdi = time.monotonic()
        son = _ONAY_PENCERESI_SON["zaman"]
        if son and simdi - son < ONAY_PENCERESI_BEKLEME_SN:
            return {"pencere_acildi": False,
                    "mesaj": "Onay penceresi az önce açıldı; masaüstündeki pencereyi kullanın."}
        kimlik = onay.dava_kimligi(motor.petition, motor.client_folder)
        surum = onay.metin_surumu(oturum)
        ozet = f"{motor.petition.name} · {len(motor.documents)} belge"
        komut, cwd = _onay_penceresi_komutu(kimlik, surum, ozet)
        try:
            subprocess.Popen(komut, cwd=cwd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL, close_fds=True,
                             creationflags=plat_sistem.gizli_surec_bayraklari())
        except OSError:
            return {"pencere_acildi": False,
                    "mesaj": ("Onay penceresi açılamadı. EKLE'yi masaüstünden açıp davayı seçin ve "
                              "Dava ▸ 'MCP veri onayı…' menüsünü kullanın.")}
        _ONAY_PENCERESI_SON["zaman"] = simdi
        return {"pencere_acildi": True,
                "mesaj": ("EKLE masaüstünde onay penceresi açıldı. Sorumluluk reddini okuyup kutuyu "
                          "işaretleme ve onaylama kullanıcıya aittir; onaydan sonra veri_gonderme_onayi_iste "
                          "ile durumu kontrol edin.")}

    # ------------------------------------------------------- yazma araçları (4.3b/4.4)
    @server.tool(
        name="ek_ata",
        description=("Açıkta kalan bir belgeyi (istenirse yalnız bir sayfa aralığını) doğrudan "
                     "bir eke ekler; geri alınabilir tek adım yazar. 'onayla' açıkça true "
                     "değilse işlem UYGULANMAZ, yalnız ne yapılacağı anlatılır (kuru çalışma)."),
    )
    def ek_ata(ek_no: int, belge_id: str, sayfa_araligi: Optional[list[int]] = None,
               onayla: bool = False, alt_belge_id: Optional[str] = None) -> dict:
        """Belgeyi (ya da alt belgesini) bir eke ekler; `onayla=False` ise yalnız plan döner."""
        oturum = durum.al()
        _en_az(oturum, SessionStage.MATCHED, "Belge atamak için önce ek_eslestir çağırın.")
        ek = _ek_no_coz(ek_no)
        belge = _belge_kimligi_coz(oturum, belge_id)
        aralik = _sayfa_araligi_coz(sayfa_araligi)
        alt = _alt_belge_coz(belge, alt_belge_id, aralik)
        sonuc = _kararlari_uygula(oturum, [_karar(
            ExternalDecisionKind.ASSIGN, "ek_ata", annex_number=ek, document_id=belge.id,
            segment_id=alt, page_range=aralik)], onayla)
        return _yazma_sonucu(
            oturum, "ek_ata", onayla, sonuc.message,
            ek_no=sonuc.annex_number,
            belge_id=belge.id,
            belge_no=_belge_no(oturum, belge.id),
            ad=belge.original_name,
            sayfa_araligi=_gosterim_araligi(belge, aralik, alt),
            eslesme_id=sonuc.match_id if onayla else None,
            geri_alinabilir=True,
            geri_alma_notu=("Tek adım geri alınabilir (CaseSession.undo; masaüstünde "
                            "'Geri Al')."),
        )

    @server.tool(
        name="ek_belge_degistir",
        description=("Bir ekin içindeki belgeyi (belge_no: 1 tabanlı sıra) başka bir belge ya da "
                     "sayfa aralığıyla değiştirir; belge sırası/numarası korunur ve işlem geri "
                     "alınabilir. 'onayla' açıkça true değilse uygulanmaz (kuru çalışma)."),
    )
    def ek_belge_degistir(ek_no: int, belge_no: int, yeni_belge: str,
                          sayfa_araligi: Optional[list[int]] = None,
                          onayla: bool = False, alt_belge_id: Optional[str] = None) -> dict:
        """Ekin içindeki tek belgeyi değiştirir; `onayla=False` ise yalnız plan döner."""
        oturum = durum.al()
        _en_az(oturum, SessionStage.MATCHED,
               "Belge değiştirmek için önce ek_eslestir çağırın.")
        ek = _ek_no_coz(ek_no)
        try:
            sira = int(belge_no)
        except (TypeError, ValueError) as hata:
            raise AracHatasi(f"Belge numarası tam sayı olmalı: {belge_no!r}") from hata
        eslesmeler = _ek_eslesmeleri(oturum, ek)
        if not eslesmeler:
            raise AracHatasi(
                f"EK-{ek} içinde değiştirilecek belge yok; önce ek_eslestir ya da ek_ata "
                "kullanın.")
        if not 1 <= sira <= len(eslesmeler):
            raise AracHatasi(
                f"EK-{ek} içinde {len(eslesmeler)} belge var; belge_no {sira} aralık dışında "
                f"(1-{len(eslesmeler)}).")
        eski = eslesmeler[sira - 1]
        eski_belge = _belge_kimligi_coz(oturum, eski.document_id)
        belge = _belge_kimligi_coz(oturum, yeni_belge)
        aralik = _sayfa_araligi_coz(sayfa_araligi)
        alt = _alt_belge_coz(belge, alt_belge_id, aralik)
        if aralik is None and alt is None and belge.id == eski.document_id \
                and eski.segment_id is None:
            raise AracHatasi(
                "Seçilen belge zaten bu eşleşmede; başka bir belge ya da sayfa aralığı verin.")
        sonuc = _kararlari_uygula(oturum, [_karar(
            ExternalDecisionKind.REPLACE, "ek_belge_degistir", match_id=eski.id,
            document_id=belge.id, segment_id=alt, page_range=aralik)], onayla)
        return _yazma_sonucu(
            oturum, "ek_belge_degistir", onayla, sonuc.message,
            ek_no=ek,
            belge_no=sira,
            eski_belge_id=eski_belge.id,
            eski_ad=eski_belge.original_name,
            yeni_belge_id=belge.id,
            yeni_ad=belge.original_name,
            sayfa_araligi=_gosterim_araligi(belge, aralik, alt),
            eslesme_id=sonuc.match_id if onayla else None,
            geri_alinabilir=True,
            geri_alma_notu=("Tek adım geri alınabilir (CaseSession.undo; masaüstünde "
                            "'Geri Al')."),
        )

    @server.tool(
        name="belge_adi_ver",
        description=("Bir belgeye görünen ad verir (yalnız MEVCUT belge kimliklerine; uydurma "
                     "belge oluşturulmaz). İşlem geri alınabilir. 'onayla' açıkça true değilse "
                     "uygulanmaz (kuru çalışma)."),
    )
    def belge_adi_ver(belge_id: str, ad: str, onayla: bool = False) -> dict:
        """Belgenin adını değiştirir; `onayla=False` ise yalnız plan döner."""
        oturum = durum.al()
        _en_az(oturum, SessionStage.MATCHED, "Belge adı vermek için önce ek_eslestir çağırın.")
        belge = _belge_kimligi_coz(oturum, belge_id)
        yeni_ad = (ad or "").strip()
        if not yeni_ad:
            raise AracHatasi("Belge adı boş olamaz.")
        eski_ad = belge.original_name
        if not bool(_onay_durumu(oturum)["onayli"]):
            # KUSUR-59/60/61: onaysız modda istemci adlandıramaz. Ad kabul/ret farkı ("bu ad
            # klasörde var mı?") 1 bitlik varlık kestirimi verirdi; ad zenginleştirme (4.4) yalnız
            # kullanıcı veri gönderme onayından sonra yapılır.
            raise AracHatasi(
                "Belgeye ad vermek için önce kullanıcının veri gönderme onayı gerekir "
                "(veri_gonderme_onayi_iste). Onay masaüstü uygulamasından verilir.")
        ortak = {
            "belge_id": belge.id,
            "belge_no": _belge_no(oturum, belge.id),
            "eski_ad": eski_ad,
            "yeni_ad": yeni_ad,
        }
        if not onayla:
            return _yazma_sonucu(
                oturum, "belge_adi_ver", False,
                f"Belge adı '{eski_ad}' → '{yeni_ad}' olarak değiştirilecek.",
                geri_alinabilir=True,
                geri_alma_notu="Tek adım geri alınabilir (CaseSession.undo).",
                **ortak)
        if yeni_ad == eski_ad:
            return _yazma_cikti(oturum, "belge_adi_ver", {
                "islem": "belge_adi_ver",
                "uygulandi": False,
                "dry_run": False,
                "asama": oturum.stage.value,
                "mesaj": "Ad zaten aynı; değişiklik yapılmadı.",
                "geri_alinabilir": False,
                **ortak,
            })
        try:
            oturum.rename_document(belge.id, yeni_ad)
        except ValueError as hata:
            raise AracHatasi(str(hata)) from hata
        return _yazma_sonucu(
            oturum, "belge_adi_ver", True,
            f"Belge adı '{eski_ad}' → '{yeni_ad}' olarak değiştirildi.",
            geri_alinabilir=True,
            geri_alma_notu="Tek adım geri alınabilir (CaseSession.undo).",
            **ortak)

    @server.tool(
        name="atif_cevapla",
        description=("Dilekçede 'bu atıf bu dilekçenin eki mi?' diye sorulan (cevap bekleyen) şüpheli/aday atıflara "
                     "kullanıcının cevabını işler; masaüstündeki 'evet ek / hayır' cevabıyla AYNI sonucu verir. "
                     "cevaplar=[{kimlik, ek_mi}]: kimlik dilekce_analiz çıktısındaki 'bekleyen_sorular' "
                     "listesinden (S2.1 şüpheli, A3.1 aday), ek_mi true = bu dilekçenin eki, false = ek değil. "
                     "Kısmi cevap serbesttir; cevaplanmayan sorular beklemeye devam eder. Cevaplar işlenince "
                     "askıdaki numara önerisi (numaralari_duzelt) cevaplananlar düşülerek yeniden hesaplanır; çıktıda "
                     "yeni öneri ve kalan sorular döner. Dilekçe metnine dokunduğu için kullanıcı onayı "
                     "(veri_gonderme_onayi_iste) ŞARTTIR; yalnız dilekçe analizinden sonra, kararlar verilmeden önce "
                     "çağrılır. Cevabı kendiniz seçmeyin; kullanıcıya sorun. Geçersiz kimlikte hiçbir cevap "
                     "uygulanmaz. 'onayla' açıkça true değilse UYGULANMAZ (kuru çalışma)."),
    )
    def atif_cevapla(cevaplar: list[dict], onayla: bool = False) -> dict:
        """Atıf sorularına cevap işler; `onayla=False` ise kopya oturumda dener, asıl oturum değişmez."""
        oturum = durum.al()
        motor = oturum.engine
        if motor.original_analysis is None:
            raise AracHatasi("Önce dilekce_analiz çağırın.")
        onay_durumu = _onay_durumu(oturum)
        if not onay_durumu["onayli"]:
            raise AracHatasi("Atıf sorularını yanıtlamak için kullanıcı onayı gerekli (veri_gonderme_onayi_iste); "
                             "onay yokken sorular listelenmez ve cevaplanamaz.")
        if oturum.stage != SessionStage.ANALYZED:
            raise AracHatasi(
                "Atıf soruları kararlardan ÖNCE yanıtlanır; şu an aşama "
                f"'{oturum.stage.value}'. Bunun için dava_ac ile davayı yeniden açıp dilekce_analiz çağırın.")
        bekleyen = {_atif_kimligi(s["tur"], s["key"]): (int(s["key"][0]), int(s["key"][1]))
                    for s in motor.bekleyen_atif_sorulari()}
        evet, hayir = _atif_cevaplarini_coz(cevaplar, bekleyen)
        ozgun = oturum.to_state()
        hedef = oturum
        if not onayla:
            hedef = CaseSession()                 # kopya oturum: asıl nesneye dokunulmaz
            hedef.restore_state(ozgun)
        try:
            hedef.apply_atif_cevaplari(evet, hayir)
        except Exception as hata:                 # noqa: BLE001 — oturum bozulmadan Türkçe hata
            if onayla:
                oturum.restore_state(ozgun)
            if isinstance(hata, ValueError):
                raise AracHatasi(str(hata)) from hata
            log.warning("atif_cevapla uygulanamadı: %s", gizli_hata(hata))
            raise AracHatasi("Atıf cevapları uygulanamadı; oturum önceki haline döndürüldü.") from hata
        yeni = hedef.engine.original_analysis
        kalan = _bekleyen_sorular(hedef, True)
        oneri = yeni.proposed_fix if yeni is not None else None
        duzeltme = None
        if oneri is not None:
            duzeltme = {"esleme": {str(k): v for k, v in oneri.mapping.items()},
                        "etkilenen_atif_sayisi": len(oneri.affected_references)}
        gerekli = bool(yeni is not None and yeni.needs_numbering_confirmation)
        askida = bool(gerekli and oneri is None and kalan)
        if oneri is not None:
            sonraki = "Numara düzeltme önerisi hazır: numaralari_duzelt ile uygulayın ya da kararlari_tamamla."
        elif kalan:
            sonraki = "Kalan soruları kullanıcıya iletip atif_cevapla ile cevaplayın."
        else:
            sonraki = "Bekleyen soru kalmadı; kararlari_tamamla ile devam edin."
        n_evet, n_hayir = len(evet), len(hayir)
        return _yazma_sonucu(
            oturum, "atif_cevapla", onayla,
            f"{n_evet + n_hayir} atıf cevaplandı ({n_evet} ek, {n_hayir} ek değil); {len(kalan)} soru bekliyor. {sonraki}",
            cevaplanan_sayisi=n_evet + n_hayir,
            ek_olarak_eklenen_sayisi=n_evet,
            ek_degil_sayisi=n_hayir,
            ek_sayisi=len(yeni.annexes) if yeni is not None else 0,
            ek_nolar=sorted({a.annex_number for a in yeni.annexes}) if yeni is not None else [],
            oneri_duzeltme=duzeltme,
            duzeltme_gerekli=gerekli,
            oneri_askida=askida,
            bekleyen_soru_sayisi=len(kalan),
            bekleyen_sorular=kalan,
            geri_alinabilir=False,
            geri_alma_notu=("Atıf cevapları geri alma yığınına yazılmaz; değiştirmek için dava_ac ile dava yeniden "
                            "açılıp analiz ve cevaplar yinelenir."),
        )

    @server.tool(
        name="numaralari_duzelt",
        description=("Dilekçe metnindeki ek numaralarını okuma sırasına göre düzeltir (yalnız "
                     "dilekçe analizinden SONRA, eşleştirmeden ÖNCE). 'onayla' açıkça true "
                     "değilse uygulanmaz: yalnız önerilen eşleme anlatılır (kuru çalışma)."),
    )
    def numaralari_duzelt(onayla: bool = False, delil_tablosu_da: bool = False) -> dict:
        """Ek numarası düzeltmesini uygular; `onayla=False` ise yalnız öneriyi anlatır."""
        oturum = durum.al()
        analiz = oturum.engine.analysis
        if analiz is None:
            raise AracHatasi("Önce dilekce_analiz çağırın.")
        if oturum.stage != SessionStage.ANALYZED:
            raise AracHatasi(
                "Ek numaraları eşleştirmeden ÖNCE düzeltilir; şu an aşama "
                f"'{oturum.stage.value}'. Düzeltme için dava_ac ile davayı yeniden açıp dilekce_analiz çağırın.")
        oneri = analiz.proposed_fix
        if oneri is None and any("elle kontrol" in i.message for i in analiz.issues):
            # Rakamsız ("birinci ekte", "EK-BİR") ya da 0 numaralı atıf yüzünden öneri üretilmedi: "tutarsızlık yok" DENMEZ
            return {
                "islem": "numaralari_duzelt",
                "uygulandi": False,
                "dry_run": not onayla,
                "asama": oturum.stage.value,
                "duzeltme_gerekli": True,
                "elle_kontrol_gerekli": True,
                "geri_alinabilir": False,
                "mesaj": ("Bazı ek numaraları otomatik işlenemiyor (rakamla yazılmamış ya da 0 numaralı), bu yüzden "
                          "numaralar otomatik düzeltilemez; dilekçe değiştirilmedi. Kullanıcıya numaraları dilekçede elle "
                          "kontrol etmesini söyleyin. Olduğu gibi devam etmek için kararlari_tamamla çağırın."),
            }
        if oneri is None and analiz.needs_numbering_confirmation and oturum.engine.bekleyen_atif_sorulari():
            # Madde 2: sorulan (cevapsız) şüpheli/aday atıf varken numara önerisi üretilmez (yanlış öneri riski)
            return {
                "islem": "numaralari_duzelt",
                "uygulandi": False,
                "dry_run": not onayla,
                "asama": oturum.stage.value,
                "duzeltme_gerekli": True,
                "oneri_askida": True,
                "geri_alinabilir": False,
                "mesaj": ("Numara tutarsızlığı var ancak cevaplanmamış şüpheli/aday atıf soruları ('yabanci_atiflar', "
                          "'aday_atiflar') olduğu için düzeltme önerisi üretilmedi: bu atıfların kimin eki olduğu "
                          "belirlenmeden numara düzeltmesi yapılmaz. Soruları ('bekleyen_sorular') kullanıcıya iletin ve "
                          "cevabını atif_cevapla ile uygulayın (öneri yeniden hesaplanır); ya da kararlari_tamamla ile "
                          "numaralar olduğu gibi bırakılır."),
            }
        if oneri is None:
            return {
                "islem": "numaralari_duzelt",
                "uygulandi": False,
                "dry_run": not onayla,
                "asama": oturum.stage.value,
                "duzeltme_gerekli": False,
                "geri_alinabilir": False,
                "mesaj": ("Dilekçede düzeltilecek ek numarası tutarsızlığı yok; işlem yapılmadı. "
                          "İlerlemek için kararlari_tamamla çağırın."),
            }
        kararlar = [_karar(ExternalDecisionKind.APPLY_NUMBERING_FIX, "numaralari_duzelt", value=True)]
        if delil_tablosu_da and not analiz.has_evidence_table:    # iki karar TEK adımda (masaüstü gibi)
            kararlar.append(_karar(ExternalDecisionKind.ADD_TABLE, "numaralari_duzelt", value=True))
        sonuc = _kararlari_uygula(oturum, kararlar, onayla)
        return _yazma_sonucu(
            oturum, "numaralari_duzelt", onayla, sonuc.message,
            esleme={str(k): v for k, v in oneri.mapping.items()},
            etkilenen_atif_sayisi=len(oneri.affected_references),
            geri_alinabilir=False,
            geri_alma_notu=("Dilekçe kararları geri alma yığınına yazılmaz; geri almak için "
                            "dava_ac ile dava yeniden açılıp kararlar yinelenir."),
            yan_etki=("Dilekçedeki delil tablosu sorusu da bu kararla HAYIR olarak yanıtlanır; "
                      "hem düzeltme hem tablo isteniyorsa delil_tablosu_da=true verin."),
        )

    @server.tool(
        name="delil_tablosu_ekle",
        description=("Dilekçe sonuna HMK deliller tablosunu (Ek No | Belge Niteliği | İspat "
                     "Konusu) ekler (yalnız analizden SONRA, eşleştirmeden ÖNCE). 'onayla' "
                     "açıkça true değilse uygulanmaz (kuru çalışma)."),
    )
    def delil_tablosu_ekle(onayla: bool = False) -> dict:
        """Delil tablosu ekleme kararını uygular; `onayla=False` ise yalnız plan döner."""
        oturum = durum.al()
        analiz = oturum.engine.analysis
        if analiz is None:
            raise AracHatasi("Önce dilekce_analiz çağırın.")
        if oturum.stage != SessionStage.ANALYZED:
            raise AracHatasi(
                "Delil tablosu eşleştirmeden ÖNCE eklenir; şu an aşama "
                f"'{oturum.stage.value}'. Tablo için dava_ac ile davayı yeniden açıp dilekce_analiz çağırın.")
        satir = len(analiz.annexes)
        if analiz.has_evidence_table:
            return {
                "islem": "delil_tablosu_ekle",
                "uygulandi": False,
                "dry_run": not onayla,
                "asama": oturum.stage.value,
                "tablo_var": True,
                "geri_alinabilir": False,
                "mesaj": ("Dilekçede delil tablosu zaten var; işlem yapılmadı. "
                          "İlerlemek için kararlari_tamamla çağırın."),
            }
        sonuc = _kararlari_uygula(oturum, [_karar(
            ExternalDecisionKind.ADD_TABLE, "delil_tablosu_ekle", value=True)], onayla)
        ek_yok = ({"uyari": "Çıkarılacak ek yok: dilekçede ek atfı bulunmadığı için tabloya satır "
                            "eklenemez (0 satır)."} if satir == 0 else {})
        # S26 / HMK m.194/2: ispat konusu boş kalacak ekler (tablo yazımı değişmez; yalnız uyarı)
        ispat_bos = ispat_konusu_bos_ekler(analiz.annexes)
        return _yazma_sonucu(
            oturum, "delil_tablosu_ekle", onayla, sonuc.message,
            satir_sayisi=satir, **ek_yok,
            ispat_konusu_bos=ispat_bos, hmk_uyarisi=hmk_194_2_uyarisi(ispat_bos),
            sutunlar=["Ek No", "Belge Niteliği", "İspat Konusu"],
            geri_alinabilir=False,
            geri_alma_notu=("Dilekçe kararları geri alma yığınına yazılmaz; geri almak için "
                            "dava_ac ile dava yeniden açılıp kararlar yinelenir."),
            yan_etki=("Dilekçedeki ek numarası düzeltme sorusu da bu kararla HAYIR olarak "
                      "yanıtlanır (düzeltme için ayrıca numaralari_duzelt çağırın)."),
        )

    @server.tool(
        name="delil_ek_dizisi",
        description=("Dilekçede hem 'Delil N' hem 'Ek N' numaraları geçiyorsa (dilekce_analiz çıktısında "
                     "delil_ek_birlikte=true ve delil_ek_sorusu dolu) bunların iki ayrı numara dizisi mi "
                     "('ayri') yoksa tek dizi mi ('tek') olduğunu kaydeder; dilekçe buna göre yeniden "
                     "analiz edilir (yalnız analizden SONRA, eşleştirmeden ÖNCE). Soruyu KULLANICIYA "
                     "sorun, kendiniz seçmeyin. 'ayri': Delil dizisi kendi içinde denetlenir (yalnız "
                     "uyarı; numaraları değiştirilmez, ek listesine girmez). 'tek': Delil N = Ek N, hepsi "
                     "tek ek listesi. 'ayri' seçildiğinde Delil belgeleri ek paketine GİRMEZ; sonuçtaki "
                     "'delil_ayri_uyarisi' metnini kullanıcıya MUTLAKA iletin (dilekçede o delile bir ek "
                     "atfı eklenirse belge pakete girer). 'onayla' açıkça true değilse uygulanmaz "
                     "(kuru çalışma)."),
    )
    def delil_ek_dizisi(dizi: str, onayla: bool = False) -> dict:
        """"Delil/Ek dizisi" cevabını uygular; `onayla=False` ise kopya oturumda dener, asıl oturum değişmez."""
        oturum = durum.al()
        analiz = oturum.engine.original_analysis
        if analiz is None:
            raise AracHatasi("Önce dilekce_analiz çağırın.")
        if oturum.stage != SessionStage.ANALYZED:
            raise AracHatasi(
                "Delil/Ek dizisi eşleştirmeden ÖNCE belirlenir; şu an aşama "
                f"'{oturum.stage.value}'. Bunun için dava_ac ile davayı yeniden açıp dilekce_analiz çağırın.")
        ham = _tr_kucuk(str(dizi or "")).strip().replace("ı", "i")
        secim = {"ayri": "ayri", "iki ayri dizi": "ayri", "iki ayri": "ayri",
                 "tek": "tek", "tek dizi": "tek"}.get(ham)
        if secim not in DELIL_EK_CEVAPLARI:
            raise AracHatasi("dizi 'ayri' (iki ayrı dizi) ya da 'tek' (tek dizi) olmalı.")
        if not analiz.delil_ek_birlikte:
            return {
                "islem": "delil_ek_dizisi", "uygulandi": False, "dry_run": not onayla,
                "asama": oturum.stage.value, "geri_alinabilir": False,
                "mesaj": ("Dilekçede 'Delil N' ile 'Ek N' birlikte kullanılmıyor; işlem yapılmadı. "
                          "İlerlemek için kararlari_tamamla çağırın."),
            }
        hedef = oturum
        if not onayla:
            hedef = CaseSession()                 # kopya oturum: asıl nesneye dokunulmaz
            hedef.restore_state(oturum.to_state())
        try:
            hedef.apply_delil_ek_answer(secim)
        except ValueError as hata:
            raise AracHatasi(str(hata)) from hata
        yeni = hedef.engine.original_analysis
        etiket = "iki ayrı dizi" if secim == "ayri" else "tek dizi"
        return _yazma_sonucu(
            oturum, "delil_ek_dizisi", onayla,
            f"Delil ve Ek numaraları {etiket} olarak işlenecek.",
            dizi=secim,
            ek_sayisi=len(yeni.annexes),
            tutarsizlik_turleri=[i.type.value for i in yeni.issues],
            numaralandirma_sorusu=bool(yeni.needs_numbering_confirmation),
            # 'ayri' ise uyarı metni (Delil belgeleri pakete girmez); istemci bunu kullanıcıya iletmeli. 'tek' ise None.
            delil_ayri_uyarisi=hedef.engine.delil_ayri_uyarisi(),
            geri_alinabilir=False,
            geri_alma_notu=("Cevap geri alma yığınına yazılmaz; değiştirmek için dava_ac ile dava yeniden "
                            "açılıp dilekce_analiz sonrası yeniden cevap verilir."),
        )

    @server.tool(
        name="onceki_son_ek_no_belirle",
        description=("Dava ayarı 'önceki dilekçenin son ek numarası' (uzun davalarda ek numaraları dilekçeden dilekçeye "
                     "ardışık gider: önceki dilekçe EK-1…EK-7 sunduysa 7 verin, bu dilekçenin ekleri EK-8'den başlar). "
                     "0 = önceki dilekçe yok. Ayar dilekçeyi etkiler: ek numarası denetimi ve okuma sırasına göre "
                     "numara önerisi N+1'den başlar (EK-1…EK-N eksik sayılmaz), metindeki EK-1…EK-N atıfları bu "
                     "dilekçenin eki sayılmaz ('yabanci_atiflar'a düşer, sorulur), çekmeceden eklenen yeni ek "
                     "max(mevcut, N)+1 olur. dava_ac'tan sonra (dilekce_analiz'den önce) ya da analizden sonra, "
                     "eşleştirmeden ÖNCE çağrılır; analiz yapılmışsa dilekçe hemen yeniden değerlendirilir. "
                     "dilekce_analiz çıktısında devam_sorusu doluysa (ekler EK-k'dan tutarlı başlıyor) kullanıcıya "
                     "sorun: Evet → son_ek_no=k-1, Hayır → son_ek_no=0. Değeri kendiniz seçmeyin; kullanıcıdan alın. "
                     "'onayla' açıkça true değilse uygulanmaz (kuru çalışma)."),
    )
    def onceki_son_ek_no_belirle(son_ek_no: int, onayla: bool = False) -> dict:
        """Dava ayarını yazar; `onayla=False` ise kopya oturumda dener, asıl oturum değişmez."""
        oturum = durum.al()
        try:
            n = int(son_ek_no)
        except (TypeError, ValueError) as hata:
            raise AracHatasi(f"son_ek_no tam sayı olmalı: {son_ek_no!r}") from hata
        if isinstance(son_ek_no, bool) or n < 0:
            raise AracHatasi("son_ek_no 0 ya da daha büyük bir tam sayı olmalı (0 = önceki dilekçe yok).")
        if n > 9999:
            raise AracHatasi("son_ek_no en çok 9999 olabilir.")
        if oturum.stage not in (SessionStage.OPENED, SessionStage.ANALYZED):
            raise AracHatasi(
                "Önceki dilekçenin son ek numarası eşleştirmeden ÖNCE belirlenir; şu an aşama "
                f"'{oturum.stage.value}'. Bunun için dava_ac ile davayı yeniden açın.")
        hedef = oturum
        if not onayla:
            hedef = CaseSession()                 # kopya oturum: asıl nesneye dokunulmaz
            hedef.restore_state(oturum.to_state())
        sonuc = hedef.set_onceki_son_ek_no(n)
        yeni = hedef.engine.original_analysis
        ek = {}
        if yeni is not None:
            ek = dict(ek_sayisi=len(yeni.annexes), ek_nolar=sorted({a.annex_number for a in yeni.annexes}),
                      yabanci_atif_sayisi=len(yeni.foreign_references),
                      tutarsizlik_turleri=[i.type.value for i in yeni.issues],
                      numaralandirma_sorusu=bool(yeni.needs_numbering_confirmation),
                      devam_sorusu=hedef.engine.devam_question())
        etiket = f"EK-{n + 1}'den başlayacak" if n else "yok (numaralar 1'den başlar)"
        return _yazma_sonucu(
            oturum, "onceki_son_ek_no_belirle", onayla,
            f"Önceki dilekçenin son ek numarası {n} olarak ayarlanacak; ekler {etiket}.",
            son_ek_no=n, degisti=bool(sonuc["degisti"]), yeniden_analiz=bool(sonuc["yeniden_analiz"]),
            geri_alinabilir=False,
            geri_alma_notu=("Ayar geri alma yığınına yazılmaz; değiştirmek için aynı aracı yeni değerle "
                            "(eşleştirmeden önce) çağırın."),
            **ek,
        )

    @server.tool(
        name="kararlari_tamamla",
        description=("Dilekçe kararlarını 'değişiklik yok' diyerek tamamlar (ek numarası "
                     "düzeltmesi ve delil tablosu EKLENMEZ; dilekçe olduğu gibi kalır) ve "
                     "klasör taramasına geçişi açar. Dilekçede düzeltme/tablo gerekmediğinde "
                     "ya da kullanıcı istemediğinde kullanılır. 'onayla' açıkça true değilse "
                     "uygulanmaz (kuru çalışma)."),
    )
    def kararlari_tamamla(onayla: bool = False) -> dict:
        """ANALYZED → DECIDED geçişi; masaüstündeki 'hayır/değişiklik yok' yanıtıyla aynı çağrı."""
        oturum = durum.al()
        if oturum.engine.analysis is None:
            raise AracHatasi("Önce dilekce_analiz çağırın.")
        if oturum.stage != SessionStage.ANALYZED:
            return {
                "islem": "kararlari_tamamla", "uygulandi": False, "dry_run": not onayla,
                "asama": oturum.stage.value, "geri_alinabilir": False,
                "mesaj": "Dilekçe kararları zaten verilmiş; işlem yapılmadı.",
            }
        if not onayla:
            return {
                "islem": "kararlari_tamamla", "uygulandi": False, "dry_run": True,
                "asama": oturum.stage.value, "geri_alinabilir": False,
                "mesaj": ("Uygulansaydı: dilekçede ek numarası düzeltmesi ve delil tablosu "
                          "eklenmeden kararlar tamamlanır. Uygulamak için onayla=true verin."),
            }
        oturum.decide(apply_fix=False, add_table=bool(oturum.engine.add_table))
        return {
            "islem": "kararlari_tamamla", "uygulandi": True, "dry_run": False,
            "degisiklik_yok": True,
            "asama": oturum.stage.value, "geri_alinabilir": False,
            "mesaj": "Dilekçe kararları tamamlandı (değişiklik yapılmadı); klasor_tara çağrılabilir.",
        }

    # ------------------------------------------- çeviri / dışa aktarma (4.3c)
    # Bu iki araç için yerel yardımcılar. Ağır pdf motoru/şema parçaları yalnız çağrı anında
    # içe aktarılır (sunucu açılışı hızlı kalsın; hiçbir modül HTTP isteği atmaz).
    MODLAR: dict[str, tuple[str, str]] = {
        "tek pdf": ("single_merged", "Tek PDF"),
        "tek bırlesık pdf": ("single_merged", "Tek PDF"),
        "tek bırleşık pdf": ("single_merged", "Tek PDF"),
        "bırlesık pdf": ("single_merged", "Tek PDF"),
        "bırleşık pdf": ("single_merged", "Tek PDF"),
        "single_merged": ("single_merged", "Tek PDF"),
        "ayrı": ("separate_folder", "Ayrı"),
        "ayrı pdf": ("separate_folder", "Ayrı"),
        "ayrı klasor": ("separate_folder", "Ayrı"),
        "ayrı klasör": ("separate_folder", "Ayrı"),
        "separate_folder": ("separate_folder", "Ayrı"),
        "ikisi": ("both", "İkisi"),
        "ikisi birden": ("both", "İkisi"),
        "both": ("both", "İkisi"),
        "uyap": ("uyap_packed", "UYAP"),
        "uyap paketi": ("uyap_packed", "UYAP"),
        "uyap_packed": ("uyap_packed", "UYAP"),
    }
    #: İstemciye gösterilecek geçerli mod listesi (hata mesajlarında kullanılır).
    MOD_LISTESI = "'Tek PDF', 'Ayrı', 'İkisi', 'UYAP'"

    def _mod_anahtari(ham) -> str:
        """Mod adını Türkçe'ye duyarlı biçimde küçültür (I/İ ve ı/i bozulmadan)."""
        metin = " ".join(str(ham).split())
        return metin.replace("İ", "i").replace("I", "ı").lower()

    def _mod_coz(ham) -> tuple[object, str]:
        """Dış istemciden gelen mod adını `(ExportMode, etiket)` çiftine çevirir."""
        from src.models.schemas import ExportMode       # şemadaki tanım (kopya yok)

        if ham is None or not str(ham).strip():
            raise AracHatasi(f"Dışa aktarma modu gerekli. Geçerli modlar: {MOD_LISTESI}.")
        anahtar = _mod_anahtari(ham)
        if anahtar not in MODLAR:
            raise AracHatasi(
                f"Geçersiz mod: {ham!r}. Geçerli modlar: {MOD_LISTESI}.")
        kod, etiket = MODLAR[anahtar]
        return ExportMode(kod), etiket

    def _ceviri_satiri(oturum: CaseSession, m: MatchResult, tr) -> dict:
        """Tek çevirinin METİNSİZ özeti (istemciye çeviri metni gönderilmez)."""
        from src.pdf_engine.translator_stamper import ceviri_zaman_asimi

        belge = next((b for b in oturum.engine.documents if b.id == tr.document_id), None)
        return {
            "eslesme_id": m.id,
            "ek_no": m.annex_number,
            "belge_no": m.order_in_annex,
            "belge_id": tr.document_id,
            "ad": belge.original_name if belge is not None else "",
            "kaynak_dil": tr.source_language,
            "hedef_dil": tr.target_language,
            "model": tr.model,
            "metin_uzunlugu": len(tr.translated_text or ""),
            "zaman_asimi": bool(ceviri_zaman_asimi(tr)),
            "ceviri_pdf": str(tr.pdf_path) if tr.pdf_path is not None else None,
        }

    def _dilekce_ayri_bilgisi(sonuc) -> dict:
        """UYAP paketinde dilekçenin AYRI dosya olarak yazılan PDF'i (``ExportResult.petition_pdf``).

        ``dilekce_ayri_dosya`` ve ``dilekce_boyut_bayt`` her zaman döner; ``dilekce_pdf`` (yol) diğer çıktı
        dosyaları gibi yalnız onaylı modda verilir (onaysızda `disa_aktar` bu alanı çıkarır).
        """
        yol = getattr(sonuc, "petition_pdf", None)
        if yol is None:
            return {"dilekce_ayri_dosya": False, "dilekce_pdf": None, "dilekce_boyut_bayt": None}
        try:
            boyut: Optional[int] = Path(yol).stat().st_size
        except OSError:
            boyut = None
        return {"dilekce_ayri_dosya": True, "dilekce_pdf": str(yol), "dilekce_boyut_bayt": boyut}

    def _disa_aktarma_ozeti(sonuc) -> dict:
        """`ExportResult` alanlarının JSON dostu özeti (dosya yolları metin olarak)."""
        return {
            "birlesik_pdf": str(sonuc.merged_pdf) if sonuc.merged_pdf is not None else None,
            **_dilekce_ayri_bilgisi(sonuc),
            "ayri_dosyalar": [str(p) for p in sonuc.separate_files],
            "sinir_asilan_dosyalar": [str(p) for p in sonuc.oversized_files],
            "uyap_dosyalari": [
                {
                    "sira": pf.order,
                    "dosya": str(pf.path),
                    "boyut_mb": round(float(pf.size_mb), 2),
                    "sayfa": pf.pages,
                    "icerik": list(pf.contents),
                    "sikistirma": list(pf.compression),
                }
                for pf in sonuc.packed_files
            ],
            "toplam_sayfa": sonuc.total_pages,
            "uyarilar": list(sonuc.warnings),
        }

    @server.tool(
        name="cevir",
        description=("Yabancı dildeki belgeleri YEREL modelle (Ollama) Türkçeye çevirir. BU SÜRÜMDE "
                     "yerel çeviri yoktur: araç yerel model çalıştırmaz, yönlendirme döner "
                     "(ceviri_bekleyenler → sayfa_metni → ceviri_ver). Yerel çeviri açıksa: çeviri "
                     "METNİ döndürmez; yalnız belge düzeyinde özet (dil, model, uzunluk, zaman "
                     "aşımı). 'ek_no' verilirse yalnız o ekin belgeleri raporlanır (çeviri "
                     "motoru işaretli tüm belgeleri çevirir, aynı iş yinelenmez). Ollama yoksa "
                     "açık Türkçe hata döner; sunucu çökmez."),
    )
    def cevir(ek_no: Optional[int] = None) -> dict:
        """Yabancı belgeleri çevirir; Ollama yoksa anlaşılır Türkçe hata verir."""
        from src.ai_local import ollama_client

        if not features.yerel_ceviri_etkin():
            # 04.11.2026: yerel çeviri ilk sürümde askıda; yerel model ÇALIŞTIRILMAZ. İstemci kendi
            # yapay zekâsıyla çevirir ve ceviri_ver ile iletir.
            return {
                "islem": "cevir",
                "uygulandi": False,
                "yerel_ceviri": False,
                "mesaj": CEVIRI_YONLENDIRME,
            }
        oturum = durum.al()
        _en_az(oturum, SessionStage.MATCHED,
               "Çeviri için önce ekler eşleştirilmeli (ek_eslestir).")
        motor = oturum.engine
        ek = _ek_no_coz(ek_no) if ek_no is not None else None
        if ek is not None:
            analiz = motor.analysis
            numaralar = {a.annex_number for a in analiz.annexes} if analiz is not None else set()
            if ek not in numaralar:
                raise AracHatasi(
                    f"Dilekçede EK-{ek} bulunamadı. Ek numaralarını 'dilekce_analiz' ile "
                    "görebilirsiniz.")
            if not _ek_eslesmeleri(oturum, ek):
                raise AracHatasi(
                    f"EK-{ek} için eşleşmiş belge yok; önce ek_ata ile belge bağlayın.")

        # Ollama kapalıysa çeviri yapılamaz: açık hata (çökme yok, diğer araçlar çalışır).
        if not getattr(motor, "use_llm", True):
            raise AracHatasi(
                "Çeviri yapılamadı: bu oturumda yerel yapay zekâ (Ollama) KAPALI. Çeviri "
                "masaüstü uygulamasında 'Yapay zekâ kullan' açıkken yapılır; diğer araçlar "
                "çalışmaya devam eder.")
        if not ollama_client.is_available():
            raise AracHatasi(
                "Çeviri yapılamadı: Ollama çalışmıyor ya da kurulu değil. "
                "Ollama'yı başlatıp yerel modeli (qwen2.5:14b) yükleyin; dosya işlemleri "
                "çalışmaya devam eder.")

        onceki = set(motor.translations)
        try:
            oturum.translate()
        except ValueError as hata:
            raise AracHatasi(str(hata)) from hata
        except Exception as hata:       # noqa: BLE001 — çeviri hatası sunucuyu düşürmesin
            raise AracHatasi(f"Çeviri tamamlanamadı: {hata}") from hata

        kapsam = (_ek_eslesmeleri(oturum, ek) if ek is not None
                  else list(motor.matching.matches))
        satirlar = [_ceviri_satiri(oturum, m, motor.translations[m.id])
                    for m in kapsam if m.id in motor.translations]
        yeni = [s for s in satirlar if s["eslesme_id"] not in onceki]
        kalanlar = [
            {"eslesme_id": m.id, "ek_no": m.annex_number, "ad": "", "sebep": "çeviri işareti kapalı"}
            for m in (motor.untranslated_foreign() if ek is None else
                      [x for x in _ek_eslesmeleri(oturum, ek) if not x.translate])
        ]
        if yeni:
            mesaj = (f"{len(yeni)} belge çevrildi (yerel model). Çeviri dosyaları çıktı "
                     "klasörünün '_calisma/ceviriler' altında.")
        elif satirlar:
            mesaj = "Çevrilecek yeni belge yok; hazır çeviriler kullanılıyor."
        else:
            mesaj = ("Çevrilecek belge bulunamadı: kapsamdaki belgeler Türkçe ya da çeviri "
                     "işareti kapalı.")
        return {
            "islem": "cevir",
            "ek_no": ek,
            "asama": oturum.stage.value,
            "kapsam_belge_sayisi": len(kapsam),
            "cevrilen_belge_sayisi": len(satirlar),
            "yeni_ceviri_sayisi": len(yeni),
            "zaman_asimi_sayisi": sum(1 for s in satirlar if s["zaman_asimi"]),
            "ceviriler": satirlar,
            "cevrilmeyenler": kalanlar,
            "mesaj": mesaj,
        }

    # ------------------------------------------- istemci (MCP) çevirisi
    def _ceviri_hedefleri(oturum: CaseSession, belge: ClientDocument,
                          alt: Optional[str]) -> list[MatchResult]:
        """Belgenin (alt belgenin) bağlı olduğu reddedilmemiş eşleşmeler; yoksa/çok anlamlıysa Türkçe hata."""
        rapor = oturum.engine.matching
        if rapor is None:
            raise AracHatasi("Eşleştirme verisi yok; önce ek_eslestir çağırın.")
        adaylar = [m for m in rapor.matches
                   if m.document_id == belge.id and m.status.value != "user_rejected"]
        if alt is not None:
            adaylar = [m for m in adaylar if m.segment_id == alt]
        elif len({m.segment_id for m in adaylar}) > 1:
            raise AracHatasi("Bu belgenin birden çok parçası eşleşmiş; hangisinin çevrildiğini "
                             "alt_belge_id ile belirtin (ceviri_bekleyenler çıktısına bakın).")
        if not adaylar:
            raise AracHatasi("Bu belge (alt belge) henüz hiçbir eke eşleşmemiş; önce ek_eslestir/ek_ata "
                             "ile bir eke bağlayın.")
        return sorted(adaylar, key=lambda m: (m.annex_number, m.order_in_annex))

    def _ceviri_sayfalari_coz(ham) -> dict[int, str]:
        """`sayfalar` girdisini doğrular → {sayfa(1 tabanlı): metin}. Sınırlar: sayfa ≤ 8000 karakter, çağrı ≤ 20 sayfa."""
        if not isinstance(ham, (list, tuple)) or not ham:
            raise AracHatasi("En az bir sayfa verin: sayfalar=[{\"sayfa\": 1, \"metin\": \"...\"}].")
        if len(ham) > CEVIRI_EN_COK_SAYFA:
            raise AracHatasi(f"Bir çağrıda en çok {CEVIRI_EN_COK_SAYFA} sayfa verilebilir; verilen: {len(ham)}. "
                             "Belgeyi birden çok çağrıya bölün.")
        sonuc: dict[int, str] = {}
        for oge in ham:
            if not isinstance(oge, dict) or "sayfa" not in oge or "metin" not in oge:
                raise AracHatasi("Her öğe {\"sayfa\": tam sayı, \"metin\": metin} biçiminde olmalı.")
            sayfa, metin = oge["sayfa"], oge["metin"]
            if isinstance(sayfa, bool) or not isinstance(sayfa, int):
                raise AracHatasi(f"Sayfa numarası tam sayı olmalı: {sayfa!r}")
            if not isinstance(metin, str):
                raise AracHatasi(f"Sayfa {sayfa}: çeviri metni boş olamaz.")
            if len(metin) > CEVIRI_SAYFA_KARAKTER_SINIRI:
                raise AracHatasi(f"Sayfa {sayfa}: çeviri metni en çok {CEVIRI_SAYFA_KARAKTER_SINIRI} karakter "
                                 f"olabilir (verilen: {len(metin)}).")
            # Doğrulama, çıktıya gerçekten yazılacak (normalize edilmiş) metin üzerinden yapılır;
            # yalnız sıfır genişlikli/kontrol karakterlerinden oluşan metin boş sayılır.
            metin = ts.normalize_text(metin)
            if not metin:
                raise AracHatasi(f"Sayfa {sayfa}: çeviri metni boş olamaz (yalnız görünmez/kontrol "
                                 "karakterleri içeriyor).")
            en_uzun = max((len(k) for k in metin.split()), default=0)
            if en_uzun > CEVIRI_KELIME_KARAKTER_SINIRI:
                raise AracHatasi(f"Sayfa {sayfa}: tek bir kelime en çok {CEVIRI_KELIME_KARAKTER_SINIRI} "
                                 f"karakter olabilir (bulunan: {en_uzun}); boşluksuz uzun diziler sayfaya "
                                 "sığmaz. Metni kelimelere ayırarak yeniden verin.")
            if sayfa in sonuc:
                raise AracHatasi(f"Sayfa {sayfa} birden çok kez verildi.")
            sonuc[sayfa] = metin
        return sonuc

    @server.tool(
        name="ceviri_bekleyenler",
        description=("Çeviri gerektiren (yabancı dilli ya da çeviri işaretli) belgeleri ve alt belgeleri "
                     "listeler: belge_id, alt_belge_id, ek_no, belge_no, dil, sayfa sayısı ve çevrilmiş mi. "
                     "Bu sürümde yerel çeviri yoktur; çeviriyi kendi yapay zekânızla yapın: "
                     "ceviri_bekleyenler → sayfa_metni → ceviri_ver. Kullanıcı onayı yoksa dosya adı/metin "
                     "dönmez (belge_001 gibi kimlik). 'ek_no' verilirse yalnız o ek."),
    )
    def ceviri_bekleyenler(ek_no: Optional[int] = None) -> dict:
        """Çeviri bekleyen belgelerin METİNSİZ listesi (1 tabanlı sayfa aralıkları)."""
        oturum = durum.al()
        _en_az(oturum, SessionStage.MATCHED,
               "Çeviri listesi için önce ekler eşleştirilmeli (ek_eslestir).")
        motor = oturum.engine
        ek = _ek_no_coz(ek_no) if ek_no is not None else None
        onay_durumu = _onay_durumu(oturum)
        onayli = bool(onay_durumu["onayli"])
        aktif = [m for m in motor.matching.matches if m.status.value != "user_rejected"]
        satirlar = []
        for m in sorted(aktif, key=lambda x: (x.annex_number, x.order_in_annex)):
            if ek is not None and m.annex_number != ek:
                continue
            if not (motor.is_foreign(m) or m.translate):
                continue
            tr = motor.translations.get(m.id)
            hazir = tr is not None and (features.yerel_ceviri_etkin() or features.istemci_cevirisi_mi(tr))
            ilk, son = motor.page_range(m)
            no = _belge_no(oturum, m.document_id) or 0
            belge = motor.doc_by_id(m.document_id)
            satirlar.append({
                "eslesme_id": m.id,
                "belge_id": m.document_id,
                "alt_belge_id": m.segment_id,
                "ek_no": m.annex_number,
                "belge_no": m.order_in_annex,
                "ad": _gizli_ad(belge.original_name if belge is not None else "", no, onayli),
                "dil": motor.language_of(m),
                "sayfa_araligi": f"{ilk}-{son}",
                "sayfa_sayisi": son - ilk + 1,
                "cevrilmis": bool(hazir),
                "ceviri_kaynagi": ("istemci" if hazir and features.istemci_cevirisi_mi(tr)
                                   else "yerel" if hazir else "yok"),
            })
        bekleyen = sum(1 for x in satirlar if not x["cevrilmis"])
        sonuc = {
            "asama": oturum.stage.value,
            "ek_no": ek,
            "yerel_ceviri": features.yerel_ceviri_etkin(),
            "belge_sayisi": len(satirlar),
            "bekleyen_sayisi": bekleyen,
            "belgeler": satirlar,
            "sayfa_basi_en_cok_karakter": CEVIRI_SAYFA_KARAKTER_SINIRI,
            "cagri_basi_en_cok_sayfa": CEVIRI_EN_COK_SAYFA,
            "mesaj": (CEVIRI_YONLENDIRME if not features.yerel_ceviri_etkin() else
                      "Yerel çeviri açık; isterseniz kendi çevirinizi de ceviri_ver ile verebilirsiniz."),
            **_onay_bayraklari(onay_durumu),
        }
        _alanlari_gunlukle(oturum, "ceviri_bekleyenler", onay_durumu, sonuc)
        return sonuc

    @server.tool(
        name="ceviri_ver",
        description=("İstemci yapay zekânın ürettiği TÜRKÇE çeviriyi bir belgeye (alt belgeye) bağlar; "
                     "çıktıda 'önce Türkçe çeviri, sonra orijinal' sırası ve damga kuralları aynen korunur. "
                     "sayfalar=[{sayfa: 1 tabanlı belge sayfası, metin: Türkçe çeviri}] — sayfa başına en çok "
                     "8000 karakter, çağrı başına en çok 20 sayfa; belgenin tüm sayfaları verilince çeviri "
                     "bağlanır (parça parça verilebilir). Müvekkil metnine dokunduğu için kullanıcı onayı "
                     "(veri_gonderme_onayi_iste) ŞARTTIR; onaysızken hata döner. 'onayla' açıkça true değilse "
                     "UYGULANMAZ (kuru çalışma). Uygulanan çeviri geri alınamaz; aynı belge için ceviri_ver "
                     "yeniden çağrılarak değiştirilir. Çeviri 'istemci üretimi' olarak işaretlenir."),
    )
    def ceviri_ver(belge_id: str, sayfalar: list[dict], onayla: bool = False,
                   alt_belge_id: Optional[str] = None) -> dict:
        """İstemci çevirisini alır; `onayla=False` ise yalnız ne olacağını anlatır."""
        oturum = durum.al()
        _en_az(oturum, SessionStage.MATCHED,
               "Çeviri vermek için önce ekler eşleştirilmeli (ek_eslestir).")
        onay_durumu = _onay_durumu(oturum)
        if not onay_durumu["onayli"]:
            raise AracHatasi("Çeviri vermek için kullanıcı onayı gerekli (veri_gonderme_onayi_iste); "
                             "onay yokken ceviri_ver çalışmaz.")
        belge = _belge_kimligi_coz(oturum, belge_id)
        alt = _alt_belge_coz(belge, alt_belge_id, None)
        hedefler = _ceviri_hedefleri(oturum, belge, alt)
        gelen = _ceviri_sayfalari_coz(sayfalar)
        motor = oturum.engine
        ilk, son = motor.page_range(hedefler[0])
        disarida = sorted(n for n in gelen if n < ilk or n > son)
        if disarida:
            raise AracHatasi(f"Sayfa aralık dışında: {disarida}. Bu belge (parça) {ilk}-{son} sayfaları "
                             "arasındadır (1 tabanlı).")
        anahtar = (belge.id, alt if alt is not None else hedefler[0].segment_id)
        birikmis = dict(durum.ceviri_tamponu.get(anahtar, {}))
        birikmis.update(gelen)
        eksik = [n for n in range(ilk, son + 1) if n not in birikmis]
        tamam = not eksik
        karakter = sum(len(t) for t in gelen.values())
        uyari = ""
        if motor.language_of(hedefler[0]).lower() in ("tr", ""):
            uyari = "Belge Türkçe algılanmış; yine de verdiğiniz çeviri bağlandı."
        if onayla:
            # Günlük (yalnız sayılar; metin yazılmaz). Yazılamazsa çeviri UYGULANMAZ.
            if gunluk.ceviri_kaydet(motor.output_dir, dava_kimligi=onay_durumu["dava_kimligi"],
                                    belge_id=belge.id, sayfalar=list(gelen), karakter=karakter,
                                    tamamlandi=tamam) is None:
                raise AracHatasi("İşlem günlüğü yazılamadığı için çeviri uygulanmadı; çıktı klasörünün "
                                 "yazılabilir olduğunu denetleyin.")
            if tamam:
                metin = "\n\n".join(birikmis[n] for n in range(ilk, son + 1))
                try:
                    oturum.set_client_translation([m.id for m in hedefler], metin)
                except ValueError as hata:
                    # "alındı" kaydı yazıldı ama çeviri uygulanamadı: ayrı bir olayla belirtilir.
                    gunluk.ceviri_kaydet(motor.output_dir, dava_kimligi=onay_durumu["dava_kimligi"],
                                         belge_id=belge.id, sayfalar=list(gelen), karakter=karakter,
                                         tamamlandi=False, olay="ceviri_basarisiz")
                    raise AracHatasi(str(hata)) from hata
                gunluk.ceviri_kaydet(motor.output_dir, dava_kimligi=onay_durumu["dava_kimligi"],
                                     belge_id=belge.id, sayfalar=list(gelen), karakter=karakter,
                                     tamamlandi=True, olay="ceviri_tamamlandi")
                durum.ceviri_tamponu.pop(anahtar, None)
            else:
                durum.ceviri_tamponu[anahtar] = birikmis
        if tamam:
            mesaj = (f"{len(gelen)} sayfa alındı; belgenin tüm sayfaları tamam, çeviri "
                     f"EK-{hedefler[0].annex_number} belgesine bağlanır "
                     "(çıktıda önce Türkçe çeviri, sonra orijinal).")
        else:
            mesaj = (f"{len(gelen)} sayfa alındı; çeviri henüz tamamlanmadı, eksik sayfalar: "
                     f"{eksik[:20]}{'…' if len(eksik) > 20 else ''}.")
        if uyari:
            mesaj += " " + uyari
        return _yazma_sonucu(
            oturum, "ceviri_ver", onayla, mesaj,
            belge_id=belge.id,
            alt_belge_id=alt,
            ek_no=hedefler[0].annex_number,
            belge_no=hedefler[0].order_in_annex,
            eslesme_idleri=[m.id for m in hedefler],
            kaynak="istemci_uretimi",
            alinan_sayfa_sayisi=len(gelen),
            alinan_karakter=karakter,
            sayfa_araligi=f"{ilk}-{son}",
            eksik_sayfalar=eksik,
            tamamlandi=bool(tamam),
            ceviri_baglandi=bool(onayla and tamam),
            geri_alinabilir=False,
            geri_alma_notu=("Bu işlem geri alınamaz (Geri Al yığınına yazılmaz). Çeviriyi değiştirmek "
                            "için aynı belge için ceviri_ver'i yeniden çağırın."),
        )

    @server.tool(
        name="ceviri_geri_al",
        description=("İstemci (MCP) yapay zekâsının `ceviri_ver` ile bağladığı Türkçe çeviriyi geri "
                     "alır: yalnız 'istemci üretimi' çeviri kaldırılır (yerel/başka çeviriye "
                     "DOKUNULMAZ), çıktı yeniden üretildiğinde o belge yalnız orijinal hâliyle "
                     "kalır. Veri gönderme izni gerektiren bir işlemdir: kullanıcı onayı yoksa "
                     "(veri_gonderme_onayi_iste) hata döner, kuru çalışma bile yapılmaz. 'onayla' "
                     "açıkça true değilse UYGULANMAZ (kuru çalışma: ne kaldırılacağı sayılır). "
                     "İşlem günlüğüne yalnız olay adı ve sayılar yazılır (çeviri metni yazılmaz)."),
    )
    def ceviri_geri_al(belge_id: str, alt_belge_id: Optional[str] = None,
                       onayla: bool = False) -> dict:
        """İstemci çevirisini kaldırır; `onayla=False` ise yalnız ne olacağını anlatır."""
        oturum = durum.al()
        _en_az(oturum, SessionStage.MATCHED,
               "Çeviriyi geri almak için önce ekler eşleştirilmeli (ek_eslestir).")
        onay_durumu = _onay_durumu(oturum)
        if not onay_durumu["onayli"]:
            # Kural: onay yokken HİÇBİR şey yapılmaz (kuru çalışma da yapılmaz).
            raise AracHatasi("Çeviriyi geri almak için kullanıcı onayı gerekli "
                             "(veri_gonderme_onayi_iste); onay yokken ceviri_geri_al çalışmaz.")
        belge = _belge_kimligi_coz(oturum, belge_id)
        alt = _alt_belge_coz(belge, alt_belge_id, None)
        hedefler = _ceviri_hedefleri(oturum, belge, alt)
        motor = oturum.engine
        istemci = [m for m in hedefler
                   if features.istemci_cevirisi_mi(motor.translations.get(m.id))]
        if not istemci:
            if any(m.id in motor.translations for m in hedefler):
                raise AracHatasi("Bu belgede istemci (MCP) çevirisi yok; yalnız yerel/başka çeviri "
                                 "var ve ceviri_geri_al yalnız istemci çevirisini kaldırır.")
            raise AracHatasi("Bu belge için kaldırılacak istemci çevirisi yok (önce ceviri_ver ile "
                             "çeviri verilmelidir).")
        ilk, son = motor.page_range(hedefler[0])
        sayfalar = list(range(ilk, son + 1))
        if onayla:
            # Günlük (yalnız olay adı + sayılar; metin yazılmaz). Yazılamazsa çeviri KALDIRILMAZ.
            if gunluk.ceviri_geri_alma_kaydet(
                    motor.output_dir, dava_kimligi=onay_durumu["dava_kimligi"],
                    belge_id=belge.id, kaldirilan=len(istemci), sayfalar=sayfalar) is None:
                raise AracHatasi("İşlem günlüğü yazılamadığı için çeviri geri alınmadı; çıktı "
                                 "klasörünün yazılabilir olduğunu denetleyin.")
            kaldirilan = oturum.clear_client_translation([m.id for m in istemci])
            mesaj = (f"İstemci çevirisi geri alındı ({len(kaldirilan)} eşleşme); EK-"
                     f"{hedefler[0].annex_number} belgesi artık yalnız orijinal hâliyle çıkacak. "
                     "Çıktı klasörünü disa_aktar ile yeniden üretin.")
        else:
            kaldirilan = []
            mesaj = (f"{len(istemci)} eşleşmedeki istemci çevirisi kaldırılacak; EK-"
                     f"{hedefler[0].annex_number} belgesi yalnız orijinal hâliyle çıkacak.")
        return _yazma_sonucu(
            oturum, "ceviri_geri_al", onayla, mesaj,
            belge_id=belge.id,
            alt_belge_id=alt,
            ek_no=hedefler[0].annex_number,
            belge_no=hedefler[0].order_in_annex,
            eslesme_idleri=[m.id for m in istemci],
            kaldirilacak_ceviri_sayisi=len(istemci),
            kaldirilan_ceviri_sayisi=len(kaldirilan),
            sayfa_araligi=f"{ilk}-{son}",
            geri_alinabilir=False,
            geri_alma_notu=("Geri alınan çeviri yeniden verilebilir: aynı belge için ceviri_ver'i "
                            "yeniden çağırın."),
        )

    @server.tool(
        name="disa_aktar",
        description=("Ek dosyalarını seçilen modda dışa aktarır: 'Tek PDF' (birleşik), 'Ayrı' "
                     "(dosya başına PDF), 'İkisi' (birleşik + ayrı, sıkıştırmalı) veya 'UYAP' "
                     "(en fazla 5 dosya, her biri 10 MB altı, %95 güvenlik payı). Mevcut dışa "
                     "aktarma mantığı CaseSession üzerinden çalışır; üretilen dosyaların "
                     "listesini döner. Eşleştirme (ek_eslestir) tamamlanmış olmalıdır. "
                     "İsteğe bağlı 'dilekceyi_ekle'=true (varsayılan false): dilekçe yerelde PDF'e "
                     "çevrilip birleşik PDF'in başına eklenir ve dilekçedeki EK-N atıfları eklerin "
                     "ilk sayfasına bağlanır (yalnız 'Tek PDF' ve 'İkisi'; UYAP'ta dilekçe ayrı "
                     "yüklendiği için kapalı kalması önerilir)."),
    )
    def disa_aktar(mod: str, dilekceyi_ekle: bool = False) -> dict:
        """Ekleri seçilen modda dışa aktarır; üretilen dosyaları JSON olarak döner."""
        from src.models.schemas import ExportConfig
        from src.pdf_engine.uyap_exporter import UYAP_GUVENLIK_PAYI

        oturum = durum.al()
        mode, etiket = _mod_coz(mod)
        _en_az(oturum, SessionStage.MATCHED,
               "Dışa aktarmak için önce ekler eşleştirilmeli (ek_eslestir).")
        motor = oturum.engine
        onceki_secenek = motor.petition_ekle
        motor.petition_ekle = bool(dilekceyi_ekle)     # S27: yalnız bu çağrı için; varsayılan KAPALI
        try:
            sonuc = oturum.export(mode)
        except ValueError as hata:
            raise AracHatasi(str(hata)) from hata
        finally:
            motor.petition_ekle = onceki_secenek

        cfg = ExportConfig(output_dir=motor.output_dir)     # yalnız UYAP sınırları okunur
        ozet = _disa_aktarma_ozeti(sonuc)
        parcalar: list[str] = []
        if ozet["birlesik_pdf"]:
            parcalar.append(f"tek PDF: {Path(ozet['birlesik_pdf']).name}")
        if ozet["ayri_dosyalar"]:
            parcalar.append(f"{len(ozet['ayri_dosyalar'])} ayrı PDF")
        if ozet["uyap_dosyalari"]:
            parcalar.append(f"{len(ozet['uyap_dosyalari'])} UYAP dosyası")
        if ozet["dilekce_ayri_dosya"]:
            parcalar.append("dilekçe ayrı PDF")
        anlik = getattr(_IS_PARCACIGI, "onay_basta", None)
        onayli = bool(anlik["onayli"]) if isinstance(anlik, dict) else bool(_onay_durumu(oturum)["onayli"])
        if not onayli:
            ozet.pop("dilekce_pdf", None)     # onaysızda dosya adı/yolu verilmez; yalnız bayrak ve boyut
        mesaj = ("Dışa aktarma tamamlandı (" + "; ".join(parcalar) + ", "
                 f"{ozet['toplam_sayfa']} sayfa).") if parcalar else "Dışa aktarma tamamlandı."
        bos = not parcalar and not ozet["toplam_sayfa"]     # hiçbir dosya/sayfa üretilmedi
        if bos:
            uyari = ("Çıkarılacak ek yok: eşleşen ek/sayfa bulunamadığı için hiçbir dosya "
                     "üretilmedi. Önce ek_eslestir/ek_ata ile ekleri belgelere bağlayın.")
            mesaj = "Dışa aktarma yapılmadı: " + uyari
            ozet["uyari"] = uyari
        ozet["uygulandi"] = not bos
        ozet["tamamlandi"] = not bos
        # S26: bu çıktıda delil tablosu yazıldıysa ispat konusu boş ekler (yoksa boş liste)
        ispat_bos = list(getattr(motor, "son_ispat_bos", []) or [])
        ozet["ispat_konusu_bos"] = ispat_bos
        ozet["hmk_uyarisi"] = hmk_194_2_uyarisi(ispat_bos)
        # S27: dilekçeyi başa ekleme (istenmediyse False/None)
        ozet["dilekce_ekle_istendi"] = bool(dilekceyi_ekle)
        ozet["dilekce_eklendi"] = bool(dilekceyi_ekle and getattr(motor, "son_dilekce_eklendi", False))
        ozet["dilekce_baglantilari"] = getattr(motor, "son_dilekce_baglanti", None) if dilekceyi_ekle else None
        ozet.update({
            "islem": "disa_aktar",
            "mod": etiket,
            "mod_kodu": mode.value,
            "asama": oturum.stage.value,
            "cikti_klasoru": str(motor.output_dir),
            "uyap_sinirlari": {
                "en_fazla_belge": cfg.uyap_max_files,
                "belge_basi_mb": cfg.uyap_max_mb,
                "guvenlik_payi": UYAP_GUVENLIK_PAYI,
                "birim": "ondalık MB (1 MB = 1.000.000 bayt)",
            },
            "mesaj": mesaj,
        })
        # KUSUR-67a: onaylı modda yol/içerik alanları 500 karaktere sınırlanır ve günlüğe yazılır.
        return _yazma_cikti(oturum, "disa_aktar", ozet)

    return durum

