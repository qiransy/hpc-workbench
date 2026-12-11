param([string]$Python = 'python', [string]$DistPath = 'dist')
$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $PSScriptRoot
& $Python -c "import struct, sys; sys.exit(0 if struct.calcsize('P') == 8 and sys.platform == 'win32' else 1)"
if ($LASTEXITCODE) { throw 'Use 64-bit Windows Python' }

$icon = Join-Path $PSScriptRoot "assets/Flow-Route.ico"
if (!(Test-Path -LiteralPath $icon -PathType Leaf)) { throw "Missing executable icon" }
$buildPath = Join-Path $PSScriptRoot 'build/hpc-desktop'
$fixed = @('index.html', 'app.js', 'styles.css', 'locales/zh-CN.json', 'locales/en.json')
$arguments = @()
foreach ($asset in $fixed) {
    $source = Join-Path $PSScriptRoot "desktop_ui/$asset"
    if (!(Test-Path -LiteralPath $source -PathType Leaf)) {
        throw "Missing asset $asset"
    }
    $target = if ($asset.StartsWith('locales/')) { 'desktop_ui/locales' } else { 'desktop_ui' }
    $arguments += @('--add-data', "$source;$target")
}
$sourceBundle = Join-Path $buildPath 'package-source'
New-Item -ItemType Directory -Path $sourceBundle -Force | Out-Null
foreach ($module in @('hpc_desktop.py','hpc_core.py','hpc_trial_integration.py')) {
    $text = [IO.File]::ReadAllText((Join-Path $PSScriptRoot $module))
    [IO.File]::WriteAllText((Join-Path $sourceBundle $module),$text,[Text.UTF8Encoding]::new($false))
}
& $Python -m PyInstaller --noconfirm --onefile --windowed --icon $icon --name HPCWorkbench --paths "$PSScriptRoot" --distpath $DistPath --workpath $buildPath --specpath $buildPath --add-data "$PSScriptRoot/hpc_trial_locale_zh-CN.json;." @arguments (Join-Path $sourceBundle "hpc_desktop.py")
if ($LASTEXITCODE) { throw 'PyInstaller failed' }
$verify = @'
from pathlib import Path
from struct import unpack_from
import pefile
from PyInstaller.archive.readers import CArchiveReader

import sys
exe = Path(sys.argv[1])
files = {"index.html", "app.js", "styles.css", "locales/zh-CN.json", "locales/en.json"}
expected = {"desktop_ui/" + name for name in files}
archive = CArchiveReader(str(exe))
entries = {name.replace("\\", "/"): name for name in archive.toc}
actual = {name for name in entries if name.startswith("desktop_ui/")}
if actual != expected:
    raise SystemExit(f"Unexpected desktop archive manifest: {sorted(actual ^ expected)}")
for name in sorted(expected):
    if archive.extract(entries[name]) != Path(name).read_bytes():
        raise SystemExit(f"Desktop source changed during packaging: {name}")
    print(f"Byte match: {name}")

ico = Path("assets/Flow-Route.ico").read_bytes()
reserved, kind, count = unpack_from("<HHH", ico)
assert (reserved, kind) == (0, 1) and count
with pefile.PE(str(exe)) as pe:
    assert pe.FILE_HEADER.Machine == 0x8664
    resources = {entry.id: entry.directory.entries for entry in pe.DIRECTORY_ENTRY_RESOURCE.entries}
    groups = resources[14]
    assert len(groups) == 1 and len(groups[0].directory.entries) == 1
    def contents(entry):
        data = entry.directory.entries[0].data.struct
        return pe.get_data(data.OffsetToData, data.Size)
    group = contents(groups[0])
    assert unpack_from("<HHH", group) == (reserved, kind, count)
    icons = {entry.id: contents(entry) for entry in resources[3]}
    assert len(icons) == count
    for index in range(count):
        ico_entry = 6 + 16 * index
        group_entry = 6 + 14 * index
        assert ico[ico_entry:ico_entry + 12] == group[group_entry:group_entry + 12]
        size, offset = unpack_from("<II", ico, ico_entry + 8)
        icon_id, = unpack_from("<H", group, group_entry + 12)
        assert icons[icon_id] == ico[offset:offset + size]
    print(f"PE icon byte match: {count} image(s)")

'@
$exe = Join-Path $DistPath "HPCWorkbench.exe"
$verify | & $Python -B - $exe
if ($LASTEXITCODE) { throw 'Desktop archive verification failed' }
Get-Item -LiteralPath $exe | Select-Object FullName,Length | Format-List
Get-FileHash -LiteralPath $exe -Algorithm SHA256 | Format-List Algorithm,Hash
