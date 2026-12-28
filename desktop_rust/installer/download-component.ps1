param([Parameter(Mandatory)][ValidateSet('loopMIDI','VB-CABLE')][string]$Component)

# Download only. NSIS opens the publisher's interactive installer after success.
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
if ($Component -eq 'loopMIDI') {
    $url = 'https://www.tobias-erichsen.de/wp-content/uploads/2020/01/loopMIDISetup_1_0_16_27.zip'
    $archiveHash = '975399EB76E2C5A1D553ECD8975AB361261CCAB8FD9412B8060B19877CB4E0D5'
    $exe = Join-Path $PSScriptRoot 'loopMIDISetup.exe'
    $exeHash = '86DB060B586B57DBEEAAB32412602A9DD7F9E4298AB7586E667B7E7DBCF60ED6'
    $thumbprint = '6D2DF58CB05797A7543B58D60E7B7756DDBC846E'
} else {
    $url = 'https://download.vb-audio.com/Download_CABLE/VBCABLE_Driver_Pack46.zip'
    $archiveHash = 'BC44E8974191A5A2427D6C979E2DAB08DBB09925F3F435DFA2F0BA3E45B6EB90'
    $exe = Join-Path $PSScriptRoot 'VBCABLE_Setup_x64.exe'
    $exeHash = '734C35DFA6D98F48782A451633CEB471166EC70D60482FD89A1123D0EE3C4F41'
    $thumbprint = 'A77952D93229D0EC36E2543081EEA7D125732B9C'
}
$zip = Join-Path $PSScriptRoot "$Component.zip"
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
try {
    Invoke-WebRequest -UseBasicParsing -Uri $url -TimeoutSec 60 -OutFile $zip
} catch {
    exit 10
}
if ((Get-FileHash -LiteralPath $zip -Algorithm SHA256).Hash -ne $archiveHash) {
    exit 11
}
Expand-Archive -LiteralPath $zip -DestinationPath $PSScriptRoot -Force
if ((Get-FileHash -LiteralPath $exe -Algorithm SHA256).Hash -ne $exeHash) {
    exit 11
}
$signature = Get-AuthenticodeSignature -LiteralPath $exe
if ($signature.Status -ne 'Valid' -or $signature.SignerCertificate.Thumbprint -ne $thumbprint) {
    exit 12
}
exit 0
