rem Copy to config.cmd and fill in.
rem Folder of Strata, and the user profile it was installed for (the server runs as SYSTEM).
set STRATA_DIR=C:\Strata
set STRATA_PROFILE=C:\Users\you
rem Model files. See the table in README.md.
set QWEN_FILE=C:\models\Swift-Qwen4-35B-A3B-Heretic-Balanced-v3-Multilingual-Fix.strata
set MISTRAL_FILE=C:\models\NemoChonk-Nano-95B-A7B-Preview-Uncensored-GSQ-RCO-IQ3_XXS.gguf
rem local = only this PC, lan = the home network too. There is no password.
set ACCESS=local
set PORT=8080
