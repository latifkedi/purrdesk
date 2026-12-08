@echo off
chcp 65001 >nul
rem Gelistirici/zip-kurulum yedegi: asil mantik tools\kaldir.py icindedir (exe kurulumunda NSIS onu cagirir).
setlocal EnableDelayedExpansion
set "MASA_DIR=%~dp0"
if "%MASA_DIR:~-1%"=="\" set "MASA_DIR=%MASA_DIR:~0,-1%"
if /i "%MASA_DIR:~-8%"=="\kurulum" set "MASA_DIR=%MASA_DIR:~0,-8%"
if exist "%MASA_DIR%\.git" (
    echo HATA: !MASA_DIR! bir gelistirme deposu; kaldirma reddedildi.
    pause
    exit /b 2
)
if not exist "%MASA_DIR%\masa.toml" (
    echo HATA: !MASA_DIR! bir Purrdesk kurulumu gibi gorunmuyor ^(masa.toml yok^); kaldirma reddedildi.
    pause
    exit /b 2
)
set "PY=%MASA_DIR%\.venv\Scripts\python.exe"
if not exist "%PY%" (
    echo HATA: %PY% yok; kaldir.py calistirilamadi.
    pause
    exit /b 1
)
rem Eski zip kurulumlari isaret dosyasi tasimaz: yalniz tam bir zip kurulumu gibi gorunuyorsa yazilir, aksi halde reddedilir.
if not exist "%MASA_DIR%\.masa-kurulum" (
    if exist "%MASA_DIR%\masa.exe" if exist "%MASA_DIR%\tools\masa_hook.py" (
        echo zip-kurulum> "%MASA_DIR%\.masa-kurulum"
    )
)
if not exist "%MASA_DIR%\.masa-kurulum" (
    echo HATA: !MASA_DIR! tam bir Purrdesk kurulumu degil ^(masa.exe / tools\masa_hook.py yok, isaret dosyasi yok^); kaldirma reddedildi.
    pause
    exit /b 2
)
cd /d "%TEMP%" 2>nul
echo Hedef klasor: %MASA_DIR%  ^(vault ve kod klasorlerine dokunulmaz^)
set /p "ONAY=Purrdesk kaldirilsin mi? [e/H]: "
if /i not "!ONAY!"=="e" exit /b 0
set "VERI="
set /p "DATA_ONAY=Veritabani ve gunlukler ^(data^) de silinsin mi? [e/H]: "
if /i "!DATA_ONAY!"=="e" set "VERI=--veri-sil"
"%PY%" "%MASA_DIR%\tools\kaldir.py" --hedef "%MASA_DIR%" %VERI%
set "KOD=%ERRORLEVEL%"
pause
exit /b %KOD%
