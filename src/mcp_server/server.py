"""MCP sunucusu kurulumu: tek paylaşılan `CaseSession`, araç kaydı, taşımalar (4.1, 4.2).

Sunucu adı "EKLE"dir. Araçlar `araclar.arac_kaydet` ile kaydedilir; oturum kabı sunucu
ömrü boyunca yaşar (araçlar arasında durum paylaşılır).

Taşımalar:
* **stdio** (varsayılan): ``python -m src.mcp_server`` / ``EKLE.exe --mcp``.
* **streamable HTTP** (``--http``, 4.2): YALNIZ ``127.0.0.1`` üzerinde ve SABİT portta dinler
  (varsayılan 47654; ``EKLE_MCP_PORT`` ile değiştirilebilir). Sunucu dışarıya istek ATMAZ;
  ağa açık bir adres (``0.0.0.0``, LAN IP'si) istemek reddedilir — müvekkil verisi makine
  dışına çıkmaz.
"""

from __future__ import annotations

import logging
import os
from typing import Optional

from mcp.server.mcpserver import MCPServer

from src import version
from src.mcp_server import SUNUCU_ADI
from src.mcp_server.araclar import OturumFabrikasi, PaylasilanOturum, arac_kaydet
from src.session import CaseSession

log = logging.getLogger("ekle.mcp")

#: HTTP taşımasının bağlanabileceği TEK adres (4.2: yerel ağa açılmaz).
LOOPBACK_HOST = "127.0.0.1"
#: `localhost` yazımı loopback'e çevrilir; başka hiçbir ad kabul edilmez.
_HOST_ES_ANLAMLILAR = {"localhost": LOOPBACK_HOST, "127.0.0.1": LOOPBACK_HOST}
#: Sabit HTTP portu (ortam değişkeniyle değiştirilebilir).
VARSAYILAN_HTTP_PORTU = 47654
#: Portu değiştiren ortam değişkeni.
HTTP_PORT_ORTAM_DEGISKENI = "EKLE_MCP_PORT"
#: streamable HTTP uç noktası yolu (istemci yapılandırmasındaki URL ile aynı).
HTTP_YOLU = "/mcp"

YONERGE = (
    "EKLE dava eki tasnif asistanı. Önce dava_ac çağırın (dilekçe + müvekkil klasörü), sonra "
    "dilekçe analizi, klasör tarama ve eşleştirme araçlarını kullanın. Müvekkil verisi yalnız "
    "kullanıcı onayı verirse araç çıktısı olarak döner."
)


def varsayilan_oturum() -> CaseSession:
    """MCP sunucusunun varsayılan oturumu (lokal LLM + OCR açık; model yoksa yedek yol)."""
    return CaseSession()


#: Araç parametrelerinin Türkçe açıklamaları (girdi şemasına `description` olarak yazılır).
PARAMETRE_ACIKLAMALARI = {
    "dilekce": "Dilekçe dosyasının mutlak yolu (.docx/.udf/.pdf/.doc/.rtf/.odt).",
    "klasor": "Müvekkil klasörünün mutlak yolu.",
    "cikti": "Çıktı klasörünün mutlak yolu (yoksa oluşturulur).",
    "dilekceyi_ekle": "İsteğe bağlı (varsayılan false): true ise dilekçe yerelde PDF'e çevrilip birleşik PDF'in başına "
                      "eklenir ve dilekçedeki EK-N atıfları eklerin ilk sayfasına bağlanır (yalnız tek PDF).",
    "delil_tablosu_da": "true ise ek numarası düzeltmesiyle birlikte delil tablosu da TEK adımda eklenir.",
    "son_ek_no": "Önceki dilekçenin son ek numarası, 0 ya da daha büyük tam sayı (0 = önceki dilekçe yok / ilk "
                 "dilekçe; 7 → bu dilekçenin ekleri EK-8'den başlar).",
    "cevaplar": "Atıf cevapları: [{\"kimlik\": \"S2.1\", \"ek_mi\": true}]; kimlik dilekce_analiz çıktısındaki "
                "bekleyen_sorular listesinden, ek_mi true = bu dilekçenin eki, false = ek değil (en çok 200).",
    "dizi": "Kullanıcının cevabı: 'ayri' (Delil ve Ek iki ayrı numara dizisi) ya da 'tek' (aynı dizinin devamı).",
    "bekle_sn": "Tarama bitene kadar en çok kaç saniye beklensin (varsayılan 20, en çok 50); "
                "bitmezse 'taraniyor' durumu döner.",
    "ek_onerisi": "Kullanıcının 'ek önerme yapılsın mı?' yanıtı (true/false); verilmezse kapalı sayılır.",
    "belge_id": "Belgenin kimliği (belge_listesi çıktısındaki belge_id).",
    "alt_belge_id": "Alt belgenin kimliği (belge_listesi/acikta_kalanlar çıktısındaki alt_belge_id); "
                    "sayfa_araligi ile birlikte verilmez.",
    "sayfalar": "İstenen sayfa numaraları, 1 tabanlı (ör. [1, 2]); en çok 10 sayfa. ceviri_ver'de: [{\"sayfa\": 1, \"metin\": \"Türkçe çeviri\"}] listesi (sayfa başına en çok 8000 karakter, çağrı başına en çok 20 sayfa).",
    "ek_no": "Ek numarası, 1 tabanlı tam sayı (ör. 3 → EK-3).",
    "belge_no": "Ek içindeki belge sırası, 1 tabanlı tam sayı.",
    "yeni_belge": "Yerine konacak belgenin kimliği (belge_id).",
    "sayfa_araligi": "İsteğe bağlı sayfa aralığı [ilk, son], 1 tabanlı ve kapsayıcı.",
    "ad": "Belgeye verilecek görünen ad.",
    "mod": "Dışa aktarma modu: 'Tek PDF', 'Ayrı', 'İkisi' ya da 'UYAP'.",
    "onayla": "true değilse işlem UYGULANMAZ, yalnız ne yapılacağı anlatılır (kuru çalışma). "
              "Veri gönderme onayı gerektiren araçlarda (ör. ceviri_ver, ceviri_geri_al) kullanıcı onayı "
              "yoksa işlem kuru çalışma dahil hiç yapılmaz.",
}

_HATA_TURLERI = {
    "missing": "zorunlu alan eksik",
    "int_parsing": "tam sayı olmalı",
    "int_type": "tam sayı olmalı",
    "bool_parsing": "true ya da false olmalı",
    "bool_type": "true ya da false olmalı",
    "string_type": "metin olmalı",
    "list_type": "liste olmalı",
    "extra_forbidden": "bilinmeyen alan",
}


def _dogrulama_mesaji(arac: str, hata) -> str:
    """Pydantic girdi hatasını kısa Türkçe iletiye çevirir (değerler iletiye girmez)."""
    parcalar = []
    for e in hata.errors():
        alan = ".".join(str(p) for p in e.get("loc", ())) or "girdi"
        parcalar.append(f"'{alan}' {_HATA_TURLERI.get(e.get('type', ''), 'geçersiz değer')}")
    return f"{arac}: girdi hatası — " + "; ".join(parcalar) + "."


def _hata_ciligini_yamala() -> None:
    """SDK'nın İngilizce `Error executing tool` önekini ve ham pydantic metnini Türkçeleştirir."""
    from mcp.server.mcpserver.exceptions import ToolError, UnexpectedToolError
    from mcp.server.mcpserver.tools.base import Tool
    from pydantic import ValidationError

    if getattr(Tool, "_ekle_yamali", False):
        return
    asil = Tool.run

    async def run(self, arguments, context, convert_result=False):
        try:
            return await asil(self, arguments, context, convert_result)
        except UnexpectedToolError:
            raise
        except ToolError as hata:
            if isinstance(hata.__cause__, ValidationError):
                raise ToolError(_dogrulama_mesaji(self.name, hata.__cause__)) from hata.__cause__
            mesaj = str(hata)
            onek = f"Error executing tool {self.name}: "
            if mesaj.startswith(onek):
                raise ToolError(f"{self.name}: {mesaj[len(onek):]}") from hata.__cause__
            raise

    Tool.run = run                       # type: ignore[method-assign]
    Tool._ekle_yamali = True             # type: ignore[attr-defined]


def _aciklamalari_ekle(server: MCPServer) -> None:
    """Kayıtlı araçların girdi şemasındaki her parametreye Türkçe `description` yazar."""
    for arac in server._tool_manager.list_tools():
        for ad, sema in (arac.parameters.get("properties") or {}).items():
            aciklama = PARAMETRE_ACIKLAMALARI.get(ad)
            if aciklama and "description" not in sema:
                sema["description"] = aciklama


_DOSYA_UZANTILARI = (".pdf", ".docx", ".doc", ".udf", ".jpg", ".jpeg", ".png", ".tif", ".tiff",
                     ".eml", ".msg", ".zip", ".txt", ".rtf", ".odt")


def _maskele(oturum: CaseSession, sonuc: object, adlar: Optional[list[str]] = None,
             serbest: Optional[list[str]] = None) -> object:
    """Onaysız modda çıktıdaki gerçek dosya adlarını ve yerel dosya yollarını gizler (KUSUR-51).

    Bilinen belge adları `belge_NNN.uzantı` ile; dosya adına benzeyen diğer metinler (çıktı PDF'leri,
    çeviri PDF'i, dilekçeden türeyen ek başlığı içeren adlar) `dosya_NNN.uzantı` ile değiştirilir.
    Aynı ad her yerde aynı takma adı alır; zaten takma ad olanlara dokunulmaz.
    """
    from pathlib import Path

    takma: dict[str, str] = {}
    # `adlar`: araç ÇAĞRILMADAN önceki belge adları; istemcinin araçla kendi verdiği yeni ad
    # (ör. belge_adi_ver) gizli değildir ve maskelenmez.
    onceki = adlar if adlar is not None else [b.original_name for b in oturum.engine.documents]
    for i, ad in enumerate(onceki, 1):
        takma[ad] = f"belge_{i:03d}{Path(ad).suffix.lower()}"
    for s in serbest or []:                     # istemcinin çağrıda kendi verdiği ad (KUSUR-58)
        if s not in takma:
            takma[s] = s
    dilekce = oturum.engine.petition
    if dilekce is not None:                     # istemcinin kendi verdiği yol: gizli değil
        takma[dilekce.name] = dilekce.name
    sayac = [0]

    def ad_maskele(ad: str) -> str:
        if ad not in takma:
            sayac[0] += 1
            takma[ad] = f"dosya_{sayac[0]:03d}{Path(ad).suffix.lower()}"
        return takma[ad]

    def metin_maskele(m: str) -> str:
        if m.startswith(("belge_", "dosya_")) and m.lower().endswith(_DOSYA_UZANTILARI):
            return m
        if m.lower().endswith(_DOSYA_UZANTILARI):
            return ad_maskele(Path(m.replace("\\", "/")).name)      # yol varsa yalnız takma ad kalır
        for gercek in sorted(takma, key=len, reverse=True):
            if gercek and gercek in m:
                m = m.replace(gercek, takma[gercek])
        return m

    def gez(v: object) -> object:
        if isinstance(v, dict):
            return {k: gez(x) for k, x in v.items()}
        if isinstance(v, list):
            return [gez(x) for x in v]
        if isinstance(v, str):
            return metin_maskele(v)
        return v

    return gez(sonuc)


def _gizliligi_uygula(server: MCPServer) -> None:
    """Tüm araç çıktılarını onaysız modda `_maskele`den geçirir (okuma araçları zaten maskeli)."""
    from src.mcp_server import araclar

    durum = server.oturum_durumu            # type: ignore[attr-defined]
    for arac in server._tool_manager.list_tools():
        if arac.name in ("dava_ac", "veri_gonderme_onayi_iste"):
            continue
        asil = arac.fn

        def sarmal(*a, __asil=asil, **k):
            try:
                oturum = durum.al(tarama_ok=True)    # tarama sürerken araç kendi hatasını verir
                onceki = [b.original_name for b in oturum.engine.documents]
                onayli_once = bool(araclar._onay_durumu(oturum)["onayli"])   # çağrı ÖNCESİ (yedek)
            except Exception:       # noqa: BLE001 — oturum yoksa araç kendi hatasını verir
                return __asil(*a, **k)
            # KUSUR-68a: aracın İÇİNDE `durum.al()` ile aldığı onay anlık görüntüsü kullanılır.
            # Önce temizlenir ki önceki çağrıdan kalan BAYAT snapshot karar vermesin.
            araclar._IS_PARCACIGI.onay_basta = None
            sonuc = __asil(*a, **k)
            anlik = getattr(araclar._IS_PARCACIGI, "onay_basta", None)
            onayli = bool(anlik["onayli"]) if isinstance(anlik, dict) else onayli_once
            serbest = [v for v in list(a) + list(k.values()) if isinstance(v, str) and v]
            if onayli:     # KUSUR-62: kendi günlüğünü tutmayan araçların metin alanları da sınırlı
                if __asil.__name__ in ("cevir", "disa_aktar") and isinstance(sonuc, dict):
                    return araclar._yazma_cikti(oturum, __asil.__name__, sonuc)
                return sonuc
            return _maskele(oturum, sonuc, onceki, serbest)

        sarmal.__signature__ = __import__("inspect").signature(asil)       # type: ignore[attr-defined]
        arac.fn = sarmal


def olustur_server(oturum_fabrikasi: Optional[OturumFabrikasi] = None) -> MCPServer:
    """`MCPServer("EKLE")` örneğini kurar ve tüm araçları kaydeder."""
    fabrika = oturum_fabrikasi if oturum_fabrikasi is not None else varsayilan_oturum
    _hata_ciligini_yamala()
    server = MCPServer(SUNUCU_ADI, version=version.APP_VERSION, instructions=YONERGE)
    server.oturum_durumu = arac_kaydet(server, fabrika)  # type: ignore[attr-defined]
    _aciklamalari_ekle(server)
    _gizliligi_uygula(server)
    return server


# ------------------------------------------------------------ HTTP taşıması (4.2)
def _port_coz(deger: object) -> int:
    """Port değerini denetler (1..65535); geçersizse anlaşılır Türkçe `ValueError`."""
    try:
        port = int(str(deger).strip())
    except (TypeError, ValueError):
        raise ValueError(f"Geçersiz port: {deger!r}. 1-65535 arasında bir sayı verin.") from None
    if not 1 <= port <= 65535:
        raise ValueError(f"Geçersiz port: {port}. 1-65535 arasında bir sayı verin.")
    return port


def http_adresi(host: Optional[str] = None, port: Optional[int | str] = None) -> tuple[str, int]:
    """HTTP taşımasının dinleyeceği `(adres, port)` çiftini doğrular.

    Yalnız loopback kabul edilir (4.2): ``0.0.0.0``, LAN IP'si ya da boş ad anlaşılır Türkçe
    ``ValueError`` ile reddedilir. Port verilmezse ``EKLE_MCP_PORT`` ya da 47654 kullanılır.
    """
    ham_host = (host if host is not None else LOOPBACK_HOST).strip().lower()
    adres = _HOST_ES_ANLAMLILAR.get(ham_host)
    if adres is None:
        raise ValueError(
            f"HTTP taşıması yalnız {LOOPBACK_HOST} adresinde dinleyebilir; verilen adres "
            f"{host!r}. Müvekkil verisi makine dışına çıkmaz, bu yüzden dış adres reddedilir.")
    ham_port = port if port is not None else os.environ.get(HTTP_PORT_ORTAM_DEGISKENI)
    if ham_port is None or str(ham_port).strip() == "":
        return adres, VARSAYILAN_HTTP_PORTU
    return adres, _port_coz(ham_port)


def http_url(host: Optional[str] = None, port: Optional[int | str] = None) -> str:
    """İstemci yapılandırmasına yazılacak streamable HTTP adresi (yalnız loopback)."""
    adres, port_no = http_adresi(host, port)
    return f"http://{adres}:{port_no}{HTTP_YOLU}"


# ------------------------------------------------------------ komut satırı
def _argumanlari_ayikla(argv: list[str]) -> tuple[bool, Optional[str], Optional[str]]:
    """`--http`, `--host`, `--port` seçeneklerini ayıklar (bilinmeyen seçenek: Türkçe hata)."""
    http = False
    host: Optional[str] = None
    port: Optional[str] = None
    i = 0
    while i < len(argv):
        arg = argv[i]
        if arg == "--http":
            http = True
        elif arg in ("--host", "--port"):
            if i + 1 >= len(argv):
                ornek = LOOPBACK_HOST if arg == "--host" else VARSAYILAN_HTTP_PORTU
                raise SystemExit(f"{arg} için bir değer verin (ör. {arg} {ornek}).")
            deger = argv[i + 1]
            i += 1
            if arg == "--host":
                host = deger
            else:
                port = deger
        elif arg.startswith("--host="):
            host = arg.split("=", 1)[1]
        elif arg.startswith("--port="):
            port = arg.split("=", 1)[1]
        elif arg.startswith("-"):
            raise SystemExit(
                f"Bilinmeyen seçenek: {arg} (desteklenen: --http, --host, --port)")
        i += 1
    return http, host, port


def calistir(argv: Optional[list[str]] = None) -> int:
    """Sunucuyu çalıştırır: varsayılan stdio, ``--http`` ile yerel streamable HTTP.

    * ``python -m src.mcp_server``          → stdio
    * ``python -m src.mcp_server --http``   → ``http://127.0.0.1:47654/mcp`` (sabit port)
    """
    import sys

    argv = list(sys.argv[1:] if argv is None else argv)
    http, host, port = _argumanlari_ayikla(argv)
    adres = port_no = None
    if http:                        # adres/port ÖNCE doğrulanır: dış adreste sunucu açılmaz
        try:
            adres, port_no = http_adresi(host, port)
        except ValueError as hata:
            raise SystemExit(str(hata)) from None
        from src import ayarlar

        if not ayarlar.mcp_http_etkin():     # 4.13: yerel HTTP varsayılan KAPALI
            print("Yerel adresle bağlantı kapalı. EKLE ▸ Ayarlar ▸ 'Adresle bağlantıya "
                  "izin ver' ile açabilirsiniz.", file=sys.stderr)
            return 3
    server = olustur_server()
    if not http:
        log.info("EKLE MCP sunucusu stdio ile başlıyor")
        server.run(transport="stdio")
        return 0
    log.info("EKLE MCP sunucusu streamable HTTP ile %s adresinde dinliyor",
             http_url(adres, port_no))
    server.run(transport="streamable-http", host=adres, port=port_no)
    return 0
