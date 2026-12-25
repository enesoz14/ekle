"""EKLE MCP sunucusu (Model Context Protocol): masaüstü arayüzü yerine dış istemcilerin köprüsü.

Katman kuralı: MCP araçları dava işlemlerini YALNIZ `CaseSession` (`src/session.py`) üzerinden
yapar; `src.ui` (PyQt6) içe aktarılmaz. Sunucu dışarıya istek ATMAZ; yalnız stdio ya da
`127.0.0.1` üzerinde dinler (bkz. `server.py`).

Giriş noktaları:
* ``python -m src.mcp_server``          → stdio sunucusu
* ``python -m src.mcp_server --http``   → streamable HTTP, yalnız ``127.0.0.1:47654`` (sabit port)
* ``EKLE.exe --mcp [--http]``           → `src/main.py` içindeki `--mcp` kolu (arayüz açılmaz)

İstemci yapılandırma parçası: `src/mcp_server/kayit.py` (kopyalanabilir JSON; dosya yazmaz).
"""

from __future__ import annotations

SUNUCU_ADI = "EKLE"
