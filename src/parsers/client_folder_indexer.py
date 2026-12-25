"""Müvekkil klasörü tarama, OCR (yön + eğiklik düzeltmeli), ZIP/EML/MSG açma -> ClientDocument.

Tasarım notları:
    * PDF dışındaki sayfa taşıyan girdiler (görsel, docx, udf, doc, odt, rtf) ``ensure_pdf`` ile ``work_dir/pdf/<doc.id>.pdf``
      altına PDF'e çevrilir (``pdf_path_for``). ``ClientDocument.path`` her zaman orijinal dosyadır; şema
      değişikliği gerekmez.
    * SINIRLAMA: udf -> PDF dönüşümü "düz metin" çıktısıdır (paragraf/tablo metni sayfalara
      bölünür); biçimlendirme, görsel ve sayfa düzeni korunmaz. Sayfa sayısı özgün Word sayfa sayısından
      farklı olabilir.
    * docx / doc / odt / rtf ekleri sayfa düzeni (antet, imza, kaşe, görsel) korunarak Word (yoksa LibreOffice) ile
      PDF'e çevrilir; tarama boyunca tek Word örneği kullanılır. İkisi de olmazsa düz metne düşülür ve ``doc.errors``'a ``DUZ_METIN_NOTU`` yazılır.
    * ``PageText.deskew_angle``: sayfanın ölçülen EĞİKLİĞİ (derece, pozitif = içerik saat yönünün tersine
      eğik). Düzeltme için görüntü bu kadar saat yönünde döndürülür. PDF sayfası fiziksel olarak
      düzeltilmez; OCR düzeltilmiş görüntü üzerinde çalışır.
    * ``PageText.rotation_applied``: OCR öncesi saat yönünde uygulanan yön düzeltmesi (0/90/180/270).
"""

from __future__ import annotations

import email
import hashlib
import json
import logging
import os
import re
import shutil
import textwrap
import threading
import time
import zipfile
from email import policy
from pathlib import Path
from typing import Callable, NamedTuple, Optional

from src import gunluk_maske
from src.models.schemas import ClientDocument, FileType, PageText
from src.parsers import legacy_petition, word_kopya
from src.parsers.petition_analyzer import normalize_text
from src.plat import dosya as _plat_dosya, yazi as _plat_yazi, yollar as _plat_yollar

log = logging.getLogger(__name__)

PROJECT_ROOT = Path(__file__).resolve().parents[2]
TESSERACT_CMD = _plat_yollar.tesseract_yolu()
TESSDATA_DIR = _plat_yollar.kaynak_yolu("tessdata")
OCR_LANGS = "tur+eng"

MIN_TEXT_CHARS = 15          # bunun altı "metinsiz sayfa" -> OCR
OCR_DPI = 200
MAX_DESKEW = 15.0

# Arşiv güvenlik sınırları
MAX_ZIP_ENTRIES = 2000
MAX_ZIP_TOTAL_BYTES = 1024 * 1024 * 1024      # açılmış toplam 1 GB
MAX_ZIP_FILE_BYTES = 300 * 1024 * 1024        # tek dosya 300 MB
MAX_ZIP_RATIO = 200                            # sıkıştırma oranı (büyük dosyalarda)
MAX_DEPTH = 3                                  # iç içe arşiv/e-posta derinliği

_EXT_TYPES = {
    ".pdf": FileType.PDF, ".docx": FileType.DOCX, ".udf": FileType.UDF,
    ".jpg": FileType.IMAGE, ".jpeg": FileType.IMAGE, ".png": FileType.IMAGE,
    ".tif": FileType.IMAGE, ".tiff": FileType.IMAGE,
    ".eml": FileType.EML, ".msg": FileType.MSG, ".zip": FileType.ZIP,
    ".doc": FileType.DOC, ".odt": FileType.ODT, ".rtf": FileType.RTF,
}
ESKI_BICIMLER = (FileType.DOC, FileType.ODT, FileType.RTF)
#: Görünümü korunarak PDF'e çevrilen türler (Word -> LibreOffice -> düz metin).
GORUNUMLU_BICIMLER = (FileType.DOCX, *ESKI_BICIMLER)
#: Dönüşüm kuralları değişince artırılır; eski önbellek PDF'leri (yorumlu vb.) yeniden kullanılmaz.
DONUSUM_SURUMU = "g2"
#: Düz metne düşülen ekin bilgi notu (hata değildir; belge eklerde kalır).
DUZ_METIN_NOTU = "Biçimi korunamadı, düz metin olarak alındı; özgün dosyayla karşılaştırın."
#: Yazı tanıma yokken metinsiz sayfası olan belgeye yazılan not (``yazisi_okunamayanlar`` bunu arar).
OCR_YOK_NOTU = "OCR atlandı: Tesseract bulunamadı"
#: Arşivden/e-postadan alınmayan içerik notlarının başları (``okunamayanlar`` bunlara göre sınıflar).
ZIP_TUR_NOTU = "ZIP girdisi desteklenmeyen türde, atlandı: "
EPOSTA_TUR_NOTU = "E-posta eki desteklenmeyen türde, alınmadı: "
EPOSTA_DERIN_NOTU = "E-posta eki iç içe derinlik sınırı aşıldı: "
EPOSTA_BOYUT_NOTU = "E-posta eki boyut sınırını aştı: "
ZIP_BOS_NOTU = "ZIP boş: açılacak dosya yok"
ZIP_DERIN_NOTU = "Arşiv iç içe derinlik sınırı aşıldı; açılmadı"
_IMZA_UZANTILARI = {".p7s", ".asc", ".sig"}   # e-posta imza dosyaları belge değildir
_SKIP_NAMES = {"thumbs.db", ".gitkeep", ".ds_store", "desktop.ini"}


# --------------------------------------------------------------------------- #
# Yardımcılar
# --------------------------------------------------------------------------- #


def file_type_for(path: Path) -> Optional[FileType]:
    return _EXT_TYPES.get(path.suffix.lower())


def is_skipped(name: str) -> bool:
    low = name.lower()
    return name.startswith("~$") or name.startswith(".") or low in _SKIP_NAMES or low.endswith((".tmp", ".part"))


def _yuru(folder: Path, sorunlar: Optional[list[str]] = None):
    """``os.walk``; Windows'ta önekli yolla gezer (uzun klasörler atlanmasın), yolları öneksiz verir.

    Açılamayan klasör ``sorunlar`` listesine (klasöre göreli adıyla) yazılır."""
    kok = _plat_dosya.onekli(folder)
    if kok != str(folder):
        try:
            os.scandir(kok).close()
        except OSError:
            kok = str(folder)            # önekli yolu desteklemeyen sanal sürücü

    def goreli(yol: str) -> str:
        return yol[len(kok):].lstrip("\\/")

    def hata(exc: OSError) -> None:
        ad = goreli(str(exc.filename or kok)) or folder.name
        gunluk_maske.klasor_kaydet(ad)
        log.warning("Klasör açılamadı %s: %s", ad, type(exc).__name__)
        if sorunlar is not None:
            sorunlar.append(ad)

    for dirpath, dirnames, filenames in os.walk(kok, onerror=hata):
        for d in dirnames:                       # adlar günlüğe yazılmadan önce kaydedilir
            gunluk_maske.klasor_kaydet(d)
        for fn in filenames:
            if not is_skipped(fn):
                gunluk_maske.belge_adi_kaydet(fn)
        alt = goreli(dirpath)
        yield (folder / alt if alt else folder), dirnames, filenames


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _safe_name(name: str) -> str:
    name = os.path.basename(name.replace("\\", "/")) or "dosya"
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name).strip(" .")
    return name[:150] or "dosya"


def _unique(dest: Path) -> Path:
    if not os.path.exists(_plat_dosya.erisim_yolu(dest)):
        return dest
    stem, suf = dest.stem, dest.suffix
    i = 2
    while True:
        cand = dest.with_name(f"{stem}_{i}{suf}")
        if not os.path.exists(_plat_dosya.erisim_yolu(cand)):
            return cand
        i += 1


_langdetect_ready = False
_DIL_ONBELLEK_EN_COK = 4096
_dil_onbellek: dict[bytes, str] = {}   # metin özeti -> dil (langdetect seed'li = aynı metin aynı sonuç; çağrı pahalı)


def detect_language(text: str) -> str:
    """ISO 639-1 dil kodu; kısa/boş metin -> 'tr'. langdetect seed'lidir (deterministik)."""
    t = normalize_text(text or "").replace("\u00b7", " ")
    letters = re.sub(r"[^A-Za-zÇĞİÖŞÜçğıöşü]", "", t)
    if len(letters) < 20:
        return "tr"
    anahtar = hashlib.sha1(t.encode("utf-8", "surrogatepass")).digest()
    kod = _dil_onbellek.get(anahtar)
    if kod is None:
        kod = _detect_language_ham(t)
        if len(_dil_onbellek) >= _DIL_ONBELLEK_EN_COK:
            _dil_onbellek.clear()
        _dil_onbellek[anahtar] = kod
    return kod


def _detect_language_ham(t: str) -> str:
    global _langdetect_ready
    try:
        from langdetect import DetectorFactory, detect_langs

        if not _langdetect_ready:
            DetectorFactory.seed = 0
            _langdetect_ready = True
        langs = detect_langs(t)
    except Exception:  # noqa: BLE001
        return "tr"
    if not langs:
        return "tr"
    probs = {l.lang: l.prob for l in langs}
    # Türkçe belgelerde yabancı özel adlar yüzünden yanlış dil çıkmasın
    if probs.get("tr", 0) >= 0.35:
        return "tr"
    code = langs[0].lang
    return code.split("-")[0]


# --------------------------------------------------------------------------- #
# PDF'e dönüştürme
# --------------------------------------------------------------------------- #


def pdf_path_for(doc: ClientDocument, work_dir: Path) -> Path:
    """Belgenin PDF karşılığının deterministik yolu (PDF ise özgün dosya)."""
    if doc.file_type == FileType.PDF:
        return Path(doc.path)
    return Path(work_dir) / "pdf" / f"{doc.id}.pdf"


def _find_font() -> Optional[str]:
    for c in _plat_yazi.metin_pdf_yazi_adaylari():
        if Path(c).exists():
            return c
    return None


def _text_to_pdf(text: str, out: Path) -> None:
    import pymupdf

    font = _find_font()
    lines: list[str] = []
    for raw in text.splitlines():
        if not raw.strip():
            lines.append("")
            continue
        lines.extend(textwrap.wrap(raw, width=92, replace_whitespace=False, drop_whitespace=True) or [""])
    per_page = 52
    chunks = [lines[i:i + per_page] for i in range(0, len(lines), per_page)] or [[""]]
    doc = pymupdf.open()
    a4 = pymupdf.paper_rect("a4")
    for chunk in chunks:
        page = doc.new_page(width=a4.width, height=a4.height)
        fname = "helv"
        if font:
            page.insert_font(fontname="uf", fontfile=font)
            fname = "uf"
        page.insert_textbox(pymupdf.Rect(50, 50, a4.width - 50, a4.height - 50), "\n".join(chunk),
                            fontname=fname, fontsize=10, lineheight=1.25)
    out.parent.mkdir(parents=True, exist_ok=True)
    doc.save(str(out))
    doc.close()


def _docx_text(path: Path) -> str:
    from docx import Document
    from docx.table import Table
    from docx.text.paragraph import Paragraph

    d = Document(str(path))
    word_kopya.eklenenleri_yerlestir(d.element.body)
    out: list[str] = []
    for child in d.element.body.iterchildren():
        tag = child.tag.split("}")[-1]
        if tag == "p":
            out.append(Paragraph(child, d).text)
        elif tag == "tbl":
            for row in Table(child, d).rows:
                out.append(" | ".join(c.text.strip() for c in row.cells))
    return "\n".join(out)


def _udf_text(path: Path) -> str:
    from src.parsers.petition_analyzer import _read_udf

    return "\n".join(_read_udf(path))


INLINE_IMAGE_MAX_BYTES = 15_000


def _is_inline_image(path: Path) -> bool:
    """E-posta imzasındaki logo vb. küçük gömülü görseller (image001.png) belge sayılmaz."""
    try:
        return (path.suffix.lower() in {".png", ".jpg", ".jpeg", ".gif", ".bmp"}
                and os.stat(_plat_dosya.erisim_yolu(path)).st_size < INLINE_IMAGE_MAX_BYTES)
    except OSError:
        return False


def _duz_metin_pdf(doc: ClientDocument, kaynak: Path, kind: str, out: Path) -> None:
    if doc.file_type == FileType.DOCX and kind == "zip-docx":
        try:
            metin = _docx_text(kaynak)
        except Exception as exc:  # noqa: BLE001 - bozuk docx
            log.info("docx metni okunamadı: %s", type(exc).__name__)
            raise ValueError(legacy_petition.EK_OKUNAMADI_MSG) from None
    else:
        metin = legacy_petition.duz_metin(kaynak, kind)
    _text_to_pdf(normalize_text(metin), out)


def _not_ekle(doc: ClientDocument) -> None:
    if DUZ_METIN_NOTU not in doc.errors:
        doc.errors.append(DUZ_METIN_NOTU)


def _gorunumlu_pdf(doc: ClientDocument, out: Path, work_dir: Path) -> bool:
    """.docx/.doc/.odt/.rtf eki: görünümü koruyan dönüşüm (True), olmazsa düz metin (False). Görünümlü çıktı içerik
    özetiyle saklanır (aynı dosya yeniden taranınca yeniden dönüştürülmez)."""
    kaynak = Path(_plat_dosya.erisim_yolu(doc.path))
    saklanan = (Path(work_dir) / "donusum_onbellek" / f"{doc.sha256[:40]}_{DONUSUM_SURUMU}.pdf"
                if doc.sha256 else None)
    if saklanan is not None and saklanan.exists() and saklanan.stat().st_size > 0:
        shutil.copyfile(saklanan, out)
        return True
    if doc.size_bytes == 0:
        raise ValueError("Dosya boş (0 bayt)")
    kind = legacy_petition.ek_turu(kaynak)
    if legacy_petition.parola_korumali(kaynak, kind):
        raise ValueError(legacy_petition.EK_PAROLA_MSG)
    if legacy_petition.gorunum_pdf(kaynak, kind, out):
        if saklanan is not None:
            try:
                saklanan.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(out, saklanan)
            except OSError as exc:
                log.info("Dönüşüm önbelleği yazılamadı: %s", type(exc).__name__)
        return True
    _duz_metin_pdf(doc, kaynak, kind, out)
    _not_ekle(doc)
    return False


def _sayfa_sayisini_koru(doc: ClientDocument, out: Path) -> None:
    """Kayıtlı davada sayfa aralıkları eski (düz metin) PDF'e göredir: yeni PDF'in sayfa sayısı tutmuyor ve düz
    metinli sürümünki tutuyorsa o kullanılır."""
    import pymupdf

    with pymupdf.open(str(out)) as pdf:
        if pdf.page_count == doc.page_count:
            if DUZ_METIN_NOTU in doc.errors:
                doc.errors.remove(DUZ_METIN_NOTU)
            return
    duz = out.with_name(out.stem + "_duz.pdf")
    try:
        kaynak = Path(_plat_dosya.erisim_yolu(doc.path))
        _duz_metin_pdf(doc, kaynak, legacy_petition.ek_turu(kaynak), duz)
        with pymupdf.open(str(duz)) as pdf:
            tutuyor = pdf.page_count == doc.page_count
        if tutuyor:
            os.replace(duz, out)
            _not_ekle(doc)
    except (ValueError, OSError) as exc:
        log.info("Düz metin karşılığı üretilemedi: %s", type(exc).__name__)
    finally:
        duz.unlink(missing_ok=True)


def ensure_pdf(doc: ClientDocument, work_dir: Path) -> Path:
    """Sayfa taşıyan belgenin PDF karşılığını üretir (varsa yeniden üretmez) ve yolunu döndürür."""
    import pymupdf

    if doc.file_type == FileType.PDF:
        return Path(doc.path)
    out = pdf_path_for(doc, work_dir)
    if out.exists() and out.stat().st_size > 0:
        return out
    out.parent.mkdir(parents=True, exist_ok=True)
    if doc.file_type == FileType.IMAGE:
        with pymupdf.open(str(doc.path)) as im:
            data = im.convert_to_pdf()
        out.write_bytes(data)
    elif doc.file_type in GORUNUMLU_BICIMLER:
        if _gorunumlu_pdf(doc, out, work_dir) and doc.page_count > 0:
            _sayfa_sayisini_koru(doc, out)
    elif doc.file_type == FileType.UDF:
        _text_to_pdf(normalize_text(_udf_text(Path(doc.path))), out)
    elif doc.file_type in (FileType.EML, FileType.MSG):
        # E-posta: başlık + gövde metni (indekslemede üretilir; yoksa sayfa metinlerinden yeniden)
        _text_to_pdf("\n".join(p.text for p in doc.pages), out)
    else:
        raise ValueError(f"{doc.file_type.value} türü PDF'e çevrilemez")
    return out


# --------------------------------------------------------------------------- #
# OCR: yön + eğiklik
# --------------------------------------------------------------------------- #


def tesseract_available() -> bool:
    return Path(TESSERACT_CMD).exists() and (TESSDATA_DIR / "tur.traineddata").exists()


def _tess_config() -> str:
    # Windows'ta pytesseract (non-posix shlex) tırnaklı/boşluklu yolu bozar; bu yüzden dil verisi
    # TESSDATA_PREFIX ortam değişkeniyle (yalnızca bu süreçte) verilir.
    os.environ["TESSDATA_PREFIX"] = str(TESSDATA_DIR)
    return ""


def _setup_tesseract():
    import pytesseract

    pytesseract.pytesseract.tesseract_cmd = TESSERACT_CMD
    return pytesseract


ORIENT_RETRY_CONF = 50.0   # OCR güveni bunun altındaysa diğer yönler denenir


def detect_orientation(img) -> int:
    """Tesseract OSD ile saat yönünde gereken döndürme (0/90/180/270). Belirsizse 0."""
    pt = _setup_tesseract()
    try:
        osd = pt.image_to_osd(img, config=_tess_config() + " --psm 0", output_type=pt.Output.DICT)
        rot = int(osd.get("rotate", 0))
        conf = float(osd.get("orientation_conf", 0))
    except Exception:  # noqa: BLE001
        return 0
    if rot in (90, 180, 270) and conf >= 2.0:
        return rot
    return 0


def rotate_clockwise(img, degrees: int):
    import numpy as np

    return np.rot90(img, k=(-degrees // 90) % 4) if degrees else img


def estimate_skew(img, max_angle: float = MAX_DESKEW) -> float:
    """Eğiklik (derece, pozitif = içerik saat yönünün tersine eğik). Projeksiyon profili yöntemi."""
    import cv2
    import numpy as np

    h, w = img.shape[:2]
    scale = 900.0 / max(h, w)
    small = cv2.resize(img, (max(1, int(w * scale)), max(1, int(h * scale))), interpolation=cv2.INTER_AREA) \
        if scale < 1 else img
    _, bw = cv2.threshold(small, 0, 255, cv2.THRESH_BINARY_INV | cv2.THRESH_OTSU)
    if int(np.count_nonzero(bw)) < 50:
        return 0.0
    bh, bwid = bw.shape
    center = (bwid / 2, bh / 2)

    def score(angle: float) -> float:
        m = cv2.getRotationMatrix2D(center, angle, 1.0)
        rot = cv2.warpAffine(bw, m, (bwid, bh), flags=cv2.INTER_NEAREST)
        prof = rot.sum(axis=1).astype("float64")
        return float(np.var(np.diff(prof)))

    best = max(np.arange(-max_angle, max_angle + 0.01, 1.0), key=score)
    best = max(np.arange(best - 1.0, best + 1.01, 0.25), key=score)
    best = float(np.clip(best, -max_angle, max_angle))
    # cv2 pozitif açı = görüntüyü saat yönünün tersine döndürür; en iyi düzeltme -tilt
    tilt = -best
    return 0.0 if abs(tilt) < 0.3 else round(tilt, 2)


def apply_deskew(img, tilt: float):
    import cv2

    if not tilt:
        return img
    h, w = img.shape[:2]
    m = cv2.getRotationMatrix2D((w / 2, h / 2), -tilt, 1.0)
    return cv2.warpAffine(img, m, (w, h), flags=cv2.INTER_CUBIC, borderMode=cv2.BORDER_CONSTANT, borderValue=255)


def _ocr_image(img) -> tuple[str, Optional[float]]:
    pt = _setup_tesseract()
    data = pt.image_to_data(img, lang=OCR_LANGS, config=_tess_config() + " --psm 3", output_type=pt.Output.DICT)
    lines: dict[tuple[int, int, int], list[str]] = {}
    confs: list[float] = []
    for i, word in enumerate(data["text"]):
        word = (word or "").strip()
        if not word:
            continue
        key = (data["block_num"][i], data["par_num"][i], data["line_num"][i])
        lines.setdefault(key, []).append(word)
        try:
            c = float(data["conf"][i])
        except (TypeError, ValueError):
            continue
        if c >= 0:
            confs.append(c)
    text = "\n".join(" ".join(ws) for _, ws in sorted(lines.items()))
    conf = round(sum(confs) / len(confs), 1) if confs else None
    return text, conf


def _native_page_image(page):
    """Sayfa tek bir tam sayfa görselse (tarama) görseli yeniden örneklemeden gri tonlu döndürür; değilse None."""
    import numpy as np
    import pymupdf

    try:
        imgs = page.get_images(full=True)
        if len(imgs) != 1 or page.rotation:
            return None
        xref = imgs[0][0]
        rects = page.get_image_rects(xref)
        if not rects:
            return None
        r = rects[0]
        if r.width < 0.9 * page.rect.width or r.height < 0.9 * page.rect.height:
            return None
        pix = pymupdf.Pixmap(page.parent, xref)
        if pix.colorspace is None or pix.alpha or pix.n != 1:
            if pix.alpha:
                pix = pymupdf.Pixmap(pix, 0)
            pix = pymupdf.Pixmap(pymupdf.csGRAY, pix)
        return np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width).copy()
    except Exception:  # noqa: BLE001
        return None


def _ocr_render(page):
    """OCR için sayfa görüntüsü (gri numpy). PyMuPDF iş parçacığı güvenli değildir: ANA iş parçacığında çağrılır."""
    import numpy as np
    import pymupdf

    img = _native_page_image(page)
    if img is None:
        pix = page.get_pixmap(matrix=pymupdf.Matrix(OCR_DPI / 72, OCR_DPI / 72), colorspace=pymupdf.csGRAY)
        img = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width).copy()
    return img


def _ocr_goruntu(img, page_index: int) -> PageText:
    """Yön+eğiklik düzeltmeli OCR (yalnız numpy görüntü + Tesseract alt süreci; iş parçacığı güvenli)."""
    import cv2

    rot = detect_orientation(img)
    img = rotate_clockwise(img, rot)
    tilt = estimate_skew(img)
    fixed = apply_deskew(img, tilt)
    text, conf = _ocr_image(fixed)
    if len(text.strip()) < 10 or (conf is not None and conf < 55):
        # küçük/bitmap yazılarda büyütüp yeniden dene
        big = cv2.resize(fixed, None, fx=2, fy=2, interpolation=cv2.INTER_CUBIC)
        t2, c2 = _ocr_image(big)
        if len(t2.strip()) > len(text.strip()) or (c2 or 0) > (conf or 0):
            text, conf = t2, c2
    if conf is None or conf < ORIENT_RETRY_CONF:
        # Yön tespiti emin değilse (ters/yan taranmış dekont: "PUSNN İZ TYHAQD…") diğer yönler denenir; en yüksek
        # güvenli okuma alınır. Yalnız kötü okunan sayfalarda ek maliyet.
        for r in (180, 90, 270):
            if r == rot:
                continue
            alt = rotate_clockwise(rotate_clockwise(img, (360 - rot) % 360), r)
            at = estimate_skew(alt)
            t3, c3 = _ocr_image(apply_deskew(alt, at))
            if (c3 or 0) > (conf or 0) + 10 and len(t3.strip()) >= 10:
                text, conf, rot, tilt = t3, c3, r, at
                if conf >= 70:
                    break
    return PageText(page_index=page_index, text=normalize_text(text), ocr_applied=True, ocr_confidence=conf,
                    rotation_applied=rot, deskew_angle=float(tilt))


def ocr_page(page) -> PageText:
    """Tek pymupdf sayfası için yön+eğiklik düzeltmeli OCR. PageText (page_index=page.number) döner."""
    return _ocr_goruntu(_ocr_render(page), page.number)


def ocr_image_bytes(data: bytes) -> str:
    """Tek bir görselin (PNG/JPEG/EMF dışı) OCR metni; Tesseract yoksa ya da okunamazsa ''."""
    import pymupdf

    if not tesseract_available():
        return ""
    try:
        with pymupdf.open(stream=data) as img_doc:
            pdf_bytes = img_doc.convert_to_pdf()
        with pymupdf.open("pdf", pdf_bytes) as pdf:
            return ocr_page(pdf[0]).text
    except Exception as exc:  # noqa: BLE001
        log.info("Görsel OCR'ı atlandı: %s", exc)
        return ""


# Kalıcı OCR önbelleği: aynı dosyanın (sha256) aynı sayfası, aynı OCR ayarlarıyla yeniden okunmaz. Dosya
# ``work_dir/ocr_onbellek`` altındadır (EKLE'nin kendi çalışma ağacı; indekslemeden hariç tutulur, dışarı gitmez).
OCR_ONBELLEK_SURUMU = f"1|{OCR_DPI}|{OCR_LANGS}|{MIN_TEXT_CHARS}|{ORIENT_RETRY_CONF}|{MAX_DESKEW}"


class _OcrOnbellek:
    """Tek belgenin (sha256) OCR sonuçları; yalnız OCR uygulanan sayfalar. Bozuk/uyumsuz dosya yok sayılır."""

    def __init__(self, work_dir: Path, sha: str) -> None:
        self.yol = Path(work_dir) / "ocr_onbellek" / f"{sha[:40]}.json"
        self.sayfalar: dict[int, dict] = {}
        self.degisti = False
        try:
            veri = json.loads(self.yol.read_text(encoding="utf-8"))
            if veri.get("surum") == OCR_ONBELLEK_SURUMU:
                self.sayfalar = {int(k): v for k, v in veri.get("sayfalar", {}).items()}
        except (OSError, ValueError, AttributeError, TypeError):
            self.sayfalar = {}

    def al(self, page_index: int) -> Optional[PageText]:
        v = self.sayfalar.get(page_index)
        if not v:
            return None
        try:
            return PageText(page_index=page_index, text=v["text"], ocr_applied=True,
                            ocr_confidence=v.get("ocr_confidence"), rotation_applied=int(v.get("rotation_applied", 0)),
                            deskew_angle=float(v.get("deskew_angle", 0.0)))
        except Exception:  # noqa: BLE001
            return None

    def koy(self, pt: PageText) -> None:
        self.sayfalar[pt.page_index] = {"text": pt.text, "ocr_confidence": pt.ocr_confidence,
                                        "rotation_applied": pt.rotation_applied, "deskew_angle": pt.deskew_angle}
        self.degisti = True

    def kaydet(self) -> None:
        if not self.degisti:
            return
        try:
            self.yol.parent.mkdir(parents=True, exist_ok=True)
            gecici = self.yol.with_suffix(f".{os.getpid()}.{threading.get_ident()}.tmp")
            gecici.write_text(json.dumps({"surum": OCR_ONBELLEK_SURUMU,
                                          "sayfalar": {str(k): v for k, v in sorted(self.sayfalar.items())}},
                                         ensure_ascii=False), encoding="utf-8")
            os.replace(gecici, self.yol)
            self.degisti = False
        except OSError as exc:
            log.info("OCR önbelleği yazılamadı: %s", exc)


def ocr_isci_sayisi() -> int:
    """OCR iş parçacığı sayısı: ``EKLE_OCR_ISCI`` ortam değişkeni, yoksa mantıksal çekirdeğin 3/4'ü (en çok 12; bu makinede 8→12 işçi sayfa başına 0,82→0,69 sn)."""
    ham = os.environ.get("EKLE_OCR_ISCI", "").strip()
    if ham.isdigit() and int(ham) >= 1:
        return min(int(ham), 32)
    return max(1, min(12, ((os.cpu_count() or 2) * 3) // 4))


class _OcrBaglam:
    """Tüm klasör boyunca paylaşılan OCR havuzu.

    Sayfa görüntüsü ANA iş parçacığında üretilir (PyMuPDF iş parçacığı güvenli değildir), Tesseract çağrıları
    (ayrı süreçler) havuzda paralel koşar; her Tesseract tek iş parçacıklı çalışır (``OMP_THREAD_LIMIT=1``) ki
    çok süreç çekirdekler için çekişmesin. Uçuştaki iş sayısı sınırlıdır: görüntüler bellekte birikmez.
    """

    def __init__(self, isci: int) -> None:
        self.isci = isci
        self._ex = None
        self._kapasite = threading.BoundedSemaphore(isci + 2)
        self._onceki_omp: Optional[str] = None
        self._omp_ayarlandi = False
        self.kuyruk: list["_BekleyenBelge"] = []
        self.bekleyen_idler: set[str] = set()

    def gonder(self, img, page_index: int):
        if self._ex is None:
            from concurrent.futures import ThreadPoolExecutor

            self._onceki_omp = os.environ.get("OMP_THREAD_LIMIT")
            os.environ["OMP_THREAD_LIMIT"] = "1"
            self._omp_ayarlandi = True
            self._ex = ThreadPoolExecutor(max_workers=self.isci, thread_name_prefix="ekle-ocr")
        self._kapasite.acquire()
        try:
            return self._ex.submit(self._calis, img, page_index)
        except BaseException:
            self._kapasite.release()
            raise

    def _calis(self, img, page_index: int) -> PageText:
        try:
            return _ocr_goruntu(img, page_index)
        finally:
            self._kapasite.release()

    def kapat(self, iptal: bool = False) -> None:
        if self._ex is not None:
            self._ex.shutdown(wait=not iptal, cancel_futures=iptal)
            self._ex = None
        if self._omp_ayarlandi:
            if self._onceki_omp is None:
                os.environ.pop("OMP_THREAD_LIMIT", None)
            else:
                os.environ["OMP_THREAD_LIMIT"] = self._onceki_omp
            self._omp_ayarlandi = False


def _extract_pages_basla(pdf_path: Path, ocr: bool, errors: list[str], baglam: Optional[_OcrBaglam] = None,
                         onbellek: Optional[_OcrOnbellek] = None) -> tuple[list, list]:
    """Sayfa metinlerini okur; OCR gereken sayfalar ``baglam`` varsa havuza GÖNDERİLİR (sonuç ``_extract_pages_bitir``'de).

    Döner: (sayfalar, bekleyenler). ``sayfalar`` bekleyen sayfa yerinde ``None`` taşır; ``bekleyenler`` =
    [(sıra, sayfa_no, yedek_metin, future)]. ``baglam`` yoksa OCR satır içi (eski davranış) yapılır.
    """
    import pymupdf

    pages: list = []
    bekleyen: list = []
    with pymupdf.open(str(pdf_path)) as pdf:
        if pdf.needs_pass:
            raise ValueError("PDF parola korumalı")
        can_ocr = ocr and tesseract_available()
        warned = False
        for page in pdf:
            text = normalize_text(page.get_text())
            metinsiz = len(text.strip()) < MIN_TEXT_CHARS
            # Not yalnız gerçekten okunacak bir şeyi olan sayfa için: boş ayraç sayfası taranmış belge değildir.
            if (metinsiz and ocr and not can_ocr and OCR_YOK_NOTU not in errors
                    and (page.get_images() or page.get_drawings())):
                errors.append(OCR_YOK_NOTU)
            if metinsiz and can_ocr:
                onbellekten = onbellek.al(page.number) if onbellek is not None else None
                if onbellekten is not None:
                    pages.append(onbellekten)
                    continue
                try:
                    if baglam is not None:
                        fut = baglam.gonder(_ocr_render(page), page.number)
                        bekleyen.append((len(pages), page.number, text, fut))
                        pages.append(None)
                    else:
                        sonuc = ocr_page(page)
                        if onbellek is not None:
                            onbellek.koy(sonuc)
                        pages.append(sonuc)
                    continue
                except Exception as exc:  # noqa: BLE001
                    if not warned:
                        errors.append(f"OCR hatası (sayfa {page.number + 1}): {exc}")
                        warned = True
            pages.append(PageText(page_index=page.number, text=text))
    return pages, bekleyen


def _extract_pages_bitir(pages: list, bekleyen: list, errors: list[str],
                         onbellek: Optional[_OcrOnbellek] = None) -> list[PageText]:
    """Havuzdaki OCR sonuçlarını toplar (hata olursa o sayfa metin katmanıyla kalır) ve önbelleği yazar."""
    warned = any(e.startswith("OCR hatası") for e in errors)
    for sira, page_no, text, fut in bekleyen:
        try:
            sonuc = fut.result()
            if onbellek is not None:
                onbellek.koy(sonuc)
            pages[sira] = sonuc
        except Exception as exc:  # noqa: BLE001
            if not warned:
                errors.append(f"OCR hatası (sayfa {page_no + 1}): {exc}")
                warned = True
            pages[sira] = PageText(page_index=page_no, text=text)
    if onbellek is not None:
        onbellek.kaydet()
    return pages


def _extract_pages(pdf_path: Path, ocr: bool, errors: list[str]) -> list[PageText]:
    pages, bekleyen = _extract_pages_basla(pdf_path, ocr, errors)
    return _extract_pages_bitir(pages, bekleyen, errors)


# --------------------------------------------------------------------------- #
# Arşiv / e-posta açma
# --------------------------------------------------------------------------- #


def _extract_zip(path: Path, dest: Path, errors: list[str]) -> list[Path]:
    out: list[Path] = []
    os.makedirs(_plat_dosya.erisim_yolu(dest), exist_ok=True)
    root = dest.resolve()
    total = 0
    with zipfile.ZipFile(path) as z:
        infos = z.infolist()
        if len(infos) > MAX_ZIP_ENTRIES:
            errors.append(f"ZIP çok fazla girdi içeriyor ({len(infos)}); ilk {MAX_ZIP_ENTRIES} işlendi")
            infos = infos[:MAX_ZIP_ENTRIES]
        for info in infos:
            if info.is_dir():
                continue
            parts = [p for p in info.filename.replace("\\", "/").split("/") if p]
            if not parts or any(p == ".." for p in parts) or info.filename.startswith(("/", "\\")) \
                    or re.match(r"^[A-Za-z]:", info.filename):
                errors.append(f"ZIP girdisi güvensiz yol nedeniyle atlandı: {info.filename}")
                continue
            if is_skipped(parts[-1]) or any(p.startswith("__MACOSX") for p in parts):
                continue
            if info.flag_bits & 0x1:
                errors.append(f"ZIP girdisi şifreli, atlandı: {info.filename}")
                continue
            if info.file_size > MAX_ZIP_FILE_BYTES or (
                    info.file_size > 10 * 1024 * 1024 and info.compress_size
                    and info.file_size / info.compress_size > MAX_ZIP_RATIO):
                errors.append(f"ZIP girdisi boyut/oran sınırını aştı, atlandı: {info.filename}")
                continue
            if total + info.file_size > MAX_ZIP_TOTAL_BYTES:
                errors.append("ZIP toplam açılmış boyut sınırı aşıldı; kalan girdiler atlandı")
                break
            target = _unique(dest.joinpath(*[_safe_name(p) for p in parts]))
            if root not in target.resolve().parents:
                errors.append(f"ZIP girdisi (zip-slip) atlandı: {info.filename}")
                continue
            os.makedirs(_plat_dosya.erisim_yolu(target.parent), exist_ok=True)
            written = 0
            try:
                with z.open(info) as src, open(_plat_dosya.erisim_yolu(target), "wb") as dst:
                    while True:
                        buf = src.read(1024 * 1024)
                        if not buf:
                            break
                        written += len(buf)
                        if written > MAX_ZIP_FILE_BYTES or total + written > MAX_ZIP_TOTAL_BYTES:
                            raise ValueError("açılmış boyut sınırı aşıldı")
                        dst.write(buf)
            except Exception as exc:  # noqa: BLE001
                Path(_plat_dosya.erisim_yolu(target)).unlink(missing_ok=True)
                errors.append(f"ZIP girdisi açılamadı ({info.filename}): {exc}")
                continue
            total += written
            out.append(target)
    if not out and not errors:
        errors.append(ZIP_BOS_NOTU)
    return out


def _html_to_text(html: str) -> str:
    html = re.sub(r"(?is)<(script|style).*?</\1>", " ", html)
    html = re.sub(r"(?i)<br\s*/?>|</p>|</div>|</tr>", "\n", html)
    import html as _h

    return _h.unescape(re.sub(r"(?s)<[^>]+>", " ", html))


def _extract_eml(path: Path, dest: Path, errors: list[str]) -> tuple[str, list[Path]]:
    with open(path, "rb") as f:
        msg = email.message_from_binary_file(f, policy=policy.default)
    header = "\n".join(f"{k}: {msg.get(k, '')}" for k in ("From", "To", "Date", "Subject") if msg.get(k))
    body_part = msg.get_body(preferencelist=("plain", "html"))
    body = ""
    if body_part is not None:
        try:
            body = body_part.get_content()
            if body_part.get_content_type() == "text/html":
                body = _html_to_text(body)
        except Exception as exc:  # noqa: BLE001
            errors.append(f"E-posta gövdesi okunamadı: {exc}")
    files: list[Path] = []
    os.makedirs(_plat_dosya.erisim_yolu(dest), exist_ok=True)
    total = 0
    for part in msg.iter_attachments():
        name = _safe_name(part.get_filename() or "ek")
        try:
            data = part.get_payload(decode=True)
            if data is None:          # iletilmiş ileti (message/rfc822) vb.
                errors.append(f"E-posta eki açılamadı ({name}): içerik alınamadı")
                continue
            if len(data) > MAX_ZIP_FILE_BYTES or total + len(data) > MAX_ZIP_TOTAL_BYTES:
                errors.append(f"{EPOSTA_BOYUT_NOTU}{name}")
                continue
            total += len(data)
            if is_skipped(name):
                continue
            target = _unique(dest / name)
            Path(_plat_dosya.erisim_yolu(target)).write_bytes(data)
            files.append(target)
        except Exception as exc:  # noqa: BLE001
            errors.append(f"E-posta eki açılamadı ({name}): {exc}")
    return normalize_text(f"{header}\n\n{body}".strip()), files


def _extract_msg(path: Path, dest: Path, errors: list[str]) -> tuple[str, list[Path]]:
    import extract_msg

    files: list[Path] = []
    os.makedirs(_plat_dosya.erisim_yolu(dest), exist_ok=True)
    m = extract_msg.Message(str(path))
    try:
        header = "\n".join(f"{k}: {v}" for k, v in (("From", m.sender), ("To", m.to), ("Date", m.date),
                                                    ("Subject", m.subject)) if v)
        body = m.body or ""
        for att in m.attachments:
            name = _safe_name(getattr(att, "longFilename", None) or getattr(att, "shortFilename", None) or "ek")
            try:
                data = att.data
                if not isinstance(data, (bytes, bytearray)):   # gömülü mesaj vb.
                    errors.append(f"MSG eki açılamadı ({name}): içerik alınamadı")
                    continue
                if is_skipped(name):
                    continue
                if len(data) > MAX_ZIP_FILE_BYTES:
                    errors.append(f"{EPOSTA_BOYUT_NOTU}{name}")
                    continue
                target = _unique(dest / name)
                Path(_plat_dosya.erisim_yolu(target)).write_bytes(bytes(data))
                files.append(target)
            except Exception as exc:  # noqa: BLE001
                errors.append(f"MSG eki açılamadı ({name}): {exc}")
    finally:
        try:
            m.close()
        except Exception:  # noqa: BLE001
            pass
    return normalize_text(f"{header}\n\n{body}".strip()), files


# --------------------------------------------------------------------------- #
# Ana akış
# --------------------------------------------------------------------------- #


class _BekleyenBelge:
    """OCR sonuçları havuzdan beklenen belge: tamamlanınca sayfaları/dili doldurulur."""

    def __init__(self, doc: ClientDocument, pages: list, bekleyen: list, errs: list[str],
                 onbellek: Optional[_OcrOnbellek], started: float) -> None:
        self.doc, self.pages, self.bekleyen, self.errs = doc, pages, bekleyen, errs
        self.onbellek, self.started = onbellek, started

    def hazir(self) -> bool:
        return all(f.done() for _, _, _, f in self.bekleyen)

    def tamamla(self) -> None:
        doc = self.doc
        try:
            pages = _extract_pages_bitir(self.pages, self.bekleyen, self.errs, self.onbellek)
            doc.errors.extend(self.errs)
            doc.pages = pages
            doc.page_count = len(pages)
            doc.language = detect_language("\n".join(p.text for p in pages))
        except Exception as exc:  # noqa: BLE001
            log.warning("Dosya işlenemedi %s: %s", doc.path, exc)
            doc.errors.append(f"İşlenemedi: {exc}")
        _tarandi_logla(doc, self.started)


def _tarandi_logla(doc: ClientDocument, started: float) -> None:
    ocr_pages = sum(1 for p in doc.pages if p.ocr_applied)
    log.info("Tarandı: %s — %d sayfa%s, dil %s, %.1f sn", doc.original_name, doc.page_count,
             f" ({ocr_pages} sayfada OCR)" if ocr_pages else "", doc.language, time.perf_counter() - started)


def _index_file(path: Path, work_dir: Path, parent_id: Optional[str], ocr: bool, depth: int,
                out: list[ClientDocument], baglam: Optional[_OcrBaglam] = None,
                sorunlar: Optional[list[str]] = None) -> None:
    ftype = file_type_for(path)
    if ftype is None:
        return
    ad = path.name
    gunluk_maske.belge_adi_kaydet(ad)            # ZIP/e-posta içinden çıkanlar da buradan geçer
    if _plat_dosya.uzun_mu(path):
        try:
            path = _plat_dosya.kisa_kopya(path, work_dir)   # sonrası kısa adlı kopyadan; ad özgün kalır
        except OSError as exc:
            log.warning("Uzun yoldaki dosya kopyalanamadı %s: %s", ad, type(exc).__name__)
            if sorunlar is not None:
                sorunlar.append(ad)
            return
    try:
        doc = ClientDocument(path=path, original_name=_plat_dosya.ad_metni(ad), file_type=ftype, sha256=_sha256(path),
                             size_bytes=path.stat().st_size, parent_id=parent_id)
    except Exception as exc:  # noqa: BLE001
        log.warning("Dosya okunamadı %s: %s", path, exc)
        if sorunlar is not None:
            sorunlar.append(ad)
        try:
            out.append(ClientDocument(path=path, original_name=_plat_dosya.ad_metni(ad), file_type=ftype, sha256="",
                                      size_bytes=0, parent_id=parent_id, errors=[f"Okunamadı: {exc}"]))
        except Exception:  # noqa: BLE001
            pass
        return
    out.append(doc)
    children: list[Path] = []
    started = time.perf_counter()
    ertelendi = False   # OCR sonuçları havuzdan beklenen belge: "Tarandı" günlüğü tamamlanınca yazılır
    try:
        if ftype in (FileType.PDF, FileType.UDF, FileType.IMAGE, *GORUNUMLU_BICIMLER):
            pdf = ensure_pdf(doc, work_dir)
            errs: list[str] = []
            # docx artık görünümlü çevrilir: düz metinli eski sayfaların OCR kaydı kullanılmasın
            ocr_anahtari = (hashlib.sha256((doc.sha256 + DONUSUM_SURUMU).encode()).hexdigest()
                            if ftype == FileType.DOCX and doc.sha256 else doc.sha256)
            onbellek = _OcrOnbellek(work_dir, ocr_anahtari) if (ocr and doc.sha256) else None
            pages, bekleyen = _extract_pages_basla(pdf, ocr, errs, baglam, onbellek)
            if bekleyen and baglam is not None:
                baglam.kuyruk.append(_BekleyenBelge(doc, pages, bekleyen, errs, onbellek, started))
                baglam.bekleyen_idler.add(doc.id)
                ertelendi = True
            else:
                pages = _extract_pages_bitir(pages, bekleyen, errs, onbellek)
                doc.errors.extend(errs)
                doc.pages = pages
                doc.page_count = len(pages)
                doc.language = detect_language("\n".join(p.text for p in pages))
        elif ftype == FileType.ZIP:
            errs = []
            if depth >= MAX_DEPTH:
                errs.append(ZIP_DERIN_NOTU)
            else:
                children = _extract_zip(path, Path(work_dir) / "extracted" / doc.id, errs)
            doc.errors.extend(errs)
        elif ftype in (FileType.EML, FileType.MSG):
            errs = []
            dest = Path(work_dir) / "extracted" / doc.id
            if ftype == FileType.EML:
                body, files = _extract_eml(path, dest, errs)
            else:
                body, files = _extract_msg(path, dest, errs)
            doc.errors.extend(errs)
            # E-postanın kendisi de delildir: başlık + gövde PDF'e işlenir, sayfa taşıyan belge olur
            out_pdf = pdf_path_for(doc, work_dir)
            _text_to_pdf(body or "(boş e-posta)", out_pdf)
            doc.pages = _extract_pages(out_pdf, False, errs)
            doc.page_count = len(doc.pages)
            doc.language = detect_language(body)
            ekler = [f for f in files if not _is_inline_image(f)]
            if depth < MAX_DEPTH:
                children = ekler
            else:
                doc.errors.extend(f"{EPOSTA_DERIN_NOTU}{f.name}" for f in ekler)
    except Exception as exc:  # noqa: BLE001
        log.warning("Dosya işlenemedi %s: %s", path, exc)
        doc.errors.append(f"İşlenemedi: {exc}")
    if not ertelendi:
        _tarandi_logla(doc, started)
    for child in sorted(children, key=lambda p: str(p).lower()):
        if is_skipped(child.name):
            continue
        if file_type_for(child) is None and child.suffix.lower() not in _IMZA_UZANTILARI:
            doc.errors.append(f"{ZIP_TUR_NOTU if ftype == FileType.ZIP else EPOSTA_TUR_NOTU}{child.name}")
        _index_file(child, work_dir, doc.id, ocr, depth + 1, out, baglam, sorunlar)


def index_client_folder(folder: Path, work_dir: Path, ocr: bool = True,
                        progress: Optional[Callable[[int, int, str], None]] = None,
                        haric: Optional[Callable[[Path], bool]] = None,
                        sorunlar: Optional[list[str]] = None) -> list[ClientDocument]:
    """Klasörü özyinelemeli tarar; ZIP/EML/MSG içeriklerini work_dir altına açıp çocuk belge olarak ekler.

    Tek dosyadaki hata taramayı durdurmaz; ``ClientDocument.errors``'a yazılır.
    ``progress(i, n, dosya_adı)`` her üst düzey dosya bittiğinde çağrılır.
    ``haric(yol)`` True dönen klasörler yürüyüşte budanır, dosyalar indekslenmez (ör. EKLE'nin
    kendi çıktı ağacı — KUSUR-23). Varsayılan ``None``: hiçbir şey dışlanmaz (davranış eskisi gibi).
    ``sorunlar`` verilirse açılamayan klasör ve dosyaların adları eklenir.
    """
    folder, work_dir = Path(folder), Path(work_dir)
    gunluk_maske.klasor_kaydet(folder)
    work_dir.mkdir(parents=True, exist_ok=True)
    files: list[Path] = []
    for dirpath, dirnames, filenames in _yuru(folder, sorunlar):
        dirnames[:] = sorted(d for d in dirnames
                             if not is_skipped(d) and not (haric and haric(dirpath / d)))
        files += [dirpath / fn for fn in sorted(filenames, key=str.lower)
                  if not is_skipped(fn) and not (haric and haric(dirpath / fn))]
    docs: list[ClientDocument] = []
    isci = ocr_isci_sayisi()
    baglam = _OcrBaglam(isci) if (ocr and isci > 1 and tesseract_available()) else None
    ust: list[tuple[int, str, int, int]] = []   # (sıra, ad, docs başlangıç, docs son) — ilerleme sırası

    def ilerleme_ver() -> None:
        """Dosyanın tüm belgeleri (OCR dahil) tamamlandıysa ilerleme bildirilir; sıra korunur."""
        while ust:
            i, ad, bas, son = ust[0]
            if baglam is not None and any(d.id in baglam.bekleyen_idler for d in docs[bas:son]):
                return
            ust.pop(0)
            if progress:
                progress(i, len(files), ad)

    def bitenleri_tamamla(hepsi: bool) -> None:
        if baglam is None:
            return
        while baglam.kuyruk:
            hazir = next((b for b in baglam.kuyruk if b.hazir()), None)
            if hazir is None:
                if not hepsi:
                    return
                hazir = baglam.kuyruk[0]
            baglam.kuyruk.remove(hazir)
            hazir.tamamla()
            baglam.bekleyen_idler.discard(hazir.doc.id)
            ilerleme_ver()

    try:
        with legacy_petition.word_oturumu():    # .docx/.doc/.odt/.rtf için tek Word; çıkışta (iptal dahil) kapanır
            for i, path in enumerate(files, 1):
                bas = len(docs)
                _index_file(path, work_dir, None, ocr, 0, docs, baglam, sorunlar)
                ust.append((i, path.name, bas, len(docs)))
                bitenleri_tamamla(False)
                ilerleme_ver()
        bitenleri_tamamla(True)
        ilerleme_ver()
    except BaseException:
        if baglam is not None:
            baglam.kapat(iptal=True)
        raise
    finally:
        if baglam is not None:
            baglam.kapat()
    return docs


# --------------------------------------------------------------------------- #
# Okunamayan içerik (``ClientDocument.errors``'tan; kayıtlı davada da yeniden hesaplanır)
# --------------------------------------------------------------------------- #


class Okunamayan(NamedTuple):
    ad: str                      # ekranda gösterilecek ad
    neden: str                   # sade Türkçe neden; hata metni, yol ya da istisna TAŞIMAZ
    belge_no: Optional[int]      # belge listesindeki sıra (1 tabanlı); arşiv/e-posta içi girdide None
    kismen: bool = False         # True: belge eklerde, yalnız bir bölümü okunamadı


#: Not kalıbı -> neden. 1. grup arşiv/e-posta içindeki girdinin adıdır.
_GIRDI_KALIPLARI = [(re.compile(k), n) for k, n in (
    (r"^ZIP girdisi şifreli, atlandı: (.+)$", "parolalı"),
    (r"^ZIP girdisi boyut/oran sınırını aştı, atlandı: (.+)$", "çok büyük"),
    (r"^ZIP girdisi güvensiz yol nedeniyle atlandı: (.+)$", "okunamadı"),
    (r"^ZIP girdisi \(zip-slip\) atlandı: (.+)$", "okunamadı"),
    (r"^ZIP girdisi açılamadı \((.+?)\): ", "okunamadı"),
    (r"^(?:E-posta|MSG) eki açılamadı \((.+?)\): ", "okunamadı"),
    (re.escape(EPOSTA_BOYUT_NOTU) + "(.+)$", "çok büyük"),
    (re.escape(EPOSTA_DERIN_NOTU) + "(.+)$", "okunamadı"),
    (re.escape(ZIP_TUR_NOTU) + "(.+)$", "desteklenmeyen tür"),
    (re.escape(EPOSTA_TUR_NOTU) + "(.+)$", "desteklenmeyen tür"),
)]
_KISMI_KALIPLARI = (
    ("OCR hatası", "bazı sayfaları okunamadı"),
    ("E-posta gövdesi okunamadı", "e-posta metni okunamadı"),
    ("ZIP çok fazla girdi", "bazı dosyaları alınmadı"),
    ("ZIP toplam açılmış boyut", "bazı dosyaları alınmadı"),
)


def _okunamama_nedeni(doc: ClientDocument) -> Optional[str]:
    """Belgenin tamamı eklere giremiyorsa nedeni; girebiliyorsa None."""
    hatalar = doc.errors
    if any(h.startswith("Okunamadı:") for h in hatalar):
        return "okunamadı"
    islenemedi = [h for h in hatalar if h.startswith("İşlenemedi:")]
    if doc.file_type == FileType.ZIP:        # arşivin kendi sayfası yoktur
        if not islenemedi and ZIP_BOS_NOTU not in hatalar and ZIP_DERIN_NOTU not in hatalar:
            return None
    elif doc.page_count:
        return None
    if doc.size_bytes == 0 or ZIP_BOS_NOTU in hatalar:
        return "boş dosya"
    if any("parola korumalı" in h for h in islenemedi):
        return "parolalı"
    if any("Permission denied" in h or "WinError" in h for h in islenemedi) or any("derinlik" in h for h in hatalar):
        return "okunamadı"
    return "bozuk"


def okunamayanlar(docs: list[ClientDocument]) -> list[Okunamayan]:
    """Eklere giremeyen belgeler, arşiv/e-posta içinde atlanan girdiler ve kısmen okunanlar (belge sırasıyla)."""
    out: list[Okunamayan] = []
    for no, doc in enumerate(docs, 1):
        neden = _okunamama_nedeni(doc)
        if neden:
            out.append(Okunamayan(doc.original_name, neden, no))
        for hata in doc.errors:
            for kalip, girdi_nedeni in _GIRDI_KALIPLARI:
                m = kalip.match(hata)
                if m:
                    girdi = m.group(1).replace("\\", "/").rstrip("/").rsplit("/", 1)[-1]
                    out.append(Okunamayan(f"{doc.original_name} içindeki {girdi}", girdi_nedeni, None))
                    break
            else:
                kismi = next((n for bas, n in _KISMI_KALIPLARI if hata.startswith(bas)), None)
                if kismi and not neden:
                    out.append(Okunamayan(doc.original_name, kismi, no, True))
    return out


def yazisi_okunamayanlar(docs: list[ClientDocument]) -> list[ClientDocument]:
    """Yazı tanıma olmadığı için metinsiz sayfası okunamayan belgeler.

    Not tek başına yetmez: eski oturumlarda her PDF'e yazılmıştır; sayfaların kendisine de bakılır."""
    return [d for d in docs if OCR_YOK_NOTU in d.errors
            and any(len(p.text.strip()) < MIN_TEXT_CHARS and not p.ocr_applied for p in d.pages)]


def find_unsupported_files(folder: Path) -> list[Path]:
    """Klasördeki desteklenmeyen türde dosyaları listeler (indekse alınmayanlar).

    ``index_client_folder`` ile AYNI yürüyüş ve ``is_skipped`` filtresi kullanılır; yalnız
    ``file_type_for`` sonucu ``None`` olan dosyalar döner (ör. .xlsx, .heic). Sıra, indekslemedeki
    yürüyüş sırasıyla aynıdır. Fonksiyon dosya içeriğini okumaz, belge üretmez.
    """
    folder = Path(folder)
    out: list[Path] = []
    for dirpath, dirnames, filenames in _yuru(folder):
        dirnames[:] = sorted(d for d in dirnames if not is_skipped(d))
        for fn in sorted(filenames, key=str.lower):
            if is_skipped(fn):
                continue
            path = dirpath / fn
            if file_type_for(path) is None:
                out.append(path)
    return out


def find_duplicate_groups(docs: list[ClientDocument]) -> list[list[ClientDocument]]:
    """Birebir aynı (aynı ``sha256`` ve ``size_bytes > 0``) belgeleri gruplar.

    Saf fonksiyondur: dosya okumaz, yeni belge üretmez, belgeleri değiştirmez. Giriş sırası korunur
    (hem gruplar hem grup içi üyeler girişteki sırayla gelir); yalnız 2+ üyeli gruplar döner.
    ``sha256`` boş olan (okunamayan) ya da 0 baytlık belgeler gruplanmaz.
    """
    gruplar: dict[tuple[str, int], list[ClientDocument]] = {}
    for doc in docs:
        if not doc.sha256 or doc.size_bytes <= 0:
            continue
        gruplar.setdefault((doc.sha256, doc.size_bytes), []).append(doc)
    return [uyeler for uyeler in gruplar.values() if len(uyeler) >= 2]


def cleanup_work_dir(work_dir: Path) -> None:
    shutil.rmtree(_plat_dosya.erisim_yolu(work_dir), ignore_errors=True)


