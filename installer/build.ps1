# Builds NeverIdle.exe (PyInstaller) and the installer (Inno Setup) from the app source one
# folder up (the repo root). Output: output\NeverIdle-Setup-<version>.exe, and the same installer zipped
# as output\NeverIdle-Setup-<version>.zip (that's what gets published).
#
#   powershell -ExecutionPolicy Bypass -File build.ps1
#
# Needs: Python with the app's requirements + pyinstaller, and Inno Setup 6.
param([switch]$LocalApp, [string]$PythonExe = "python",
      [ValidatePattern('^[a-f0-9]{32}$')][string]$BuildId = [guid]::NewGuid().ToString("N"))
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot
$src = (Resolve-Path "..").Path  # repo root: rejoiner_gui.py, logo.ico, requirements.txt

# version comes from the app itself (APP_VERSION = "x.y.z")
$m = Select-String -Path "$src\rejoiner_gui.py" -Pattern '^APP_VERSION = "([\d.]+)"' | Select-Object -First 1
if (-not $m) { throw "APP_VERSION not found in rejoiner_gui.py" }
$version = $m.Matches[0].Groups[1].Value
Write-Host "Building NeverIdle $version from $src"
$build = Join-Path $PSScriptRoot "build"
if ($LocalApp) {
    $build = Join-Path $env:LOCALAPPDATA "NeverIdle\builds\$BuildId"
}
New-Item -ItemType Directory -Force -Path $build | Out-Null

# Windows file properties for NeverIdle.exe (name, version, publisher)
$parts = ($version.Split('.') + @('0', '0', '0'))[0..3] -join ', '
@"
VSVersionInfo(
  ffi=FixedFileInfo(filevers=($parts), prodvers=($parts)),
  kids=[StringFileInfo([StringTable('040904B0', [
    StringStruct('CompanyName', 'vsajinu'),
    StringStruct('FileDescription', 'NeverIdle'),
    StringStruct('FileVersion', '$version'),
    StringStruct('InternalName', 'NeverIdle'),
    StringStruct('OriginalFilename', 'NeverIdle.exe'),
    StringStruct('ProductName', 'NeverIdle'),
    StringStruct('ProductVersion', '$version')])]),
    VarFileInfo([VarStruct('Translation', [1033, 1200])])])
"@ | Set-Content -Encoding utf8 "$build\version_info.txt"

& $PythonExe -m pip install --quiet --disable-pip-version-check -r "$src\requirements.txt" pyinstaller
if ($LASTEXITCODE) { throw "pip failed" }

# one folder (not one file): starts faster and antivirus flags it far less often
& $PythonExe -m PyInstaller --noconfirm --clean --windowed --name NeverIdle `
    --icon "$src\logo.ico" `
    --add-data "$src\logo.ico;." --add-data "$src\logo-icon.png;." `
    --version-file "$build\version_info.txt" `
    --distpath "$build\dist" --workpath "$build\work" --specpath $build `
    "$src\rejoiner_gui.py"
if ($LASTEXITCODE) { throw "PyInstaller failed" }
if ($LocalApp) { return }

$iscc = @("$env:LOCALAPPDATA\Programs\Inno Setup 6\ISCC.exe",
          "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe",
          "$env:ProgramFiles\Inno Setup 6\ISCC.exe") | Where-Object { Test-Path $_ } | Select-Object -First 1
if (-not $iscc) { throw "Inno Setup 6 not found (winget install JRSoftware.InnoSetup)" }
# antivirus / OneDrive sometimes hold the new installer for a moment ("EndUpdateResource failed"): retry
foreach ($try in 1..4) {
    & $iscc /Q "/DAppVersion=$version" installer.iss
    if (-not $LASTEXITCODE) { break }
    if ($try -eq 4) { throw "Inno Setup failed" }
    Write-Host "Inno Setup failed (try $try), retrying..."
    Start-Sleep -Seconds 5
}

$out = "output\NeverIdle-Setup-$version.exe"
$zip = "output\NeverIdle-Setup-$version.zip"
Compress-Archive -Path $out -DestinationPath $zip -CompressionLevel Optimal -Force
Write-Host ("Done: {0} ({1:N1} MB)" -f (Resolve-Path $zip), ((Get-Item $zip).Length / 1MB))
