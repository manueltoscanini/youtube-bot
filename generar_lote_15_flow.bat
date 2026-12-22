@echo off
cd /d "%~dp0"
set PYTHONUTF8=1
set PYTHONIOENCODING=utf-8
python generar_lote_15_flow.py --days 5 --start-offset 1 --model veo-lite --scene1-duration 5.0
pause
