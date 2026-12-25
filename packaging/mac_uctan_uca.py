"""Paketli uygulamayla `test_data` örnek davasının uçtan uca işlenmesi (MCP stdio üzerinden).

Kullanım: python packaging/mac_uctan_uca.py <ikili>
  Mac:     dist/EKLE.app/Contents/MacOS/EKLE
  Windows: dist/EKLE/EKLE-mcp.exe
Çıkış kodu 0 = başarılı. Örnek dava geçici klasöre kopyalanır; kullanıcı ayarlarına, onaylara ve günlüklere
dokunulmaz (ilgili ortam değişkenleri geçici klasöre verilir). Denetlenenler: PDF üretildi, taranmış sayfa paketli
uygulamada yazıya çevrildi, Mac'te PDF yazı tipi Noto (₺ işareti).
"""

from __future__ import annotations

import json
import os
import queue
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

KOK = Path(__file__).resolve().parents[1]
CAGRI_SINIRI = 300.0       # saniye; ilk çağrıda paket açılışı da buna dahil
TOPLAM_TARAMA_SINIRI = 600.0


class Hata(RuntimeError):
    pass


class Istemci:
    """Satır satır JSON-RPC: tek okuyucu iş parçacığı, yanıtlar kimlikle eşleştirilir."""

    def __init__(self, ikili: str, ortam: dict) -> None:
        mimari = os.environ.get("EKLE_DENEME_MIMARI")          # Mac: iki işlemcili pakette dilim seçimi
        onek = ["arch", f"-{mimari}"] if mimari and sys.platform == "darwin" else []
        self.surec = subprocess.Popen([*onek, ikili, "--mcp"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                      stderr=subprocess.DEVNULL, env=ortam)
        self.satirlar: queue.Queue = queue.Queue()
        self.sira = 0
        threading.Thread(target=self._oku, daemon=True).start()

    def _oku(self) -> None:
        for satir in self.surec.stdout:
            self.satirlar.put(satir)
        self.satirlar.put(b"")

    def gonder(self, mesaj: dict) -> None:
        self.surec.stdin.write((json.dumps(mesaj) + "\n").encode("utf-8"))
        self.surec.stdin.flush()

    def istek(self, yontem: str, params: dict) -> dict:
        self.sira += 1
        self.gonder({"jsonrpc": "2.0", "id": self.sira, "method": yontem, "params": params})
        bitis = time.monotonic() + CAGRI_SINIRI
        while True:
            try:
                satir = self.satirlar.get(timeout=max(0.1, bitis - time.monotonic()))
            except queue.Empty:
                raise Hata(f"{yontem}: {CAGRI_SINIRI:.0f} sn içinde yanıt gelmedi") from None
            if not satir:
                raise Hata(f"{yontem}: uygulama kapandı (çıkış kodu {self.surec.poll()})")
            try:
                veri = json.loads(satir.decode("utf-8"))
            except ValueError:
                continue
            if veri.get("id") == self.sira:
                if "error" in veri:
                    raise Hata(f"{yontem}: {veri['error']}")
                return veri["result"]

    def arac(self, ad: str, argumanlar: dict | None = None) -> dict:
        sonuc = self.istek("tools/call", {"name": ad, "arguments": argumanlar or {}})
        metin = "".join(p.get("text", "") for p in sonuc.get("content", []))
        if sonuc.get("isError"):
            raise Hata(f"{ad}: {metin}")
        print(f"  {ad}: tamam", flush=True)
        try:
            return json.loads(metin)
        except ValueError:
            raise Hata(f"{ad}: yanıt JSON değil") from None


def _denetle(cikti: Path) -> None:
    pdfler = [p for p in cikti.rglob("*.pdf") if "_calisma" not in p.parts]
    if not pdfler:
        raise Hata("Çıktı klasöründe PDF yok")
    onbellek = list(cikti.rglob("ocr_onbellek/*.json"))
    if not onbellek:
        raise Hata("Yazı tanıma çalışmadı: taranmış sayfa için önbellek kaydı yok")
    print(f"  çıktı: {len(pdfler)} PDF; yazı tanıma kaydı: {len(onbellek)}", flush=True)
    if sys.platform == "darwin":
        import pymupdf

        yazilar = set()
        for yol in pdfler:
            with pymupdf.open(yol) as pdf:
                for sayfa in pdf:
                    yazilar.update(f[3] for f in sayfa.get_fonts())
        if not any("Noto" in ad for ad in yazilar):
            raise Hata(f"Mac PDF'inde Noto yazı tipi yok (₺ görünmeyebilir): {sorted(yazilar)}")
        print("  PDF yazı tipi: Noto", flush=True)


def calistir(ikili: str) -> int:
    veri = KOK / "test_data"
    with tempfile.TemporaryDirectory(prefix="ekle_uctan_uca_", ignore_cleanup_errors=True) as gecici:
        kok = Path(gecici)
        shutil.copy2(veri / "dilekce_ornek.docx", kok / "dilekce_ornek.docx")
        shutil.copytree(veri / "client_folder", kok / "client_folder")
        cikti = kok / "cikti"
        ortam = dict(os.environ)
        ortam.pop("EKLE_MCP_IZINLI_KOKLER", None)
        ortam["EKLE_AYAR_KLASORU"] = str(kok / "ayar")
        ortam["EKLE_MCP_ONAY_KLASORU"] = str(kok / "onay")
        for degisken in (("LOCALAPPDATA", "APPDATA") if os.name == "nt" else ("HOME",)):
            (kok / degisken).mkdir()
            ortam[degisken] = str(kok / degisken)
        istemci = Istemci(ikili, ortam)
        try:
            istemci.istek("initialize", {"protocolVersion": "2024-11-05", "capabilities": {},
                                         "clientInfo": {"name": "ekle-uctan-uca", "version": "1"}})
            istemci.gonder({"jsonrpc": "2.0", "method": "notifications/initialized"})
            istemci.arac("dava_ac", {"dilekce": str(kok / "dilekce_ornek.docx"),
                                     "klasor": str(kok / "client_folder"), "cikti": str(cikti)})
            istemci.arac("dilekce_analiz")
            istemci.arac("kararlari_tamamla", {"onayla": True})
            tarama = istemci.arac("klasor_tara")
            bitis = time.monotonic() + TOPLAM_TARAMA_SINIRI
            while tarama.get("durum") == "taraniyor":
                if time.monotonic() > bitis:
                    raise Hata("Klasör taraması bitmedi")
                tarama = istemci.arac("tarama_durumu", {"bekle_sn": 30})
            eslesme = istemci.arac("ek_eslestir")
            if not eslesme.get("eslesme_sayisi"):
                raise Hata("Hiç eşleşme yok")
            print(f"  belge: {tarama.get('belge_sayisi')}; eşleşme: {eslesme['eslesme_sayisi']}", flush=True)
            istemci.arac("disa_aktar", {"mod": "İkisi"})
            _denetle(cikti)
        except (Hata, OSError) as hata:
            print(f"Uçtan uca deneme başarısız: {hata}", flush=True)
            return 1
        finally:
            istemci.surec.kill()
            istemci.surec.wait()
    print("Uçtan uca deneme başarılı", flush=True)
    return 0


if __name__ == "__main__":
    for akis in (sys.stdout, sys.stderr):
        akis.reconfigure(encoding="utf-8", errors="replace")
    if len(sys.argv) != 2:
        print(__doc__)
        sys.exit(2)
    sys.exit(calistir(str(Path(sys.argv[1]).resolve())))
