"""Yapay zekâ uygulamalarının ayar dosyalarına EKLE kaydı (SIRA5A).

Bölüm 1: istemci tablosu + algılama (yalnız okur; hiçbir şey yazmaz, ağ/alt süreç yoktur).
Bölüm 2: `girdi` + `plan` (kuru çalışma; yine hiçbir şey yazılmaz).
Bölüm 3: `uygula`/`kur`/`kaldir` (yedekli yazar; yalnız `ekle` girdisine dokunur).
Bölüm 5 (D2b): Claude Code (`claude mcp ...` komutu; `~/.claude.json` doğrudan yazılmaz).
Taban klasör kuralı `src/plat/yollar.py` içindedir; bu dosya ortam değişkeni adı yazmaz.
"""
from __future__ import annotations

import copy
import hashlib
import json
import logging
import os
import shlex
import shutil
import re
import subprocess
import sys
import tomllib
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Mapping, Optional

from src import plat
from src.mcp_server import kayit
from src.plat import sistem, yollar

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class Istemci:
    """Bir yapay zekâ uygulamasının ayar dosyası tanımı."""

    kimlik: str
    ad: str
    taban: str                  # "UYGULAMA_VERISI" | "EV" (platformdan bağımsız ad)
    goreli_klasor: tuple
    dosya_adi: str
    kok_anahtar: str            # "mcpServers" | "servers"
    tur_alani: bool             # True → girdiye "type": "stdio" eklenir
    dogrulama_gerekir: bool
    msix_paket: str = ""      # Microsoft Store paket adı öneki (varsa sanal Roaming klasörü tercih edilir)
    bicim: str = "json"       # "json" | "toml" (Codex: ~/.codex/config.toml)
    ek_alanlar: tuple = ()    # girdiye eklenecek sabit (anahtar, değer) çiftleri
    ek_klasorler: tuple = ()  # eski sürümlerin kullandığı alternatif göreli klasörler (var olan seçilir)


ISTEMCILER = (
    Istemci("claude_desktop", "Claude Desktop", "UYGULAMA_VERISI", ("Claude",),
            "claude_desktop_config.json", "mcpServers", False, False, "Claude_"),
    Istemci("cursor", "Cursor", "EV", (".cursor",), "mcp.json", "mcpServers", False, False),
    Istemci("vscode", "VS Code", "UYGULAMA_VERISI", ("Code", "User"), "mcp.json",
            "servers", True, True),
    Istemci("gemini_cli", "Gemini CLI", "EV", (".gemini",), "settings.json",
            "mcpServers", False, True),
    # Codex CLI, Codex IDE eklentisi ve Codex masaüstü uygulaması aynı dosyayı okur.
    # Varsayılan başlangıç süresi (10 sn) paketli EKLE'nin soğuk açılışına yetmeyebilir.
    Istemci("codex", "Codex / ChatGPT", "EV", (".codex",), "config.toml", "mcp_servers", False, True,
            bicim="toml", ek_alanlar=(("startup_timeout_sec", 60),)),
    # Google Antigravity: güncel belge `.gemini\config\mcp_config.json`, eski kılavuzlar
    # `.gemini\antigravity\mcp_config.json` der; ikisinden var olan klasör seçilir (güncel olan tercih edilir).
    Istemci("antigravity", "Antigravity", "EV", (".gemini", "config"), "mcp_config.json",
            "mcpServers", False, True, ek_klasorler=((".gemini", "antigravity"),)),
)


def istemci(kimlik: str) -> Istemci:
    """Kimlikten istemci tanımı; bilinmeyen kimlik ValueError."""
    for tanim in ISTEMCILER:
        if tanim.kimlik == kimlik:
            return tanim
    raise ValueError(f"Bilinmeyen yapay zekâ uygulaması: {kimlik!r}")


def ayar_klasoru(ist: Istemci, ortam: Optional[Mapping[str, str]] = None) -> Optional[Path]:
    """İstemcinin ayar klasörü; taban klasör ortamda yoksa None."""
    ortam = os.environ if ortam is None else ortam
    if ist.msix_paket:                          # MSIX kurulumu: ayarı uygulama yalnız sanal klasörden okur
        msix = yollar.msix_roaming_klasoru(ist.msix_paket, ist.goreli_klasor, ortam)
        if msix is not None:
            return msix
    taban = yollar.istemci_tabani(ist.taban, ortam)
    if taban is None:
        return None
    birincil = taban.joinpath(*ist.goreli_klasor)
    if not birincil.is_dir():
        for goreli in ist.ek_klasorler:         # eski sürüm klasörü yalnız güncel klasör yoksa kullanılır
            aday = taban.joinpath(*goreli)
            if aday.is_dir():
                return aday
    return birincil


def ayar_yolu(ist: Istemci, ortam: Optional[Mapping[str, str]] = None) -> Optional[Path]:
    """İstemcinin ayar dosyası yolu; klasör belirlenemiyorsa None."""
    klasor = ayar_klasoru(ist, ortam)
    return None if klasor is None else klasor / ist.dosya_adi


def _oku(yol: Path, bicim: str = "json") -> tuple:
    """Ayar dosyasını okur: (veri, hata_metni). Yoksa ({}, None); bozuksa (None, mesaj)."""
    if not yol.is_file():
        return {}, None
    try:
        metin = yol.read_text(encoding="utf-8-sig")
        veri = tomllib.loads(metin) if bicim == "toml" else json.loads(metin)
    except (OSError, ValueError):       # tomllib.TOMLDecodeError da ValueError'dır
        return None, "Ayar dosyası okunamadı"
    if not isinstance(veri, dict):
        return None, "Ayar dosyası okunamadı"
    return veri, None


def algila(ortam: Optional[Mapping[str, str]] = None) -> list:
    """Her istemci için kurulu/dosya/kayıt durumunu döndürür (yalnız okur)."""
    sonuc = []
    for ist in ISTEMCILER:
        klasor = ayar_klasoru(ist, ortam)
        yol = None if klasor is None else klasor / ist.dosya_adi
        kurulu = bool(klasor is not None and klasor.is_dir())
        dosya_var = bool(yol is not None and yol.is_file())
        kayitli: Optional[bool] = False
        if dosya_var and yol is not None:
            veri, hata = _oku(yol, ist.bicim)
            if hata is not None:
                kayitli = None
            else:
                girdiler = veri.get(ist.kok_anahtar)
                if not isinstance(girdiler, dict):
                    kayitli = None if ist.kok_anahtar in veri else False
                else:
                    kayitli = kayit.SUNUCU_ADI in girdiler
        sonuc.append({
            "kimlik": ist.kimlik,
            "ad": ist.ad,
            "yol": None if yol is None else str(yol),
            "kurulu": kurulu,
            "dosya_var": dosya_var,
            "ekle_kayitli": kayitli,
            "dogrulama_gerekir": ist.dogrulama_gerekir,
        })
    return sonuc


def girdi(ist: Istemci, tanim: Optional[dict] = None) -> dict:
    """İstemci dosyasına yazılacak EKLE girdisi (tanım verilmezse stdio)."""
    kaynak = kayit.istemci_tanimi("stdio") if tanim is None else tanim
    sonuc = copy.deepcopy(kaynak)
    if "command" in sonuc:                      # ek alanlar yalnız stdio tanımına
        for anahtar, deger in ist.ek_alanlar:
            sonuc.setdefault(anahtar, deger)
    if ist.tur_alani:
        return {"type": "stdio", **sonuc}
    return sonuc


def _sha256(yol: Path) -> Optional[str]:
    """Dosya baytlarının sha256'sı; dosya yoksa/okunamazsa None."""
    try:
        return hashlib.sha256(yol.read_bytes()).hexdigest()
    except OSError:
        return None


TASINMALI_MESAJI = ("EKLE şu an geçici bir yerden çalışıyor. Önce EKLE'yi Uygulamalar klasörüne sürükleyin, "
                    "oradan açın ve bağlantıyı yeniden kurun.")


def _tasinmali(eylem: str, tanim: Optional[dict]) -> bool:
    """Kurarken yazılacak komut yolu geçici mi (Mac: disk görüntüsü ya da AppTranslocation)?"""
    return eylem == "kur" and tanim is None and yollar.gecici_uygulama_konumu(sys.executable)


def plan(kimlik: str, eylem: str, ortam: Optional[Mapping[str, str]] = None,
         tanim: Optional[dict] = None) -> dict:
    """Kuru plan: ne yapılacağını söyler, hiçbir şey yazmaz."""
    if eylem not in ("kur", "kaldir"):
        raise ValueError(f"Geçersiz eylem: {eylem!r}. 'kur' ya da 'kaldir' kullanın.")
    ist = istemci(kimlik)
    klasor = ayar_klasoru(ist, ortam)
    yol = None if klasor is None else klasor / ist.dosya_adi
    sonuc = {
        "istemci": ist.kimlik,
        "ad": ist.ad,
        "dosya": None if yol is None else str(yol),
        "eylem": eylem,
        "sonuc": "",
        "onceki_sha256": None,
        "yeni_girdi": None,
        "diger_girdi_sayisi": 0,
        "mesaj": "",
    }
    if klasor is None or not klasor.is_dir():
        sonuc["sonuc"] = "istemci_yok"
        sonuc["mesaj"] = f"{ist.ad} bu bilgisayarda bulunamadı."
        return sonuc
    if _tasinmali(eylem, tanim):
        sonuc["sonuc"] = "tasinmali"
        sonuc["mesaj"] = TASINMALI_MESAJI
        return sonuc

    dosya_var = yol.is_file()
    if dosya_var:
        sonuc["onceki_sha256"] = _sha256(yol)
    veri, hata = _oku(yol, ist.bicim)
    girdiler = {} if hata is not None else veri.get(ist.kok_anahtar, {})
    if hata is not None or not isinstance(girdiler, dict):
        sonuc["sonuc"] = "okunamadi"
        sonuc["mesaj"] = (f"{ist.ad} ayar dosyası okunamadı; dosyaya dokunulmadı. "
                          "Yapılandırmayı elle ekleyin.")
        return sonuc

    sonuc["diger_girdi_sayisi"] = len([k for k in girdiler if k != kayit.SUNUCU_ADI])
    mevcut = girdiler.get(kayit.SUNUCU_ADI)

    if eylem == "kur":
        yeni = girdi(ist, tanim)
        sonuc["yeni_girdi"] = yeni
        if not dosya_var:
            sonuc["sonuc"] = "olustur"
        elif mevcut is None:
            sonuc["sonuc"] = "ekle"
        elif mevcut == yeni:
            sonuc["sonuc"] = "degisiklik_yok"
            sonuc["mesaj"] = f"{ist.ad} için değişiklik gerekmiyor."
            return sonuc
        else:
            sonuc["sonuc"] = "guncelle"
        sonuc["mesaj"] = (f"{ist.ad} ayar dosyasına yalnız EKLE kaydı eklenecek: {sonuc['dosya']}. "
                          "Önce dosyanın yedeği alınır; diğer kayıtlara dokunulmaz.")
        return sonuc

    if mevcut is None:
        sonuc["sonuc"] = "degisiklik_yok"
        sonuc["mesaj"] = f"{ist.ad} için değişiklik gerekmiyor."
        return sonuc
    sonuc["sonuc"] = "sil"
    sonuc["mesaj"] = (f"{ist.ad} ayar dosyasından yalnız EKLE kaydı silinecek: {sonuc['dosya']}. "
                      "Önce dosyanın yedeği alınır.")
    return sonuc


# ---------------------------------------------------------------------------
# TOML (Codex `config.toml`): standart kütüphanede TOML yazıcı yoktur. Dosyanın tamamı
# yeniden üretilmez; yalnız `[mcp_servers.ekle]` (ve alt tabloları) metin olarak çıkarılır/
# eklenir. Ardından sonuç `tomllib` ile okunur ve EKLE dışındaki her şeyin AYNEN kaldığı
# doğrulanır; doğrulanamazsa None döner (dosyaya dokunulmaz, kullanıcı elle ekler).
# ---------------------------------------------------------------------------

_TOML_BASLIK = re.compile(r"^\s*\[\[?\s*(?P<ad>[^\[\]]*?)\s*\]\]?\s*(#.*)?$")
_TOML_CIPLAK_ANAHTAR = re.compile(r"[A-Za-z0-9_-]+")


def _toml_anahtar(anahtar: str) -> str:
    return anahtar if _TOML_CIPLAK_ANAHTAR.fullmatch(anahtar) else json.dumps(anahtar, ensure_ascii=False)


def _toml_deger(deger) -> str:
    """Basit değerlerin TOML yazımı (EKLE girdisi yalnız dizgi/sayı/liste/tablo içerir)."""
    if isinstance(deger, bool):
        return "true" if deger else "false"
    if isinstance(deger, (int, float)):
        return repr(deger)
    if isinstance(deger, str):
        return json.dumps(deger, ensure_ascii=False)     # JSON dizgi kaçışları TOML'da da geçerli
    if isinstance(deger, (list, tuple)):
        return "[" + ", ".join(_toml_deger(d) for d in deger) + "]"
    if isinstance(deger, dict):
        if not deger:
            return "{}"
        return "{ " + ", ".join(f"{_toml_anahtar(str(k))} = {_toml_deger(v)}"
                                for k, v in deger.items()) + " }"
    raise ValueError(f"TOML'a yazılamayan değer: {type(deger).__name__}")


def _toml_ekle_basligi_mi(ad: str, kok_anahtar: str) -> bool:
    parcalar = [p.strip().strip('"').strip("'") for p in ad.split(".")]
    return parcalar[:2] == [kok_anahtar, kayit.SUNUCU_ADI]


def _toml_bolumu_cikar(metin: str, kok_anahtar: str) -> str:
    """`[kok.ekle]` ve `[kok.ekle.*]` tablolarını çıkarır; sonraki tablonun üstündeki
    yorum/boş satırlar (o tabloya aittir) korunur."""
    cikti: list = []
    atlanan: list = []
    atla = False
    for satir in metin.splitlines(keepends=True):
        eslesme = _TOML_BASLIK.match(satir)
        if eslesme:
            yeni_atla = _toml_ekle_basligi_mi(eslesme.group("ad"), kok_anahtar)
            if atla and not yeni_atla:
                kuyruk = []
                while atlanan and (not atlanan[-1].strip() or atlanan[-1].lstrip().startswith("#")):
                    kuyruk.insert(0, atlanan.pop())
                cikti.extend(kuyruk)
            atlanan = []
            atla = yeni_atla
        (atlanan if atla else cikti).append(satir)
    return "".join(cikti)


def _toml_ekle_disinda(veri: dict, kok_anahtar: str) -> dict:
    kopya = copy.deepcopy(veri)
    kok = kopya.get(kok_anahtar)
    if isinstance(kok, dict):
        kok.pop(kayit.SUNUCU_ADI, None)
        if not kok:
            kopya.pop(kok_anahtar)
    return kopya


def _toml_yeni_metin(eski_metin: str, eski_veri: dict, kok_anahtar: str,
                     eylem: Optional[str], yeni_girdi: Optional[dict]) -> Optional[str]:
    """Yeni dosya metni; güvenle üretilemiyorsa (doğrulama tutmazsa) None."""
    taban = _toml_bolumu_cikar(eski_metin, kok_anahtar)
    if eylem == "kur":
        if not isinstance(yeni_girdi, dict):
            return None
        sonu = "\r\n" if "\r\n" in eski_metin else "\n"
        try:
            satirlar = [f"[{kok_anahtar}.{kayit.SUNUCU_ADI}]"] + [
                f"{_toml_anahtar(str(k))} = {_toml_deger(v)}" for k, v in yeni_girdi.items()]
        except ValueError:
            return None
        if taban and not taban.endswith(("\n", "\r")):
            taban += sonu
        if taban.strip():
            taban += sonu
        taban += sonu.join(satirlar) + sonu
    try:
        yeni_veri = tomllib.loads(taban)
    except ValueError:
        return None
    if _toml_ekle_disinda(yeni_veri, kok_anahtar) != _toml_ekle_disinda(eski_veri, kok_anahtar):
        return None
    girdiler = yeni_veri.get(kok_anahtar, {})
    if eylem == "kur" and girdiler.get(kayit.SUNUCU_ADI) != yeni_girdi:
        return None
    if eylem != "kur" and kayit.SUNUCU_ADI in girdiler:
        return None
    return taban


YEDEK_EKI = ".ekle-yedek-"
EN_COK_YEDEK = 3

_ARA_DEGISTI = "Ayar dosyası bu arada değişti; işlemi yeniden başlatın."
_YAZILAMADI = "Ayar dosyası yazılamadı (uygulama açık olabilir). Uygulamayı kapatıp yeniden deneyin."


def _yedek_al(yol: Path, simdi: datetime) -> Path:
    """Dosyayı zaman damgalı adla kopyalar; aynı desendeki eski yedekleri budar."""
    yedek = yol.with_name(yol.name + YEDEK_EKI + simdi.strftime("%Y%m%d-%H%M%S"))
    shutil.copy2(yol, yedek)
    desen = yol.name + YEDEK_EKI + "*"
    yedekler = sorted(yol.parent.glob(desen))
    for eski in yedekler[:-EN_COK_YEDEK]:
        try:
            eski.unlink()
        except OSError:
            log.warning("Eski yedek silinemedi: %s", eski)
    return yedek


def uygula(p: dict, simdi: Optional[datetime] = None) -> dict:
    """Planı uygular: yalnız EKLE girdisine dokunur, önce yedek alır."""
    if p.get("sonuc") in ("degisiklik_yok", "istemci_yok", "okunamadi", "tasinmali"):
        return {"yazildi": False, "mesaj": p.get("mesaj", "")}
    ist = istemci(p["istemci"])
    yol = Path(p["dosya"]) if p.get("dosya") else None
    if yol is None:
        return {"yazildi": False, "mesaj": p.get("mesaj", "")}

    guncel_sha = _sha256(yol) if yol.is_file() else None
    if guncel_sha != p.get("onceki_sha256"):
        return {"yazildi": False, "mesaj": _ARA_DEGISTI}

    veri, hata = _oku(yol, ist.bicim)
    if hata is not None:
        return {"yazildi": False, "mesaj": _ARA_DEGISTI}

    if ist.bicim == "toml":
        # Dosya yeniden yazılmaz: yalnız [mcp_servers.ekle] bölümü metin olarak değiştirilir,
        # kullanıcının yorumları/biçimi korunur. Sonuç doğrulanamazsa hiçbir şey yazılmaz.
        try:
            with open(yol, encoding="utf-8-sig", newline="") as f:
                eski_metin = f.read() if yol.is_file() else ""
        except FileNotFoundError:
            eski_metin = ""
        except OSError:
            return {"yazildi": False, "mesaj": _YAZILAMADI}
        yeni_metin = _toml_yeni_metin(eski_metin, veri, ist.kok_anahtar,
                                      p.get("eylem"), p.get("yeni_girdi"))
        if yeni_metin is None:
            return {"yazildi": False,
                    "mesaj": (f"{ist.ad} ayar dosyası güvenle değiştirilemedi; dosyaya dokunulmadı. "
                              "Yapılandırmayı elle ekleyin.")}
    else:
        if p.get("eylem") == "kur":
            kok = veri.setdefault(ist.kok_anahtar, {})
            if not isinstance(kok, dict):
                return {"yazildi": False, "mesaj": _ARA_DEGISTI}
            kok[kayit.SUNUCU_ADI] = copy.deepcopy(p.get("yeni_girdi"))
        else:
            kok = veri.get(ist.kok_anahtar)
            if isinstance(kok, dict):
                kok.pop(kayit.SUNUCU_ADI, None)
        yeni_metin = json.dumps(veri, ensure_ascii=False, indent=2) + "\n"

    yedek: Optional[Path] = None
    if yol.is_file():
        try:
            yedek = _yedek_al(yol, simdi or datetime.now())
        except OSError:
            return {"yazildi": False, "mesaj": _YAZILAMADI}

    gecici = yol.with_name(yol.name + ".tmp")
    try:
        if ist.bicim == "toml":
            with open(gecici, "w", encoding="utf-8", newline="") as f:
                f.write(yeni_metin)
        else:
            gecici.write_text(yeni_metin, encoding="utf-8")
        os.replace(gecici, yol)
    except OSError:
        try:
            gecici.unlink()
        except OSError:
            pass
        return {"yazildi": False, "mesaj": _YAZILAMADI}

    return {
        "yazildi": True,
        "dosya": str(yol),
        "yedek": None if yedek is None else str(yedek),
        "mesaj": (f"{ist.ad} için işlem tamam. Değişikliğin geçerli olması için "
                  f"{ist.ad} uygulamasını kapatıp yeniden açın."),
    }


def kur(kimlik: str, ortam: Optional[Mapping[str, str]] = None,
        tanim: Optional[dict] = None) -> dict:
    """EKLE kaydını istemci ayar dosyasına ekler (yedekli)."""
    return uygula(plan(kimlik, "kur", ortam, tanim))


def kaldir(kimlik: str, ortam: Optional[Mapping[str, str]] = None) -> dict:
    """EKLE kaydını istemci ayar dosyasından siler (yedekli)."""
    return uygula(plan(kimlik, "kaldir", ortam))


# ---------------------------------------------------------------------------
# Bölüm 5 (D2b) — Claude Code: `~/.claude.json` ASLA doğrudan yazılmaz; kayıt yalnız
# `claude mcp ...` komutuyla, kullanıcının kendi komutu çalıştırarak yapılır.
# ---------------------------------------------------------------------------

CLAUDE_CODE_KIMLIK = "claude_code"
CLAUDE_CODE_AD = "Claude Code"
KOMUT_ZAMAN_ASIMI = 30
_CMD_OZEL_KARAKTERLER = "&|<>^%!"      # .cmd/.bat çağrısında cmd.exe için özel karakterler


def claude_code_argv(eylem: str, tanim: Optional[dict] = None) -> list:
    """Claude Code için `claude mcp ...` komut satırı (S3a sözdizimi)."""
    if eylem == "kur":
        kayit_tanimi = kayit.istemci_tanimi("stdio") if tanim is None else tanim
        return ["claude", "mcp", "add-json", kayit.SUNUCU_ADI,
                json.dumps(kayit_tanimi, ensure_ascii=False), "--scope", "user"]
    if eylem == "kaldir":
        return ["claude", "mcp", "remove", kayit.SUNUCU_ADI, "--scope", "user"]
    raise ValueError(f"Geçersiz eylem: {eylem!r}. 'kur' ya da 'kaldir' kullanın.")


def komut_metni(argv: list) -> str:
    """Kullanıcının kopyalayıp çalıştıracağı komut metni (platforma göre tırnaklama)."""
    return subprocess.list2cmdline(argv) if plat.windows_mu() else shlex.join(argv)


def claude_code_plan(eylem: str, which=shutil.which, tanim: Optional[dict] = None) -> dict:
    """Claude Code için kuru plan: hangi komutun çalıştırılacağını söyler, hiçbir şey yapmaz."""
    argv = claude_code_argv(eylem, tanim)
    metin = komut_metni(argv)
    sonuc = {
        "istemci": CLAUDE_CODE_KIMLIK,
        "ad": CLAUDE_CODE_AD,
        "dosya": None,
        "eylem": eylem,
        "sonuc": "",
        "komut": argv,
        "komut_metni": metin,
        "yurutulebilir": None,
        "mesaj": "",
    }
    bulunan = which("claude")
    if bulunan is None:
        bulunan = next((str(a) for a in yollar.claude_ikili_adaylari() if a.is_file()), None)
    sonuc["yurutulebilir"] = bulunan
    gecici = _tasinmali(eylem, tanim)
    if bulunan is None and gecici:          # geçici yolu içeren komutu elle de çalıştırtma
        sonuc["sonuc"] = "istemci_yok"
        sonuc["mesaj"] = TASINMALI_MESAJI
        return sonuc
    if bulunan is None:
        sonuc["sonuc"] = "istemci_yok"
        sonuc["mesaj"] = (f"{CLAUDE_CODE_AD} bu bilgisayarda bulunamadı. "
                          f"Elle eklemek için şu komutu çalıştırın: {metin}")
        return sonuc
    if gecici:
        sonuc["sonuc"] = "tasinmali"
        sonuc["mesaj"] = TASINMALI_MESAJI
        return sonuc
    sonuc["sonuc"] = "ekle" if eylem == "kur" else "sil"
    islem = "eklenecek" if eylem == "kur" else "silinecek"
    sonuc["mesaj"] = (f"{CLAUDE_CODE_AD}'a yalnız EKLE kaydı {islem}. "
                      f"Çalıştırılacak komut: {metin}")
    return sonuc


def claude_code_uygula(p: dict, calistir=subprocess.run) -> dict:
    """Planı uygular: `claude` komutunu çalıştırır; yalnız dönüş kodu değerlendirilir."""
    if p.get("sonuc") in ("istemci_yok", "tasinmali"):
        return {"yazildi": False, "mesaj": p.get("mesaj", "")}
    komut = list(p["komut"])
    if p.get("yurutulebilir"):          # npm kurulumunda `claude` yalnız claude.CMD'dir: tam yol gerekir
        komut[0] = p["yurutulebilir"]
    if str(komut[0]).lower().endswith((".cmd", ".bat")) and any(
            ayrac in arguman for arguman in komut[1:] for ayrac in _CMD_OZEL_KARAKTERLER):
        # cmd.exe bu karakterleri komut ayracı sayar (yol/ad içinde & % ^ ! | < >): kayıt bozulabilir.
        return {"yazildi": False,
                "mesaj": (f"{CLAUDE_CODE_AD} komutu bu yolla güvenle çalıştırılamadı; "
                          f"komutu elle çalıştırın: {p['komut_metni']}")}
    ek = {}
    if plat.mac_mu() and p.get("yurutulebilir"):    # npm kurulumu `node`u yanında arar; arayüzün PATH'i dar
        klasor = str(Path(p["yurutulebilir"]).parent)
        ek["env"] = {**os.environ, "PATH": klasor + os.pathsep + os.environ.get("PATH", "")}
    try:
        tamam = calistir(komut, capture_output=True, text=True,
                         timeout=KOMUT_ZAMAN_ASIMI, stdin=subprocess.DEVNULL,
                         creationflags=sistem.gizli_surec_bayraklari(), **ek)
    except (OSError, subprocess.SubprocessError):
        tamam = None
    if tamam is not None and getattr(tamam, "returncode", 1) == 0:
        return {"yazildi": True,
                "mesaj": (f"{CLAUDE_CODE_AD} için işlem tamam. Değişikliğin geçerli olması için "
                          f"{CLAUDE_CODE_AD}'u yeniden başlatın.")}
    return {"yazildi": False,
            "mesaj": (f"{CLAUDE_CODE_AD} komutu tamamlanamadı; "
                      f"komutu elle çalıştırın: {p['komut_metni']}")}


def onar(ortam: Optional[Mapping[str, str]] = None,
         tanim: Optional[dict] = None) -> list:
    """Güncelleme sonrası ESKİ EKLE kayıtlarını günceller (Bölüm 4).

    Yalnız `ekle` girdisi ZATEN olan ve güncel tanımdan farklı istemcilere yazar;
    kaydı olmayan istemciye kayıt EKLEMEZ, okunamayan dosyaya dokunmaz.
    """
    sonuc = []
    for ist in ISTEMCILER:
        p = plan(ist.kimlik, "kur", ortam, tanim)
        if p.get("sonuc") != "guncelle":
            continue
        uygulandi = uygula(p)
        sonuc.append({
            "istemci": ist.kimlik,
            "yazildi": bool(uygulandi.get("yazildi")),
            "mesaj": uygulandi.get("mesaj", ""),
        })
    return sonuc
