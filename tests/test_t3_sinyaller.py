"""Aşama T3 yapay senaryoları (3.1 tek sinyal, 3.2 zor karışıklıklar, 3.11 tür kanıtı, 1.12 rapor kesitleri).
Ollama kullanılmaz. Senaryolar ve cevap anahtarı: scripts/sentetik/t3_sinyaller.py."""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from scripts.sentetik import t3_sinyaller as t3  # noqa: E402
from src.ai_local import ollama_client as oc  # noqa: E402


@pytest.fixture(autouse=True)
def _no_ollama(monkeypatch):
    monkeypatch.setattr(oc, "is_available", lambda *a, **k: False)


@pytest.mark.parametrize("sc", t3.SCENARIOS, ids=lambda s: s.ad)
def test_t3_scenario(sc, tmp_path):
    why = t3.skip_reason(sc)
    if why:
        pytest.skip(why)
    diffs = t3.evaluate(sc, tmp_path / sc.ad)
    assert not diffs, f"[{sc.plan}] " + " | ".join(diffs)


def test_t3_covers_every_signal_and_hard_case():
    signals = {s.signal for s in t3.SCENARIOS if s.plan == "3.1"}
    assert signals >= {"tarih", "tutar", "tutar_toplamı", "belge_türü", "esas_karar_no", "saat", "yazar",
                       "alıntı_benzerliği"}
    names = {s.ad for s in t3.SCENARIOS}
    assert {"t32_ayni_tarih_farkli_belge", "t32_alti_fatura", "t32_iki_sozlesme_farkli_taraf",
            "t32_yabanci_dil_belge", "t311_alti_ek_yalniz_tur", "t112_rapor_kesitleri"} <= names
