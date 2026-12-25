"""Derleme sonrası duman denemesi: `EKLE-mcp.exe` stdio ile `initialize` + `tools/list` yanıtlıyor mu?

Kullanım: python packaging/mcp_duman_denemesi.py dist/EKLE/EKLE-mcp.exe
Çıkış kodu 0 = başarılı; 1 = başarısız. Gerçek kullanıcı verisine dokunmaz: onay klasörü geçici dizindir.
Ağ yok, belge yok; yalnız protokol el sıkışması.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import threading

ZAMAN_ASIMI = 30.0
BEKLENEN_ARACLAR = {"onay_penceresini_ac", "veri_gonderme_onayi_iste"}


def _satir_oku(surec: subprocess.Popen, sonuc: list) -> None:
    sonuc.append(surec.stdout.readline())


def _istek(surec: subprocess.Popen, mesaj: dict) -> dict:
    surec.stdin.write((json.dumps(mesaj) + "\n").encode("utf-8"))
    surec.stdin.flush()
    sonuc: list = []
    kol = threading.Thread(target=_satir_oku, args=(surec, sonuc), daemon=True)
    kol.start()
    kol.join(ZAMAN_ASIMI)
    if not sonuc or not sonuc[0]:
        raise TimeoutError(f"{mesaj.get('method')} için {ZAMAN_ASIMI:.0f} sn içinde yanıt gelmedi")
    return json.loads(sonuc[0].decode("utf-8"))


def calistir(exe: str) -> int:
    ortam = dict(os.environ)
    with tempfile.TemporaryDirectory() as gecici:
        ortam["EKLE_MCP_ONAY_KLASORU"] = gecici
        mimari = os.environ.get("EKLE_DENEME_MIMARI")          # Mac: iki işlemcili pakette dilim seçimi
        onek = ["arch", f"-{mimari}"] if mimari and sys.platform == "darwin" else []
        surec = subprocess.Popen([*onek, exe, "--mcp"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                 stderr=subprocess.DEVNULL, env=ortam)
        try:
            baslat = _istek(surec, {
                "jsonrpc": "2.0", "id": 1, "method": "initialize",
                "params": {"protocolVersion": "2024-11-05", "capabilities": {},
                           "clientInfo": {"name": "ekle-duman", "version": "1"}}})
            if "result" not in baslat:
                print(f"initialize başarısız: {baslat}")
                return 1
            surec.stdin.write((json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"})
                               + "\n").encode("utf-8"))
            surec.stdin.flush()
            liste = _istek(surec, {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}})
            araclar = {a["name"] for a in liste.get("result", {}).get("tools", [])}
            eksik = BEKLENEN_ARACLAR - araclar
            if eksik:
                print(f"tools/list eksik araç: {sorted(eksik)} (gelen {len(araclar)})")
                return 1
            print(f"MCP duman denemesi başarılı: {len(araclar)} araç")
            return 0
        except Exception as hata:  # noqa: BLE001 — her hata derlemeyi durdurmalı
            print(f"MCP duman denemesi başarısız: {hata}")
            return 1
        finally:
            surec.kill()


if __name__ == "__main__":
    if len(sys.argv) != 2:
        print(__doc__)
        sys.exit(2)
    sys.exit(calistir(sys.argv[1]))
