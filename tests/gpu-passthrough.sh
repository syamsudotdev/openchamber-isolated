#!/bin/sh
# Single quotes keep literal compose values and stub scripts unexpanded.
# shellcheck disable=SC1003,SC2016
set -eu

root=$(CDPATH='' cd -- "$(dirname "$0")/.." && pwd)
temporary=$(mktemp -d)
trap 'rm -rf "$temporary"' EXIT HUP INT TERM

fail() {
  printf 'FAIL: %s\n' "$*" >&2
  exit 1
}

# Configuration: the device stays opt-in and limited to the render node.
grep -Fxq '    devices:' "$root/compose.yaml" || fail 'compose.yaml has no devices list'
grep -Fxq '      - ${OPENCODE_GPU_RENDER_NODE:-/dev/null}' "$root/compose.yaml" || fail 'compose.yaml has no opt-in render node entry'
! grep -v '^ *#' "$root/compose.yaml" | grep -Eq '/dev/dri|card[0-9]' || fail 'compose.yaml must not map a GPU device by default'
grep -Fxq '# OPENCODE_GPU_RENDER_NODE=/dev/dri/renderD128' "$root/.env.example" || fail '.env.example has no commented GPU setting'
! grep -Eq '^OPENCODE_GPU_RENDER_NODE=' "$root/.env.example" || fail '.env.example must leave GPU access off'
grep -Fxq '    mesa-vulkan-drivers \' "$root/Dockerfile" || fail 'Dockerfile does not install mesa-vulkan-drivers'
grep -Fq 'test -f /usr/share/vulkan/icd.d/radeon_icd.json' "$root/Dockerfile" || fail 'Dockerfile does not check the RADV ICD'

# Sysfs: rootless Docker with host networking drops binds under /sys, so the
# binds target /opt/host-sys and the image links /sys/dev and /sys/devices there.
grep -Fxq '# OPENCODE_GPU_SYSFS=/sys' "$root/.env.example" || fail '.env.example has no commented GPU sysfs setting'
! grep -Eq '^OPENCODE_GPU_SYSFS=' "$root/.env.example" || fail '.env.example must leave GPU sysfs off'
grep -Fxq 'COPY gpu-passthrough/sysfs/ /sys/' "$root/Dockerfile" || fail 'Dockerfile does not copy the sysfs links'
# Compose builds the stage with the links; the smolvm stage agent has none.
[ "$(sed -n 's/^      target: //p' "$root/compose.yaml")" = compose ] || fail 'compose.yaml must build the compose stage'
[ "$(awk '/^FROM / { stage = $NF } $0 == "COPY gpu-passthrough/sysfs/ /sys/" { print stage }' "$root/Dockerfile")" = compose ] \
  || fail 'only the compose stage may copy the sysfs links'
[ "$(readlink "$root/gpu-passthrough/sysfs/dev")" = ../opt/host-sys/dev ] || fail 'gpu-passthrough/sysfs/dev has the wrong target'
[ "$(readlink "$root/gpu-passthrough/sysfs/devices")" = ../opt/host-sys/devices ] || fail 'gpu-passthrough/sysfs/devices has the wrong target'
[ "$(cd "$root/gpu-passthrough/no-sysfs" && find . -mindepth 1 | sort | tr '\n' ' ')" = './dev ./dev/char ./dev/char/.gitkeep ./devices ./devices/.gitkeep ' ] \
  || fail 'gpu-passthrough/no-sysfs must contain only the empty bind sources'

# Interpolate ${NAME:-default} like Compose for the GPU entries only.
render_gpu() {
  awk '/OPENCODE_GPU_/ && !/^ *#/ {
    while (match($0, /\$\{[A-Z_]+:-[^}]*\}/)) {
      spec = substr($0, RSTART + 2, RLENGTH - 3)
      split(spec, part, ":-")
      value = (part[1] in ENVIRON && ENVIRON[part[1]] != "") ? ENVIRON[part[1]] : part[2]
      $0 = substr($0, 1, RSTART - 1) value substr($0, RSTART + RLENGTH)
    }
    print
  }' "$root/compose.yaml"
}
rendered_off=$(unset OPENCODE_GPU_RENDER_NODE OPENCODE_GPU_SYSFS; render_gpu)
[ "$rendered_off" = "$(printf '%s\n' \
  '      - /dev/null' \
  '      - ./gpu-passthrough/no-sysfs/dev/char:/opt/host-sys/dev/char:ro' \
  '      - ./gpu-passthrough/no-sysfs/devices:/opt/host-sys/devices:ro')" ] \
  || fail "unexpected GPU-off entries: $rendered_off"
rendered_on=$(OPENCODE_GPU_RENDER_NODE=/dev/dri/renderD128 OPENCODE_GPU_SYSFS=/sys render_gpu)
[ "$rendered_on" = "$(printf '%s\n' \
  '      - /dev/dri/renderD128' \
  '      - /sys/dev/char:/opt/host-sys/dev/char:ro' \
  '      - /sys/devices:/opt/host-sys/devices:ro')" ] \
  || fail "unexpected GPU-on entries: $rendered_on"
printf 'GPU off:\n%s\nGPU on:\n%s\n' "$rendered_off" "$rendered_on"

# Host installer: stub commands log their arguments.
mkdir -p "$temporary/bin"
for command in setfacl udevadm; do
  printf '#!/bin/sh\nprintf "%%s\\n" "%s $*" >> "$STUB_LOG"\n' "$command" > "$temporary/bin/$command"
done
printf '#!/bin/sh\necho "$STUB_UID"\n' > "$temporary/bin/id"
printf '#!/bin/sh\nprintf "%%s\\n" "# file: $2" "$STUB_ACL"\n' > "$temporary/bin/getfacl"
chmod +x "$temporary/bin/"*
export PATH="$temporary/bin:$PATH" STUB_LOG="$temporary/stub.log" STUB_UID=0 STUB_ACL='user:100999:rw-'
host="$temporary/host"
rule="$host/etc/udev/rules.d/99-openchamber-gpu.rules"

install_gpu() {
  : > "$STUB_LOG"
  GPU_PASSTHROUGH_ROOT="$host" bash "$root/gpu-passthrough/install.sh" "$@" > "$temporary/out" 2>&1
}

expect_install_failure() {
  message=$1
  shift
  if install_gpu "$@"; then
    fail "installer accepted: $*"
  fi
  grep -Fq "$message" "$temporary/out" || fail "missing message: $message"
  [ ! -s "$STUB_LOG" ] || fail "installer changed the host after a rejected check: $*"
  [ ! -e "$rule" ] || fail "installer wrote a rule after a rejected check: $*"
}

mkdir -p "$host/dev/dri"
expect_install_failure 'Usage: install.sh HOST_UID'
expect_install_failure 'HOST_UID must be a positive integer' 0
expect_install_failure 'HOST_UID must be a positive integer' 'u:1'
STUB_UID=1000 expect_install_failure 'Run this installer as root.' 100999
expect_install_failure '/dev/dri/renderD128 does not exist' 100999

# /dev/null is a character device that stands in for the render node.
ln -s /dev/null "$host/dev/dri/renderD128"
install_gpu 100999 || { cat "$temporary/out" >&2; fail 'installer rejected a valid host'; }
[ "$(cat "$rule")" = "$(printf '%s\n' \
  '# Managed by openchamber-isolated gpu-passthrough/install.sh.' \
  "SUBSYSTEM==\"drm\", KERNEL==\"renderD128\", RUN+=\"$temporary/bin/setfacl -m u:100999:rw \$env{DEVNAME}\"")" ] \
  || fail 'unexpected udev rule'
[ "$(stat -c %a "$rule")" = 644 ] || fail 'udev rule mode must be 644'
[ "$(cat "$STUB_LOG")" = "$(printf '%s\n' 'udevadm control --reload' "setfacl -m u:100999:rw $host/dev/dri/renderD128")" ] \
  || fail 'unexpected host commands'
[ -z "$(find "$host/etc/udev/rules.d" -name '.99-*')" ] || fail 'installer left a temporary rule file'
if STUB_ACL='user:100999:rw-	#effective:r--' install_gpu 100999; then
  fail 'installer accepted an ACL that the mask limits'
fi

# Container check: fixed renderer strings. The llvmpipe string is the observed
# Chromium 159 output with the Debian 13 lavapipe ICD and no GPU device.
printf '#!/bin/sh\nprintf "<html><head></head><body>RENDERER=%%s</body></html>\\n" "$STUB_RENDERER"\n' > "$temporary/bin/chrome"
chmod +x "$temporary/bin/chrome"

verify_gpu() {
  STUB_RENDERER=$1 GPU_PASSTHROUGH_ROOT="$host" CHROME_PATH="$temporary/bin/chrome" sh "$root/gpu-passthrough/verify.sh" > "$temporary/out" 2>&1
}

expect_verify_failure() {
  message=$1
  if verify_gpu 'ANGLE (AMD, RADV PHOENIX)'; then
    fail "verify accepted: $message"
  fi
  grep -Fq "$message" "$temporary/out" || { cat "$temporary/out" >&2; fail "missing message: $message"; }
}

# Container sysfs: the image links from the repository, and the bind targets
# under /opt/host-sys with the link layout of a host AMD render node. The link
# texts are fixed host values, so the test checks that they still resolve
# through /opt/host-sys.
expect_verify_failure '/sys/dev is missing. Rebuild the image'
mkdir -p "$host/sys" "$host/opt/host-sys/dev/char" "$host/opt/host-sys/devices"
cp -P "$root/gpu-passthrough/sysfs/dev" "$root/gpu-passthrough/sysfs/devices" "$host/sys/"
expect_verify_failure '/sys/dev/char/226:128 is missing. Set OPENCODE_GPU_SYSFS=/sys'
pci=$host/opt/host-sys/devices/pci0000:00/0000:00:08.1/0000:c5:00.0
mkdir -p "$pci/drm/renderD128"
ln -s ../../devices/pci0000:00/0000:00:08.1/0000:c5:00.0/drm/renderD128 "$host/opt/host-sys/dev/char/226:128"
ln -s ../../../0000:c5:00.0 "$pci/drm/renderD128/device"
ln -s ../../../../bus/pci "$pci/subsystem"
printf '%s\n' 'DRIVER=amdgpu' 'PCI_SLOT_NAME=0000:c5:00.0' > "$pci/uevent"
echo 0x1002 > "$pci/vendor"
echo 0x15bf > "$pci/device"
echo 0x1043 > "$pci/subsystem_vendor"
echo 0x1f63 > "$pci/subsystem_device"
[ "$(readlink -f "$host/sys/dev/char/226:128/device/vendor")" = "$pci/vendor" ] \
  || fail 'the /sys/dev link does not resolve to the PCI device through /opt/host-sys'
echo 0x8086 > "$pci/vendor"
expect_verify_failure 'not an AMD GPU (PCI vendor 0x8086'
echo 0x1002 > "$pci/vendor"
rm "$pci/subsystem_device"
expect_verify_failure 'subsystem_device is not readable'
echo 0x1f63 > "$pci/subsystem_device"

verify_gpu 'ANGLE (AMD, Vulkan 1.4.305 (AMD Radeon 780M Graphics (RADV PHOENIX) (0x000015BF)), radv)' \
  || { cat "$temporary/out" >&2; fail 'verify rejected the RADV renderer'; }
for renderer in \
  'ANGLE (Google, Vulkan 1.3.0 (SwiftShader Device (Subzero) (0x0000C0DE)), SwiftShader driver)' \
  'ANGLE (Mesa, Vulkan 1.4.305 (llvmpipe (LLVM 19.1.7 256 bits) (0x00000000)), llvmpipe)'; do
  if verify_gpu "$renderer"; then
    fail "verify accepted: $renderer"
  fi
  grep -Fq 'software renderer' "$temporary/out" || fail "verify did not report a software renderer: $renderer"
done
for renderer in \
  'none' \
  'ANGLE (Intel, Mesa Intel(R) Graphics (ADL GT2), OpenGL 4.6)'; do
  if verify_gpu "$renderer"; then
    fail "verify accepted: $renderer"
  fi
done
rm "$host/dev/dri/renderD128"
if verify_gpu 'ANGLE (AMD, RADV PHOENIX)'; then
  fail 'verify accepted a missing render node'
fi
grep -Fq '/dev/dri/renderD128 is missing' "$temporary/out" || fail 'verify did not name the missing render node'

echo 'PASS: gpu-passthrough tests'
