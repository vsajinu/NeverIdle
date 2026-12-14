# Ships a new NeverIdle version: bumps the version, builds the installer, commits and pushes
# the app's code (private repo vsajinu/NeverIdle-Source), and publishes a release with the
# installer on the public repo vsajinu/NeverIdle (this folder).
# Installed copies see the release next time they open and show an "Update" button.
#
#   powershell -ExecutionPolicy Bypass -File release.ps1 -Version 1.0.1 -Message "what changed"
#
#   -Version   new version number (must be higher than the last one)
#   -Message   commit message, also used as the release notes
#   -DryRun    bump + build only: nothing is committed, pushed or published
param(
    [Parameter(Mandatory = $true)][string]$Version,
    [Parameter(Mandatory = $true)][string]$Message,
    [switch]$DryRun
)
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot
$src = (Resolve-Path "..\Rejoiner\app").Path
$py = "$src\rejoiner_gui.py"

if ($Version -notmatch '^\d+\.\d+\.\d+$') { throw "Version must look like 1.2.3" }
$tag = "v$Version"

# no re-using a version: installed apps only update to a HIGHER number
$current = (Select-String -Path $py -Pattern '^APP_VERSION = "([\d.]+)"').Matches[0].Groups[1].Value
if ([version]$Version -lt [version]$current) { throw "Version $Version is lower than the current $current" }
if (-not $DryRun) {
    # through cmd: "release not found" on stderr is the expected answer here, and
    # Windows PowerShell would treat it as a fatal error under ErrorActionPreference Stop
    cmd /c "gh release view $tag --repo vsajinu/NeverIdle >nul 2>nul"
    if ($LASTEXITCODE -eq 0) { throw "Release $tag already exists - pick a higher version" }
}

# 1. bump the version inside the app (the build and the update check read it from here)
$text = [IO.File]::ReadAllText($py)
$text = [regex]::Replace($text, '(?m)^APP_VERSION = "[\d.]+"', "APP_VERSION = `"$Version`"")
[IO.File]::WriteAllText($py, $text, (New-Object Text.UTF8Encoding($false)))
Write-Host "Version: $current -> $Version"
foreach ($readme in @("$PSScriptRoot\README.md")) {   # "## Preview (Version x.y.z)"
    # only the top (newest) preview heading: older previews below keep their version
    $t = [IO.File]::ReadAllText($readme)
    $t = ([regex]'(?m)^## Preview \(Version [\d.]+\)').Replace($t, "## Preview (Version $Version)", 1)
    [IO.File]::WriteAllText($readme, $t, (New-Object Text.UTF8Encoding($false)))
}

# 2. build the exe + installer
& "$PSScriptRoot\build.ps1"
$setup = (Resolve-Path "output\NeverIdle-Setup-$Version.zip").Path  # the installer, zipped

if ($DryRun) { Write-Host "Dry run: built $setup - nothing pushed."; exit 0 }

# 3. commit + push the app's code (config.json is git-ignored, so accounts never go up), tagged
git -C $src add -A
git -C $src commit -m $Message -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
if ($LASTEXITCODE) { throw "git commit failed" }
git -C $src tag $tag
git -C $src push
if ($LASTEXITCODE) { throw "git push (source) failed" }
git -C $src push origin $tag
if ($LASTEXITCODE) { throw "git push (source tag) failed" }

# 4. this folder (public repo): push any changes to the build kit or README
git -C $PSScriptRoot add -A
git -C $PSScriptRoot diff --cached --quiet
if ($LASTEXITCODE) {
    git -C $PSScriptRoot commit -m "NeverIdle $Version" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
    git -C $PSScriptRoot push
    if ($LASTEXITCODE) { throw "git push (installer repo) failed" }
}

# 5. public release with the installer
gh release create $tag $setup --repo vsajinu/NeverIdle --target main --title "NeverIdle $Version" --notes "$Message`n`nTo install: download NeverIdle-Setup-$Version.zip, unzip it (right-click, Extract All) and run NeverIdle-Setup-$Version.exe."
if ($LASTEXITCODE) { throw "gh release create failed" }
Write-Host "Released NeverIdle ${Version}: https://github.com/vsajinu/NeverIdle/releases/tag/$tag"
