#!/usr/bin/env bash
# Checks the adb Unix-socket bridge without a VM: an adb client that reaches
# the adb server only through a Unix socket, as the guest does through
# `smolvm machine create --mount-socket` (README "ADB Over a Unix Socket").
#
#   bash tests/adb-socket-bridge.sh        uses adb from PATH, or ADB=/path/to/adb
#
# It needs a real adb (Android platform-tools); it starts its own adb servers
# with a temporary HOME and stops them at the end. It does not touch a server
# on TCP port 5037 and does not need a device.
set -euo pipefail

adb=${ADB:-$(command -v adb || true)}
[[ -x $adb ]] || { printf 'FAIL: no adb; put platform-tools on PATH or set ADB\n' >&2; exit 1; }

work=$(mktemp -d)
checks=0
cleanup() {
  local p cmd
  for p in /proc/[0-9]*; do
    cmd=$(tr '\0' ' ' <"$p/cmdline" 2>/dev/null || true)
    case $cmd in *"$work"*) kill "${p#/proc/}" 2>/dev/null || true ;; esac
  done
  chmod -R u+w "$work" 2>/dev/null || true
  rm -rf "$work"
}
trap cleanup EXIT
fail() { printf 'FAIL: %s\n' "$*" >&2; exit 1; }
pass() { checks=$((checks + 1)); printf 'ok: %s\n' "$*"; }

mkdir -p "$work/home" "$work/run"
sock=$work/run/adb.sock
# adb keeps its key in HOME and writes its server log to TMPDIR.
export HOME=$work/home TMPDIR=$work

# Socket inodes of the TCP listeners (state 0A) on any port.
tcp_listen_inodes() { awk 'NR > 1 && $4 == "0A" { print $10 }' /proc/net/tcp /proc/net/tcp6 | sort -u; }
# Socket inodes that the process $1 holds open.
socket_inodes() {
  local fd
  for fd in /proc/"$1"/fd/*; do
    readlink "$fd" 2>/dev/null || true
  done | sed -n 's/^socket:\[\([0-9]*\)\]$/\1/p' | sort -u
}
# PIDs of adb servers that listen on the socket of this test.
server_pids() {
  local p cmd
  for p in /proc/[0-9]*; do
    cmd=$(tr '\0' ' ' <"$p/cmdline" 2>/dev/null || true)
    case $cmd in *"localfilesystem:$sock"*server*) printf '%s\n' "${p#/proc/}" ;; esac
  done
}

# The host side: an adb server that listens on the Unix socket only.
ADB_TRACE=adb "$adb" -L "localfilesystem:$sock" server nodaemon >"$work/server.log" 2>&1 &
server=$!
for ((i = 0; i < 100; i++)); do [[ -S $sock ]] && break; sleep 0.1; done
[[ -S $sock ]] || { cat "$work/server.log" >&2; fail "the adb server made no socket at $sock"; }

# 1. The client reaches that server through the socket.
out=$(ADB_SERVER_SOCKET="localfilesystem:$sock" timeout 20 "$adb" devices 2>&1) || fail "adb devices over the socket failed: $out"
[[ $out == 'List of devices attached'* ]] || fail "unexpected adb devices output: $out"
grep -q 'Sending device list' "$work/server.log" || fail 'the server log has no "Sending device list" line; the request did not reach the socket server'
[[ $(server_pids) == "$server" ]] || fail "expected only the server $server on the socket, found: $(server_pids | tr '\n' ' ')"
pass 'adb devices reaches the server through localfilesystem:<socket>'

# 2. The server holds no TCP listening socket, so the guest needs no CIDR line
#    and host loopback stays closed.
open=$(comm -12 <(socket_inodes "$server") <(tcp_listen_inodes))
[[ -z $open ]] || fail "the adb server listens on TCP (socket inodes $open)"
[[ -n $(socket_inodes "$server") ]] || fail "no socket inodes found for the server $server"
pass 'the socket server has no TCP listener'

# 3. Server down, socket folder not writable for the client (the guest
#    mount point): the client fails and starts no server of its own.
kill "$server"
wait "$server" 2>/dev/null || true
chmod 555 "$work/run"
if out=$(ADB_SERVER_SOCKET="localfilesystem:$sock" timeout 20 "$adb" devices 2>&1); then
  fail "adb devices succeeded with the server down: $out"
fi
sleep 0.5
[[ -z $(server_pids) ]] || fail "the client started its own server: $(server_pids | tr '\n' ' ')"
pass 'with the server down the client fails and starts no server'

printf 'PASS: %s checks (%s)\n' "$checks" "$("$adb" version | sed -n 2p)"
