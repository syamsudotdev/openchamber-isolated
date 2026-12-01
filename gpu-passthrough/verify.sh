#!/bin/sh
# Check from inside the container that Chromium WebGL renders on the host AMD GPU.
# Run in the container: sh gpu-passthrough/verify.sh
set -eu

# GPU_PASSTHROUGH_ROOT prefixes /dev for isolated tests only.
node=${GPU_PASSTHROUGH_ROOT:-}/dev/dri/renderD128
chrome=${CHROME_PATH:-chromium}

fail() {
    printf 'FAIL: %s\n' "$*" >&2
    exit 1
}

[ -c "$node" ] || fail "/dev/dri/renderD128 is missing. Set OPENCODE_GPU_RENDER_NODE in .env and recreate the container."
[ -r "$node" ] && [ -w "$node" ] || fail "/dev/dri/renderD128 is not readable and writable. Run gpu-passthrough/install.sh on the host."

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
