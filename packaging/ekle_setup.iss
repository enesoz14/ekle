; EKLE kurulum betiği (Inno Setup 6.1+) — derleme: packaging\build.ps1
; Sürüm build.ps1 tarafından src\version.py'den okunup /DAppVersion=... ile verilir (numara burada yazılmaz).
#ifndef AppVersion
  #error Sürüm verilmedi: packaging\build.ps1 ile derleyin (/DAppVersion=...)
#endif
#define AppName "EKLE"
#define AppExe "EKLE.exe"
; İndirilen kurulum dosyaları sürüm ve SHA-256 özetiyle sabittir: özet tutmayan dosya çalıştırılmaz. Sürüm
; yükseltirken adres ile özet BİRLİKTE değiştirilir (özet: GitHub sürüm kaydı ya da winget kaydı).
; Ollama 0.40.18 (EKLE ile denenen sürüm), 1.953.587.080 bayt.
#define OllamaUrl "https://github.com/ollama/ollama/releases/download/v0.40.18/OllamaSetup.exe"
#define OllamaSha256 "ad2bb47aa969b21cf8dd81b2d9f9a6d5030270ed242ef55087118c37c510acc2"
; Tesseract 5.4.0.20240606, 50.175.248 bayt.
#define TesseractUrl "https://github.com/UB-Mannheim/tesseract/releases/download/v5.4.0.20240606/tesseract-ocr-w64-setup-5.4.0.20240606.exe"
#define TesseractSha256 "c885fff6998e0608ba4bb8ab51436e1c6775c2bafc2559a19b423e18678b60c9"

[Setup]
AppId={{6B1F3C52-8E2A-4D7B-9A41-0E4100000001}
AppName={#AppName}
AppVersion={#AppVersion}
AppPublisher=Enes Özhan
AppCopyright=© 2026 Enes Özhan. Lisans: GNU AGPL-3.0-or-later
; Kurulum dosyasının "Özellikler > Ayrıntılar" bilgileri.
VersionInfoVersion={#AppVersion}
VersionInfoProductName={#AppName}
VersionInfoDescription={#AppName} Kurulumu
VersionInfoCopyright=© 2026 Enes Özhan. Lisans: GNU AGPL-3.0-or-later
DefaultDirName={autopf}\{#AppName}
DefaultGroupName={#AppName}
UninstallDisplayIcon={app}\{#AppExe}
SetupIconFile=..\src\ui\resources\ekle.ico
OutputDir=..\installer
OutputBaseFilename=EKLE_Kurulum_{#AppVersion}
Compression=lzma2/max
SolidCompression=yes
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
WizardStyle=modern
DisableProgramGroupPage=yes
CloseApplications=yes

[Languages]
Name: "turkish"; MessagesFile: "compiler:Languages\Turkish.isl"

[Messages]
; Inno'nun Türkçe çevirisi son sayfada "Sonraki" der; düğmenin adı "Kur"dur.
turkish.ReadyLabel2a=Kurmak için Kur düğmesine, seçimlerinizi değiştirmek için Önceki düğmesine tıklayın.
turkish.ReadyLabel2b=Kurmak için Kur düğmesine tıklayın.

[Types]
; Dosyalar her türde aynıdır (tek motor, tek güncelleme); fark kısayollar ve yapay zekâ uygulaması kaydıdır.
; İlk sıradaki tür varsayılandır: "İkisi birden".
Name: "ikisi"; Description: "İkisi birden (önerilen)"
Name: "masaustu"; Description: "Masaüstü uygulaması"
Name: "mcp"; Description: "Yapay zekâ uygulaması bağlantısı (MCP)"

[Components]
Name: "masaustu"; Description: "Masaüstü uygulaması (kısayollar)"; Types: ikisi masaustu
Name: "mcp"; Description: "Yapay zekâ uygulaması bağlantısı (MCP)"; Types: ikisi mcp

[Tasks]
Name: "desktopicon"; Description: "Masaüstüne kısayol oluştur"; GroupDescription: "Ek kısayollar:"; Components: masaustu

[Files]
Source: "..\dist\EKLE\*"; DestDir: "{app}"; Flags: recursesubdirs createallsubdirs ignoreversion
; Lisans metinleri kurulum klasörünün kökünde de durur.
Source: "..\LICENSE"; DestDir: "{app}"; DestName: "LISANS.txt"; Flags: ignoreversion
Source: "..\UCUNCU_TARAF_LISANSLARI.txt"; DestDir: "{app}"; Flags: ignoreversion
; pull_models.cmd: elle yedek yol (modelleri EKLE ilk açılışta kendisi indirir; sorun olursa Başlat menüsünden çalıştırılır).
Source: "pull_models.cmd"; DestDir: "{app}"; Flags: ignoreversion
; Çok bağlantılı hızlı indirme yardımcısı (yalnız kurulum sırasında geçici klasöre açılır; kurulmaz).
Source: "paralel_indir.ps1"; Flags: dontcopy

[Icons]
Name: "{group}\{#AppName}"; Filename: "{app}\{#AppExe}"; Components: masaustu
; Yalnız MCP türünde de masaüstü penceresi gerekir: onay yalnız orada verilir.
Name: "{group}\EKLE (onay ve ayarlar)"; Filename: "{app}\{#AppExe}"; Check: SadeceMcp
Name: "{group}\Yapay zeka modellerini indir"; Filename: "{app}\pull_models.cmd"
Name: "{group}\{#AppName} Kaldır"; Filename: "{uninstallexe}"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\{#AppExe}"; Tasks: desktopicon; Components: masaustu

[Run]
; Sessiz güncelleme: yapay zekâ uygulaması kayıtlarını onar (kayıt yoksa ekleme YAPILMAZ).
Filename: "{app}\{#AppExe}"; Parameters: "--mcp-istemci-onar"; Flags: runhidden waituntilterminated; Check: WizardSilent
; Yapay zekâ uygulaması bağlandıysa: kullanım rehberi (kapatılınca kurulum biter, sonra EKLE başlar).
Filename: "{app}\{#AppExe}"; Parameters: "--mcp-kullanim-rehberi {code:BaglananIstemciler}"; Description: "Yapay zekâ ile nasıl kullanılır? (kısa rehber)"; Flags: postinstall skipifsilent; Check: IstemciBaglandi
; Normal kurulum: "şimdi başlat" kutusu. Sessiz kurulum (otomatik güncelleme): uygulamayı doğrudan yeniden aç.
Filename: "{app}\{#AppExe}"; Description: "EKLE'yi şimdi başlat"; Flags: nowait postinstall skipifsilent
Filename: "{app}\{#AppExe}"; Flags: nowait; Check: WizardSilent

[UninstallRun]
; Dosyalar silinmeden önce: EKLE kayıtlarını bütün yapay zekâ uygulamalarından kaldır.
Filename: "{app}\{#AppExe}"; Parameters: "--mcp-istemci-kaldir hepsi"; Flags: runhidden; RunOnceId: "McpIstemciKaldir"

[UninstallDelete]
; Yalnız KALDIRMADA çalışır (güncelleme hiçbir şey silmez). Programın %LOCALAPPDATA%\EKLE altına yazdıkları:
; onay kayıtları ve imza sırrı, ayarlar, günlük (içinde belge adları geçer) ve hız ölçümü. Dava çıktıları burada durmaz.
Type: filesandordirs; Name: "{localappdata}\EKLE\mcp_onay"
Type: files; Name: "{localappdata}\EKLE\ayarlar.json"
Type: files; Name: "{localappdata}\EKLE\ayarlar.json.tmp"
Type: files; Name: "{localappdata}\EKLE\perf.json"
Type: files; Name: "{localappdata}\EKLE\perf.tmp"
Type: files; Name: "{localappdata}\EKLE\logs\ekle.log*"
Type: dirifempty; Name: "{localappdata}\EKLE\logs"
; En sonda: klasörde başka bir şey kalmadıysa o da silinir.
Type: dirifempty; Name: "{localappdata}\EKLE"

[Code]
const
  TesseractExe = 'C:\Program Files\Tesseract-OCR\tesseract.exe';
  ItemOllama = 0;
  ItemTesseract = 1;
  ItemModelBuyuk = 2;    // qwen2.5:14b (güçlü bilgisayarlarda hakem/yüksek kalite); donanıma göre işaretli gelir
  ItemLibre = 3;         // LibreOffice: eski .doc ve dilekçe PDF dönüşümü (Word yoksa)
  // Modeller (qwen2.5:7b + bge-m3, ~6 GB) kurulumda İNDİRİLMEZ: EKLE.exe ilk açılışta kendisi indirir.

  IstemciSayisi = 6;

  // BilesenIndir sonuçları
  IndirHazir = 0;
  IndirHata = 1;
  IndirDurdu = 2;

  // "Güçlü model" önerisi için en az bellek: 15,0 GiB (16 GB'lık makineler ~15,8 GiB raporlar).
  GucluModelMinBellekMB = 15360;

var
  DownloadPage: TDownloadWizardPage;
  RecPage: TInputOptionWizardPage;
  RecAciklama: TNewStaticText;
  McpPage: TInputOptionWizardPage;
  BilgiPage: TOutputMsgMemoWizardPage;
  IstemciKimlik: array[0..5] of String;
  IstemciAd: array[0..5] of String;
  IstemciKlasor: array[0..5] of String;
  IstemciDosya: array[0..5] of String;
  IstemciDeneysel: array[0..5] of Boolean;
  BaglananKimlikler: String;   // bu kurulumda bağlantısı yazılan uygulamalar (boş: hiçbiri)

  // Donanım tespiti (WMI); yalnız "Güçlü model" önerisi ve bilgi metni için.
  BellekMB: Integer;
  BellekOkundu: Boolean;
  AyrikEkranKarti: String;
  EkranKartiOkundu: Boolean;

  // Kurulum adımı sırasında değiştirilen etiketlerin eski hali.
  EskiAdimWrap: Boolean;
  EskiAdimYukseklik: Integer;
  EskiAdimStil: TNewProgressBarStyle;
  EskiCubukUst: Integer;

  BitisNotuEklendi: Boolean;

// Verilen tam yoldan (bu kurulum klasöründen) çalışan süreç var mı? Kapat=True ise o süreç sonlandırılır.
// Aynı adlı, başka klasörden çalışan programlara dokunulmaz. WMI hatasında False döner (yalnız günlüğe yazılır).
function SurecBul(const Hedef: String; Kapat: Boolean): Boolean;
var
  Konum, Hizmet, Liste, Nesne: Variant;
  I, N: Integer;
  Yol: String;
begin
  Result := False;
  try
    Konum := CreateOleObject('WbemScripting.SWbemLocator');
    Hizmet := Konum.ConnectServer('.', 'root\CIMV2');
    Liste := Hizmet.ExecQuery('SELECT * FROM Win32_Process WHERE Name = ''' + ExtractFileName(Hedef) + '''');
    N := Liste.Count;
    for I := 0 to N - 1 do
    begin
      try
        Nesne := Liste.ItemIndex(I);
        Yol := Nesne.ExecutablePath;
        if CompareText(Yol, Hedef) = 0 then
        begin
          if Kapat then
            Nesne.Terminate();
          Result := True;
        end;
      except
        Log('Surec okunamadi: ' + GetExceptionMessage);
      end;
    end;
  except
    Log('Surec aranamadi: ' + GetExceptionMessage);
  end;
end;

// EKLE penceresi açıkken kaldırma başlamaz: kaydedilmemiş iş olabileceği için zorla kapatılmaz, kullanıcıya sorulur.
function InitializeUninstall: Boolean;
begin
  Result := True;
  while (not UninstallSilent) and SurecBul(ExpandConstant('{app}\{#AppExe}'), False) do
    if MsgBox('EKLE şu anda açık. İşinizi kaydedip EKLE''yi kapatın, sonra Yeniden Dene''ye basın.',
        mbInformation, MB_RETRYCANCEL) <> IDRETRY then
    begin
      Result := False;
      Exit;
    end;
end;

// Kaldırmada: yapay zekâ uygulamasının arka planda başlattığı EKLE-mcp.exe (penceresi yoktur) açık kalırsa program
// dosyası silinemez, günlük de kilitli kalır; bu yüzden kapatılır.
procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
begin
  if CurUninstallStep = usUninstall then
    if SurecBul(ExpandConstant('{app}\EKLE-mcp.exe'), True) then
      Sleep(1500);   // dosya kilidinin bırakılması için
end;

function SadeceMcp: Boolean;
begin
  Result := WizardIsComponentSelected('mcp') and (not WizardIsComponentSelected('masaustu'));
end;

// Claude Desktop Microsoft Store (MSIX) kurulumunun sanal Roaming\Claude klasörü (yoksa '').
// Kural src\plat\yollar.py msix_roaming_klasoru ile aynıdır.
function ClaudeMsixKlasoru: String;
var
  FindRec: TFindRec;
  Taban, Roaming: String;
begin
  Result := '';
  Taban := ExpandConstant('{localappdata}\Packages\');
  if FindFirst(Taban + 'Claude_*', FindRec) then
  begin
    try
      repeat
        if (FindRec.Attributes and FILE_ATTRIBUTE_DIRECTORY) <> 0 then
        begin
          Roaming := Taban + FindRec.Name + '\LocalCache\Roaming';
          if DirExists(Roaming) then
          begin
            Result := Roaming + '\Claude';
            Break;
          end;
        end;
      until not FindNext(FindRec);
    finally
      FindClose(FindRec);
    end;
  end;
end;

// Yapay zekâ uygulamalarının ayar klasörü/dosyası: src\mcp_server\istemciler.py ISTEMCILER ile AYNI.
// Yalnız GÖSTERİM içindir; asıl yazmayı EKLE.exe --mcp-istemci-kur yapar (yedek alır, yalnız EKLE girdisini ekler).
procedure IstemcileriBelirle;
var
  Msix: String;
begin
  IstemciKimlik[0] := 'claude_desktop'; IstemciAd[0] := 'Claude Desktop';
  IstemciDosya[0] := 'claude_desktop_config.json'; IstemciDeneysel[0] := False;
  Msix := ClaudeMsixKlasoru;
  if Msix <> '' then IstemciKlasor[0] := Msix
  else IstemciKlasor[0] := ExpandConstant('{userappdata}\Claude');

  IstemciKimlik[1] := 'cursor'; IstemciAd[1] := 'Cursor';
  IstemciDosya[1] := 'mcp.json'; IstemciDeneysel[1] := False;
  IstemciKlasor[1] := ExpandConstant('{%USERPROFILE}\.cursor');

  IstemciKimlik[2] := 'vscode'; IstemciAd[2] := 'VS Code';
  IstemciDosya[2] := 'mcp.json'; IstemciDeneysel[2] := True;
  IstemciKlasor[2] := ExpandConstant('{userappdata}\Code\User');

  IstemciKimlik[3] := 'gemini_cli'; IstemciAd[3] := 'Gemini CLI';
  IstemciDosya[3] := 'settings.json'; IstemciDeneysel[3] := True;
  IstemciKlasor[3] := ExpandConstant('{%USERPROFILE}\.gemini');

  IstemciKimlik[4] := 'codex'; IstemciAd[4] := 'Codex / ChatGPT';
  IstemciDosya[4] := 'config.toml'; IstemciDeneysel[4] := True;
  IstemciKlasor[4] := ExpandConstant('{%USERPROFILE}\.codex');

  // Antigravity: güncel klasör .gemini\config; yoksa eski kılavuzlardaki .gemini\antigravity (istemciler.py ile AYNI seçim).
  IstemciKimlik[5] := 'antigravity'; IstemciAd[5] := 'Antigravity';
  IstemciDosya[5] := 'mcp_config.json'; IstemciDeneysel[5] := True;
  IstemciKlasor[5] := ExpandConstant('{%USERPROFILE}\.gemini\config');
  if (not DirExists(IstemciKlasor[5])) and
     DirExists(ExpandConstant('{%USERPROFILE}\.gemini\antigravity')) then
    IstemciKlasor[5] := ExpandConstant('{%USERPROFILE}\.gemini\antigravity');
end;

function SecilenIstemciler: String;
var
  I: Integer;
begin
  Result := '';
  for I := 0 to IstemciSayisi - 1 do
    if McpPage.CheckListBox.Checked[I] and McpPage.CheckListBox.ItemEnabled[I] then
    begin
      if Result <> '' then Result := Result + ',';
      Result := Result + IstemciKimlik[I];
    end;
end;

// Bitiş sayfasındaki kullanım rehberi satırı: Check, ssPostInstall'dan sonra değerlendirilir.
function IstemciBaglandi: Boolean;
begin
  Result := BaglananKimlikler <> '';
end;

function BaglananIstemciler(Param: String): String;
begin
  Result := BaglananKimlikler;
end;

function OllamaExe: String;
begin
  Result := ExpandConstant('{localappdata}\Programs\Ollama\ollama.exe');
end;

function LibreOfficeKurulu: Boolean;
begin
  Result := FileExists(ExpandConstant('{commonpf64}\LibreOffice\program\soffice.exe')) or
            FileExists(ExpandConstant('{commonpf32}\LibreOffice\program\soffice.exe'));
end;

// Microsoft Word kurulu mu? Kural src\plat\sistem.py word_com_kayitli ile AYNI (Word.Application COM kaydı).
function WordKurulu: Boolean;
begin
  Result := False;
  try
    Result := RegKeyExists(HKEY_CLASSES_ROOT, 'Word.Application');
  except
    Result := False;
  end;
end;

// Ekran kartı adı AYRIK (harici) bir karta mı ait? Adlar ASCII'dir; karşılaştırma büyük/küçük harfe duyarsızdır.
// NVIDIA: hepsi ayrık. AMD: Radeon RX/Pro/R9/VII ve FirePro ayrık; "AMD Radeon(TM) Graphics" gibi tümleşikler değil.
// Intel: yalnız model numaralı Arc (A.../B...) ayrık; "Arc(TM) Graphics", "UHD", "Iris" tümleşik.
function AyrikEkranKartiMi(const Ad: String): Boolean;
var
  U: String;
begin
  Result := False;
  U := Uppercase(Ad);
  StringChangeEx(U, '(TM)', '', True);
  StringChangeEx(U, '(R)', '', True);
  while Pos('  ', U) > 0 do
    StringChangeEx(U, '  ', ' ', True);

  if (Pos('NVIDIA', U) > 0) or (Pos('GEFORCE', U) > 0) or (Pos('QUADRO', U) > 0) then
    Result := True
  else if (Pos('RADEON RX', U) > 0) or (Pos('RADEON PRO', U) > 0) or (Pos('RADEON R9', U) > 0) or
          (Pos('RADEON VII', U) > 0) or (Pos('FIREPRO', U) > 0) then
  begin
    // İşlemciye gömülü "Radeon RX Vega 11 Graphics" gibi adlar tümleşiktir.
    Result := not ((Pos('VEGA', U) > 0) and (Pos('GRAPHICS', U) > 0));
  end
  else if (Pos('ARC A', U) > 0) or (Pos('ARC B', U) > 0) or (Pos('ARC PRO A', U) > 0) then
    Result := True;
end;

// WMI ile bellek (Win32_ComputerSystem) ve ekran kartı adları (Win32_VideoController). Hata olursa ilgili bilgi "okunamadı" kalır.
procedure DonanimTespitEt;
var
  Konum, Hizmet, Liste, Nesne: Variant;
  I, N: Integer;
  Bayt: Int64;
  Ad: String;
begin
  BellekMB := 0;
  BellekOkundu := False;
  AyrikEkranKarti := '';
  EkranKartiOkundu := False;
  try
    Konum := CreateOleObject('WbemScripting.SWbemLocator');
    Hizmet := Konum.ConnectServer('.', 'root\CIMV2');
  except
    Log('WMI baglantisi kurulamadi: ' + GetExceptionMessage);
    Exit;
  end;

  try
    Liste := Hizmet.ExecQuery('SELECT TotalPhysicalMemory FROM Win32_ComputerSystem');
    if Liste.Count > 0 then
    begin
      Nesne := Liste.ItemIndex(0);
      Ad := Nesne.TotalPhysicalMemory;   // uint64 WMI'dan metin olarak gelir
      Bayt := StrToInt64Def(Ad, 0);
      if Bayt > 0 then
      begin
        BellekMB := Bayt div 1048576;
        BellekOkundu := True;
      end;
    end;
  except
    Log('WMI bellek sorgusu basarisiz: ' + GetExceptionMessage);
  end;

  try
    Liste := Hizmet.ExecQuery('SELECT Name FROM Win32_VideoController');
    N := Liste.Count;
    EkranKartiOkundu := True;
    for I := 0 to N - 1 do
    begin
      try
        Nesne := Liste.ItemIndex(I);
        Ad := Nesne.Name;
        if (AyrikEkranKarti = '') and AyrikEkranKartiMi(Ad) then
          AyrikEkranKarti := Ad;
      except
        Log('WMI ekran karti ogesi okunamadi: ' + GetExceptionMessage);
      end;
    end;
  except
    EkranKartiOkundu := False;
    Log('WMI ekran karti sorgusu basarisiz: ' + GetExceptionMessage);
  end;
  Log('Donanim: bellek=' + IntToStr(BellekMB) + ' MB, ayrik ekran karti=[' + AyrikEkranKarti + ']');
end;

// "Güçlü model" (qwen2.5:14b) bu bilgisayarda önerilir mi? Bellek >= 15 GiB VE ayrık ekran kartı. WMI hatasında: önerilmez.
function GucluModelOnerilir: Boolean;
begin
  Result := BellekOkundu and (BellekMB >= GucluModelMinBellekMB) and (AyrikEkranKarti <> '');
end;

// Açıklama alanındaki "Bu bilgisayar: ..." metni.
function DonanimOzeti: String;
begin
  if BellekOkundu then
    Result := IntToStr((BellekMB + 1023) div 1024) + ' GB bellek'
  else
    Result := 'bellek bilgisi okunamadı';
  if AyrikEkranKarti <> '' then
    Result := Result + ', ' + AyrikEkranKarti
  else if EkranKartiOkundu then
    Result := Result + ', ayrık ekran kartı bulunamadı'
  else
    Result := Result + ', ekran kartı bilgisi okunamadı';
end;

// Ollama sessiz kurulumdan sonra kendi arayüzünü (ollama app.exe, tepsi/karşılama penceresi) açar; yalnız onu kapatır.
// /T verilmez ve ollama.exe'ye dokunulmaz: sunucu (ollama.exe) Ollama kurulumundan sonra açık kalır; gerekirse EKLE kendisi başlatır.
// Hata olursa sessizce geçilir.
procedure OllamaArayuzunuKapat;
var
  Kod, I: Integer;
begin
  try
    for I := 1 to 2 do
    begin
      Sleep(2500);
      Exec(ExpandConstant('{cmd}'), '/C taskkill /F /IM "ollama app.exe"', '', SW_HIDE, ewWaitUntilTerminated, Kod);
    end;
  except
  end;
end;

// winget var mı? (where winget başarılıysa 0 döner)
function WingetVar: Boolean;
var
  Kod: Integer;
begin
  Result := False;
  try
    Result := Exec(ExpandConstant('{cmd}'), '/C where winget >nul 2>&1', '', SW_HIDE, ewWaitUntilTerminated, Kod) and (Kod = 0);
  except
    Result := False;
  end;
end;

function Installed(Need: Boolean): String;
begin
  if Need then Result := '' else Result := '  [Zaten kurulu]';
end;

function Wanted(Index: Integer): Boolean;
begin
  Result := (not WizardSilent) and RecPage.CheckListBox.Checked[Index] and RecPage.CheckListBox.ItemEnabled[Index];
end;

// Bitiş notu: EKLE'nin ilk açılışta indireceği toplam (7b + bge-m3 ≈ 6 GB; güçlü model seçiliyse + 9 GB).
function ModelBoyutuMetni: String;
begin
  if Wanted(ItemModelBuyuk) then Result := '15 GB' else Result := '6 GB';
end;

// Dış adım başlarken: kısa başlık + ne kurulduğunun açıklaması + hareketli çubuk ("takıldı" sanılmasın).
// Exec/ShellExec beklerken Inno mesajları işlediği için çubuk animasyonu sürer. Bitişte AdimBitir çağrılmalıdır (try/finally).
procedure AdimBasla(const Baslik, Aciklama: String);
begin
  EskiAdimWrap := WizardForm.FilenameLabel.WordWrap;
  EskiAdimYukseklik := WizardForm.FilenameLabel.Height;
  EskiAdimStil := WizardForm.ProgressGauge.Style;
  WizardForm.FilenameLabel.WordWrap := True;
  WizardForm.FilenameLabel.Height := ScaleY(64);
  // Çubuk, üç satıra kadar sarılan açıklamanın ALTINA iner (17.11 gerçek kurulumda metin çubuğun altında kalıyordu).
  EskiCubukUst := WizardForm.ProgressGauge.Top;
  WizardForm.ProgressGauge.Top := WizardForm.FilenameLabel.Top + WizardForm.FilenameLabel.Height + ScaleY(12);
  WizardForm.StatusLabel.Caption := Baslik;
  WizardForm.FilenameLabel.Caption := Aciklama;
  WizardForm.ProgressGauge.Style := npbstMarquee;
  WizardForm.Update;
end;

procedure AdimBitir;
begin
  WizardForm.ProgressGauge.Style := EskiAdimStil;
  WizardForm.FilenameLabel.Caption := '';
  WizardForm.FilenameLabel.WordWrap := EskiAdimWrap;
  WizardForm.FilenameLabel.Height := EskiAdimYukseklik;
  WizardForm.ProgressGauge.Top := EskiCubukUst;
  WizardForm.StatusLabel.Caption := '';
  WizardForm.Update;
end;

// ---- Çok bağlantılı hızlı indirme (paralel_indir.ps1) -------------------------------------------------------------
// GitHub tek bağlantıyı ~0,3 MB/sn'ye kısıyor (Ollama 1,9 GB ≈ 80+ dk); 48 paralel aralık isteğiyle ~5–8 MB/sn (≈ 5–6 dk).
// Betik durum dosyasına "durum|inen|toplam|hiz|kalan|mesaj" yazar; burada okunup indirme sayfasında gösterilir.
function AlanAl(const Satir: String; Sira: Integer): String;
var
  I, K: Integer;
  S: String;
begin
  S := Satir;
  for I := 1 to Sira do
  begin
    K := Pos('|', S);
    if K = 0 then
    begin
      S := '';
      Break;
    end;
    S := Copy(S, K + 1, Length(S));
  end;
  K := Pos('|', S);
  if K > 0 then
    S := Copy(S, 1, K - 1);
  Result := S;
end;

function BoyutMetni(B: Int64): String;
var
  Onda: Int64;
begin
  if B >= 1000000000 then
  begin
    Onda := (B * 10) div 1000000000;
    Result := IntToStr(Onda div 10) + ',' + IntToStr(Onda mod 10) + ' GB';
  end
  else
    Result := IntToStr(B div 1000000) + ' MB';
end;

function HizMetni(Bps: Int64): String;
var
  Onda: Int64;
begin
  Onda := (Bps * 10) div 1000000;
  Result := IntToStr(Onda div 10) + ',' + IntToStr(Onda mod 10) + ' MB/sn';
end;

function KalanMetni(Sn: Int64): String;
begin
  if Sn < 0 then
    Result := ''
  else if Sn < 60 then
    Result := 'bir dakikadan az kaldı'
  else
    Result := 'yaklaşık ' + IntToStr((Sn + 59) div 60) + ' dk kaldı';
end;

// Bekleme sırasında pencere iletilerini işlemek için (arayüz donmasın, "İndirmeyi durdur" tıklanabilsin).
// Exec(ewWaitUntilTerminated) pencereyi devre dışı bıraktığından kullanılmaz; ileti döngüsü elle çalıştırılır.
// (Setup 32 bit olduğundan MSG 28 bayttır.)
type
  TIletiKaydi = record
    Pencere: Longint;
    Ileti: LongWord;
    WParam: Longint;
    LParam: Longint;
    Zaman: LongWord;
    NoktaX: Longint;
    NoktaY: Longint;
  end;

function PeekMessageW(var Kayit: TIletiKaydi; Pencere: Longint; Min, Maks, Sil: LongWord): Boolean;
  external 'PeekMessageW@user32.dll stdcall';
function TranslateMessage(const Kayit: TIletiKaydi): Boolean;
  external 'TranslateMessage@user32.dll stdcall';
function DispatchMessageW(const Kayit: TIletiKaydi): Longint;
  external 'DispatchMessageW@user32.dll stdcall';

procedure IletileriIsle;
var
  Kayit: TIletiKaydi;
begin
  while PeekMessageW(Kayit, 0, 0, 0, 1) do
  begin
    TranslateMessage(Kayit);
    DispatchMessageW(Kayit);
  end;
end;

procedure BeklePompali(Milisaniye: Integer);
var
  Gecen: Integer;
begin
  Gecen := 0;
  while Gecen < Milisaniye do
  begin
    IletileriIsle;
    Sleep(25);
    Gecen := Gecen + 25;
  end;
  IletileriIsle;
end;

var
  ParalelIptal: Boolean;
  DurdurDugme: TNewButton;

// Inno'nun kendi "İndirmeyi durdur" mantığı yalnız DownloadPage.Download sırasında çalışır; paralel indirmede
// düğmeye kendi işleyicimizi bağlarız.
procedure ParalelIptalTikla(Sender: TObject);
begin
  ParalelIptal := True;
end;

// True: hedef dosya hazır ve doğrulandı. False: kullanıcı durdurduysa ParalelIptal=True; aksi halde (curl/PowerShell yok,
// ağ ya da doğrulama hatası, takılma) çağıran eski tek bağlantılı yönteme döner. Hiçbir koşulda kurulumu durdurmaz.
function ParalelBekle(const PowerShell, Arg, Durum, IptalDosya, Hedef, Etiket: String): Boolean; forward;

function ParalelIndir(const Url, HedefAd, Etiket, Ozet: String): Boolean;
var
  Betik, Hedef, Durum, IptalDosya, Arg, PowerShell: String;
begin
  Result := False;
  if not FileExists(ExpandConstant('{sys}\curl.exe')) then
  begin
    Log('Paralel indirme: curl.exe yok, tek baglantili yonteme donuluyor.');
    Exit;
  end;
  PowerShell := ExpandConstant('{sys}\WindowsPowerShell\v1.0\powershell.exe');
  if not FileExists(PowerShell) then
    Exit;
  try
    ExtractTemporaryFile('paralel_indir.ps1');
  except
    Log('Paralel indirme: betik acilamadi: ' + GetExceptionMessage);
    Exit;
  end;
  Betik := ExpandConstant('{tmp}\paralel_indir.ps1');
  Hedef := ExpandConstant('{tmp}\') + HedefAd;
  Durum := Hedef + '.durum';
  IptalDosya := Hedef + '.iptal';
  DeleteFile(Durum);
  DeleteFile(IptalDosya);
  DeleteFile(Hedef);

  Arg := '-NoProfile -NonInteractive -ExecutionPolicy Bypass -WindowStyle Hidden -File "' + Betik + '" -Url "' + Url +
    '" -Out "' + Hedef + '" -Status "' + Durum + '" -Cancel "' + IptalDosya + '" -Digest ' + Ozet;
  DownloadPage.SetText(Etiket + ' indiriliyor…', 'Bağlantı kuruluyor…');
  DownloadPage.SetProgress(0, 100);
  ParalelIptal := False;
  DownloadPage.AbortButton.Visible := False;
  DurdurDugme.Visible := True;
  DurdurDugme.Enabled := True;
  try
    Result := ParalelBekle(PowerShell, Arg, Durum, IptalDosya, Hedef, Etiket);
  finally
    DurdurDugme.Visible := False;
    DownloadPage.AbortButton.Visible := True;
  end;
end;

function ParalelBekle(const PowerShell, Arg, Durum, IptalDosya, Hedef, Etiket: String): Boolean;
var
  Satir, Onceki, Kod: String;
  ResultCode, Yuzde, Sessiz: Integer;
  Sonuc: AnsiString;
  Inen, Toplam, Hiz, Kalan: Int64;
begin
  Result := False;
  if not Exec(PowerShell, Arg, '', SW_HIDE, ewNoWait, ResultCode) then
  begin
    Log('Paralel indirme: PowerShell baslatilamadi (' + IntToStr(ResultCode) + ').');
    Exit;
  end;

  Onceki := '';
  Sessiz := 0;
  while True do
  begin
    BeklePompali(500);
    if ParalelIptal then
    begin
      SaveStringToFile(IptalDosya, 'iptal', False);
      Log('Paralel indirme: kullanici durdurdu (' + Etiket + ').');
      Exit;
    end;
    if LoadStringFromFile(Durum, Sonuc) then
    begin
      Satir := Trim(String(Sonuc));
      if (Satir <> '') and (Satir <> Onceki) then
      begin
        Onceki := Satir;
        Sessiz := 0;
        Kod := AlanAl(Satir, 0);
        Inen := StrToInt64Def(AlanAl(Satir, 1), 0);
        Toplam := StrToInt64Def(AlanAl(Satir, 2), 0);
        Hiz := StrToInt64Def(AlanAl(Satir, 3), 0);
        Kalan := StrToInt64Def(AlanAl(Satir, 4), -1);
        if Kod = 'TAMAM' then
        begin
          Log('Paralel indirme tamam: ' + Etiket + ' (' + AlanAl(Satir, 5) + ').');
          Result := FileExists(Hedef);
          Exit;
        end;
        if (Kod = 'HATA') or (Kod = 'IPTAL') then
        begin
          Log('Paralel indirme basarisiz (' + Etiket + '): ' + AlanAl(Satir, 5) + '; tek baglantili yonteme donuluyor.');
          Exit;
        end;
        if Kod = 'INDIRIYOR' then
        begin
          if Toplam > 0 then
            Yuzde := Integer((Inen * 100) div Toplam)
          else
            Yuzde := 0;
          // İkinci metin satırı bu sayfada görünmediği için ayrıntılar birinci satıra yazılır.
          DownloadPage.SetText(Etiket + ' indiriliyor: %' + IntToStr(Yuzde) + '  (' + BoyutMetni(Inen) + ' / ' +
            BoyutMetni(Toplam) + ' · ' + HizMetni(Hiz) + ' · ' + KalanMetni(Kalan) + ')', '');
          if Toplam > 0 then
            DownloadPage.SetProgress(Inen div 1024, Toplam div 1024);
        end
        else if Kod = 'BIRLESTIR' then
          DownloadPage.SetText(Etiket + ' indiriliyor: %100', 'Parçalar birleştiriliyor…')
        else if Kod = 'DOGRULA' then
          DownloadPage.SetText(Etiket + ' indiriliyor: %100', 'Dosya doğrulanıyor…')
        else
          DownloadPage.SetText(Etiket + ' indiriliyor…', 'Bağlantı kuruluyor…');
      end;
    end;
    Sessiz := Sessiz + 1;
    if Sessiz > 300 then
    begin
      SaveStringToFile(IptalDosya, 'iptal', False);
      Log('Paralel indirme: 150 sn yanit yok, tek baglantili yonteme donuluyor (' + Etiket + ').');
      Exit;
    end;
  end;
end;

// Tek bileşeni {tmp} altına indirir: önce çok bağlantılı hızlı yol; olmazsa (curl yok, ağ/doğrulama hatası) tek
// bağlantılı yol. Dönüş: IndirHazir | IndirHata (Hata: teknik metin) | IndirDurdu (kullanıcı durdurdu).
// İki yol da SHA-256 özetini (Ozet) denetler; tutmayan dosya silinir ve {tmp}\HedefAd hiç oluşmaz.
function BilesenIndir(const Url, HedefAd, Etiket, Ozet: String; var Hata: String): Integer;
begin
  Result := IndirHazir;
  if FileExists(ExpandConstant('{tmp}\') + HedefAd) then
    Exit;                                    // önceki denemede indi ("Yeniden dene" ya da Önceki > Sonraki)
  ParalelIptal := False;
  if ParalelIndir(Url, HedefAd, Etiket, Ozet) then
    Exit;
  Result := IndirDurdu;
  if ParalelIptal then
    Exit;
  try
    DownloadPage.Clear;
    DownloadPage.Add(Url, HedefAd, Ozet);
    DownloadPage.Download;
    Result := IndirHazir;
  except
    if not DownloadPage.AbortedByUser then
    begin
      Result := IndirHata;
      Hata := GetExceptionMessage;
      Log('Indirme basarisiz (' + Etiket + '): ' + Hata);
      DeleteFile(ExpandConstant('{tmp}\') + HedefAd);   // doğrulanmamış dosya kalmasın (çalıştırılmaz)
    end;
  end;
end;

// İndirme hatasının kullanıcıya gösterilen nedeni. Teknik metin (İngilizce iç hata) ekrana yazılmaz, günlüğe yazılır.
// Sayılar WinHTTP hata kodlarıdır.
function IndirmeHatasiNedeni(const Hata: String): String;
begin
  if (Pos('(12007)', Hata) > 0) or (Pos('(12029)', Hata) > 0) then
    Result := 'İnternete bağlanılamadı.'
  else if (Pos('(12002)', Hata) > 0) or (Pos('(12030)', Hata) > 0) then
    Result := 'Bağlantı yarıda kesildi.'
  else if Pos('(12175)', Hata) > 0 then
    Result := 'Güvenli bağlantı kurulamadı; iş yeri ağındaki güvenlik duvarı engelliyor olabilir.'
  else
    Result := 'İndirme sitesinden dosya alınamadı.';
end;

// True: kullanıcı yeniden denemek istiyor. False: eksik bileşenlerle kuruluma devam.
function YenidenDenensin(const Inmeyen, Hata: String): Boolean;
var
  Eksiklik: String;
begin
  if Inmeyen = 'Ollama' then
    Eksiklik := 'Ollama olmadan yapay zekâ desteği çalışmaz.'
  else if Inmeyen = 'Tesseract' then
    Eksiklik := 'Tesseract olmadan taranmış belgeler okunmaz.'
  else
    Eksiklik := 'Ollama olmadan yapay zekâ desteği çalışmaz, Tesseract olmadan taranmış belgeler okunmaz.';
  // Düğme yazısında ad ile açıklama #10 ile ayrılır (#13#10 araya boş satır ekliyor). Düğme dizisi satır başında
  // açılmaz: Inno '[' ile başlayan satırı bölüm başlığı sayar.
  Result := SuppressibleTaskDialogMsgBox(Inmeyen + ' indirilemedi',
    IndirmeHatasiNedeni(Hata) + #13#10#13#10 + 'EKLE yine de kurulur. Ancak ' + Eksiklik,
    mbError, MB_YESNO, ['Yeniden dene' + #10 + 'Önce internet bağlantınızı kontrol edin.',
     'Şimdilik böyle devam et' + #10 + 'Sonra eklemek için internete bağlanıp bu kurulum dosyasını yeniden çalıştırmanız yeterli.'],
    0, IDNO) = IDYES;
end;

procedure InitializeWizard;
var
  NeedOllama, NeedTess, LibreKurulu, GucluOner: Boolean;
  I, Tasma, MinYukseklik: Integer;
  Kurulu: Boolean;
  Alt, Metin: String;
begin
  NeedOllama := not FileExists(OllamaExe);
  NeedTess := not FileExists(TesseractExe);
  LibreKurulu := LibreOfficeKurulu;

  // Sessiz güncellemede RecPage atlanır ve hiçbir şey kurulmaz; WMI sorgusu da yapılmaz.
  BellekMB := 0;
  BellekOkundu := False;
  AyrikEkranKarti := '';
  EkranKartiOkundu := False;
  if not WizardSilent then
    DonanimTespitEt;
  GucluOner := GucluModelOnerilir;

  RecPage := CreateInputOptionPage(wpSelectTasks, 'Önerilen bileşenler',
    'EKLE''nin tam çalışması için aşağıdakilerin kurulmasını öneririz.',
    'Seçili olanlar "Kur" dediğinizde sırayla indirilip kurulur (internet gerekir). Verileriniz bilgisayarınızdan çıkmaz; her şey yerelde çalışır.',
    False, False);
  // Not: AddCheckBox'ın 2. parametresi (alt öğe) aynı satırın sağına çizilir, uzun metinde üst üste biner; bu yüzden boş bırakılır.
  RecPage.CheckListBox.AddCheckBox('Ollama (1,9 GB): yapay zekâ motoru' + Installed(NeedOllama),
    '', 0, NeedOllama, NeedOllama, False, False, nil);
  RecPage.CheckListBox.AddCheckBox('Tesseract OCR (50 MB): taranmış belge okuma' + Installed(NeedTess),
    '', 0, NeedTess, NeedTess, False, False, nil);
  if GucluOner then
    Alt := ' (bilgisayarınızın özelliklerine göre önerilir)'
  else
    Alt := ' (bilgisayarınızın özelliklerine göre işaretlenmemesi önerilir)';
  RecPage.CheckListBox.AddCheckBox('Güçlü model: qwen2.5:14b (9 GB)' + Alt,
    '', 0, GucluOner, True, False, False, nil);
  // LibreOffice: kuruluysa "[Zaten kurulu]" ve devre dışı; Word kuruluysa gerekmez (işaretsiz, ama işaretlenebilir).
  Alt := 'LibreOffice (350 MB): eski .doc ve PDF dönüşümü' + Installed(not LibreKurulu);
  if (not LibreKurulu) and WordKurulu then
    Alt := Alt + ' (Word kurulu, gerekmez)';
  RecPage.CheckListBox.AddCheckBox(Alt,
    '', 0, (not LibreKurulu) and (not WordKurulu), not LibreKurulu, False, False, nil);

  // Listenin altına: her bileşenin ne işe yaradığı (sözcük kaydırmalı). Yer yetmezse liste küçültülür.
  RecPage.CheckListBox.Height := ScaleY(96);
  Metin :=
    '• Ollama: EKLE''nin yapay zekâ motoru; belgeleri yalnız bu bilgisayarda okur ve eşleştirir, hiçbir belge internete gönderilmez.' + #13#10 +
    '• Tesseract OCR: taranmış (fotoğraf gibi) belgelerdeki yazıyı okur.' + #13#10 +
    '• Güçlü model: daha isabetli sonuç verir ama güçlü bilgisayar ister (16 GB bellek + ayrık ekran kartı). Bu bilgisayar: ' + DonanimOzeti + '.' + #13#10 +
    '• LibreOffice: Word yoksa dilekçeyi PDF''e çevirir; ayrı bir ofis programı olarak kurulur, istediğinizde kaldırabilirsiniz.' + #13#10 +
    '• Yapay zekâ modelleri (yaklaşık 6 GB) kurulumdan sonra EKLE ilk açıldığında indirilir; ilerleme uygulamada görünür.';
  RecAciklama := TNewStaticText.Create(RecPage);
  RecAciklama.Parent := RecPage.Surface;
  RecAciklama.WordWrap := True;
  RecAciklama.AutoSize := True;
  RecAciklama.Left := 0;
  RecAciklama.Width := RecPage.SurfaceWidth;
  RecAciklama.Top := RecPage.CheckListBox.Top + RecPage.CheckListBox.Height + ScaleY(8);
  RecAciklama.Caption := Metin;
  // Taşma varsa önce listeyi (en az ~3 satır), sonra yazı boyutunu küçült.
  MinYukseklik := ScaleY(56);
  Tasma := RecAciklama.Top + RecAciklama.Height - RecPage.SurfaceHeight;
  if Tasma > 0 then
  begin
    RecPage.CheckListBox.Height := RecPage.CheckListBox.Height - Tasma;
    if RecPage.CheckListBox.Height < MinYukseklik then
      RecPage.CheckListBox.Height := MinYukseklik;
    RecAciklama.Top := RecPage.CheckListBox.Top + RecPage.CheckListBox.Height + ScaleY(6);
    Tasma := RecAciklama.Top + RecAciklama.Height - RecPage.SurfaceHeight;
  end;
  if Tasma > 0 then
  begin
    RecAciklama.Font.Size := RecAciklama.Font.Size - 1;
    RecAciklama.Caption := Metin;
  end;

  DownloadPage := CreateDownloadPage('Önerilen bileşenler indiriliyor',
    'Ollama (yapay zekâ motoru, yaklaşık 1,9 GB) ve Tesseract (yazı tanıma, yaklaşık 50 MB) resmi sitelerinden indiriliyor; internet hızına göre birkaç dakikadan yarım saate kadar sürebilir.', nil);

  // Paralel indirmede kullanılan kendi "İndirmeyi durdur" düğmemiz (Inno'nun AbortButton'u yalnız Download sırasında etkin olur).
  DurdurDugme := TNewButton.Create(DownloadPage);
  DurdurDugme.Parent := DownloadPage.Surface;
  DurdurDugme.Caption := DownloadPage.AbortButton.Caption;
  DurdurDugme.SetBounds(DownloadPage.AbortButton.Left, DownloadPage.AbortButton.Top,
    DownloadPage.AbortButton.Width, DownloadPage.AbortButton.Height);
  DurdurDugme.OnClick := @ParalelIptalTikla;
  DurdurDugme.Visible := False;

  // Yapay zekâ uygulaması bağlantısı (yalnız "MCP" bileşeni seçiliyse gösterilir).
  IstemcileriBelirle;
  McpPage := CreateInputOptionPage(RecPage.ID, 'Yapay zekâ uygulaması bağlantısı',
    'EKLE hangi yapay zekâ uygulamalarına bağlansın?',
    'Her uygulamanın kendi ayar dosyasına yalnız EKLE kaydı eklenir; dosyanın yedeği alınır. ' +
    'Bağlantıyı sonradan EKLE > Ayarlar bölümünden ya da kaldırarak geri alabilirsiniz.',
    False, False);
  for I := 0 to IstemciSayisi - 1 do
  begin
    Kurulu := DirExists(IstemciKlasor[I]);
    Alt := '';
    if not Kurulu then
      Alt := ' (bu bilgisayarda bulunamadı)'
    else if IstemciDeneysel[I] then
      Alt := ' (deneysel)';
    McpPage.CheckListBox.AddCheckBox(IstemciAd[I] + Alt, '', 0,
      Kurulu and (not IstemciDeneysel[I]), Kurulu, False, False, nil);
  end;

  // 5.4 bilgi metninin kısa hali (tam metin: EKLE > Ayarlar). Metinler src\yasal_metinler.py'den AYNEN.
  BilgiPage := CreateOutputMsgMemoPage(McpPage.ID, 'Yapay zekâ uygulaması bağlantısı hakkında',
    'Kurulumdan önce lütfen okuyun.', 'Bağlantı hakkında kısa bilgi:',
    'EKLE''yi bilgisayarınızdaki bir yapay zekâ uygulamasına (ör. Claude, Cursor, VS Code) ' +
    'bağlayabilirsiniz. Böylece eşleştirme ve adlandırma kararlarında o uygulamanın yapay zekâsından ' +
    'yardım alırsınız. Bağlantıyı istediğiniz zaman kaldırabilirsiniz.' + #13#10 + #13#10 +
    'Avantaj: Daha güçlü bir yapay zekâ, ekleri belgelerle daha isabetli eşleştirebilir, alt belgelere daha ' +
    'anlaşılır adlar verebilir ve dilekçede adı geçmeyen ama işe yarayabilecek belgeleri önerebilir.' + #13#10 + #13#10 +
    'Dezavantaj: Yapay zekâ uygulamanız internet üzerinden çalışıyorsa belge metinleri bilgisayarınızdan çıkar ve ' +
    'o hizmetin koşullarına tabi olur. Bu yüzden metin yalnız her dava için ayrıca vereceğiniz onaydan ' +
    'sonra paylaşılır; onay vermezseniz yalnız belge ve sayfa sayısı gibi genel bilgiler gider.' + #13#10 + #13#10 +
    'Bilgisayarınızda çalışan, internete bağlanmayan bir yapay zekâ uygulaması kullanırsanız veriler ' +
    'bilgisayarınızdan çıkmaz.' + #13#10 + #13#10 +
    'Tam bilgi ve sorumluluk reddi: EKLE > Ayarlar bölümünde.');
end;

function ShouldSkipPage(PageID: Integer): Boolean;
begin
  Result := WizardSilent and (PageID = RecPage.ID);
  if (PageID = McpPage.ID) or (PageID = BilgiPage.ID) then
    Result := WizardSilent or (not WizardIsComponentSelected('mcp'));
end;

// Bitiş sayfasına kısa not: modeller ilk açılışta indirilecek (Ollama kuruluysa; yoksa indirme olmaz). Etiket uzayınca altındaki öğeler aşağı kaydırılır.
procedure CurPageChanged(CurPageID: Integer);
var
  EskiAlt, YeniAlt, Fark: Integer;
begin
  if (CurPageID = wpFinished) and (not WizardSilent) and (not BitisNotuEklendi) and FileExists(OllamaExe) then
  begin
    BitisNotuEklendi := True;
    try
      EskiAlt := WizardForm.FinishedLabel.Top + WizardForm.FinishedLabel.Height;
      WizardForm.FinishedLabel.Caption := WizardForm.FinishedLabel.Caption + #13#10#13#10 +
        'EKLE ilk açıldığında yapay zekâ bileşenlerini (yaklaşık ' + ModelBoyutuMetni + ') indirecek; ilerlemeyi sol taraftaki Yapay zekâ kutusundan izleyebilirsiniz.';
      WizardForm.FinishedLabel.AdjustHeight;
      YeniAlt := WizardForm.FinishedLabel.Top + WizardForm.FinishedLabel.Height;
      Fark := YeniAlt - EskiAlt;
      if Fark > 0 then
      begin
        WizardForm.RunList.Top := WizardForm.RunList.Top + Fark;
        WizardForm.YesRadio.Top := WizardForm.YesRadio.Top + Fark;
        WizardForm.NoRadio.Top := WizardForm.NoRadio.Top + Fark;
        if WizardForm.RunList.Top + WizardForm.RunList.Height > WizardForm.RunList.Parent.ClientHeight then
          WizardForm.RunList.Height := WizardForm.RunList.Parent.ClientHeight - WizardForm.RunList.Top;
      end;
    except
      Log('Bitis notu eklenemedi: ' + GetExceptionMessage);
    end;
  end;
end;

function NextButtonClick(CurPageID: Integer): Boolean;
var
  Aciklama, Hata, Inmeyen: String;
  Sonuc: Integer;
begin
  Result := True;
  if (CurPageID = wpReady) and not WizardSilent and (Wanted(ItemOllama) or Wanted(ItemTesseract)) then
  begin
    if Wanted(ItemOllama) and Wanted(ItemTesseract) then
      Aciklama := 'Ollama (yapay zekâ motoru, yaklaşık 1,9 GB) ve Tesseract (yazı tanıma, yaklaşık 50 MB) resmi sitelerinden indiriliyor; internet hızına göre birkaç dakika sürebilir.'
    else if Wanted(ItemOllama) then
      Aciklama := 'Ollama (yapay zekâ motoru, yaklaşık 1,9 GB) resmi sitesinden indiriliyor; internet hızına göre birkaç dakika sürebilir.'
    else
      Aciklama := 'Tesseract (yazı tanıma, yaklaşık 50 MB) resmi sitesinden indiriliyor; internet hızına göre birkaç dakika sürebilir.';
    DownloadPage.Description := Aciklama;
    DownloadPage.Show;
    try
      // Biri inmezse öbürü yine denenir; inmeyenler sonda tek pencerede sorulur. Kullanıcı durdurursa kalanlar atlanır.
      repeat
        Hata := '';
        Inmeyen := '';
        Sonuc := IndirHazir;
        if Wanted(ItemTesseract) then
        begin
          Sonuc := BilesenIndir('{#TesseractUrl}', 'TesseractSetup.exe', 'Tesseract', '{#TesseractSha256}', Hata);
          if Sonuc = IndirHata then
            Inmeyen := 'Tesseract';
        end;
        if Wanted(ItemOllama) and (Sonuc <> IndirDurdu) then
        begin
          Sonuc := BilesenIndir('{#OllamaUrl}', 'OllamaSetup.exe', 'Ollama', '{#OllamaSha256}', Hata);
          if (Sonuc = IndirHata) and (Inmeyen <> '') then
            Inmeyen := 'Ollama ve Tesseract'
          else if Sonuc = IndirHata then
            Inmeyen := 'Ollama';
        end;
        if Sonuc = IndirDurdu then
          Inmeyen := '';
        if Inmeyen <> '' then
          if not YenidenDenensin(Inmeyen, Hata) then
            Inmeyen := '';
      until Inmeyen = '';
    finally
      DownloadPage.Hide;
    end;
  end;
end;

procedure CurStepChanged(CurStep: TSetupStep);
var
  ResultCode: Integer;
  Installer, Secilen, Eksik, ModelTercihi: String;
begin
  // Yapay zekâ uygulaması kaydı: dosyalar kurulduktan sonra {app}\EKLE.exe ile (yedekli, yalnız EKLE girdisi).
  if (CurStep = ssPostInstall) and (not WizardSilent) and WizardIsComponentSelected('mcp') then
  begin
    Secilen := SecilenIstemciler;
    if Secilen <> '' then
    begin
      WizardForm.StatusLabel.Caption := 'Yapay zekâ uygulaması bağlantısı yazılıyor...';
      if (not Exec(ExpandConstant('{app}\{#AppExe}'), '--mcp-istemci-kur ' + Secilen, '', SW_HIDE,
          ewWaitUntilTerminated, ResultCode)) or (ResultCode <> 0) then
        SuppressibleMsgBox('Yapay zekâ uygulaması bağlantısı yazılamadı (kod ' + IntToStr(ResultCode) + ').' + #13#10 +
          'Kurulum sürüyor; bağlantıyı sonradan EKLE > Ayarlar bölümünden kurabilirsiniz.',
          mbError, MB_OK, IDOK)
      else
        BaglananKimlikler := Secilen;
    end;
  end;
  if (CurStep = ssPostInstall) and not WizardSilent then
  begin
    Eksik := '';

    // Tesseract yönetici izni ister (Program Files). Exec izin isteyen kurulumu başlatamaz (hata 740):
    // ShellExec 'runas' ile UAC penceresi açılır. Kullanıcı reddederse kurulum sürer, OCR sonradan kurulabilir.
    Installer := ExpandConstant('{tmp}\TesseractSetup.exe');
    if Wanted(ItemTesseract) and FileExists(Installer) then
    begin
      AdimBasla('Tesseract OCR kuruluyor (yaklaşık 1 dk)…',
        'Taranmış belgelerdeki yazıyı okur. Yönetici izni penceresi çıkarsa “Evet” deyin.');
      try
        ShellExec('runas', Installer, '/S', '', SW_SHOWNORMAL, ewWaitUntilTerminated, ResultCode);
      finally
        AdimBitir;
      end;
    end;
    if Wanted(ItemTesseract) and not FileExists(TesseractExe) then
      Eksik := Eksik + #13#10 + '- Tesseract OCR (taranmış belgeleri okumak için): https://github.com/UB-Mannheim/tesseract/wiki';

    // Ollama kullanıcı düzeyinde kurulur, izin gerekmez. Kurulum sırasında ekranda başka pencere görünmeyebilir.
    Installer := ExpandConstant('{tmp}\OllamaSetup.exe');
    if Wanted(ItemOllama) and FileExists(Installer) then
    begin
      AdimBasla('Ollama kuruluyor (yaklaşık 3–5 dk)…',
        'EKLE''nin yapay zekâ motoru; belgeleri yalnız bu bilgisayarda işler. Bu adımda ekranda başka pencere görünmeyebilir; kurulum arka planda sürüyor, lütfen bekleyin.');
      try
        Exec(Installer, '/SILENT /NORESTART', '', SW_SHOWNORMAL, ewWaitUntilTerminated, ResultCode);
        if FileExists(OllamaExe) then
          OllamaArayuzunuKapat;
      finally
        AdimBitir;
      end;
    end;
    if Wanted(ItemOllama) and not FileExists(OllamaExe) then
      Eksik := Eksik + #13#10 + '- Ollama (yapay zekâ motoru): https://ollama.com/download';

    // LibreOffice: winget en güncel kararlı sürümü kendisi bulur ve izni kendisi ister.
    // winget yoksa (eski Windows 10 vb.) denenmez; Eksik listesi indirme adresini ve "sonradan kurabilirsiniz" bilgisini verir.
    if Wanted(ItemLibre) then
    begin
      if WingetVar then
      begin
        AdimBasla('LibreOffice kuruluyor (yaklaşık 5–10 dk)…',
          'Word olmayan bilgisayarda dilekçeyi PDF''e çevirir. Kurulum ayrı bir siyah pencerede ilerler; o pencere kendiliğinden kapanınca burada devam edilir. Yönetici izni istenebilir.');
        try
          Exec(ExpandConstant('{cmd}'),
            '/C winget install --id TheDocumentFoundation.LibreOffice -e --silent --accept-package-agreements --accept-source-agreements',
            '', SW_SHOWNORMAL, ewWaitUntilTerminated, ResultCode);
        finally
          AdimBitir;
        end;
        if not LibreOfficeKurulu then
          Eksik := Eksik + #13#10 + '- LibreOffice (eski .doc ve PDF dönüşümü; Word varsa gerekmez): https://www.libreoffice.org/download';
      end
      else
        Eksik := Eksik + #13#10 + '- LibreOffice (eski .doc ve PDF dönüşümü; Word varsa gerekmez; bu bilgisayarda otomatik kurulum aracı winget bulunamadı): https://www.libreoffice.org/download';
    end;

    // Modeller kurulumda indirilmez. Kullanıcının "Güçlü model" (14B) tercihi EKLE.exe'ye iletilir; EKLE ilk açılışta
    // uygun modelleri kendisi indirir. Hata kodu dönerse kurulum durmaz (yalnız günlüğe yazılır).
    // Sessiz güncellemede çalıştırılmaz: kullanıcının önceki tercihi korunur (bu blok zaten "not WizardSilent" içinde).
    if Wanted(ItemModelBuyuk) then ModelTercihi := 'buyuk' else ModelTercihi := 'kucuk';
    try
      if Exec(ExpandConstant('{app}\{#AppExe}'), '--yz-model-tercihi ' + ModelTercihi, '', SW_HIDE,
          ewWaitUntilTerminated, ResultCode) then
        Log('--yz-model-tercihi ' + ModelTercihi + ' kodu: ' + IntToStr(ResultCode))
      else
        Log('--yz-model-tercihi calistirilamadi: ' + SysErrorMessage(ResultCode));
    except
      Log('--yz-model-tercihi hatasi: ' + GetExceptionMessage);
    end;

    if Eksik <> '' then
      SuppressibleMsgBox('EKLE kuruldu, ancak şu bileşenler eksik kaldı; onlar kurulana kadar bu özellikler çalışmaz:' + #13#10 + Eksik + #13#10 + #13#10 +
        'Sonra eklemek için internete bağlanıp bu kurulum dosyasını yeniden çalıştırabilir ya da yukarıdaki adreslerden kendiniz kurabilirsiniz.',
        mbInformation, MB_OK, IDOK);
  end;
end;
