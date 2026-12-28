Unicode true
!include "MUI2.nsh"
!include "LogicLib.nsh"
!include "x64.nsh"
!include "Sections.nsh"
!define APP "DJ Poltorashka"
!define EXE "DJ Poltorashka.exe"
!define KEY "Software\Microsoft\Windows\CurrentVersion\Uninstall\DJPoltorashkaRust"
!define WV "SOFTWARE\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}"
!define CABLE "SYSTEM\CurrentControlSet\Services\VBAudioVACMME"
Name "${APP}"
!define SETUP_NAME "DJ-Poltorashka-Setup"
!ifdef WITH_CABLE & WITH_LOOPMIDI
  !define /redef SETUP_NAME "${SETUP_NAME}-Full"
!else ifdef WITH_CABLE
  !define /redef SETUP_NAME "${SETUP_NAME}-VB-CABLE"
!else ifdef WITH_LOOPMIDI
  !define /redef SETUP_NAME "${SETUP_NAME}-loopMIDI"
!endif
OutFile "..\dist\${APP_VERSION}\${SETUP_NAME}.exe"
RequestExecutionLevel user
InstallDir "$LOCALAPPDATA\Programs\DJ Poltorashka"
SetCompressor /SOLID lzma
!define MUI_ICON "..\icons\icon.ico"
!define MUI_UNICON "..\icons\icon.ico"
!define MUI_ABORTWARNING
!insertmacro MUI_PAGE_WELCOME
!insertmacro MUI_PAGE_COMPONENTS
!insertmacro MUI_PAGE_INSTFILES
!define MUI_FINISHPAGE_RUN "$INSTDIR\${EXE}"
!define MUI_FINISHPAGE_NOREBOOTSUPPORT
!define FINISH_TEXT "Приложение установлено. Подключите панель по USB."
!ifdef WITH_LOOPMIDI
  !define /redef FINISH_TEXT "${FINISH_TEXT}$\r$\n$\r$\nДля FL Studio запустите loopMIDI и создайте два порта кнопкой «+» по одному. Назовите их DJ To FL и DJ From FL. Оставьте loopMIDI запущенным."
!endif
!ifdef WITH_CABLE
  !define /redef FINISH_TEXT "${FINISH_TEXT}$\r$\n$\r$\nПосле установки VB-CABLE перезагрузите Windows."
!endif
!define MUI_FINISHPAGE_TEXT "${FINISH_TEXT}"
!insertmacro MUI_PAGE_FINISH
!insertmacro MUI_UNPAGE_CONFIRM
!insertmacro MUI_UNPAGE_INSTFILES
!insertmacro MUI_LANGUAGE "Russian"

Section "${APP}" SEC_APP
  SectionIn RO
  SetRegView 32
  ReadRegStr $0 HKLM "${WV}" "pv"
  StrCmp $0 "" 0 webview_ready
  ReadRegStr $0 HKCU "${WV}" "pv"
  StrCmp $0 "" 0 webview_ready
  InitPluginsDir
  SetOutPath "$PLUGINSDIR"
  File "..\.tools\MicrosoftEdgeWebview2Setup.exe"
  DetailPrint "Установка Microsoft Edge WebView2 Runtime"
  ExecWait '"$PLUGINSDIR\MicrosoftEdgeWebview2Setup.exe" /silent /install' $1
  IfErrors webview_failed
  StrCmp $1 "0" webview_ready
  webview_failed:
    MessageBox MB_ICONSTOP "Не удалось установить WebView2. Проверьте подключение к интернету и повторите установку."
    Abort
  webview_ready:
  SetRegView 64
  SetOutPath "$INSTDIR"
  File "/oname=${EXE}" "..\target\release\dj-poltorashka.exe"
  !ifdef DYNAMIC_WEBVIEW
    File "..\target\release\WebView2Loader.dll"
  !endif
  SetOutPath "$INSTDIR\fl"
  File /r /x "*.flp" "${STAGE}\fl\*.*"
  SetOverwrite off
  File /r "${STAGE}\fl\*.flp"
  SetOverwrite on
  SetOutPath "$INSTDIR"
  WriteUninstaller "$INSTDIR\Uninstall.exe"
  WriteRegStr HKCU "${KEY}" "DisplayName" "${APP}"
  WriteRegStr HKCU "${KEY}" "DisplayVersion" "${APP_VERSION}"
  WriteRegStr HKCU "${KEY}" "DisplayIcon" "$INSTDIR\${EXE}"
  WriteRegStr HKCU "${KEY}" "UninstallString" '"$INSTDIR\Uninstall.exe"'
  CreateShortcut "$SMPROGRAMS\${APP}.lnk" "$INSTDIR\${EXE}"
SectionEnd

Section "Ярлык на рабочем столе" SEC_SHORTCUT
  CreateShortcut "$DESKTOP\${APP}.lnk" "$INSTDIR\${EXE}"
SectionEnd

; Both optional components use the publisher's interactive installer.
!macro DownloadComponent id name
  InitPluginsDir
  SetOutPath "$PLUGINSDIR\${name}"
  File "download-component.ps1"
  ${id}_download:
    DetailPrint "Загрузка и проверка ${name}"
    nsExec::ExecToLog /TIMEOUT=120000 '"$SYSDIR\WindowsPowerShell\v1.0\powershell.exe" -NoLogo -NoProfile -NonInteractive -ExecutionPolicy RemoteSigned -File "$OUTDIR\download-component.ps1" ${name}'
    Pop $0
    StrCmp $0 0 ${id}_verified
    DetailPrint "Ошибка загрузки или проверки ${name} (код $0)"
    MessageBox MB_RETRYCANCEL|MB_ICONEXCLAMATION "Не удалось загрузить или проверить ${name} (код $0). «Отмена» пропустит этот компонент. DJ Poltorashka уже установлен." /SD IDCANCEL IDRETRY ${id}_download
    Goto ${id}_done
  ${id}_verified:
    ClearErrors
!macroend

!ifdef WITH_CABLE
Section "VB-CABLE для голосового чата (через интернет)" SEC_CABLE
  SetRegView 64
  ReadRegStr $0 HKLM "${CABLE}" "ImagePath"
  StrCmp $0 "" 0 cable_done
  !insertmacro DownloadComponent cable VB-CABLE
  ExecShellWait "runas" "$OUTDIR\VBCABLE_Setup_x64.exe" "" SW_SHOWNORMAL $1
  IfErrors cable_error
  ReadRegStr $0 HKLM "${CABLE}" "ImagePath"
  StrCmp $0 "" cable_error
  MessageBox MB_ICONINFORMATION "Для завершения установки VB-CABLE перезагрузите Windows."
  Goto cable_done
  cable_error:
    MessageBox MB_ICONEXCLAMATION "Установка драйвера не подтверждена. Приложение доступно без виртуального микрофона. Драйвер можно установить отдельно с www.vb-cable.com."
  cable_done:
  SetOutPath "$INSTDIR"
SectionEnd
!endif

!ifdef WITH_LOOPMIDI
  !include "loopmidi.nsh"
!endif

Function .onInit
  ${IfNot} ${RunningX64}
    MessageBox MB_ICONSTOP "Нужна 64-разрядная Windows 10 или 11."
    Abort
  ${EndIf}
  !ifdef WITH_LOOPMIDI
    Call DetectLoopMidi
    ${If} $LoopMidiInstalled == 1
      SectionSetText ${SEC_LOOPMIDI} "loopMIDI уже установлен"
      SectionSetFlags ${SEC_LOOPMIDI} ${SF_RO}
    ${EndIf}
  !endif
  !ifdef WITH_CABLE
    SetRegView 64
    ReadRegStr $0 HKLM "${CABLE}" "ImagePath"
    ${If} $0 != ""
      SectionSetText ${SEC_CABLE} "VB-CABLE уже установлен"
      SectionSetFlags ${SEC_CABLE} ${SF_RO}
    ${EndIf}
  !endif
FunctionEnd

!insertmacro MUI_FUNCTION_DESCRIPTION_BEGIN
  !insertmacro MUI_DESCRIPTION_TEXT ${SEC_APP} "Микшер, управление панелью и звуковые кнопки. Если WebView2 отсутствует, загрузчик Microsoft установит его через интернет."
  !insertmacro MUI_DESCRIPTION_TEXT ${SEC_SHORTCUT} "Открывать приложение с рабочего стола."
  !ifdef WITH_LOOPMIDI
    !insertmacro MUI_DESCRIPTION_TEXT ${SEC_LOOPMIDI} "Для связи с FL Studio. Скачает loopMIDI с сайта Tobias Erichsen и откроет его установщик. Нужны интернет и права администратора. Для личного некоммерческого использования."
  !endif
  !ifdef WITH_CABLE
    !insertmacro MUI_DESCRIPTION_TEXT ${SEC_CABLE} "Скачает драйвер с сайта VB-Audio и откроет его установщик. Нужны права администратора и перезагрузка. Donationware, www.vb-cable.com."
  !endif
!insertmacro MUI_FUNCTION_DESCRIPTION_END

Section "Uninstall"
  SetRegView 64
  Delete "$INSTDIR\${EXE}"
  !ifdef DYNAMIC_WEBVIEW
    Delete "$INSTDIR\WebView2Loader.dll"
  !endif
  !include "${STAGE}\fl-uninstall.nsh"
  RMDir "$INSTDIR\fl\banks\Live"
  RMDir "$INSTDIR\fl\banks\Phonoteka"
  RMDir "$INSTDIR\fl\banks\Stronger"
  RMDir "$INSTDIR\fl\banks"
  RMDir "$INSTDIR\fl"
  Delete "$DESKTOP\${APP}.lnk"
  Delete "$SMPROGRAMS\${APP}.lnk"
  DeleteRegKey HKCU "${KEY}"
  DeleteRegValue HKCU "Software\Microsoft\Windows\CurrentVersion\Run" "DJ Poltorashka Rust"
  Delete "$INSTDIR\Uninstall.exe"
  RMDir "$INSTDIR"
SectionEnd
