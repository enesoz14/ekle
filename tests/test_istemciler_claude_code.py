"""Claude Code bağdaştırıcısı (D2b): `claude mcp ...` komutuyla kayıt (gerçek alt süreç YOK).

`which` ve `calistir` sahte verilir; `~/.claude.json` bu kodla hiç okunmaz/yazılmaz.
"""

from __future__ import annotations

import json
import shlex
import subprocess

import pytest

from src.mcp_server import istemciler, kayit


def _which_yok(_ad: str):
    return None


def _which_var(_ad: str):
    return "claude"


class SahteSonuc:
    """`subprocess.run` dönüşünün asgari taklidi."""

    def __init__(self, kod: int = 0) -> None:
        self.returncode = kod


def test_which_yoksa_istemci_yok():
    p = istemciler.claude_code_plan("kur", which=_which_yok)
    assert p["istemci"] == "claude_code"
    assert p["ad"] == "Claude Code"
    assert p["dosya"] is None
    assert p["sonuc"] == "istemci_yok"
    assert "mcp" in p["mesaj"] and "ekle" in p["mesaj"]
    assert p["komut_metni"] in p["mesaj"]

    cagrilar = []
    r = istemciler.claude_code_uygula(p, calistir=lambda *a, **k: cagrilar.append((a, k)))
    assert r["yazildi"] is False
    assert cagrilar == [], "istemci yokken komut çalıştırılmamalı"


def test_kur_argv_ve_basarili_calisma():
    p = istemciler.claude_code_plan("kur", which=_which_var)
    assert p["sonuc"] == "ekle"
    argv = p["komut"]
    assert argv[:4] == ["claude", "mcp", "add-json", "ekle"]
    assert json.loads(argv[4]) == kayit.istemci_tanimi("stdio")
    assert argv[5:] == ["--scope", "user"]

    cagrilar = []

    def _calistir(komut, **kwargs):
        cagrilar.append((komut, kwargs))
        return SahteSonuc(0)

    r = istemciler.claude_code_uygula(p, calistir=_calistir)
    assert r["yazildi"] is True
    assert "yeniden başlatın" in r["mesaj"]
    assert len(cagrilar) == 1
    komut, kwargs = cagrilar[0]
    assert komut == argv
    assert kwargs.get("capture_output") is True
    assert kwargs.get("text") is True
    assert kwargs.get("timeout") == 30


def test_kaldir_argv():
    p = istemciler.claude_code_plan("kaldir", which=_which_var)
    assert p["sonuc"] == "sil"
    assert p["komut"] == ["claude", "mcp", "remove", "ekle", "--scope", "user"]
    assert "silinecek" in p["mesaj"]


def test_bilinmeyen_eylem_hata():
    with pytest.raises(ValueError):
        istemciler.claude_code_plan("bozuk", which=_which_var)


@pytest.mark.parametrize("hata", [
    SahteSonuc(1),
    subprocess.TimeoutExpired(cmd="claude", timeout=30),
    OSError("komut yok"),
])
def test_hatalar_cokme_yok(hata):
    p = istemciler.claude_code_plan("kur", which=_which_var)

    def _calistir(_komut, **_kwargs):
        if isinstance(hata, BaseException):
            raise hata
        return hata

    r = istemciler.claude_code_uygula(p, calistir=_calistir)
    assert r["yazildi"] is False
    assert p["komut_metni"] in r["mesaj"]


def test_komut_metni_platforma_gore(monkeypatch):
    argv = ["claude", "mcp", "add-json", "ekle", '{"a": 1}', "--scope", "user"]
    monkeypatch.setattr("src.plat._ZORLA", "windows")
    assert istemciler.komut_metni(argv) == subprocess.list2cmdline(argv)
    monkeypatch.setattr("src.plat._ZORLA", "mac")
    assert istemciler.komut_metni(argv) == shlex.join(argv)


def test_npm_cmd_tam_yolla_calistirilir():
    """npm kurulumunda `which` claude.CMD döner; komutun ilk öğesi tam yol olmalı (`claude` adı Windows'ta bulunamaz)."""
    yol = r"C:\Users\x\AppData\Roaming\npm\claude.CMD"
    p = istemciler.claude_code_plan("kur", which=lambda _ad: yol)
    assert p["yurutulebilir"] == yol
    cagrilar = []
    r = istemciler.claude_code_uygula(
        p, calistir=lambda komut, **k: cagrilar.append(list(komut)) or SahteSonuc(0))
    assert r["yazildi"] is True
    assert cagrilar[0][0] == yol and cagrilar[0][1:4] == ["mcp", "add-json", "ekle"]
    assert p["komut"][0] == "claude", "plan komutu (kopyalanacak metin) değişmez"


def test_cmd_ozel_karakterli_yol_calistirilmaz():
    """.CMD ile çağrıda & % ^ gibi karakterler JSON'u bozar: komut ÇALIŞTIRILMAZ, elle komut gösterilir."""
    yol = r"C:\npm\claude.CMD"
    tanim = {"command": r"C:\AT&T\python.exe", "args": ["-m", "src.mcp_server"]}
    p = istemciler.claude_code_plan("kur", which=lambda _ad: yol, tanim=tanim)
    cagrilar = []
    r = istemciler.claude_code_uygula(p, calistir=lambda *a, **k: cagrilar.append(a))
    assert r["yazildi"] is False and "elle" in r["mesaj"]
    assert cagrilar == []
