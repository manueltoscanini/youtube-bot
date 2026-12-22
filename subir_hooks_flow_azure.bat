@echo off
cd /d "%~dp0"
echo ====================================================================
echo   GOOGLE FLOW - SINCRONIZAR HOOKS CINEMATICOS CON AZURE (autopilot)
echo   Genera 1 plano cinematico por canal (30 creditos en veo-lite)
echo   para las proximas ideas de viral_intel y los sube al Blob de Azure.
echo ====================================================================
python flow_hook_bot.py sync-azure --channel all --per-channel 1 --model veo-lite --max-credits 20 --scene1-duration 7.0
pause
