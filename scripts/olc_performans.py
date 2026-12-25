"""Uçtan uca performans ölçümü (Y5).

Yalnızca YAPAY veri: dilekçe ve ekler `scripts/sentetik` ile kodla üretilir; gerçek müvekkil
verisi, Ollama ve Tesseract KULLANILMAZ (`use_llm=False, ocr=False`). `CaseSession` ile
open → analyze → decide → index → match → export adımlarının süreleri ölçülür; sonuç JSON
olarak stdout'a (konsola) ve istenirse `--cikti` dosyasına yazılır.

Kullanım:
    .venv\\Scripts\\python.exe scripts\\olc_performans.py --sayfa 50
    .venv\\Scripts\\python.exe scripts\\olc_performans.py --sayfa 200 --cikti tmp\\perf.json

Hedefler: 50 sayfa ≤ 60 sn, 200 ≤ 240 sn, 500 ≤ 600 sn.
`tests/test_performans.py` eşiği bu hedeflerin 2 katıdır (50 ≤ 120 sn, 200 ≤ 480 sn,
500 ≤ 1200 sn); 200/500 ölçümleri yalnız `EKLE_PERF=1` iken koşar.

Notlar:
    * Tüm adlar/veriler UYDURMADIR.
    * Sayfa sayısı hedefi belge sayısıyla kurulur (varsayılan: her belge 10 sayfa).
"""

from __future__ import annotations

import argparse
import contextlib
import json
import os
import shutil
import sys
import tempfile
import time
from datetime import datetime
from pathlib import Path
from typing import Iterator, Optional

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import pymupdf  # noqa: E402

from scripts.sentetik import dilekce  # noqa: E402

# Ölçüm yapılan sayfa sayıları ve hedef süreler (sn).
SAYFA_SECENEKLERI = (50, 200, 500)
HEDEFLER: dict[int, float] = {50: 60.0, 200: 240.0, 500: 600.0}
VARSAYILAN_SAYFA = 50
# Her yapay belge kaç sayfa olsun (toplam sayfa = belge sayısı × bu değer).
BELGE_SAYFASI = 10
# Belge başlıkları (döngüyle çoğaltılır, her belgede farklı numara ile).
BASLIKLAR = ("KIRA SOZLESMESI", "BANKA DEKONTU", "IRSALIYE", "FATURA", "SERTIFIKA", "SARTNAME")


@contextlib.contextmanager
def _surec(sureler: dict[str, float], ad: str) -> Iterator[None]:
    """Bloğun süresini `sureler[ad]` alanına yazar (hata olsa da yazar)."""
    basla = time.perf_counter()
    try:
        yield
    finally:
        sureler[ad] = time.perf_counter() - basla


def _belge_pdf(dst: Path, baslik: str, sayfa: int) -> Path:
    """Tam `sayfa` sayfalık yapay PDF üretir (ilk paragraf başlık; fazla sayfalar kırpılır).

    Sayfa sayısı, metin akışına bırakılmak yerine kırpma ile sabitlenir: ölçümler
    sayfa sayısına göre karşılaştırılabilir olsun.
    """
    dst = Path(dst)
    dst.parent.mkdir(parents=True, exist_ok=True)
    carpan = 18
    for _ in range(4):
        paragraflar = [baslik, ""]
        for i in range(sayfa * carpan):
            paragraflar.append(
                f"{baslik} — madde {i + 1}: taraflar arasında mutabık kalınan hususlar "
                "işbu belgede kayda geçirilmiştir."
            )
        dilekce.write_text_pdf(paragraflar, dst, header=None, footer="")
        gecici = dst.with_name(dst.stem + ".tmp.pdf")
        kirpildi = False
        belge = pymupdf.open(dst)
        try:
            if belge.page_count < sayfa:
                carpan *= 2
                continue
            if belge.page_count > sayfa:
                # 0 tabanlı ve KAPSAYICI: `sayfa` … son sayfa silinir, 0…sayfa-1 kalır.
                belge.delete_pages(sayfa, belge.page_count - 1)
                belge.save(gecici, garbage=3, deflate=True)
                kirpildi = True
        finally:
            belge.close()
        if kirpildi:
            # Windows'ta açık belge dosyası değiştirilemez: kapatıktan sonra yerine koyarız.
            os.replace(gecici, dst)
        return dst
    raise RuntimeError(f"Belge istenen sayfa sayısına ulaşmadı: {dst} ({sayfa} sayfa)")


def dava_kur(kok: Path, sayfa: int, belge_sayfasi: int = BELGE_SAYFASI) -> dict:
    """Toplam `sayfa` sayfalık yapay davayı kurar.

    Döner: ``{"dilekce": Path, "klasor": Path, "belge_sayisi": int, "kaynak_sayfa": int}``
    """
    kok = Path(kok)
    klasor = kok / "gelen"
    klasor.mkdir(parents=True, exist_ok=True)
    belge_sayisi = max(1, sayfa // belge_sayfasi)
    satirlar = [
        "17. ASİYE TİCARET MAHKEMESİ'NE",
        "DAVACI : ÖRNEK KİMYA SAN. VE TİC. LTD. ŞTİ.",
        "DAVALI : ÖRNEK LOJİSTİK A.Ş.",
        "KONU : Beyanlarımızın sunumudur.",
        "AÇIKLAMALAR",
        "Taraflar arasındaki ticari ilişki kapsamında düzenlenen belgeler aşağıda sayılmıştır.",
    ]
    kaynak_sayfa = 0
    for i in range(1, belge_sayisi + 1):
        baslik = f"{BASLIKLAR[(i - 1) % len(BASLIKLAR)]} {i}"
        _belge_pdf(klasor / f"belge_{i:02d}.pdf", baslik, belge_sayfasi)
        kaynak_sayfa += belge_sayfasi
        satirlar.append(f"{baslik} EK-{i} ile sunulmuştur.")
    satirlar.append("SONUÇ VE İSTEM : Davanın kabulüne karar verilmesini saygıyla talep ederiz.")
    satirlar.append("Davacı Vekili Av. Örnek Avukat")
    dilekce_yolu = dilekce.write_docx(satirlar, kok / "dilekce.docx")
    return {
        "dilekce": dilekce_yolu,
        "klasor": klasor,
        "belge_sayisi": belge_sayisi,
        "kaynak_sayfa": kaynak_sayfa,
    }


def olc(sayfa: int = VARSAYILAN_SAYFA, kok: Optional[Path] = None,
        use_llm: bool = False, ocr: bool = False, threshold: float = 60.0) -> dict:
    """Yapay davayı uçtan uca koşar ve adım sürelerini (sn) döndürür.

    `kok` verilmezse geçici bir klasör kurulur ve iş bitince silinir.
    """
    sayfa = int(sayfa)
    if sayfa < BELGE_SAYFASI:
        raise ValueError(f"Sayfa sayısı en az {BELGE_SAYFASI} olmalı: {sayfa}")

    # İçe aktarımlar bilinçli olarak burada: PyQt6 yalnız gerçek koşuda yüklensin.
    from src.models.schemas import ExportMode
    from src.session import CaseSession

    gecici = kok is None
    kok = Path(kok) if kok is not None else Path(tempfile.mkdtemp(prefix="ekle_perf_"))
    try:
        sureler: dict[str, float] = {}
        with _surec(sureler, "hazirlik"):
            veri = dava_kur(kok / "veri", sayfa)

        oturum = CaseSession(use_llm=use_llm, ocr=ocr, threshold=threshold)
        with _surec(sureler, "open"):
            oturum.open_case(veri["dilekce"], veri["klasor"], kok / "cikti")
        with _surec(sureler, "analyze"):
            analiz = oturum.analyze()
        with _surec(sureler, "decide"):
            oturum.decide()
        with _surec(sureler, "index"):
            belgeler = oturum.index()
        with _surec(sureler, "match"):
            rapor = oturum.match()
        with _surec(sureler, "export"):
            sonuc = oturum.export(ExportMode.SINGLE_MERGED)

        akis = sum(sureler[ad] for ad in ("open", "analyze", "decide", "index", "match", "export"))
        hedef = HEDEFLER.get(sayfa)
        return {
            "sayfa_hedefi": sayfa,
            "kaynak_sayfa": veri["kaynak_sayfa"],
            "belge_sayisi": veri["belge_sayisi"],
            "okunan_belge": len(belgeler),
            "ek_sayisi": len(analiz.annexes),
            "eslesme": len(rapor.matches),
            "cikti_sayfa": sonuc.total_pages,
            "sureler_sn": {ad: round(deger, 2) for ad, deger in sureler.items()},
            "akis_sn": round(akis, 2),
            "toplam_sn": round(akis + sureler["hazirlik"], 2),
            "hedef_sn": hedef,
            "hedef_asildi": bool(hedef is not None and akis > hedef),
            "use_llm": use_llm,
            "ocr": ocr,
            "tarih": datetime.now().isoformat(timespec="seconds"),
        }
    finally:
        if gecici:
            shutil.rmtree(kok, ignore_errors=True)


def yaz(sonuc: dict, yol: Path) -> Path:
    """Ölçümü UTF-8 JSON olarak yazar (atomik: `.tmp` + `os.replace`)."""
    yol = Path(yol)
    yol.parent.mkdir(parents=True, exist_ok=True)
    gecici = yol.with_name(yol.name + ".tmp")
    gecici.write_text(json.dumps(sonuc, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(gecici, yol)
    return yol


def _arg_ayristirici() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description="EKLE uçtan uca performans ölçümü (yapay veri)")
    ap.add_argument("--sayfa", type=int, choices=SAYFA_SECENEKLERI, default=VARSAYILAN_SAYFA,
                    help="toplam sayfa sayısı (varsayılan 50)")
    ap.add_argument("--cikti", type=Path, default=None, help="JSON çıktı dosyası (isteğe bağlı)")
    ap.add_argument("--kok", type=Path, default=None,
                    help="çalışma klasörü (verilmezse geçici klasör kurulup silinir)")
    return ap


def main(argv: Optional[list[str]] = None) -> int:
    args = _arg_ayristirici().parse_args(argv)
    sonuc = olc(args.sayfa, args.kok)
    print(json.dumps(sonuc, ensure_ascii=False, indent=1))
    if args.cikti:
        yaz(sonuc, args.cikti)
    sureler = sonuc["sureler_sn"]
    ozet = " — ".join(f"{ad}={deger:.1f} sn" for ad, deger in sureler.items())
    hedef = sonuc["hedef_sn"]
    durum = "HEDEF AŞILDI" if sonuc["hedef_asildi"] else "hedef içinde"
    print(f"[performans] {sonuc['sayfa_hedefi']} sayfa: {ozet} — akış={sonuc['akis_sn']:.1f} sn "
          f"(hedef {hedef:.0f} sn, {durum})", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
