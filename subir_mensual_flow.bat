@echo off
cd /d "%~dp0"
echo ====================================================================
echo   SUBIDA MENSUAL DE VIDEOS FLOW 5s (1/dia aparte de Azure)
echo   Horarios propios: MythosBite 18:30 | CosmoBite 19:00 | CryptoBite 19:30
echo ====================================================================
python flow_daily_factory.py status
echo.
set /p MES="Ingresa el mes a subir (ej. 2026-11, Enter = mes actual): "
if "%MES%"=="" (
    python flow_daily_factory.py upload-month --dry-run
    echo.
    set /p CONF="Confirmar subida real a YouTube? (S/N): "
    if /I "%CONF%"=="S" python flow_daily_factory.py upload-month
) else (
    python flow_daily_factory.py upload-month --month %MES% --dry-run
    echo.
    set /p CONF="Confirmar subida real a YouTube? (S/N): "
    if /I "%CONF%"=="S" python flow_daily_factory.py upload-month --month %MES%
)
pause
