#ifndef ProductRoot
  #error ProductRoot must point to the built application directory
#endif
#ifndef OutputRoot
  #error OutputRoot must be specified
#endif
#ifndef ProductVersion
  #define ProductVersion "1.0.0-rc.2"
#endif

[Setup]
AppId={{C73D82D8-BB29-45DD-AD5D-3F06E3F59F58}
AppName=CastRec
AppVersion={#ProductVersion}
DefaultDirName={localappdata}\Programs\CastRec
DefaultGroupName=CastRec
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
OutputDir={#OutputRoot}
OutputBaseFilename=CastRec-Setup-x64
SetupIconFile=app.ico
LicenseFile=END_USER_TERMS.txt
UninstallDisplayIcon={app}\CastRec.exe
AppMutex=Local\TwitCastingRecorder.Application
CloseApplications=no
RestartApplications=no
Compression=lzma2
SolidCompression=yes
WizardStyle=modern

[Tasks]
Name: "desktopicon"; Description: "Create a desktop shortcut"; Flags: unchecked

[Files]
Source: "{#ProductRoot}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\CastRec"; Filename: "{app}\CastRec.exe"
Name: "{autodesktop}\CastRec"; Filename: "{app}\CastRec.exe"; Tasks: desktopicon

[Code]
function InitializeSetup(): Boolean;
begin
  Result := not CheckForMutexes('Local\TwitCastingRecorder.Application');
  if not Result then
    SuppressibleMsgBox('Close CastRec safely before installing or upgrading.',
      mbInformation, MB_OK, IDOK);
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
var Value: String;
begin
  if CurUninstallStep = usUninstall then begin
    if RegQueryStringValue(HKCU, 'Software\Microsoft\Windows\CurrentVersion\Run',
       'TwitCastingRecorder', Value) then
      if Pos(Lowercase(ExpandConstant('{app}\CastRec.exe')), Lowercase(Value)) > 0 then
        RegDeleteValue(HKCU, 'Software\Microsoft\Windows\CurrentVersion\Run', 'TwitCastingRecorder');
  end;
end;
