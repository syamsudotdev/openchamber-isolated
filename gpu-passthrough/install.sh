#!/usr/bin/bash
# Give the container user read/write access to the host GPU render node.
# Run on the host as root: gpu-passthrough/install.sh HOST_UID
# HOST_UID is the host UID of container user node (README "UID/GID Mapping Setup").
set -euo pipefail

# GPU_PASSTHROUGH_ROOT prefixes /dev and /etc for isolated tests only.
root=${GPU_PASSTHROUGH_ROOT:-}
node=/dev/dri/renderD128
rule=/etc/udev/rules.d/99-openchamber-gpu.rules

fail() {
    printf 'ERROR: %s\n' "$*" >&2
    exit 1
}

(( $# == 1 )) || fail 'Usage: install.sh HOST_UID. Calculate HOST_UID with README "UID/GID Mapping Setup", for example 100999.'
host_uid=$1
[[ $host_uid =~ ^[1-9][0-9]*$ ]] || fail "HOST_UID must be a positive integer: $host_uid"
[[ $(id -u) == 0 ]] || fail 'Run this installer as root.'
[[ -c $root$node ]] || fail "$node does not exist or is not a character device. Do not set OPENCODE_GPU_RENDER_NODE on this host."
setfacl=$(command -v setfacl) || fail 'setfacl is missing. Install the acl package.'
command -v getfacl >/dev/null || fail 'getfacl is missing. Install the acl package.'
command -v udevadm >/dev/null || fail 'udevadm is missing.'

# The rule sorts after 73-seat-late.rules, so its RUN entry runs after the
# uaccess builtin, which can remove other user ACL entries on device events.
install -d -m 0755 "$root${rule%/*}"
tmp=$(mktemp "$root${rule%/*}/.99-openchamber-gpu.rules.XXXXXX")
trap 'rm -f "$tmp"' EXIT
printf '%s\n' \
    '# Managed by openchamber-isolated gpu-passthrough/install.sh.' \
    "SUBSYSTEM==\"drm\", KERNEL==\"renderD128\", RUN+=\"$setfacl -m u:$host_uid:rw \$env{DEVNAME}\"" \
    > "$tmp"
chmod 0644 "$tmp"
mv -f "$tmp" "$root$rule"
trap - EXIT
udevadm control --reload

setfacl -m "u:$host_uid:rw" "$root$node"
getfacl -p "$root$node" | grep -qx "user:$host_uid:rw-" \
    || fail "The ACL entry user:$host_uid:rw- is missing or limited by the ACL mask on $node."

echo "Installed $rule and gave UID $host_uid read/write access to $node."
echo 'Set OPENCODE_GPU_RENDER_NODE=/dev/dri/renderD128 in .env, then recreate the container.'
