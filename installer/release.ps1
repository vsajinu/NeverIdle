# Ships a new NeverIdle version: bumps the version, builds the installer, commits, tags and
# pushes the repo (vsajinu/NeverIdle), and publishes a release with the installer attached.
# Installed copies see the release next time they open and show an "Update" button.
#
#   powershell -ExecutionPolicy Bypass -File installer\release.ps1 -Version 1.0.1 -Message "what changed"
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
$root = (Resolve-Path "..").Path
$py = "$root\desktop\rejoiner_gui.py"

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

# only what you've already added to git is released: a stray file must never reach the public repo
$branch = git -C $root branch --show-current
if ($branch -ne "main") { throw "Releases are pushed from main, but '$branch' is checked out" }
$stray = @(git -C $root status --porcelain --untracked-files=all | Where-Object { $_.StartsWith('??') })
if ($stray) { throw "These files aren't in git. Add, ignore or delete them first:`n$($stray -join "`n")" }

Push-Location $root
python -m unittest discover -s tests -t .
$failed = $LASTEXITCODE
Pop-Location
if ($failed) { throw "Tests failed - nothing was changed" }

# 1. bump the version inside the app (the build and the update check read it from here)
$text = [IO.File]::ReadAllText($py)
$text = [regex]::Replace($text, '(?m)^APP_VERSION = "[\d.]+"', "APP_VERSION = `"$Version`"")
[IO.File]::WriteAllText($py, $text, (New-Object Text.UTF8Encoding($false)))
Write-Host "Version: $current -> $Version"
# "## Preview (Version x.y.z)": only the top (newest) preview heading; older ones keep their version
$readme = "$root\README.md"
$t = [IO.File]::ReadAllText($readme)
$t = ([regex]'(?m)^## Preview \(Version [\d.]+\)').Replace($t, "## Preview (Version $Version)", 1)
[IO.File]::WriteAllText($readme, $t, (New-Object Text.UTF8Encoding($false)))

# 2. build the exe + installer
& "$PSScriptRoot\build.ps1"
$archive = (Resolve-Path "$PSScriptRoot\output\NeverIdle-Setup-$Version.zip").Path

if ($DryRun) { Write-Host "Dry run: built $archive - nothing pushed."; exit 0 }

# 3. commit + push the changes to files already in git, tagged
git -C $root add -u
git -C $root commit -m $Message -m "Co-Authored-By: Claude Code <noreply@anthropic.com>"
if ($LASTEXITCODE) { throw "git commit failed" }
git -C $root tag $tag
git -C $root push origin main
if ($LASTEXITCODE) { throw "git push failed" }
git -C $root push origin $tag
if ($LASTEXITCODE) { throw "git push (tag) failed" }

# 4. public release with the installer
gh release create $tag $archive --repo vsajinu/NeverIdle --verify-tag --title "NeverIdle $Version" --notes "$Message`n`nDownload NeverIdle-Setup-$Version.zip, choose Extract All, then run NeverIdle-Setup-$Version.exe from the extracted folder."
if ($LASTEXITCODE) { throw "gh release create failed" }
Write-Host "Released NeverIdle ${Version}: https://github.com/vsajinu/NeverIdle/releases/tag/$tag"
