# Starts the model server when the PC is free and stops it when someone needs the PC.
# Runs as SYSTEM (task "llm-controller", at boot). Files next to this script:
#   mode.txt = auto | on | off    model.txt = qwen | mistral    games.txt = one process name per line
#   state\status.json = what it does now and why    state\restart.flag = load the model again (written by "model" on the Mac)
param([int]$Port = 8080, [string]$StrataDir = 'C:\Strata', [string]$ServerTask = 'strata-server', [int]$Loops = 0)   # Loops: for tests, 0 = forever
. "$PSScriptRoot\decide.ps1"
$root = $PSScriptRoot; $state = "$root\state"; $log = "$root\logs\controller.log"
New-Item -ItemType Directory -Force $state, "$root\logs" | Out-Null
if (-not (Test-Path "$root\games.txt")) { Copy-Item "$root\games.example.txt" "$root\games.txt" }
if (-not (Test-Path "$root\mode.txt")) { 'off' | Set-Content "$root\mode.txt" }

function L($m) { "$(Get-Date -Format s) $m" | Add-Content $log; if ((Get-Item $log).Length -gt 1MB) { $t = Get-Content $log -Tail 300; $t | Set-Content $log } }
function Word($file) { ((Get-Content "$root\$file" -EA 0 | Select -First 1) + '').Trim().ToLower() }
function ModelName { if ((Word 'model.txt') -like 'mistral*') { 'mistral' } else { 'qwen' } }

# Only our own server: Strata's Python process on our port. Other servers on the same PC are left alone.
function ServerProcs { @(Get-CimInstance Win32_Process -Filter "Name='python.exe'" | ? { $_.ExecutablePath -like "$StrataDir\*" -and $_.CommandLine -match 'serve\.server' -and $_.CommandLine -match "--port $Port\b" }) }
function KillTree($id) { Get-CimInstance Win32_Process | ? ParentProcessId -eq $id | % { KillTree $_.ProcessId }; Stop-Process -Id $id -Force -EA 0 }
function StopServer {
  cmd /c "$root\stop-strata.cmd" | Out-Null; Start-Sleep 5      # ask first, then make sure
  ServerProcs | % {
    $parent = Get-CimInstance Win32_Process -Filter "ProcessId=$($_.ParentProcessId)"
    if ($parent -and $parent.ExecutablePath -like "$StrataDir\*") { KillTree $parent.ProcessId } else { KillTree $_.ProcessId }
  }
}
$answering = { try { [bool]((Invoke-RestMethod "http://127.0.0.1:$Port/slots" -TimeoutSec 3) | ? { $_.is_processing }) } catch { $false } }

function IdleSeconds {      # written by input-helper.ps1 in the user's session; older than a minute = unknown
  $p = (Get-Content "$state\input.txt" -EA 0) -split ' '
  if ($p.Count -eq 2 -and ([DateTimeOffset]::UtcNow.ToUnixTimeSeconds() - [int64]$p[1]) -lt 60) { [int]$p[0] }
}
function VideoPlaying {     # a video player asks Windows to keep the display on
  $blocks = (powercfg /requests | Out-String) -split "`r?`n`r?`n"
  (($blocks | ? { $_ -match '^DISPLAY:' }) -replace '^DISPLAY:\s*', '') -match '\[(PROCESS|SERVICE|DRIVER)\]'
}

$free = $null; $busy = $null; $last = ''; $n = 0
L 'controller started'
while ($true) {
  $mode = Word 'mode.txt'; if ($mode -notin 'auto', 'on', 'off') { $mode = 'auto' }
  $games = Get-Content "$root\games.txt" -EA 0 | ? { $_.Trim() -and $_ -notmatch '^\s*#' } | % { $_.Trim() -replace '\.exe$', '' }
  $game = if ($games) { (Get-Process -Name $games -EA 0 | Select -First 1).Name }
  $idle = IdleSeconds; if ($idle -eq $null) { $idle = $null }      # a function without output gives an empty object, not $null
  $running = (ServerProcs).Count -gt 0
  $d = Get-Decision -Mode $mode -Game $game -Video ([bool](VideoPlaying)) -IdleSec $idle -FreeSince $free -BusySince $busy -Running $running -Answering $answering -Now (Get-Date)
  $free = $d.freeSince; $busy = $d.busySince

  if (Test-Path "$state\restart.flag") {
    Remove-Item "$state\restart.flag" -Force -EA 0
    if ($running) { L "RESTART (model $(ModelName))"; StopServer; $running = (ServerProcs).Count -gt 0 }
  }
  if ($d.want -and -not $running) { L "START ($($d.why))"; Start-ScheduledTask $ServerTask }
  if (-not $d.want -and $running) { L "STOP ($($d.why))"; StopServer }

  $j = [ordered]@{ time = (Get-Date -Format s); mode = $mode; server = $(if ((ServerProcs).Count) { 'running' } else { 'stopped' }); model = (ModelName); reason = $d.why; idle_s = $idle } | ConvertTo-Json -Compress
  if ($j -ne $last) { $j | Set-Content "$state\status.json"; $last = $j }
  if ($Loops -and ++$n -ge $Loops) { break }
  Start-Sleep 15
}
