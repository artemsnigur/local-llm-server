# The rules of the controller on an invented evening. Needs no server and changes nothing.
. "$PSScriptRoot\..\decide.ps1"
$t0 = [datetime]'2026-01-01T20:00:00'; $script:fail = 0; $script:free = $null; $script:busy = $null
function Step($text, $minute, $want, $like, [string]$mode = 'auto', [string]$game = '', [bool]$video = $false, $idle = 0, [bool]$running = $false, [bool]$writes = $false) {
  $d = Get-Decision -Mode $mode -Game $game -Video $video -IdleSec $idle -FreeSince $script:free -BusySince $script:busy -Running $running -Answering { $writes } -Now $t0.AddMinutes($minute)
  $script:free = $d.freeSince; $script:busy = $d.busySince
  if ($d.want -eq $want -and $d.why -like $like) { "ok    $text" } else { $script:fail++; "FAIL  $text -> want=$($d.want) why=$($d.why)" }
}
function Fresh { $script:free = $null; $script:busy = $null }

Step 'someone is typing: do not start'                          0  $false 'busy: input*'
Step '9 minutes without input: still waiting'                   9  $false 'busy: input*'  -idle 540
Step '10 minutes without input: start'                          10 $true  'free'          -idle 600
Step 'the wait counts from the last input, not twice'           11 $true  'free'          -idle 660 -running $true
Step 'someone comes back, no answer in progress: stop'          20 $false 'busy: input*'  -idle 2 -running $true
Fresh
Step 'someone comes back during an answer: let it finish'       30 $true  '*finishing*'   -idle 2 -running $true -writes $true
Step 'the same 14 minutes later: still finishing'               44 $true  '*finishing*'   -idle 2 -running $true -writes $true
Step 'the same after 15 minutes: stop'                          45 $false 'busy: input*'  -idle 2 -running $true -writes $true
Fresh
Step 'a game starts during an answer: stop at once'             60 $false 'busy: game*'   -game 'RobloxPlayerBeta' -idle 1 -running $true -writes $true
Step 'a game without input (loading, cutscene): stay off'       80 $false 'busy: game*'   -game 'RobloxPlayerBeta' -idle 1200
Step 'the game is closed: a new wait begins'                    81 $false 'free for 0s*'  -idle 1260
Step '10 minutes after the game: start'                         91 $true  'free'          -idle 1860
Fresh
Step 'a film without input: stay off'                           100 $false 'busy: video'  -video $true -idle 3000
Fresh
Step 'input helper silent (nobody logged on): wait'             120 $false 'free for 0s*' -idle $null
Step 'input helper silent for 10 minutes: start'                130 $true  'free'         -idle $null
Fresh
Step 'mode on ignores a game'                                   140 $true  'mode on'      -mode 'on' -game 'RobloxPlayerBeta'
Step 'mode off stops a running server'                          141 $false 'mode off'     -mode 'off' -idle 9000 -running $true
if ($script:fail) { "$($script:fail) failed"; exit 1 } else { 'all passed' }
