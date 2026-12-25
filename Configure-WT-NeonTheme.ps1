# Configure dedicated Windows Terminal profile "Gemini Web Bridge"
# with Black-Blue-Purple-Pink Neon Pixel color scheme and upright rounded handwriting-style monospace font.
# Never modifies any existing user terminal profiles or defaults.

param(
    [switch]$InstallFont,
    [ValidateSet('LXGW', 'Maple', 'Auto')]
    [string]$FontChoice = 'LXGW',
    [string]$CustomFontFace = ''
)

$ErrorActionPreference = 'Stop'
$Root = $PSScriptRoot
$IcoPath = Join-Path $Root 'gemini-web-cli.ico'
$SoloLaunchScript = 'D:\LSM-Standalone\Launch-Solo-Desktop.ps1'
$BridgeLaunchScript = Join-Path $Root 'scripts\Launch-All.ps1'
$LaunchScript = if (Test-Path -LiteralPath $SoloLaunchScript) { $SoloLaunchScript } else { $BridgeLaunchScript }

$ProfileGuid = '{a9e4c812-7b3d-4f6a-9c5e-2d8f1a6b4c90}'
$ProfileName = 'Gemini Web Bridge'
$DarkSchemeName  = 'Gemini Neon Pixel'
$LightSchemeName = 'Gemini Riso Light'

$activeTheme = 'dark'
$bridgeCfgPath = Join-Path $Root 'config.json'
if (Test-Path -LiteralPath $bridgeCfgPath) {
    try {
        $bCfg = Get-Content -LiteralPath $bridgeCfgPath -Raw -Encoding UTF8 | ConvertFrom-Json
        if ($bCfg -and $bCfg.ui -and $bCfg.ui.theme -eq 'light') { $activeTheme = 'light' }
    } catch {}
}
$SchemeName = if ($activeTheme -eq 'light') { $LightSchemeName } else { $DarkSchemeName }

function Test-FontInstalled {
    param([string]$FamilyName)
    Add-Type -AssemblyName System.Drawing
    $col = New-Object System.Drawing.Text.InstalledFontCollection
    foreach ($fam in $col.Families) {
        if ($fam.Name -ieq $FamilyName) { return $true }
    }
    return $false
}

function Install-UserFontFile {
    param([string]$Url, [string]$FileName, [string]$RegName)
    $userFontDir = Join-Path $env:LOCALAPPDATA 'Microsoft\Windows\Fonts'
    New-Item -ItemType Directory -Force -Path $userFontDir | Out-Null
    $dst = Join-Path $userFontDir $FileName
    Write-Host "[Font] Downloading $FileName ..." -ForegroundColor Cyan
    [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
    Invoke-WebRequest -Uri $Url -OutFile $dst -UseBasicParsing -TimeoutSec 60
    $regPath = 'HKCU:\SOFTWARE\Microsoft\Windows NT\CurrentVersion\Fonts'
    if (-not (Test-Path $regPath)) {
        New-Item -Path $regPath -Force | Out-Null
    }
    Set-ItemProperty -Path $regPath -Name $RegName -Value $dst
    Write-Host "[Font] Installed per-user font: $RegName -> $dst" -ForegroundColor Green
}

if ($InstallFont) {
    # Install upright rounded handwriting-style monospace English font (Comic Mono),
    # paired with bold SimHei / Microsoft YaHei for crisp thick Chinese strokes.
    $urls = @(
        'https://cdn.jsdelivr.net/gh/dtinth/comic-mono-font@master/ComicMono.ttf',
        'https://raw.githubusercontent.com/dtinth/comic-mono-font/master/ComicMono.ttf'
    )
    $boldUrls = @(
        'https://cdn.jsdelivr.net/gh/dtinth/comic-mono-font@master/ComicMono-Bold.ttf',
        'https://raw.githubusercontent.com/dtinth/comic-mono-font/master/ComicMono-Bold.ttf'
    )
    foreach ($pair in @(
        @{ Urls = $urls;     File = 'ComicMono.ttf';      Reg = 'Comic Mono (TrueType)' },
        @{ Urls = $boldUrls; File = 'ComicMono-Bold.ttf'; Reg = 'Comic Mono Bold (TrueType)' }
    )) {
        foreach ($u in $pair.Urls) {
            try {
                Install-UserFontFile -Url $u -FileName $pair.File -RegName $pair.Reg
                break
            } catch {
                Write-Host ("[Font] Mirror failed (" + $u + "): " + $_.Exception.Message) -ForegroundColor Yellow
            }
        }
    }
}

# Pick installed upright rounded English monospace + thick Heiti Chinese fallback (never emit missing font names)
if ($CustomFontFace) {
    $fontFaceChain = $CustomFontFace
} elseif (Test-FontInstalled -FamilyName 'Comic Mono') {
    $fontFaceChain = 'Comic Mono, Cascadia Mono, SimHei, Microsoft YaHei'
} elseif (Test-FontInstalled -FamilyName 'Comic Shanns Mono') {
    $fontFaceChain = 'Comic Shanns Mono, Cascadia Mono, SimHei, Microsoft YaHei'
} else {
    $fontFaceChain = 'Cascadia Mono, SimHei, Microsoft YaHei'
}

$wtSettingsCandidates = @(
    (Join-Path $env:LOCALAPPDATA 'Packages\Microsoft.WindowsTerminal_8wekyb3d8bbwe\LocalState\settings.json'),
    (Join-Path $env:LOCALAPPDATA 'Packages\Microsoft.WindowsTerminalPreview_8wekyb3d8bbwe\LocalState\settings.json'),
    (Join-Path $env:LOCALAPPDATA 'Microsoft\Windows Terminal\settings.json')
)
$settingsPath = ''
foreach ($p in $wtSettingsCandidates) {
    if (Test-Path -LiteralPath $p) { $settingsPath = $p; break }
}
if (-not $settingsPath) {
    throw 'Windows Terminal settings.json not found.'
}

$raw = Get-Content -LiteralPath $settingsPath -Raw -Encoding UTF8
$cfg = $raw | ConvertFrom-Json

# 1. Upsert dedicated Dark & Light color schemes
$neonScheme = [ordered]@{
    name                = $DarkSchemeName
    background          = '#0B0D17'
    foreground          = '#EEF2FF'
    cursorColor         = '#F472B6'
    selectionBackground = '#4C1D95'
    black               = '#131629'
    red                 = '#FB7185'
    green               = '#34D399'
    yellow              = '#FBBF24'
    blue                = '#3B82F6'
    purple              = '#A855F7'
    cyan                = '#22D3EE'
    white               = '#E2E8F0'
    brightBlack         = '#6B7294'
    brightRed           = '#F43F5E'
    brightGreen         = '#4ADE80'
    brightYellow        = '#FDE047'
    brightBlue          = '#60A5FA'
    brightPurple        = '#C084FC'
    brightCyan          = '#67E8F9'
    brightWhite         = '#F8FAFC'
}

$lightScheme = [ordered]@{
    name                = $LightSchemeName
    background          = '#F6F4EE'
    foreground          = '#18181B'
    cursorColor         = '#FF2E88'
    selectionBackground = '#BFDBFE'
    black               = '#18181B'
    red                 = '#E11D48'
    green               = '#047857'
    yellow              = '#B45309'
    blue                = '#2563EB'
    purple              = '#7C3AED'
    cyan                = '#0369A1'
    white               = '#3F3F46'
    brightBlack         = '#64646E'
    brightRed           = '#BE123C'
    brightGreen         = '#059669'
    brightYellow        = '#A16207'
    brightBlue          = '#1D4ED8'
    brightPurple        = '#6D28D9'
    brightCyan          = '#0284C7'
    brightWhite         = '#18181B'
}

$newSchemes = New-Object System.Collections.ArrayList
if ($cfg.schemes) {
    foreach ($s in $cfg.schemes) {
        if ($s.name -ne $DarkSchemeName -and $s.name -ne $LightSchemeName) { [void]$newSchemes.Add($s) }
    }
}
[void]$newSchemes.Add([PSCustomObject]$neonScheme)
[void]$newSchemes.Add([PSCustomObject]$lightScheme)
$cfg.schemes = @($newSchemes)

# 2. Upsert dedicated Windows Terminal profile (never modifies any other profile!)
$neonProfile = [ordered]@{
    guid              = $ProfileGuid
    name              = $ProfileName
    hidden            = $false
    commandline       = "powershell.exe -NoProfile -ExecutionPolicy Bypass -File `"$LaunchScript`" -WithCompanion"
    startingDirectory = $Root
    icon              = $IcoPath
    colorScheme       = $SchemeName
    cursorShape       = 'filledBox'
    antialiasingMode  = 'cleartype'
    padding           = '10, 2, 10, 6'
    font              = [ordered]@{
        face       = $fontFaceChain
        size       = 11.5
        weight     = 'semi-bold'
        lineHeight = 1.14
    }
}

$newProfiles = New-Object System.Collections.ArrayList
$replaced = $false
foreach ($pr in $cfg.profiles.list) {
    if ($pr.guid -eq $ProfileGuid -or $pr.name -eq $ProfileName) {
        [void]$newProfiles.Add([PSCustomObject]$neonProfile)
        $replaced = $true
    } else {
        [void]$newProfiles.Add($pr)
    }
}
if (-not $replaced) {
    [void]$newProfiles.Add([PSCustomObject]$neonProfile)
}
$cfg.profiles.list = @($newProfiles)

$jsonOut = $cfg | ConvertTo-Json -Depth 12
$utf8NoBom = New-Object System.Text.UTF8Encoding($false)
[System.IO.File]::WriteAllText($settingsPath, $jsonOut + "`r`n", $utf8NoBom)

Write-Host "[WT] Updated dedicated profile '$ProfileName' with scheme '$SchemeName'" -ForegroundColor Magenta
Write-Host "[WT] Font face : $fontFaceChain (weight=medium, size=11.5, upright)" -ForegroundColor Cyan
Write-Host "[WT] Settings  : $settingsPath" -ForegroundColor DarkGray
