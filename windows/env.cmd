@echo off
rem Shared by start-strata.cmd and stop-strata.cmd.
call "%~dp0config.cmd"
set STRATA_DATA_DIR=%STRATA_DIR%
set LOCALAPPDATA=%STRATA_DIR%\local
set APPDATA=%STRATA_DIR%\local\Roaming
set USERPROFILE=%STRATA_PROFILE%
set PYTHONIOENCODING=utf-8
set STRATA=%STRATA_DIR%\terminal\current\bin\strata.cmd
if not exist "%~dp0logs" mkdir "%~dp0logs"
