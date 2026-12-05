@echo off
cd /d "%~dp0"
echo Starting Singapore Quest Prototype v4 (Offline Mode)...
streamlit run app.py --browser.gatherUsageStats false
pause
