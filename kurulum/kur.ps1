<#
.SYNOPSIS
    Purrdesk kurulum sihirbazı (Windows 10/11, yönetici yetkisi gerektirmez).
#>
param(
    [switch]$YukleSadece
)

$ErrorActionPreference = "Stop"

try {
    [Console]::OutputEncoding = [System.Text.Encoding]::UTF8
    [Console]::InputEncoding = [System.Text.Encoding]::UTF8
} catch {
    # Başsız (headless) test ortamında konsol tanıtıcısı olmayabilir
}

function Write-Utf8NoBom {
    param(
        [Parameter(Mandatory)][string]$Path,
        [Parameter(Mandatory)][AllowEmptyString()][string]$Content
    )
    $dir = Split-Path -Parent $Path
    if ($dir -and -not (Test-Path $dir)) {
        New-Item -ItemType Directory -Path $dir -Force | Out-Null
    }
    [System.IO.File]::WriteAllText($Path, $Content, [System.Text.UTF8Encoding]::new($false))
}

function Read-EvetHayir {
    param(
        [Parameter(Mandatory)][string]$Soru,
        [bool]$VarsayilanEvet = $false
    )
    $ipucu = if ($VarsayilanEvet) { "[E/h]" } else { "[e/H]" }
    $yanit = Read-Host "$Soru $ipucu"
    if ([string]::IsNullOrWhiteSpace($yanit)) {
        return $VarsayilanEvet
    }
    return $yanit.Trim().ToLowerInvariant() -in @("e", "evet", "y", "yes")
}

function Read-Yol {
    param(
        [Parameter(Mandatory)][string]$Soru,
        [Parameter(Mandatory)][string]$Varsayilan
    )
    $yanit = Read-Host "$Soru`n  (Varsayilan: $Varsayilan)"
    if ([string]::IsNullOrWhiteSpace($yanit)) {
        return $Varsayilan
    }
    return $yanit.Trim().Trim('"')
}

function Select-KlasorDialog {
    param([string]$Aciklama = "Bir klasör seçin")
    try {
        Add-Type -AssemblyName System.Windows.Forms -ErrorAction Stop
        $dlg = New-Object System.Windows.Forms.FolderBrowserDialog
        $dlg.Description = $Aciklama
        $dlg.UseDescriptionForTitle = $true
        $dlg.ShowNewFolderButton = $true
        if ($dlg.ShowDialog() -eq [System.Windows.Forms.DialogResult]::OK) {
            return $dlg.SelectedPath
        }
    } catch {
        return $null
    }
    return $null
}

function Initialize-MasaVault {
    param(
        [Parameter(Mandatory)][string]$SablonDir,
        [Parameter(Mandatory)][string]$HedefVault,
        [Parameter(Mandatory)][string]$KodKlasoru,
        [string]$Tarih = (Get-Date -Format "yyyy-MM-dd"),
        [string]$Ad = "",
        [string]$Dil = "tr",
        [string]$HamVeriKlasoru = ""
    )
    if (-not (Test-Path $SablonDir)) {
        throw "Vault şablon klasörü bulunamadı: $SablonDir"
    }
    New-Item -ItemType Directory -Path $HedefVault -Force | Out-Null
    $kodNorm = ($KodKlasoru -replace "\\", "/").TrimEnd("/")
    $vaultNorm = ($HedefVault -replace "\\", "/").TrimEnd("/")
    $dilDeger = if ($Dil.Trim()) { $Dil.Trim().ToLowerInvariant() } else { "tr" }
    $adDeger = if ($Ad.Trim()) { $Ad.Trim() } elseif ($dilDeger -eq "en") { "User" } else { "Kullanıcı" }
    $hamNorm = if ($HamVeriKlasoru.Trim()) {
        ($HamVeriKlasoru.Trim() -replace "\\", "/").TrimEnd("/")
    } else {
        $ust = Split-Path -Parent $HedefVault
        if ($ust) { ((Join-Path $ust "ham-veri") -replace "\\", "/").TrimEnd("/") } else { "$vaultNorm/../ham-veri" }
    }
    $sablonKok = (Resolve-Path $SablonDir).Path
    $aktifKok = $sablonKok
    if ($dilDeger -eq "en") {
        $enKok = Join-Path $sablonKok "_en"
        if (Test-Path $enKok) {
            $aktifKok = (Resolve-Path $enKok).Path
        }
    }

    $dosyalar = Get-ChildItem -Path $aktifKok -Recurse -File
    foreach ($dosya in $dosyalar) {
        $goreli = $dosya.FullName.Substring($aktifKok.Length).TrimStart("\", "/")
        if ($aktifKok -eq $sablonKok -and ($goreli -like "_en\*" -or $goreli -like "_en/*")) {
            continue
        }
        $hedefDosya = Join-Path $HedefVault $goreli
        if (Test-Path $hedefDosya) {
            continue  # Var olan kullanıcı notuna dokunma
        }
        $icerik = [System.IO.File]::ReadAllText($dosya.FullName, [System.Text.Encoding]::UTF8)
        $icerik = $icerik.Replace("{{AD}}", $adDeger).Replace("{{DIL}}", $dilDeger).Replace("{{VAULT}}", $vaultNorm).Replace("{{KOD_KLASORU}}", $kodNorm).Replace("{{TARIH}}", $Tarih).Replace("{{RAW_DATA_DIR}}", $hamNorm).Replace("{{DUYARLILIK_PROFIL}}", "E3").Replace("{{DUYARLILIK_OZEL}}", "E4")
        Write-Utf8NoBom -Path $hedefDosya -Content $icerik
    }
}

function Write-MasaLocalToml {
    param(
        [Parameter(Mandatory)][string]$HedefKlasor,
        [Parameter(Mandatory)][string]$VaultKlasoru,
        [Parameter(Mandatory)][string]$KodKlasoru,
        [int]$Port = 0  # 0: kullanıcı başına otomatik port (daemon seçer, data/runtime/daemon.json'a yazar)
    )
    $vaultNorm = ($VaultKlasoru -replace "\\", "/").TrimEnd("/")
    $kodNorm = ($KodKlasoru -replace "\\", "/").TrimEnd("/")
    $daemonBolumu = ""
    if ($Port -gt 0) {
        $daemonBolumu = "`n[daemon]`nport = $Port`n"
    }
    $icerik = @"
# Masa yerel makine ayarları (kurulum sihirbazı tarafından üretildi).

[paths]
vault_root = "$vaultNorm"
code_root = "$kodNorm"
$daemonBolumu
[daily_brief]
ahbar_path = ""
"@
    Write-Utf8NoBom -Path (Join-Path $HedefKlasor "masa.local.toml") -Content $icerik
}

function Find-Python314 {
    $adaylar = @()
    if (Get-Command py -ErrorAction SilentlyContinue) {
        $adaylar += @{ Exe = "py"; Args = @("-3.14") }
    }
    if (Get-Command python -ErrorAction SilentlyContinue) {
        $adaylar += @{ Exe = "python"; Args = @() }
    }
    foreach ($aday in $adaylar) {
        try {
            $ver = & $aday.Exe @($aday.Args) -c "import sys; print(f'{sys.version_info.major}.{sys.version_info.minor}')" 2>$null
            if ($LASTEXITCODE -eq 0 -and $ver) {
                $parca = $ver.Trim().Split(".")
                if ([int]$parca[0] -gt 3 -or ([int]$parca[0] -eq 3 -and [int]$parca[1] -ge 14)) {
                    $yol = & $aday.Exe @($aday.Args) -c "import sys; print(sys.executable)" 2>$null
                    if ($LASTEXITCODE -eq 0 -and $yol) {
                        return $yol.Trim()
                    }
                }
            }
        } catch {
            continue
        }
    }
    return $null
}

function Find-Uv {
    $cmd = Get-Command uv -ErrorAction SilentlyContinue
    if ($cmd) { return $cmd.Source }
    $adaylar = @(
        (Join-Path $env:USERPROFILE ".local\bin\uv.exe"),
        (Join-Path $env:USERPROFILE ".cargo\bin\uv.exe")
    )
    foreach ($p in $adaylar) {
        if (Test-Path $p) { return $p }
    }
    return $null
}

function Install-VenvAndDeps {
    param([Parameter(Mandatory)][string]$HedefKlasor)

    $venvDir = Join-Path $HedefKlasor ".venv"
    $venvPython = Join-Path $venvDir "Scripts\python.exe"
    $daemonDir = Join-Path $HedefKlasor "daemon"

    if (Test-Path $venvPython) {
        Write-Host "Mevcut .venv bulundu, bağımlılıklar güncelleniyor..." -ForegroundColor Cyan
        & $venvPython -m pip install --quiet -e $daemonDir
        if ($LASTEXITCODE -ne 0) { throw "daemon bağımlılıkları kurulamadı." }
        return
    }

    $py314 = Find-Python314
    if ($py314) {
        Write-Host "Python 3.14+ bulundu: $py314" -ForegroundColor Green
        Write-Host "Sanal ortam (.venv) oluşturuluyor..." -ForegroundColor Cyan
        & $py314 -m venv $venvDir
        if ($LASTEXITCODE -ne 0) { throw ".venv oluşturulamadı." }
        & $venvPython -m pip install --quiet --upgrade pip
        & $venvPython -m pip install --quiet -e $daemonDir
        if ($LASTEXITCODE -ne 0) { throw "daemon bağımlılıkları kurulamadı." }
        return
    }

    Write-Host ""
    Write-Host "Sistemde Python 3.14 bulunamadı." -ForegroundColor Yellow
    $onay = Read-EvetHayir -Soru "Resmî 'uv' aracı kullanıcı klasörüne indirilip Python 3.14 + .venv kurulsun mu?" -VarsayilanEvet $true
    if (-not $onay) {
        throw "Python 3.14 olmadan Purrdesk daemon'u çalışamaz. Python 3.14 kurup kurulumu yeniden başlatın."
    }

    $uvExe = Find-Uv
    if (-not $uvExe) {
        Write-Host "uv indiriliyor (astral.sh/uv/install.ps1)..." -ForegroundColor Cyan
        powershell -NoProfile -ExecutionPolicy Bypass -Command "irm https://astral.sh/uv/install.ps1 | iex"
        $uvExe = Find-Uv
        if (-not $uvExe) {
            throw "uv kuruldu ancak çalıştırılabilir dosya bulunamadı. Yeni bir terminal açıp tekrar deneyin."
        }
    }

    Write-Host "uv ile Python 3.14 indiriliyor ve .venv hazırlanıyor..." -ForegroundColor Cyan
    & $uvExe python install 3.14
    if ($LASTEXITCODE -ne 0) { throw "uv ile Python 3.14 kurulamadı." }
    & $uvExe venv $venvDir --python 3.14
    if ($LASTEXITCODE -ne 0) { throw "uv ile .venv oluşturulamadı." }
    & $uvExe pip install --python $venvPython -e $daemonDir
    if ($LASTEXITCODE -ne 0) { throw "uv ile daemon bağımlılıkları kurulamadı." }
}

function Copy-MasaFiles {
    param(
        [Parameter(Mandatory)][string]$KaynakKok,
        [Parameter(Mandatory)][string]$HedefKlasor
    )
    $kaynakNorm = (Resolve-Path $KaynakKok).Path.TrimEnd("\", "/")
    New-Item -ItemType Directory -Path $HedefKlasor -Force | Out-Null
    $hedefNorm = (Resolve-Path $HedefKlasor).Path.TrimEnd("\", "/")
    if ($kaynakNorm.Equals($hedefNorm, [System.StringComparison]::OrdinalIgnoreCase)) {
        return
    }

    $ogeler = @("masa.exe", "masa.toml", "BENIOKU.txt", "daemon", "migrations", "protocol", "tools", "kurulum")
    foreach ($oge in $ogeler) {
        $src = Join-Path $kaynakNorm $oge
        if (-not (Test-Path $src)) { continue }
        $dst = Join-Path $hedefNorm $oge
        if ((Get-Item $src) -is [System.IO.DirectoryInfo]) {
            Copy-Item -Path $src -Destination $dst -Recurse -Force
        } else {
            Copy-Item -Path $src -Destination $dst -Force
        }
    }
    $kaldirSrc = Join-Path $kaynakNorm "kurulum\kaldir.cmd"
    if (Test-Path $kaldirSrc) {
        Copy-Item -Path $kaldirSrc -Destination (Join-Path $hedefNorm "kaldir.cmd") -Force
    }
}

function New-MasaShortcuts {
    param([Parameter(Mandatory)][string]$HedefKlasor)
    $exeYol = Join-Path $HedefKlasor "masa.exe"
    if (-not (Test-Path $exeYol)) { return }

    $shell = New-Object -ComObject WScript.Shell
    $hedefler = @(
        (Join-Path ([Environment]::GetFolderPath("Desktop")) "Purrdesk.lnk"),
        (Join-Path ([Environment]::GetFolderPath("Programs")) "Purrdesk.lnk")
    )
    foreach ($lnkYol in $hedefler) {
        $lnkDir = Split-Path -Parent $lnkYol
        if (-not (Test-Path $lnkDir)) {
            New-Item -ItemType Directory -Path $lnkDir -Force | Out-Null
        }
        $lnk = $shell.CreateShortcut($lnkYol)
        $lnk.TargetPath = $exeYol
        $lnk.WorkingDirectory = $HedefKlasor
        $lnk.Description = "Purrdesk - Yerel Ajan ve Proje Komuta Masası"
        $lnk.Save()
    }
}

function Start-MasaKurulum {
    $scriptDir = $PSScriptRoot
    $paketKok = Split-Path -Parent $scriptDir

    Write-Host "=================================================" -ForegroundColor Cyan
    Write-Host "  Purrdesk Kurulum Sihirbazı" -ForegroundColor Cyan
    Write-Host "=================================================" -ForegroundColor Cyan
    Write-Host "  Windows SmartScreen uyarırsa: 'Ek bilgi' -> 'Yine de çalıştır'." -ForegroundColor Yellow
    Write-Host ""

    # 1. Kurulum klasörü
    # 0.4.2 öncesi zip kurulumu (%USERPROFILE%\Masa) varsa onu benimse (veri ve ayar yerinde kalır); yoksa yeni ad.
    $eskiKurulum = Join-Path $env:USERPROFILE "Masa"
    if (Test-Path (Join-Path $eskiKurulum "masa.toml")) { $varsayilanKurulum = $eskiKurulum }
    else { $varsayilanKurulum = Join-Path $env:USERPROFILE "Purrdesk" }
    while ($true) {
        $hedefKlasor = Read-Yol -Soru "1) Purrdesk hangi klasöre kurulsun?" -Varsayilan $varsayilanKurulum
        if ($env:LOCALAPPDATA -and $hedefKlasor.StartsWith($env:LOCALAPPDATA, [System.StringComparison]::OrdinalIgnoreCase)) {
            Write-Host "Uyarı: %LOCALAPPDATA% altında MSIX sanallaştırma sorunu yaşanabilir. Lütfen %USERPROFILE%\Purrdesk gibi bir klasör seçin." -ForegroundColor Yellow
            continue
        }
        break
    }

    Write-Host "Dosyalar kopyalanıyor: $hedefKlasor" -ForegroundColor Cyan
    Copy-MasaFiles -KaynakKok $paketKok -HedefKlasor $hedefKlasor

    # 2. Python 3.14 + .venv + bağımlılıklar
    Write-Host ""
    Write-Host "2) Python 3.14 ve daemon bağımlılıkları hazırlanıyor..." -ForegroundColor Cyan
    Install-VenvAndDeps -HedefKlasor $hedefKlasor

    # 3. Kod klasörü
    Write-Host ""
    $varsayilanKod = Join-Path $env:USERPROFILE "Documents\code"
    $kodKlasoru = Read-Yol -Soru "3) Projelerinin bulunduğu kod klasörü neresi?" -Varsayilan $varsayilanKod
    if (-not (Test-Path $kodKlasoru)) {
        if (Read-EvetHayir -Soru "Klasör yok ($kodKlasoru). Oluşturulsun mu?" -VarsayilanEvet $true) {
            New-Item -ItemType Directory -Path $kodKlasoru -Force | Out-Null
        }
    }

    # 4. Vault sorusu
    Write-Host ""
    $vaultKlasoru = $null
    if (Read-EvetHayir -Soru "4) Halihazırda kullandığın bir Obsidian / markdown vault'un var mı?" -VarsayilanEvet $false) {
        $secim = $null
        if (Read-EvetHayir -Soru "   Klasör seçme penceresi açılsın mı?" -VarsayilanEvet $true) {
            $secim = Select-KlasorDialog -Aciklama "Obsidian / markdown vault klasörünü seç"
        }
        if ($secim) {
            $vaultKlasoru = $secim
        } else {
            $vaultKlasoru = Read-Yol -Soru "   Vault klasör yolunu yaz" -Varsayilan (Join-Path $env:USERPROFILE "Documents\Vault")
        }
        if (-not (Test-Path $vaultKlasoru)) {
            throw "Belirtilen vault klasörü bulunamadı: $vaultKlasoru"
        }
        $projelerDir = Join-Path $vaultKlasoru "projeler"
        if (-not (Test-Path $projelerDir)) {
            Write-Host "   Bilgi: Vault içinde 'projeler' klasörü yok." -ForegroundColor Yellow
            if (Read-EvetHayir -Soru "   Purrdesk'in okuyabilmesi için 'projeler' klasörü oluşturulsun mu?" -VarsayilanEvet $true) {
                New-Item -ItemType Directory -Path $projelerDir -Force | Out-Null
            }
        }
    } else {
        $varsayilanVault = Join-Path $env:USERPROFILE "Documents\MasaVault"
        if (Read-EvetHayir -Soru "   Senin için boş bir başlangıç vault'u oluşturayım mı?" -VarsayilanEvet $true) {
            $vaultKlasoru = Read-Yol -Soru "   Yeni vault nerede oluşturulsun?" -Varsayilan $varsayilanVault
            $sablonDir = Join-Path $hedefKlasor "kurulum\vault-sablon"
            Initialize-MasaVault -SablonDir $sablonDir -HedefVault $vaultKlasoru -KodKlasoru $kodKlasoru
            Write-Host "   Başlangıç vault'u oluşturuldu: $vaultKlasoru" -ForegroundColor Green
        } else {
            $vaultKlasoru = $varsayilanVault
        }
    }

    # 5. masa.local.toml üret
    Write-MasaLocalToml -HedefKlasor $hedefKlasor -VaultKlasoru $vaultKlasoru -KodKlasoru $kodKlasoru
    Write-Host "Yapılandırma kaydedildi: $(Join-Path $hedefKlasor 'masa.local.toml')" -ForegroundColor Green

    # 6. Claude Code hook köprüsü (isteğe bağlı, varsayılan hayır)
    Write-Host ""
    $claudeVar = (Get-Command claude -ErrorAction SilentlyContinue) -or (Test-Path (Join-Path $env:USERPROFILE ".claude"))
    if ($claudeVar) {
        Write-Host "5) Claude Code algılandı." -ForegroundColor Cyan
        $hookOnay = Read-EvetHayir -Soru "   Purrdesk'in aktif ajan durumunu gösterebilmesi için Claude Code hook köprüsü (~/.claude/settings.json) kurulsun mu? (Mevcut ayarların yedeği alınır)" -VarsayilanEvet $false
        if ($hookOnay) {
            $venvPy = Join-Path $hedefKlasor ".venv\Scripts\python.exe"
            $hookPy = Join-Path $hedefKlasor "tools\masa_hook.py"
            if (Test-Path $hookPy) {
                & $venvPy $hookPy --install
                if ($LASTEXITCODE -eq 0) {
                    Write-Host "   Claude Code hook köprüsü kuruldu." -ForegroundColor Green
                } else {
                    Write-Host "   Uyarı: Hook kurulumu tamamlanamadı, Purrdesk yine de çalışır." -ForegroundColor Yellow
                }
            }
        }
    }

    # 7. Kısayollar
    Write-Host ""
    Write-Host "6) Masaüstü ve Başlat Menüsü kısayolları oluşturuluyor..." -ForegroundColor Cyan
    New-MasaShortcuts -HedefKlasor $hedefKlasor

    Write-Host ""
    Write-Host "=================================================" -ForegroundColor Green
    Write-Host "  Kurulum tamamlandı!" -ForegroundColor Green
    Write-Host "  Konum: $hedefKlasor" -ForegroundColor Green
    Write-Host "  Başlatmak için Masaüstü'ndeki 'Purrdesk' kısayolunu aç." -ForegroundColor Green
    Write-Host "  Kaldırmak için: $(Join-Path $hedefKlasor 'kaldir.cmd')" -ForegroundColor Green
    Write-Host "=================================================" -ForegroundColor Green
}

if (-not $YukleSadece -and $MyInvocation.InvocationName -ne ".") {
    Start-MasaKurulum
}
