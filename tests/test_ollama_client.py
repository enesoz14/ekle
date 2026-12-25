from __future__ import annotations

import pytest
import requests

from src.ai_local import ollama_client as oc


@pytest.fixture(autouse=True)
def _koruma_sifirla():
    oc.baglanti_korumasi_sifirla()       # sahte bağlantı zaman aşımı sonraki teste taşınmasın
    yield
    oc.baglanti_korumasi_sifirla()


def test_rejects_non_local_host():
    with pytest.raises(ValueError):
        oc.validate_base_url("http://example.com:11434")
    with pytest.raises(ValueError):
        oc.validate_base_url("http://192.168.1.5:11434")
    assert oc.validate_base_url("http://localhost:11434/") == "http://localhost:11434"
    assert oc.validate_base_url("http://127.0.0.1:11434") == "http://127.0.0.1:11434"
    with pytest.raises(ValueError):
        oc._http("GET", "/api/tags", base_url="http://evil.example")


def test_connection_error_becomes_unavailable(monkeypatch):
    def boom(*a, **k):
        raise requests.ConnectionError("refused")

    monkeypatch.setattr(oc._session, "request", boom)
    assert oc.is_available() is False
    with pytest.raises(oc.OllamaUnavailableError):
        oc.generate("x")
    assert oc.model_available("qwen2.5:14b") is False


def test_generate_payload(monkeypatch):
    seen = {}

    def fake(method, path, json_body=None, timeout=0, base_url=""):
        seen.update(method=method, path=path, body=json_body)
        return {"response": "merhaba"}

    monkeypatch.setattr(oc, "_http", fake)
    out = oc.generate("selam", system="sys", json_mode=True, temperature=0.2)
    assert out == "merhaba"
    assert seen["path"] == "/api/generate"
    assert seen["body"]["format"] == "json"
    assert seen["body"]["system"] == "sys"
    assert seen["body"]["stream"] is False
    assert seen["body"]["options"]["temperature"] == 0.2
    assert seen["body"]["model"] == oc.ANALYSIS_MODEL == "qwen2.5:7b"
    assert seen["body"]["keep_alive"] == oc.KEEP_ALIVE
    assert oc.TRANSLATION_MODEL == "qwen2.5:14b"


@pytest.mark.parametrize("raw", [
    '{"a": 1}',
    '```json\n{"a": 1}\n```',
    'İşte sonuç:\n{"a": 1}\nUmarım yardımcı olur.',
])
def test_generate_json_tolerant(monkeypatch, raw):
    monkeypatch.setattr(oc, "_http", lambda *a, **k: {"response": raw})
    assert oc.generate_json("x") == {"a": 1}


def test_generate_json_invalid(monkeypatch):
    monkeypatch.setattr(oc, "_http", lambda *a, **k: {"response": "json yok"})
    with pytest.raises(ValueError):
        oc.generate_json("x")


def test_embed_and_list_models(monkeypatch):
    def fake(method, path, json_body=None, **k):
        if path == "/api/embed":
            assert json_body["model"] == "bge-m3" and json_body["input"] == ["a", "b"]
            return {"embeddings": [[1, 2], [3, 4]]}
        return {"models": [{"name": "qwen2.5:14b"}, {"name": "bge-m3:latest"}]}

    monkeypatch.setattr(oc, "_http", fake)
    assert oc.embed(["a", "b"]) == [[1.0, 2.0], [3.0, 4.0]]
    assert oc.embed([]) == []
    assert oc.list_models() == ["qwen2.5:14b", "bge-m3:latest"]
    assert oc.model_available("bge-m3") and oc.model_available("qwen2.5:14b")
    assert not oc.model_available("llama3")


def test_embed_bad_response(monkeypatch):
    monkeypatch.setattr(oc, "_http", lambda *a, **k: {"embeddings": [[1]]})
    with pytest.raises(oc.OllamaUnavailableError):
        oc.embed(["a", "b"])


@pytest.mark.ollama
def test_live_generate_json():
    if not oc.is_available() or not oc.model_available(oc.DEFAULT_MODEL):
        pytest.skip("Ollama veya qwen2.5:14b yok")
    out = oc.generate_json('Yalnızca {"ok": true} JSON nesnesini döndür.', timeout=300)
    assert isinstance(out, dict)


@pytest.mark.ollama
def test_live_embed():
    if not oc.is_available() or not oc.model_available(oc.DEFAULT_EMBED_MODEL):
        pytest.skip("Ollama veya bge-m3 yok")
    v = oc.embed(["kira sözleşmesi"])
    assert len(v) == 1 and len(v[0]) > 10
