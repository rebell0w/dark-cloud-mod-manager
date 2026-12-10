# Modded co-op: run by Play Dark Cloud Co-op.exe after the game crashed, for a player who said yes to crash reports.
# Makes save\crash-reports\dark-cloud-crash-<time>.zip: this copy's log (with the game's crash logger's lines), the other
# player's log, VERSION.txt and the exit code. IPv4 addresses and the Windows user name are taken out. Nothing is sent.
param([string]$Save, [string]$Mod, [long]$Code)
$ErrorActionPreference = 'Stop'
$when = Get-Date -Format 'yyyy-MM-dd_HH-mm-ss'
$dir = Join-Path $Save 'crash-reports'
$work = Join-Path $dir "dark-cloud-crash-$when"
New-Item -ItemType Directory -Force -Path $work | Out-Null

function Clean([string]$text) {
    $text = [regex]::Replace($text, '\b(?!0\.)(?:\d{1,3}\.){3}\d{1,3}\b', 'x.x.x.x') # (not the version, 0.3.1.x)
    if ($env:USERNAME) { $text = $text.Replace("\Users\$($env:USERNAME)\", '\Users\USER\') }
    return $text
}

foreach ($name in 'log.txt', 'partner-log.txt') {
    $f = Join-Path $Save $name
    if (Test-Path -LiteralPath $f) {
        $text = [IO.File]::ReadAllText($f)
        [IO.File]::WriteAllText((Join-Path $work $name), (Clean $text))
    }
}
$version = Join-Path $Mod 'VERSION.txt'
if (Test-Path -LiteralPath $version) { Copy-Item -LiteralPath $version (Join-Path $work 'VERSION.txt') }
$hex = '0x{0:X8}' -f $(if ($Code -lt 0) { $Code + 4294967296 } else { $Code }) # (the launcher passes the DWORD as is)
$lines = @("exit code $hex ($Code)", "time $when")
$log = Join-Path $work 'log.txt'
if (Test-Path -LiteralPath $log) { $lines += Select-String -LiteralPath $log -Pattern '^crashlog:' | ForEach-Object { $_.Line } }
Set-Content -LiteralPath (Join-Path $work 'crash.txt') -Value $lines -Encoding UTF8

$zip = "$work.zip"
Compress-Archive -Path (Join-Path $work '*') -DestinationPath $zip -Force
Remove-Item -LiteralPath $work -Recurse -Force

if ($env:DCO_CRASH_QUIET -eq '1') { Write-Output $zip; return }
Add-Type -AssemblyName System.Windows.Forms
$answer = [System.Windows.Forms.MessageBox]::Show(
    "Dark Cloud Co-op crashed (exit code $hex). A crash report is saved:`n`n$zip`n`nSend it to the mod's author (rebel) on Discord or GitHub to help fix it.`n`nOpen its folder now?",
    'Dark Cloud Co-op', 'YesNo', 'Warning')
if ($answer -eq 'Yes') { Start-Process explorer.exe "/select,`"$zip`"" }
