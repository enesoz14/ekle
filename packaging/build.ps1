# EKLE: uygulamayı (dist\EKLE\EKLE.exe) ve kurulum dosyasını (installer\EKLE_Kurulum_<sürüm>.exe) üretir,
# ayrıca güncelleme manifesti örneğini (installer\latest.json) yazar.
param([switch]$SadeceKurulum)   # -SadeceKurulum: dist\EKLE hazırsa PyInstaller'ı atla, yalnız Inno kurulum dosyasını yeniden üret
$ErrorActionPreference = "Stop"
$root = Split-Path $PSScriptRoot -Parent
Set-Location $root

$ver = (Select-String -Path src\version.py -Pattern '^APP_VERSION\s*=\s*"([^"]+)"').Matches[0].Groups[1].Value
Write-Host "Sürüm: $ver"

$mcpExe = "dist\EKLE\EKLE-mcp.exe"
if ($SadeceKurulum) {
    if (-not (Test-Path $mcpExe) -or -not (Test-Path "dist\EKLE\EKLE.exe")) { throw "dist\EKLE hazır değil; -SadeceKurulum kullanılamaz" }
    Write-Host "PyInstaller atlandı (-SadeceKurulum): mevcut dist\EKLE kullanılıyor"
} else {
    $work = Join-Path $env:TEMP "ekle_pyi_build"
    & .venv\Scripts\python.exe -m PyInstaller packaging\ekle.spec --noconfirm --clean --distpath dist --workpath $work --log-level WARN
    if ($LASTEXITCODE -ne 0) { throw "PyInstaller başarısız" }

    # KUSUR-50: MCP girişi (konsollu EKLE-mcp.exe) yoksa ya da protokolü yanıtlamıyorsa derleme BAŞARISIZ sayılır.
    if (-not (Test-Path $mcpExe)) { throw "EKLE-mcp.exe üretilmedi: $mcpExe" }
    & .venv\Scripts\python.exe packaging\mcp_duman_denemesi.py $mcpExe
    if ($LASTEXITCODE -ne 0) { throw "EKLE-mcp.exe duman denemesi (initialize + tools/list) başarısız" }
    & dist\EKLE\EKLE.exe --mcp-istemci-listele | Out-Null
    if ($LASTEXITCODE -ne 0) { throw "EKLE.exe --mcp-istemci-listele başarısız (kod $LASTEXITCODE)" }
}

$iscc = @(
    "$env:LOCALAPPDATA\Programs\Inno Setup 6\ISCC.exe",
    "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe",
    "$env:ProgramFiles\Inno Setup 6\ISCC.exe"
) | Where-Object { Test-Path $_ } | Select-Object -First 1
if (-not $iscc) { throw "Inno Setup 6 bulunamadı: winget install JRSoftware.InnoSetup" }

& $iscc packaging\ekle_setup.iss "/DAppVersion=$ver" /Q
if ($LASTEXITCODE -ne 0) { throw "Inno Setup başarısız" }

$setup = "installer\EKLE_Kurulum_$ver.exe"
$sha = (Get-FileHash $setup -Algorithm SHA256).Hash.ToLower()
$depo = (Select-String -Path src\version.py -Pattern '^GUNCELLEME_DEPOSU\s*=\s*"([^"]+)"').Matches[0].Groups[1].Value
$notlar = "Bu sürümde neler değişti?"
if (Test-Path installer\SURUM_NOTU.txt) { $notlar = (Get-Content installer\SURUM_NOTU.txt -Raw -Encoding utf8).Trim() }
$json = [ordered]@{
    version = $ver
    url     = "https://github.com/$depo/releases/download/v$ver/EKLE_Kurulum_$ver.exe"
    sha256  = $sha
    notes   = $notlar
} | ConvertTo-Json
# BOM'suz UTF-8 (updater json.loads ile okur; BOM ayrıştırmayı bozar).
[System.IO.File]::WriteAllText((Join-Path $root "installer\latest.json"), $json, (New-Object System.Text.UTF8Encoding $false))
Write-Host "Hazır: $setup"
Write-Host "Yayın: https://github.com/$depo/releases/new  ->  etiket v$ver, iki dosya yükle: $setup ve installer\latest.json"
