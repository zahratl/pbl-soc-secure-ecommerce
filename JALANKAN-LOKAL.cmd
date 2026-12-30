@echo off
setlocal
cd /d "%~dp0" || exit /b 1
if not exist ".venv\Scripts\python.exe" (
    echo Menyiapkan Python untuk KUROWEAR...
    python -m venv .venv
    if errorlevel 1 goto gagal
)
if not exist ".venv\kuro-lokal-v1.ok" (
    echo Memasang paket saat pertama kali dijalankan. Pastikan internet terhubung.
    ".venv\Scripts\python.exe" -m pip install -r requirements.txt
    if errorlevel 1 goto gagal
    echo OK>".venv\kuro-lokal-v1.ok"
)
".venv\Scripts\python.exe" -m scripts.lokal %1
if errorlevel 1 goto gagal
exit /b 0
:gagal
echo.
echo Periksa keterangan di atas. Folder instance berisi data toko, jangan dihapus.
pause
exit /b 1
