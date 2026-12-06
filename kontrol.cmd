@echo off
setlocal
cd /d "%~dp0"
set FAIL=0

rem Python arama sirasi: yerel .venv, MASA_PYTHON, ana calisma agacinin .venv'i
set PY=
if exist ".venv\Scripts\python.exe" set "PY=%CD%\.venv\Scripts\python.exe"
if not defined PY if defined MASA_PYTHON if exist "%MASA_PYTHON%" set "PY=%MASA_PYTHON%"
if not defined PY call :anadepo

rem ruff ve pyright henuz bagli degil; yalniz pytest kosar
echo [kontrol] daemon: pytest
if not exist "daemon\pyproject.toml" (
  echo [kontrol] daemon: henuz yok
) else if not defined PY (
  echo [kontrol] HATA: python bulunamadi ^(.venv, MASA_PYTHON, ana depo .venv^)
  set FAIL=1
) else (
  pushd daemon
  "%PY%" -m pytest -q
  if errorlevel 1 set FAIL=1
  popd
)

rem eslint, vitest, playwright henuz bagli degil; yalniz uretilen protokol dosyasi icin tsc
echo [kontrol] ui: tsc ^(protocol.gen.ts^)
if not exist "ui\package.json" (
  echo [kontrol] ui: henuz yok
) else if not exist "ui\node_modules\.bin\tsc.cmd" (
  echo [kontrol] HATA: ui\node_modules yok ^(ui klasorunde npm install^)
  set FAIL=1
) else (
  pushd ui
  call node_modules\.bin\tsc.cmd --noEmit --strict --target es2022 --module esnext --moduleResolution bundler src\lib\protocol.gen.ts src\lib\protocol.typecheck.ts
  if errorlevel 1 set FAIL=1
  popd
)

rem playwright e2e asagida (shell adimindan sonra)
echo [kontrol] ui: tsc, eslint, vitest
if not exist "ui\vite.config.ts" (
  echo [kontrol] ui: tsc, eslint, vitest: henuz yok
) else if not exist "ui\node_modules\.bin\vitest.cmd" (
  echo [kontrol] HATA: ui\node_modules yok ^(ui klasorunde npm install^)
  set FAIL=1
) else (
  pushd ui
  call node_modules\.bin\tsc.cmd --noEmit
  if errorlevel 1 set FAIL=1
  call node_modules\.bin\eslint.cmd .
  if errorlevel 1 set FAIL=1
  call node_modules\.bin\vitest.cmd run
  if errorlevel 1 set FAIL=1
  popd
)

rem shell: derleme ui\dist ister (gomulu arayuz); yoksa once ui uretilir
echo [kontrol] shell: cargo clippy
if not exist "shell\src-tauri\Cargo.toml" (
  echo [kontrol] shell: henuz yok
) else (
  if not exist "ui\dist\index.html" (
    pushd ui
    call npm run build
    if errorlevel 1 set FAIL=1
    popd
  )
  pushd shell\src-tauri
  cargo clippy --release -- -D warnings
  if errorlevel 1 set FAIL=1
  echo [kontrol] shell: cargo test
  cargo test
  if errorlevel 1 set FAIL=1
  popd
)

rem playwright e2e: ekran goruntuleri depodaki PNG'leri ezmesin diye gecici klasore yazilir
echo [kontrol] ui: playwright e2e
rem Paralel e2e: portlar playwright.config.ts'te kilitle secilir (varsayilan 5173/8780 doluysa bos port); ekran klasoru
rem calisma agacina ozeldir (MASA_SHOTS ile degistirilebilir). Ayrintili not: CLAUDE.md "Paralel e2e".
if not defined MASA_SHOTS for %%I in ("%CD%") do set "MASA_SHOTS=%TEMP%\masa-e2e-ekranlar-%%~nxI"
if not exist "ui\playwright.config.ts" (
  echo [kontrol] ui: e2e: henuz yok
) else if not exist "ui\node_modules\.bin\playwright.cmd" (
  echo [kontrol] HATA: ui\node_modules yok ^(ui klasorunde npm install^)
  set FAIL=1
) else (
  if not exist "%MASA_SHOTS%" mkdir "%MASA_SHOTS%"
  pushd ui
  call node_modules\.bin\playwright.cmd test
  if errorlevel 1 set FAIL=1
  popd
)

echo [kontrol] surum tutarliligi
if not exist "tools\surum.py" (
  echo [kontrol] surum: henuz yok
) else if not defined PY (
  echo [kontrol] HATA: python bulunamadi ^(.venv, MASA_PYTHON, ana depo .venv^)
  set FAIL=1
) else (
  "%PY%" tools\surum.py --check
  if errorlevel 1 set FAIL=1
)

echo [kontrol] protokol uretimi guncel mi
if not exist "tools\gen_protocol.py" (
  echo [kontrol] protokol uretimi: henuz yok
) else if not defined PY (
  echo [kontrol] HATA: python bulunamadi ^(.venv, MASA_PYTHON, ana depo .venv^)
  set FAIL=1
) else (
  "%PY%" tools\gen_protocol.py --check
  if errorlevel 1 (set FAIL=1) else echo [kontrol] protokol uretimi: guncel
)

if "%FAIL%"=="0" (echo [kontrol] YESIL) else (echo [kontrol] KIRMIZI)
exit /b %FAIL%

:anadepo
for /f "delims=" %%G in ('git rev-parse --git-common-dir 2^>nul') do set "GC=%%~fG"
if not defined GC exit /b 0
set "GC=%GC:/=\%"
if exist "%GC%\..\.venv\Scripts\python.exe" for %%P in ("%GC%\..\.venv\Scripts\python.exe") do set "PY=%%~fP"
exit /b 0
