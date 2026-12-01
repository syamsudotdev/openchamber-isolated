#!/bin/sh
# Check from inside the container that Chromium WebGL renders on the host AMD GPU.
# Run in the container: sh gpu-passthrough/verify.sh
set -eu

# GPU_PASSTHROUGH_ROOT prefixes /dev and /sys for isolated tests only.
root=${GPU_PASSTHROUGH_ROOT:-}
node=$root/dev/dri/renderD128
sysfs=$root/sys/dev/char/226:128
chrome=${CHROME_PATH:-chromium}

fail() {
    printf 'FAIL: %s\n' "$*" >&2
    exit 1
}

[ -c "$node" ] || fail "/dev/dri/renderD128 is missing. Set OPENCODE_GPU_RENDER_NODE in .env and recreate the container."
[ -r "$node" ] && [ -w "$node" ] || fail "/dev/dri/renderD128 is not readable and writable. Run gpu-passthrough/install.sh on the host."

# libdrm drmGetDevices2 skips a render node without these sysfs entries, and
# RADV then reports no physical device.
[ -d "$root/sys/dev" ] || fail "/sys/dev is missing. Rebuild the image, which links /sys/dev to /opt/host-sys/dev, and recreate the container."
[ -e "$sysfs/device/drm" ] || fail "/sys/dev/char/226:128 is missing. Set OPENCODE_GPU_SYSFS=/sys in .env and recreate the container."
case $(readlink "$sysfs/device/subsystem") in
    */pci) ;;
    *) fail '/sys/dev/char/226:128/device/subsystem does not name the PCI bus.' ;;
esac
pci=$(readlink -f "$sysfs/device") || fail '/sys/dev/char/226:128/device does not resolve.'
for file in uevent vendor device subsystem_vendor subsystem_device; do
    [ -r "$pci/$file" ] || fail "$pci/$file is not readable. libdrm cannot read the PCI information."
done
grep -q '^PCI_SLOT_NAME=' "$pci/uevent" || fail "$pci/uevent has no PCI_SLOT_NAME."
vendor=$(cat "$pci/vendor")
printf 'sysfs: /sys/dev/char/226:128/device -> %s (vendor %s)\n' "${pci#"$root"}" "$vendor"
[ "$vendor" = 0x1002 ] || fail "The render node is not an AMD GPU (PCI vendor $vendor, expected 0x1002)."

page='data:text/html,<body><script>const g=document.createElement("canvas").getContext("webgl");const e=g&&g.getExtension("WEBGL_debug_renderer_info");document.body.textContent="RENDERER="+(e?g.getParameter(e.UNMASKED_RENDERER_WEBGL):"none")</script></body>'
dom=$(timeout 60 "$chrome" --headless --no-sandbox --use-angle=vulkan --ignore-gpu-blocklist --dump-dom "$page" 2>/dev/null) \
    || fail 'Chromium did not finish within 60 seconds.'
renderer=$(printf '%s\n' "$dom" | sed -n 's/.*RENDERER=\([^<]*\)<.*/\1/p')
printf 'UNMASKED_RENDERER_WEBGL: %s\n' "$renderer"

case $renderer in
    '' | none) fail 'WebGL is unavailable.' ;;
    *SwiftShader* | *llvmpipe* | *lavapipe*) fail 'WebGL uses a software renderer.' ;;
    *RADV* | *AMD*) echo 'PASS: WebGL uses the AMD GPU through RADV.' ;;
    *) fail 'WebGL does not use the AMD GPU.' ;;
esac
