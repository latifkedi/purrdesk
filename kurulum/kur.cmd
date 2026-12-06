@echo off
chcp 65001 >nul
setlocal
set "SCRIPT_DIR=%~dp0"

echo Windows SmartScreen uyarirsa: "Ek bilgi" -^> "Yine de calistir" secenegine tikla.
echo.
where pwsh >nul 2>nul
if %ERRORLEVEL%==0 (
    pwsh -NoProfile -ExecutionPolicy Bypass -File "%SCRIPT_DIR%kur.ps1" %*
) else (
    powershell -NoProfile -ExecutionPolicy Bypass -File "%SCRIPT_DIR%kur.ps1" %*
)

if %ERRORLEVEL% NEQ 0 (
    echo.
    echo Kurulum bir hata ile sonlandi (kod: %ERRORLEVEL%).
    pause
    exit /b %ERRORLEVEL%
)
echo.
pause
