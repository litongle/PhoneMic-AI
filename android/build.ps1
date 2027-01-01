# Build with platform 35 + build-tools 35.0.0 and a JDK, no Gradle daemon/system configuration.
[CmdletBinding()]
param (
    [string]$Jdk = $env:JAVA_HOME,
    [string]$Sdk = $env:ANDROID_HOME,
    [string]$PlatformJar,
    [string]$BuildTools,
    [switch]$TestOnly
)
$ErrorActionPreference = 'Stop'
$settingsFile = Join-Path $PSScriptRoot 'build.local.psd1'
$localPaths = if (Test-Path -LiteralPath $settingsFile -PathType Leaf) {
    Import-PowerShellDataFile -LiteralPath $settingsFile
} else { @{} }
if (!$Jdk) { $Jdk = $localPaths.Jdk }
if (!$Sdk) { $Sdk = $env:ANDROID_SDK_ROOT }
if (!$Sdk) { $Sdk = $localPaths.Sdk }
if (!$BuildTools) {
    $BuildTools = if ($Sdk) { Join-Path $Sdk 'build-tools\35.0.0' } else { $localPaths.BuildTools }
}
if (!$PlatformJar) {
    $PlatformJar = if ($Sdk) { Join-Path $Sdk 'platforms\android-35\android.jar' } else { $localPaths.PlatformJar }
}
if (!$Jdk) { throw 'Set JAVA_HOME or pass -Jdk to select a JDK.' }
if (!$TestOnly -and (!$BuildTools -or !$PlatformJar)) {
    throw 'Set ANDROID_HOME or pass -Sdk, or specify -BuildTools and -PlatformJar.'
}
function Assert-ToolResult {
    if ($LASTEXITCODE -ne 0) { throw "Build tool exited with code $LASTEXITCODE." }
}
Push-Location -LiteralPath $PSScriptRoot
try {
    New-Item -ItemType Directory -Path build -Force | Out-Null
    $compiler = "$Jdk\bin\javac.exe"
    $java = "$Jdk\bin\java.exe"
    & $compiler -encoding UTF-8 --release 8 -Xlint:-options -d build src/Endpoint.java tests/EndpointTest.java
    Assert-ToolResult
    & $java -classpath build app.phonemic.companion.EndpointTest
    Assert-ToolResult
    & $compiler -encoding UTF-8 --release 8 -Xlint:-options -d build src/VideoWire.java tests/VideoWireTest.java
    Assert-ToolResult
    & $java -classpath build app.phonemic.companion.VideoWireTest
    Assert-ToolResult
    $zxing = "build/core-3.5.3.jar"
    if (!(Test-Path -LiteralPath $zxing)) {
        Invoke-WebRequest 'https://repo.maven.apache.org/maven2/com/google/zxing/core/3.5.3/core-3.5.3.jar' -OutFile $zxing
    }
    if ((Get-FileHash $zxing -Algorithm SHA256).Hash -ne '8D8064C1636FDAEF7189DD9055C7D59950A8940A12F2293956446EC3C109FD82') {
        throw 'Unexpected ZXing package checksum.'
    }
    & $compiler -encoding UTF-8 --release 8 -Xlint:-options -classpath $zxing -d build src/QrFrame.java tests/QrFrameTest.java
    Assert-ToolResult
    & $java -classpath "build;$zxing" app.phonemic.companion.QrFrameTest
    Assert-ToolResult
    if ($TestOnly) { return }

    # Only include the web app installed with this APK, never execute a page served by a QR host.
    $resources = '../phonemic/resources'
    $utf8 = [Text.UTF8Encoding]::new($false)
    $web = Get-Content -Raw -Encoding UTF8 "$resources/mobile.html"
    $rtc = Get-Content -Raw -Encoding UTF8 "$resources/desktop-rtc.js"
    $viewer = Get-Content -Raw -Encoding UTF8 "$resources/desktop.html"
    $composer = Get-Content -Raw -Encoding UTF8 "$resources/composer.html"
    $transport = Get-Content -Raw -Encoding UTF8 "$resources/composer-transport.js"
    $placeholder = '<!-- PHONEMIC_COMPOSER -->'
    if (!$web.Contains($placeholder) -or !$composer.Contains('phoneMicShareReady') -or !$composer.Contains('phoneMicShareAsync')) {
        throw 'Missing composer integration. Check the desktop and Android source revisions.'
    }
    $share = Get-Content -Raw -Encoding UTF8 import.js
    $native = Get-Content -Raw -Encoding UTF8 native.js
    if (!$rtc -or !$viewer.Contains('mountDesktop')) {
        throw 'Missing LAN desktop viewer. Check the desktop and Android source revisions.'
    }
    $web = $web.Replace($placeholder, "<script>$rtc</script><script>$native</script>$viewer$composer<script>$transport</script><script>$share</script>")
    $web = $web.Replace('<!--PHONEMIC_DEV_MODE-->', '<script>window.__PHONEMIC_DEV__=false;</script>')
    $locale = Get-Content -Raw -Encoding UTF8 "$resources/locales/zh_CN.json" | ConvertFrom-Json
    $json = $locale.mobile | ConvertTo-Json -Compress -Depth 16
    foreach ($folder in @('assets', 'classes', 'dex')) {
        $dir = Join-Path $PSScriptRoot "build\$folder"
        if (Test-Path -LiteralPath $dir) {
            $resolved = (Resolve-Path -LiteralPath $dir).Path
            if ($resolved -ne $dir -or ((Get-Item -LiteralPath $dir).Attributes -band [IO.FileAttributes]::ReparsePoint)) {
                throw "Unexpected build destination $resolved"
            }
            Remove-Item -LiteralPath $resolved -Force -Recurse
        }
        New-Item -ItemType Directory -Path $dir | Out-Null
    }
    [IO.File]::WriteAllText("$PSScriptRoot\build\assets\mobile.html", $web, $utf8)
    [IO.File]::WriteAllText("$PSScriptRoot\build\assets\lang.json", $json, $utf8)
    Copy-Item -Path "$resources/sodium.js","$resources/msgpack.min.js","$resources/crypto_providers.js",../NOTICE.txt,../LICENSE,NOTICE.android.txt -Destination build/assets/

    $aapt = "$BuildTools\aapt2.exe"
    & $aapt compile --dir res -o build/res.zip
    Assert-ToolResult
    & $aapt link --manifest AndroidManifest.xml -I $PlatformJar --java build -A build/assets -o build/shell.apk build/res.zip
    Assert-ToolResult
    $sources = (Get-ChildItem src -Filter '*.java').FullName
    & $compiler -encoding UTF-8 -source 8 -target 8 -Xlint:-options -bootclasspath "$PlatformJar;$BuildTools\core-lambda-stubs.jar" -classpath $zxing -d build/classes @sources build/app/phonemic/companion/R.java
    Assert-ToolResult
    & "$Jdk\bin\jar.exe" --create --file build/app.jar -C build/classes .
    Assert-ToolResult
    & $java -classpath "$BuildTools\lib\d8.jar" com.android.tools.r8.D8 --min-api 26 --release --lib $PlatformJar --output build/dex build/app.jar $zxing
    Assert-ToolResult
    Add-Type -AssemblyName System.IO.Compression.FileSystem
    $archive = [IO.Compression.ZipFile]::Open("$PSScriptRoot\build\shell.apk", 'Update')
    try {
        [IO.Compression.ZipFileExtensions]::CreateEntryFromFile($archive, "$PSScriptRoot\build\dex\classes.dex", 'classes.dex') | Out-Null
    } finally { $archive.Dispose() }
    & "$BuildTools\zipalign.exe" -f -p 4 build/shell.apk build/aligned.apk
    Assert-ToolResult
    if (!(Test-Path -LiteralPath 'signing/companion.p12')) {
        New-Item -ItemType Directory -Path signing -Force | Out-Null
        $bytes = New-Object byte[] 32
        $rand = [Security.Cryptography.RandomNumberGenerator]::Create()
        try { $rand.GetBytes($bytes) } finally { $rand.Dispose() }
        [IO.File]::WriteAllText("$PSScriptRoot\signing\pass.txt", [Convert]::ToBase64String($bytes), $utf8)
        & "$Jdk\bin\keytool.exe" -genkeypair -keystore signing/companion.p12 -storetype PKCS12 -storepass:file signing/pass.txt -dname 'CN=PhoneMic Local Companion' -alias companion -keyalg RSA -keysize 3072 -validity 10000
        Assert-ToolResult
    }
    $signer = "$BuildTools\lib\apksigner.jar"
    & $java -jar $signer sign --ks signing/companion.p12 --ks-pass file:signing/pass.txt --ks-key-alias companion --out build/PhoneMic-Android.apk build/aligned.apk
    Assert-ToolResult
    & $java -jar $signer verify --verbose --print-certs build/PhoneMic-Android.apk
    Assert-ToolResult
    & "$BuildTools\zipalign.exe" -c -p 4 build/PhoneMic-Android.apk
    Assert-ToolResult
    New-Item -ItemType Directory -Force -Path ../outputs | Out-Null
    Copy-Item -Force -LiteralPath build/PhoneMic-Android.apk -Destination ../outputs/PhoneMic-Android.apk
    Get-FileHash ../outputs/PhoneMic-Android.apk
} finally { Pop-Location }
