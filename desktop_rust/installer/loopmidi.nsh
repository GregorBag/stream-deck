Var LoopMidiInstalled

; Both the WiX bundle and its MSI use machine-wide uninstall entries.
; Look for the product name so other versions are left alone as well.
Function DetectLoopMidi
  StrCpy $LoopMidiInstalled 0
  !define UNINSTALL_KEY "Software\Microsoft\Windows\CurrentVersion\Uninstall"
  !macro ScanLoopMidi view
    SetRegView ${view}
    StrCpy $0 0
    ${Do}
      EnumRegKey $1 HKLM "${UNINSTALL_KEY}" $0
      ${If} $1 == ""
        ${ExitDo}
      ${EndIf}
      ReadRegStr $2 HKLM "${UNINSTALL_KEY}\$1" "DisplayName"
      ${If} $2 == "loopMIDI"
        StrCpy $LoopMidiInstalled 1
        ${ExitDo}
      ${EndIf}
      IntOp $0 $0 + 1
    ${Loop}
  !macroend
  !insertmacro ScanLoopMidi 32
  !insertmacro ScanLoopMidi 64
  ClearErrors
FunctionEnd

Section "loopMIDI для FL Studio (через интернет)" SEC_LOOPMIDI
  Call DetectLoopMidi
  StrCmp $LoopMidiInstalled 1 loop_done
  !insertmacro DownloadComponent loop loopMIDI
  ExecShellWait "open" "$OUTDIR\loopMIDISetup.exe" "" SW_SHOWNORMAL $1
  IfErrors loop_failed
  Call DetectLoopMidi
  StrCmp $LoopMidiInstalled 1 loop_done
  loop_failed:
    MessageBox MB_ICONEXCLAMATION "Установка loopMIDI не подтверждена. DJ Poltorashka уже установлен. Для подключения FL Studio повторите установку loopMIDI или скачайте его с www.tobias-erichsen.de/software/loopmidi.html." /SD IDOK
  loop_done:
    SetOutPath "$INSTDIR"
SectionEnd
