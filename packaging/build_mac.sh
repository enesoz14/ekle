#!/bin/bash
# EKLE macOS derlemesi: Intel ve Apple işlemcili Mac'ler için TEK uygulama, macOS 13+.
#   installer/EKLE_<sürüm>_mac.dmg          (EKLE_MAC_AYRI=1 ise _apple.dmg ve _intel.dmg)
# Ön koşul: Apple işlemcili macOS 15 makinesi, Rosetta, python.org universal2 Python 3.12.10 (PYTHON=...),
#           `brew install micromamba dylibbundler`. Sürümler packaging/mac_kilit.txt'te sabittir.
# Apple Developer hesabı YOK: uygulama ad-hoc imzalanır, notarization yapılmaz.
set -euo pipefail
cd "$(dirname "$0")/.."
KOK="$PWD"
PY="${PYTHON:-/Library/Frameworks/Python.framework/Versions/3.12/bin/python3.12}"
TESS_SURUM="${TESS_SURUM:-5.5.6}"      # conda-forge; iki işlemci için de macOS 11'e iner
AYRI="${EKLE_MAC_AYRI:-0}"
MIMARILER=(arm64 x86_64)

[ "$(uname -s)" = "Darwin" ] && [ "$(uname -m)" = "arm64" ] || { echo "Bu betik yalnız Apple işlemcili Mac'te çalışır."; exit 1; }
arch -x86_64 /usr/bin/true || { echo "Rosetta yok"; exit 1; }
[ -x "$PY" ] || { echo "Python yok: $PY"; exit 1; }

SURUM=$(sed -n 's/^APP_VERSION = "\([^"]*\)".*/\1/p' src/version.py)
[ -n "$SURUM" ] || { echo "Sürüm okunamadı"; exit 1; }
echo "Sürüm: $SURUM"
GECICI=$(mktemp -d)
trap 'rm -rf "$GECICI"' EXIT
export MAMBA_ROOT_PREFIX="$GECICI/mamba"

# Sıra "erken kırılsın": önce Tesseract, sonra ortamlar + içe aktarma denemesi, PyInstaller en son.
# 1) Her işlemci için gömülecek Tesseract (geçici klasörde hazırlanır, sonra pakete kopyalanır)
for a in "${MIMARILER[@]}"; do
  PLATFORM=osx-arm64; [ $a = x86_64 ] && PLATFORM=osx-64
  CONDA_OVERRIDE_OSX=13.0 micromamba create -y -p "$GECICI/conda-$a" --platform $PLATFORM \
    --override-channels -c conda-forge "tesseract=$TESS_SURUM"
  T="$GECICI/tess-$a"
  mkdir -p "$T/bin" "$T/tesseract-lib" "$GECICI/kitap-$a"
  cp -L "$GECICI/conda-$a/bin/tesseract" "$T/bin/tesseract"
  chmod u+w "$T/bin/tesseract"
  # Simgesel bağlar gerçek dosyaya çevrilir: aynı kitaplık iki ayrı adla pakete girmesin.
  cp -L "$GECICI/conda-$a"/lib/*.dylib "$GECICI/kitap-$a/" || echo "UYARI: bazı kitaplıklar kopyalanamadı ($a)"
  # dylibbundler bulamadığı kitaplığı sorar ve yanıt gelmeyince sonsuza dek döner: süre ve çıktı sınırlıdır.
  if ! perl -e '$p = fork; if (!$p) { exec @ARGV; exit 127 } $SIG{ALRM} = sub { kill 9, $p; exit 124 };
                alarm 180; waitpid $p, 0; exit($? ? 1 : 0)' \
       dylibbundler -of -b -x "$T/bin/tesseract" -d "$T/tesseract-lib" \
       -p @executable_path/../tesseract-lib/ -s "$GECICI/kitap-$a/" </dev/null 2>&1 >/dev/null \
       | head -c 1000000 >"$GECICI/kitap-$a.txt"; then
    tail -n 15 "$GECICI/kitap-$a.txt"; echo "Tesseract kitaplıkları toplanamadı ($a)"; exit 1
  fi
  # otool'un her dosya için yazdığı başlık satırı (":" ile biter) geçici klasör yolunu içerir; atlanır
  if otool -L "$T/bin/tesseract" "$T"/tesseract-lib/*.dylib | grep -v ':$' \
     | grep -E "(@rpath|/opt/homebrew|/usr/local|$GECICI)"; then
    echo "Gömülü Tesseract paket dışındaki bir kitaplığa bağlı ($a)"; exit 1
  fi
  for f in "$T"/tesseract-lib/*.dylib "$T/bin/tesseract"; do codesign --force -s - "$f"; done
  arch -$a "$T/bin/tesseract" --version
done

# 2) İki sanal ortam, aynı sürümler, macOS 13 tekerleri; hemen ardından kısa içe aktarma denemesi
for a in "${MIMARILER[@]}"; do
  arch -$a "$PY" -m venv "$GECICI/venv-$a"
  arch -$a "$GECICI/venv-$a/bin/python" packaging/mac_tekerler.py $a "$GECICI/teker-$a"
  arch -$a "$GECICI/venv-$a/bin/python" -m pip install --no-index --no-deps --find-links "$GECICI/teker-$a" \
    -r packaging/mac_kilit.txt
  arch -$a "$GECICI/venv-$a/bin/python" -m pip freeze > "$GECICI/freeze-$a.txt"
  arch -$a "$GECICI/venv-$a/bin/python" - <<'PYEOF'
import platform
import numpy, cv2, pymupdf, lxml.etree, cryptography, pydantic, rpds, pypdfium2
from cryptography.hazmat.primitives.ciphers import Cipher  # noqa: F401  (derlenmiş kısım yüklensin)
from PyQt6.QtWidgets import QApplication  # noqa: F401
g = numpy.zeros((40, 40), numpy.uint8)
cv2.warpAffine(g, cv2.getRotationMatrix2D((20, 20), 10, 1.0), (40, 40))
pymupdf.open().new_page()
print("içe aktarma başarılı:", platform.machine(), "numpy", numpy.__version__, "cv2", cv2.__version__)
PYEOF
done
diff "$GECICI/freeze-arm64.txt" "$GECICI/freeze-x86_64.txt" || { echo "İki ortamın sürümleri farklı"; exit 1; }
VPY="$GECICI/venv-arm64/bin/python"

# 3) Simge
mkdir "$GECICI/EKLE.iconset"
for b in 16 32 128 256 512; do
  sips -z $b $b src/ui/resources/ekle_icon.png --out "$GECICI/EKLE.iconset/icon_${b}x${b}.png" >/dev/null
  c=$((b * 2))
  sips -z $c $c src/ui/resources/ekle_icon.png --out "$GECICI/EKLE.iconset/icon_${b}x${b}@2x.png" >/dev/null
done
iconutil -c icns "$GECICI/EKLE.iconset" -o "$GECICI/EKLE.icns"

# 4) Her işlemci için uygulama (PyInstaller) + gömülü Tesseract
rm -rf dist/EKLE dist/EKLE.app dist/mac-arm64 dist/mac-x86_64
for a in "${MIMARILER[@]}"; do
  EKLE_ICNS="$GECICI/EKLE.icns" EKLE_MAC_ARCH=$a arch -$a "$GECICI/venv-$a/bin/python" -m PyInstaller \
    packaging/ekle_mac.spec --noconfirm --clean --distpath "dist/mac-$a" --workpath "$GECICI/pyi-$a" --log-level WARN
  U="$KOK/dist/mac-$a/EKLE.app"
  [ -x "$U/Contents/MacOS/EKLE" ] || { echo "EKLE.app üretilmedi ($a)"; exit 1; }
  grep -rq "pymupdf_fonts" "$GECICI/pyi-$a" || { echo "pymupdf_fonts pakete girmedi"; exit 1; }
  mkdir -p "$U/Contents/Resources"
  cp -R "$GECICI/tess-$a/bin" "$GECICI/tess-$a/tesseract-lib" "$U/Contents/Resources/"
done

# 5) Birleştirme (ya da iki ayrı paket)
if [ "$AYRI" = 1 ]; then
  PAKETLER=("apple:dist/mac-arm64/EKLE.app:arm64" "intel:dist/mac-x86_64/EKLE.app:x86_64")
else
  "$VPY" packaging/mac_birlestir.py dist/mac-arm64/EKLE.app dist/mac-x86_64/EKLE.app dist/EKLE.app \
    | tee "$GECICI/birlestir.log"
  PAKETLER=("mac:dist/EKLE.app:arm64 x86_64")
fi

mkdir -p installer
rm -rf ekran
ILK=1
for p in "${PAKETLER[@]}"; do
  IFS=: read -r AD UYG ISLEMCILER <<<"$p"
  UYG="$KOK/$UYG"
  # Lisans metinleri: LICENSE ve ortak liste spec ile girer; Mac'e özgü bileşenler imzadan ÖNCE eklenir.
  test -f "$UYG/Contents/Frameworks/LICENSE" || { echo "LICENSE pakette yok"; exit 1; }
  test -f "$UYG/Contents/Frameworks/UCUNCU_TARAF_LISANSLARI.txt" || { echo "Üçüncü taraf lisans listesi pakette yok"; exit 1; }
  "$VPY" packaging/mac_lisans.py "$UYG" "$GECICI/conda-arm64" "$GECICI/conda-x86_64"

  # Ad-hoc imza (önce iç ikililer, en son paket)
  for f in "$UYG"/Contents/Resources/tesseract-lib/*.dylib "$UYG/Contents/Resources/bin/tesseract"; do
    codesign --force -s - "$f"
  done
  codesign --force --deep -s - "$UYG"
  codesign --verify --deep "$UYG"

  # Ekran görüntüleri (gerçek ekran; artefakt). Takılırsa ya da olmazsa derleme düşmez.
  if [ $ILK = 1 ]; then
    # Araç uygulamayı kaynaktan çalıştırır; paketteki Tesseract yola eklenmezse görüntülerde "kurulu değil" uyarısı çıkar.
    PATH="$UYG/Contents/Resources/bin:$PATH" "$VPY" packaging/mac_ekran.py ekran || echo "UYARI: ekran görüntüleri alınamadı"
    ILK=0
  fi

  "$VPY" packaging/mac_denetle.py "$UYG" $ISLEMCILER
  for a in $ISLEMCILER; do
    bash packaging/mac_dene.sh "$UYG" $a "$VPY"
  done

  # DMG
  D="$GECICI/dmg-$AD"; mkdir -p "$D"
  cp -R "$UYG" "$D/"
  ln -s /Applications "$D/Applications"
  cp packaging/mac_kurulum_oku.txt "$D/ÖNCE BENİ OKU.txt"
  DMG="installer/EKLE_${SURUM}_$AD.dmg"
  rm -f "$DMG"
  # GitHub'ın Mac'lerinde hdiutil ara sıra "Resource busy" der (arka plandaki tarama); birkaç kez denenir.
  for deneme in 1 2 3 4 5; do
    if hdiutil create -volname "EKLE $SURUM" -srcfolder "$D" -ov -format ULMO "$DMG" >/dev/null; then break; fi
    [ $deneme = 5 ] && { echo "DMG üretilemedi"; exit 1; }
    echo "hdiutil başarısız, yeniden denenecek ($deneme)"; sleep $((deneme * 6))
  done
  shasum -a 256 "$DMG"
  echo "Hazır: $DMG"
done

# Birleştirmede beklenmeyen farklar (arm64 alındı) sonda bir kez daha listelenir.
if [ -f "$GECICI/birlestir.log" ]; then
  grep "UYARI: beklenmeyen fark" "$GECICI/birlestir.log" || echo "Birleştirme: beklenmeyen fark yok"
fi
