#!/bin/bash
# llm and model against stand-ins for ssh and curl. Needs no PC.
cd "$(dirname "$0")/.." || exit 1
T=$(mktemp -d); trap 'rm -rf "$T"' EXIT; fail=0
printf "LLM_SSH=user@pc\nLLM_URL=http://pc:8080\nLLM_DIR='C:\\\\llm-server'\nLLM_WAIT=0\nLLM_TRIES=3\n" > "$T/config.sh"
cat > "$T/ssh" <<'S'
#!/bin/bash
echo "${@: -1}" >> "$FAKE/sent"; cat "$FAKE/reply" 2>/dev/null; exit 0
S
cat > "$T/curl" <<'S'
#!/bin/bash
cat "$FAKE/http" 2>/dev/null || exit 7
S
chmod +x "$T/ssh" "$T/curl"; export FAKE="$T" LLM_CONFIG="$T/config.sh" PATH="$T:$PATH"
check() { # text, expected exit code, expected output, expected in the command sent to the PC, command...
  local text=$1 code=$2 out=$3 sent=$4 got rc; shift 4; : > "$T/sent"; got=$("$@" 2>&1); rc=$?
  if [ $rc = "$code" ] && [[ "$got" == *"$out"* ]] && [[ "$(cat "$T/sent")" == *"$sent"* ]]; then echo "ok    $text"; else echo "FAIL  $text: exit $rc, '$got', sent '$(cat "$T/sent")'"; fail=1; fi; }
check 'llm on writes the mode'          0 'mode: on'         'Set-Content C:\llm-server\mode.txt on' ./llm on
check 'llm night refuses a wrong time'  2 'write the time'   ''                    ./llm night on 25:00
check 'llm night on sets the time'      0 ''                 '-Daily -At 23:30'    ./llm night on 23:30
check 'llm with a wrong word'           2 'usage'            ''                    ./llm start
check 'model: the PC is off'            1 'does not answer'  ''                    ./model
printf 'off\r\n' > "$T/reply"
check 'model: server is off'            0 'start it with'    'model.txt mistral'   ./model mistral
printf 'auto\r\n' > "$T/reply"; echo '{"data":[{"id":"nemochonk-nano"}]}' > "$T/http"
check 'model mistral waits until ready' 0 'ready'            'restart.flag'        ./model mistral
check 'model qwen: still the old one'   1 'not loaded yet'   'model.txt qwen'      ./model qwen
printf 'mistral\r\nauto\r\n' > "$T/reply"
check 'model shows the state'           0 'chosen: mistral, mode: auto, running now: mistral' '' ./model
[ $fail = 0 ] && echo 'all passed'; exit $fail
