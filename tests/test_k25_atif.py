"""K25: e-postada ATIF olarak geçen esas no, mahkeme dosyası ekini tek başına kazandırmaz.
Yapay kurgu (gerçek içerik yok)."""
from __future__ import annotations

from email.message import EmailMessage
from pathlib import Path

import pytest

from src.ai_local import matcher as mt
from src.ai_local import ollama_client
from src.ai_local.document_splitter import segment_all
from src.models.schemas import AnnexReference, PetitionAnnex, ReferenceKind
from src.parsers.client_folder_indexer import index_client_folder
from tests.test_matcher import mk_analysis


@pytest.fixture(autouse=True)
def ollama_yok(monkeypatch):
    monkeypatch.setattr(ollama_client, "is_available", lambda timeout=2.0: False)
    monkeypatch.setattr(ollama_client, "active_verify_model", lambda: "sahte")


def _klasor(kok: Path, govde: str):
    kl = kok / "gelen"
    kl.mkdir(parents=True, exist_ok=True)
    m = EmailMessage()
    m["Subject"], m["From"], m["To"] = "Toplantı notu hk.", "a@ornek.test", "b@ornek.test"
    m["Date"] = "Wed, 08 Oct 2025 17:00:00 +0300"
    m.set_content(govde)
    (kl / "yazi.eml").write_bytes(bytes(m))
    docs = index_client_folder(kl, kok / "calisma")
    segment_all(docs, use_llm=False)
    return docs


def _ek(no: int, baslik: str, baglam: str) -> PetitionAnnex:
    ref = AnnexReference(kind=ReferenceKind.INLINE_TAG, raw_text=f"EK-{no}", annex_number=no,
                         paragraph_index=0, char_start=0, char_end=4, context=baglam)
    return PetitionAnnex(annex_number=no, title=baslik, references=[ref], evidence_subject="")


def test_epostada_atif_esas_no_mahkeme_dosyasi_ekine_atanmaz(tmp_path):
    docs = _klasor(tmp_path, "Kimden: a@ornek.test\nFon dosyasına sunulan notu ilettiğiniz için teşekkür ederiz. "
                             "Konuyla ilgili İstanbul mahkemesindeki 2021/987 sayılı dosya takip edilmektedir.")
    ek = _ek(1, "İstanbul 3. Asliye Ticaret Mahkemesi’nin 2021/987 E. sayılı dosyası (celbini talep ederiz)",
             "Donatanın sorumluluğunu sınırlamak için fon tesisi talep edilmiştir; İstanbul 3. Asliye Ticaret "
             "Mahkemesi’nin 2021/987 E. sayılı dosyası (celbini talep ederiz) (EK-1)")
    rep = mt.match_annexes(mk_analysis(ek), docs, use_llm=False)
    assert not rep.matches, [(m.annex_number, m.confidence, m.rationale) for m in rep.matches]
