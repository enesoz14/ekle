"""Güven etiketi kalibrasyon ölçümü.

Soru: arayüzde gösterilen "Kesin" (yeşil) / "Muhtemel" (sarı) / "Kontrol edin" (kırmızı) etiketleri gerçekte ne kadar
doğru? Yapay davalar (tohumlu, TAMAMEN KODLA ÜRETİLİR; gerçek müvekkil verisi yok) çeşitli zorluklarla üretilir, gerçek
eşleştirici çalıştırılır (Ollama kapalı: ``use_llm=False``, gömme yok, OCR yok), her eşleşmenin doğruluğu ÜRETİM
bilgisinden (gerçek ek no -> dosya / sayfa aralığı) belirlenir ve etiket başına doğruluk oranı hesaplanır.
Etiket eşlemesi ``src.ui.style.badge_kind`` / ``badge_label`` ile AYNEN yapılır.

Senaryolar: dosya adında ek no · belge içinde ek no · tam / kısmi / yalnız-tür betimlemeli anlamsal eşleşme · benzer
fatura/dekont ayrımı · tür çakışması (aynı tarih+taraf) · çok sayfalı bileşik PDF · yabancı dil · taranmış (metin
katmanı yok) · belgesi eksik ek + tuzak belge · aynı ekte çok belge · belge türü söylemeyen düz anlatım.

Kullanım:
    .venv\\Scripts\\python.exe tools\\olc_kalibrasyon.py [--tohum 20261103] [--olcek 1.0] [--cikti tools\\_kayit]
Çıktı: konsol tablosu + ``<cikti>\\kalibrasyon_<tarih>.json`` ve ``.md``.
"""
from __future__ import annotations

import json
import os
import random
import shutil
import sys
import tempfile
import time
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path
from typing import Optional

os.environ.setdefault("EKLE_SKIP_OLLAMA", "1")
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import pymupdf  # noqa: E402

from scripts.sentetik import belgeler as bg  # noqa: E402
from scripts.sentetik import t3_sinyaller as t3  # noqa: E402
from scripts.sentetik.dilekce import write_docx, write_text_pdf  # noqa: E402
from src.ai_local import matcher as mt  # noqa: E402
from src.ai_local.document_splitter import segment_all  # noqa: E402
from src.parsers.client_folder_indexer import index_client_folder  # noqa: E402
from src.parsers.petition_analyzer import analyze_petition, plan_renumbering  # noqa: E402
from src.ui import style  # noqa: E402

TOHUM = 20261103
ETIKETLER = ("Kesin", "Muhtemel", "Kontrol edin")
FIRMALAR = ["Alfa Kimya A.Ş.", "Beta Lojistik Ltd. Şti.", "Gama Denizcilik A.Ş.", "Delta Gıda San. Tic. A.Ş.",
            "Epsilon Enerji A.Ş.", "Zeta İnşaat Ltd. Şti.", "Eta Tekstil San. A.Ş.", "Teta Otomotiv A.Ş.",
            "Kappa Yazılım Ltd. Şti.", "Lambda Mobilya San. Tic. Ltd. Şti.", "Sigma Ambalaj A.Ş.",
            "Omega Madencilik A.Ş.", "Rota Taşımacılık A.Ş.", "Mavi Liman İşletmeleri A.Ş."]
KISILER = ["Ali Veli", "Ahmet Can", "Ayşe Yılmaz", "Mehmet Demir", "Fatma Kaya", "Can Öztürk", "Zeynep Arslan"]
ACIKLAMA = ["kira bedeli ödemesi", "mal bedeli", "hizmet bedeli", "avans ödemesi", "nakliye bedeli", "bakım bedeli"]


# ------------------------------------------------------------------------------------------- veri modeli
@dataclass
class Belge:
    tur: str
    satirlar: list[str]
    etiket: str                 # dilekçede kullanılan tür adı ("ödeme dekontu")
    tarih: str = ""
    tutar: str = ""
    para: str = "TL"
    taraf: str = ""
    kimlik: str = ""            # esas no vb. ("2021/145 E.")


@dataclass
class Dosya:
    ad: str
    tur: str = "metin"          # metin | bilesik | tarama
    satirlar: list[str] = field(default_factory=list)
    bolumler: list[list[str]] = field(default_factory=list)   # bilesik: her bölüm 1 sayfa
    tohum: int = 1


@dataclass
class Dava:
    ad: str
    senaryo: str
    paras: list[str]
    dosyalar: list[Dosya]
    # ek no -> [(dosya adı, (sayfa_bas, sayfa_son) 0 tabanlı kapsayıcı | None)]
    gercek: dict[int, list[tuple[str, Optional[tuple[int, int]]]]]


@dataclass
class Sonuc:
    dava: str
    senaryo: str
    ek: int
    dosya: str
    sayfalar: str
    guven: float
    etiket: str
    dogru: bool
    gerekce: str
    beklenen: str


# ------------------------------------------------------------------------------------------- üretim yardımcıları
def _tarihler(rng: random.Random, n: int) -> list[str]:
    t0 = date(2022, 1, 3)
    gunler = rng.sample(range(0, 1000), n)
    return [(t0 + timedelta(days=g)).strftime("%d.%m.%Y") for g in gunler]


def _tutarlar(rng: random.Random, n: int) -> list[str]:
    out: set[str] = set()
    while len(out) < n:
        k = rng.randrange(1500, 98000)
        out.add(f"{k // 1:,}".replace(",", ".") + f",{rng.randrange(0, 100):02d}")
    return sorted(out, key=lambda _x: rng.random())


def belge(rng: random.Random, tur: str, tarih: str, tutar: str = "", taraf: str = "") -> Belge:
    taraf = taraf or rng.choice(FIRMALAR)
    tutar = tutar or ""
    if tur == "dekont":
        tutar = tutar or _tutarlar(rng, 1)[0]
        return Belge(tur, t3.dekont(tarih, tutar, rng.choice(KISILER), taraf, rng.choice(ACIKLAMA)),
                     "ödeme dekontu", tarih, tutar, "TL", taraf)
    if tur == "fatura":
        tutar = tutar or _tutarlar(rng, 1)[0]
        return Belge(tur, t3.fatura(f"F{rng.randrange(1000, 9999)}", tarih, taraf, tutar, "TL"), "fatura", tarih,
                     tutar, "TL", taraf)
    if tur == "sozlesme":
        return Belge(tur, bg.sozlesme(f"S-{rng.randrange(10, 99)}", tarih, taraf, "Kimya Merkez A.Ş.",
                                       "Kostik soda satışı", f"{rng.randrange(5, 30)}.000 ton"),
                     "satış sözleşmesi", tarih, "", "", taraf)
    if tur == "ihtarname":
        noter = f"{rng.choice(['Beyoğlu', 'Kadıköy', 'Çankaya', 'Konak'])} {rng.randrange(1, 30)}. Noterliği"
        return Belge(tur, t3.ihtarname(tarih, noter), "ihtarname", tarih, "", "", noter)
    if tur == "karar":
        esas = f"{rng.choice([2019, 2020, 2021])}/{rng.randrange(100, 999)}"
        return Belge(tur, t3.karar(esas, f"2022/{rng.randrange(10, 99)}", tarih), "mahkeme kararı", tarih, "", "", "",
                     f"{esas} E.")
    if tur == "eposta":
        return Belge(tur, t3.eposta(tarih, f"{rng.randrange(8, 20):02d}:{rng.randrange(0, 60):02d}:00"),
                     "e-posta yazışması", tarih)
    if tur == "irsaliye":
        return Belge(tur, bg.irsaliye(f"IR-{rng.randrange(100, 999)}", tarih, taraf, "Kimya Merkez A.Ş.",
                                      f"34 {rng.choice(['ABC', 'KLM', 'TRS'])} {rng.randrange(100, 999)}",
                                      f"{rng.randrange(5, 40)} koli"), "sevk irsaliyesi", tarih, "", "", taraf)
    if tur == "teklif":
        usd = f"{rng.randrange(40, 99)}"
        return Belge(tur, bg.teklif(tarih, taraf, usd), "revize teklif", tarih, usd, "USD/ton", taraf)
    if tur == "sertifika_en":
        return Belge(tur, bg.sertifika(f"QC-{rng.randrange(10, 99)}", tarih, "NINGBO INSPECTION CO.", "CAUSTIC SODA",
                                       "NINGBO", "CLEAR", "en"), "kalite sertifikası (Certificate of Quality)",
                     tarih, "", "", "")
    if tur == "konismento":
        return Belge(tur, bg.konismento(f"BL-{rng.randrange(1000, 9999)}", tarih, "MV ELVAN", "CAUSTIC SODA"),
                     "konişmento (Bill of Lading)", tarih)
    if tur == "fatura_en":
        tutar = tutar or _tutarlar(rng, 1)[0]
        return Belge(tur, ["COMMERCIAL INVOICE", f"Invoice No: CI-{rng.randrange(100, 999)}", f"Date: {tarih}",
                           f"Seller: {taraf}", "Buyer: Kimya Merkez Ltd.", "Description of goods: caustic soda",
                           f"Total Amount: {tutar} USD"], "ticari fatura (Commercial Invoice)", tarih, tutar, "USD",
                     taraf)
    raise ValueError(tur)


def tarif(b: Belge, seviye: str) -> str:
    """Belgenin dilekçedeki betimlemesi; seviye: tam | tarih | taraf | tur."""
    e = b.etiket
    if seviye == "tam":
        if b.tutar:
            return f"{b.tarih} tarihli {b.tutar} {b.para} tutarındaki {e}"
        if b.kimlik:
            return f"{b.kimlik} sayılı {e}"
        if b.taraf:
            return f"{b.tarih} tarihli, {b.taraf} ile düzenlenen {e}"
        return f"{b.tarih} tarihli {e}"
    if seviye == "tarih":
        return f"{b.tarih} tarihli {e}"
    if seviye == "taraf":
        return f"{b.taraf} ile ilgili {e}" if b.taraf else e
    return e


_CERCEVE = ["{d} (Ek-{n}) sunulmuştur.", "Bu husus {d} ile sabittir (EK-{n}).", "Davalıya {d} ibraz edilmiştir (Ek {n}).",
            "{d} ekte sunulmuştur (EK-{n})."]


def _paras(rng: random.Random, tarifler: dict[int, str]) -> list[str]:
    govde = []
    for n in sorted(tarifler):
        c = rng.choice(_CERCEVE)
        d = tarifler[n]
        govde.append(c.format(d=d[0].upper() + d[1:] if c.startswith("{d}") else d, n=n))
    return t3_skel(govde)


def t3_skel(body: list[str]) -> list[str]:
    return (["17. ASLİYE TİCARET MAHKEMESİ'NE", "DAVACI : KİMYA MERKEZ SAN. VE TİC. LTD. ŞTİ.", "DAVALI : ÖRNEK A.Ş.",
             "KONU : Beyanlarımızın sunumudur.", "AÇIKLAMALAR"] + body
            + ["SONUÇ VE İSTEM : Davanın kabulüne karar verilmesini saygıyla talep ederiz.",
               "Davacı Vekili Av. Örnek Avukat"])


def _slug(b: Belge) -> str:
    return {"dekont": "dekont", "fatura": "fatura", "sozlesme": "sozlesme", "ihtarname": "ihtarname", "karar": "karar",
            "eposta": "eposta", "irsaliye": "irsaliye", "teklif": "teklif"}.get(b.tur, "belge")


def _etiketli_ad(rng: random.Random, n: int, b: Belge) -> str:
    return rng.choice([f"Ek-{n} {_slug(b)}.pdf", f"EK {n}.pdf", f"ek{n}_{_slug(b)}.pdf", f"Ek - {n} {_slug(b)}.pdf",
                       f"EK-{n}_{b.tur}.pdf"])


def _icerik_ek(b: Belge, n: int) -> list[str]:
    return [f"EK-{n}"] + b.satirlar


def _nötr(i: int) -> str:
    return f"belge_{i:03d}.pdf"


def _ilgisiz(rng: random.Random, adet: int, kullanilan: set[str], baslangic: int) -> list[tuple[Belge, str]]:
    """Dilekçede hiç anılmayan, tarih/tutar/taraf bakımından ayrışık yapay belgeler."""
    out = []
    for k in range(adet):
        tur = rng.choice(["dekont", "fatura", "sozlesme", "irsaliye", "eposta", "ihtarname"])
        t = rng.choice(["14.02.2025", "03.09.2025", "21.11.2025", "01.02.2026"])
        out.append((belge(rng, tur, t, taraf="Unutulan Ticaret Ltd. Şti."), _nötr(baslangic + k)))
    return out


_TURLER = ["dekont", "fatura", "sozlesme", "ihtarname", "karar", "eposta", "irsaliye", "teklif"]


def _farkli_turler(rng: random.Random, n: int) -> list[str]:
    return rng.sample(_TURLER, n)


# ------------------------------------------------------------------------------------------- senaryolar
def _dava_dosya_adi(rng: random.Random, i: int) -> Dava:
    n = 5
    tur = _farkli_turler(rng, n)
    tar = _tarihler(rng, n)
    bl = [belge(rng, t, d) for t, d in zip(tur, tar)]
    dosyalar, gercek, tf = [], {}, {}
    for k, b in enumerate(bl, 1):
        ad = _etiketli_ad(rng, k, b)
        dosyalar.append(Dosya(ad, satirlar=b.satirlar))
        gercek[k] = [(ad, None)]
        tf[k] = tarif(b, "tur")
    for b, ad in _ilgisiz(rng, 2, set(), 50):
        dosyalar.append(Dosya(ad, satirlar=b.satirlar))
    return Dava(f"dosya_adi_{i:02d}", "dosya_adinda_ek_no", _paras(rng, tf), dosyalar, gercek)


def _dava_icerik_ek(rng: random.Random, i: int) -> Dava:
    n = 5
    tur = _farkli_turler(rng, n)
    bl = [belge(rng, t, d) for t, d in zip(tur, _tarihler(rng, n))]
    ad_sira = list(range(1, n + 1))
    rng.shuffle(ad_sira)
    dosyalar, gercek, tf = [], {}, {}
    for k, b in enumerate(bl, 1):
        ad = _nötr(ad_sira[k - 1])
        dosyalar.append(Dosya(ad, satirlar=_icerik_ek(b, k)))
        gercek[k] = [(ad, None)]
        tf[k] = tarif(b, "tur")
    for b, ad in _ilgisiz(rng, 2, set(), 50):
        dosyalar.append(Dosya(ad, satirlar=b.satirlar))
    return Dava(f"icerik_ek_{i:02d}", "belge_icinde_ek_no", _paras(rng, tf), dosyalar, gercek)


def _anlamsal(rng: random.Random, i: int, seviye: str, ad: str, senaryo: str, n: int = 5) -> Dava:
    tur = _farkli_turler(rng, n)
    bl = [belge(rng, t, d) for t, d in zip(tur, _tarihler(rng, n))]
    idx = list(range(n))
    rng.shuffle(idx)
    dosyalar, gercek, tf = [], {}, {}
    for k, b in enumerate(bl, 1):
        dn = _nötr(idx[k - 1] + 1)
        dosyalar.append(Dosya(dn, satirlar=b.satirlar))
        gercek[k] = [(dn, None)]
        s = seviye if seviye != "karisik" else rng.choice(["tam", "tarih", "taraf", "tur"])
        tf[k] = tarif(b, s)
    for b, dn in _ilgisiz(rng, 2, set(), 50):
        dosyalar.append(Dosya(dn, satirlar=b.satirlar))
    return Dava(f"{ad}_{i:02d}", senaryo, _paras(rng, tf), dosyalar, gercek)


def _dava_benzer_seri(rng: random.Random, i: int, tur: str) -> Dava:
    """Aynı türden 6 benzer belge: atıflar tam / tarih / taraf / yalnız tür karışık."""
    n = 6
    tarihler = _tarihler(rng, n)
    tutarlar = _tutarlar(rng, n)
    firmalar = rng.sample(FIRMALAR, n)
    bl = [belge(rng, tur, d, t, f) for d, t, f in zip(tarihler, tutarlar, firmalar)]
    seviyeler = ["tam", "tam", "tarih", "taraf", "tur", "tam"]
    rng.shuffle(seviyeler)
    idx = list(range(n))
    rng.shuffle(idx)
    dosyalar, gercek, tf = [], {}, {}
    for k, b in enumerate(bl, 1):
        dn = _nötr(idx[k - 1] + 1)
        dosyalar.append(Dosya(dn, satirlar=b.satirlar))
        gercek[k] = [(dn, None)]
        tf[k] = tarif(b, seviyeler[k - 1])
    return Dava(f"benzer_{tur}_{i:02d}", "benzer_fatura_dekont", _paras(rng, tf), dosyalar, gercek)


def _dava_tur_cakisma(rng: random.Random, i: int) -> Dava:
    """Aynı tarih ve aynı taraf: dekont, fatura, irsaliye, sözleşme yalnız türüyle ayrışır."""
    tarih = _tarihler(rng, 1)[0]
    taraf = rng.choice(FIRMALAR)
    tutar = _tutarlar(rng, 1)[0]
    turler = ["dekont", "fatura", "irsaliye", "sozlesme"]
    rng.shuffle(turler)
    bl = [belge(rng, t, tarih, tutar, taraf) for t in turler]
    idx = list(range(len(bl)))
    rng.shuffle(idx)
    dosyalar, gercek, tf = [], {}, {}
    for k, b in enumerate(bl, 1):
        dn = _nötr(idx[k - 1] + 1)
        dosyalar.append(Dosya(dn, satirlar=b.satirlar))
        gercek[k] = [(dn, None)]
        tf[k] = f"{tarih} tarihli {b.etiket}"
    return Dava(f"tur_cakisma_{i:02d}", "tur_cakismasi_ayni_tarih", _paras(rng, tf), dosyalar, gercek)


def _dava_bilesik(rng: random.Random, i: int) -> Dava:
    """Tek PDF'te üç belge (sözleşme + dekont + fatura) + ayrı bir belge; ek betimlemeleri tam."""
    tar = _tarihler(rng, 4)
    tut = _tutarlar(rng, 3)
    b = [belge(rng, "sozlesme", tar[0]), belge(rng, "dekont", tar[1], tut[0]), belge(rng, "fatura", tar[2], tut[1])]
    ayri = belge(rng, "ihtarname", tar[3])
    sirali = [0, 1, 2]
    rng.shuffle(sirali)
    bol = [b[j] for j in sirali]
    ad = f"muvekkil_cilt_{i:02d}.pdf"
    dosyalar = [Dosya(ad, "bilesik", bolumler=[x.satirlar for x in bol]), Dosya(_nötr(9), satirlar=ayri.satirlar)]
    gercek, tf = {}, {}
    ekler = {1: (bol[0], (0, 0)), 2: (bol[1], (1, 1)), 3: (bol[2], (2, 2))}
    for k, (x, aralik) in ekler.items():
        gercek[k] = [(ad, aralik)]
        tf[k] = tarif(x, "tam")
    gercek[4] = [(_nötr(9), None)]
    tf[4] = tarif(ayri, "tam")
    return Dava(f"bilesik_{i:02d}", "bilesik_pdf", _paras(rng, tf), dosyalar, gercek)


def _dava_yabanci(rng: random.Random, i: int) -> Dava:
    tur = ["sertifika_en", "konismento", "fatura_en"]
    bl = [belge(rng, t, d) for t, d in zip(tur, _tarihler(rng, 3))]
    idx = [1, 2, 3]
    rng.shuffle(idx)
    dosyalar, gercek, tf = [], {}, {}
    for k, b in enumerate(bl, 1):
        dn = _nötr(idx[k - 1])
        dosyalar.append(Dosya(dn, satirlar=b.satirlar))
        gercek[k] = [(dn, None)]
        tf[k] = tarif(b, "tam" if rng.random() < 0.6 else "tarih")
    return Dava(f"yabanci_{i:02d}", "yabanci_dil", _paras(rng, tf), dosyalar, gercek)


def _dava_taranmis(rng: random.Random, i: int) -> Dava:
    """Taranmış (metin katmanı yok) belgeler. Yarısı dosya adında ek no taşır, yarısı nötr adlı (OCR kapalı)."""
    n = 4
    tur = _farkli_turler(rng, n)
    bl = [belge(rng, t, d) for t, d in zip(tur, _tarihler(rng, n))]
    dosyalar, gercek, tf = [], {}, {}
    for k, b in enumerate(bl, 1):
        dn = _etiketli_ad(rng, k, b) if k % 2 == 1 else _nötr(k)
        dosyalar.append(Dosya(dn, "tarama", satirlar=b.satirlar, tohum=100 * i + k))
        gercek[k] = [(dn, None)]
        tf[k] = tarif(b, "tam")
    return Dava(f"taranmis_{i:02d}", "taranmis_ocrsiz", _paras(rng, tf), dosyalar, gercek)


def _dava_eksik_belge(rng: random.Random, i: int) -> Dava:
    """EK-2'nin belgesi klasörde yok; yalnız aynı türden tuzak belge (başka tarih/tutar) var."""
    n = 4
    tur = _farkli_turler(rng, n)
    tur[1] = rng.choice(["dekont", "fatura"])
    tar = _tarihler(rng, n + 1)
    bl = [belge(rng, t, d) for t, d in zip(tur, tar[:n])]
    tuzak = belge(rng, tur[1], tar[n])
    dosyalar, gercek, tf = [], {}, {}
    for k, b in enumerate(bl, 1):
        tf[k] = tarif(b, "tam")
        if k == 2:
            gercek[k] = []
            continue
        dn = _nötr(k)
        dosyalar.append(Dosya(dn, satirlar=b.satirlar))
        gercek[k] = [(dn, None)]
    dosyalar.append(Dosya(_nötr(7), satirlar=tuzak.satirlar))
    return Dava(f"eksik_belge_{i:02d}", "belgesi_eksik_tuzak", _paras(rng, tf), dosyalar, gercek)


def _dava_ayni_ek_coklu(rng: random.Random, i: int) -> Dava:
    """EK-2 altında iki dekont (aynı ek, farklı belgeler); diğer ekler tek belge. Yarısı dosya adı etiketli."""
    tar = _tarihler(rng, 4)
    tut = _tutarlar(rng, 3)
    d1, d2 = belge(rng, "dekont", tar[0], tut[0]), belge(rng, "dekont", tar[1], tut[1])
    s = belge(rng, "sozlesme", tar[2])
    f = belge(rng, "fatura", tar[3], tut[2])
    etiketli = i % 2 == 0
    dosyalar, gercek = [], {}
    gercek[1] = []
    ad_s = f"Ek-1 sozlesme.pdf" if etiketli else _nötr(1)
    dosyalar.append(Dosya(ad_s, satirlar=s.satirlar))
    gercek[1] = [(ad_s, None)]
    a1, a2 = ("EK 2 a.pdf", "EK 2 b.pdf") if etiketli else (_nötr(2), _nötr(3))
    dosyalar += [Dosya(a1, satirlar=d1.satirlar), Dosya(a2, satirlar=d2.satirlar)]
    gercek[2] = [(a1, None), (a2, None)]
    ad_f = "Ek-3 fatura.pdf" if etiketli else _nötr(4)
    dosyalar.append(Dosya(ad_f, satirlar=f.satirlar))
    gercek[3] = [(ad_f, None)]
    paras = t3_skel([
        f"{tarif(s, 'tam').capitalize()} (Ek-1) sunulmuştur.",
        f"{d1.tarih} ve {d2.tarih} tarihli ödeme dekontları (Ek-2) sunulmuştur.",
        f"{tarif(f, 'tam').capitalize()} (Ek-3) sunulmuştur."])
    return Dava(f"ayni_ek_coklu_{i:02d}", "ayni_ekte_coklu_belge", paras, dosyalar, gercek)


def _dava_duz_anlatim(rng: random.Random, i: int) -> Dava:
    """Belge türünü söylemeyen düz anlatım ("kira bedelini yatırdığı (Ek-n)")."""
    n = 4
    tar = _tarihler(rng, n)
    tut = _tutarlar(rng, 2)
    tf, dosyalar, gercek = {}, [], {}
    ds = [belge(rng, "dekont", tar[0], tut[0]), belge(rng, "fatura", tar[1], tut[1]),
          belge(rng, "ihtarname", tar[2]), belge(rng, "sozlesme", tar[3])]
    tf[1] = f"davalının {tut[0]} TL tutarında bedeli {tar[0]} tarihinde ödediği"
    tf[2] = f"{tut[1]} TL bedelin {tar[1]} tarihinde tahakkuk ettirildiği"
    tf[3] = f"davalıya {tar[2]} tarihinde noter aracılığıyla bildirimde bulunulduğu"
    tf[4] = f"tarafların {tar[3]} tarihinde karşılıklı yükümlülük altına girdiği"
    idx = [1, 2, 3, 4]
    rng.shuffle(idx)
    for k, b in enumerate(ds, 1):
        dn = _nötr(idx[k - 1])
        dosyalar.append(Dosya(dn, satirlar=b.satirlar))
        gercek[k] = [(dn, None)]
    govde = [f"{tf[k][0].upper()}{tf[k][1:]} hususu (Ek-{k}) ile sabittir." for k in sorted(tf)]
    return Dava(f"duz_anlatim_{i:02d}", "turu_soylemeyen_anlatim", t3_skel(govde), dosyalar, gercek)


# (üretici, adet) — ölçek=1.0'da ~330 eşleşme
def uret_davalar(tohum: int = TOHUM, olcek: float = 1.0) -> list[Dava]:
    rng = random.Random(tohum)
    plan = [
        (lambda r, i: _dava_dosya_adi(r, i), 9),
        (lambda r, i: _dava_icerik_ek(r, i), 7),
        (lambda r, i: _anlamsal(r, i, "tam", "anlamsal_tam", "yalniz_anlamsal_tam"), 9),
        (lambda r, i: _anlamsal(r, i, "karisik", "anlamsal_karisik", "yalniz_anlamsal_kismi"), 9),
        (lambda r, i: _dava_benzer_seri(r, i, "fatura" if i % 2 else "dekont"), 8),
        (lambda r, i: _dava_tur_cakisma(r, i), 5),
        (lambda r, i: _dava_bilesik(r, i), 8),
        (lambda r, i: _dava_yabanci(r, i), 6),
        (lambda r, i: _dava_taranmis(r, i), 3),
        (lambda r, i: _dava_eksik_belge(r, i), 8),
        (lambda r, i: _dava_ayni_ek_coklu(r, i), 4),
        (lambda r, i: _dava_duz_anlatim(r, i), 6),
    ]
    out: list[Dava] = []
    for fn, adet in plan:
        for i in range(1, max(1, round(adet * olcek)) + 1):
            out.append(fn(rng, i))
    return out


# ------------------------------------------------------------------------------------------- çalıştırma
_FONT: dict = {}


def _sayfa_ekle(doc, satirlar: list[str]) -> None:
    """Tek sayfalık metinli sayfa (yazı tipi gömülür; sıkıştırma kapalı: 5 kat hızlı, ölçüm sonucunu etkilemez)."""
    from scripts.sentetik import dilekce as dk

    if not _FONT:
        _FONT["ff"] = dk.font_file()
        _FONT["font"] = pymupdf.Font(fontfile=_FONT["ff"])
    sayfa = doc.new_page(width=595.2, height=841.7)
    sayfa.insert_font(fontname="F0", fontfile=_FONT["ff"])
    y = 90.0
    for s in satirlar:
        for ln in (dk._wrap(s, _FONT["font"], 11.5, 467.0, False) if s.strip() else [""]):
            if ln:
                sayfa.insert_text((64, y + 11.5), ln, fontname="F0", fontsize=11.5)
            y += 11.5 * 1.35


def _yaz(klasor: Path, d: Dosya) -> None:
    yol = klasor / d.ad
    if d.tur == "metin":
        with pymupdf.open() as out:
            _sayfa_ekle(out, d.satirlar)
            out.save(str(yol))
    elif d.tur == "bilesik":
        with pymupdf.open() as out:
            for b in d.bolumler:
                _sayfa_ekle(out, b)
            out.save(str(yol))
    else:
        from scripts.sentetik.dilekce import write_scanned_pdf
        write_scanned_pdf(d.satirlar, yol, seed=d.tohum, header=None, footer="")


def _dogru(m, doc, gercek: dict, tum_dosya_gercek: list[tuple[int, str, Optional[tuple[int, int]]]]) -> tuple[bool, str]:
    beklenen = gercek.get(m.annex_number, [])
    if not beklenen:
        return False, f"EK-{m.annex_number}'in belgesi yok; yine de eşleşti"
    seg = next((s for s in doc.segments if s.id == m.segment_id), None)
    s0, s1 = (seg.page_start, seg.page_end) if seg else (0, max(doc.page_count - 1, 0))
    for dosya, aralik in beklenen:
        if doc.original_name != dosya:
            continue
        if aralik is None:
            return True, ""
        a, b = aralik
        if s0 <= b and s1 >= a:
            # başka bir ekin sayfalarına taşmamalı
            for n, d2, ar2 in tum_dosya_gercek:
                if d2 == dosya and ar2 and ar2 != aralik and s0 <= ar2[1] and s1 >= ar2[0]:
                    return False, f"segment {s0 + 1}-{s1 + 1}. sayfa başka bir ekin sayfasına taşıyor (EK-{n})"
            return True, ""
        return False, f"doğru dosya, yanlış sayfa aralığı {s0 + 1}-{s1 + 1} (beklenen {a + 1}-{b + 1})"
    if doc.original_name not in {f for _n, f, _a in tum_dosya_gercek}:
        return False, "ilgisiz/tuzak belge (hiçbir ekin belgesi değil) ekle eşleşti"
    return False, "başka ekin belgesi bu eke eşleşti"


def calistir(dava: Dava, kok: Path) -> tuple[list[Sonuc], list[dict]]:
    """Davayı yazar, motoru (Ollama'sız) çalıştırır; (eşleşme sonuçları, kaçan gerçek eşleşmeler) döner."""
    kok = Path(kok) / dava.ad
    klasor = kok / "klasor"
    klasor.mkdir(parents=True, exist_ok=True)
    for d in dava.dosyalar:
        _yaz(klasor, d)
    dilekce = write_docx(dava.paras, kok / "dilekce.docx")
    docs = index_client_folder(klasor, kok / "calisma", ocr=False)
    segment_all(docs, use_llm=False)
    analiz = analyze_petition(dilekce, use_llm=False, ocr_quotes=False)
    rep = mt.match_annexes(analiz, docs, use_llm=False, numbering=plan_renumbering(analiz))
    by_id = {d.id: d for d in docs}
    tum = [(n, f, ar) for n, lst in dava.gercek.items() for f, ar in lst]
    sonuc: list[Sonuc] = []
    bulunan: set[tuple[int, str]] = set()
    for m in rep.matches:
        doc = by_id[m.document_id]
        ok, neden = _dogru(m, doc, dava.gercek, tum)
        seg = next((s for s in doc.segments if s.id == m.segment_id), None)
        sayfalar = f"{seg.page_start + 1}-{seg.page_end + 1}" if seg else "tümü"
        bek = "; ".join(f"{f}" + (f" s.{a + 1}-{b + 1}" if ar else "")
                        for f, ar in dava.gercek.get(m.annex_number, []) for a, b in [ar or (0, 0)]) or "(belge yok)"
        if ok:
            bulunan.add((m.annex_number, doc.original_name))
        sonuc.append(Sonuc(dava.ad, dava.senaryo, m.annex_number, doc.original_name, sayfalar, round(m.confidence, 1),
                           style.badge_label(m.confidence), ok, neden, bek))
    kacan = [{"dava": dava.ad, "senaryo": dava.senaryo, "ek": n, "dosya": f}
             for n, f, _ar in tum if (n, f) not in bulunan]
    return sonuc, kacan


def olc(tohum: int = TOHUM, olcek: float = 1.0, kok: Optional[Path] = None,
        davalar: Optional[list[Dava]] = None) -> dict:
    """Tüm davaları üretip çalıştırır; ham sonuçlar + özet döner. Ollama çağrılmaz."""
    from src.ai_local import ollama_client
    gercek_yoklama = ollama_client.is_available
    ollama_client.is_available = lambda *a, **k: False       # yalnız bu süreçte; kaynak koda dokunulmaz
    gecici = None
    try:
        if kok is None:
            gecici = tempfile.mkdtemp(prefix="ekle_kalibrasyon_")
            kok = Path(gecici)
        davalar = davalar if davalar is not None else uret_davalar(tohum, olcek)
        t0 = time.time()
        sonuclar: list[Sonuc] = []
        kacanlar: list[dict] = []
        for d in davalar:
            s, k = calistir(d, kok)
            sonuclar += s
            kacanlar += k
        sure = time.time() - t0
    finally:
        ollama_client.is_available = gercek_yoklama
        if gecici:
            shutil.rmtree(gecici, ignore_errors=True)
    return {"tohum": tohum, "olcek": olcek, "dava_sayisi": len(davalar), "sure_sn": round(sure, 1),
            "sonuclar": sonuclar, "kacanlar": kacanlar, "ozet": ozet(sonuclar, kacanlar)}


def _oran(dogru: int, n: int) -> Optional[float]:
    return round(100.0 * dogru / n, 2) if n else None


def ozet(sonuclar: list[Sonuc], kacanlar: list[dict]) -> dict:
    etiket: dict[str, dict] = {}
    for e in ETIKETLER:
        sub = [s for s in sonuclar if s.etiket == e]
        d = sum(s.dogru for s in sub)
        etiket[e] = {"n": len(sub), "dogru": d, "yanlis": len(sub) - d, "dogruluk_yuzde": _oran(d, len(sub)),
                     "hata_yuzde": _oran(len(sub) - d, len(sub))}
    tum_d = sum(s.dogru for s in sonuclar)
    sen: dict[str, dict] = {}
    for ad in sorted({s.senaryo for s in sonuclar} | {k["senaryo"] for k in kacanlar}):
        satir = {}
        for e in ETIKETLER:
            sub = [s for s in sonuclar if s.senaryo == ad and s.etiket == e]
            satir[e] = {"n": len(sub), "yanlis": sum(not s.dogru for s in sub)}
        satir["kacan"] = sum(1 for k in kacanlar if k["senaryo"] == ad)
        sen[ad] = satir
    yanlislar = [s for s in sonuclar if not s.dogru]
    tur: dict[str, Counter] = {e: Counter() for e in ETIKETLER}
    for s in yanlislar:
        tur[s.etiket][s.gerekce.split(" (")[0].split(";")[0][:60]] += 1
    # tuzak/ilgisiz belgenin ekin 2. belgesi olarak eklenmesi ayrı bir mekanizma: onu çıkarınca "Kesin" doğruluğu
    kes = [s for s in sonuclar if s.etiket == "Kesin"]
    kes_h = [s for s in kes if not s.gerekce.startswith("ilgisiz/tuzak")]
    return {"kesin_ilgisiz_haric": {"n": len(kes_h), "dogruluk_yuzde": _oran(sum(s.dogru for s in kes_h), len(kes_h))},
            "yanlis_turleri": {e: dict(c) for e, c in tur.items()},
"toplam_eslesme": len(sonuclar), "toplam_dogru": tum_d, "genel_dogruluk_yuzde": _oran(tum_d, len(sonuclar)),
            "kacan_gercek_eslesme": len(kacanlar), "etiket": etiket, "senaryo": sen,
            "yanlis_ornekleri": [s.__dict__ for s in sorted(yanlislar, key=lambda s: -s.guven)[:25]]}


def bulgular(oz: dict, kesin_hedef: float = 98.0) -> list[str]:
    """Kesin hedefi tutmuyorsa BULGU satırları (hangi senaryo, hangi etiket, yanlış örnek)."""
    out = []
    k = oz["etiket"]["Kesin"]
    if k["n"] and k["dogruluk_yuzde"] < kesin_hedef:
        out.append(f"BULGU: 'Kesin' doğruluğu %{k['dogruluk_yuzde']} < %{kesin_hedef:g} (n={k['n']}, yanlış={k['yanlis']})")
    for ad, satir in oz["senaryo"].items():
        if satir["Kesin"]["yanlis"]:
            out.append(f"BULGU: senaryo '{ad}': {satir['Kesin']['yanlis']} yanlış 'Kesin' (n={satir['Kesin']['n']})")
    for s in oz["yanlis_ornekleri"]:
        if s["etiket"] == "Kesin":
            out.append(f"  yanlış 'Kesin': {s['dava']} EK-{s['ek']} <- {s['dosya']} (%{s['guven']}); {s['gerekce']}; "
                       f"beklenen {s['beklenen']}")
    return out


def tablo(oz: dict) -> str:
    sat = ["| Etiket | n | Doğru | Yanlış | Doğruluk % | Hata % |", "|---|---:|---:|---:|---:|---:|"]
    for e in ETIKETLER:
        v = oz["etiket"][e]
        sat.append(f"| {e} | {v['n']} | {v['dogru']} | {v['yanlis']} | {v['dogruluk_yuzde']} | {v['hata_yuzde']} |")
    sat.append(f"| **Toplam** | {oz['toplam_eslesme']} | {oz['toplam_dogru']} | "
               f"{oz['toplam_eslesme'] - oz['toplam_dogru']} | {oz['genel_dogruluk_yuzde']} | "
               f"{_oran(oz['toplam_eslesme'] - oz['toplam_dogru'], oz['toplam_eslesme'])} |")
    return "\n".join(sat)


def senaryo_tablosu(oz: dict) -> str:
    sat = ["| Senaryo | Kesin n/yanlış | Muhtemel n/yanlış | Kontrol edin n/yanlış | Kaçan |", "|---|---|---|---|---:|"]
    for ad, s in oz["senaryo"].items():
        sat.append(f"| {ad} | {s['Kesin']['n']}/{s['Kesin']['yanlis']} | {s['Muhtemel']['n']}/{s['Muhtemel']['yanlis']} | "
                   f"{s['Kontrol edin']['n']}/{s['Kontrol edin']['yanlis']} | {s['kacan']} |")
    return "\n".join(sat)


def main(argv: list[str]) -> int:
    tohum, olcek, cikti = TOHUM, 1.0, ROOT / "tools" / "_kayit"
    for i, a in enumerate(argv):
        if a == "--tohum":
            tohum = int(argv[i + 1])
        elif a == "--olcek":
            olcek = float(argv[i + 1])
        elif a == "--cikti":
            cikti = Path(argv[i + 1])
    r = olc(tohum, olcek)
    oz = r["ozet"]
    cikti.mkdir(parents=True, exist_ok=True)
    damga = time.strftime("%Y%m%d_%H%M%S")
    veri = {k: v for k, v in r.items() if k != "sonuclar"}
    veri["sonuclar"] = [s.__dict__ for s in r["sonuclar"]]
    (cikti / f"kalibrasyon_{damga}.json").write_text(json.dumps(veri, ensure_ascii=False, indent=1), encoding="utf-8")
    md = [f"# Güven kalibrasyonu ({damga})", "",
          f"Tohum {tohum}, ölçek {olcek}, {r['dava_sayisi']} yapay dava, {oz['toplam_eslesme']} eşleşme, {r['sure_sn']} sn. "
          f"Ollama kapalı (use_llm=False, gömme yok, OCR yok).", "", tablo(oz), "", senaryo_tablosu(oz), "",
          f"Kaçan gerçek eşleşme (motor eşleştirmedi): {oz['kacan_gercek_eslesme']}", "",
          f"'Kesin' doğruluğu, ilgisiz/tuzak belge eklemesi hariç: {oz['kesin_ilgisiz_haric']}", "",
          "Yanlış eşleşme türleri (etiket -> tür -> adet): " + json.dumps(oz["yanlis_turleri"], ensure_ascii=False),
          ""] + bulgular(oz)
    md += ["", "## En güvenli yanlış eşleşmeler", ""]
    md += [f"- {s['dava']} EK-{s['ek']} <- {s['dosya']} (%{s['guven']}, {s['etiket']}): {s['gerekce']}; "
           f"beklenen {s['beklenen']}" for s in oz["yanlis_ornekleri"]]
    (cikti / f"kalibrasyon_{damga}.md").write_text("\n".join(md), encoding="utf-8")
    print("\n".join(md))
    print(f"\nYazıldı: {cikti / ('kalibrasyon_' + damga + '.json')}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
