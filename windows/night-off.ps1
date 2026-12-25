# Night shutdown (task "llm-night-off", off by default; from the Mac: llm night on HH:MM | off).
# From the set time on: turns the PC off after 20 quiet minutes in a row (no input, no game, model not answering). Gives up after 5 hours.
param([switch]$Test, [string]$StrataLogs = 'C:\Strata\local\Strata\launch')
$root=$PSScriptRoot
$log="$root\logs\night.log"; function L($m){ "$(Get-Date -Format s) $m" | Add-Content $log }
$need=20; $end=(Get-Date).AddHours(5); if($Test){ $need=0.3; $end=(Get-Date).AddMinutes(1) }
function LogSize { $s=0; gci $StrataLogs -Filter *.engine.log -EA 0 | % { try{ $f=[IO.File]::Open($_.FullName,'Open','Read','ReadWrite,Delete'); $s+=$f.Length; $f.Close() }catch{} }; $s }   # grows while the model works
function Why {
  $g=Get-Content "$root\games.txt" -EA 0 | ? { $_.Trim() -and $_ -notmatch '^\s*#' } | % { $_.Trim() -replace '\.exe$','' }; $x=Get-Process -Name $g -EA 0 | select -First 1; if($x){ return "game:$($x.Name)" }
  $p=(Get-Content "$root\state\input.txt" -EA 0) -split ' '; if($p.Count -eq 2 -and ([DateTimeOffset]::UtcNow.ToUnixTimeSeconds()-[int64]$p[1]) -lt 60 -and [int]$p[0] -lt 60){ return 'input' }
  $n=LogSize; if($n -ne $script:size){ $script:size=$n; return 'model' }; $null }
$size=LogSize; $quiet=Get-Date; $said=''; L "START test=$Test"
while((Get-Date) -lt $end){
  $w=Why; if($w){ $quiet=Get-Date; if($w -ne $said){ L "waiting: $w"; $said=$w } }
  if(((Get-Date)-$quiet).TotalMinutes -ge $need){
    if($Test){ L 'TEST: would shut down now'; exit }
    L 'SHUTDOWN'; & "$env:windir\System32\shutdown.exe" /s /t 60 /c "Night shutdown in 1 minute. To cancel: shutdown /a"; exit }
  Start-Sleep $(if($Test){5}else{30}) }
L 'GAVE UP: the PC was in use all the time'
