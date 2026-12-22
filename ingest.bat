@echo off
cd /d "%~dp0"
rem Atalho: abre o Edi Photo Curator ja na janela "Ingerir cartao".
rem Use run.bat uma vez antes (ele instala as dependencias).
if not exist .venv\Scripts\python.exe (
    echo Rode run.bat uma vez para instalar as dependencias.
    pause
    exit /b 1
)
.venv\Scripts\python.exe -m app.main --ingest
if errorlevel 1 pause
