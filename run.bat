@echo off
cd /d "%~dp0"

set PYEXE=py -3.12
%PYEXE% --version >nul 2>&1 || set PYEXE=py -3.11
%PYEXE% --version >nul 2>&1 || (
    echo Python 3.11 ou 3.12 nao encontrado. Instale em python.org e marque "Add to PATH".
    pause
    exit /b 1
)

if not exist .venv\Scripts\python.exe (
    %PYEXE% -m venv .venv
)

rem So reinstala dependencias quando requirements.lock.txt mudou
fc /b requirements.lock.txt .venv\requirements.installed >nul 2>&1
if errorlevel 1 (
    .venv\Scripts\python.exe -m pip install --upgrade pip
    .venv\Scripts\python.exe -m pip install -r requirements.lock.txt
    if errorlevel 1 (
        echo Falha ao instalar dependencias.
        pause
        exit /b 1
    )
    copy /y requirements.lock.txt .venv\requirements.installed >nul
)

.venv\Scripts\python.exe -m app.main
if errorlevel 1 pause
