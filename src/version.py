"""Uygulama sürümü ve güncelleme bildirimi (manifest) adresi.

Yeni sürüm yayınlarken: APP_VERSION'ı artırın ve ``packaging\\build.ps1`` çalıştırın. Bu betik kurulum dosyasını
(``installer\\EKLE_Kurulum_<sürüm>.exe``) üretir, ``installer\\latest.json`` dosyasını da (sürüm, adres, SHA-256,
``installer\\SURUM_NOTU.txt`` metni) kendisi yazar. İkisi birlikte ``v<sürüm>`` etiketli GitHub sürümüne yüklenir;
program ``UPDATE_MANIFEST_URL`` adresinden bu ``latest.json`` dosyasını okur.
"""

APP_VERSION = "1.0"

# latest.json'un https adresi. Boşsa güncelleme kontrolü kapalıdır.
# GitHub Releases. "enesoz14/ekle" tek herkese açık depodur: kaynak kod (AGPL-3.0-or-later), tanıtım ve sürümler
# (kurulum dosyası ile latest.json) aynı yerde durur (23.12.2026 kararı).
# "latest/download" her zaman en son yayımlanan sürümün latest.json'unu verir; adres sürümden sürüme değişmez.
GUNCELLEME_DEPOSU = "enesoz14/ekle"
UPDATE_MANIFEST_URL = f"https://github.com/{GUNCELLEME_DEPOSU}/releases/latest/download/latest.json"
