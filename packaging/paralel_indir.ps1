# EKLE kurulum sihirbazi yardimcisi: buyuk dosyayi cok baglantili (paralel aralik istekleri) indirir.
#
# Neden: GitHub (Ollama/Tesseract kurulum dosyalari) tek baglantiyi ~0,2-0,4 MB/sn'ye kisiyor; 48 paralel
# baglantida ayni hat ~6-8 MB/sn veriyor (24.11.2026 olcumu). Windows'un kendi curl.exe'si (>= 7.68) kullanilir.
#
# Cikis kodu: 0 = dosya hazir ve dogrulandi; 1 = basarisiz (sihirbaz eski tek baglantili yonteme doner);
#             2 = kullanici iptal etti (iptal dosyasi olusturuldu).
# Durum dosyasi (tek satir, '|' ile ayrili): durum|inen_bayt|toplam_bayt|hiz_bayt_sn|kalan_sn|mesaj
#   durum: HAZIRLIK, INDIRIYOR, BIRLESTIR, DOGRULA, TAMAM, HATA, IPTAL (mesaj yalnizca ASCII kod)
# Hicbir kullanici verisi gonderilmez: yalnizca GET (HEAD + aralikli GET) ve GitHub API'den surum ozeti okunur.
param(
  [Parameter(Mandatory = $true)][string]$Url,
  [Parameter(Mandatory = $true)][string]$Out,
  [Parameter(Mandatory = $true)][string]$Status,
  [string]$Cancel = '',
  [string]$Digest = '',
  [int]$Parallel = 48,
  [int]$ChunkMB = 8,
  [int]$Rounds = 4,
  [int]$StallSeconds = 90
)

$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
try { [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12 } catch { }

$curl = Join-Path $env:SystemRoot 'System32\curl.exe'
$dir = $Out + '.parca'
$birlesim = $Out + '.birlesim'

function Yaz([string]$durum, [long]$inen = 0, [long]$toplam = 0, [long]$hiz = 0, [long]$kalan = -1, [string]$mesaj = '') {
  $mesaj = ($mesaj -replace '[^A-Za-z0-9_\-\.]', '_')
  $satir = '{0}|{1}|{2}|{3}|{4}|{5}' -f $durum, $inen, $toplam, $hiz, $kalan, $mesaj
  try {
    $gecici = $Status + '.tmp'
    [IO.File]::WriteAllText($gecici, $satir)
    [IO.File]::Copy($gecici, $Status, $true)
  } catch { }
}

function Iptal { return ($Cancel -ne '') -and (Test-Path -LiteralPath $Cancel) }

function Temizle {
  try { if (Test-Path -LiteralPath $dir) { Remove-Item -LiteralPath $dir -Recurse -Force } } catch { }
  try { if (Test-Path -LiteralPath $birlesim) { Remove-Item -LiteralPath $birlesim -Force } } catch { }
}

# HEAD + yonlendirmeleri izle: son adres, boyut, aralik destegi ve (varsa) GitHub surum bilgisi.
function Coz {
  $b = & $curl -s -I -L --max-time 30 --connect-timeout 15 -- $Url 2>$null
  if ($LASTEXITCODE -ne 0 -or -not $b) { throw 'cozumleme-basarisiz' }
  $simdi = $Url
  $boyut = -1
  $aralik = $false
  $gh = $null
  if ($Url -match 'github\.com/([^/]+/[^/]+)/releases/download/([^/]+)/([^/?#]+)') {
    $gh = @{ repo = $Matches[1]; tag = $Matches[2]; ad = $Matches[3] }
  }
  foreach ($s in ($b -split "`r?`n")) {
    if ($s -match '^HTTP/') { $boyut = -1; $aralik = $false }
    elseif ($s -match '^content-length:\s*(\d+)') { $boyut = [int64]$Matches[1] }
    elseif ($s -match '^accept-ranges:\s*bytes') { $aralik = $true }
    elseif ($s -match '^location:\s*(\S+)') {
      $simdi = ([uri]::new([uri]$simdi, $Matches[1])).AbsoluteUri
      if ($simdi -match 'github\.com/([^/]+/[^/]+)/releases/download/([^/]+)/([^/?#]+)') {
        $gh = @{ repo = $Matches[1]; tag = $Matches[2]; ad = $Matches[3] }
      }
    }
  }
  if ($boyut -le 0) { throw 'boyut-yok' }
  if (-not $aralik) { throw 'aralik-yok' }
  return @{ url = $simdi; boyut = $boyut; gh = $gh }
}

function ApiOzet($gh) {
  if (-not $gh) { return '' }
  try {
    $r = Invoke-RestMethod -TimeoutSec 20 -Headers @{ 'User-Agent' = 'istemci' } `
      -Uri ('https://api.github.com/repos/{0}/releases/tags/{1}' -f $gh.repo, $gh.tag)
    $a = $r.assets | Where-Object { $_.name -eq $gh.ad } | Select-Object -First 1
    if ($a -and ($a.digest -match '^sha256:([0-9a-fA-F]{64})$')) { return $Matches[1] }
  } catch { }
  return ''
}

try {
  Yaz 'HAZIRLIK'
  if (-not (Test-Path -LiteralPath $curl)) { throw 'curl-yok' }
  $sur = & $curl --version 2>$null | Select-Object -First 1
  if (-not ($sur -match 'curl (\d+)\.(\d+)') -or ([version]('{0}.{1}' -f $Matches[1], $Matches[2])) -lt [version]'7.68') { throw 'curl-eski' }

  $cozum = Coz
  $toplam = [int64]$cozum.boyut
  # Kucuk dosyada parca sayisi baglanti sayisini gecsin ki hepsi isleyebilsin; buyukte parca 8 MB.
  $parca = [math]::Max([int64]1MB, [math]::Min([int64]$ChunkMB * 1MB, [int64][math]::Ceiling($toplam / [double]$Parallel)))
  $n = [int][math]::Ceiling($toplam / [double]$parca)

  if (Test-Path -LiteralPath $dir) { Remove-Item -LiteralPath $dir -Recurse -Force }
  New-Item -ItemType Directory -Force -Path $dir | Out-Null

  function ParcaYol([int]$i) { return (Join-Path $dir ('p{0:D5}' -f $i)) }
  function ParcaBoyu([int]$i) { return [int64][math]::Min($parca, $toplam - [int64]$i * $parca) }
  function ParcaTamam([int]$i) {
    $f = [IO.FileInfo]::new((ParcaYol $i))
    return $f.Exists -and ($f.Length -eq (ParcaBoyu $i))
  }
  function Inen {
    $t = [int64]0
    for ($i = 0; $i -lt $n; $i++) {
      $f = [IO.FileInfo]::new((ParcaYol $i))
      if ($f.Exists) { $t += [math]::Min($f.Length, (ParcaBoyu $i)) }
    }
    return $t
  }

  $ornekler = New-Object System.Collections.Generic.Queue[object]
  for ($tur = 1; $tur -le $Rounds; $tur++) {
    $eksik = @(0..($n - 1) | Where-Object { -not (ParcaTamam $_) })
    if ($eksik.Count -eq 0) { break }
    if ($tur -gt 1) { $cozum = Coz }          # imzali adres suresi dolmus olabilir: yenile

    $sb = New-Object System.Text.StringBuilder
    $k = 0
    foreach ($i in $eksik) {
      $bas = [int64]$i * $parca
      $son = $bas + (ParcaBoyu $i) - 1
      [void]$sb.AppendLine('url = "' + $cozum.url + '"')
      [void]$sb.AppendLine('output = "' + ((ParcaYol $i) -replace '\\', '/') + '"')
      [void]$sb.AppendLine('range = "' + $bas + '-' + $son + '"')
      [void]$sb.AppendLine('fail')
      [void]$sb.AppendLine('retry = 3')
      [void]$sb.AppendLine('retry-delay = 2')
      [void]$sb.AppendLine('connect-timeout = 20')
      [void]$sb.AppendLine('max-time = 900')
      $k++
      if ($k -lt $eksik.Count) { [void]$sb.AppendLine('next') }
    }
    $cfg = Join-Path $dir 'curl.cfg'
    [IO.File]::WriteAllText($cfg, $sb.ToString())

    $p = Start-Process -FilePath $curl -PassThru -WindowStyle Hidden `
      -ArgumentList ('-Z --parallel-max {0} -s -S -K "{1}"' -f $Parallel, $cfg)
    $enSon = Inen
    $artis = Get-Date
    while (-not $p.HasExited) {
      if (Iptal) {
        try { $p.Kill() } catch { }
        Temizle
        Yaz 'IPTAL'
        exit 2
      }
      $inen = Inen
      $simdi = Get-Date
      $ornekler.Enqueue(@($simdi, $inen))
      while ($ornekler.Count -gt 12) { [void]$ornekler.Dequeue() }
      $ilk = $ornekler.Peek()
      $sn = ($simdi - $ilk[0]).TotalSeconds
      $hiz = if ($sn -gt 1) { [int64](($inen - $ilk[1]) / $sn) } else { 0 }
      $kalan = if ($hiz -gt 0) { [int64](($toplam - $inen) / $hiz) } else { -1 }
      Yaz 'INDIRIYOR' $inen $toplam $hiz $kalan ('tur' + $tur)
      if ($inen -gt $enSon) { $enSon = $inen; $artis = $simdi }
      elseif (($simdi - $artis).TotalSeconds -gt $StallSeconds) { try { $p.Kill() } catch { }; break }
      Start-Sleep -Milliseconds 500
    }
    try { $p.WaitForExit(5000) | Out-Null } catch { }
  }

  $eksik = @(0..($n - 1) | Where-Object { -not (ParcaTamam $_) })
  if ($eksik.Count -gt 0) { throw 'parcalar-eksik' }
  if (Iptal) { Temizle; Yaz 'IPTAL'; exit 2 }

  # Parcalari sirayla birlestir (her parca eklenince silinir: disk iki kat dolmasin).
  Yaz 'BIRLESTIR' $toplam $toplam
  $fs = [IO.File]::Create($birlesim)
  try {
    $tampon = New-Object byte[] 4194304
    for ($i = 0; $i -lt $n; $i++) {
      $f = ParcaYol $i
      $girdi = [IO.File]::OpenRead($f)
      try {
        while (($r = $girdi.Read($tampon, 0, $tampon.Length)) -gt 0) { $fs.Write($tampon, 0, $r) }
      } finally { $girdi.Close() }
      Remove-Item -LiteralPath $f -Force
    }
  } finally { $fs.Close() }
  if ((Get-Item -LiteralPath $birlesim).Length -ne $toplam) { throw 'boyut-uyusmuyor' }

  # Ozet dogrulamasi: verilmisse onu, yoksa GitHub'in surum ozetini (varsa) kullanir.
  $beklenen = $Digest
  if (-not $beklenen) { $beklenen = ApiOzet $cozum.gh }
  if ($beklenen) {
    Yaz 'DOGRULA' $toplam $toplam
    $gercek = (Get-FileHash -Algorithm SHA256 -LiteralPath $birlesim).Hash
    if ($gercek -ne $beklenen) { throw 'ozet-uyusmuyor' }
  }

  if (Test-Path -LiteralPath $Out) { Remove-Item -LiteralPath $Out -Force }
  Move-Item -LiteralPath $birlesim -Destination $Out -Force
  Temizle
  Yaz 'TAMAM' $toplam $toplam 0 0 ($(if ($beklenen) { 'ozet-dogrulandi' } else { 'boyut-dogrulandi' }))
  exit 0
} catch {
  $kod = $_.Exception.Message
  Temizle
  Yaz 'HATA' 0 0 0 -1 $kod
  exit 1
}
