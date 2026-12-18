; Installer EngiLink (Inno Setup 6). Versi dikirim dari CI: ISCC /DAppVersion=1.2.3
#ifndef AppVersion
  #define AppVersion "0.0.0"
#endif

[Setup]
; AppId harus TETAP selamanya agar pembaruan menimpa versi lama.
AppId={{B5C9E2A4-7D1F-4E0B-9C33-5A1E8F2D6B71}
AppName=EngiLink
AppVersion={#AppVersion}
AppPublisher=EngiLink
AppPublisherURL=https://github.com/mzainalakli/EngiLink
DefaultDirName={autopf}\EngiLink
DefaultGroupName=EngiLink
; Pasang per-pengguna: tanpa UAC, pembaruan senyap tidak butuh admin.
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
OutputDir=..\dist-installer
OutputBaseFilename=EngiLink-Setup-{#AppVersion}
Compression=lzma2
SolidCompression=yes
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
WizardStyle=modern
UninstallDisplayIcon={app}\EngiLink.exe
; Tutup EngiLink / server yang sedang berjalan saat memperbarui.
CloseApplications=yes
RestartApplications=no

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "Buat ikon di desktop"; Flags: unchecked

[Files]
Source: "..\dist\EngiLink\*"; DestDir: "{app}"; Flags: recursesubdirs createallsubdirs ignoreversion
Source: "..\dist\engilink-server\*"; DestDir: "{app}\server"; Flags: recursesubdirs createallsubdirs ignoreversion

[Icons]
Name: "{group}\EngiLink"; Filename: "{app}\EngiLink.exe"
Name: "{autodesktop}\EngiLink"; Filename: "{app}\EngiLink.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\EngiLink.exe"; Description: "Jalankan EngiLink"; Flags: nowait postinstall skipifsilent
; Setelah pembaruan senyap, buka lagi aplikasinya.
Filename: "{app}\EngiLink.exe"; Flags: nowait; Check: WizardSilent

[Code]
const
  WebView2Guid = '{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}';

function WebView2Installed(): Boolean;
var
  Version: String;
begin
  Result :=
    RegQueryStringValue(HKLM32, 'SOFTWARE\Microsoft\EdgeUpdate\Clients\' + WebView2Guid, 'pv', Version) or
    RegQueryStringValue(HKLM64, 'SOFTWARE\Microsoft\EdgeUpdate\Clients\' + WebView2Guid, 'pv', Version) or
    RegQueryStringValue(HKCU, 'Software\Microsoft\EdgeUpdate\Clients\' + WebView2Guid, 'pv', Version);
  if Result then
    Result := (Version <> '') and (Version <> '0.0.0.0');
end;

function InitializeSetup(): Boolean;
begin
  Result := True;
  if (not WebView2Installed()) and (not WizardSilent()) then
    MsgBox('EngiLink membutuhkan Microsoft Edge WebView2 Runtime (sudah ada di Windows 11 dan ' +
           'sebagian besar Windows 10).' + #13#10 + #13#10 +
           'Jika EngiLink tidak mau terbuka, pasang dari:' + #13#10 +
           'https://developer.microsoft.com/microsoft-edge/webview2/' + #13#10 + #13#10 +
           'Anda tetap bisa melanjutkan pemasangan.', mbInformation, MB_OK);
end;
