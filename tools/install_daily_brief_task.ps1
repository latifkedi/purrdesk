<#
.SYNOPSIS
    Masa Günlük Bakış veri toplayıcı için Windows Görev Zamanlayıcı kurulum betiği.

.DESCRIPTION
    daily_brief.py betiğini her 30 dakikada bir arka planda (penceresiz) çalıştıracak
    zamanlanmış görevi kaydeder veya kaldırır.
    NOT: Bu betik kurulum amacıyla hazırlanmıştır; kullanıcı onayıyla elle çalıştırılır.

.PARAMETER Uninstall
    Belirtilirse mevcut zamanlanmış görevi kaldırır.

.PARAMETER IntervalMinutes
    Çalışma aralığı (varsayılan: 30 dakika).

.PARAMETER TaskName
    Görev Zamanlayıcı adı (varsayılan: Masa_DailyBrief).
#>

[CmdletBinding()]
param (
    [switch]$Uninstall,
    [int]$IntervalMinutes = 30,
    [string]$TaskName = "Masa_DailyBrief"
)

$ErrorActionPreference = "Stop"

if ($Uninstall) {
    Write-Host "[Purrdesk] '$TaskName' zamanlanmış görevi kaldırılıyor..." -ForegroundColor Yellow
    $existing = Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
    if ($existing) {
        Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false
        Write-Host "[Purrdesk] Görev başarıyla kaldırıldı." -ForegroundColor Green
    } else {
        Write-Host "[Purrdesk] Kaldırılacak görev bulunamadı." -ForegroundColor Gray
    }
    exit 0
}

# daily_brief.py yolu
$RepoRoot = Resolve-Path (Join-Path $PSScriptRoot "..")
$ScriptPath = Join-Path $PSScriptRoot "daily_brief.py"

if (-not (Test-Path $ScriptPath)) {
    Write-Error "daily_brief.py bulunamadı: $ScriptPath"
    exit 1
}

# Python yorumlayıcı tespiti (pythonw.exe penceresiz çalışır)
$PythonwCandidates = @(
    (Join-Path $RepoRoot ".venv\Scripts\pythonw.exe"),
    (Join-Path $RepoRoot ".venv\Scripts\python.exe"),
    (Get-Command pythonw.exe -ErrorAction SilentlyContinue | Select-Object -ExpandProperty Source),
    (Get-Command python.exe -ErrorAction SilentlyContinue | Select-Object -ExpandProperty Source)
)

$PythonExe = $null
foreach ($cand in $PythonwCandidates) {
    if ($cand -and (Test-Path $cand)) {
        $PythonExe = (Resolve-Path $cand).Path
        break
    }
}

if (-not $PythonExe) {
    Write-Error "Uygun Python yorumlayıcısı bulunamadı (.venv\Scripts\pythonw.exe veya sistem python)."
    exit 1
}

Write-Host "[Purrdesk] Görev yapılandırılıyor:" -ForegroundColor Cyan
Write-Host "  Görev Adı:   $TaskName"
Write-Host "  Aralık:      $IntervalMinutes dakika"
Write-Host "  Python:      $PythonExe"
Write-Host "  Betik:       $ScriptPath"

# Eylem: pythonw.exe ile betiği çalıştır, çalışma dizini repo kökü olsun
$Action = New-ScheduledTaskAction -Execute $PythonExe -Argument "`"$ScriptPath`"" -WorkingDirectory $RepoRoot.Path

# Tetikleyici: 30 dakikada bir, süresiz tekrar
$TimeSpan = New-TimeSpan -Minutes $IntervalMinutes
$Trigger = New-ScheduledTaskTrigger -Once -At (Get-Date) -RepetitionInterval $TimeSpan

# Ayarlar: Pilde çalışmaya izin ver, gecikmişse hemen çalıştır
$Settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable -MultipleInstances IgnoreNew

Register-ScheduledTask -TaskName $TaskName -Action $Action -Trigger $Trigger -Settings $Settings -Description "Purrdesk Günlük Bakış veri toplayıcı (30 dk periyot)" -Force | Out-Null

Write-Host "[Purrdesk] '$TaskName' görevi başarıyla kaydedildi." -ForegroundColor Green
