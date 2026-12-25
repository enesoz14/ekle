@echo off
rem EKLE icin gerekli lokal yapay zeka modellerini indirir. Internet gerekir.
rem   pull_models.cmd            -> hepsi (qwen2.5:7b + bge-m3 + qwen2.5:14b, yaklasik 15 GB)
rem   pull_models.cmd kucuk      -> qwen2.5:7b + bge-m3 (yaklasik 6 GB)
rem   pull_models.cmd buyuk      -> qwen2.5:14b (yaklasik 9 GB)
rem Ollama kurulumu bitince kendi arayuzunu/sunucusunu baslatir; sunucu hazir olana kadar bekler,
rem baglanti kopmasi (sunucu yeniden basladiginda) olursa her modeli 5 kez dener.
chcp 65001 >nul
set "OLLAMA=%LOCALAPPDATA%\Programs\Ollama\ollama.exe"
if not exist "%OLLAMA%" (
  echo Ollama bulunamadi: %OLLAMA%
  pause
  exit /b 1
)
set KUCUK=0
set BUYUK=0
set HATA=0
set SUNUCUM=0
if "%~1"=="" (
  set KUCUK=1
  set BUYUK=1
)
for %%A in (%*) do (
  if /I "%%~A"=="kucuk" set KUCUK=1
  if /I "%%~A"=="buyuk" set BUYUK=1
)

rem Ollama'nin kendi arayuzu (ollama app.exe) ve artakalan sunucular bizim sunucuyla cakisir
rem (kurulum sonrasi sunucu olur, indirme sirasinda kopar); once hepsini kapatip tek sunucu baslatiriz.
curl.exe -s -f -m 3 http://127.0.0.1:11434/ >nul 2>&1
if errorlevel 1 call :sunucu_baslat
curl.exe -s -f -m 3 http://127.0.0.1:11434/ >nul 2>&1
if errorlevel 1 (
  echo Ollama servisi baslatilamadi. Bilgisayari yeniden baslatip bu dosyayi tekrar calistirin.
  call :sunucu_kapat
  pause
  exit /b 3
)

if "%KUCUK%"=="1" (
  echo.
  echo qwen2.5:7b ^(metin analizi / ceviri, yaklasik 4,7 GB^)
  call :cek qwen2.5:7b
  echo.
  echo bge-m3 ^(embedding, yaklasik 1,2 GB^)
  call :cek bge-m3
)
if "%BUYUK%"=="1" (
  echo.
  echo qwen2.5:14b ^(guclu hakem modeli, yaklasik 9 GB^)
  call :cek qwen2.5:14b
)
echo.
call :sunucu_kapat
if "%HATA%"=="1" (
  echo Bazi modeller indirilemedi. Internet baglantinizi kontrol edip bu dosyayi yeniden calistirin.
  pause
  exit /b 2
)
echo Tamamlandi. Bu pencereyi kapatabilirsiniz.
timeout /t 5 >nul
exit /b 0

:sunucu_baslat
rem Eski Ollama islemlerini kapatir, tek bir "ollama serve" baslatir ve hazir olmasini bekler.
echo Ollama servisi hazirlaniyor, lutfen bekleyin...
taskkill /F /IM "ollama app.exe" >nul 2>&1
taskkill /F /IM ollama.exe >nul 2>&1
timeout /t 2 /nobreak >nul
rem Indirme ekran karti gerektirmez. Bazi surucu/sanal ekran kartlarinda Ollama'nin GPU taramasi sunucuyu
rem sessizce coker (Sandbox'ta ~20 sn sonra baglanti kopuyordu); bu gecici sunucu GPU'suz calisir.
rem Is bitince :sunucu_kapat bu sunucuyu kapatip Ollama'yi normal haline dondurur.
set SUNUCUM=1
set "CUDA_VISIBLE_DEVICES=-1"
set "HIP_VISIBLE_DEVICES=-1"
set "GGML_VK_VISIBLE_DEVICES=-1"
set "OLLAMA_VULKAN=0"
start "" /b "%OLLAMA%" serve >nul 2>&1
call :sunucu_hazir
exit /b %errorlevel%

:sunucu_kapat
rem Yalniz kendi baslattigimiz GPU'suz sunucuyu kapatir; normal sunucuyu arka planda (pencere acmadan) yeniden baslatir.
if not "%SUNUCUM%"=="1" exit /b 0
taskkill /F /IM ollama.exe >nul 2>&1
set "CUDA_VISIBLE_DEVICES="
set "HIP_VISIBLE_DEVICES="
set "GGML_VK_VISIBLE_DEVICES="
set "OLLAMA_VULKAN="
rem Ollama'nin karsilama penceresi acilmasin: arayuzu degil, penceresiz (gizli) normal sunucuyu baslat.
powershell -NoProfile -Command "Start-Process -FilePath '%OLLAMA%' -ArgumentList 'serve' -WindowStyle Hidden" >nul 2>&1
exit /b 0

:sunucu_hazir
rem En fazla ~90 sn bekler. "ollama list" kullanilmaz: sunucu yokken Ollama arayuzunu yeniden acar.
for /L %%I in (1,1,45) do (
  curl.exe -s -f -m 3 http://127.0.0.1:11434/ >nul 2>&1
  if not errorlevel 1 exit /b 0
  timeout /t 2 /nobreak >nul
)
exit /b 1

:cek
rem %1 = model adi; basarisizsa 5 kez dener (kismi indirme kaldigi yerden surer).
for /L %%T in (1,1,5) do (
  echo   ^>^> %1 INDIRILIYOR - lutfen bekleyin ^(internet hizina gore birkac dakika surebilir; pencereyi kapatmayin^)...
  "%OLLAMA%" pull %1
  if not errorlevel 1 (
    echo   ^>^> %1 INDIRILDI.
    exit /b 0
  )
  echo Yeniden deneniyor ^(%%T/5^)...
  curl.exe -s -f -m 3 http://127.0.0.1:11434/ >nul 2>&1
  if errorlevel 1 call :sunucu_baslat
)
set HATA=1
exit /b 1
