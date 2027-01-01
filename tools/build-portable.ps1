# Windows x64 / Python 3.13. From the project root:
#   uv sync --locked
#   uv pip install --python .venv\Scripts\python.exe pyinstaller==6.22.3
#   powershell -NoProfile -File tools\build-portable.ps1
# To stage a new version while the old one is running:
#   powershell -NoProfile -File tools\build-portable.ps1 -DestinationName PhoneMic-Windows-2.2
# The entire output folder travels together.
[CmdletBinding()]
param(
    [ValidatePattern('\APhoneMic-Windows(?:-[0-9]+(?:\.[0-9]+){1,2})?\z')]
    [string]$DestinationName = 'PhoneMic-Windows'
)

$ErrorActionPreference = 'Stop'
$root = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '..')).Path
$python = Join-Path $root '.venv\Scripts\python.exe'
$stage = Join-Path $root 'build\portable'
$dest = Join-Path 'outputs' $DestinationName
$out = Join-Path $root $dest
$apk = Join-Path $root 'outputs\PhoneMic-Android.apk'
$utf8 = [System.Text.UTF8Encoding]::new($false)
if (-not (Test-Path -LiteralPath $python)) { throw 'Create the .venv with uv sync --locked first.' }

function Assert-PhoneMicOutputIdle {
    $exe = Join-Path $out 'PhoneMic.exe'
    if (Get-Process -Name PhoneMic -ErrorAction SilentlyContinue | Where-Object { $_.Path -eq $exe }) {
        throw "PhoneMic is running from $out. Use a different -DestinationName or exit PhoneMic first."
    }
}

Assert-PhoneMicOutputIdle
if ($DestinationName -ne 'PhoneMic-Windows' -and !(Test-Path -LiteralPath $apk -PathType Leaf)) {
    throw 'Build outputs\PhoneMic-Android.apk with android\build.ps1 before staging a release.'
}
Push-Location -LiteralPath $root
try {
    foreach ($dir in @('build', 'build\portable', 'build\portable\dist', 'build\portable\dist\PhoneMic',
                       'outputs', $dest)) {
        $path = Join-Path $root $dir
        if (-not (Test-Path -LiteralPath $path)) {
            New-Item -ItemType Directory -Path $path | Out-Null
        }
        $item = Get-Item -LiteralPath $path
        if (-not $item.PSIsContainer -or ($item.Attributes -band [IO.FileAttributes]::ReparsePoint) -or
            $item.FullName -ne $path) { throw "Unsafe build directory: $path" }
    }

    $version = & $python -c "import tomllib; print(tomllib.load(open('pyproject.toml','rb'))['project']['version'])"
    if ($LASTEXITCODE -ne 0 -or $version -notmatch '^\d+\.\d+\.\d+$') { throw 'Expected a three-part package version.' }
    [xml]$manifest = Get-Content -LiteralPath 'android\AndroidManifest.xml' -Raw -Encoding UTF8
    $namespace = 'http://schemas.android.com/apk/res/android'
    $release = $manifest.DocumentElement.GetAttribute('versionName', $namespace)
    $code = $manifest.DocumentElement.GetAttribute('versionCode', $namespace)
    if ($release -notmatch '^\d+\.\d+(\.\d+)?$' -or $code -notmatch '^\d+$' -or [int]$code -gt 65535) {
        throw 'Expected a numeric Android version and a file revision up to 65535.'
    }
    $productVersion = "$version+ai.$release"
    $revision = 'local'
    if (Get-Command git -ErrorAction SilentlyContinue) {
        $commit = git rev-parse --short HEAD 2>$null
        if ($LASTEXITCODE -eq 0) {
            $revision = $commit
            $changes = git status --porcelain --untracked-files=normal 2>$null
            if ($LASTEXITCODE -ne 0 -or $changes) { $revision += '+local' }
        }
    }
    $metadata = @{version=$productVersion; commit=$revision; date=(Get-Date -Format 'yyyy-MM-dd HH:mm:ss')}
    [IO.File]::WriteAllText("$stage\build_info.json", ($metadata | ConvertTo-Json), $utf8)
    $numbers = $version.Replace('.', ',') + ',' + $code
    [IO.File]::WriteAllText("$stage\version.txt", @"
VSVersionInfo(
    ffi=FixedFileInfo(filevers=($numbers), prodvers=($numbers), mask=0x3f, flags=0,
                      OS=0x40004, fileType=1, subtype=0, date=(0, 0)),
    kids=[StringFileInfo([StringTable('040904B0', [
        StringStruct('ProductName','PhoneMic AI'),
        StringStruct('FileDescription','PhoneMic AI for Windows'),
        StringStruct('OriginalFilename','PhoneMic.exe'),
        StringStruct('FileVersion','$version.$code'),
        StringStruct('ProductVersion','$productVersion'),
        StringStruct('LegalCopyright','PhoneMic contributors, Apache-2.0')
    ])]), VarFileInfo([VarStruct('Translation', [1033, 1200])])])
"@, $utf8)

    # Keep a console-free entry point. The smoke check exercises the same frozen Qt,
    # image, network-adapter and dynamically imported Uvicorn dependencies as the app.
    [IO.File]::WriteAllText("$stage\launcher.py", @'
import multiprocessing
import os
import sys
from pathlib import Path

multiprocessing.freeze_support()
if sys.stdout is None:
    sys.stdout = open(os.devnull, "w")
if sys.stderr is None:
    sys.stderr = open(os.devnull, "w")

if sys.argv[1:] == ["--self-check"]:
    import traceback
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    try:
        import netifaces
        import uvicorn
        from PySide6.QtWidgets import QApplication
        from PySide6.QtGui import QImageReader
        from phonemic.PhoneMic import main
        from phonemic.gui.ai_input import target_info
        from phonemic.gui.desktop_source import DesktopSource
        from phonemic.gui.share_prompt import SharePrompt
        from phonemic.server.desktop_rtc import MediaSession, RTCPeerConnection, _frame
        from phonemic.server.desktop_trust import verify_device
        from phonemic.server.native_video import VideoEncoder, pack_record
        from av import CodecContext
        from PySide6.QtGui import QImage
        from phonemic.server.api import LOGGING_CONFIG, app
        from phonemic.utils.paths import get_res_path, get_build_info
        qt = QApplication([])
        netifaces.interfaces()
        target_info()
        sample=QImage(128, 72, QImage.Format.Format_RGB32)
        sample.fill(0xff112233)
        assert _frame(sample).width == 128
        assert CodecContext.create("libvpx", "w").name == "libvpx"
        encoder = VideoEncoder(candidates=("libx264",))
        info, payload = encoder.encode(sample,"auto",1.0,False)
        assert info["key"] and info["format"]=="h264"
        assert pack_record(os.urandom(32),1,info,payload).startswith(b"PMV1")
        assert encoder.encode(sample,"auto",2.0,False)[0]["format"] == "png"
        encoder.close()
        assert verify_device({},bytes(32),bytes(48)) is None
        for name in ("desktop.html", "desktop-rtc.js", "composer.html", "composer-transport.js", "mobile.html", "sodium.js", "locales/zh_CN.json"):
            assert Path(get_res_path(name)).is_file(), name
        assert get_build_info()[0] != "0.0.0"
        assert {b"png", b"jpeg"} <= {bytes(fmt) for fmt in QImageReader.supportedImageFormats()}
        uvicorn.Config(app, ws="websockets-sansio", loop="asyncio", log_config=LOGGING_CONFIG).load()
    except Exception:
        traceback.print_exc()
        sys.exit(1)
else:
    from phonemic.PhoneMic import main
    main()
'@, $utf8)

    $options = @(
        '--name', 'PhoneMic', '--onedir', '--windowed', '--noupx', '--noconfirm',
        '--log-level', 'WARN', '--specpath', $stage, '--workpath', "$stage\work",
        '--distpath', "$stage\dist", '--paths', $root,
        '--version-file', "$stage\version.txt", '--icon', "$root\phonemic\resources\favicon.ico",
        '--hidden-import', '_cffi_backend', '--hidden-import', 'uvicorn.protocols.websockets.websockets_sansio_impl',
        '--hidden-import', 'uvicorn.loops.asyncio', '--hidden-import', 'uvicorn.lifespan.on',
        '--hidden-import', 'uvicorn.protocols.http.auto', '--hidden-import', 'anyio._backends._asyncio',
        '--hidden-import', 'av._bundle', '--hidden-import', 'aiortc.codecs.vpx',
        '--exclude-module', 'tkinter', '--exclude-module', 'pytest', '--exclude-module', 'playwright',
        '--copy-metadata', 'netifaces-plus', '--add-data', "$root\phonemic\resources:phonemic/resources",
        '--add-data', "$stage\build_info.json:."
    )
    foreach ($package in @('aiortc','aioice','av','cryptography','dnspython','google-crc32c','ifaddr','pylibsrtp','pyopenssl','pyee')) {
        $options += @('--copy-metadata', $package)
    }
    if (Test-Path -LiteralPath $apk -PathType Leaf) {
        $options += @('--add-data', ($apk + ':.'))
    }
    foreach ($file in (Get-ChildItem -LiteralPath $root -File -Filter 'USER_GUIDE*.md')) {
        $options += @('--add-data', ($file.FullName + ':.'))
    }
    & $python -m PyInstaller @options "$stage\launcher.py"
    if ($LASTEXITCODE -ne 0) { throw 'PyInstaller build failed.' }

    # Check the fresh stage before copying over a working build. Files from a
    # previous release must not mask missing libraries in the new one.
    $fresh = "$stage\dist\PhoneMic"
    if ((Get-Item -LiteralPath "$fresh\PhoneMic.exe").VersionInfo.ProductVersion -ne $productVersion) {
        throw 'Unexpected portable product version.'
    }
    if ((Test-Path -LiteralPath $apk -PathType Leaf) -and
        (Get-FileHash -LiteralPath $apk).Hash -ne (Get-FileHash -LiteralPath "$fresh\_internal\PhoneMic-Android.apk").Hash) {
        throw 'Bundled Android package does not match the newly built APK.'
    }
    $previous = $env:LOCALAPPDATA
    try {
        $env:LOCALAPPDATA = Join-Path $stage 'smoke'
        $probe = Start-Process -FilePath "$fresh\PhoneMic.exe" -ArgumentList '--self-check' -WorkingDirectory $fresh -WindowStyle Hidden -Wait -PassThru -RedirectStandardError "$stage\smoke.log"
        if ($probe.ExitCode -ne 0) {
            Get-Content -LiteralPath "$stage\smoke.log"
            throw "Portable self-check failed ($($probe.ExitCode))."
        }
    } finally {
        $env:LOCALAPPDATA = $previous
    }
    Assert-PhoneMicOutputIdle
    Get-ChildItem -LiteralPath $fresh | Copy-Item -Destination $out -Recurse -Force
    foreach ($file in @('LICENSE', 'LICENSE.LGPL.txt', 'NOTICE.txt', 'NOTICE_en.txt', 'NOTICE-Desktop.txt', 'README.md', 'LOGO.png')) {
        Copy-Item -LiteralPath (Join-Path $root $file) -Destination $out -Force
    }
    Copy-Item -LiteralPath (Join-Path $root 'AI-Guide.md') -Destination $out -Force
    $images = New-Item -ItemType Directory -Path (Join-Path $out 'docs\images') -Force
    Copy-Item -LiteralPath (Join-Path $root 'docs\images\floating-mouse.png') -Destination $images.FullName -Force
    [IO.File]::WriteAllText("$out\LOCAL-BUILD.txt", @"
PhoneMic AI for Windows $productVersion. Source: https://github.com/litongle/PhoneMic-AI ($revision).
Based on https://github.com/franj/PhoneMic.
Modified for AI drafting, attachments and guarded Windows input.
The Windows adapter uses netifaces-plus (MIT). Its license is in _internal.
Keep the executable and _internal directory together when copying the app.
"@, $utf8)

    Write-Output "Portable self-check passed: $out\PhoneMic.exe"
} finally {
    Pop-Location
}
