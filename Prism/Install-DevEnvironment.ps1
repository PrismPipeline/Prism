<#
.SYNOPSIS
    Recreates the Prism development environment (Python311 + PythonLibs + FFmpeg) using uv.

.DESCRIPTION
    - Installs uv if it is not available.
    - Installs CPython 3.11.8 through uv into <Prism>\Python311 (and creates Prism.exe from pythonw.exe).
    - Installs the Python libraries into <Prism>\PythonLibs\Python3, \Python3\PySide and \Python311
      using the same layout PrismCore.py expects.
    - Downloads FFmpeg into <Prism>\Tools\FFmpeg\bin.

.PARAMETER Force
    Rebuild Python311, PythonLibs and FFmpeg even if they already exist.

.PARAMETER IncludeOIIO
    Also install the OpenImageIO wheel from PyPI into PythonLibs\Python311.

.PARAMETER Launch
    Start Prism after the installation finished.

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File .\Install-DevEnvironment.ps1
#>
[CmdletBinding()]
param(
    [string]$PythonVersion = "3.11.8",
    [switch]$Force,
    [switch]$IncludeOIIO,
    [switch]$SkipFFmpeg,
    [switch]$Launch
)

$ErrorActionPreference = "Stop"
$ProgressPreference = "SilentlyContinue"
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12

$prismRoot  = $PSScriptRoot
$pythonDir  = Join-Path $prismRoot "Python311"
$libsDir    = Join-Path $prismRoot "PythonLibs"
$ffmpegDir  = Join-Path $prismRoot "Tools\FFmpeg"
$tempDir    = Join-Path ([IO.Path]::GetTempPath()) ("prism_env_" + [guid]::NewGuid().ToString("N"))

# Library sets, mirroring the existing PythonLibs layout (versions match the current environment).
$libSets = [ordered]@{
    (Join-Path $libsDir "Python3") = @(
        "certifi==2024.2.2",
        "charset-normalizer==3.3.2",
        "idna==3.6",
        "imageio==2.31.2",
        "imageio-ffmpeg==0.4.9",
        "packaging==23.2",
        "psutil==5.9.8",
        "qtpy==2.4.1",
        "requests==2.31.0",
        "ruamel.yaml==0.18.6",
        "setuptools==69.1.1",
        "urllib3==2.0.7"
    )
    (Join-Path $libsDir "Python3\PySide") = @(
        "PySide6==6.6.2",
        "PySide6-Essentials==6.6.2",
        "PySide6-Addons==6.6.2",
        "shiboken6==6.6.2"
    )
    (Join-Path $libsDir "Python311") = @(
        "numpy==1.26.4",
        "pywin32==306",
        "ruamel.yaml.clib==0.2.8"
    )
}
if ($IncludeOIIO) {
    $libSets[(Join-Path $libsDir "Python311")] += "OpenImageIO"
}

function Write-Step([string]$Message) {
    Write-Host ""
    Write-Host "==> $Message" -ForegroundColor Cyan
}

function Invoke-Native {
    param([string]$Exe, [string[]]$Arguments)
    & $Exe @Arguments
    if ($LASTEXITCODE -ne 0) {
        throw "'$Exe $($Arguments -join ' ')' failed with exit code $LASTEXITCODE"
    }
}

function Find-Uv {
    $cmd = Get-Command uv.exe -ErrorAction SilentlyContinue
    if ($cmd) { return $cmd.Source }
    $candidates = @(
        (Join-Path $env:USERPROFILE ".local\bin\uv.exe"),
        (Join-Path $env:USERPROFILE ".cargo\bin\uv.exe"),
        (Join-Path $env:LOCALAPPDATA "uv\bin\uv.exe")
    )
    foreach ($c in $candidates) {
        if (Test-Path $c) { return $c }
    }
    return $null
}

function Install-Uv {
    Write-Step "Installing uv"
    $installer = Join-Path $tempDir "uv-install.ps1"
    Invoke-WebRequest -UseBasicParsing -Uri "https://astral.sh/uv/install.ps1" -OutFile $installer
    & powershell.exe -NoProfile -ExecutionPolicy Bypass -File $installer
    if ($LASTEXITCODE -ne 0) { throw "uv installer failed with exit code $LASTEXITCODE" }

    # Make the new install visible to this session without restarting the shell.
    $env:Path = [Environment]::GetEnvironmentVariable("Path", "User") + ";" + [Environment]::GetEnvironmentVariable("Path", "Machine")
}

function Install-Python([string]$Uv) {
    $pythonExe = Join-Path $pythonDir "python.exe"
    if ((Test-Path $pythonExe) -and -not $Force) {
        $current = & $pythonExe --version
        if ($current -eq "Python $PythonVersion") {
            Write-Host "Python $PythonVersion already present in $pythonDir"
            return
        }
    }

    Write-Step "Installing Python $PythonVersion via uv"
    $uvPythonDir = Join-Path $tempDir "uv-python"
    Invoke-Native $Uv @("python", "install", $PythonVersion, "--install-dir", $uvPythonDir, "--no-bin", "--no-registry")

    $installed = Get-ChildItem $uvPythonDir -Directory | Where-Object { $_.Name -like "cpython-$PythonVersion-windows-*" } | Select-Object -First 1
    if (-not $installed) { throw "uv did not produce a Python $PythonVersion installation in $uvPythonDir" }

    if (Test-Path $pythonDir) { Remove-Item $pythonDir -Recurse -Force }
    New-Item -ItemType Directory -Path $pythonDir | Out-Null
    Copy-Item -Path (Join-Path $installed.FullName "*") -Destination $pythonDir -Recurse -Force

    # Allow "uv pip install --target" and pip to work without the externally-managed guard.
    Get-ChildItem $pythonDir -Recurse -Filter "EXTERNALLY-MANAGED" -File | Remove-Item -Force
}

function Install-PrismExe {
    # Prism.exe is the interpreter renamed so Prism shows up under its own process name.
    $pythonw = Join-Path $pythonDir "pythonw.exe"
    if (-not (Test-Path $pythonw)) { throw "pythonw.exe not found in $pythonDir" }
    Copy-Item $pythonw (Join-Path $pythonDir "Prism.exe") -Force
}

function Write-PthFile {
    # Like the original embedded Python: a ._pth file isolates the interpreter from
    # user site-packages and PYTHONPATH, so only Prism's PythonLibs are used (e.g. PySide6 instead of a stray PyQt5).
    $pth = Join-Path $pythonDir "python311._pth"
    $lines = @("python311.zip", "DLLs", "Lib", ".")
    Set-Content -Path $pth -Value $lines -Encoding ASCII
}

function Install-PythonLibs([string]$Uv) {
    $pythonExe = Join-Path $pythonDir "python.exe"
    foreach ($target in $libSets.Keys) {
        if ((Test-Path $target) -and -not $Force -and (Get-ChildItem $target -Force | Select-Object -First 1)) {
            Write-Host "Skipping $target (already populated, use -Force to rebuild)"
            continue
        }
        Write-Step "Installing libraries into $target"
        if (Test-Path $target) { Remove-Item $target -Recurse -Force }
        New-Item -ItemType Directory -Path $target -Force | Out-Null

        $uvArgs = @("pip", "install", "--python", $pythonExe, "--target", $target, "--no-deps", "--link-mode", "copy") + $libSets[$target]
        Invoke-Native $Uv $uvArgs
    }
}

function Install-FFmpeg {
    $ffmpegExe = Join-Path $ffmpegDir "bin\ffmpeg.exe"
    if ((Test-Path $ffmpegExe) -and -not $Force) {
        Write-Host "FFmpeg already present at $ffmpegExe"
        return
    }

    Write-Step "Downloading FFmpeg"
    $urls = @(
        "https://www.gyan.dev/ffmpeg/builds/ffmpeg-release-essentials.zip",
        "https://github.com/BtbN/FFmpeg-Builds/releases/download/latest/ffmpeg-master-latest-win64-gpl.zip"
    )
    $zipPath = Join-Path $tempDir "ffmpeg.zip"
    $downloaded = $false
    foreach ($url in $urls) {
        try {
            Write-Host "Downloading $url"
            Invoke-WebRequest -UseBasicParsing -Uri $url -OutFile $zipPath
            $downloaded = $true
            break
        } catch {
            Write-Warning "Download failed: $($_.Exception.Message)"
        }
    }
    if (-not $downloaded) { throw "Could not download FFmpeg from any source." }

    Write-Host "Extracting ffmpeg.exe"
    $binDir = Join-Path $ffmpegDir "bin"
    New-Item -ItemType Directory -Path $binDir -Force | Out-Null

    Add-Type -AssemblyName System.IO.Compression.FileSystem
    $zip = [IO.Compression.ZipFile]::OpenRead($zipPath)
    try {
        $foundExe = $false
        foreach ($entry in $zip.Entries) {
            if ($entry.FullName -match '^[^/]+/bin/ffmpeg\.exe$') {
                [IO.Compression.ZipFileExtensions]::ExtractToFile($entry, $ffmpegExe, $true)
                $foundExe = $true
            } elseif ($entry.FullName -match '^[^/]+/LICENSE(\.txt)?$') {
                [IO.Compression.ZipFileExtensions]::ExtractToFile($entry, (Join-Path $ffmpegDir "LICENSE.txt"), $true)
            }
        }
        if (-not $foundExe) { throw "ffmpeg.exe was not found in the downloaded archive." }
    } finally {
        $zip.Dispose()
    }
}

function Test-Environment {
    Write-Step "Verifying installation"
    $pythonExe = Join-Path $pythonDir "python.exe"
    $check = @'
import sys, os
root = sys.argv[1]
libs = os.path.join(root, "PythonLibs")
sys.path[:0] = [
    os.path.join(libs, "Python311", "win32"),
    os.path.join(libs, "Python311", "win32", "lib"),
    os.path.join(libs, "Python311", "pywin32_system32"),
]
sys.path += [os.path.join(libs, "Python311"), os.path.join(libs, "Python3"), os.path.join(libs, "Python3", "PySide")]
os.add_dll_directory(os.path.join(libs, "Python311", "pywin32_system32"))
import numpy, psutil, requests, imageio, imageio_ffmpeg, packaging, certifi, urllib3, idna, charset_normalizer
import ruamel.yaml, win32api, win32com
from qtpy.QtWidgets import QApplication
import qtpy, shiboken6
print("Python", sys.version.split()[0], "| numpy", numpy.__version__, "| Qt API", qtpy.API_NAME, qtpy.QT_VERSION)
'@
    $checkFile = Join-Path $tempDir "check.py"
    Set-Content -Path $checkFile -Value $check -Encoding ASCII
    Invoke-Native $pythonExe @($checkFile, $prismRoot)

    $ffmpegExe = Join-Path $ffmpegDir "bin\ffmpeg.exe"
    if (Test-Path $ffmpegExe) {
        & $ffmpegExe -version | Select-Object -First 1
    }
}

try {
    New-Item -ItemType Directory -Path $tempDir -Force | Out-Null
    Write-Host "Prism root: $prismRoot"

    $uv = Find-Uv
    if (-not $uv) {
        Install-Uv
        $uv = Find-Uv
        if (-not $uv) { throw "uv was installed but uv.exe could not be located." }
    }
    Write-Host "Using uv: $uv ($(& $uv --version))"

    Install-Python $uv
    Install-PrismExe
    Install-PythonLibs $uv
    Write-PthFile
    if (-not $SkipFFmpeg) { Install-FFmpeg }
    Test-Environment

    Write-Host ""
    Write-Host "Development environment ready." -ForegroundColor Green
    Write-Host "Start Prism with: `"$pythonDir\Prism.exe`" `"$prismRoot\Scripts\PrismCore.py`""
    if ($Launch) {
        Start-Process -FilePath (Join-Path $pythonDir "Prism.exe") -ArgumentList "`"$prismRoot\Scripts\PrismCore.py`"" -WorkingDirectory $prismRoot
    }
} finally {
    if (Test-Path $tempDir) { Remove-Item $tempDir -Recurse -Force -ErrorAction SilentlyContinue }
}
