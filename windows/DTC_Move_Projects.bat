@echo off
rem Moves the projects from the file onto the PostgreSQL server of the rates (or back). Asks first.
cd /d "%~dp0"
title Design to Cost - move projects
where py >nul 2>nul && (py -3 "%~dp0dtc_manager.py" move-projects %* & pause & exit /b)
python "%~dp0dtc_manager.py" move-projects %* & pause & exit /b
