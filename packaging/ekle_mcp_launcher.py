"""PyInstaller giriş noktası: konsollu `EKLE-mcp.exe` (yapay zekâ uygulamalarının stdio MCP girişi).

Ana `EKLE.exe` konsolsuzdur (siyah pencere açmaz) ve stdio'ya bağlanamayabilir; bu yüzden MCP
için ayrı, konsollu küçük giriş vardır. Her zaman `--mcp` modunda açılır.
"""

import sys

from src.main import main

if __name__ == "__main__":
    if "--mcp" not in sys.argv[1:]:
        sys.argv.insert(1, "--mcp")
    raise SystemExit(main())
