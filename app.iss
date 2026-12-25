; app.iss
#ifndef AppVersion
  #define AppVersion "1.6.0"
#endif
[Setup]
; 应用唯一标识 GUID，请勿随意更改，否则无法覆盖安装
AppId={{7A48A22B-7CB6-432A-9543-591ADF66D2F6}
AppName=血压计压力传感器自动化校准
AppVersion={#AppVersion}
AppPublisher=YourCompany
DefaultDirName={autopf}\BloodPressureSensorAutoCalibration
DefaultGroupName=血压计压力传感器自动化校准
; 输出设置
OutputDir=dist
; 输出安装包也换成全英文
OutputBaseFilename=BloodPressureSensorAutoCalibration_Setup_v{#AppVersion}
Compression=lzma
SolidCompression=yes
WizardStyle=modern
PrivilegesRequired=admin
ArchitecturesInstallIn64BitMode=x64
; 安装图标
SetupIconFile=app.ico
UninstallDisplayIcon={app}\BloodPressureSensorAutoCalibration.exe

[Languages]
Name: "chinesesimplified"; MessagesFile: "compiler:Languages\ChineseSimplified.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked

[Files]
; ★ 更新这里指向新的英文文件夹
Source: "dist\BloodPressureSensorAutoCalibration\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
; ★ 更新快捷方式指向新的 exe
Name: "{group}\血压计压力传感器自动化校准"; Filename: "{app}\BloodPressureSensorAutoCalibration.exe"
Name: "{autodesktop}\血压计压力传感器自动化校准"; Filename: "{app}\BloodPressureSensorAutoCalibration.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\BloodPressureSensorAutoCalibration.exe"; Description: "{cm:LaunchProgram,血压计压力传感器自动化校准}"; Flags: nowait postinstall skipifsilent

[Code]
function PrepareToInstall(var NeedsRestart: Boolean): String;
var
  ResultCode: Integer;
begin
  // 安装前先尝试正常关闭，再强制结束残留进程，避免“无法自动关闭所有应用程序”中断安装
  Exec('cmd.exe',
       '/C taskkill /IM BloodPressureSensorAutoCalibration.exe >NUL 2>&1 & ping -n 2 127.0.0.1 >NUL & taskkill /F /IM BloodPressureSensorAutoCalibration.exe >NUL 2>&1',
       '', SW_HIDE, ewWaitUntilTerminated, ResultCode);
  Result := '';
end;