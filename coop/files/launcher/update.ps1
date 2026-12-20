# Modded co-op: the game starts this when a host runs another version and the player said yes (title, MULTIPLAYER > MODS).
# Once the game has closed: downloads that version from the mod's releases page, checks it, puts it in place of this one
# (save\ is never touched) and starts it. When anything fails this version stays as it was.
# Tests: DCO_UPDATE_API (another releases address), DCO_UPDATE_QUIET=1 (no message boxes, no game started).
param([Parameter(Mandatory)][ValidatePattern('^\d+(\.\d+)+$')][string]$Version, [Parameter(Mandatory)][ValidatePattern('^[0-9a-f]{8}$')][string]$Content)
$ErrorActionPreference = 'Stop'
$repo = 'rebell0w/dark-cloud-modded-coop'
$page = "https://github.com/$repo/releases"
$api = if ($env:DCO_UPDATE_API) { $env:DCO_UPDATE_API } else { "https://api.github.com/repos/$repo/releases/tags" }
$proto = if ($env:DCO_UPDATE_API) { '=https,http' } else { '=https' }
$quiet = $env:DCO_UPDATE_QUIET -eq '1'
$mod = [IO.Path]::GetFullPath((Join-Path $PSScriptRoot '..'))
$work = Join-Path $mod 'update'; $old = Join-Path $work 'old'; $new = Join-Path $work 'new'
$curl = "$env:SystemRoot\System32\curl.exe"
Set-Location $env:TEMP
[Environment]::CurrentDirectory = $env:TEMP # (the game starts this in its own folder, which could not be renamed then)
$host.UI.RawUI.WindowTitle = "Dark Cloud Co-op: version $Version"
$failed = ''; $done = $false
# One rename, all or nothing (Move-Item moves a folder file by file when one of them is in use).
function Move-Whole([string]$from, [string]$to) {
    if ([IO.Directory]::Exists($from)) { [IO.Directory]::Move($from, $to) } else { [IO.File]::Move($from, $to) }
}
try {
    Write-Host "Dark Cloud Co-op: getting the host's version, $Version`n"
    for ($i = 0; Get-Process | Where-Object { $_.Path -and $_.Path.StartsWith("$mod\", 'OrdinalIgnoreCase') }; $i++) {
        if ($i -ge 60) { throw 'The game is still running. Close it and try again.' }
        Start-Sleep 1
    }
    if (Test-Path -LiteralPath $old) { throw "An earlier update stopped half way. Its files are in $old. Unzip the host's version by hand." }
    if (Test-Path -LiteralPath $work) { Remove-Item -LiteralPath $work -Recurse -Force }
    New-Item -ItemType Directory -Force -Path $new | Out-Null

    $json = & $curl -L --fail --silent --max-time 30 --proto $proto --proto-redir $proto -A 'dark-cloud-modded-coop' "$api/v$Version"
    if ($LASTEXITCODE -eq 22) { throw "Version $Version is not on the releases page. Ask the host for their zip." }
    if ($LASTEXITCODE) { throw "The releases page did not answer (curl $LASTEXITCODE). Check your internet connection." }
    $release = ($json -join "`n") | ConvertFrom-Json
    if ($release.body -match 'content-version ([0-9a-f]{16})' -and -not $Matches[1].StartsWith($Content)) {
        throw "The host plays their own build of $Version, not the one on the releases page. Ask the host for their zip."
    }
    $asset = @($release.assets | Where-Object { $_.name -like '*.zip' -and $_.name -like '*Co-op*' })[0]
    if (-not $asset) { throw "Version $Version has no zip on the releases page. Ask the host for it." }
    if (-not $env:DCO_UPDATE_API -and -not $asset.browser_download_url.StartsWith("$page/download/")) { throw 'The download is not from the mod''s own releases page.' }
    if ($asset.digest -notmatch '^sha256:([0-9a-f]{64})$') { throw 'The releases page gives no checksum for the zip.' }
    $sha = $Matches[1]

    $zip = Join-Path $work 'update.zip'
    Write-Host ('Downloading {0:N0} MB ...' -f ($asset.size / 1MB))
    & $curl -L --fail --progress-bar --proto $proto --proto-redir $proto -o $zip $asset.browser_download_url
    if ($LASTEXITCODE) { throw "The download failed (curl $LASTEXITCODE)." }
    if ((Get-FileHash -LiteralPath $zip -Algorithm SHA256).Hash -ne $sha) { throw 'The download is damaged (its checksum is wrong).' }
    Write-Host 'Unpacking ...'
    & "$env:SystemRoot\System32\tar.exe" -xf $zip -C $new
    if ($LASTEXITCODE) { throw 'The zip could not be unpacked.' }
    $from = Join-Path $new 'mods\Dark Cloud Co-op Graphics'
    $says = Join-Path $from 'VERSION.txt'
    if (-not (Test-Path -LiteralPath $says) -or -not (Test-Path -LiteralPath (Join-Path $from 'game\darkcloud.exe')) -or
        [IO.File]::ReadAllText($says) -notmatch "content-version $Content") {
        throw "The host plays their own build of $Version, not the one on the releases page. Ask the host for their zip."
    }

    # (the player's own: never replaced, whatever the zip holds)
    $items = @(Get-ChildItem -LiteralPath $from -Force | Where-Object { $_.Name -notin 'save', 'update' })
    $steam = Join-Path $mod 'game\steam_api64.dll'
    if ((Test-Path -LiteralPath $steam) -and -not (Test-Path -LiteralPath (Join-Path $from 'game\steam_api64.dll'))) { Copy-Item -LiteralPath $steam (Join-Path $from 'game') }
    New-Item -ItemType Directory -Path $old | Out-Null
    try {
        foreach ($item in $items) {
            $here = Join-Path $mod $item.Name
            if (Test-Path -LiteralPath $here) { Move-Whole $here (Join-Path $old $item.Name) }
            Move-Whole $item.FullName $here
        }
    } catch {
        $why = $_
        foreach ($item in Get-ChildItem -LiteralPath $old -Force) {
            $here = Join-Path $mod $item.Name
            if (Test-Path -LiteralPath $here) { Remove-Item -LiteralPath $here -Recurse -Force }
            Move-Whole $item.FullName $here
        }
        throw "The new files could not be put in place: $why"
    }
    $done = $true
    Write-Host "Version $Version is in. Starting the game ..."
} catch { $failed = "$($_.Exception.Message)" }
# (the old files go only once the new ones are all in, or when they are back in their place)
if ($done -or -not (Test-Path -LiteralPath $old) -or -not (Get-ChildItem -LiteralPath $old -Force)) {
    try { if (Test-Path -LiteralPath $work) { Remove-Item -LiteralPath $work -Recurse -Force } } catch { Write-Host "(the folder $work can be deleted)" }
}

if ($failed) { Write-Host "`nNot updated: $failed" }
if ($quiet) { exit [int][bool]$failed }
if ($failed) {
    Add-Type -AssemblyName System.Windows.Forms
    $answer = [System.Windows.Forms.MessageBox]::Show("$failed`n`nYour own version is as it was. Open the releases page now?", 'Dark Cloud Co-op: not updated', 'YesNo', 'Warning')
    if ($answer -eq 'Yes') { Start-Process $page; exit 1 }
}
Start-Process -FilePath (Join-Path $mod 'Play Dark Cloud Co-op.exe') -WorkingDirectory $mod
