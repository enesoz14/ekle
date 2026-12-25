"""``python -m src.mcp_server`` giriş noktası: MCP sunucusunu stdio (ya da ``--http``) ile başlatır.

Arayüz (PyQt6) yüklenmez; stdio modunda çıktı akışı (stdout) yalnız JSON-RPC protokolüne aittir.
"""

from __future__ import annotations

from src.mcp_server.server import calistir

if __name__ == "__main__":
    raise SystemExit(calistir())
