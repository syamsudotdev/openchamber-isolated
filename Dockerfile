FROM node:24-trixie-slim AS openchamber

# The Update versions workflow updates the OpenCode and OpenChamber pins.
# Each other tool installs its latest release unless a build argument selects an exact version.
ARG OPENCODE_VERSION=2.5.1
ARG OPENCHAMBER_VERSION=2.10.0
ARG PLAYWRIGHT_VERSION=latest
ARG UV_VERSION=latest
ARG RTK_VERSION=latest
ARG FFF_VERSION=latest
ARG GH_VERSION=latest
ARG GITLEAKS_VERSION=latest
ARG CLAUDE_VERSION=latest
ARG ACTIONLINT_VERSION=latest
ARG SOPS_VERSION=latest
ARG COSIGN_VERSION=latest
ARG MAESTRO_VERSION=latest
ARG TEMURIN_VERSION=latest
ARG TARGETARCH=amd64

RUN test "${TARGETARCH}" = amd64 \
  || { echo "This image supports linux/amd64 only." >&2; exit 1; }

ENV DEBIAN_FRONTEND=noninteractive

RUN apt-get update \
  && apt-get install -y --no-install-recommends \
    age \
    bash \
    ca-certificates \
    curl \
    git \
    jq \
    librsvg2-bin \
    mesa-vulkan-drivers \
    openssh-client \
    python3 \
    build-essential \
    ripgrep \
    shellcheck \
    unzip \
  && rm -rf /var/lib/apt/lists/*

RUN node -e 'const [major, minor] = process.versions.node.split(".").map(Number); if (major < 24 || (major === 24 && minor < 14)) { console.error("Node >=24.14.0 is required."); process.exit(1); }' \
  && npm install -g --allow-scripts=@opencode/cli,node-pty \
    "@opencode/cli@${OPENCODE_VERSION}" \
    "@openchamber/web@${OPENCHAMBER_VERSION}" \
    "playwright@${PLAYWRIGHT_VERSION}" \
  && npm cache clean --force \
  && mkdir -p /usr/local/share \
  && npm ls -g --depth=0 --json \
    | jq -r '.dependencies | to_entries[] | select(.key | IN("@opencode/cli", "@openchamber/web", "playwright")) | "\(.key) \(.value.version)"' \
    >> /usr/local/share/image-versions.txt \
  && test "$(wc -l < /usr/local/share/image-versions.txt)" -eq 3

ENV PLAYWRIGHT_BROWSERS_PATH=/opt/ms-playwright

# Install the Chromium build of the installed Playwright and its system libraries.
# This is the only browser build in the image.
RUN playwright install --with-deps chromium \
  && rm -rf /var/lib/apt/lists/* \
  && set -- /opt/ms-playwright/chromium-*/chrome-linux64/chrome \
  && test "$#" -eq 1 \
  && test -x "$1" \
  && ln -s "$1" /usr/local/bin/chromium \
  && printf 'chromium %s\n' "$(chromium --version)" >> /usr/local/share/image-versions.txt \
  && printf 'age %s\n' "$(dpkg-query -W -f='${Version}' age)" >> /usr/local/share/image-versions.txt \
  && printf 'shellcheck %s\n' "$(dpkg-query -W -f='${Version}' shellcheck)" >> /usr/local/share/image-versions.txt \
  && printf 'rsvg-convert %s\n' "$(dpkg-query -W -f='${Version}' librsvg2-bin)" >> /usr/local/share/image-versions.txt \
  && test -f /usr/share/vulkan/icd.d/radeon_icd.json \
  && printf 'mesa-vulkan-drivers %s\n' "$(dpkg-query -W -f='${Version}' mesa-vulkan-drivers)" >> /usr/local/share/image-versions.txt \
  && cat /usr/local/share/image-versions.txt

ENV CHROME_PATH=/usr/local/bin/chromium

COPY install-tools.sh /opt/bootstrap/install-tools.sh
RUN TARGETARCH="${TARGETARCH}" \
  CLAUDE_VERSION="${CLAUDE_VERSION}" \
  ACTIONLINT_VERSION="${ACTIONLINT_VERSION}" \
  SOPS_VERSION="${SOPS_VERSION}" \
  COSIGN_VERSION="${COSIGN_VERSION}" \
  MAESTRO_VERSION="${MAESTRO_VERSION}" \
  sh /opt/bootstrap/install-tools.sh \
  && rtk hook opencode --help

ENV JAVA_HOME=/opt/temurin-25
ENV ANDROID_HOME=/opt/android-sdk
ENV ANDROID_SDK_ROOT=/opt/android-sdk
ENV PATH="/opt/android-cli/bin:${JAVA_HOME}/bin:${ANDROID_HOME}/cmdline-tools/latest/bin:${ANDROID_HOME}/platform-tools:${ANDROID_HOME}/build-tools/37.0.0:${PATH}"

COPY install-android.sh /opt/bootstrap/install-android.sh
RUN TARGETARCH="${TARGETARCH}" sh /opt/bootstrap/install-android.sh \
  && chown -R node:node /opt/android-sdk

RUN mkdir -p \
    /workspace \
    /opt/bootstrap \
    /home/node/.config/opencode \
    /home/node/.config/openchamber \
    /home/node/.local/share/opencode \
    /home/node/.cache/opencode \
  && chown -R node:node \
    /workspace \
    /home/node

COPY bootstrap/opencode/ /opt/bootstrap/opencode/
COPY opencode.jsonc /opt/bootstrap/opencode/opencode.jsonc
COPY bootstrap/gradle/ /opt/bootstrap/gradle/
COPY entrypoint.sh /usr/local/bin/yolo-entrypoint

RUN chmod 0555 /usr/local/bin/yolo-entrypoint \
  && chown -R node:node /opt/bootstrap/opencode /opt/bootstrap/gradle

USER node
WORKDIR /workspace

ENV HOME=/home/node
ENV XDG_CONFIG_HOME=/home/node/.config
ENV XDG_DATA_HOME=/home/node/.local/share
ENV XDG_CACHE_HOME=/home/node/.cache
ENV LANG=C.UTF-8
ENV LC_ALL=C.UTF-8

ENV OPENCODE_CONFIG_DIR=/home/node/.config/opencode
ENV OPENCODE_CONFIG=/home/node/.config/opencode/opencode.jsonc
ENV OPENCODE_DATA_DIR=/home/node/.local/share/opencode

ENV OPENCHAMBER_DATA_DIR=/home/node/.config/openchamber
ENV OPENCHAMBER_OPENCODE_HOSTNAME=127.0.0.1

# The Claude Agent SDK labels requests sdk-ts when this is empty, and sdk-*
# labels use the 5-hour limit faster (anthropics/claude-code#97074).
ENV CLAUDE_CODE_ENTRYPOINT=opencode-claude

# An image rebuild updates Claude Code; the installed copy in /usr/local does
# not replace itself.
ENV DISABLE_AUTOUPDATER=1

EXPOSE 3000

ENTRYPOINT ["/usr/local/bin/yolo-entrypoint"]

# The Docker Compose image; compose.yaml builds this stage. It is the openchamber
# stage with the GPU sysfs links, which the smolvm image does not need.
FROM openchamber AS compose

# Optional GPU access: rootless Docker with network_mode: host mounts no sysfs
# and drops every bind mount under /sys (moby removeSysfs). libdrm finds the
# render node through /sys/dev/char, whose relative host links lead to
# /sys/devices, so these relative links point to the opt-in OPENCODE_GPU_SYSFS
# binds under /opt/host-sys. A real sysfs mount at /sys hides the links. RUN steps cannot see the image
# /sys under the build sysfs mount, so the check reads the build context and
# fails when a checkout without symlink support made the links regular files.
USER root
COPY gpu-passthrough/sysfs/ /sys/
RUN --mount=type=bind,source=gpu-passthrough/sysfs,target=/mnt/gpu-sysfs \
  test "$(readlink /mnt/gpu-sysfs/dev)" = ../opt/host-sys/dev \
  && test "$(readlink /mnt/gpu-sysfs/devices)" = ../opt/host-sys/devices \
  && mkdir -p /opt/host-sys/dev/char /opt/host-sys/devices
USER node

# The smolvm image of scripts/openchamber-smolvm.sh. Keep this stage last,
# because `docker build` without --target builds the last stage; CI selects openchamber.
FROM openchamber AS agent

# The user agent with UID 1000 and home /home/agent; scripts/openchamber-smolvm.sh
# mounts the home folder there. The link keeps the /home/node paths in the
# bundled configuration valid.
USER root
RUN usermod --login agent --home /home/agent --move-home node \
  && groupmod --new-name agent node \
  && ln -s /home/agent /home/node

USER agent

ENV HOME=/home/agent
ENV XDG_CONFIG_HOME=/home/agent/.config
ENV XDG_DATA_HOME=/home/agent/.local/share
ENV XDG_CACHE_HOME=/home/agent/.cache
ENV OPENCODE_CONFIG_DIR=/home/agent/.config/opencode
ENV OPENCODE_CONFIG=/home/agent/.config/opencode/opencode.jsonc
ENV OPENCODE_DATA_DIR=/home/agent/.local/share/opencode
ENV OPENCHAMBER_DATA_DIR=/home/agent/.config/openchamber
ENV NPM_CONFIG_CACHE=/home/agent/.cache/npm

# The image trust bundle. README.md, "Guest Trust", says how the guard CA reaches the machine.
ENV SSL_CERT_FILE=/etc/ssl/certs/ca-certificates.crt
ENV CURL_CA_BUNDLE=/etc/ssl/certs/ca-certificates.crt
ENV REQUESTS_CA_BUNDLE=/etc/ssl/certs/ca-certificates.crt
ENV NODE_EXTRA_CA_CERTS=/etc/ssl/certs/ca-certificates.crt

# scripts/openchamber-smolvm.sh runs yolo-entrypoint with `smolvm machine exec`.
