"""Aşama T1 yapay senaryolarının birim test karşılığı (Ollama kullanılmaz). Senaryolar ve cevap anahtarı:
scripts/sentetik/t1_senaryolar.py; toplu ölçüm: scripts/sentetik/olc_t1.py."""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from scripts.sentetik import t1_senaryolar as t1  # noqa: E402
from src.ai_local import ollama_client as oc  # noqa: E402


@pytest.fixture(autouse=True)
def _no_ollama(monkeypatch):
    monkeypatch.setattr(oc, "is_available", lambda *a, **k: False)


def _id(sc):
    return sc.ad


@pytest.mark.parametrize("sc", t1.SCENARIOS, ids=_id)
def test_t1_scenario(sc, tmp_path):
    why = t1.skip_reason(sc)
    if why:
        pytest.skip(why)
    diffs = t1.evaluate(sc, tmp_path / sc.ad)
    assert not diffs, f"[{sc.plan}] " + " | ".join(diffs)


def test_t1_scenarios_are_unique_and_documented():
    names = [s.ad for s in t1.SCENARIOS]
    assert len(names) == len(set(names)) and len(names) >= 60
    assert {s.plan for s in t1.SCENARIOS} >= {"1.2", "1.3", "1.4", "1.5", "1.6", "1.7", "1.8", "1.9", "1.10",
                                              "1.11", "1.12", "1.13", "1.14", "1.15"}
