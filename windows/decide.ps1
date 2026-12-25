# The decision of the controller, without any side effects, so that tests can call it.
# Returns: want (should the server run), why (text for the log), freeSince and busySince (pass them to the next call).
function Get-Decision {
  param(
    [string]$Mode,             # auto | on | off
    [string]$Game,             # name of a running program from games.txt, or empty
    [bool]$Video,              # an app keeps the display on
    $IdleSec,                  # seconds since the last key press or mouse move; $null = unknown
    $FreeSince, $BusySince,    # values from the previous call
    [bool]$Running,            # is the server running now
    [scriptblock]$Answering,   # is the model writing an answer now; called only when it matters
    [datetime]$Now,
    [int]$IdleMinutes = 10,    # the PC must be free this long before the server starts
    [int]$GraceMinutes = 15    # an answer in progress may take this long after someone came back; a game ends it at once
  )
  $reasons = @()
  if ($Game) { $reasons += "game:$Game" }
  if ($IdleSec -ne $null -and $IdleSec -lt $IdleMinutes * 60) { $reasons += "input:${IdleSec}s" }
  if ($Video) { $reasons += 'video' }

  if ($reasons) { if (-not $BusySince) { $BusySince = $Now } } else { $BusySince = $null }
  if ($Game -or $Video) { $FreeSince = $null } elseif (-not $FreeSince) { $FreeSince = $Now }
  if ($FreeSince -and $IdleSec -ne $null) {      # free since the last input, so the wait is not counted twice
    $lastInput = $Now.AddSeconds(-$IdleSec); if ($lastInput -gt $FreeSince) { $FreeSince = $lastInput }
  }

  if ($Mode -eq 'off')    { $want = $false; $why = 'mode off' }
  elseif ($Mode -eq 'on') { $want = $true;  $why = 'mode on' }
  elseif ($reasons) {
    $want = $false; $why = 'busy: ' + ($reasons -join ',')
    if ($Running -and -not $Game -and ($Now - $BusySince).TotalMinutes -lt $GraceMinutes -and (& $Answering)) { $want = $true; $why += ' (finishing the current answer)' }
  }
  elseif (($Now - $FreeSince).TotalMinutes -ge $IdleMinutes) { $want = $true; $why = 'free' }
  else { $want = $Running; $why = "free for $([int]($Now - $FreeSince).TotalSeconds)s, waiting $IdleMinutes min" }
  @{ want = $want; why = $why; freeSince = $FreeSince; busySince = $BusySince }
}
