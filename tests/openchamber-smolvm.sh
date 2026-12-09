#!/usr/bin/env bash
# Tests scripts/openchamber-smolvm.sh with a fake smolvm on PATH and the real
# smolvm-guard binary. The fake records, per call, whether the guard process
# was alive, its argv, the interceptor token it received and the
# SMOLVM_MAX_IMAGE_BYTES value it saw:
#   <up|down>|<argv>|<token>|<SMOLVM_MAX_IMAGE_BYTES>
# Expected argv are literals; the temp paths are the only substitutions.
# Run from the repository root: bash tests/openchamber-smolvm.sh
# SMOLVM_GUARD_REPO names the smolvm-guard checkout (default: ./smolvm-guard).
# SMOLVM_GUARD_BIN names a built guard; otherwise cargo builds it.
# OPENCHAMBER_SMOLVM_SCRIPT names another copy of the script under test.
set -euo pipefail

root=$(cd "$(dirname "$0")/.." && pwd)
script=${OPENCHAMBER_SMOLVM_SCRIPT:-$root/scripts/openchamber-smolvm.sh}
export TMPDIR=$HOME/.cache/oci-runner-tmp
mkdir -p "$TMPDIR"
tmp=$(mktemp -d "$TMPDIR/openchamber-smolvm-test.XXXXXX")
tmp=$(cd "$tmp" && pwd)
failed=0
# shellcheck disable=SC2329  # called by the EXIT trap
cleanup() {
  if [[ -n ${serve_pid:-} ]]; then kill -9 "$serve_pid" 2>/dev/null || true; fi
  if [[ -n ${busy_pid:-} ]]; then kill "$busy_pid" 2>/dev/null || true; fi
  if [[ -n ${home:-} && -f $home/run/guard.pid ]]; then kill "$(cat "$home/run/guard.pid")" 2>/dev/null || true; fi
  rm -f "${fake:-/nonexistent}/running"
  case $tmp in "$TMPDIR"/openchamber-smolvm-test.*) rm -rf "$tmp" ;; esac
  case $TMPDIR in */oci-runner-tmp) rm -rf "$TMPDIR" ;; esac
}
trap cleanup EXIT
pass() { printf 'PASS: %s\n' "$1"; }
fail() { printf 'FAIL: %s\n' "$1"; failed=1; }

guard_repo=${SMOLVM_GUARD_REPO:-$root/smolvm-guard}
export SMOLVM_GUARD_REPO=$guard_repo
guard_bin=${SMOLVM_GUARD_BIN:-}
if [[ -z $guard_bin ]]; then
  command -v cargo >/dev/null || { echo "no cargo on PATH; build the guard or set SMOLVM_GUARD_BIN" >&2; exit 2; }
  guard_bin=$(cargo build --release --locked --manifest-path "$guard_repo/Cargo.toml" --message-format=json 2>/dev/null \
    | sed -n 's/.*"executable":"\([^"]*smolvm-guard\)".*/\1/p' | tail -n1)
fi
[[ -x $guard_bin ]] || { echo "no smolvm-guard binary" >&2; exit 2; }

# Free loopback ports for the guard and the web UI.
free_port() {
  local p=$(( 20000 + RANDOM % 30000 ))
  while (: <>"/dev/tcp/127.0.0.1/$p") 2>/dev/null || [[ $p == "${port:-}" ]]; do p=$(( 20000 + RANDOM % 30000 )); done
  printf '%s\n' "$p"
}
port=$(free_port)
addr=127.0.0.1:$port
web_port=$(free_port)

home=$tmp/home project=$tmp/my-project image=$tmp/openchamber.tar fake=$tmp/fake
mkdir -p "$home/guard/allow.d" "$home/secrets" "$project" "$fake" "$tmp/bin"
: >"$image"
: >"$tmp/kvm"
printf '%s\n' 'pw-literal-123' >"$home/secrets/ui-password"
chmod 600 "$home/secrets/ui-password"
cp "$root/allow.example.d/60-opencode.txt" "$home/guard/allow.d/"
printf 'github.com\n' >"$home/guard/allow.d/10-a.txt"
# The five lines the runner's preflight requires, the listen address of the
# free port, and key = [] for subscription mode. The guard binary also needs
# ca_key; without it, it refuses the config ("missing field `ca_key`").
cat >"$home/guard/guard.toml" <<EOF
listen = "$addr"
token_file = "token"
allow_file = "allow.d"
log_file = "guard.jsonl"
ca_cert = "ca.pem"
ca_key = "ca-key.pem"
key = []
EOF

# The fake smolvm: one line per call, guard state, argv, token, max bytes.
cat >"$tmp/bin/smolvm" <<'EOF'
#!/usr/bin/env bash
guard=down
pid=$(cat "$OPENCHAMBER_SMOLVM_HOME/run/guard.pid" 2>/dev/null) && kill -0 "$pid" 2>/dev/null && guard=up
printf '%s|%s|%s|%s\n' "$guard" "$*" "${SMOLVM_INTERCEPTOR_TOKEN:-}" "${SMOLVM_MAX_IMAGE_BYTES:-}" >>"$FAKE_DIR/calls"
case "$1 $2" in
  "machine status")
    [[ -e $FAKE_DIR/exists ]] || { echo "Error: machine not found" >&2; exit 1; }
    state=stopped; [[ -e $FAKE_DIR/running ]] && state=running
    printf '{"name":"openchamber","state":"%s"}\n' "$state" ;;
  "machine create") touch "$FAKE_DIR/exists" ;;
  "machine start") [[ -e $FAKE_DIR/exists ]] || exit 1; touch "$FAKE_DIR/running" ;;
  "machine stop") [[ -e $FAKE_DIR/exists ]] || exit 1; rm -f "$FAKE_DIR/running" ;;
  "machine delete") rm -f "$FAKE_DIR/exists" "$FAKE_DIR/running" ;;
  "machine run")
    # The seed run: the image home and SDK, copied into the /seed folder.
    seed='' cmd=${*: -1}
    for arg in "$@"; do [[ $arg == *:/seed:uid=1000,gid=1000 ]] && seed=${arg%%:/seed:*}; done
    [[ -d $seed ]] || exit 1
    if [[ $cmd == *'cp -a /home/agent/. /seed/home/'* ]]; then
      [[ -d $seed/home ]] || exit 1
      printf 'image\n' >"$seed/home/.profile"
      mkdir -p "$seed/home/.config/opencode" && printf 'image\n' >"$seed/home/.config/opencode/from-image"
    fi
    if [[ $cmd == *'cp -a /opt/android-sdk/. /seed/android-sdk/'* ]]; then
      [[ -d $seed/android-sdk ]] || exit 1
      mkdir -p "$seed/android-sdk/platform-tools" && printf 'image\n' >"$seed/android-sdk/platform-tools/adb"
    fi
    [[ $cmd == *': >/seed/done' ]] && : >"$seed/done" ;;
  "machine exec")
    [[ -e $FAKE_DIR/running ]] || exit 1
    if [[ ${*: -1} == /usr/local/bin/yolo-entrypoint ]]; then
      # OpenChamber prints no address: no output, just the fixed host port.
      exec uv run --no-project python -I -c '
import os, socket, sys
s = socket.socket()
s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
s.bind(("127.0.0.1", int(sys.argv[1])))
s.listen()
s.settimeout(0.2)
while os.path.exists(sys.argv[2]):
    try:
        s.accept()[0].close()
    except socket.timeout:
        pass
sys.exit(0)' "$OPENCHAMBER_SMOLVM_WEB_PORT" "$FAKE_DIR/running"
    fi ;;
esac
EOF
chmod +x "$tmp/bin/smolvm"

export PATH="$tmp/bin:$PATH" FAKE_DIR=$fake OPENCHAMBER_SMOLVM_HOME=$home \
  OPENCHAMBER_SMOLVM_ADDR=$addr OPENCHAMBER_SMOLVM_IMAGE=$image \
  OPENCHAMBER_SMOLVM_KVM=$tmp/kvm OPENCHAMBER_SMOLVM_USBMUX_SOCKET=$tmp/usbmuxd \
  OPENCHAMBER_SMOLVM_WEB_PORT=$web_port SMOLVM_GUARD_BIN=$guard_bin
unset SMOLVM_PUBLISH_ADDR SMOLVM_MAX_IMAGE_BYTES OPENCHAMBER_SMOLVM_NESTED OPENCHAMBER_SMOLVM_GPU

run() { (cd "$project" && bash "$script" "$@") >"$tmp/out" 2>&1; }
# The log without its last field, so the argv checks stay literal. reset_calls
# marks a line instead of truncating, so the whole log stays for check 10.
calls() {
  [[ -f $fake/calls ]] || return 0
  local from=0
  [[ -f $fake/mark ]] && from=$(cat "$fake/mark")
  tail -n +"$((from + 1))" "$fake/calls" | sed -e 's/|[^|]*$//'
}
reset_calls() { [[ -f $fake/calls ]] && sed -n '$=' "$fake/calls" >"$fake/mark" || : >"$fake/mark"; }
line_with() { calls | grep -F -- "$1" || true; }
web_open() { (: <>"/dev/tcp/127.0.0.1/$web_port") 2>/dev/null; }
alive() { kill -0 "$1" 2>/dev/null; }
# shellcheck disable=SC2329  # called through wait_for
serve_ready() { grep -q 'serve: ready' "$tmp/serve.out"; }
# shellcheck disable=SC2329  # called through wait_for
serve_gone() { ! alive "$serve_pid"; }
# Waits up to $2 tenths of a second for the function $1 to succeed.
wait_for() { local i; for ((i = 0; i < $2; i++)); do "$1" && return 0; sleep 0.1; done; return 1; }
start_serve() {
  rm -f "$tmp/serve.out"
  (cd "$project" && exec bash "$script" serve) >"$tmp/serve.out" 2>&1 &
  serve_pid=$!
}

# The machine create argv: the lib's flags and mounts, then the OpenChamber
# flags. The temp paths are the only substitutions.
create_prefix="machine create --name openchamber --image $image --net --net-backend virtio-net --auto-ports --cpus 12 --mem 20480 --extra-ca-roots $home/guard/ca.pem -v $project:/workspace -v $home/home:/home/agent:uid=1000,gid=1000 -v $home/android-sdk:/opt/android-sdk:uid=1000,gid=1000 -v $home/trust:/opt/smolvm-guard:ro"
create_mounts="--auto-ports-exclude 5037 --max-image-size 10737418240 -v $home/secrets:/opt/openchamber-secrets:ro:uid=1000,gid=1000 -v $home/ios-signing:/opt/ios-signing:ro:uid=1000,gid=1000 --mount-socket $home/adb/adb.sock:/run/host-adb/adb.sock --mount-socket $tmp/usbmuxd:/run/usbmux-relay/usbmuxd"
create_suffix="-- sh -c while true; do sleep 3600; done"
web_exec="machine exec --name openchamber -w /workspace -- env OPENCHAMBER_PORT=$web_port ADB_SERVER_SOCKET=localfilesystem:/run/host-adb/adb.sock USBMUXD_SOCKET_ADDRESS=UNIX:/run/usbmux-relay/usbmuxd OPENCHAMBER_UI_PASSWORD_FILE=/opt/openchamber-secrets/ui-password"

# 1 and 2. First start: the guard merge, then one seed run, create with the
# expected mounts, and start with the token.
reset_calls
start_ok=0
if run start; then start_ok=1; fi

if [[ $start_ok == 1 ]] && grep -qxF 'guard: allow.d/60-opencode.txt 4 entries' "$tmp/out"; then
  pass "start: the allow.d part parses with the real guard (60-opencode.txt, 4 entries)"
else
  fail "start: no 4-entry line for allow.d/60-opencode.txt (exit $start_ok): $(cat "$tmp/out")"
fi

create_line=$(line_with 'machine create')
want_create="up|$create_prefix $create_mounts --nested $create_suffix|"
if [[ $create_line == "$want_create" ]]; then
  pass "start: machine create argv, mounts, sockets, --nested, and the guard up at create"
else
  fail "start: machine create argv: got [$create_line] want [$want_create]"
fi

# 3. The seed run gets the raised image limit in its environment.
seed_line=$(line_with 'machine run')
seed_max=''
if [[ -f $fake/calls ]]; then
  seed_max=$(awk -F'|' '/machine run --image/ {print $NF; exit}' "$fake/calls" || true)
fi
want_seed="up|machine run --image $image -v $home/seed:/seed:uid=1000,gid=1000 -- sh -c cp -a /home/agent/. /seed/home/ && cp -a /opt/android-sdk/. /seed/android-sdk/ && : >/seed/done|"
if [[ $seed_line == "$want_seed" && $seed_max == 10737418240 ]]; then
  pass "seed run: SMOLVM_MAX_IMAGE_BYTES=10737418240 reaches the seed run"
else
  fail "seed run: line [$seed_line] SMOLVM_MAX_IMAGE_BYTES saw [$seed_max]"
fi

# 4. Nested off, GPU on, with the fake machine deleted: no --nested, --gpu.
rm -f "$fake/exists" "$fake/running"
reset_calls
if ! OPENCHAMBER_SMOLVM_NESTED=0 OPENCHAMBER_SMOLVM_GPU=1 run start; then
  fail "nested=0 gpu=1: start failed: $(cat "$tmp/out")"
else
  create_line=$(line_with 'machine create')
  want_create="up|$create_prefix $create_mounts --gpu $create_suffix|"
  if [[ $create_line == "$want_create" ]]; then
    pass "nested=0 gpu=1: create has --gpu and no --nested"
  else
    fail "nested=0 gpu=1: machine create argv: got [$create_line] want [$want_create]"
  fi
fi

# 5. A missing secrets/ui-password stops the start before any smolvm call.
mv "$home/secrets/ui-password" "$tmp/ui-password.saved"
reset_calls
if run start; then
  fail "no secrets/ui-password: start succeeded"
elif [[ -n $(calls) ]]; then
  fail "no secrets/ui-password: smolvm was called: $(calls)"
elif ! grep -q 'secrets/ui-password' "$tmp/out"; then
  fail "no secrets/ui-password: the message does not name it: $(cat "$tmp/out")"
else
  pass "start: a missing secrets/ui-password is refused before any smolvm call"
fi
mv "$tmp/ui-password.saved" "$home/secrets/ui-password"

# 6. A secret file that others can read stops the start.
chmod 644 "$home/secrets/ui-password"
reset_calls
if run start; then
  fail "mode 0644 secret: start succeeded"
elif [[ -n $(calls) ]]; then
  fail "mode 0644 secret: smolvm was called: $(calls)"
elif ! grep -q 'must have mode 0600' "$tmp/out"; then
  fail "mode 0644 secret: no mode message: $(cat "$tmp/out")"
else
  pass "start: a secrets file with mode 0644 is refused before any smolvm call"
fi
chmod 600 "$home/secrets/ui-password"

# 7. An image archive above SMOLVM_MAX_IMAGE_BYTES stops the start.
printf '12345' >"$image"
reset_calls
if SMOLVM_MAX_IMAGE_BYTES=4 run start; then
  fail "5-byte image: start succeeded with SMOLVM_MAX_IMAGE_BYTES=4"
elif [[ -n $(calls) ]]; then
  fail "5-byte image: smolvm was called: $(calls)"
elif ! grep -q 'above SMOLVM_MAX_IMAGE_BYTES' "$tmp/out"; then
  fail "5-byte image: no size message: $(cat "$tmp/out")"
else
  pass "start: an image above SMOLVM_MAX_IMAGE_BYTES is refused before any smolvm call"
fi
: >"$image"

# 8. A web port already in use on the host stops the start, because smolvm
#    would skip that port without an error.
uv run --no-project python -I -c '
import socket, sys, time
s = socket.socket(); s.bind(("127.0.0.1", int(sys.argv[1]))); s.listen(); time.sleep(60)' "$web_port" &
busy_pid=$!
wait_for web_open 100 || true
reset_calls
if run start; then
  fail "busy web port: start succeeded with 127.0.0.1:$web_port in use"
elif [[ -n $(calls) ]]; then
  fail "busy web port: smolvm was called: $(calls)"
elif ! grep -qF "127.0.0.1:$web_port is in use on the host" "$tmp/out"; then
  fail "busy web port: no in-use message: $(cat "$tmp/out")"
else
  pass "start: a web port in use on the host stops it before any smolvm call"
fi
kill "$busy_pid" 2>/dev/null || true
wait "$busy_pid" 2>/dev/null || true
busy_pid=''

# 9. serve: guard, machine, then the web command in the foreground; url; then
#    SIGTERM stops the machine while the guard still runs, and exits 0.
reset_calls
start_serve
if ! wait_for serve_ready 300; then
  fail "serve did not become ready: $(cat "$tmp/serve.out")"
  kill -9 "$serve_pid" 2>/dev/null || true
  serve_pid=''
else
  exec_line=$(line_with 'machine exec')
  run url || true
  url_out=$(cat "$tmp/out")
  guard_pid=$(cat "$home/run/guard.pid")
  reset_calls
  kill -TERM "$serve_pid"
  if ! wait_for serve_gone 300; then kill -9 "$serve_pid" 2>/dev/null || true; fi
  wait "$serve_pid" && rc=0 || rc=$?
  serve_pid=''
  want_exec="up|$web_exec /usr/local/bin/yolo-entrypoint|"
  want_url="http://127.0.0.1:$web_port/"
  want_stop="up|machine status --name openchamber --json|
up|machine stop --name openchamber|"
  why=''
  [[ $exec_line == "$want_exec" ]] || why+=" web exec: got [$exec_line] want [$want_exec];"
  [[ $url_out == "$want_url" ]] || why+=" url: got [$url_out] want [$want_url];"
  [[ $rc == 0 ]] || why+=" exit $rc;"
  [[ $(calls) == "$want_stop" ]] || why+=" stop calls: $(calls);"
  ! web_open || why+=" the web port is still open;"
  ! alive "$guard_pid" || why+=" the guard still runs;"
  if [[ -z $why ]]; then
    pass "serve: ready, web exec argv, url, then machine stop while the guard runs and exit 0 on SIGTERM"
  else
    fail "serve:$why"
  fi
fi

# 10. No argv line of any call carries the UI password value.
if grep -qF 'pw-literal-123' "$fake/calls"; then
  fail "the UI password value appears in a smolvm argv: $(grep -F 'pw-literal-123' "$fake/calls")"
else
  pass "no smolvm argv line contains the UI password value"
fi

# 11. An optional Figma key is passed to the web command as a file path.
printf '%s\n' 'figma-key-literal' >"$home/secrets/figma-api-key"
chmod 600 "$home/secrets/figma-api-key"
reset_calls
start_serve
if ! wait_for serve_ready 300; then
  fail "figma serve did not become ready: $(cat "$tmp/serve.out")"
  kill -9 "$serve_pid" 2>/dev/null || true
  serve_pid=''
else
  exec_line=$(line_with 'machine exec')
  kill -TERM "$serve_pid" 2>/dev/null || true
  if ! wait_for serve_gone 300; then kill -9 "$serve_pid" 2>/dev/null || true; fi
  wait "$serve_pid" 2>/dev/null || true
  serve_pid=''
  want_exec="up|$web_exec FIGMA_API_KEY_FILE=/opt/openchamber-secrets/figma-api-key /usr/local/bin/yolo-entrypoint|"
  if [[ $exec_line == "$want_exec" ]]; then
    pass "figma: the web exec line carries FIGMA_API_KEY_FILE before the entrypoint"
  else
    fail "figma: web exec argv: got [$exec_line] want [$want_exec]"
  fi
fi

# 12. login: exec with a TTY into the running machine.
if ! run start; then fail "start before login failed: $(cat "$tmp/out")"; fi
reset_calls
run login || true
want_login="up|machine status --name openchamber --json|
up|machine exec --name openchamber -it -- claude auth login|"
if [[ $(calls) == "$want_login" ]]; then
  pass "login: exec -it claude auth login in the running machine"
else
  fail "login argv: got [$(calls)] want [$want_login]"
fi

exit "$failed"
