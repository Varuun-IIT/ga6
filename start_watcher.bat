@echo off
rem Keeps the GA6 night-chart agent running; restarts it if it crashes.
cd /d "%~dp0"
rem Never sleep on AC power while this runs (lid close still follows your lid setting)
powercfg /change standby-timeout-ac 0
powercfg /change hibernate-timeout-ac 0
:loop
python watcher.py
if exist watcher.done goto end
findstr /c:"Exiting." /c:"exiting." watcher.log >nul && goto end
echo watcher exited unexpectedly, restarting in 30s...
timeout /t 30 /nobreak >nul
goto loop
:end
echo Watcher finished. See watcher.log
pause
