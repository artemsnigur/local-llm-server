@echo off
call "%~dp0env.cmd"
call "%STRATA%" launch --stop >> "%~dp0logs\strata-launch.log" 2>&1
