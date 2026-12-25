"""Yerel yapay zekâ kapalıyken / yarıda kapanırken akış dayanıklılığı.

Senaryolar (görev SIRA5E / E1):
  (a) `ollama_client.is_available()` → False: analiz + indeksleme + eşleştirme istisnasız biter
      ve sonuç `use_llm=False` ile kurulan ikiz oturumla aynıdır.
  (b) `is_available()` → True ama `generate`/`generate_json`/`embed` her çağrıda
      `OllamaUnavailableError` fırlatır (servis yarıda kapandı): akış yine biter, sonuç (a) ile aynı.
  (c) İlk `generate`/`embed` çağrısı başarılı, sonrakiler `OllamaUnavailableError`: akış biter,
      en az bir eşleşme üretilir.
  (d) Kesinti kullanıcıya WARNING seviyesinde loglanıyor mu?

Yalnız yapay veri kullanılır (`tests/_session_yardim.py`); gerçek Ollama'ya bağlanılmaz:
`ollama_client._http` de monkeypatch edilir, böylece `list_models`/`model_available` gibi
dolaylı çağrılar da ağa çıkmaz. Profil klasörleri tmp'ye yönlendirilir.
"""

from __future__ import annotations

import logging
import re
from pathlib import Path

import pytest

from src.ai_local import ollama_client
from src.models.schemas import MatchStatus
from tests._session_yardim import oturum_kur


# --------------------------------------------------------------------------- #
# Yardımcılar
# --------------------------------------------------------------------------- #


@pytest.fixture(autouse=True)
def _izole_profil(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Ayar/onay klasörleri tmp'de: gerçek kullanıcı profiline dokunulmaz."""
    monkeypatch.setenv("EKLE_AYAR_KLASORU", str(tmp_path / "ayar"))
    monkeypatch.setenv("EKLE_MCP_ONAY_KLASORU", str(tmp_path / "onay"))


def _kes(ad: str = "Ollama"):
    """Her çağrıda `OllamaUnavailableError` fırlatan yamalı işlev üretir."""

    def _patlat(*args, **kwargs):  # noqa: ARG001 - imza uyumu için
        raise ollama_client.OllamaUnavailableError(f"{ad} yarıda kapandı (yapay test)")

    return _patlat


def _ag_yok(monkeypatch: pytest.MonkeyPatch) -> None:
    """Tek HTTP geçidini kapatır: hiçbir çağrı gerçek Ollama'ya gitmez."""
    monkeypatch.setattr(ollama_client, "_http", _kes("Ollama HTTP"))


def _akis(kok: Path, use_llm: bool):
    """Aç → analiz et → karar ver → indeksle → eşleştir; (oturum, belgeler, rapor) döner."""
    oturum = oturum_kur(kok, use_llm=use_llm)      # open_case + analyze
    oturum.decide(apply_fix=True, add_table=True)  # ANALYZED → DECIDED
    belgeler = oturum.index()                      # DECIDED → INDEXED
    rapor = oturum.match()                         # INDEXED → MATCHED
    return oturum, belgeler, rapor


def _eslesme_ozeti(belgeler, rapor) -> dict[int, list[str]]:
    """Ek numarası → eşleşen belge adları (reddedilenler hariç), sıralı liste."""
    adlar = {d.id: d.original_name for d in belgeler}
    ozet: dict[int, set[str]] = {}
    for m in rapor.matches:
        if m.status == MatchStatus.USER_REJECTED:
            continue
        ozet.setdefault(m.annex_number, set()).add(adlar.get(m.document_id, m.document_id))
    return {ek: sorted(adlar_) for ek, adlar_ in sorted(ozet.items())}


# --------------------------------------------------------------------------- #
# (a) Yapay zekâ kapalı: is_available → False
# --------------------------------------------------------------------------- #


def test_a_llm_kapali_akis_istisnasiz_biter_ve_llmsiz_ile_ayni(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """is_available=False: akış biter; sonuç use_llm=False ikiz oturumla aynı."""
    monkeypatch.setattr(ollama_client, "is_available", lambda *a, **k: False)
    _ag_yok(monkeypatch)

    _, belgeler_a, rapor_a = _akis(tmp_path / "kapali", use_llm=True)
    _, belgeler_b, rapor_b = _akis(tmp_path / "llmsiz", use_llm=False)

    assert rapor_a.matches or rapor_a.unmatched_documents   # akış gerçekten bir şey üretti
    assert _eslesme_ozeti(belgeler_a, rapor_a) == _eslesme_ozeti(belgeler_b, rapor_b)
    assert rapor_a.unmatched_annexes == rapor_b.unmatched_annexes


# --------------------------------------------------------------------------- #
# (b) Servis yarıda kapandı: is_available → True, üretim çağrıları hep hata
# --------------------------------------------------------------------------- #


def test_b_llm_yarida_kapanirsa_akis_istisnasiz_biter(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """is_available=True ama generate/generate_json/embed hep OllamaUnavailableError."""
    monkeypatch.setattr(ollama_client, "is_available", lambda *a, **k: True)
    monkeypatch.setattr(ollama_client, "generate", _kes())
    monkeypatch.setattr(ollama_client, "generate_json", _kes())
    monkeypatch.setattr(ollama_client, "embed", _kes())
    _ag_yok(monkeypatch)

    _, belgeler_b, rapor_b = _akis(tmp_path / "yarida", use_llm=True)

    # (a) ikizi: yapay zekâ hiç yokmuş gibi davranmalı
    monkeypatch.setattr(ollama_client, "is_available", lambda *a, **k: False)
    _, belgeler_a, rapor_a = _akis(tmp_path / "kapali", use_llm=True)

    assert _eslesme_ozeti(belgeler_b, rapor_b) == _eslesme_ozeti(belgeler_a, rapor_a)
    assert rapor_b.unmatched_annexes == rapor_a.unmatched_annexes


# --------------------------------------------------------------------------- #
# (c) İlk çağrı başarılı, sonrakiler kesilir
# --------------------------------------------------------------------------- #


def test_c_ilk_cagri_basarili_sonra_kesilirse_eslesme_uretir(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """İlk generate "" + ilk embed 8 boyutlu vektör; sonrakiler OllamaUnavailableError."""
    monkeypatch.setattr(ollama_client, "is_available", lambda *a, **k: True)
    _ag_yok(monkeypatch)
    sayac = {"generate": 0, "embed": 0}

    def _generate_bir_kez(prompt, *a, **k):  # noqa: ARG001
        sayac["generate"] += 1
        if sayac["generate"] == 1:
            return ""                        # boş yanıt: JSON ayrıştırma başarısız olacak
        raise ollama_client.OllamaUnavailableError("generate yarıda kapandı (yapay test)")

    def _embed_bir_kez(texts, *a, **k):
        sayac["embed"] += 1
        if sayac["embed"] == 1:
            return [[0.25] * 8 for _ in texts]   # sıfır olmayan sabit vektör
        raise ollama_client.OllamaUnavailableError("embed yarıda kapandı (yapay test)")

    monkeypatch.setattr(ollama_client, "generate", _generate_bir_kez)
    monkeypatch.setattr(ollama_client, "embed", _embed_bir_kez)
    # `generate_json` gerçek kalır: yamalı `generate` üzerinden çalışır.

    _, belgeler, rapor = _akis(tmp_path / "ilk_basarili", use_llm=True)

    assert sayac["generate"] >= 1 and sayac["embed"] >= 1   # yamalar gerçekten kullanıldı
    assert rapor.matches, "en az bir eşleşme bekleniyordu"
    assert _eslesme_ozeti(belgeler, rapor)


# --------------------------------------------------------------------------- #
# (d) Kullanıcıya görünen kesinti uyarısı
# --------------------------------------------------------------------------- #


def test_d_kesinti_warning_olarak_loglanir(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """Gerçek `ollama_client` işlevleri çalışırken (HTTP geçidi kapanır) WARNING üretilmeli."""
    monkeypatch.setattr(ollama_client, "is_available", lambda *a, **k: True)
    _ag_yok(monkeypatch)     # generate/embed gerçek: hatayı `_http` fırlatır ve WARNING yazar

    with caplog.at_level(logging.WARNING):
        _akis(tmp_path / "uyari", use_llm=True)

    uyarilar = [r.getMessage() for r in caplog.records if r.levelno >= logging.WARNING]
    assert any(re.search(r"ollama|yapay zek|LLM", m, re.IGNORECASE) for m in uyarilar), \
        f"kesinti uyarısı yok; WARNING kayıtları: {uyarilar[:5]}"
