#!/usr/bin/env bash
# Checks scripts/migrate-compose-volumes.sh without Docker. A fake docker on
# PATH logs each call and serves the fixtures as the volumes.
set -euo pipefail

root=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
script=$root/scripts/migrate-compose-volumes.sh
base=${TMPDIR:-$HOME/.cache}
mkdir -p "$base"
work=$(mktemp -d "$base/migrate-compose-volumes.XXXXXX")
trap 'rm -rf "$work"' EXIT HUP INT TERM

checks=0
fail() { printf 'FAIL: %s\n' "$*" >&2; exit 1; }

assert_eq() {
  local label=$1 actual=$2 expected=$3
  [[ $actual == "$expected" ]] || fail "$label: expected [$expected], got [$actual]"
}

manifest() {
  (cd "$1" && find . -type f | LC_ALL=C sort | while IFS= read -r file; do
    printf '%s=%s\n' "$file" "$(cat "$file")"
  done)
}

# The fake docker: logs its argv, answers volume inspect from a fixture list,
# and serves a run from a fixture folder for the volume, or the folder itself.
mkdir -p "$work/bin"
cat >"$work/bin/docker" <<'EOF'
#!/usr/bin/env bash
set -euo pipefail
printf '%s\n' "$*" >>"$FAKE_DOCKER_LOG"
case $1 in
  volume)
    [[ ${2:-} == inspect ]] || exit 2
    grep -qxF -- "${3:-}" "$FAKE_DOCKER_VOLUMES"
    ;;
  run)
    source=
    previous=
    for argument in "$@"; do
      if [[ $previous == -v ]]; then source=$argument; fi
      previous=$argument
    done
    source=${source%%:/src:ro}
    case $source in
      /*) folder=$source ;;
      *) folder=$FAKE_DOCKER_FIXTURES/volumes/$source ;;
    esac
    if [[ ${FAKE_DOCKER_FAIL:-} == 1 ]]; then
      printf 'partial tar stream'
      exit 1
    fi
    tar -C "$folder" -cf - .
    ;;
  *) exit 2 ;;
esac
EOF
chmod +x "$work/bin/docker"
export PATH=$work/bin:$PATH
export FAKE_DOCKER_LOG=$work/docker.log
export FAKE_DOCKER_FIXTURES=$work/fixtures

unset COMPOSE_PROJECT_NAME OPENCHAMBER_SMOLVM_HOME XDG_STATE_HOME MIGRATE_IMAGE
unset FAKE_DOCKER_FAIL FAKE_DOCKER_VOLUMES

fixtures=$work/fixtures
compose=$fixtures/compose
mkdir -p "$fixtures/volumes/demo_android-sdk/platform-tools"
mkdir -p "$fixtures/volumes/demo_opencode-home/.config/opencode"
mkdir -p "$fixtures/volumes/demo_opencode-home/.local/share/opencode"
mkdir -p "$fixtures/volumes/demo_opencode-home/.cache/npm"
printf '%s\n' 'sdk build 1' >"$fixtures/volumes/demo_android-sdk/platform-tools/source.properties"
printf '%s\n' 'volume config' >"$fixtures/volumes/demo_opencode-home/.config/opencode/settings.json"
printf '%s\n' 'volume data' >"$fixtures/volumes/demo_opencode-home/.local/share/opencode/session.json"
printf '%s\n' 'volume cache' >"$fixtures/volumes/demo_opencode-home/.cache/npm/keep.txt"
printf '%s\n' 'home note' >"$fixtures/volumes/demo_opencode-home/notes.txt"
mkdir -p "$compose/config" "$compose/data"
printf '%s\n' 'host config' >"$compose/config/opencode.json"
printf '%s\n' 'host data' >"$compose/data/state.json"
printf '%s\n' demo_android-sdk demo_opencode-home >"$work/volumes-demo"
printf '%s\n' demo_android-sdk >"$work/volumes-sdk-only"
mkdir -p "$fixtures/volumes/openchamber-isolated_android-sdk/tools"
mkdir -p "$fixtures/volumes/openchamber-isolated_opencode-home"
printf '%s\n' 'default sdk' >"$fixtures/volumes/openchamber-isolated_android-sdk/tools/source.properties"
printf '%s\n' 'default home' >"$fixtures/volumes/openchamber-isolated_opencode-home/only.txt"
printf '%s\n' openchamber-isolated_android-sdk openchamber-isolated_opencode-home \
  >"$work/volumes-default"

# --- check 1: first run ---------------------------------------------------
state=$work/state1
export OPENCHAMBER_SMOLVM_HOME=$state
export FAKE_DOCKER_VOLUMES=$work/volumes-demo
: >"$FAKE_DOCKER_LOG"
if ! output=$("$script" --compose-dir "$compose" --project demo); then
  fail "first run failed: $output"
fi
expected_log=$(cat <<EOF
volume inspect demo_android-sdk
run --rm --network none --user 0:0 --entrypoint tar -v demo_android-sdk:/src:ro opencode-local:latest -C /src -cf - .
volume inspect demo_opencode-home
run --rm --network none --user 0:0 --entrypoint tar -v demo_opencode-home:/src:ro opencode-local:latest -C /src -cf - .
run --rm --network none --user 0:0 --entrypoint tar -v $compose/config:/src:ro opencode-local:latest -C /src -cf - .
run --rm --network none --user 0:0 --entrypoint tar -v $compose/data:/src:ro opencode-local:latest -C /src -cf - .
EOF
)
assert_eq 'docker argv' "$(cat "$FAKE_DOCKER_LOG")" "$expected_log"
expected_home=$(cat <<'EOF'
./.cache/npm/keep.txt=volume cache
./.config/opencode/opencode.json=host config
./.local/share/opencode/state.json=host data
./notes.txt=home note
EOF
)
expected_sdk=$(cat <<'EOF'
./platform-tools/source.properties=sdk build 1
EOF
)
assert_eq 'home tree' "$(manifest "$state/home")" "$expected_home"
assert_eq 'android-sdk tree' "$(manifest "$state/android-sdk")" "$expected_sdk"
assert_eq 'config wins' "$(cat "$state/home/.config/opencode/opencode.json")" 'host config'
[[ ! -e $state/home/.config/opencode/settings.json ]] \
  || fail 'check 1: the volume config file survived the host config'
assert_eq 'missing cache keeps volume' "$(cat "$state/home/.cache/npm/keep.txt")" 'volume cache'
printf '%s\n' "$output" | grep -Fxq -- "note: no $compose/cache; kept the volume copy" \
  || fail "check 1: no note line for the missing cache; output: $output"
printf '%s\n' "$output" | grep -Fxq -- "copied: demo_android-sdk -> $state/android-sdk" \
  || fail "check 1: no copied line for android-sdk; output: $output"
printf '%s\n' "$output" | grep -Fxq -- "copied: demo_opencode-home -> $state/home" \
  || fail "check 1: no copied line for home; output: $output"
assert_eq 'home mode' "$(stat -c %a "$state/home")" '700'
[[ ! -e $state/.migrate ]] || fail 'check 1: the staging folder remains'
home_tree=$(manifest "$state/home")
sdk_tree=$(manifest "$state/android-sdk")
checks=$((checks + 1))

# --- check 2: second run copies nothing -----------------------------------
before=$(wc -l <"$FAKE_DOCKER_LOG")
if ! output=$("$script" --compose-dir "$compose" --project demo); then
  fail "second run failed: $output"
fi
assert_eq 'second run made no docker call' "$(wc -l <"$FAKE_DOCKER_LOG")" "$before"
printf '%s\n' "$output" | grep -Fxq -- "skip: $state/android-sdk exists" \
  || fail "check 2: no skip line for android-sdk; output: $output"
printf '%s\n' "$output" | grep -Fxq -- "skip: $state/home exists" \
  || fail "check 2: no skip line for home; output: $output"
assert_eq 'home tree unchanged' "$(manifest "$state/home")" "$home_tree"
assert_eq 'android-sdk tree unchanged' "$(manifest "$state/android-sdk")" "$sdk_tree"
checks=$((checks + 1))

# --- check 3: a missing volume stops the run ------------------------------
state=$work/state3
export OPENCHAMBER_SMOLVM_HOME=$state
export FAKE_DOCKER_VOLUMES=$work/volumes-sdk-only
: >"$FAKE_DOCKER_LOG"
if output=$("$script" --compose-dir "$compose" --project demo 2>&1); then
  fail 'check 3: the missing volume did not stop the run'
fi
printf '%s\n' "$output" | grep -Fq -- 'demo_opencode-home' \
  || fail "check 3: the message does not name the volume; output: $output"
[[ ! -e $state/home ]] || fail 'check 3: the failed run left a home folder'
checks=$((checks + 1))

# --- check 4: a failed copy leaves nothing --------------------------------
state=$work/state4
export OPENCHAMBER_SMOLVM_HOME=$state
export FAKE_DOCKER_VOLUMES=$work/volumes-demo
: >"$FAKE_DOCKER_LOG"
if output=$(FAKE_DOCKER_FAIL=1 "$script" --compose-dir "$compose" --project demo 2>&1); then
  fail 'check 4: the failed copy did not stop the run'
fi
[[ ! -e $state/home ]] || fail 'check 4: the failed run left a home folder'
[[ ! -e $state/android-sdk ]] || fail 'check 4: the failed run left an android-sdk folder'
[[ ! -e $state/.migrate ]] || fail 'check 4: the failed run left the staging folder'
checks=$((checks + 1))

# --- check 5: the project name defaults from the folder name --------------
state=$work/state5
export OPENCHAMBER_SMOLVM_HOME=$state
export FAKE_DOCKER_VOLUMES=$work/volumes-default
mkdir -p "$work/Open.Chamber-Isolated"
: >"$FAKE_DOCKER_LOG"
if ! output=$("$script" --compose-dir "$work/Open.Chamber-Isolated"); then
  fail "check 5: the default project name failed: $output"
fi
assert_eq 'default project name' "$(head -n1 "$FAKE_DOCKER_LOG")" \
  'volume inspect openchamber-isolated_android-sdk'
grep -Fxq -- "run --rm --network none --user 0:0 --entrypoint tar -v openchamber-isolated_opencode-home:/src:ro opencode-local:latest -C /src -cf - ." \
  "$FAKE_DOCKER_LOG" || fail 'check 5: the home volume name is not normalized'
checks=$((checks + 1))

printf 'PASS: %s checks\n' "$checks"
