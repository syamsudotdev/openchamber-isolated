#!/usr/bin/env bash
# Start and stop OpenChamber in a smolvm machine behind smolvm-guard.
#
#   scripts/openchamber-smolvm.sh start [--project DIR]   guard, then machine
#   scripts/openchamber-smolvm.sh stop                     machine, then guard
#   scripts/openchamber-smolvm.sh status
#   scripts/openchamber-smolvm.sh login                    claude auth login in the machine
#   scripts/openchamber-smolvm.sh serve [--project DIR]   start, then OpenChamber; for systemd
#   scripts/openchamber-smolvm.sh url                      the web UI address
#
# The guard, the machine, the seed of the host folders and the serve loop come
# from scripts/smolvm-lib.sh of smolvm-guard (the submodule smolvm-guard/).
# This script adds the OpenChamber mounts, sockets and secrets.
#
# State (OPENCHAMBER_SMOLVM_HOME, default ~/.local/state/openchamber-smolvm):
#   guard/        guard.toml, allow.d/, token, ca.pem, guard.jsonl; host only
#   home/         mounted at /home/agent; seeded once from the image
#   android-sdk/  mounted at /opt/android-sdk; seeded once from the image
#   secrets/      ui-password (0600) and the optional figma-api-key (0600),
#                 mounted at /opt/openchamber-secrets (read-only)
#   adb/adb.sock  the optional host adb server socket (README.md, "ADB Over a Unix Socket")
#   trust/, run/  as smolvm-lib.sh says
#   openchamber.tar  the image (docker save), unless OPENCHAMBER_SMOLVM_IMAGE names one
# smolvm-lib.sh reads the SVM_* variables.
# shellcheck disable=SC2034
set -euo pipefail

repo=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
guard_repo=${SMOLVM_GUARD_REPO:-$repo/smolvm-guard}
if [[ ! -f $guard_repo/scripts/smolvm-lib.sh ]]; then
  printf 'openchamber-smolvm: no %s/scripts/smolvm-lib.sh; run: git submodule update --init\n' "$guard_repo" >&2
  exit 1
fi
# shellcheck source=/dev/null
source "$guard_repo/scripts/smolvm-lib.sh"

usage() {
  sed -n '2,9p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'
  exit 2
}

SVM_TAG=openchamber-smolvm
SVM_HOME=${OPENCHAMBER_SMOLVM_HOME:-${XDG_STATE_HOME:-$HOME/.local/state}/openchamber-smolvm}
SVM_NAME=${OPENCHAMBER_SMOLVM_NAME:-openchamber}
SVM_IMAGE=${OPENCHAMBER_SMOLVM_IMAGE:-$SVM_HOME/openchamber.tar}
SVM_GUARD_BIN=${SMOLVM_GUARD_BIN:-$guard_repo/target/release/smolvm-guard}
SVM_ADDR=${OPENCHAMBER_SMOLVM_ADDR:-127.0.0.1:43125}
SVM_WEB_PORT=${OPENCHAMBER_SMOLVM_WEB_PORT:-3000}
SVM_WEB_PORT_VAR=OPENCHAMBER_SMOLVM_WEB_PORT
SVM_CPUS=${OPENCHAMBER_SMOLVM_CPUS:-12}
SVM_MEM=${OPENCHAMBER_SMOLVM_MEM:-20480}
SVM_KVM=${OPENCHAMBER_SMOLVM_KVM:-/dev/kvm}
SVM_UNIT=openchamber-smolvm
SVM_LAYOUT=openchamber-v1
SVM_WEB_LABEL=OpenChamber
SVM_GUARD_EXAMPLE=$repo/openchamber-guard.example.toml
SVM_IMAGE_HINT='build it as README.md, "Build the Image", says'
SVM_SEEDS=(home:/home/agent android-sdk:/opt/android-sdk)

secrets=$SVM_HOME/secrets
ios_signing=${OPENCHAMBER_SMOLVM_IOS_SIGNING:-$SVM_HOME/ios-signing}
adb_socket=${OPENCHAMBER_SMOLVM_ADB_SOCKET:-$SVM_HOME/adb/adb.sock}
usbmux_socket=${OPENCHAMBER_SMOLVM_USBMUX_SOCKET:-$HOME/.local/share/usbmux-relay/usbmuxd}
# The image archive is approximately 5.1 GiB (README.md, "Build the Image").
# smolvm refuses a larger archive than 8 GiB by default; --max-image-size sets
# this variable for one call (src/cli/machine.rs:675-677, src/util.rs:151-179
# at v1.40.6), and the exported variable also reaches the seed run of the lib.
export SMOLVM_MAX_IMAGE_BYTES=${SMOLVM_MAX_IMAGE_BYTES:-10737418240}

# Guest paths. The adb client starts its own server when it cannot reach one,
# so the socket folder must not be writable for the agent user
# (tests/adb-socket-bridge.sh, check 3).
guest_adb=/run/host-adb/adb.sock
guest_usbmux=/run/usbmux-relay/usbmuxd
guest_secrets=/opt/openchamber-secrets

# The extra flags of machine create; smolvm fixes them at create. A read-only
# mount takes the owner option after the mode (src/data/storage.rs:218-311 at
# v1.40.6), so the agent user can read the 0600 files. A socket mount dials the
# host path at each guest connect, so the host socket may start later
# (src/agent/launcher.rs:2160-2195, libkrun vsock/unix.rs:440-462).
create_args() {
  mkdir -p "$ios_signing"
  SVM_CREATE_ARGS=(--auto-ports-exclude 5037 --max-image-size "$SMOLVM_MAX_IMAGE_BYTES"
    -v "$secrets:$guest_secrets:ro:uid=1000,gid=1000"
    -v "$ios_signing:/opt/ios-signing:ro:uid=1000,gid=1000"
    --mount-socket "$adb_socket:$guest_adb"
    --mount-socket "$usbmux_socket:$guest_usbmux")
  [[ ${OPENCHAMBER_SMOLVM_NESTED:-1} == 0 ]] || SVM_CREATE_ARGS+=(--nested)
  [[ ${OPENCHAMBER_SMOLVM_GPU:-0} == 0 ]] || SVM_CREATE_ARGS+=(--gpu)
}

# The environment of OpenChamber and of `login`: paths only, no secret values.
guest_env() {
  printf '%s\n' "OPENCHAMBER_PORT=$SVM_WEB_PORT" "ADB_SERVER_SOCKET=localfilesystem:$guest_adb" \
    "USBMUXD_SOCKET_ADDRESS=UNIX:$guest_usbmux" "OPENCHAMBER_UI_PASSWORD_FILE=$guest_secrets/ui-password"
  [[ ! -f $secrets/figma-api-key ]] || printf '%s\n' "FIGMA_API_KEY_FILE=$guest_secrets/figma-api-key"
}

# Checks the secret files and the image size before the guard starts.
check_inputs() {
  local file size
  [[ -f $secrets/ui-password ]] || svm_die "no $secrets/ui-password; create it as README.md, \"UI Password\", says"
  for file in "$secrets"/*; do
    [[ $(stat -c %a "$file") == 600 ]] || svm_die "$file must have mode 0600"
  done
  size=$(stat -c %s "$SVM_IMAGE" 2>/dev/null || echo 0)
  ((size <= SMOLVM_MAX_IMAGE_BYTES)) || svm_die "the image archive has $size bytes, above SMOLVM_MAX_IMAGE_BYTES=$SMOLVM_MAX_IMAGE_BYTES"
}

# smolvm-lib.sh calls it for a bad argument.
svm_usage() { usage; }

# OpenChamber prints no address; the web UI is the fixed port with its password.
svm_web_url() { printf 'http://127.0.0.1:%s/\n' "$SVM_WEB_PORT"; }

svm_init
mapfile -t env_lines < <(guest_env)
SVM_WEB_CMD=(env "${env_lines[@]}" /usr/local/bin/yolo-entrypoint)

case ${1:-} in
  start)
    shift
    check_inputs
    # smolvm skips a host port that is in use (src/network/auto_ports.rs:13-19
    # at v1.40.6); OpenChamber then has no host address.
    if (: <>"/dev/tcp/127.0.0.1/$SVM_WEB_PORT") 2>/dev/null; then
      svm_die "127.0.0.1:$SVM_WEB_PORT is in use on the host; free it or set $SVM_WEB_PORT_VAR"
    fi
    create_args
    svm_cmd_start "$@"
    ;;
  stop) svm_cmd_stop ;;
  status) svm_cmd_status ;;
  login) svm_require_running; svm_exec_tty claude auth login ;;
  serve) shift; check_inputs; create_args; svm_cmd_serve "$@" ;;
  url) svm_cmd_url ;;
  *) usage ;;
esac
