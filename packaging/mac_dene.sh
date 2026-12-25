#!/bin/bash
# Paketli EKLE.app'in kısa denemeleri. Kullanım: packaging/mac_dene.sh <EKLE.app> <arm64|x86_64> <python>
# Apple işlemcili makinede x86_64 denemesi Rosetta ile koşar. <python>'da pymupdf kurulu olmalı.
set -euo pipefail
cd "$(dirname "$0")/.."
UYG="$(cd "$1" && pwd)"; MIMARI="$2"; PY="$3"
export EKLE_DENEME_MIMARI="$MIMARI" EKLE_TEK_ORNEK=0
CALISTIR=(arch "-$MIMARI")
GECICI=$(mktemp -d); trap 'rm -rf "$GECICI"' EXIT
echo "== Denemeler: $MIMARI"
# İmza bozuksa Mac "EKLE hasarlı" der ve "Yine de Aç" çıkmaz; burada yalnız günlüğe yazılır.
if codesign --verify --deep --strict --verbose=1 "$UYG"; then echo "İmza katı denetimden geçti"
else echo "UYARI: imza katı denetimden geçmedi"; fi

TES="$UYG/Contents/Resources/bin/tesseract"
"${CALISTIR[@]}" "$TES" --version
# Türkçe metinli örnek görüntü (yazı tipi macOS'un kendisinden)
"$PY" - "$GECICI/ocr.png" <<'PYEOF'
import sys
from PIL import Image, ImageDraw, ImageFont
g = Image.new("L", (1400, 200), 255)
y = ImageFont.truetype("/System/Library/Fonts/Supplemental/Arial.ttf", 72)
ImageDraw.Draw(g).text((40, 50), "İhtiyati haciz kararı ve ödeme dekontu", font=y, fill=0)
g.save(sys.argv[1])
PYEOF
OCR=$("${CALISTIR[@]}" "$TES" "$GECICI/ocr.png" - -l tur --tessdata-dir "$UYG/Contents/Frameworks/tessdata")
echo "OCR: $OCR"
echo "$OCR" | grep -qi "haciz" || { echo "Gömülü OCR Türkçe metni okuyamadı"; exit 1; }

"$PY" packaging/mcp_duman_denemesi.py "$UYG/Contents/MacOS/EKLE"
"${CALISTIR[@]}" "$UYG/Contents/MacOS/EKLE" --mcp-istemci-listele >/dev/null
"$PY" packaging/mac_uctan_uca.py "$UYG/Contents/MacOS/EKLE"

# Arayüz açılışı: 20 saniye ayakta kalmalı
"${CALISTIR[@]}" "$UYG/Contents/MacOS/EKLE" &
PID=$!
sleep 20
if kill -0 $PID 2>/dev/null; then echo "Arayüz açıldı ($MIMARI)"; kill $PID; else echo "Uygulama açılışta kapandı"; exit 1; fi
