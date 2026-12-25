"""UYAP (N Ek - M MB) paketleme testleri; sentetik gürültülü PDF'lerle, küçük sınırlarla."""

from __future__ import annotations

import io
from pathlib import Path

import numpy as np
import pymupdf
import pytest
from PIL import Image

from src.models.schemas import ExportConfig, ExportMode, ExportPlan, ExportPlanItem, PageVariant
from src.pdf_engine.uyap_exporter import export

MIB = 1024 * 1024


def noisy_pdf(path: Path, pages: int, seed: int = 0, px: int = 300) -> Path:
    """Her sayfada 1 inç karelik (px dpi) gürültülü JPEG: boyut yaratır, sıkışmaz."""
    rng = np.random.default_rng(seed)
    doc = pymupdf.open()
    for i in range(pages):
        arr = rng.integers(0, 256, (px, px, 3), dtype=np.uint8)
        buf = io.BytesIO()
        Image.fromarray(arr).save(buf, "JPEG", quality=90)
        pg = doc.new_page(width=595, height=842)
        pg.insert_text((72, 60), f"Sayfa {i + 1}", fontsize=12)
        pg.insert_image(pymupdf.Rect(72, 100, 72 + 72, 100 + 72), stream=buf.getvalue())
    doc.save(path)
    doc.close()
    return path


def plan_of(tmp: Path, specs: list[tuple[int, int]]) -> ExportPlan:
    """specs: [(ek_no, sayfa_sayısı)]"""
    items = []
    for n, pages in specs:
        pdf = noisy_pdf(tmp / f"ek{n}.pdf", pages, seed=n)
        items.append(ExportPlanItem(annex_number=n, annex_title=f"Belge {n}", doc_no=1, docs_in_annex=1,
                                    variant=PageVariant.SINGLE, source_pdf=pdf, page_start=0, page_end=pages - 1))
    return ExportPlan(items=items)


def cfg_of(tmp: Path, mb: float, files: int) -> ExportConfig:
    return ExportConfig(mode=ExportMode.UYAP_PACKED, output_dir=tmp / "out", uyap_max_mb=mb, uyap_max_files=files)


def texts(path: Path) -> list[str]:
    with pymupdf.open(path) as d:
        return [p.get_text() for p in d]


def stamped_pages(res) -> int:
    n = 0
    for f in res.packed_files:
        n += sum(1 for t in texts(f.path) if "EK-" in t and "Sayfa" in t)
    return n


def test_everything_fits_no_lossy(tmp_path):
    plan = plan_of(tmp_path, [(1, 2), (2, 2), (3, 2)])
    sizes = [Path(i.source_pdf).stat().st_size for i in plan.items]
    cfg = cfg_of(tmp_path, mb=sum(sizes) * 1.3 / MIB, files=3)
    res = export(plan, cfg)
    assert 1 <= len(res.packed_files) <= 3
    assert not res.oversized_files and not res.warnings
    for f in res.packed_files:
        assert f.size_mb * MIB < cfg.uyap_max_mb * MIB
        assert f.compression == []
    order = [c for f in res.packed_files for c in f.contents]
    assert order == ["EK-1", "EK-2", "EK-3"]
    assert stamped_pages(res) == 6
    assert res.total_pages >= 6
    # 12.11: alt klasör yok, doğrudan çıktı klasörü
    assert all(f.path.parent == cfg.output_dir.resolve() or f.path.parent == cfg.output_dir
               for f in res.packed_files)


def test_small_annexes_merge_and_name(tmp_path):
    plan = plan_of(tmp_path, [(1, 8), (5, 1), (6, 1), (7, 1), (8, 1)])
    big = Path(plan.items[0].source_pdf).stat().st_size
    cfg = cfg_of(tmp_path, mb=big * 1.25 / MIB, files=5)   # D15: ondalık MB × %95 güvenlik payı
    res = export(plan, cfg)
    names = [f.path.name for f in res.packed_files]
    assert names[0].startswith("1_EK-1_")
    assert any(n == "2_EK-5_EK-8.pdf" for n in names), names
    merged = res.packed_files[-1]
    assert merged.contents == ["EK-5", "EK-6", "EK-7", "EK-8"]
    with pymupdf.open(merged.path) as d:
        assert [t[1] for t in d.get_toc()][0].startswith("EK-5")
        assert len(d.get_toc()) == 4
    assert stamped_pages(res) == 12


def test_oversized_annex_is_split_by_pages(tmp_path):
    plan = plan_of(tmp_path, [(1, 6), (2, 1)])
    one = Path(plan.items[0].source_pdf).stat().st_size / 6
    cfg = cfg_of(tmp_path, mb=one * 3.6 / MIB, files=5)     # D15: ondalık MB × %95 güvenlik payı
    res = export(plan, cfg)
    assert not res.oversized_files and not res.warnings
    names = [f.path.name for f in res.packed_files]
    assert names[0] == "1_EK-1_1.Bolum.pdf" and names[1].startswith("2_EK-1_2.Bolum")
    assert res.packed_files[0].contents == ["EK-1 (1. Bölüm)"]
    assert all(f.compression == [] for f in res.packed_files)
    assert stamped_pages(res) == 7
    # sıra korunur: bölüm sayfaları ardışık
    nums = [int(t.split("Sayfa")[1].split()[0]) for f in res.packed_files[:2] for t in texts(f.path) if "Sayfa" in t]
    assert nums[:6] == [1, 2, 3, 4, 5, 6]


def test_lossy_tiers_applied_only_when_needed(tmp_path):
    plan = plan_of(tmp_path, [(n, 3) for n in range(1, 5)])
    each = Path(plan.items[0].source_pdf).stat().st_size
    # her ek ~tek dosya gerektirir (sınır ~1.2 ek) ama yalnız 2 dosya izinli -> sıkıştırma şart
    cfg = cfg_of(tmp_path, mb=each * 2.1 / MIB, files=2)
    res = export(plan, cfg)
    assert len(res.packed_files) <= 2
    assert not res.oversized_files
    assert any(f.compression for f in res.packed_files)
    assert stamped_pages(res) == 12
    assert [c for f in res.packed_files for c in f.contents] == [f"EK-{n}" for n in range(1, 5)]


def test_cannot_fit_warns(tmp_path):
    plan = plan_of(tmp_path, [(n, 3) for n in range(1, 5)])
    each = Path(plan.items[0].source_pdf).stat().st_size
    cfg = cfg_of(tmp_path, mb=each * 0.9 / MIB, files=1)
    res = export(plan, cfg)
    assert len(res.packed_files) > 1
    assert any("sığdırılamadı" in w for w in res.warnings)
    assert stamped_pages(res) == 12


# ---------------------------------------------------------------- D23: varsayılan UYAP sınırı 10 MB / 5 belge


def big_noisy_pdf(path: Path, pages: int, seed: int = 0, px: int = 1200) -> Path:
    """Sayfa başına büyük, sıkışmayan gürültü görüntüsü (PNG): gerçek 10 MB sınırını denemek için.

    Her sayfaya AYRI görüntü eklenir; aynı akış tekilleştirildiği için tek görüntü boyutu büyütmez.
    """
    rng = np.random.default_rng(seed)
    doc = pymupdf.open()
    for i in range(pages):
        arr = rng.integers(0, 256, (px, px, 3), dtype=np.uint8)
        buf = io.BytesIO()
        Image.fromarray(arr).save(buf, "PNG", compress_level=1)
        pg = doc.new_page(width=595, height=842)
        pg.insert_text((72, 60), f"Sayfa {i + 1}", fontsize=12)
        pg.insert_image(pymupdf.Rect(72, 100, 523, 800), stream=buf.getvalue())
    doc.save(path)
    doc.close()
    return path


def big_plan(tmp: Path, specs: list[tuple[int, int]], px: int = 1200) -> ExportPlan:
    """specs: [(ek_no, sayfa_sayısı)]; gerçek ~1 MB/sayfa gürültüyle büyük paket."""
    items = []
    for n, pages in specs:
        pdf = big_noisy_pdf(tmp / f"buyuk{n}.pdf", pages, seed=n, px=px)
        items.append(ExportPlanItem(annex_number=n, annex_title=f"Belge {n}", doc_no=1, docs_in_annex=1,
                                    variant=PageVariant.SINGLE, source_pdf=pdf, page_start=0, page_end=pages - 1))
    return ExportPlan(items=items)


def test_default_uyap_limits_are_10mb_and_5_files(tmp_path):
    """(a) Varsayılan yapılandırma: belge başına 10 MB, en fazla 5 belge."""
    cfg = ExportConfig(output_dir=tmp_path)
    assert cfg.uyap_max_mb == 10.0
    assert cfg.uyap_max_files == 5


def test_single_part_over_10mb_warns_with_new_limit(tmp_path, monkeypatch):
    """(b) Varsayılan 10 MB sınırını aşan tek parça: 'sınır aşıldı' uyarısı 10 MB ile yazılır.

    Sıkıştırma kademeleri kapatılır (TIERS=()); gerçek yüksek kaliteli görüntülü ek hiç küçülmeden
    sınırın üstünde kalır ve mevcut oversized uyarısı tetiklenir.
    """
    from src.pdf_engine import uyap_packer

    monkeypatch.setattr(uyap_packer, "TIERS", ())
    plan = big_plan(tmp_path, [(1, 1)], px=2400)   # tek sayfa: bölünemez, 10 MB üstünde kalır
    size_mb = Path(plan.items[0].source_pdf).stat().st_size / MIB
    assert size_mb > 10, f"yapay ek 10 MB'ı aşmalıydı: {size_mb:.1f} MB"
    cfg = ExportConfig(mode=ExportMode.UYAP_PACKED, output_dir=tmp_path / "out", uyap_max_files=1)
    res = export(plan, cfg)
    assert res.oversized_files, res.warnings
    assert any("10 MB" in w for w in res.warnings), res.warnings


def test_40mb_package_fits_five_files_under_10mb(tmp_path):
    """(c) Toplam ≈ 40 MB yapay paket: en fazla 5 dosya, her biri 10 MB altında."""
    plan = big_plan(tmp_path, [(n, 3) for n in range(1, 5)], px=1100)
    total = sum(Path(i.source_pdf).stat().st_size for i in plan.items) / MIB
    assert total > 30, f"yapay paket beklenenden küçük: {total:.1f} MB"
    cfg = ExportConfig(mode=ExportMode.UYAP_PACKED, output_dir=tmp_path / "out")
    res = export(plan, cfg)
    assert len(res.packed_files) <= 5
    for f in res.packed_files:
        assert f.path.stat().st_size < 10 * MIB, f"dosya çok büyük: {f.path.name}"
    assert not res.oversized_files
    assert [c for f in res.packed_files for c in f.contents if not c.endswith("Bölüm)")] or res.packed_files


def test_70mb_package_never_exceeds_five_files(tmp_path):
    """(d) 5 dosyaya sığmayan ≈ 60 MB paket: kalite kademeli düşürülür, dosya sayısı 5'i aşmaz.

    Sığdırmak için ya kalite düşürülür (compression dolu) ya da fazlası uyarıyla bildirilir.
    """
    plan = big_plan(tmp_path, [(n, 1) for n in range(1, 11)], px=1400)
    total = sum(Path(i.source_pdf).stat().st_size for i in plan.items) / MIB
    assert total > 50, f"yapay paket beklenenden küçük: {total:.1f} MB"
    cfg = ExportConfig(mode=ExportMode.UYAP_PACKED, output_dir=tmp_path / "out")
    res = export(plan, cfg)
    assert len(res.packed_files) <= 5
    assert any(f.compression for f in res.packed_files) or res.warnings
    for f in res.packed_files:
        assert f.path.stat().st_size < 10 * MIB, f"dosya 10 MB'ı aşıyor: {f.path.name}"


# ------------------------------------------ D10 / KUSUR-12: iptalde önceki geçerli çıktı korunur


def _sha256(path: Path) -> str:
    import hashlib

    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def _pdf_adlari(sub: Path) -> list[str]:
    return sorted(p.name for p in Path(sub).glob("*.pdf"))


def _gecici_kalinti(sub: Path) -> list[str]:
    return sorted(p.name for p in Path(sub).rglob("*") if ".tmp" in p.name or p.suffix == ".eski")


def test_uyap_iptalde_onceki_cikti_korunur(tmp_path, monkeypatch):
    """D10 / KUSUR-12: yazım sırasında iptal edilirse önceki turun geçerli çıktısı AYNEN kalır.

    Eski davranış: ``_dosyalari_yaz`` yazımdan ÖNCE ``^\\d+_EK-*.pdf`` dosyalarını siliyordu; iptalde
    önceki çıktı yok oluyordu (diğer 3 modda ``.tmp`` + yedek geri koyma ile korunuyor).
    """
    from src.pdf_engine import uyap_packer as up
    from src.ui.controller import CancelToken, Cancelled

    plan = plan_of(tmp_path, [(1, 2), (2, 2)])
    top = sum(Path(i.source_pdf).stat().st_size for i in plan.items)
    cfg = cfg_of(tmp_path, mb=top * 0.6 / MIB, files=5)     # her ek tek başına sığar -> iki paket dosyası
    ilk = export(plan, cfg)
    assert len(ilk.packed_files) == 2, [f.path.name for f in ilk.packed_files]
    sub = ilk.packed_files[0].path.parent
    eski_adlar = _pdf_adlari(sub)
    eski_sha = {p.name: _sha256(p) for p in sub.glob("*.pdf")}

    token = CancelToken()
    gercek_yaz = up._atomik_yaz

    def yaz_ve_iptal(path, veri, gecici):
        gercek_yaz(path, veri, gecici)
        token.cancel()             # ilk dosya diske yazıldıktan sonra "İptal"e basılmış gibi

    monkeypatch.setattr(up, "_atomik_yaz", yaz_ve_iptal)
    with pytest.raises(Cancelled):
        export(plan, cfg, cancel=token)

    assert _pdf_adlari(sub) == eski_adlar, "önceki geçerli çıktı korunmalı"
    assert {p.name: _sha256(p) for p in sub.glob("*.pdf")} == eski_sha, "önceki çıktı sha256 aynı kalmalı"
    assert _gecici_kalinti(sub) == [], f"geçici/yedek kalıntısı kalmamalı: {_gecici_kalinti(sub)}"


def test_uyap_yazim_hatasinda_onceki_cikti_geri_konur(tmp_path, monkeypatch):
    """D15 / KUSUR-16: yazım sırasında OSError (disk dolu vb.) çıkarsa da önceki çıktı AYNEN kalır.

    Eski davranış: ``_dosyalari_yaz`` geri koymayı yalnız iptalde yapıyordu; OSError'da birinci
    dosya yeni içerikle değiştirilmiş, ikinci dosya yedeğe taşınmış hâlde kalıyor, ``.tmp.eski``
    kalıntısı da temizlikte silinip ÖNCEKİ GEÇERLİ çıktı kayboluyordu.
    """
    from src.pdf_engine import uyap_packer as up

    plan = plan_of(tmp_path, [(1, 2), (2, 2)])
    top = sum(Path(i.source_pdf).stat().st_size for i in plan.items)
    cfg = cfg_of(tmp_path, mb=top * 0.6 / MIB, files=5)
    ilk = export(plan, cfg)
    assert len(ilk.packed_files) == 2, [f.path.name for f in ilk.packed_files]
    sub = ilk.packed_files[0].path.parent
    eski_adlar = _pdf_adlari(sub)
    eski_sha = {p.name: _sha256(p) for p in sub.glob("*.pdf")}

    gercek_yaz = up._atomik_yaz
    sayac = {"n": 0}

    def yaz_sonra_hata(path, veri, gecici):
        gercek_yaz(path, veri, gecici)
        sayac["n"] += 1
        if sayac["n"] == 2:                 # ikinci dosya diske yazıldıktan sonra disk hatası
            raise OSError(28, "Disk dolu (simülasyon)")

    monkeypatch.setattr(up, "_atomik_yaz", yaz_sonra_hata)
    with pytest.raises(OSError):
        export(plan, cfg)

    assert _pdf_adlari(sub) == eski_adlar, "önceki geçerli çıktı sayısı/adları korunmalı"
    assert {p.name: _sha256(p) for p in sub.glob("*.pdf")} == eski_sha, "önceki çıktı sha256 aynı kalmalı"
    assert _gecici_kalinti(sub) == [], f"yedek/.tmp kalıntısı kalmamalı: {_gecici_kalinti(sub)}"


def test_uyap_siniri_ondalik_mb_ve_guvenlik_payi(tmp_path):
    """D15: UYAP "10 MB" ondalık (10.000.000 bayt) sayılır; güvenlik payı %95.

    Eski kod 10 MiB (10.485.760) × %97 = 10.171.187 bayt kullanıyordu.
    """
    from src.pdf_engine import uyap_exporter as ux

    assert ux.uyap_sinir_bayt(10.0) == 10_000_000
    assert ux.uyap_guvenli_sinir_bayt(10.0) == 9_500_000
    varsayilan = ExportConfig(output_dir=tmp_path)
    assert ux.uyap_sinir_bayt(varsayilan.uyap_max_mb) == 10_000_000, "10 MiB değil, ondalık 10 MB"
    assert ux.uyap_guvenli_sinir_bayt(varsayilan.uyap_max_mb) == 9_500_000


def _tek_dosyalik_boyut(tmp_path: Path, plan: ExportPlan, ad: str) -> int:
    """Aynı planı çok büyük sınırla bir kez paketleyip sıkıştırmasız tek dosya boyutunu ölçer."""
    cfg = ExportConfig(mode=ExportMode.UYAP_PACKED, output_dir=tmp_path / ad,
                       uyap_max_mb=1000.0, uyap_max_files=5)
    res = export(plan, cfg)
    assert len(res.packed_files) == 1
    return res.packed_files[0].path.stat().st_size


def test_9_6_ondalik_mb_paket_siniri_asip_9_4_mb_sigar(tmp_path):
    """D15: güvenli sınır 9,5 ondalık MB iken 9,6 MB'lık paket artık sığmaz, 9,4 MB sığar.

    Boyutlar oransal kurulur (T = sıkıştırmasız tek dosya boyutu): sınır T'nin 9,6/10 katı ise
    paket 9,5/9,6 = 0,99 × T sınırına göre büyüktür (bölünür/sıkıştırılır); 9,4/10 katı ise
    9,5/9,4 = 1,01 × T sınırına sığar (tek dosya, kalite kaybı yok).
    """
    plan = plan_of(tmp_path, [(1, 3), (2, 3)])
    T = _tek_dosyalik_boyut(tmp_path, plan, "olcum")

    cfg_buyuk = ExportConfig(mode=ExportMode.UYAP_PACKED, output_dir=tmp_path / "sinir_ustu",
                             uyap_max_mb=T * 10 / 9_600_000, uyap_max_files=5)
    res = export(plan, cfg_buyuk)
    assert len(res.packed_files) > 1 or res.packed_files[0].compression, (
        f"9,6 ondalık MB'lık paket 9,5 MB güvenli sınıra sığmamalı: {len(res.packed_files)} dosya, "
        f"sıkıştırma {[f.compression for f in res.packed_files]}")

    cfg_sigar = ExportConfig(mode=ExportMode.UYAP_PACKED, output_dir=tmp_path / "sinir_alti",
                             uyap_max_mb=T * 10 / 9_400_000, uyap_max_files=5)
    res2 = export(plan, cfg_sigar)
    assert len(res2.packed_files) == 1, [f.path.name for f in res2.packed_files]
    assert res2.packed_files[0].compression == [], "9,4 ondalık MB sınırın altında: sıkıştırma gerekmez"
    assert not res2.oversized_files


def test_uyap_yeniden_calistirmada_eski_numarali_fazla_dosyalar_temizlenir(tmp_path):
    """D10: başarılı yeniden çalıştırmada önceki turdan kalan numaralı fazla dosyalar silinir;
    numaralı olmayan kullanıcı dosyalarına dokunulmaz."""
    plan = plan_of(tmp_path, [(1, 2)])
    cfg = cfg_of(tmp_path, mb=3 * Path(plan.items[0].source_pdf).stat().st_size / MIB, files=5)
    sub = cfg.output_dir          # 12.11: paket çıktısı doğrudan çıktı klasöründe
    sub.mkdir(parents=True)
    eski = sub / "9_EK-99.pdf"
    with pymupdf.open() as d:                       # önceki turun EKLE işaretli paket dosyası
        d.new_page()
        d.set_metadata({"keywords": "EKLE-UYAP-EK"})
        d.save(eski)
    kullanici = sub / "eski_rapor.pdf"
    kullanici.write_bytes(b"kullanici")
    numarali_kullanici = sub / "7_EK-kendi_dosyam.pdf"   # ad kalıbına uyar ama EKLE işaretli DEĞİL
    numarali_kullanici.write_bytes(b"kullanici-numarali")
    notlar = sub / "notlar.txt"
    notlar.write_text("kullanıcı notu", encoding="utf-8")

    res = export(plan, cfg)

    assert not eski.exists(), "artık üretilmeyen numaralı eski çıktı silinmeli"
    assert kullanici.exists() and notlar.exists(), "kullanıcı dosyalarına dokunulmamalı"
    assert numarali_kullanici.read_bytes() == b"kullanici-numarali", "işaretsiz numaralı kullanıcı dosyası silinmez"
    assert res.packed_files and res.packed_files[0].path.exists()
    assert _gecici_kalinti(sub) == [], f"geçici/yedek kalıntısı kalmamalı: {_gecici_kalinti(sub)}"