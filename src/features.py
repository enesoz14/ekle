"""Özellik bayrakları (tek nokta).

``YEREL_CEVIRI_ETKIN``: yerel LLM ile belge çevirisi. KARAR 04.11.2026: yerel çeviri kalitesi yetersiz
bulundu; ilk sürümde ASKIYA alındı (varsayılan KAPALI). Çeviri motoru (translator_stamper) kodda durur;
bayrak kapalıyken kullanıcıya açılmaz. Yapay zekâ (MCP) kullananlar çeviriyi kendi yapay zekâlarıyla
yapıp ``ceviri_ver`` aracıyla iletir (bu çeviriler ``ISTEMCI_MODEL`` ile işaretlenir ve bayrak kapalıyken de kullanılır).

Geliştirmede açmak için: ortam değişkeni ``EKLE_YEREL_CEVIRI=1``.

Diğer modüller sabiti DEĞİL ``yerel_ceviri_etkin()`` işlevini çağırmalıdır (testler bayrağı
``src.features.YEREL_CEVIRI_ETKIN`` üzerinden değiştirebilsin).
"""
from __future__ import annotations

import os

YEREL_CEVIRI_ETKIN: bool = os.environ.get("EKLE_YEREL_CEVIRI", "").strip().lower() in ("1", "true", "evet", "yes")

# İstemci (MCP üzerinden kullanıcının kendi yapay zekâsı) çevirilerinin TranslationResult.model değeri.
ISTEMCI_MODEL = "istemci"

YEREL_CEVIRI_YOK_IPUCU = ("Bu sürümde yerel çeviri yok. Yapay zekâ (MCP) ile kendi yapay zekânızla "
                          "çevirebilirsiniz.")


def yerel_ceviri_etkin() -> bool:
    """Yerel (LLM) çeviri bu sürümde açık mı?"""
    return bool(YEREL_CEVIRI_ETKIN)


def yabanci_belge_bilgisi(n: int) -> str:
    """Dışa aktarma panelindeki/uyarıdaki kısa bilgi satırı (teknik ifade ve model adı içermez)."""
    return (f"{n} belge yabancı dilde; bu sürümde yerel çeviri yoktur, "
            "belgeler orijinal haliyle eklenir.")


def istemci_cevirisi_mi(tr) -> bool:
    """``TranslationResult`` istemci (MCP) üretimi mi?"""
    return getattr(tr, "model", "") == ISTEMCI_MODEL
