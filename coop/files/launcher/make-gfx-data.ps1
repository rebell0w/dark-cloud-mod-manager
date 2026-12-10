# Graphics variant: builds <Chronicle>\port\run\data_gfx = the game data plus the HD Textures and Remastered Textures
# mods' data (later one wins), out of hard links, so it takes no extra space on the same drive and never writes the
# original data. The launcher plays data_gfx when it exists. Texture mods are looked for in <Chronicle>\..\mods.
$ErrorActionPreference = 'Stop'
$chronicle = [IO.Path]::GetFullPath((Join-Path $PSScriptRoot '..\..\..'))
$data = Join-Path $chronicle 'port\run\data'
$out = Join-Path $chronicle 'port\run\data_gfx'
# The texture mods, then this build's own data over them (its mods' files: Seasons' lettering, Companions' models).
$mods = @('HD Textures', 'Remastered Textures' | ForEach-Object { Join-Path $chronicle "..\mods\$_\data" }) + @(Join-Path $PSScriptRoot '..\data') | Where-Object { Test-Path -LiteralPath $_ }
if (-not (Test-Path -LiteralPath (Join-Path $data 'data.hd2'))) { throw "no game data in ${data}: run Play Dark Cloud Co-op.exe once first" }
if (-not $mods) { throw "no HD Textures or Remastered Textures mod in $(Join-Path $chronicle '..\mods')" }
Add-Type -Namespace W -Name K -MemberDefinition '[DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)] public static extern bool CreateHardLink(string to, string from, IntPtr sa);'
function Link([string]$From, [string]$To) {
    [IO.Directory]::CreateDirectory([IO.Path]::GetDirectoryName($To)) | Out-Null
    if ([IO.File]::Exists($To)) { [IO.File]::Delete($To) }   # a link: deleting it leaves the original as it is
    if (-not [W.K]::CreateHardLink($To, $From, [IntPtr]::Zero)) { [IO.File]::Copy($From, $To) }
}
if (Test-Path -LiteralPath $out) { Write-Host "Removing the old $out"; Remove-Item -LiteralPath $out -Recurse -Force }
Write-Host "Linking the game data into $out ..."
$n = 0
foreach ($f in [IO.Directory]::EnumerateFiles($data, '*', 'AllDirectories')) { Link $f ($out + $f.Substring($data.Length)); $n++ }
Write-Host "  $n files"
foreach ($m in $mods) {
    $m = [IO.Path]::GetFullPath($m); $k = 0
    foreach ($f in [IO.Directory]::EnumerateFiles($m, '*', 'AllDirectories')) { Link $f ($out + $f.Substring($m.Length)); $k++ }
    Write-Host "  $(Split-Path (Split-Path $m) -Leaf): $k files"
}
# The build it was made for: the launcher makes it again when that is not its own (an update).
$stamp = Join-Path $PSScriptRoot '..\VERSION.txt'
if (Test-Path -LiteralPath $stamp) { Copy-Item -LiteralPath $stamp (Join-Path $out 'coop-build.txt') }
Write-Host "Done. Play Dark Cloud Co-op.exe now uses $out"
