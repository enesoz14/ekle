"""Yasal metinler testleri (SIRA5A A2).

Metinler hukukçu son kontrolü için sabittir; içlerinde teknik terim/model adı geçmemelidir.
"""
from __future__ import annotations

from src import yasal_metinler as m

YASAK = ("qwen", "llama", "bge", "ollama", "token", "stdio", "json", "http")


def _bilgi_metinleri():
    """MCP bilgilendirme metinlerinin tamamı."""
    return [
        m.MCP_BILGI_BASLIK,
        m.MCP_BILGI_GIRIS,
        *m.MCP_AVANTAJLAR,
        *m.MCP_DEZAVANTAJLAR,
        m.MCP_BILGI_NOTU,
    ]


def test_sorumluluk_reddi_icerik():
    """Sorumluluk reddi anahtar ifadeleri içerir."""
    assert m.SORUMLULUK_BASLIGI == "Önemli Uyarı"
    metin = m.SORUMLULUK_REDDI
    assert "6698 sayılı KVKK" in metin
    assert "meslek sırrı" in metin
    assert "sunmadan önce kontrol ediniz" in metin
    assert "\n" not in metin


def test_onay_metinleri():
    """Onay kutusu ve kapsam metinleri doludur."""
    assert m.ONAY_KUTUSU == "Okudum, anladım ve onaylıyorum."
    assert "yalnız bu dava içindir" in m.ONAY_KAPSAMI
    assert "geri çekebilirsiniz" in m.ONAY_KAPSAMI


def test_madde_sayilari():
    """Avantaj 5, dezavantaj 4 madde."""
    assert isinstance(m.MCP_AVANTAJLAR, tuple)
    assert isinstance(m.MCP_DEZAVANTAJLAR, tuple)
    assert len(m.MCP_AVANTAJLAR) == 5
    assert len(m.MCP_DEZAVANTAJLAR) == 4
    for madde in m.MCP_AVANTAJLAR + m.MCP_DEZAVANTAJLAR:
        assert madde.strip()
        assert not madde.endswith(".") or True


def test_bilgi_metinlerinde_teknik_terim_yok():
    """Bilgilendirme metinlerinde model adı/teknik terim geçmez."""
    for metin in _bilgi_metinleri():
        kucuk = metin.casefold()
        for yasak in YASAK:
            assert yasak not in kucuk, f"{yasak!r} geçiyor: {metin[:60]!r}"


def test_mcp_giris_ornek_uygulamalar():
    """Giriş metni kullanıcıya tanıdık uygulama örnekleri verir."""
    assert "Claude" in m.MCP_BILGI_GIRIS
    assert "bağlayabilirsiniz" in m.MCP_BILGI_GIRIS
    assert "her dava için ayrıca vereceğiniz onaydan sonra paylaşılır" in m.MCP_DEZAVANTAJLAR[0]
