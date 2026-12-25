"""K26: göreli tarih 'ertesi ay/yıl/hafta' +1 gün sayılmaz; antet farkı olan artık parça devam sayılmaz."""

from src.parsers import petition_analyzer as pa


def test_ertesi_yalniz_gun_gece_sabah_aksam():
    rx = pa._REL_NEXT_RX
    for ok in ("Ertesi gün (EK-2)", "ertesi günü", "ertesi sabah", "sonraki gün", "izleyen günde"):
        assert rx.search(pa._fold(ok)), ok
    for kotu in ("ertesi ay ihtarname", "Ertesi yıl", "ertesi hafta"):
        assert not rx.search(pa._fold(kotu)), kotu


# ---- K26 ORTA-3: LLM hakemi zayıf kural kanıtıyla belgeyi bölemez --------------------------------------------------
import pytest  # noqa: E402

from src.ai_local import document_splitter as ds  # noqa: E402
from src.ai_local import ollama_client  # noqa: E402
from src.models.schemas import ClientDocument, FileType, PageText  # noqa: E402
from pathlib import Path  # noqa: E402


def _doc(texts):
    return ClientDocument(path=Path("x.pdf"), original_name="x.pdf", file_type=FileType.PDF, sha256="0", size_bytes=1,
                          page_count=len(texts), pages=[PageText(page_index=i, text=t) for i, t in enumerate(texts)])


@pytest.fixture
def llm_hep_yeni(monkeypatch):
    """Önyargılı küçük model: her sınır için %95 güvenle 'yeni belge' der."""
    cagri = []
    monkeypatch.setattr(ollama_client, "is_available", lambda timeout=2.0: True)
    monkeypatch.setattr(ollama_client, "active_verify_model", lambda: ollama_client.VERIFY_MODEL)
    monkeypatch.setattr(ollama_client, "embed", lambda *a, **k: (_ for _ in ()).throw(
        ollama_client.OllamaUnavailableError("yok")))

    def gj(*a, **k):
        cagri.append(1)
        return {"new_document": True, "confidence": 95}

    monkeypatch.setattr(ollama_client, "generate_json", gj)
    return cagri


def test_llm_yalniz_buyuk_harfli_ara_baslikta_bolemez(llm_hep_yeni):
    # Yalnız "büyük harfli başlık" (15 puan): ara başlık, yeni belge değil; model 'yeni' dese de bölünmez, model çağrılmaz
    d = _doc(["Metin A\nilk sayfa", "DEĞERLENDİRME\nikinci sayfa metni"])
    assert len(ds.auto_split_compound_pdf(d, use_llm=True)) == 1
    assert llm_hep_yeni == []


def test_llm_guclu_kanitli_belirsiz_sinirda_hala_hakem(llm_hep_yeni):
    # Başlıkta belge türü (45 puan, belirsiz bandın üst yarısı): hakem çağrılır ve 'yeni' derse bölünür
    d = _doc(["Metin A\nilk sayfa", "FATURA\nikinci sayfa"])
    assert len(ds.auto_split_compound_pdf(d, use_llm=True)) == 2
    assert llm_hep_yeni
