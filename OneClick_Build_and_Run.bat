@echo off
setlocal
chcp 65001 > nul
pushd "%~dp0"
title NoAltTap 빌드

set "PY="
where py >nul 2>&1
if not errorlevel 1 set "PY=py"
if not defined PY (
    where python >nul 2>&1
    if not errorlevel 1 set "PY=python"
)
if not defined PY (
    for %%V in (Python313 Python312 Python311) do (
        if not defined PY if exist "%LOCALAPPDATA%\Programs\Python\%%V\python.exe" set "PY=%LOCALAPPDATA%\Programs\Python\%%V\python.exe"
    )
)
if not defined PY (
    echo [오류] Python 3.11~3.13 64비트가 필요합니다.
    echo https://www.python.org/downloads/windows/ 에서 설치한 뒤 다시 실행하세요.
    pause
    popd
    exit /b 1
)

echo NoAltTap 빌드를 시작합니다.
"%PY%" -m pip install -r requirements.txt
if errorlevel 1 goto :failed
"%PY%" -m pip install pyinstaller
if errorlevel 1 goto :failed

if exist build rmdir /s /q build
if exist dist rmdir /s /q dist
"%PY%" -m PyInstaller --noconfirm --clean --windowed --onefile --name NoAltTap NoAltTap.py
if errorlevel 1 goto :failed
if not exist "dist\NoAltTap.exe" goto :failed

echo.
echo 빌드 완료: %CD%\dist\NoAltTap.exe
copy /y "dist\NoAltTap.exe" "NoAltTap.exe" >nul
start "" "dist\NoAltTap.exe"
popd
exit /b 0

:failed
echo.
echo [오류] 빌드에 실패했습니다. 위 오류 내용을 확인하세요.
echo 기존 NoAltTap.exe는 실패한 빌드로 덮어쓰지 않았습니다.
pause
popd
exit /b 1
