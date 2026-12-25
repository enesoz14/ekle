"""Güncelleme adresi (GitHub Releases) ve latest.json okuma — 13.11.2026. Ağ kullanılmaz."""

from __future__ import annotations

import io
import json
import re
from pathlib import Path

import pytest

from src import updater, version

KOK = Path(__file__).resolve().parent.parent


def test_manifest_adresi_github_latest_download() -> None:
    assert version.UPDATE_MANIFEST_URL == (
        f"https://github.com/{version.GUNCELLEME_DEPOSU}/releases/latest/download/latest.json")
    assert re.fullmatch(r"[A-Za-z0-9-]+/[A-Za-z0-9._-]+", version.GUNCELLEME_DEPOSU)


def test_build_betigi_ayni_depoyu_ve_bomsuz_yazimi_kullanir() -> None:
    betik = (KOK / "packaging" / "build.ps1").read_text(encoding="utf-8")
    assert "BURAYA-YAYIN-ADRESI" not in betik
    assert "GUNCELLEME_DEPOSU" in betik
    assert "releases/download/v$ver/EKLE_Kurulum_$ver.exe" in betik
    assert "UTF8Encoding $false" in betik


class _Yanit(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


@pytest.mark.parametrize("bom", [b"", b"\xef\xbb\xbf"])
def test_bomlu_ve_bomsuz_manifest_okunur(monkeypatch, bom) -> None:
    veri = json.dumps({"version": "9.9", "url": "https://github.com/a/b/releases/download/v9.9/x.exe",
                       "sha256": "AB" * 32, "notes": "Türkçe not"}, ensure_ascii=False).encode("utf-8")
    monkeypatch.setattr(updater, "_get", lambda url: _Yanit(bom + veri))
    info = updater.check_for_update("https://ornek.invalid/latest.json", current="1.0")
    assert info is not None and info.version == "9.9" and info.sha256 == "ab" * 32 and info.notes == "Türkçe not"


def test_ayni_surum_guncelleme_sayilmaz(monkeypatch) -> None:
    veri = json.dumps({"version": version.APP_VERSION, "url": "https://x/y.exe", "sha256": "a" * 64}).encode()
    monkeypatch.setattr(updater, "_get", lambda url: _Yanit(veri))
    assert updater.check_for_update(version.UPDATE_MANIFEST_URL) is None
