# Registers the scheduled tasks. Run once as administrator, logged on as the person who uses the PC. -WhatIf shows what it would do.
# Remove: 'llm-controller','llm-input-helper','strata-server','llm-night-off' | % { Unregister-ScheduledTask $_ -Confirm:$false }
[CmdletBinding(SupportsShouldProcess)] param()
$r = $PSScriptRoot; $ps = '-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File'
if (-not (Test-Path "$r\config.cmd")) { throw 'Copy config.example.cmd to config.cmd and fill it in first.' }
$system = New-ScheduledTaskPrincipal -UserId 'S-1-5-18' -LogonType ServiceAccount -RunLevel Highest
$user = New-ScheduledTaskPrincipal -UserId "$env:USERDOMAIN\$env:USERNAME" -LogonType Interactive
$keep = @{ ExecutionTimeLimit = [TimeSpan]::Zero; AllowStartIfOnBatteries = $true; DontStopIfGoingOnBatteries = $true }
$again = $keep + @{ RestartCount = 999; RestartInterval = (New-TimeSpan -Minutes 1) }
$tasks = [ordered]@{
  'strata-server'    = @{ Principal = $system; Settings = (New-ScheduledTaskSettingsSet @keep); Action = (New-ScheduledTaskAction -Execute "$r\start-strata.cmd") }
  'llm-input-helper' = @{ Principal = $user; Settings = (New-ScheduledTaskSettingsSet @again); Trigger = (New-ScheduledTaskTrigger -AtLogOn -User "$env:USERDOMAIN\$env:USERNAME"); Action = (New-ScheduledTaskAction -Execute conhost.exe -Argument "--headless powershell.exe $ps `"$r\input-helper.ps1`"") }
  'llm-controller'   = @{ Principal = $system; Settings = (New-ScheduledTaskSettingsSet @again); Trigger = (New-ScheduledTaskTrigger -AtStartup); Action = (New-ScheduledTaskAction -Execute powershell.exe -Argument "$ps `"$r\controller.ps1`"") }
  'llm-night-off'    = @{ Principal = $system; Settings = (New-ScheduledTaskSettingsSet -ExecutionTimeLimit (New-TimeSpan -Hours 6)); Trigger = (New-ScheduledTaskTrigger -Daily -At 01:00); Action = (New-ScheduledTaskAction -Execute powershell.exe -Argument "$ps `"$r\night-off.ps1`"") }
}
foreach ($name in $tasks.Keys) {
  $t = $tasks[$name]
  if ($PSCmdlet.ShouldProcess($name, 'Register task')) { Register-ScheduledTask -TaskName $name @t -Force | Out-Null }
}
if ($PSCmdlet.ShouldProcess('llm-night-off', 'Disable task')) { Disable-ScheduledTask llm-night-off | Out-Null }
if ($PSCmdlet.ShouldProcess('llm-input-helper and llm-controller', 'Start task')) { Start-ScheduledTask llm-input-helper; Start-ScheduledTask llm-controller }
