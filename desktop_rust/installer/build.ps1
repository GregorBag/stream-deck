param([switch]$WithCable, [switch]$WithLoopMidi)
$ErrorActionPreference = 'Stop'
Set-Location "$PSScriptRoot\.."
$tools = Join-Path $PWD '.tools'
New-Item -ItemType Directory -Force $tools,dist | Out-Null
$rustFlags = @($env:RUSTFLAGS -split ' ' | Where-Object { $_ })
if ($env:CARGO_ENCODED_RUSTFLAGS) {
    $rustFlags = $env:CARGO_ENCODED_RUSTFLAGS -split [char]31
}
if (Test-Path "$tools\cargo\bin\cargo.exe") {
    $env:CARGO_HOME = "$tools\cargo"
    $env:RUSTUP_HOME = "$tools\rustup"
    $env:PATH = "$env:CARGO_HOME\bin;$tools\mingw\bin;$env:PATH"
    $rustFlags = @('-Clink-self-contained=yes', '-Clinker-flavor=ld.lld', '-Clinker=rust-lld')
}
# Avoid publishing absolute paths to the build machine's Windows profile.
if ($env:USERPROFILE) {
    $env:CARGO_ENCODED_RUSTFLAGS = ($rustFlags + "--remap-path-prefix=$env:USERPROFILE=~") -join [char]31
}
cargo build --locked --release
if ($LASTEXITCODE) {throw "Cargo build failed"}
function Get-VerifiedArchive($url, $name, $hash) {
    $path = Join-Path $tools "$name.zip"
    if (!(Test-Path $path)) { Invoke-WebRequest -UseBasicParsing $url -OutFile $path }
    if ((Get-FileHash $path).Hash -ne $hash) { throw "Unexpected SHA256 for $name" }
    return $path
}
$makensis = "$tools\nsis-3.11\makensis.exe"
if (!(Test-Path $makensis)) {
    $zip = Get-VerifiedArchive 'https://downloads.sourceforge.net/project/nsis/NSIS%203/3.11/nsis-3.11.zip' 'nsis' 'C7D27F780DDB6CFFB4730138CD1591E841F4B7EDB155856901CDF5F214394FA1'
    Expand-Archive -LiteralPath $zip -DestinationPath $tools -Force
}
$bootstrap = "$tools\MicrosoftEdgeWebview2Setup.exe"
if (!(Test-Path $bootstrap)) {
    Invoke-WebRequest -UseBasicParsing 'https://go.microsoft.com/fwlink/p/?LinkId=2124703' -OutFile $bootstrap
}
$sig = Get-AuthenticodeSignature $bootstrap
if ($sig.Status -ne 'Valid' -or $sig.SignerCertificate.Subject -notlike 'CN=Microsoft Corporation,*') {
    throw 'Invalid WebView2 bootstrapper signature'
}
$version = (Get-Content -Raw -Encoding UTF8 'tauri.conf.json' | ConvertFrom-Json).version
$output = Join-Path 'dist' $version
New-Item -ItemType Directory -Force $output | Out-Null
$stage = New-Item -ItemType Directory -Path (Join-Path $tools ("package-" + [guid]::NewGuid()))
$flags = @('/INPUTCHARSET','UTF8','/V2',"/DAPP_VERSION=$version","/DSTAGE=$($stage.FullName)")
if ($WithLoopMidi) { $flags += '/DWITH_LOOPMIDI' }
if ($WithCable) { $flags += '/DWITH_CABLE' }
try {
    # Stage only the released files. Local recordings and edited FLPs stay private.
    $flRoot = Join-Path $stage.FullName 'fl'
    New-Item -ItemType Directory -Path $flRoot | Out-Null
    Copy-Item -LiteralPath 'fl\README.md','fl\CC0.txt','fl\SOURCES.txt','fl\device_DJPoltorashka.py' -Destination $flRoot
    $projects = @{
        Live = 'DJ Poltorashka.flp'
        Phonoteka = 'DJ Poltorashka - Phonoteka.flp'
        Stronger = 'DJ Poltorashka - Stronger Stems.flp'
    }
    foreach ($bank in $projects.Keys) {
        $source = "fl\banks\$bank"
        $dest = Join-Path $flRoot "banks\$bank"
        New-Item -ItemType Directory -Path $dest -Force | Out-Null
        Copy-Item -LiteralPath "$source\banks.json",(Join-Path $source $projects[$bank]) -Destination $dest
        if ($bank -ne 'Stronger') {
            $samples = @(Get-ChildItem -File -LiteralPath $source -Filter '*.wav')
            if ($samples.Count -ne 32) { throw "Expected 32 samples in $source" }
            Copy-Item -LiteralPath $samples.FullName -Destination $dest
        }
    }
    # Never delete user projects, including edits to the starter FLPs.
    Get-ChildItem -LiteralPath $flRoot -Recurse -File | Where-Object Extension -NE '.flp' | ForEach-Object {
        'Delete "$INSTDIR\fl' + $_.FullName.Substring($flRoot.Length).Replace('$','$$') + '"'
    } | Set-Content -Encoding UTF8 -LiteralPath (Join-Path $stage.FullName 'fl-uninstall.nsh')
    $app = Join-Path $stage.FullName 'DJ Poltorashka.exe'
    Copy-Item -LiteralPath 'target\release\dj-poltorashka.exe' -Destination $app
    $files = @($app, $flRoot)
    if (Test-Path 'target\release\WebView2Loader.dll') {
        $flags += '/DDYNAMIC_WEBVIEW'
        $files += 'target\release\WebView2Loader.dll'
    }
    Compress-Archive -LiteralPath $files -DestinationPath "$output\DJ-Poltorashka-Portable.zip" -Force
    & $makensis @flags 'installer\setup.nsi'
    if ($LASTEXITCODE) {throw 'NSIS build failed'}
} finally {
    if ($stage.Parent.FullName -eq $tools -and $stage.Name -like 'package-*') {
        Remove-Item -LiteralPath $stage.FullName -Recurse -Force
    }
}
