@echo off
rem Started by the controller through the task "strata-server". model.txt = qwen | mistral (default qwen).
rem --feed points to an empty folder: without it Strata updates its engine by itself, and speed changes between versions.
call "%~dp0env.cmd"
if not exist "%STRATA_DIR%\nofeed" mkdir "%STRATA_DIR%\nofeed"
set A=--model-path "%QWEN_FILE%" --custom-label qwen --context 256k --vision cpu --drafting dflash2
findstr /i /b "mistral" "%~dp0model.txt" >nul 2>&1 && set A=--model-path "%MISTRAL_FILE%" --custom-label mistral --context 128k --vision off --drafting auto
call "%STRATA%" launch %A% --parallel 1 --tune skip --access %ACCESS% --port %PORT% --no-api-key --feed "%STRATA_DIR%\nofeed" --yes --no-tui > "%~dp0logs\strata-launch.log" 2>&1
