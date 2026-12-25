"""B1 — eksik model uyarısı AKTİF modele göre.

Sabit 14B yerine donanıma göre seçilen çeviri/hakem modeli denetlenir; yalnız 7B kurulu makinede
gereksiz "eksik model" uyarısı çıkmaz. Seçim yapılamazsa eski (sabit) davranış korunur.
"""

from __future__ import annotations

import pytest

from src.ai_local import ollama_client as oc
from src.ui import workers


def _kurulum(monkeypatch, kurulu: list[str], ceviri: str = "qwen2.5:7b",
             hakem: str = "qwen2.5:7b") -> None:
    """Ollama'yı taklit et: ``kurulu`` listesi dışındaki modeller eksik sayılır."""
    monkeypatch.setattr(oc, "is_available", lambda *a, **k: True)
    monkeypatch.setattr(oc, "list_models", lambda *a, **k: list(kurulu))
    monkeypatch.setattr(oc, "model_available", lambda m, timeout=5.0: oc._kurulu(m, kurulu))
    monkeypatch.setattr(oc, "active_translation_model", lambda: ceviri)
    monkeypatch.setattr(oc, "active_verify_model", lambda: hakem)
    monkeypatch.setattr(oc, "_resolved", {})          # 60 sn önbellek temizlenir


def _secim_hatasi(monkeypatch) -> None:
    """Model seçimi (donanım/Ollama) hata veriyor."""

    def boom():
        raise RuntimeError("donanım okunamadı")

    monkeypatch.setattr(oc, "active_translation_model", boom)
    monkeypatch.setattr(oc, "active_verify_model", boom)


def test_yalniz_7b_kuruluysa_uyari_yok(monkeypatch):
    """Yalnız 7B kurulu makinede (aktif seçim 7B) eksik model uyarısı ÇIKMAZ."""
    _kurulum(monkeypatch, ["qwen2.5:7b", "bge-m3"])
    durum, eksik = workers.ollama_state()
    assert durum == workers.OLLAMA_OK
    assert eksik == []
    assert oc.resolve_model(oc.ANALYSIS_MODEL) == oc.ANALYSIS_MODEL


def test_hic_model_yoksa_uyari_var(monkeypatch):
    """Hiç model kurulu değilse aktif modeller + gömme modeli eksik olarak bildirilir."""
    _kurulum(monkeypatch, [])
    durum, eksik = workers.ollama_state()
    assert durum == workers.OLLAMA_PARTIAL
    assert eksik == ["qwen2.5:7b", oc.DEFAULT_EMBED_MODEL]


def test_ceviri_ve_hakem_farkliysa_ikisi_de_denetlenir(monkeypatch):
    """Aktif çeviri ve hakem modeli farklıysa İKİSİ de eksik listesine girebilir."""
    _kurulum(monkeypatch, ["qwen2.5:7b", "bge-m3"], ceviri="qwen2.5:7b", hakem="qwen2.5:14b")
    durum, eksik = workers.ollama_state()
    assert durum == workers.OLLAMA_PARTIAL
    assert eksik == ["qwen2.5:14b"]


def test_secim_hatasinda_eski_davranis(monkeypatch):
    """Seçim yapılamazsa sabitler denetlenir (eski davranış): 7B kurulu, 14B eksik."""
    _kurulum(monkeypatch, ["qwen2.5:7b", "bge-m3"])
    _secim_hatasi(monkeypatch)
    durum, eksik = workers.ollama_state()
    assert durum == workers.OLLAMA_PARTIAL
    assert eksik == [oc.TRANSLATION_MODEL]
    # Analiz modeli yoksa yedek: seçim hatasında sabit çeviri modeli (eski davranış)
    monkeypatch.setattr(oc, "list_models", lambda *a, **k: ["qwen2.5:14b", "bge-m3"])
    monkeypatch.setattr(oc, "_resolved", {})
    assert oc.resolve_model(oc.ANALYSIS_MODEL) == oc.TRANSLATION_MODEL


def test_resolve_model_aktif_ceviri_modeline_duser(monkeypatch):
    """Analiz modeli indirilmemişse yedek SABİT değil, aktif çeviri modelidir."""
    _kurulum(monkeypatch, ["llama3:8b"], ceviri="llama3:8b", hakem="llama3:8b")
    assert oc.resolve_model(oc.ANALYSIS_MODEL) == "llama3:8b"


@pytest.mark.parametrize("adlar, ad, beklenen", [
    (["qwen2.5:7b"], "qwen2.5:7b", True),
    (["qwen2.5:7b"], "qwen2.5", True),
    (["bge-m3:latest"], "bge-m3", True),
    (["qwen2.5:14b"], "qwen2.5:7b", False),
])
def test_kurulu_eslestirmesi(adlar, ad, beklenen):
    """``_kurulu`` eşleştirmesi ``model_available`` ile aynı kuralı kullanır."""
    assert oc._kurulu(ad, adlar) is beklenen
