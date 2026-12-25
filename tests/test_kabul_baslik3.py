"""Başlık 3 kabul testleri (SIRA3 34–39). K1 (5.1 + 5.5), K2 (5.2 + 5.3 + 5.4), K3 (3.6 + 3.7), K4 (6.1 iptal),
K5 (8.1 kaydet/yükle gidiş-dönüş) ve K6 (8.4 yapay öncülü: sahte istemci ⇄ elle düzeltme).

Yalnız `tmp_path` içinde kodla üretilen yapay dava kullanılır
(`tests/_session_yardim.py` → `scripts/sentetik/dilekce.py`).
Ollama/Tesseract gerekmez (`use_llm=False, ocr=False`); `src/` DEĞİŞMEZ.
"""

from __future__ import annotations

import hashlib
from pathlib import Path

import pymupdf
import pytest

from src.models.schemas import (
    ExportMode,
    ExternalDecision,
    ExternalDecisionKind,
    MatchStatus,
    PageVariant,
    SessionStage,
)
from src.session import CaseSession
from src.ui.controller import CancelToken, Cancelled
from tests._session_yardim import oturum_kur

# --------------------------------------------------------------------------- #
# Yardımcılar
# --------------------------------------------------------------------------- #


def _hazir_oturum(kok: Path):
    """Analiz + kararlar + indeks + eşleştirme bitmiş oturum (MATCHED, dışa aktarma öncesi)."""
    s = oturum_kur(kok)
    s.decide()
    s.index()
    s.match()
    assert s.stage == SessionStage.MATCHED
    return s


def _sha256(yol: Path) -> str:
    ozet = hashlib.sha256()
    with yol.open("rb") as f:
        for parca in iter(lambda: f.read(65536), b""):
            ozet.update(parca)
    return ozet.hexdigest()


def _klasor_ozetleri(klasor: Path) -> dict[str, str]:
    """Klasördeki her dosyanın yol → sha256 özeti."""
    return {p.relative_to(klasor).as_posix(): _sha256(p)
            for p in sorted(klasor.rglob("*")) if p.is_file()}


def _ek_numaralari(s) -> list[int]:
    return sorted({it.annex_number for it in s.engine.plan.items})


def _fihrist_baglantilari(doc: pymupdf.Document, sayfa: int) -> list[dict]:
    return [b for b in doc[sayfa].get_links() if b.get("kind") == pymupdf.LINK_GOTO]


# --------------------------------------------------------------------------- #
# K1 — 5.1 birleşik UYAP PDF'i + fihrist bağlantıları
# --------------------------------------------------------------------------- #


def test_adim_adim_akis_single_merged_birlesik_pdf(tmp_path: Path) -> None:
    """Session ile adım adım akış SINGLE_MERGED birleşik PDF üretir; fihrist bağlantıları vardır."""
    s = _hazir_oturum(tmp_path / "dava")
    sonuc = s.export(ExportMode.SINGLE_MERGED)

    assert s.stage == SessionStage.EXPORTED
    assert sonuc.merged_pdf is not None and sonuc.merged_pdf.is_file()
    assert sonuc.total_pages > 0
    ekler = _ek_numaralari(s)
    assert ekler, "yapay davada en az bir ek eşleşmeli"

    with pymupdf.open(sonuc.merged_pdf) as doc:
        # Fihrist ilk sayfada
        assert "EKLER FİHRİSTİ" in doc[0].get_text()
        # Yer imi ağacının kökünde fihrist var
        toc = doc.get_toc()
        assert toc and toc[0][1] == "Ekler Fihristi"
        # Fihrist satırı sayısı = ek sayısı, her satır bir ara kapak sayfasına gider
        baglantilar = _fihrist_baglantilari(doc, 0)
        assert len(baglantilar) == len(ekler)
        hedefler = [b["page"] for b in baglantilar]
        for n, hedef in zip(ekler, hedefler):
            metin = doc[hedef].get_text()
            assert f"EK-{n}" in metin
            assert "Bu ek" in metin          # ara kapak metni
            assert 0 < hedef < len(doc)


def test_fihrist_baglantilari_ara_kapakla_ayni_sayfaya_gider(tmp_path: Path) -> None:
    """Her fihrist bağlantısının hedefi, o ekin ARA KAPAK sayfasının kendisidir."""
    s = _hazir_oturum(tmp_path / "dava")
    sonuc = s.export(ExportMode.SINGLE_MERGED)
    assert sonuc.merged_pdf is not None and sonuc.merged_pdf.is_file()
    ekler = _ek_numaralari(s)

    with pymupdf.open(sonuc.merged_pdf) as doc:
        # Belgedeki tüm ara kapak sayfalarını metinden bul
        kapaklar: dict[int, int] = {}
        for i in range(len(doc)):
            metin = doc[i].get_text()
            if "Bu ek" not in metin or "belgeden oluşmaktadır" not in metin:
                continue
            for n in ekler:
                if f"EK-{n}" in metin:
                    kapaklar[n] = i

        assert sorted(kapaklar) == ekler, "her ekin tam bir ara kapağı olmalı"

        hedefler = [b["page"] for b in _fihrist_baglantilari(doc, 0)]
        assert hedefler == [kapaklar[n] for n in ekler]
        # Hedefler artan sırada ve benzersiz (ekler belge sırasıyla sunulur)
        assert hedefler == sorted(set(hedefler))
        # Fihrist bağlantısının hedefi, aynı ekin ilk içerik sayfasının BİR ÖNCEKİ sayfası
        for n in ekler:
            kapak = kapaklar[n]
            assert f"EK-{n}" in doc[kapak + 1].get_text()


# --------------------------------------------------------------------------- #
# K1 — 5.5 kaynak dosyalara dokunulmazlık
# --------------------------------------------------------------------------- #


def test_kaynak_dosyalar_ve_klasor_degismez(tmp_path: Path) -> None:
    """İşlem öncesi/sonrası dilekçe ve müvekkil klasöründeki dosyaların sha256'sı AYNI kalır."""
    s = _hazir_oturum(tmp_path / "dava")
    dilekce: Path = s.engine.petition
    klasor: Path = s.engine.client_folder

    once_dilekce = _sha256(dilekce)
    once_klasor = _klasor_ozetleri(klasor)
    assert once_klasor, "yapay klasör boş olmamalı"

    s.export(ExportMode.SINGLE_MERGED)

    assert _sha256(dilekce) == once_dilekce
    assert _klasor_ozetleri(klasor) == once_klasor
    assert set(_klasor_ozetleri(klasor)) == set(once_klasor)   # yeni dosya eklenmemiş


def test_cikti_ve_calisma_klasoru_kaynak_klasorun_disinda(tmp_path: Path) -> None:
    """Üretilen tüm dosyalar çıktı klasöründe kalır; müvekkil/dilekçe klasörüne yazılmaz."""
    s = _hazir_oturum(tmp_path / "dava")
    dilekce: Path = s.engine.petition
    klasor: Path = s.engine.client_folder
    cikti: Path = s.engine.output_dir

    once_dilekce_klasoru = {p.name for p in dilekce.parent.iterdir() if p.is_file()}
    once_klasor = {p.relative_to(klasor).as_posix() for p in klasor.rglob("*") if p.is_file()}

    sonuc = s.export(ExportMode.SINGLE_MERGED)

    # Çıktı ve çalışma klasörü ayrı; dilekçe/klasör ağacına dosya eklenmez
    assert cikti != klasor and cikti not in klasor.parents
    assert {p.name for p in dilekce.parent.iterdir() if p.is_file()} == once_dilekce_klasoru
    assert {p.relative_to(klasor).as_posix() for p in klasor.rglob("*") if p.is_file()} == once_klasor

    # Birleşik PDF ve çalışma kopyaları çıktı klasörünün altında
    assert sonuc.merged_pdf is not None
    assert cikti in sonuc.merged_pdf.parents
    assert s.engine.work_dir.is_dir()
    assert cikti in s.engine.work_dir.parents
    assert not list(klasor.rglob("*.gz"))


# --------------------------------------------------------------------------- #
# K2 — 5.2 ayrı dosya modu (SEPARATE_FOLDER)
# --------------------------------------------------------------------------- #


def test_ayri_klasor_modu_dosya_adlari_sirali(tmp_path: Path) -> None:
    """SEPARATE_FOLDER: ek başına bir PDF, adlar dosya gezgini sırasında artan, hepsi açılır."""
    s = _hazir_oturum(tmp_path / "dava")
    sonuc = s.export(ExportMode.SEPARATE_FOLDER)

    assert s.stage == SessionStage.EXPORTED
    assert sonuc.merged_pdf is None                      # bu modda birleşik PDF üretilmez
    ekler = _ek_numaralari(s)
    assert len(sonuc.separate_files) == len(ekler)       # her ek için tam bir dosya

    adlar = [p.name for p in sonuc.separate_files]
    assert adlar == sorted(adlar), f"dosya adları sıralı olmalı: {adlar}"
    assert len(set(adlar)) == len(adlar)                 # benzersiz
    for p in sonuc.separate_files:
        assert p.is_file()
        assert set(p.name) & set('<>:"/\\|?*') == set()  # yasak karakter yok
        assert len(p.name) <= 120

    # Her dosya kendi ekinin damgasını taşır ve geçerli bir PDF'tir
    for n, p in zip(ekler, sonuc.separate_files):
        with pymupdf.open(p) as doc:
            assert len(doc) > 0
            metin = "".join(doc[i].get_text() for i in range(len(doc)))
        assert f"EK-{n}" in metin


def test_ayri_klasor_modu_kaynak_dosyalara_dokunmaz(tmp_path: Path) -> None:
    """SEPARATE_FOLDER çıktısı çıktı klasöründe kalır; müvekkil klasörü değişmez."""
    s = _hazir_oturum(tmp_path / "dava")
    klasor: Path = s.engine.client_folder
    once = _klasor_ozetleri(klasor)

    sonuc = s.export(ExportMode.SEPARATE_FOLDER)

    assert _klasor_ozetleri(klasor) == once
    for p in sonuc.separate_files:
        assert s.engine.output_dir in p.parents


# --------------------------------------------------------------------------- #
# K2 — 5.3 UYAP paket modu (UYAP_PACKED)
# --------------------------------------------------------------------------- #


def test_uyap_paket_modu_en_fazla_5_dosya_10_mb(tmp_path: Path) -> None:
    """UYAP_PACKED: en fazla 5 dosya, her biri 10 MB'ın altında, sıra numaraları 1..n."""
    s = _hazir_oturum(tmp_path / "dava")
    sonuc = s.export(ExportMode.UYAP_PACKED)

    assert s.stage == SessionStage.EXPORTED
    assert sonuc.packed_files, "paket modunda en az bir dosya üretilmeli"
    assert len(sonuc.packed_files) <= 5
    assert [p.order for p in sonuc.packed_files] == list(range(1, len(sonuc.packed_files) + 1))

    sinir_bayt = 10 * 1024 * 1024
    for p in sonuc.packed_files:
        assert p.path.is_file()
        assert p.path.stat().st_size < sinir_bayt, f"{p.path.name} 10 MB sınırını aşıyor"
        assert p.size_mb < 10
        assert p.pages > 0
        assert p.contents, "her paket dosyası en az bir ek içermeli"
    assert sonuc.total_pages > 0
    # Hiçbir bölüm sınırı aşan dosya olarak işaretlenmemiş
    assert sonuc.oversized_files == []


def test_uyap_paket_modu_ek_kapsamasi_tam(tmp_path: Path) -> None:
    """Paketlenen içerikler dışa aktarılan tüm ekleri kapsar (ek kaybı yok)."""
    s = _hazir_oturum(tmp_path / "dava")
    sonuc = s.export(ExportMode.UYAP_PACKED)

    ekler = {str(n) for n in _ek_numaralari(s)}
    paketlenen: set[str] = set()
    for p in sonuc.packed_files:
        for metin in p.contents:
            for parca in metin.replace("(", " ").replace(")", " ").replace(",", " ").split():
                if parca.startswith("EK-"):
                    paketlenen.add(parca[3:])
    assert ekler <= paketlenen, f"paket dışında kalan ek var: {sorted(ekler - paketlenen)}"
    # Dosyalar çıktı klasörünün altında
    for p in sonuc.packed_files:
        assert s.engine.output_dir in p.path.parents


# --------------------------------------------------------------------------- #
# K2 — 5.4 delil tablosu bayrağı (docx çıktısı)
# --------------------------------------------------------------------------- #


def test_tablo_bayragi_docx_ciktisinda_tablo_uretir(tmp_path: Path) -> None:
    """add_table=True ile dışa aktarılan dilekçe docx'inde delil tablosu vardır."""
    import docx

    from src.parsers.docx_updater import TABLE_HEADERS, has_evidence_table

    s = oturum_kur(tmp_path / "dava")
    s.decide(add_table=True)
    s.index()
    s.match()
    sonuc = s.export(ExportMode.SINGLE_MERGED)

    guncel: Path = s.engine.current_petition
    assert guncel is not None and guncel.is_file()
    assert guncel.suffix.lower() == ".docx"
    assert has_evidence_table(guncel)

    belge = docx.Document(str(guncel))
    assert len(belge.tables) == 1                 # ikinci tablo eklenmez
    tablo = belge.tables[0]
    basliklar = [h.text.strip() for h in tablo.rows[0].cells]
    assert tuple(basliklar) == tuple(TABLE_HEADERS)
    assert basliklar[0].startswith("Ek No.")
    ekler = _ek_numaralari(s)
    assert len(tablo.rows) == len(ekler) + 1      # başlık + her ek bir satır

    # Tablo dilekçe PDF'inin içine de girmiş olmalı (dışa aktarma birleşik PDF üretti)
    assert sonuc.merged_pdf is not None and sonuc.merged_pdf.is_file()


def test_tablo_bayragi_yoksa_tablo_eklenmez(tmp_path: Path) -> None:
    """add_table=False iken dilekçe docx'i olduğu gibi kalır (tablo enjekte edilmez)."""
    from src.parsers.docx_updater import has_evidence_table

    s = oturum_kur(tmp_path / "dava")
    s.decide(add_table=False)
    s.index()
    s.match()
    s.export(ExportMode.SINGLE_MERGED)

    assert has_evidence_table(s.engine.petition) is False
    assert s.engine.current_petition == s.engine.base_petition
    assert not has_evidence_table(s.engine.current_petition)


# --------------------------------------------------------------------------- #
# K3 — 3.6 tam akış (use_llm=False) + 3.7 düzeltmeler sonrası ExportPlan
# --------------------------------------------------------------------------- #


def _ilk_eslesme(s):
    """Dilekçedeki bir eke bağlı, reddedilmemiş ilk eşleşme."""
    ekler = {a.annex_number for a in s.engine.analysis.annexes}
    m = next((x for x in s.engine.matching.matches
              if x.annex_number in ekler and x.status != MatchStatus.USER_REJECTED), None)
    assert m is not None, "yapay davada en az bir eşleşme olmalı"
    return m


def _plan(s):
    """Dışa aktarma sonrası `engine.plan` (ExportPlan)."""
    assert s.engine.plan is not None, "dışa aktarma sonrası plan dolu olmalı"
    return s.engine.plan


def _ek_ogeleri(s, ek_no: int) -> list:
    """Plandaki bir eke ait öğeler."""
    return [it for it in _plan(s).items if it.annex_number == ek_no]


def _beklenen_aralik(s, m) -> tuple[int, int]:
    """Eşleşmenin plana yazılması beklenen 0 tabanlı kapsayıcı aralığı (plan 0 tabanlıdır)."""
    a, b = s.engine.page_range(m)
    return a - 1, b - 1


def test_use_llm_false_tam_akis_hatasiz(tmp_path: Path) -> None:
    """3.6: use_llm=False/ocr=False ile analyze→decide→index→match→export hatasız biter."""
    s = oturum_kur(tmp_path / "dava")           # use_llm=False, ocr=False
    assert s.engine.use_llm is False and s.engine.ocr is False
    s.decide()
    s.index()
    s.match()
    sonuc = s.export(ExportMode.SINGLE_MERGED)

    assert s.stage == SessionStage.EXPORTED
    assert sonuc.merged_pdf is not None and sonuc.merged_pdf.is_file()
    assert s.engine.translations == {}          # çeviri yolu hiç çağrılmadı
    plan = _plan(s)
    assert plan.items, "plan boş olmamalı"
    ek_sirasi = [it.annex_number for it in plan.items]
    assert ek_sirasi == sorted(ek_sirasi), "plan ek numarası sırasıyla üretilmeli"
    ekler = {a.annex_number for a in s.engine.analysis.annexes}
    aktif = {x.annex_number for x in s.engine.matching.matches
             if x.status != MatchStatus.USER_REJECTED}
    assert set(ek_sirasi) == ekler & aktif
    for it in plan.items:
        assert it.source_pdf.is_file()
        assert 0 <= it.page_start <= it.page_end
        assert 1 <= it.doc_no <= it.docs_in_annex
        # yapay belgeler tek sayfa: tam belge aralığı 0–0
        assert (it.page_start, it.page_end) == (0, 0)


def test_replace_sonrasi_plan_yeni_belgeyi_tasir(tmp_path: Path) -> None:
    """3.7: replace sonrası plan aynı ekte YENİ belgeyi, doğru sayfa aralığıyla taşır."""
    s = _hazir_oturum(tmp_path / "dava")
    m = _ilk_eslesme(s)
    aday = next(d for d in s.engine.documents
                if d.id != m.document_id and not s.engine.is_container(d))
    yeni = s.replace(m.id, aday.id)
    s.export(ExportMode.SINGLE_MERGED)

    aktif = [x for x in s.engine.matching.matches
             if x.annex_number == m.annex_number and x.status != MatchStatus.USER_REJECTED]
    ogeler = _ek_ogeleri(s, m.annex_number)
    assert [it.match_id for it in ogeler] == [x.id for x in aktif]
    assert m.id not in {it.match_id for it in ogeler}, "eski belge planda kalmamalı"

    it = next(o for o in ogeler if o.match_id == yeni.id)
    assert it.source_pdf == Path(aday.path)      # PDF belgede kaynak dosya değişir
    assert it.annex_number == m.annex_number
    assert it.docs_in_annex == len(ogeler) and 1 <= it.doc_no <= it.docs_in_annex
    assert (it.page_start, it.page_end) == _beklenen_aralik(s, yeni)


def test_assign_sonrasi_plan_ayni_ekte_iki_belge(tmp_path: Path) -> None:
    """3.7: assign sonrası hedef ekte belge sayısı ve Belge No. sırası doğru."""
    s = _hazir_oturum(tmp_path / "dava")
    acikta = s.engine.matching.unmatched_documents
    assert acikta, "yapay davada açıkta kalan belge olmalı"
    u = acikta[0]
    hedef = _ilk_eslesme(s).annex_number
    onceki = len([x for x in s.engine.matching.matches
                  if x.annex_number == hedef and x.status != MatchStatus.USER_REJECTED])
    yeni = s.assign(hedef, u.document_id, u.segment_id)
    s.export(ExportMode.SINGLE_MERGED)

    ogeler = _ek_ogeleri(s, hedef)
    assert len(ogeler) == onceki + 1
    assert sorted(it.doc_no for it in ogeler) == list(range(1, len(ogeler) + 1))
    assert all(it.docs_in_annex == len(ogeler) for it in ogeler)

    it = next(o for o in ogeler if o.match_id == yeni.id)
    belge = s.engine.doc_by_id(u.document_id)
    assert it.source_pdf == Path(belge.path)
    assert (it.page_start, it.page_end) == _beklenen_aralik(s, yeni)
    # eşleşen belge açıkta kalanlar listesinden düşer
    assert not any(x.document_id == u.document_id and x.segment_id == u.segment_id
                   for x in s.engine.matching.unmatched_documents)


def test_unassign_sonrasi_plan_ekten_cikar(tmp_path: Path) -> None:
    """3.7: unassign sonrası eski eşleşme plana girmez; kalan eşleşmeler korunur."""
    s = _hazir_oturum(tmp_path / "dava")
    m = _ilk_eslesme(s)
    s.unassign(m.id)
    s.export(ExportMode.SINGLE_MERGED)

    plan = _plan(s)
    assert m.id not in {it.match_id for it in plan.items}
    aktif = [x for x in s.engine.matching.matches
             if x.annex_number == m.annex_number and x.status != MatchStatus.USER_REJECTED]
    ogeler = _ek_ogeleri(s, m.annex_number)
    assert {it.match_id for it in ogeler} == {x.id for x in aktif}
    assert len(ogeler) == len(aktif)
    # reddedilen belge çekmeceye döner
    assert any(u.document_id == m.document_id for u in s.engine.matching.unmatched_documents)


def test_add_annex_sonrasi_plan_yeni_eki_icerir(tmp_path: Path) -> None:
    """3.7: add_annex ile eklenen yeni ek planda Belge No. 1 olarak görünür."""
    s = _hazir_oturum(tmp_path / "dava")
    acikta = s.engine.matching.unmatched_documents
    assert acikta, "yapay davada açıkta kalan belge olmalı"
    u = acikta[0]
    annex = s.add_annex(u.document_id, u.segment_id, title="Yeni Ek", subject="Fatura")
    s.export(ExportMode.SINGLE_MERGED)

    ogeler = _ek_ogeleri(s, annex.annex_number)
    assert len(ogeler) == 1, "yeni ekte tek belge olmalı"
    it = ogeler[0]
    assert it.annex_title == "Yeni Ek"
    assert it.doc_no == 1 and it.docs_in_annex == 1
    assert it.source_pdf == Path(s.engine.doc_by_id(u.document_id).path)
    assert (it.page_start, it.page_end) == (0, 0)
    # plan ek numarasına göre sıralı üretilir
    ek_sirasi = [o.annex_number for o in _plan(s).items]
    assert ek_sirasi == sorted(ek_sirasi)
    assert annex.annex_number == max(ek_sirasi)


def test_set_translate_plan_yapisini_bozmaz(tmp_path: Path) -> None:
    """3.7: set_translate yalnız işareti değiştirir; çeviri çıktısı yoksa plan tek blok kalır."""
    s = _hazir_oturum(tmp_path / "dava")
    m = _ilk_eslesme(s)
    s.set_translate(m.id, True)
    assert s.engine.match_by_id(m.id).translate is True
    s.export(ExportMode.SINGLE_MERGED)

    ogeler = [it for it in _plan(s).items if it.match_id == m.id]
    assert len(ogeler) == 1
    assert ogeler[0].variant == PageVariant.SINGLE
    assert (ogeler[0].page_start, ogeler[0].page_end) == _beklenen_aralik(s, m)

    onceki_kimlikler = [it.match_id for it in _plan(s).items]
    s.set_translate(m.id, False)
    assert s.engine.match_by_id(m.id).translate is False
    # plan yalnız dışa aktarmada yeniden üretilir: işaret değişikliği planı bozmaz
    assert [it.match_id for it in _plan(s).items] == onceki_kimlikler


# --------------------------------------------------------------------------- #
# K4 — 6.1 iptal (CancelToken): her adımda iptal, yarım çıktı kalmaz, aşama ilerlemez
# --------------------------------------------------------------------------- #


def _pdf_dosyalari(klasor: Path | None) -> list[str]:
    """Çıktı klasöründeki tüm PDF adları (birleşik PDF + ayrı EK-*.pdf fark etmez)."""
    if klasor is None or not Path(klasor).is_dir():
        return []
    return sorted(p.relative_to(klasor).as_posix() for p in Path(klasor).rglob("*.pdf"))


def _iptalci(token: CancelToken, adim: str | None = None):
    """İlk ilerleme çağrısında token'ı iptal eder (arayüzdeki 'İptal' düğmesi gibi)."""

    def cb(step: str, _msg: str = "") -> None:
        if adim is None or step == adim:
            token.cancel()

    return cb


def test_analyze_onceden_iptal(tmp_path: Path) -> None:
    """6.1: önceden iptal edilmiş token → Cancelled; aşama OPENED'da kalır, çıktı üretilmez."""
    s = oturum_kur(tmp_path / "dava", analiz=False)
    token = CancelToken()
    token.cancel()

    with pytest.raises(Cancelled):
        s.analyze(cancel=token)

    assert s.stage == SessionStage.OPENED
    assert _pdf_dosyalari(s.engine.output_dir) == []


def test_index_onceden_iptal(tmp_path: Path) -> None:
    """6.1: indeksleme öncesi iptal → Cancelled; aşama DECIDED'da kalır, PDF üretilmez."""
    s = oturum_kur(tmp_path / "dava")
    s.decide()
    token = CancelToken()
    token.cancel()

    with pytest.raises(Cancelled):
        s.index(cancel=token)

    assert s.stage == SessionStage.DECIDED
    assert _pdf_dosyalari(s.engine.output_dir) == []


def test_match_onceden_iptal(tmp_path: Path) -> None:
    """6.1: eşleştirme öncesi iptal → Cancelled; aşama INDEXED'da kalır."""
    s = oturum_kur(tmp_path / "dava")
    s.decide()
    s.index()
    token = CancelToken()
    token.cancel()

    with pytest.raises(Cancelled):
        s.match(cancel=token)

    assert s.stage == SessionStage.INDEXED
    assert _pdf_dosyalari(s.engine.output_dir) == []


def test_translate_onceden_iptal(tmp_path: Path) -> None:
    """6.1: çeviri öncesi iptal → Cancelled; aşama MATCHED'da kalır, çıktı üretilmez."""
    s = _hazir_oturum(tmp_path / "dava")
    token = CancelToken()
    token.cancel()

    with pytest.raises(Cancelled):
        s.translate(cancel=token)

    assert s.stage == SessionStage.MATCHED
    assert _pdf_dosyalari(s.engine.output_dir) == []


def test_export_onceden_iptal(tmp_path: Path) -> None:
    """6.1: dışa aktarma öncesi iptal → Cancelled; yarım birleşik PDF/EK-*.pdf kalmaz."""
    s = _hazir_oturum(tmp_path / "dava")
    token = CancelToken()
    token.cancel()

    with pytest.raises(Cancelled):
        s.export(ExportMode.SINGLE_MERGED, cancel=token)

    assert s.stage == SessionStage.MATCHED
    assert _pdf_dosyalari(s.engine.output_dir) == []
    assert getattr(s.engine, "export_result", None) is None


def test_index_ilerleme_geri_cagrisinda_iptal(tmp_path: Path) -> None:
    """6.1: ilerleme geri çağrısında iptal → Cancelled; aşama DECIDED'da kalır."""
    s = oturum_kur(tmp_path / "dava")
    s.decide()
    token = CancelToken()

    with pytest.raises(Cancelled):
        s.index(progress=_iptalci(token, "index"), cancel=token)

    assert s.stage == SessionStage.DECIDED
    assert _pdf_dosyalari(s.engine.output_dir) == []


def test_iptal_sonrasi_yeniden_calistirilabilir(tmp_path: Path) -> None:
    """6.1: iptal edilen adım, token sıfırlanınca aynı oturumda yeniden çalıştırılabilir."""
    s = oturum_kur(tmp_path / "dava")
    s.decide()
    token = CancelToken()
    token.cancel()
    with pytest.raises(Cancelled):
        s.index(cancel=token)
    assert s.stage == SessionStage.DECIDED

    token.reset()
    belgeler = s.index(cancel=token)
    assert s.stage == SessionStage.INDEXED
    assert belgeler and all(b.id for b in belgeler)


def test_export_ilerleme_geri_cagrisinda_iptal(tmp_path: Path) -> None:
    """6.1: dışa aktarma sırasında ilerleme geri çağrısında iptal → Cancelled, yarım çıktı yok.

    KARAR K4 uygulandı: dışa aktarma artık blok/dosya başına iptal denetliyor ve yarım
    yazılmış çıktıları siliyor.
    """
    s = _hazir_oturum(tmp_path / "dava")
    token = CancelToken()

    with pytest.raises(Cancelled):
        s.export(ExportMode.SINGLE_MERGED, progress=_iptalci(token), cancel=token)

    assert s.stage == SessionStage.MATCHED
    assert _pdf_dosyalari(s.engine.output_dir) == []


def test_export_iptalinde_yarim_yazilmis_dosyalar_silinir(tmp_path: Path, monkeypatch) -> None:
    """KARAR K4: ilk dosya yazıldıktan sonra iptal → yarım çıktılar ve .tmp kalıntısı kalmaz."""
    from src.pdf_engine import uyap_exporter as ux

    s = _hazir_oturum(tmp_path / "dava")
    token = CancelToken()
    gercek_save = ux._save

    def iptal_eden_save(doc, path, cfg, warnings, *args, **kwargs):
        sonuc = gercek_save(doc, path, cfg, warnings, *args, **kwargs)
        token.cancel()            # ilk dosya diske yazıldıktan sonra "İptal"e basılmış gibi
        return sonuc

    monkeypatch.setattr(ux, "_save", iptal_eden_save)
    with pytest.raises(Cancelled):
        s.export(ExportMode.SEPARATE_FOLDER, cancel=token)

    assert s.stage == SessionStage.MATCHED
    assert _pdf_dosyalari(s.engine.output_dir) == [], "yarım ayrı PDF kalmamalı"
    kalinti = [p.name for p in s.engine.output_dir.rglob("*") if ".tmp" in p.name]
    assert kalinti == [], f"geçici dosya kalmamalı: {kalinti}"


# --- D2 / KUSUR-2: UYAP_PACKED modunda iptal ---------------------------------


def test_uyap_paket_modu_onceden_iptal(tmp_path: Path) -> None:
    """D2 / KUSUR-2: UYAP_PACKED modunda önceden iptal → Cancelled; hiç çıktı, hiç .tmp kalmaz."""
    s = _hazir_oturum(tmp_path / "dava")
    token = CancelToken()
    token.cancel()

    with pytest.raises(Cancelled):
        s.export(ExportMode.UYAP_PACKED, cancel=token)

    assert s.stage == SessionStage.MATCHED
    assert _pdf_dosyalari(s.engine.output_dir) == []
    assert getattr(s.engine, "export_result", None) is None


def test_uyap_paket_iptalinde_yarim_dosyalar_silinir(tmp_path: Path, monkeypatch) -> None:
    """D2 / KUSUR-2: ilk paket dosyası yazıldıktan sonra iptal → yarım çıktı ve .tmp kalmaz."""
    from src.pdf_engine import uyap_packer as up

    s = _hazir_oturum(tmp_path / "dava")
    token = CancelToken()
    gercek_yaz = up._atomik_yaz

    def yaz_ve_iptal(path, veri, gecici):
        gercek_yaz(path, veri, gecici)
        token.cancel()            # ilk dosya diske yazıldıktan sonra "İptal"e basılmış gibi

    monkeypatch.setattr(up, "_atomik_yaz", yaz_ve_iptal)
    with pytest.raises(Cancelled):
        s.export(ExportMode.UYAP_PACKED, cancel=token)

    assert s.stage == SessionStage.MATCHED
    assert _pdf_dosyalari(s.engine.output_dir) == [], "yarım paket dosyası kalmamalı"
    kalinti = [p.name for p in s.engine.output_dir.rglob("*") if ".tmp" in p.name]
    assert kalinti == [], f"geçici dosya kalmamalı: {kalinti}"


def test_uyap_paket_paketleme_sirasinda_iptal(tmp_path: Path, monkeypatch) -> None:
    """D2 / KUSUR-2: dosyalar oluşturulurken (yazmadan önce) iptal → Cancelled, çıktı yok."""
    from src.pdf_engine import uyap_packer as up

    s = _hazir_oturum(tmp_path / "dava")
    token = CancelToken()
    gercek_build = up._build_file

    def build_ve_iptal(units):
        doc, veri = gercek_build(units)
        token.cancel()            # paket ölçüm/sıkıştırma turunda iptal
        return doc, veri

    monkeypatch.setattr(up, "_build_file", build_ve_iptal)
    with pytest.raises(Cancelled):
        s.export(ExportMode.UYAP_PACKED, cancel=token)

    assert s.stage == SessionStage.MATCHED
    assert _pdf_dosyalari(s.engine.output_dir) == []
    kalinti = [p.name for p in s.engine.output_dir.rglob("*") if ".tmp" in p.name]
    assert kalinti == [], f"geçici dosya kalmamalı: {kalinti}"


# --- D3 / KUSUR-3: iptalde kullanıcı dosyaları ve önceki geçerli çıktılar korunur ---


def test_iptal_kullanici_dosyasini_ve_onceki_ciktiyi_silmez(tmp_path: Path, monkeypatch) -> None:
    """D3 / KUSUR-3: iptal yalnız bu çalıştırmanın geçici yollarını siler.

    Klasörde kullanıcıya ait `notlarim.tmpl` ve önceki turdan geçerli `EK-*.pdf` çıktıları
    varken iptal edilirse ikisi de yerinde kalır; üzerine yazılmış dosya yedeğinden geri gelir.
    """
    from src.pdf_engine import uyap_exporter as ux

    onceki = _hazir_oturum(tmp_path / "dava")
    onceki.export(ExportMode.SEPARATE_FOLDER)          # önceki geçerli çıktılar
    out = Path(onceki.engine.output_dir)
    onceki_ozetler = _klasor_ozetleri(out)
    assert onceki_ozetler, "önceki çıktı üretilmeli"
    notlar = out / "notlarim.tmpl"
    notlar.write_text("kullanıcı notu: silinmemeli", encoding="utf-8")

    s = _hazir_oturum(tmp_path / "dava")               # aynı klasör, aynı çıktı dizini
    token = CancelToken()
    gercek_save = ux._save
    yazilan: list[Path] = []

    def iptal_eden_save(doc, path, cfg, warnings, *args, **kwargs):
        sonuc = gercek_save(doc, path, cfg, warnings, *args, **kwargs)
        yazilan.append(Path(path))
        token.cancel()            # ilk dosya yazıldıktan sonra "İptal"e basılmış gibi
        return sonuc

    monkeypatch.setattr(ux, "_save", iptal_eden_save)
    with pytest.raises(Cancelled):
        s.export(ExportMode.SEPARATE_FOLDER, cancel=token)

    assert yazilan, "en az bir dosya yazılmış olmalı (senaryo kurulumu)"
    assert notlar.is_file(), "kullanıcı dosyası (.tmpl) iptalde silinmemeli"
    assert notlar.read_text(encoding="utf-8") == "kullanıcı notu: silinmemeli"
    simdiki = _klasor_ozetleri(out)
    for ad, ozet in onceki_ozetler.items():
        assert simdiki.get(ad) == ozet, f"önceki geçerli çıktı korunmadı: {ad}"
    kalinti = [p.name for p in out.rglob("*") if p.name.endswith((".tmp", ".tmp2", ".tmp.eski"))]
    assert kalinti == [], f"geçici dosya kalmamalı: {kalinti}"


def test_basarili_export_gecici_ve_yedek_birakmaz(tmp_path: Path) -> None:
    """D3: atomik yazım sonrası başarılı akışta `.tmp` / yedek kalıntısı kalmaz."""
    s = _hazir_oturum(tmp_path / "dava")
    out = Path(s.engine.output_dir)
    # üzerine yazma senaryosu: aynı klasöre ikinci kez aktar
    s.export(ExportMode.SEPARATE_FOLDER)
    assert _pdf_dosyalari(out), "ilk aktarma çıktı üretmeli"
    s.export(ExportMode.SEPARATE_FOLDER)
    assert _pdf_dosyalari(out), "ikinci aktarma da çıktı üretmeli"
    kalinti = [p.name for p in out.rglob("*") if p.name.endswith((".tmp", ".tmp2", ".tmp.eski"))]
    assert kalinti == [], f"geçici yedek kalıntısı kalmamalı: {kalinti}"


# --------------------------------------------------------------------------- #
# K5 — 8.1 kaydet/yükle gidiş-dönüş (ExportPlan öğe öğe aynı)
# --------------------------------------------------------------------------- #


def _duzeltilmis_oturum(kok: Path):
    """MATCHED oturum + replace + add_annex + set_translate (kaydetmeden önceki düzeltmeler)."""
    s = _hazir_oturum(kok)
    m = _ilk_eslesme(s)
    aday = next(d for d in s.engine.documents
                if d.id != m.document_id and not s.engine.is_container(d))
    s.replace(m.id, aday.id)

    acikta = list(s.engine.matching.unmatched_documents)
    assert acikta, "yapay davada en az bir açıkta belge olmalı"
    s.add_annex(acikta[0].document_id, acikta[0].segment_id,
                title="Yeni Ek", subject="Sonradan eklenen delil")

    hedef = next((x for x in s.engine.matching.matches
                  if x.status != MatchStatus.USER_REJECTED and not x.translate), None)
    assert hedef is not None
    s.set_translate(hedef.id, True)
    assert s.stage == SessionStage.MATCHED
    return s


def _plan_ozeti(s) -> list[tuple]:
    """ExportPlan'ı öğe öğe karşılaştırılabilir demetlere indirger."""
    return [(it.annex_number, it.doc_no, it.docs_in_annex, it.variant,
             it.page_start, it.page_end, it.stamp_text)
            for it in _plan(s).items]


def _eslesme_ozeti(s) -> dict[str, tuple]:
    """match_id → (ek no, belge no, parça, durum, çeviri, sıra)."""
    return {m.id: (m.annex_number, m.document_id, m.segment_id, m.status,
                   m.translate, m.order_in_annex)
            for m in s.engine.matching.matches}


def test_kaydet_yukle_export_plani_ogeden_ogeye_ayni(tmp_path: Path) -> None:
    """8.1: kaydedilmiş oturumdan dışa aktarma, kaydetmeden yapılanla aynı planı üretir."""
    s = _duzeltilmis_oturum(tmp_path / "dava")
    yol = s.save(tmp_path / "calisma" / "oturum.json")
    assert yol.is_file()

    yuklenen, uyarilar = CaseSession.load(yol)
    assert uyarilar == [], f"beklenmeyen uyarı: {uyarilar}"

    sonuc_kayitsiz = s.export(ExportMode.SINGLE_MERGED)
    sonuc_kayitli = yuklenen.export(ExportMode.SINGLE_MERGED)

    kayitsiz = _plan_ozeti(s)
    kayitli = _plan_ozeti(yuklenen)
    assert kayitsiz, "plan boş olmamalı"
    assert kayitli == kayitsiz
    # Yükleme sonrası ek numarası aralığı ve birleşik PDF de aynı olmalı.
    assert _ek_numaralari(yuklenen) == _ek_numaralari(s)
    assert sonuc_kayitli.merged_pdf is not None and sonuc_kayitli.merged_pdf.is_file()
    assert sonuc_kayitsiz.merged_pdf == sonuc_kayitli.merged_pdf


def test_yukleme_sonrasi_duzeltmeler_ve_asama_korunur(tmp_path: Path) -> None:
    """8.1: replace/add_annex/set_translate sonuçları yüklemeden sonra birebir aynı."""
    s = _duzeltilmis_oturum(tmp_path / "dava")
    onceki_eslesmeler = _eslesme_ozeti(s)
    onceki_ekler = sorted({a.annex_number for a in s.engine.analysis.annexes})
    onceki_belgeler = sorted(d.id for d in s.engine.documents)
    yol = s.save(tmp_path / "oturum.json")

    yuklenen = CaseSession.load(yol)[0]

    assert yuklenen.stage == SessionStage.MATCHED
    assert _eslesme_ozeti(yuklenen) == onceki_eslesmeler
    assert sorted({a.annex_number for a in yuklenen.engine.analysis.annexes}) == onceki_ekler
    assert sorted(d.id for d in yuklenen.engine.documents) == onceki_belgeler
    assert yuklenen.engine.added_annex_numbers == s.engine.added_annex_numbers
    assert any(m.translate for m in yuklenen.engine.matching.matches), "çeviri işareti korunmalı"


def test_masaustu_otomatik_kayit_case_session_load_ile_acilir(tmp_path: Path) -> None:
    """8.1: masaüstü otomatik kaydı (`_calisma/ekle_oturum.json`) CaseSession.load ile açılır."""
    s = _duzeltilmis_oturum(tmp_path / "dava")
    yol = s.save()                       # varsayılan konum: engine.work_dir / "ekle_oturum.json"
    beklenen = s.engine.work_dir / "ekle_oturum.json"
    assert yol == beklenen
    assert beklenen.is_file()
    assert not beklenen.with_name(beklenen.name + ".tmp").exists(), ".tmp dosyası kalmamalı"

    yuklenen, uyarilar = CaseSession.load(beklenen)
    assert uyarilar == []
    assert yuklenen.stage == s.stage
    assert _eslesme_ozeti(yuklenen) == _eslesme_ozeti(s)
    assert yuklenen.engine.petition == s.engine.petition
    assert yuklenen.engine.client_folder == s.engine.client_folder

    sonuc = yuklenen.export(ExportMode.SINGLE_MERGED)
    assert sonuc.merged_pdf is not None and sonuc.merged_pdf.is_file()


# --------------------------------------------------------------------------- #
# K6 — 8.4 yapay öncülü: sahte istemci (apply_external_decisions) ⇄ elle düzeltme
# --------------------------------------------------------------------------- #


def _duzeltme_plani(s) -> list[dict]:
    """Yapay davada uygulanacak düzeltmeleri (sıra korunarak) seçer.

    Her oturum için ayrı çağrılır: iki oturum da aynı yapay davadan kurulduğu için
    (eşleştirme deterministik, LLM yok) aynı ek numaraları ve aynı belge sırası çıkar.
    Elle (session yöntemleri) ve sahte istemci (`ExternalDecision`) yolları bu listeyi
    aynı sırayla uygular.
    """
    e = s.engine
    eslesmeler = sorted((m for m in e.matching.matches if m.status != MatchStatus.USER_REJECTED),
                        key=lambda m: (m.annex_number, m.order_in_annex))
    assert len(eslesmeler) >= 3, "yapay davada en az üç eşleşme olmalı"
    acikta = list(e.matching.unmatched_documents)
    assert acikta, "yapay davada en az bir açıkta belge olmalı"
    ceviri, kaldirilacak, degisecek = eslesmeler[0], eslesmeler[-1], eslesmeler[-2]
    return [
        {"tur": ExternalDecisionKind.ASSIGN, "annex_number": ceviri.annex_number,
         "document_id": acikta[0].document_id, "segment_id": acikta[0].segment_id},
        {"tur": ExternalDecisionKind.UNASSIGN, "match_id": kaldirilacak.id},
        {"tur": ExternalDecisionKind.REPLACE, "match_id": degisecek.id,
         "document_id": kaldirilacak.document_id, "segment_id": kaldirilacak.segment_id},
        # Eşleşme gerçek parça kimliği taşır; yerine seçimden sonra dosya tamamen
        # çekmeceye döndüğü için çekmece satırı segment_id=None ile temsil edilir.
        {"tur": ExternalDecisionKind.ADD_ANNEX, "document_id": degisecek.document_id,
         "segment_id": None, "title": "Dış Karar Eki",
         "subject": "Sahte istemciden gelen düzeltme"},
        {"tur": ExternalDecisionKind.SET_TRANSLATE, "match_id": ceviri.id, "value": True},
    ]


def _elle_uygula(s, adimlar: list[dict]) -> None:
    """Düzeltme planını session yöntemleriyle sırayla uygular (masaüstü yolu)."""
    for adim in adimlar:
        tur = adim["tur"]
        if tur is ExternalDecisionKind.ASSIGN:
            s.assign(adim["annex_number"], adim["document_id"], adim["segment_id"])
        elif tur is ExternalDecisionKind.UNASSIGN:
            s.unassign(adim["match_id"])
        elif tur is ExternalDecisionKind.REPLACE:
            s.replace(adim["match_id"], adim["document_id"], adim["segment_id"])
        elif tur is ExternalDecisionKind.ADD_ANNEX:
            s.add_annex(adim["document_id"], adim["segment_id"],
                        title=adim["title"], subject=adim["subject"])
        elif tur is ExternalDecisionKind.SET_TRANSLATE:
            s.set_translate(adim["match_id"], adim["value"])
        else:  # pragma: no cover — yapay planda başka tür yok
            raise AssertionError(f"beklenmeyen adım: {tur}")


def _dis_kararlar(adimlar: list[dict]) -> list[ExternalDecision]:
    """Aynı planı sahte istemcinin gönderdiği dış kararlara çevirir."""
    kararlar = []
    for adim in adimlar:
        alanlar = dict(adim)
        tur = alanlar.pop("tur")
        kararlar.append(ExternalDecision(kind=tur, rationale="Sahte istemci kararı",
                                         confidence=91.0, source="mcp-test", **alanlar))
    return kararlar


def _plan_ozeti_baslikli(s) -> list[tuple]:
    """ExportPlan'ı ek başlığı dahil, dosya yolu/kimlik dışında karşılaştırılabilir hale getirir."""
    return [(it.annex_number, it.annex_title, it.doc_no, it.docs_in_annex, it.variant,
             it.page_start, it.page_end, it.stamp_text) for it in _plan(s).items]


def _durum_ozeti(s) -> dict:
    """Oturumun gözlemlenebilir durumu (geri alma testleri için)."""
    e = s.engine
    return {
        "asama": s.stage,
        "eslesmeler": _eslesme_ozeti(s),
        "acikta": sorted((u.document_id, u.segment_id) for u in e.matching.unmatched_documents),
        "ekler": sorted({a.annex_number for a in e.analysis.annexes}),
        "belgeler": sorted(d.id for d in e.documents),
        "kararlar": [k.kind for k in s.decision_log],
    }


def _ek_belge_ozeti(s) -> list[tuple]:
    """Eşleşmeleri kimlik dışında (ek no, belge no, çeviri, sıra) özetler."""
    return sorted((m.annex_number, s.engine.doc_no(m), m.translate, m.order_in_annex)
                  for m in s.engine.matching.matches
                  if m.status != MatchStatus.USER_REJECTED)


def test_dis_kararlar_elle_duzeltmelerle_ayni_plani_uretir(tmp_path: Path) -> None:
    """8.4: aynı yapay davada elle verilen düzeltmeler ile sahte istemci kararları aynı ExportPlan'ı üretir."""
    elle = _hazir_oturum(tmp_path / "elle")
    dis = _hazir_oturum(tmp_path / "dis")

    elle_adimlar = _duzeltme_plani(elle)
    _elle_uygula(elle, elle_adimlar)

    kararlar = _dis_kararlar(_duzeltme_plani(dis))
    sonuclar = dis.apply_external_decisions(kararlar)
    assert [x.ok for x in sonuclar] == [True] * len(kararlar)
    assert [x.kind for x in sonuclar] == [k.kind for k in kararlar]
    assert [x.index for x in sonuclar] == list(range(len(kararlar)))

    # Denetim izi yalnız sahte istemci oturumunda dolar.
    assert [k.kind for k in dis.decision_log] == [k.kind for k in kararlar]
    assert elle.decision_log == []

    elle.export(ExportMode.SINGLE_MERGED)
    dis.export(ExportMode.SINGLE_MERGED)

    assert _plan_ozeti_baslikli(dis) == _plan_ozeti_baslikli(elle)
    assert _ek_numaralari(dis) == _ek_numaralari(elle)
    assert 4 in _ek_numaralari(dis), "add_annex yeni ek üretmeli"
    # Ek/belge düzeni (kimlik dışında) aynı; yalnız durum/gerekçe farklı.
    assert _ek_belge_ozeti(dis) == _ek_belge_ozeti(elle)

    # assign ve replace sonucu dış kararın güven/gerekçe/kaynağını taşır.
    for sonuc in (sonuclar[0], sonuclar[2]):
        m = dis.engine.match_by_id(sonuc.match_id)
        assert m.status == MatchStatus.AUTO
        assert m.confidence == 91.0 and m.rationale == "Sahte istemci kararı"
        assert [(e.field, e.value) for e in m.evidence] == [("dış karar", "yapay zekâ (dış): mcp-test")]


def test_duzeltmeler_plani_gercekten_degistirir(tmp_path: Path) -> None:
    """8.4 öncülünün anlamlı olması için: düzeltmeler plânı gerçekten değiştirir."""
    temel = _hazir_oturum(tmp_path / "temel")
    temel.export(ExportMode.SINGLE_MERGED)
    temel_ozet = _plan_ozeti_baslikli(temel)

    dis = _hazir_oturum(tmp_path / "dis")
    assert dis.apply_external_decisions(_dis_kararlar(_duzeltme_plani(dis)))[-1].ok is True
    dis.export(ExportMode.SINGLE_MERGED)

    assert _plan_ozeti_baslikli(dis) != temel_ozet
    assert _ek_numaralari(dis) != _ek_numaralari(temel)
    assert any(it.annex_title == "Dış Karar Eki" for it in _plan(dis).items)


def test_dis_kararlar_dry_run_durumu_degistirmez(tmp_path: Path) -> None:
    """8.4: `dry_run` kararlar denenir ama asıl durum ve denetim izi değişmez."""
    s = _hazir_oturum(tmp_path)
    onceki = s.to_state().model_dump_json()
    kararlar = _dis_kararlar(_duzeltme_plani(s))

    sonuclar = s.apply_external_decisions(kararlar, dry_run=True)
    assert [x.ok for x in sonuclar] == [True] * len(kararlar)
    assert s.to_state().model_dump_json() == onceki
    assert s.decision_log == []
    assert s.stage == SessionStage.MATCHED

    # Hatalı karar da kopya oturumda kalır: asıl durum yine değişmez.
    hatali = [ExternalDecision(kind=ExternalDecisionKind.SET_TRANSLATE, match_id="olmayan-kimlik",
                               value=True, rationale="Sahte istemci kararı")]
    sonuc = s.apply_external_decisions(hatali, dry_run=True)
    assert [x.ok for x in sonuc] == [False]
    assert "bulunamadı" in sonuc[0].message
    assert s.to_state().model_dump_json() == onceki


def test_hatali_dis_karar_tum_toplu_karari_geri_alir(tmp_path: Path) -> None:
    """8.4: kararlardan biri hata verirse oturum kararlar öncesine döner, hepsi ok=False."""
    s = _hazir_oturum(tmp_path)
    onceki = _durum_ozeti(s)

    kararlar = _dis_kararlar(_duzeltme_plani(s))
    kararlar.append(ExternalDecision(kind=ExternalDecisionKind.UNASSIGN,
                                     match_id="olmayan-kimlik", rationale="Sahte istemci kararı"))
    sonuclar = s.apply_external_decisions(kararlar)

    assert [x.ok for x in sonuclar] == [False] * len(kararlar)
    assert "bulunamadı" in sonuclar[-1].message          # hatalı kararın gerçek nedeni
    assert all(x.message == "Toplu karar geri alındı." for x in sonuclar[:-1])
    assert _durum_ozeti(s) == onceki
    assert s.decision_log == []

    # Geri alımdan sonra oturum bozulmamış olmalı: geçerli kararlar yeniden uygulanabilir.
    tekrar = s.apply_external_decisions(_dis_kararlar(_duzeltme_plani(s)))
    assert [x.ok for x in tekrar] == [True] * len(tekrar)
    s.export(ExportMode.SINGLE_MERGED)
    assert _plan(s).items, "geri alım sonrası dışa aktarma planı boş olmamalı"
