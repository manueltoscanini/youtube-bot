@echo off
cd /d "%~dp0"
python flow_daily_factory.py run-today --channel all --model veo-lite --scene1-duration 5.0 --max-credits 20
pause
