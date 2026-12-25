"""UYAP (N Ek - M MB) paketleme: ekleri en fazla N dosyaya, her biri M MB altında olacak şekilde
sırayı bozmadan birleştirir; gerekirse büyük eki sayfa sınırından böler; yalnızca zorunluysa
kademeli kayıplı görüntü sıkıştırması uygular.

Performans: bölme ve paketleme, sayfa başına bir kez hesaplanan bayt TAHMİNLERİYLE yapılır (içerik akışları +
görseller; paylaşılan görsel bir kez sayılır). Gerçek ölçüm (``tobytes(garbage=3, deflate=True)``, kayıpsız) yalnızca
oluşacak son dosyalar için yapılır; tahmin yanılmışsa son birim sonraki dosyaya kaydırılıp yeniden ölçülür.
(İlk sürüm her olası birleşimi kaydedip ölçüyordu: 250 sayfalık 18 MB'lık ekte dakikalar sürüyordu.)
"""

from __future__ import annotations

import logging
import os
import re
from collections import OrderedDict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

import pymupdf

from src import gunluk_maske
from src.models.schemas import ExportConfig, ExportPlan, ExportPlanItem, ExportResult, PackedFileInfo
from src.pdf_engine import translator_stamper as ts
from src.pdf_engine import uyap_exporter as ux

log = logging.getLogger(__name__)

TIERS = (200, 150, 110)  # kademe 1..3 hedef dpi
JPEG_QUALITY = 75


SAVE_OPTS = dict(garbage=3, deflate=True)
YEDEK_EKI = ".tmp.eski"   # üzerine yazılan önceki çıktının geçici yedeği (D10 / KUSUR-12)
# 12.11 kararı: paket çıktısı alt klasör açmadan DOĞRUDAN çıktı klasörüne yazılır. Klasörde kullanıcının başka
# dosyaları olabileceğinden, EKLE'nin kendi çıktıları PDF üst verisindeki işaretle ("keywords") tanınır: bir dosya
# yalnız ad kalıbına UYUYORSA VE işaretiyse (EKLE ürettiyse) üzerine yazılır / eski tur olarak silinir.
ISARET_EK = "EKLE-UYAP-EK"
ISARET_DILEKCE = "EKLE-UYAP-DILEKCE"
PAKET_AD_KALIBI = re.compile(r"^\d{1,3}_.+\.pdf$", re.IGNORECASE)   # "1_EK-1_Sozlesme.pdf", "2_EK-5_EK-8.pdf"
PAGE_OVERHEAD = 1500      # sayfa sözlüğü vb. tahmini sabit maliyet (bayt)
FILE_OVERHEAD = 4_000     # dosya başına (yer imleri, ara kapak) tahmini sabit maliyet
EST_MARGIN = 1.02         # tahmin payı


def _measure(doc: pymupdf.Document) -> int:
    return len(doc.tobytes(**SAVE_OPTS))


def _page_costs(doc: pymupdf.Document) -> list[int]:
    """Sayfa başına tahmini bayt: içerik akışları + ilk kez görülen görseller (ve maskeleri)."""
    seen: set[int] = set()
    costs: list[int] = []
    for page in doc:
        c = PAGE_OVERHEAD
        for x in page.get_contents():
            try:
                c += len(doc.xref_stream_raw(x) or b"")
            except Exception:  # noqa: BLE001
                pass
        for img in page.get_images(full=True):
            for x in (img[0], img[1]):
                if x and x not in seen:
                    seen.add(x)
                    try:
                        c += len(doc.xref_stream_raw(x) or b"")
                    except Exception:  # noqa: BLE001
                        pass
        costs.append(c)
    return costs


def _has_images(doc: pymupdf.Document) -> bool:
    return any(doc[i].get_images() for i in range(len(doc)))


@dataclass
class _Unit:
    annex: int
    title: str
    items: list[ExportPlanItem]
    doc: pymupdf.Document
    size: int
    part: int = 0       # 0: ekin tamamı; k>=1: k. bölüm
    n_parts: int = 1

    @property
    def etiket(self) -> str:
        """Görünen ek etiketi: "EK-N" ya da dilekçedeki yabancı/tahkim etiketi (P4: "Exhibit C-1")."""
        return ux.etiket_of(self.items) if self.items else f"EK-{self.annex}"

    @property
    def display(self) -> str:
        return self.etiket if not self.part else f"{self.etiket} ({self.part}. Bölüm)"

    @property
    def token(self) -> str:
        ad = ux.etiket_dosya_adi(self.etiket)
        return ad if not self.part else f"{ad}_{self.part}.Bolum"

    @property
    def bookmark(self) -> str:
        if self.items and self.items[0].annex_label and self.title.strip() == self.items[0].annex_label:
            return self.display
        return f"{self.display} — {self.title}"


@dataclass
class _Packed:
    units: list[_Unit]
    data: bytes
    pages: int


@dataclass
class _Annex:
    number: int
    title: str
    items: list[ExportPlanItem]
    base: pymupdf.Document
    raw_size: int
    has_images: bool
    docs: dict[int, pymupdf.Document] = field(default_factory=dict)  # kademe -> belge


def _estimate(costs: list[int], a: int, b: int) -> int:
    return int((sum(costs[a:b + 1]) + FILE_OVERHEAD) * EST_MARGIN)


def _range_size(src: pymupdf.Document, a: int, b: int) -> int:
    d = pymupdf.open()
    try:
        d.insert_pdf(src, from_page=a, to_page=b)
        return _measure(d)
    finally:
        d.close()


def _split_ranges(src: pymupdf.Document, costs: list[int], safe: int) -> list[tuple[int, int, int]]:
    """Sayfa sınırından en az parçaya böler. Tahmin başlangıç noktasıdır; her parça gerçekten ölçülür ve
    sınıra kadar sayfa sayfa genişletilir/daraltılır (parça başına birkaç ölçüm). [(a, b, bayt)]"""
    n = len(costs)
    out: list[tuple[int, int, int]] = []
    a = 0
    while a < n:
        b, acc = a, FILE_OVERHEAD + costs[a]
        while b + 1 < n and (acc + costs[b + 1]) * EST_MARGIN <= safe:
            b += 1
            acc += costs[b]
        size = _range_size(src, a, b)
        while size > safe and b > a:          # tahmin iyimserdi: daralt
            b -= 1
            size = _range_size(src, a, b)
        while b + 1 < n:                      # tahmin kötümserdi: genişlet
            nxt = _range_size(src, a, b + 1)
            if nxt > safe:
                break
            b, size = b + 1, nxt
        out.append((a, b, size))
        a = b + 1
    return out


def _annex_units(an: _Annex, level: int, safe: int, cfg: ExportConfig) -> list[_Unit]:
    doc = _doc_at_level(an, level)
    # Ek (bu kademede) bir kez gerçekten ölçülür; sayfa tahminleri gerçek boyuta ölçeklenir.
    size = _measure(doc)
    if size <= safe:
        return [_Unit(an.number, an.title, an.items, doc, size)]
    raw = _page_costs(doc)
    scale = size / max(sum(raw), 1)
    costs = [int(c * scale) for c in raw]
    ranges = _split_ranges(doc, costs, safe)
    if len(ranges) == 1:
        return [_Unit(an.number, an.title, an.items, doc, size)]
    units = []
    for k, (a, b, s) in enumerate(ranges, 1):
        d = pymupdf.open()
        d.insert_pdf(doc, from_page=a, to_page=b)
        units.append(_Unit(an.number, an.title, an.items, d, s, part=k, n_parts=len(ranges)))
    return units


def _doc_at_level(an: _Annex, level: int) -> pymupdf.Document:
    if level == 0:
        return an.base
    d = an.docs.get(level)
    if d is not None:
        return d
    d = pymupdf.open(stream=an.base.tobytes(**SAVE_OPTS), filetype="pdf")
    dpi = TIERS[level - 1]
    d.rewrite_images(dpi_threshold=dpi + 10, dpi_target=dpi, quality=JPEG_QUALITY)
    an.docs[level] = d
    return d


def _build_file(units: list[_Unit]) -> tuple[pymupdf.Document, bytes]:
    """Birden fazla birim varsa her birimin önüne ara kapak; her birim için bir yer imi."""
    doc = pymupdf.open()
    outline: list[list] = []
    covers = len(units) > 1
    for u in units:
        if covers:
            fr = pymupdf.open()
            title = u.title if not u.part else f"{u.title} ({u.part}. Bölüm)"
            ux._draw_cover(fr.new_page(width=ux._A4.width, height=ux._A4.height), u.annex, title, u.items)
            ts.finalize_fonts(fr)
            outline.append([1, u.bookmark, len(doc) + 1])
            doc.insert_pdf(fr)
            fr.close()
        else:
            outline.append([1, u.bookmark, len(doc) + 1])
        doc.insert_pdf(u.doc)
    doc.set_toc(outline)
    doc.set_metadata({"producer": "EKLE", "creator": "EKLE", "keywords": ISARET_EK})
    return doc, doc.tobytes(**SAVE_OPTS)


def _group(units: list[_Unit], safe: int) -> list[list[_Unit]]:
    """Tahmini boyutlarla, sırayı bozmadan ardışık gruplama (açgözlü = en az dosya)."""
    groups: list[list[_Unit]] = []
    cur: list[_Unit] = []
    acc = 0
    for u in units:
        if cur and acc + u.size > safe:
            groups.append(cur)
            cur, acc = [], 0
        cur.append(u)
        acc += u.size
    if cur:
        groups.append(cur)
    return groups


def _pack(units: list[_Unit], safe: int, estimate_only: bool = False,
          cancel: Optional[object] = None) -> list[_Packed]:
    """Önce tahminle grupla; sonra her grubu bir kez gerçekten oluşturup ölç. Tahmin yanılıp grup sınırı
    aşarsa son birimi sonraki gruba kaydır (tek birimlik grup sınırı aşıyorsa olduğu gibi kalır).

    ``cancel`` (KARAR K4 / D2): her dosya oluşturulmadan ÖNCE ve oluşturulduktan SONRA iptal denetlenir;
    iptalde token'ın kendi hata türü (``Cancelled``) yukarı fırlar."""
    groups = _group(units, safe)
    if estimate_only:
        return [_Packed(g, b"", 0) for g in groups]
    files: list[_Packed] = []
    i = 0
    while i < len(groups):
        ux._iptal_kontrol(cancel)
        g = groups[i]
        d, data = _build_file(g)
        pages = len(d)
        d.close()
        ux._iptal_kontrol(cancel)
        if len(data) > safe and len(g) > 1:
            last = g.pop()
            if i + 1 < len(groups):
                groups[i + 1].insert(0, last)
            else:
                groups.append([last])
            continue  # aynı grubu bir birim eksik yeniden ölç
        files.append(_Packed(g, data, pages))
        i += 1
    return files


def _file_name(order: int, units: list[_Unit]) -> str:
    ad = _dosya_adi_kur(order, units)
    gunluk_maske.belge_adi_kaydet(ad)            # ek başlığından türer: günlükte etiket görünür
    return ad


def _dosya_adi_kur(order: int, units: list[_Unit]) -> str:
    if len(units) == 1:
        u = units[0]
        ayni_etiket = bool(u.items and u.items[0].annex_label and u.title.strip() == u.items[0].annex_label)
        tail = u.token if (u.part or ayni_etiket) else f"{u.token}_{ux.slugify(u.title)}"
        # bölüm adı: 1_EK-1_1.Bolum.pdf
        return f"{order}_{tail}.pdf"
    return f"{order}_{units[0].token}_{units[-1].token}.pdf"


def _atomik_yaz(path: Path, veri: bytes, gecici: list[Path]) -> None:
    """Çıktıyı önce ``<ad>.tmp`` dosyasına yazıp ``os.replace`` ile atomik yerine koyar (D3 kuralı).

    Hedefte önceki turdan geçerli bir çıktı varsa (D10 / KUSUR-12) dosya SİLİNMEZ: ``<ad>.tmp.eski``
    yedeğine taşınır, yeni dosya yerine konur; yedeğin kendisi başarılı yazım sonunda geçici
    temizliğiyle silinir, iptal/hata halinde ``_onceki_ciktiyi_geri_koy`` yedeği geri koyar.

    Geçici yollar (``.tmp`` ve ``.tmp.eski``) ``gecici`` listesine eklenir; iptal/hata halinde
    yalnız bu çalıştırmanın geçici dosyaları silinir (klasördeki kullanıcı dosyalarına dokunulmaz).
    """
    tmp = path.with_name(path.name + ".tmp")
    gecici.append(tmp)
    tmp.write_bytes(veri)
    if path.exists():
        yedek = path.with_name(path.name + YEDEK_EKI)
        os.replace(path, yedek)      # önceki geçerli çıktı yedeğe (iptalde geri konur)
        gecici.append(yedek)
    os.replace(tmp, path)


def _onceki_ciktiyi_geri_koy(yazilanlar: list[Path], gecici: list[Path]) -> None:
    """Yarım kalan yazımı geri alır (D10 / KUSUR-12, D15 / KUSUR-16).

    İptal OLSUN OLMAZIN (OSError gibi her istisnada) çağrılır: üzerine yazılmış her çıktının
    önceki geçerli hali ``.tmp.eski`` yedeğinden GERİ KONUR — yazım yarıda kalmış (yedeklenmiş
    ama yeni içerik yerine konmuş) çıktılar için de yedek geri konur. Yedeği olmayan, bu
    çalıştırmada yeni oluşturulmuş çıktılar silinir. Böylece klasör, çalışma öncesi hâline döner.
    """
    yedekler: dict[Path, Path] = {}
    for g in (Path(x) for x in gecici if str(x).endswith(YEDEK_EKI)):
        yedekler[g.with_name(g.name[: -len(YEDEK_EKI)])] = g
    for hedef, yedek in yedekler.items():
        try:
            if yedek.exists():
                os.replace(yedek, hedef)      # önceki geçerli hal her durumda geri konur
        except OSError:  # pragma: no cover - kilitli dosya
            log.warning("Yedek geri konamadı: %s", yedek)
    for p in yazilanlar:
        p = Path(p)
        if p in yedekler:                     # önceki hali geri kondu: dokunma
            continue
        try:
            p.unlink(missing_ok=True)         # bu çalıştırmanın yeni çıktısı
        except OSError:  # pragma: no cover - kilitli dosya
            log.warning("Yarım çıktı silinemedi: %s", p)


def _gecici_temizle(yollar: "list[Path]") -> None:
    """Verilen yolları sessizce siler (yalnız bu çalıştırmanın ürettiği yollar için çağrılır)."""
    for p in yollar:
        try:
            Path(p).unlink(missing_ok=True)
        except OSError:  # pragma: no cover - kilitli dosya
            log.warning("Geçici/yarım dosya silinemedi: %s", p)


def isaretli_mi(path: Path, isaret: str) -> bool:
    """Dosya, EKLE'nin ürettiği ``isaret`` etiketli bir PDF mi? (üst veri ``keywords``; okunamazsa False)."""
    try:
        with pymupdf.open(path) as d:
            return isaret in ((d.metadata or {}).get("keywords") or "")
    except Exception:  # noqa: BLE001 - bozuk/kilitli/PDF olmayan dosya: bizim değil
        return False


def paket_cikti_dosyasi_mi(path: Path) -> bool:
    """``<n>_...pdf`` kalıbında VE EKLE'nin UYAP paketi olarak işaretlediği dosya mı? (kullanıcı dosyası değil)"""
    p = Path(path)
    return bool(PAKET_AD_KALIBI.match(p.name)) and p.is_file() and isaretli_mi(p, ISARET_EK)


def dilekce_cikti_adi(etiket: str) -> str:
    """Dilekçenin çıktı klasöründeki ayrı dosya adı: dilekçenin kendi adından türetilir (Türkçe karakter/uzunluk
    güvenli, ``Dilek...`` ile başlar). ``Dilekce.docx`` -> ``Dilekce.pdf``; ``Dava metni.docx`` -> ``Dilekce_Dava_metni.pdf``."""
    govde = ux.slugify(Path(str(etiket or "")).stem, max_len=40) if etiket else ""
    if not govde or govde == "Ek":      # slugify boşta "Ek" döner: dilekçe adı yok
        return "Dilekce.pdf"
    if govde.casefold().startswith("dilek"):
        return f"{govde}.pdf"
    return f"Dilekce_{govde}.pdf"


def _ayni_dosya(a: Path, b: Path) -> bool:
    try:
        return Path(a).resolve() == Path(b).resolve() or os.path.samefile(a, b)
    except OSError:
        return False


def _benzersiz_yol(path: Path, korunan: set[Path], ayrilmis: set[str], sahibi_miyiz) -> Path:
    """Hedef yol kullanıcıya ait olabilecek bir dosyayla çakışıyorsa ``_2``, ``_3``... ekler.

    Çakışma: kaynak belgelerden biri, ayrılmış ad (ör. birleşik PDF adı) ya da EKLE'nin üretmediği (işaretsiz)
    mevcut bir dosya. EKLE'nin önceki turdaki çıktısı (işaretli) üzerine yazılır."""
    def uygun(q: Path) -> bool:
        if q.name.casefold() in ayrilmis:
            return False
        if any(_ayni_dosya(q, k) for k in korunan if Path(k).exists()):
            return False
        return (not q.exists()) or sahibi_miyiz(q)

    if uygun(path):
        return path
    k = 2
    while True:
        q = path.with_name(f"{path.stem}_{k}{path.suffix}")
        if uygun(q):
            return q
        k += 1


@dataclass
class _Dilekce:
    """Çıktı klasörüne ayrı dosya olarak yazılacak dilekçe."""
    ad: str
    data: Optional[bytes]       # None: dilekçe zaten hedef dosyanın kendisi (yazılmaz)
    kaynak: Path
    pages: int
    isaretli: bool              # data'ya EKLE işareti zaten işlendi mi (False: yazımdan sonra artımlı işaret)


def _dilekce_sikistir(raw: bytes, safe: int, cancel: Optional[object]) -> tuple[bytes, list[int]]:
    """Dilekçe PDF'ini ``safe`` bayta kadar küçültmeyi dener: önce kayıpsız yeniden kayıt, sonra kademeli görüntü
    sıkıştırması (ek paketlemesiyle aynı kademeler). (en iyi bayt, uygulanan dpi kademeleri) döner."""
    uyg: list[int] = []

    def kaydet(d: pymupdf.Document) -> bytes:
        d.set_metadata({"producer": "EKLE", "creator": "EKLE", "keywords": ISARET_DILEKCE})
        return d.tobytes(**SAVE_OPTS)

    base = pymupdf.open(stream=raw, filetype="pdf")
    try:
        en_iyi = kaydet(base)
    finally:
        base.close()
    if len(en_iyi) <= safe:
        return en_iyi, uyg
    kaynak = en_iyi
    for dpi in TIERS:
        ux._iptal_kontrol(cancel)
        d = pymupdf.open(stream=kaynak, filetype="pdf")
        try:
            d.rewrite_images(dpi_threshold=dpi + 10, dpi_target=dpi, quality=JPEG_QUALITY)
            veri = kaydet(d)
        finally:
            d.close()
        if len(veri) < len(en_iyi):
            en_iyi = veri
            uyg.append(dpi)
        if len(en_iyi) <= safe:
            break
    return en_iyi, uyg


def _dilekce_hazirla(cfg: ExportConfig, petition_pdf: Optional[Path], petition_label: str, out_root: Path,
                     hard: int, safe: int, result: ExportResult, cancel: Optional[object]) -> Optional[_Dilekce]:
    """Seçenek açıksa dilekçeyi ayrı dosya olarak yazmaya hazırlar (ek sınırlarına ve paketlemeye KATILMAZ).

    Dilekçe 10 MB'ı aşıyorsa sıkıştırma denenir; yine büyükse uyarı verilir (dosya yine de yazılır)."""
    if not (cfg.include_petition and petition_pdf is not None):
        return None
    kaynak = Path(petition_pdf)
    try:
        raw = kaynak.read_bytes()
        with pymupdf.open(stream=raw, filetype="pdf") as d:
            sayfa = len(d)
    except Exception as exc:  # noqa: BLE001 - bozuk dilekçe PDF'i paketi engellemesin
        log.warning("Dilekçe PDF'i açılamadı (%s)", type(exc).__name__)
        result.warnings.append("Dilekçe PDF'i açılamadığı için çıktı klasörüne eklenmedi.")
        return None
    if sayfa == 0:
        return None
    ad = dilekce_cikti_adi(petition_label or kaynak.stem)
    veri: Optional[bytes] = raw
    isaretli = False
    if len(raw) > hard:
        ux._iptal_kontrol(cancel)
        yeni, uyg = _dilekce_sikistir(raw, safe, cancel)
        if len(yeni) < len(raw):
            veri, isaretli = yeni, True
            result.warnings.append(
                f"Dilekçe {ux.mb_ondalik(len(raw)):.1f} MB idi; UYAP sınırı için "
                f"{ux.mb_ondalik(len(yeni)):.1f} MB'a küçültüldü" + (" (görüntü kalitesi düşürüldü)." if uyg else "."))
    hedef = out_root / ad
    if hedef.exists() and _ayni_dosya(hedef, kaynak):
        veri = None            # dilekçe zaten çıktı klasöründe: kopyalanmaz, üzerine yazılmaz
    return _Dilekce(ad=ad, data=veri, kaynak=kaynak, pages=sayfa, isaretli=isaretli)


def _dilekce_isaretle(path: Path) -> bool:
    """Bayt kopyası dilekçeye EKLE işaretini ARTIMLI kayıtla ekler (özgün baytlar/imzalar korunur). Başarısızsa False."""
    izinli = ("title", "author", "subject", "keywords", "creator", "producer")
    try:
        with pymupdf.open(path) as d:
            m = {k: (v or "") for k, v in (d.metadata or {}).items() if k in izinli}
            kw = m.get("keywords", "")
            m["keywords"] = f"{kw}; {ISARET_DILEKCE}" if kw else ISARET_DILEKCE
            d.set_metadata(m)
            d.saveIncr()
        return True
    except Exception:  # noqa: BLE001 - şifreli/artımlı kayıt desteklenmeyen PDF: işaretsiz kalır
        return False


def _dilekce_yaz(dk: _Dilekce, out_root: Path, korunan: set[Path], ayrilmis: set[str],
                 gecici: list[Path], yazilanlar: list[Path], result: ExportResult, hard: int) -> None:
    """Dilekçeyi ``out_root/<ad>`` olarak atomik yazar (D3/D10 geri alma kurallarıyla aynı izleme listeleri)."""
    hedef = out_root / dk.ad
    if dk.data is None:                   # zaten orada
        result.petition_pdf = hedef
    else:
        veri = dk.data

        def sahibi(q: Path) -> bool:
            if isaretli_mi(q, ISARET_DILEKCE):
                return True
            try:
                return q.stat().st_size == len(veri) and q.read_bytes() == veri   # önceki işaretsiz bayt kopyası
            except OSError:
                return False

        yol = ux._inside(_benzersiz_yol(hedef, korunan, ayrilmis, sahibi), out_root)
        tmp = yol.with_name(yol.name + ".tmp")
        gecici.append(tmp)
        tmp.write_bytes(veri)
        if not dk.isaretli:
            _dilekce_isaretle(tmp)
        if yol.exists():
            yedek = yol.with_name(yol.name + YEDEK_EKI)
            os.replace(yol, yedek)
            gecici.append(yedek)
        os.replace(tmp, yol)
        yazilanlar.append(yol)
        result.petition_pdf = yol
    boyut = Path(result.petition_pdf).stat().st_size
    if boyut > hard:
        result.oversized_files.append(result.petition_pdf)


def _dosyalari_yaz(files: list[_Packed], sub: Path, out_root: Path, hard: int,
                   levels: dict[int, int], result: ExportResult,
                   cancel: Optional[object] = None,
                   korunan: Optional[set[Path]] = None,
                   dilekce: Optional[_Dilekce] = None,
                   ayrilmis: Optional[set[str]] = None) -> None:
    """Paketlenmiş dosyaları (ve varsa ayrı dilekçeyi) diske yazar (KARAR K4 / D2, D10 / KUSUR-12).

    12.11 kararı: ``sub`` artık doğrudan çıktı klasörüdür (alt klasör açılmaz). Önceki turdan kalan,
    ``<n>_...pdf`` kalıbında VE EKLE işaretli (``ISARET_EK``) dosyalar yazım BAŞARIYLA BİTMEDEN silinmez;
    işaretsiz dosyalar (kullanıcının kendi PDF'leri) asla silinmez/üzerine yazılmaz (ad çakışırsa ``_2`` eklenir).

    Her dosya yazımından önce iptal denetlenir; iptalde yalnız bu çalıştırmanın yazdığı çıktılar ve kendi geçici
    (``.tmp`` / ``.tmp.eski``) yolları temizlenir, üzerine yazılan çıktıların ÖNCEKİ GEÇERLİ hali yedeğinden geri
    konur; sonuç nesnesi boşaltılır ve token'ın hata türü fırlatılır. Dilekçe de aynı işlemin parçasıdır.
    """
    korunan = korunan or set()
    ayrilmis = ayrilmis or set()
    yazilanlar: list[Path] = []      # bu çalıştırmada üretilen nihai çıktılar
    gecici: list[Path] = []          # bu çalıştırmanın kendi geçici yolları
    eskiler = [old for old in sorted(sub.glob("*.pdf")) if paket_cikti_dosyasi_mi(old)]
    eski_dilekceler = ([old for old in sorted(sub.glob("*.pdf"))
                        if old.name.casefold().startswith("dilek") and isaretli_mi(old, ISARET_DILEKCE)]
                       if dilekce is not None else [])
    try:
        ux._iptal_kontrol(cancel)
        for i, f in enumerate(files, 1):
            ux._iptal_kontrol(cancel)
            hedef = ux._inside(sub / _file_name(i, f.units), out_root)
            path = _benzersiz_yol(hedef, korunan, ayrilmis, paket_cikti_dosyasi_mi)
            _atomik_yaz(path, f.data, gecici)
            yazilanlar.append(path)
            used = OrderedDict()
            for u in f.units:
                lv = levels[u.annex]
                if lv:
                    used[u.annex] = f"{u.etiket}: {TIERS[lv - 1]} dpi"
            info = PackedFileInfo(
                order=i, path=path, contents=[u.display for u in f.units],
                size_mb=round(ux.mb_ondalik(len(f.data)), 2), pages=f.pages,
                compression=list(used.values()))
            result.packed_files.append(info)
            result.separate_files.append(path)
            result.total_pages += f.pages
            if len(f.data) > hard:
                result.oversized_files.append(path)
        if dilekce is not None:
            ux._iptal_kontrol(cancel)
            _dilekce_yaz(dilekce, out_root, korunan, ayrilmis, gecici, yazilanlar, result, hard)
        ux._iptal_kontrol(cancel)   # son dosyadan sonra da denetle (döngü sonu iptali)
        # Yazım başarıyla bitti: önceki turdan kalan, artık üretilmeyen EKLE çıktılarını şimdi sil.
        kalan = {p.name for p in yazilanlar}
        if dilekce is not None and result.petition_pdf is not None:
            kalan.add(Path(result.petition_pdf).name)
        for old in eskiler + eski_dilekceler:
            if old.name in kalan or any(_ayni_dosya(old, k) for k in korunan):
                continue
            try:
                old.unlink()
            except OSError:  # pragma: no cover - kilitli dosya
                log.warning("Eski paket çıktısı silinemedi: %s", old)
    except BaseException:
        # D15 / KUSUR-16: geri koyma yalnız iptalde değil HER istisnada (OSError: disk dolu,
        # izin, kilitli dosya…) yapılır; aksi hâlde yarısı yeni, yarısı eski çıktı kalıyor ve
        # yedeğe taşınmış önceki geçerli çıktı silinip kayboluyordu.
        _onceki_ciktiyi_geri_koy(yazilanlar, gecici)
        # Sonuç nesnesi geri alınmış (artık var olmayan/eski) yolları göstermesin.
        result.packed_files.clear()
        result.separate_files.clear()
        result.oversized_files.clear()
        result.petition_pdf = None
        result.total_pages = 0
        raise
    finally:
        _gecici_temizle(gecici)      # başarılı yazımda da .tmp kalıntısı bırakma


def export_packed(plan: ExportPlan, cfg: ExportConfig, annex_titles=None,
                  cancel: Optional[object] = None, petition_pdf: Optional[Path] = None,
                  petition_label: str = "") -> ExportResult:
    """Ekleri UYAP sınırlarına göre paketler (N dosya × M MB).

    12.11 kararı: dosyalar ``cfg.output_dir``'e DOĞRUDAN yazılır (alt klasör yok). ``cfg.include_petition`` açık ve
    ``petition_pdf`` verilmişse dilekçe de aynı klasöre AYRI bir dosya olarak (``Dilekce*.pdf``) yazılır; dilekçe
    ``uyap_max_files`` sınırına ve ek paketlemesine katılmaz, 10 MB'ı aşarsa sıkıştırılmaya çalışılır.

    ``cancel`` (KARAR K4 / D2): ``None`` ise davranış eskisi gibidir. Verilirse blok üretiminde,
    paketleme/ölçüm döngüsünde, sıkıştırma döngüsünde ve her dosya yazımından önce iptal denetlenir;
    iptalde yalnız bu çalıştırmanın yazdığı çıktılar ve kendi geçici dosyaları temizlenir, üzerine
    yazılan çıktıların önceki geçerli hali geri konur (D3 / D10 kuralı), ardından token'ın hata türü
    yeniden fırlatılır.
    """
    out_root = Path(cfg.output_dir)
    out_root.mkdir(parents=True, exist_ok=True)
    result = ExportResult()
    if not plan.items:
        result.warnings.append("Dışa aktarılacak ek bulunamadı.")
        return result

    ux._iptal_kontrol(cancel)
    # D15: UYAP sınırı ondalık MB (10 MB = 10.000.000 bayt) × güvenlik payı %95; tek kaynak:
    # uyap_exporter yardımcıları (sıkıştırma hedefi ve arayüz uyarıları da aynı birimi kullanır).
    hard = ux.uyap_sinir_bayt(cfg.uyap_max_mb)
    safe = ux.uyap_guvenli_sinir_bayt(cfg.uyap_max_mb)
    groups = ux._annex_groups(plan)
    titles = {n: (annex_titles or {}).get(n) or items[0].annex_title or f"EK-{n}" for n, items in groups.items()}
    katman: list[str] = []
    blocks = ux._render_blocks(plan, cfg, katman, cancel=cancel)
    block_of = {id(it): b for it, b in zip(plan.items, blocks)}
    annexes: "OrderedDict[int, _Annex]" = OrderedDict()
    try:
        for n, items in groups.items():
            ux._iptal_kontrol(cancel)
            base = pymupdf.open()
            for it in items:
                base.insert_pdf(block_of[id(it)])
            annexes[n] = _Annex(n, titles[n], items, base, _measure(base), _has_images(base))
    finally:
        for b in blocks:
            b.close()
    result.warnings.extend(katman)

    levels = {n: 0 for n in annexes}
    memo: dict[tuple[int, int], list[_Unit]] = {}

    def run(estimate_only: bool) -> list[_Packed]:
        units: list[_Unit] = []
        for n, an in annexes.items():
            key = (n, levels[n])
            if key not in memo:
                memo[key] = _annex_units(an, levels[n], safe, cfg)
            units.extend(memo[key])
        return _pack(units, safe, estimate_only=estimate_only, cancel=cancel)

    def ok(files: list[_Packed], exact: bool) -> bool:
        if len(files) > cfg.uyap_max_files:
            return False
        return not exact or all(len(f.data) <= hard for f in files)

    exhausted: set[int] = set()   # sıkıştırma artık küçültmeyen ekler (görüntüleri zaten düşük çözünürlüklü)
    sizes: dict[tuple[int, int], int] = {}

    def size_at(an: _Annex, lv: int) -> int:
        if (an.number, lv) not in sizes:
            sizes[(an.number, lv)] = _measure(_doc_at_level(an, lv))
        return sizes[(an.number, lv)]

    def tighten() -> bool:
        """Kayıplı kademeyi önce en büyük eke uygula; hepsi aynı kademedeyse bir üst kademeye çık.
        Bir kademe eki %3'ten az küçültüyorsa o ek 'sıkıştırılamaz' sayılır ve atlanır (boşuna kalite kaybı
        ve süre harcanmaz)."""
        while True:
            ux._iptal_kontrol(cancel)
            cand = [a for a in annexes.values()
                    if a.has_images and a.number not in exhausted and levels[a.number] < len(TIERS)]
            if not cand:
                return False
            t = min(levels[a.number] for a in cand)
            pick = max((a for a in cand if levels[a.number] == t), key=lambda a: a.raw_size)
            before = size_at(pick, t)
            # Bu kademe işe yaramazsa (görüntü zaten o çözünürlükte) sonraki kademeleri dene
            nxt = next((lv for lv in range(t + 1, len(TIERS) + 1) if size_at(pick, lv) <= before * 0.97), None)
            if nxt is None:
                exhausted.add(pick.number)
                log.info("UYAP paketleme: EK-%s sıkıştırmayla küçülmüyor (%.1f MB), atlandı",
                         pick.number, ux.mb_ondalik(before))
                continue
            levels[pick.number] = nxt
            log.info("UYAP paketleme: EK-%s -> kademe %s (%s dpi): %.1f -> %.1f MB", pick.number, nxt,
                     TIERS[nxt - 1], ux.mb_ondalik(before), ux.mb_ondalik(size_at(pick, nxt)))
            return True

    def hopeless() -> bool:
        """En düşük kademede bile toplam boyut N dosyaya sığmıyorsa sıkıştırma boşunadır (her eki tek kez,
        doğrudan en düşük kademede ölçer; kademe kademe denemekten çok daha ucuz)."""
        floor = sum(size_at(a, len(TIERS)) if a.has_images else a.raw_size for a in annexes.values())
        return floor > cfg.uyap_max_files * safe

    try:
        files = run(estimate_only=False)
        if not ok(files, exact=True) and not hopeless():
            # Ucuz döngü: tahminle N dosyaya sığana kadar kademe artır; sonra gerçek ölçüm, gerekirse devam.
            plain, plain_levels = files, dict(levels)
            while True:
                while not ok(run(estimate_only=True), exact=False) and tighten():
                    pass
                files = run(estimate_only=False)
                if ok(files, exact=True) or not tighten():
                    break
            if not ok(files, exact=True) and len(plain) <= len(files):
                # Sıkıştırma dosya sayısını azaltmadı: kalite kaybına değmez, sıkıştırmasız hali kullan.
                files, levels = plain, plain_levels
    finally:
        # Dokümanlar artık gerekmiyor (dosya baytları elde): iptal/hata yolunda da kapatılır ki sızmasın.
        for an in annexes.values():
            an.base.close()
            for d in an.docs.values():
                d.close()
        for us in memo.values():
            for u in us:
                if u.part:
                    u.doc.close()

    # ---- yazma (12.11: alt klasör yok; doğrudan çıktı klasörüne)
    dilekce = _dilekce_hazirla(cfg, petition_pdf, petition_label, out_root, hard, safe, result, cancel)
    korunan = {Path(it.source_pdf) for it in plan.items}
    if petition_pdf is not None:
        korunan.add(Path(petition_pdf))
    ayrilmis = {cfg.merged_filename.casefold()}
    _dosyalari_yaz(files, out_root, out_root, hard, levels, result, cancel,
                   korunan=korunan, dilekce=dilekce, ayrilmis=ayrilmis)

    if len(files) > cfg.uyap_max_files:
        result.warnings.append(
            f"Ekler {cfg.uyap_max_files} dosyaya sığdırılamadı: {len(files)} dosya oluştu "
            f"(en düşük görüntü kalitesinde bile). Fazla dosyaları UYAP'a ayrıca yüklemeniz gerekir.")
    for p in result.oversized_files:
        if result.petition_pdf is not None and Path(p) == Path(result.petition_pdf):
            result.warnings.append(
                f"UYARI: Dilekçe dosyası ({p.name}) sıkıştırmaya rağmen {ux.mb_ondalik(p.stat().st_size):.1f} MB; "
                f"UYAP sınırı {cfg.uyap_max_mb:g} MB. Dilekçeyi elle küçültmeniz gerekebilir.")
            continue
        result.warnings.append(
            f"UYARI: {p.name} {ux.mb_ondalik(p.stat().st_size):.1f} MB; UYAP sınırı {cfg.uyap_max_mb:g} MB. "
            "Tek bir sayfa sınırı aşıyor olabilir; bu dosyayı elle küçültmeniz gerekebilir.")
    return result
