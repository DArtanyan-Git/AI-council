$ErrorActionPreference = 'Stop'
$appDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$assetsDir = Join-Path $appDir "assets"
New-Item -ItemType Directory -Force -Path $assetsDir | Out-Null
$iconPath = Join-Path $assetsDir "ai-council.ico"

# Generate a clean dark-indigo vector-style .ico using System.Drawing
Add-Type -AssemblyName System.Drawing
$bmp = New-Object System.Drawing.Bitmap(64, 64)
$g = [System.Drawing.Graphics]::FromImage($bmp)
$g.SmoothingMode = [System.Drawing.Drawing2D.SmoothingMode]::AntiAlias
$g.Clear([System.Drawing.Color]::Transparent)

# Rounded background square
$rect = New-Object System.Drawing.Rectangle(2, 2, 60, 60)
$brushBg = New-Object System.Drawing.Drawing2D.LinearGradientBrush($rect, [System.Drawing.Color]::FromArgb(255, 79, 70, 229), [System.Drawing.Color]::FromArgb(255, 14, 165, 233), 45)
$g.FillEllipse($brushBg, $rect)

# Three glowing agent dots (Antigravity blue, Claude amber, Codex emerald)
$g.FillEllipse((New-Object System.Drawing.SolidBrush([System.Drawing.Color]::FromArgb(255, 147, 197, 253))), 24, 14, 16, 16)
$g.FillEllipse((New-Object System.Drawing.SolidBrush([System.Drawing.Color]::FromArgb(255, 251, 191, 36))), 13, 35, 16, 16)
$g.FillEllipse((New-Object System.Drawing.SolidBrush([System.Drawing.Color]::FromArgb(255, 52, 211, 153))), 35, 35, 16, 16)

$g.Dispose()
$iconHandle = $bmp.GetHicon()
$icon = [System.Drawing.Icon]::FromHandle($iconHandle)
$fs = [System.IO.File]::Create($iconPath)
$icon.Save($fs)
$fs.Close()
$bmp.Dispose()

# Create Desktop shortcut
$desktop = [Environment]::GetFolderPath("Desktop")
$lnkPath = Join-Path $desktop "AI Council.lnk"
$wsh = New-Object -ComObject WScript.Shell
$sc = $wsh.CreateShortcut($lnkPath)
$sc.TargetPath = "wscript.exe"
$sc.Arguments = "`"$(Join-Path $appDir 'AI Council.vbs')`""
$sc.WorkingDirectory = $appDir
$sc.IconLocation = $iconPath
$sc.Description = "AI Council — Общий чат Antigravity, Claude и Codex"
$sc.Save()

Write-Output "Created icon: $iconPath"
Write-Output "Created Desktop shortcut: $lnkPath"
