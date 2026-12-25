# Generate crisp pixel-art retro pocket console Windows .ico (256, 64, 48, 32, 16)
# and create/refresh the Desktop shortcut launching Gemini Web Bridge CLI inside Windows Terminal.

param(
    [switch]$WithCompanion,
    [switch]$NoCompanion,
    [switch]$ReadOnlyOnly
)

$ErrorActionPreference = 'Stop'
$Root = $PSScriptRoot
$IcoPath = Join-Path $Root 'gemini-web-cli.ico'
$SoloLaunchScript = 'D:\LSM-Standalone\Launch-Solo-Desktop.ps1'
$BridgeLaunchScript = Join-Path $Root 'scripts\Launch-All.ps1'
$LaunchScript = if ((-not $ReadOnlyOnly) -and (Test-Path -LiteralPath $SoloLaunchScript)) { $SoloLaunchScript } else { $BridgeLaunchScript }

Add-Type -AssemblyName System.Drawing

# 1. Render crisp 12x12 retro GameBoy pocket console pixel art (matches CLI & Companion UI mascot)
#    with 1px dark outline so it looks super sharp on both light and dark desktop wallpapers.
$grid = @(
    '..OOOOOOOO..',
    '.OLLLLLLLLOO',
    'OLDDDDDDDDVO',
    'OLDPBCCBBDVO',
    'OLDBBWWBBDVO',
    'OLDDDDDDDDVO',
    'OLVKVVVVVMVO',
    'OLKKKVVVMVVO',
    'OOVKVVVVVVO.',
    '..OOOOOOOO..',
    '............',
    '............'
)

$colorMap = @{
    'O' = [System.Drawing.Color]::FromArgb(255, 16, 14, 28)    # crisp dark outline
    'L' = [System.Drawing.Color]::FromArgb(255, 155, 140, 224) # top/left bevel highlight
    'V' = [System.Drawing.Color]::FromArgb(255, 98, 79, 154)   # retro lavender-purple shell
    'D' = [System.Drawing.Color]::FromArgb(255, 36, 29, 66)    # screen bezel
    'B' = [System.Drawing.Color]::FromArgb(255, 12, 25, 56)    # backlit blue LCD
    'C' = [System.Drawing.Color]::FromArgb(255, 34, 211, 238)  # glowing cyan pixel sprite
    'W' = [System.Drawing.Color]::FromArgb(255, 248, 250, 252) # bright pixel core
    'P' = [System.Drawing.Color]::FromArgb(255, 244, 114, 182) # pink power LED
    'M' = [System.Drawing.Color]::FromArgb(255, 244, 114, 182) # neon pink A/B buttons
    'K' = [System.Drawing.Color]::FromArgb(255, 12, 14, 24)    # classic D-pad cross
}

# Center the 12x10 sprite vertically on a 12x12 pixel canvas
$master = New-Object System.Drawing.Bitmap(12, 12, [System.Drawing.Imaging.PixelFormat]::Format32bppArgb)
try {
    for ($y = 0; $y -lt 12; $y++) {
        for ($x = 0; $x -lt 12; $x++) {
            $master.SetPixel($x, $y, [System.Drawing.Color]::Transparent)
        }
    }
    for ($row = 0; $row -lt 10; $row++) {
        $line = $grid[$row]
        for ($col = 0; $col -lt 12; $col++) {
            $ch = [string]$line[$col]
            if ($colorMap.ContainsKey($ch)) {
                $master.SetPixel($col, $row + 1, $colorMap[$ch])
            }
        }
    }

    $sizes = @(256, 64, 48, 32, 16)
    $entries = New-Object System.Collections.ArrayList

    foreach ($sz in $sizes) {
        $bmp = New-Object System.Drawing.Bitmap($sz, $sz, [System.Drawing.Imaging.PixelFormat]::Format32bppArgb)
        $g = [System.Drawing.Graphics]::FromImage($bmp)
        $ms = New-Object System.IO.MemoryStream
        try {
            $g.SmoothingMode = [System.Drawing.Drawing2D.SmoothingMode]::None
            $g.InterpolationMode = [System.Drawing.Drawing2D.InterpolationMode]::NearestNeighbor
            $g.PixelOffsetMode = [System.Drawing.Drawing2D.PixelOffsetMode]::Half
            $g.Clear([System.Drawing.Color]::Transparent)

            # Fit crisp integer pixel grid centered in icon canvas
            $scale = [math]::Max(1, [int][math]::Floor($sz / 12.0))
            $drawSz = $scale * 12
            $pad = [int][math]::Floor(($sz - $drawSz) / 2.0)
            $g.DrawImage($master, $pad, $pad, $drawSz, $drawSz)
            $bmp.Save($ms, [System.Drawing.Imaging.ImageFormat]::Png)

            [void]$entries.Add([PSCustomObject]@{
                Size  = $sz
                Bytes = $ms.ToArray()
            })
        } finally {
            $ms.Dispose()
            $g.Dispose()
            $bmp.Dispose()
        }
    }
} finally {
    $master.Dispose()
}

$icoStream = New-Object System.IO.MemoryStream
$bw = New-Object System.IO.BinaryWriter($icoStream)
try {
    $bw.Write([uint16]0)
    $bw.Write([uint16]1)
    $bw.Write([uint16]$entries.Count)

    $offset = 6 + (16 * $entries.Count)
    foreach ($e in $entries) {
        $dim = if ($e.Size -ge 256) { [byte]0 } else { [byte]$e.Size }
        $bw.Write($dim)
        $bw.Write($dim)
        $bw.Write([byte]0)
        $bw.Write([byte]0)
        $bw.Write([uint16]1)
        $bw.Write([uint16]32)
        $bw.Write([uint32]$e.Bytes.Length)
        $bw.Write([uint32]$offset)
        $offset += $e.Bytes.Length
    }
    foreach ($e in $entries) {
        $bw.Write([byte[]]$e.Bytes)
    }
    $bw.Flush()
    [System.IO.File]::WriteAllBytes($IcoPath, $icoStream.ToArray())
} finally {
    $bw.Dispose()
    $icoStream.Dispose()
}
Write-Host "[Icon] Generated crisp pixel pocket console icon: $IcoPath" -ForegroundColor Green

# 2. Locate Windows Terminal (wt.exe), falling back to powershell.exe if absent
$wtCmd = Get-Command wt.exe -ErrorAction SilentlyContinue
$wtPath = if ($wtCmd) { $wtCmd.Source } else { Join-Path $env:LOCALAPPDATA 'Microsoft\WindowsApps\wt.exe' }
$useWt = ([bool]$wtCmd) -or ($wtPath -and (Test-Path -LiteralPath $wtPath))

$openCompanion = -not $NoCompanion
$extraLaunchArgs = if ($openCompanion) { ' -WithCompanion' } else { '' }
$desktopDir = [Environment]::GetFolderPath('Desktop')
$lnkPath = Join-Path $desktopDir 'Gemini-Web-CLI.lnk'

$ws = New-Object -ComObject WScript.Shell
$lnk = $ws.CreateShortcut($lnkPath)
if ($useWt) {
    $lnk.TargetPath = $wtPath
    $lnk.Arguments = "-p `"Gemini Web Bridge`" -d `"$Root`" --title `"Gemini Web Bridge CLI`" -- powershell.exe -NoProfile -ExecutionPolicy Bypass -File `"$LaunchScript`"$extraLaunchArgs"
    Write-Host "[Shortcut] Terminal: Windows Terminal ($wtPath) [Profile: Gemini Web Bridge]" -ForegroundColor Cyan
} else {
    $lnk.TargetPath = 'powershell.exe'
    $lnk.Arguments = "-NoProfile -ExecutionPolicy Bypass -File `"$LaunchScript`"$extraLaunchArgs"
    Write-Host '[Shortcut] Warning: wt.exe (Windows Terminal) not found; falling back to powershell.exe.' -ForegroundColor Yellow
}
$lnk.WorkingDirectory = $Root
$lnk.IconLocation = "$IcoPath,0"
$lnk.Description = if ($LaunchScript -eq $SoloLaunchScript) { 'Launch Gemini Web Bridge CLI (Solo + LSM Tunnel in Windows Terminal)' } else { 'Launch Gemini Web Bridge CLI in Windows Terminal' }
$lnk.Save()

# Notify Windows Explorer shell to refresh desktop icon thumbnail immediately
try {
    Add-Type -Namespace Win32Shell -Name Notify -MemberDefinition @'
        [System.Runtime.InteropServices.DllImport("shell32.dll")]
        public static extern void SHChangeNotify(int wEventId, uint uFlags, System.IntPtr dwItem1, System.IntPtr dwItem2);
'@ -ErrorAction SilentlyContinue
    [Win32Shell.Notify]::SHChangeNotify(0x08000000, 0x0000, [IntPtr]::Zero, [IntPtr]::Zero)
} catch {}

Write-Host "[Shortcut] Updated Desktop shortcut: $lnkPath -> $LaunchScript" -ForegroundColor Green
