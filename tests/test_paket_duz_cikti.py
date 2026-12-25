"""12.11 kararı: UYAP paket çıktısı alt klasörsüz (doğrudan çıktı klasörü) + dilekçe AYRI dosya.

Sentetik PDF'lerle; Ollama gerekmez. Word/LibreOffice denemesi ayrı (gerçek dönüşüm) ve kurulu değilse atlanır.
"""

from __future__ import annotations

import io
from pathlib import Path

import pymupdf
import pytest
from PIL import Image

from src.models.schemas import ExportConfig, ExportMode, ExportPlan, ExportPlanItem, PageVariant
from src.pdf_engine import uyap_packer as up
from src.pdf_engine.uyap_exporter import export
from tests.test_uyap_packing import MIB, noisy_pdf, plan_of


def _cfg(tmp: Path, ad: str = "out", mb: float = 10.0, files: int = 5, **kw) -> ExportConfig:
    return ExportConfig(mode=ExportMode.UYAP_PACKED, output_dir=tmp / ad, uyap_max_mb=mb, uyap_max_files=files,
                        **kw)


def _dilekce_pdf(path: Path, sayfa: int = 2) -> Path:
    d = pymupdf.open()
    for i in range(sayfa):
        pg = d.new_page()
        pg.insert_text((72, 100), f"Dilekce sayfa {i + 1} (EK-1)", fontsize=12)
    d.save(path)
    d.close()
    return path


def _pdfler(klasor: Path) -> list[str]:
    return sorted(p.name for p in Path(klasor).glob("*.pdf"))


def _kalinti(klasor: Path) -> list[str]:
    return sorted(p.name for p in Path(klasor).rglob("*") if ".tmp" in p.name or p.suffix == ".eski")


def test_paket_dosyalari_dogrudan_cikti_klasorune_alt_klasor_yok(tmp_path):
    plan = plan_of(tmp_path, [(1, 2), (2, 2)])
    cfg = _cfg(tmp_path)
    res = export(plan, cfg)
    assert res.packed_files
    out = cfg.output_dir.resolve()
    for f in res.packed_files:
        assert f.path.parent.resolve() == out
    assert not [p for p in out.iterdir() if p.is_dir()], "alt klasör açılmamalı"
    assert all(n[0].isdigit() for n in _pdfler(out))
    assert res.petition_pdf is None


def test_dilekce_ayri_dosya_olarak_ayni_klasore_ve_ek_sinirina_katilmaz(tmp_path):
    plan = plan_of(tmp_path, [(1, 2), (2, 2), (3, 2)])
    dilekce = _dilekce_pdf(tmp_path / "kaynak_dilekce.pdf")
    cfg = _cfg(tmp_path, files=3, include_petition=True)
    res = export(plan, cfg, petition_label="Dava Dilekçesi (son).docx", petition_pdf=dilekce)
    out = cfg.output_dir.resolve()
    assert res.petition_pdf is not None
    assert res.petition_pdf.parent.resolve() == out
    assert res.petition_pdf.name == "Dilekce_Dava_Dilekcesi_son.pdf"
    # ek dosyası sayısı 3'ü aşmaz, dilekçe paketlerin dışında
    assert len(res.packed_files) <= 3
    assert res.petition_pdf not in [f.path for f in res.packed_files]
    assert res.petition_pdf not in res.separate_files
    assert not any("Dilekce sayfa" in "".join(p.get_text() for p in pymupdf.open(f.path)) for f in res.packed_files)
    with pymupdf.open(res.petition_pdf) as d:
        assert len(d) == 2 and "Dilekce sayfa 1" in d[0].get_text()
        assert up.ISARET_DILEKCE in d.metadata["keywords"]
    # kaynak dilekçe baytları etkilenmedi
    with pymupdf.open(dilekce) as d:
        assert up.ISARET_DILEKCE not in (d.metadata.get("keywords") or "")
    assert not res.warnings
    assert _kalinti(out) == []


def test_dilekce_adi_turkce_ve_uzunluk_guvenli():
    assert up.dilekce_cikti_adi("Dilekçe.docx") == "Dilekce.pdf"
    assert up.dilekce_cikti_adi("Dava metni.docx") == "Dilekce_Dava_metni.pdf"
    assert up.dilekce_cikti_adi("") == "Dilekce.pdf"
    uzun = up.dilekce_cikti_adi("Çok " * 80 + ".docx")
    assert uzun.endswith(".pdf") and len(uzun) <= 60 and uzun.isascii()
    assert up.dilekce_cikti_adi("ÖNEMLİ ŞİKÂYET.pdf").startswith("Dilekce_ONEMLI_SIKAYET")


def test_dilekce_secenegi_kapaliysa_yazilmaz(tmp_path):
    plan = plan_of(tmp_path, [(1, 2)])
    dilekce = _dilekce_pdf(tmp_path / "d.pdf")
    cfg = _cfg(tmp_path)          # include_petition kapalı
    res = export(plan, cfg, petition_label="d.pdf", petition_pdf=dilekce)
    assert res.petition_pdf is None
    assert not any(n.startswith("Dilekce") for n in _pdfler(cfg.output_dir))


def test_yeniden_calistirmada_eski_ek_dosyalari_temizlenir_kullanici_dosyalari_kalir(tmp_path):
    plan = plan_of(tmp_path, [(1, 2), (2, 2)])
    cfg = _cfg(tmp_path)
    out = cfg.output_dir
    out.mkdir(parents=True)
    kullanici = out / "rapor.pdf"
    kullanici.write_bytes(b"kullanici")
    numarali = out / "3_EK-benim.pdf"      # numaralı ad ama EKLE işaretsiz => kullanıcınındır
    numarali.write_bytes(b"benim")
    notlar = out / "notlar.txt"
    notlar.write_text("not", encoding="utf-8")
    # önceki turdan kalan, bu turda üretilmeyecek EKLE paket dosyası
    with pymupdf.open() as d:
        d.new_page()
        d.set_metadata({"keywords": up.ISARET_EK})
        d.save(out / "9_EK-99.pdf")

    res = export(plan, cfg)
    adlar = _pdfler(out)
    assert "9_EK-99.pdf" not in adlar
    assert "rapor.pdf" in adlar and numarali.read_bytes() == b"benim" and notlar.exists()
    assert kullanici.read_bytes() == b"kullanici"
    assert {f.path.name for f in res.packed_files} <= set(adlar)
    # ikinci çalıştırma: aynı adlar üzerine yazılır, çoğalma yok
    res2 = export(plan, cfg)
    assert _pdfler(out) == adlar
    assert [f.path.name for f in res2.packed_files] == [f.path.name for f in res.packed_files]
    assert _kalinti(out) == []


def test_kullanici_dosyasiyla_ad_cakismasinda_ustune_yazilmaz(tmp_path):
    plan = plan_of(tmp_path, [(1, 2)])
    cfg = _cfg(tmp_path)
    ilk = export(plan, cfg)
    hedef = ilk.packed_files[0].path
    hedef.unlink()
    hedef.write_bytes(b"kullanicinin kendi dosyasi")      # aynı ad, işaretsiz
    res = export(plan, cfg)
    assert hedef.read_bytes() == b"kullanicinin kendi dosyasi"
    yeni = res.packed_files[0].path
    assert yeni != hedef and yeni.name.endswith("_2.pdf") and yeni.exists()


def test_dilekce_adi_birlesik_pdf_adiyla_cakismaz(tmp_path):
    plan = plan_of(tmp_path, [(1, 1)])
    dilekce = _dilekce_pdf(tmp_path / "x.pdf")
    cfg = _cfg(tmp_path, include_petition=True)
    res = export(plan, cfg, petition_label="Dilekce Ekleri.docx", petition_pdf=dilekce)
    assert res.petition_pdf.name.casefold() != cfg.merged_filename.casefold()


def test_dilekce_zaten_cikti_klasorundeyse_kendi_ustune_yazilmaz(tmp_path):
    """Çıktı klasörü = dilekçenin klasörü ve ad aynı: dosya kopyalanmaz/bozulmaz."""
    plan = plan_of(tmp_path, [(1, 1)])
    out = tmp_path / "out"
    out.mkdir()
    dilekce = _dilekce_pdf(out / "Dilekce.pdf")
    once = dilekce.read_bytes()
    cfg = _cfg(tmp_path, include_petition=True)
    res = export(plan, cfg, petition_label="Dilekce.docx", petition_pdf=dilekce)
    assert res.petition_pdf is not None and res.petition_pdf.resolve() == dilekce.resolve()
    assert dilekce.read_bytes() == once


def test_dilekce_eski_kopyasi_yenisiyle_degisir_ve_isim_degisince_eskisi_silinir(tmp_path):
    plan = plan_of(tmp_path, [(1, 1)])
    d1 = _dilekce_pdf(tmp_path / "a.pdf", 1)
    cfg = _cfg(tmp_path, include_petition=True)
    r1 = export(plan, cfg, petition_label="Birinci.docx", petition_pdf=d1)
    assert r1.petition_pdf.name == "Dilekce_Birinci.pdf"
    d2 = _dilekce_pdf(tmp_path / "b.pdf", 3)
    r2 = export(plan, cfg, petition_label="Ikinci.docx", petition_pdf=d2)
    assert r2.petition_pdf.name == "Dilekce_Ikinci.pdf"
    assert not (cfg.output_dir / "Dilekce_Birinci.pdf").exists()
    with pymupdf.open(r2.petition_pdf) as d:
        assert len(d) == 3


def test_dilekce_10mb_ustuyse_sikistirilir(tmp_path):
    """Büyük (taranmış) dilekçe sınırı aşıyorsa görüntüler küçültülür; küçük sınırla hızlı denenir."""
    plan = plan_of(tmp_path, [(1, 1)])
    d = pymupdf.open()
    pg = d.new_page()
    arr = Image.effect_noise((1500, 1500), 90).convert("RGB")
    buf = io.BytesIO()
    arr.save(buf, "PNG")
    pg.insert_image(pymupdf.Rect(20, 20, 575, 800), stream=buf.getvalue())
    big = tmp_path / "buyuk.pdf"
    d.save(big)
    d.close()
    ham = big.stat().st_size
    mb = ham * 0.5 / 1_000_000          # sınır ham boyutun yarısı => sıkıştırma gerekir
    cfg = _cfg(tmp_path, mb=mb, include_petition=True)
    res = export(plan, cfg, petition_label="Buyuk.docx", petition_pdf=big)
    assert res.petition_pdf is not None
    assert res.petition_pdf.stat().st_size < ham
    assert any("küçültül" in w for w in res.warnings)


def test_dilekce_sikistirilamazsa_uyari_verir_ama_yazilir(tmp_path):
    plan = plan_of(tmp_path, [(1, 1)])
    dilekce = _dilekce_pdf(tmp_path / "k.pdf")
    cfg = _cfg(tmp_path, mb=0.0005, include_petition=True)      # 500 bayt sınırı: hiçbir şey sığmaz
    res = export(plan, cfg, petition_label="K.docx", petition_pdf=dilekce)
    assert res.petition_pdf is not None and res.petition_pdf.exists()
    assert any("Dilekçe dosyası" in w for w in res.warnings)
    assert res.petition_pdf in res.oversized_files


def test_bozuk_dilekce_paketi_engellemez(tmp_path):
    plan = plan_of(tmp_path, [(1, 1)])
    bozuk = tmp_path / "bozuk.pdf"
    bozuk.write_bytes(b"%PDF-bozuk")
    cfg = _cfg(tmp_path, include_petition=True)
    res = export(plan, cfg, petition_label="B.docx", petition_pdf=bozuk)
    assert res.packed_files and res.petition_pdf is None
    assert any("açılamadığı için" in w for w in res.warnings)


class _Iptal(Exception):
    pass


class _Jeton:
    """``esik``. denetimde iptal eder (export içindeki denetim noktalarını sırayla dener)."""

    def __init__(self, esik: int) -> None:
        self.esik, self.n, self.cancelled = esik, 0, False

    def check(self) -> None:
        self.n += 1
        if self.n >= self.esik:
            self.cancelled = True
            raise _Iptal()


def test_iptalde_dilekce_dahil_onceki_cikti_geri_konur(tmp_path):
    """Her denetim noktasında iptal: ek dosyaları + dilekçe çalışma öncesi hâline döner, kalıntı kalmaz."""
    plan = plan_of(tmp_path, [(1, 2)])
    d1 = _dilekce_pdf(tmp_path / "a.pdf", 1)
    cfg = _cfg(tmp_path, include_petition=True)
    export(plan, cfg, petition_label="A.docx", petition_pdf=d1)
    out = cfg.output_dir
    once = {p.name: p.read_bytes() for p in out.glob("*.pdf")}
    d2 = _dilekce_pdf(tmp_path / "b.pdf", 4)       # farklı içerik: yazılırsa baytlar değişir
    iptal_sayisi = 0
    for esik in range(1, 60):
        try:
            export(plan, cfg, petition_label="A.docx", petition_pdf=d2, cancel=_Jeton(esik))
        except _Iptal:
            iptal_sayisi += 1
            sonra = {p.name: p.read_bytes() for p in out.glob("*.pdf")}
            assert sonra == once, f"iptal (denetim {esik}) sonrası önceki çıktı AYNEN kalmalı"
            assert _kalinti(out) == []
        else:
            break
    assert iptal_sayisi >= 5, "iptal birden çok denetim noktasında denenmiş olmalı"


def test_cikti_klasoru_musteri_klasoruyse_paket_ve_dilekce_indekslenmez(tmp_path):
    """Çıktı = müvekkil klasörü: önceki turun paket dosyaları ve dilekçe kopyası müvekkil belgesi sayılmaz."""
    from src.ui.controller import EkleController as Controller

    plan = plan_of(tmp_path, [(1, 2)])
    dilekce = _dilekce_pdf(tmp_path / "kaynak.pdf")
    musteri = tmp_path / "musteri"
    musteri.mkdir()
    cfg = ExportConfig(mode=ExportMode.UYAP_PACKED, output_dir=musteri, include_petition=True)
    res = export(plan, cfg, petition_label="Dava.docx", petition_pdf=dilekce)
    kullanici_belge = musteri / "kullanici_belge.pdf"
    kullanici_belge.write_bytes(b"x")
    benzer = musteri / "Dilekce_Dava.pdf.bak"
    benzer.write_bytes(b"x")

    ctl = Controller(use_llm=False, ocr=False)
    ctl.petition, ctl.client_folder, ctl.output_dir = tmp_path / "Dava.docx", musteri, musteri
    for f in res.packed_files:
        assert ctl._kendi_cikti_dosyasi_mi(f.path)
    assert ctl._kendi_cikti_dosyasi_mi(res.petition_pdf)
    assert not ctl._kendi_cikti_dosyasi_mi(kullanici_belge)
    assert not ctl._kendi_cikti_dosyasi_mi(benzer)


def test_paneldeki_dilekce_metni_moda_gore(monkeypatch):
    import os

    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PyQt6.QtWidgets import QApplication

    from src.ui.widgets import export_panel as ep

    _ = QApplication.instance() or QApplication([])
    p = ep.ExportPanel()
    assert p.petition_check.text() == ep.PETITION_TEXT_MERGED
    p.radios[ExportMode.UYAP_PACKED].setChecked(True)
    assert p.petition_check.text() == ep.PETITION_TEXT_FOLDER
    assert "klasör" in p._petition_info.toolTip().lower()
    p.radios[ExportMode.BOTH].setChecked(True)
    assert p.petition_check.text() == ep.PETITION_TEXT_MERGED
    p.radios[ExportMode.UYAP_PACKED].setChecked(True)
    p.set_petition_option(False, "UDF dilekçeden PDF üretilemiyor.")
    assert "UDF" in p.petition_check.toolTip()                  # neden ipucunu ezmez
    p.set_petition_option(True, "")
    assert "klasörüne" in p.petition_check.toolTip()


def test_sonuc_penceresi_dilekce_dosyasini_gosterir(tmp_path):
    import os

    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PyQt6.QtWidgets import QApplication, QLabel, QTextEdit

    from src.ui.dialogs.dialogs import ExportSummaryDialog

    _ = QApplication.instance() or QApplication([])
    plan = plan_of(tmp_path, [(1, 2)])
    dilekce = _dilekce_pdf(tmp_path / "d.pdf")
    cfg = _cfg(tmp_path, include_petition=True)
    res = export(plan, cfg, petition_label="Dava.docx", petition_pdf=dilekce)
    dlg = ExportSummaryDialog(res, cfg.output_dir)
    metin = dlg.findChild(QTextEdit).toPlainText()
    assert res.petition_pdf.name in metin and "UYAP_5_Ek" not in metin
    assert res.packed_files[0].path.name in metin
    assert any(f"{len(res.packed_files) + 1} dosya oluşturuldu" in lb.text() for lb in dlg.findChildren(QLabel))
