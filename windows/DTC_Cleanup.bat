@echo off
rem Delete leftovers: unpacked updates (_dtc_new_*), extra app copies without data, old version ZIPs, old versions not
rem needed for rollback. Shows the list and asks first. Your data (DTC_Data), backups, venv and the app stay.
cd /d "%~dp0"
title Design to Cost - cleanup
where py >nul 2>nul && (py -3 "%~dp0dtc_manager.py" cleanup %* & pause & exit /b)
python "%~dp0dtc_manager.py" cleanup %* & pause & exit /b
