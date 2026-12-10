# Isolated OpenChamber

Isolated OpenChamber runs OpenChamber and OpenCode in one of two ways:

- **smolvm:** a [smolvm](https://github.com/smol-machines/smolvm) microVM, a small virtual machine with its own kernel, behind [smolvm-guard](https://github.com/syamsudotdev/smolvm-guard), a host egress guard that decides each network flow of the machine. Docker builds the image; smolvm boots the saved image archive. The guard and the shared runner library `scripts/smolvm-lib.sh` come from the `smolvm-guard/` submodule at a pinned commit. `scripts/openchamber-smolvm.sh` is the thin OpenChamber part.
- **Docker Compose:** a restricted Docker container with a read-only root file system and limited Linux permissions. See [Run with Docker Compose](#run-with-docker-compose).

Both ways are supported. [Migrate from Docker Compose](#migrate-from-docker-compose) copies the data of a Compose setup into the smolvm state folder. [Unverified Statements](#unverified-statements) lists what no test or run has confirmed; the [VM journey](#vm-journey) has not run yet.

## Features

- Runs OpenChamber and OpenCode in one smolvm machine with its own kernel.
- smolvm-guard decides every TCP flow that the machine opens, from an allow list on the host. It denies SSH and every host that is not on the list.
- The GitHub token stays on the host: the guard adds it to the requests for the repositories that you name.
- The web UI listens on host `127.0.0.1:3000` and `[::1]:3000` only. A Cloudflare tunnel on the host can publish it.
- The home folder and the Android SDK are host folders. They survive machine deletion and a new image.
- adb and usbmux reach the host only through Unix sockets. The guard keeps host loopback closed.
- The Compose container uses a read-only root file system, drops all Linux capabilities, prevents privilege escalation, and limits CPU, memory, and process use.

## Requirements

For smolvm:

- A Linux x86-64 host with read and write access to `/dev/kvm` (for example, membership in the `kvm` group).
- smolvm 1.40.6 on `PATH`.
- Docker with BuildKit to build the image. Another builder can replace Docker if it supports `RUN --mount` and writes a `docker save` or OCI archive.
- Rust (cargo) to build the guard. `smolvm-guard/rust-toolchain.toml` selects the Rust version.
- bash 5.1 or later for `scripts/openchamber-smolvm.sh serve`.
- git, for the `smolvm-guard/` submodule.
- Optional: nested KVM for the Android emulator ([Android Emulator](#android-emulator-and-nested-virtualization)), the Android platform-tools on the host for [ADB](#adb-over-a-unix-socket), and the usbmux relay for [iOS devices](#ios-signing-and-device-access).

For Docker Compose: Docker Engine and Docker Compose. Use a Linux host for the documented [user-namespace procedure](#uidgid-mapping-setup).

The image supports `linux/amd64` only. The build rejects other architectures before tool downloads.

## Build the Image

Run these commands from this repository root:

```bash
git submodule update --init
state=~/.local/state/openchamber-smolvm
mkdir -p "$state"
docker build --platform linux/amd64 -t openchamber-isolated:smolvm .
docker save openchamber-isolated:smolvm -o "$state/openchamber.tar"
```

Without `--target`, `docker build` builds the last stage, `agent`: the `openchamber` stage with the user `agent` (UID 1000, home `/home/agent`). The link `/home/node` points to `/home/agent`, so the `/home/node` paths of the bundled configuration stay valid.

smolvm boots a `docker save` or OCI archive given as `--image ./file.tar`. `machine create` stores the image by content hash, so a changed archive does not apply to an existing machine (smolvm v1.40.6 `src/cli/machine.rs:6243-6260`). To use a new image, run `stop`, then `smolvm machine delete --name openchamber --force`, then `start`. The home folder, the Android SDK folder, and the project are host folders, so they stay.

A workflow run that updates a pin also uploads a built image; see [Download the Image](#download-the-image).

### Image Size

smolvm refuses a local archive larger than 8 GiB unless `--max-image-size` or `SMOLVM_MAX_IMAGE_BYTES` sets a higher limit (smolvm v1.40.6 `src/cli/machine.rs:675-677`, `src/util.rs:151-179`). The size of the image was measured in a running container of the `openchamber` stage (`@openchamber/web` 2.9.0, `@opencode/cli` 2.4.5, Playwright 1.65.2):

| Part | Command | Bytes |
| --- | --- | --- |
| Root file system without mounts | `du -sxB1 /` | 4,944,687,104 |
| Image SDK packages: `cmdline-tools`, `platform-tools`, `platforms/android-36`, `build-tools/37.0.0` | `du -sB1` of each | 516,063,232 |
| Sum | 4,944,687,104 + 516,063,232 | 5,460,750,336 (5,460,750,336 / 1,073,741,824 = approximately 5.1 GiB) |

The archive size itself is Unknown until you build it; `stat -c %s "$state/openchamber.tar"` shows it. The script exports `SMOLVM_MAX_IMAGE_BYTES=10737418240` (10 GiB), passes the same value as `--max-image-size` to `machine create`, and refuses a larger archive before any smolvm call. The exported variable also reaches the seed run. Set `SMOLVM_MAX_IMAGE_BYTES` to change the limit.

## One-Time Setup

Run these commands from this repository root:

```bash
cargo build --release --locked --manifest-path smolvm-guard/Cargo.toml
state=~/.local/state/openchamber-smolvm
mkdir -p "$state/guard" "$state/adb"
cp openchamber-guard.example.toml "$state/guard/guard.toml"
cp -r smolvm-guard/allow.example.d "$state/guard/allow.d"   # then delete the parts you do not need
cp allow.example.d/60-opencode.txt "$state/guard/allow.d/"
```

Then:

1. Edit `$state/guard/guard.toml`. Replace `<owner>/<repo>` with your repositories and create `$state/guard/github.token` (mode 0600), or replace both `[[key]]` tables with `key = []`. See [Network Access](#network-access).
2. Create the UI password file ([UI Password](#ui-password)).
3. Optional: start the host adb server on `$state/adb/adb.sock` ([ADB Over a Unix Socket](#adb-over-a-unix-socket)).

## UI Password

OpenChamber asks for the UI password. Write it to a file with mode 0600:

```bash
state=~/.local/state/openchamber-smolvm
mkdir -p "$state/secrets" && chmod 700 "$state/secrets"
(umask 077 && read -rs pw && printf '%s\n' "$pw" >"$state/secrets/ui-password")
```

`start` and `serve` refuse to start when `secrets/ui-password` is missing, or when a file in `secrets/` has another mode than 0600. The machine mounts `secrets/` read-only at `/opt/openchamber-secrets`, with the owner `agent` (`:ro:uid=1000,gid=1000`). `serve` gives OpenChamber only the path, `OPENCHAMBER_UI_PASSWORD_FILE=/opt/openchamber-secrets/ui-password`. `entrypoint.sh` reads the file into `OPENCHAMBER_UI_PASSWORD`, so the value is not in a host process argument and not in the journal. Every process in the machine can read the file and the environment of OpenChamber, as with Compose. Do not use a password that you use elsewhere.

For the Figma MCP server, put the key in `secrets/figma-api-key` (mode 0600). `serve` then sets `FIGMA_API_KEY_FILE`, and `entrypoint.sh` reads it into `FIGMA_API_KEY`.

## Run OpenChamber

`scripts/openchamber-smolvm.sh` starts the guard and then the machine, so the current `allow.d/*.txt` parts merge at every start:

```bash
scripts/openchamber-smolvm.sh start [--project DIR]   # guard (restarted), then machine
scripts/openchamber-smolvm.sh login                   # claude auth login in the machine
scripts/openchamber-smolvm.sh status
scripts/openchamber-smolvm.sh stop                    # machine, then guard
scripts/openchamber-smolvm.sh serve [--project DIR]   # start, then OpenChamber; the systemd main process
scripts/openchamber-smolvm.sh url                     # the web UI address
```

The project folder is `/workspace` in the machine. For the first run, use `start`, then `login`, then `stop`, then `serve` or the [systemd service](#run-as-a-systemd-user-service). `start` and `stop` refuse while `serve` runs. Use `systemctl --user stop openchamber-smolvm` for the service. To open a shell in a running machine, run `smolvm machine exec --name openchamber -it -- bash`.

The script reads these variables:

| Variable | Default | Use |
| --- | --- | --- |
| `OPENCHAMBER_SMOLVM_HOME` | `~/.local/state/openchamber-smolvm` | The state directory |
| `OPENCHAMBER_SMOLVM_IMAGE` | `$state/openchamber.tar` | The image archive |
| `SMOLVM_GUARD_REPO` | `smolvm-guard` | The smolvm-guard checkout with `scripts/smolvm-lib.sh` |
| `SMOLVM_GUARD_BIN` | `smolvm-guard/target/release/smolvm-guard` | The guard binary |
| `OPENCHAMBER_SMOLVM_NAME` | `openchamber` | The machine name |
| `OPENCHAMBER_SMOLVM_ADDR` | `127.0.0.1:43125` | The guard address; `guard.toml` must have the same `listen` line |
| `OPENCHAMBER_SMOLVM_WEB_PORT` | `3000` | The web UI port, on the host and in the machine |
| `OPENCHAMBER_SMOLVM_CPUS` | `12` | The vCPUs of a new machine |
| `OPENCHAMBER_SMOLVM_MEM` | `20480` | The memory of a new machine, in MiB |
| `OPENCHAMBER_SMOLVM_KVM` | `/dev/kvm` | The KVM device that the preflight checks |
| `OPENCHAMBER_SMOLVM_NESTED` | `1` | `0` creates the machine without `--nested` |
| `OPENCHAMBER_SMOLVM_GPU` | `0` | `1` creates the machine with `--gpu` ([Optional GPU Access](#optional-gpu-access)) |
| `OPENCHAMBER_SMOLVM_IOS_SIGNING` | `$state/ios-signing` | The iOS signing folder |
| `OPENCHAMBER_SMOLVM_ADB_SOCKET` | `$state/adb/adb.sock` | The host adb server socket |
| `OPENCHAMBER_SMOLVM_USBMUX_SOCKET` | `~/.local/share/usbmux-relay/usbmuxd` | The host usbmux relay socket |
| `SMOLVM_MAX_IMAGE_BYTES` | `10737418240` | The largest image archive ([Image Size](#image-size)) |

### What `start` and `serve` Do

1. Preflight, before any smolvm call: `secrets/ui-password` and the 0600 modes, the archive size, and a free host port 3000. smolvm skips a host port that is in use without an error (smolvm v1.40.6 `src/network/auto_ports.rs:13-19`), so the script checks it first. Then the preflight of `smolvm-lib.sh`: `smolvm`, the guard binary, `guard.toml` with its fixed lines, `allow.d/`, the image archive, `/dev/kvm`, and no `SMOLVM_PUBLISH_ADDR`.
2. The guard restarts and merges `allow.d/`. The script prints the entry count of each part. A bad line stops the start, and smolvm is not called.
3. Seed, once: when `$state/home` or `$state/android-sdk` does not exist, one `smolvm machine run` without network copies the image's `/home/agent` and `/opt/android-sdk` into them. A later start does not seed or overwrite an existing folder.
4. The machine is created once, with these flags in addition to the ones of `smolvm-lib.sh` (`--net --net-backend virtio-net --auto-ports`, the CPUs and memory, the guard CA, the project, the two seeded folders, and the CA mount):
   - `--auto-ports-exclude 5037`, so a guest adb server never takes host port 5037.
   - `--max-image-size 10737418240`.
   - `-v $state/secrets:/opt/openchamber-secrets:ro:uid=1000,gid=1000` and `-v $state/ios-signing:/opt/ios-signing:ro:uid=1000,gid=1000`. A read-only mount takes the owner option after the mode (smolvm v1.40.6 `src/data/storage.rs:218-311`); `:ro,uid=...` is rejected.
   - `--mount-socket $state/adb/adb.sock:/run/host-adb/adb.sock` and `--mount-socket ~/.local/share/usbmux-relay/usbmuxd:/run/usbmux-relay/usbmuxd`.
   - `--nested`, unless `OPENCHAMBER_SMOLVM_NESTED=0`, and `--gpu` when `OPENCHAMBER_SMOLVM_GPU=1`.
5. The machine starts with `--mediated-egress --egress-interceptor 127.0.0.1:43125`.
6. `serve` only: it runs `/usr/local/bin/yolo-entrypoint` with `smolvm machine exec -w /workspace`, with these variables (paths only): `OPENCHAMBER_PORT`, `ADB_SERVER_SOCKET=localfilesystem:/run/host-adb/adb.sock`, `USBMUXD_SOCKET_ADDRESS=UNIX:/run/usbmux-relay/usbmuxd`, `OPENCHAMBER_UI_PASSWORD_FILE`, and `FIGMA_API_KEY_FILE` when the key file exists. It waits until `127.0.0.1:3000` answers, writes `http://127.0.0.1:3000/` to `run/web.url`, and then waits on the guard and OpenChamber. When one of them ends, it stops the machine, then the guard, and exits 1.

The mounts are fixed when the machine is created. smolvm has no `--mount-socket` on `machine start` (smolvm v1.40.6 `src/cli/machine.rs:236-303`, `:5982-5983`). A machine with another layout or another project is refused with the `smolvm machine delete` command to run.

## Run as a systemd User Service

`openchamber-smolvm.service.example` runs `openchamber-smolvm.sh serve` as the main process (`Type=exec`). `openchamber-tunnel.service.example` runs the Cloudflare tunnel on the host with `cf tunnels run ${CLOUDFLARE_TUNNEL_ID}`, as `openchamber.service.example` does for [Compose](#compose-systemd-user-service). Do not run both tunnel units at the same time. The tunnel unit has `BindsTo=openchamber-smolvm.service`, so it stops when OpenChamber stops, and `WantedBy=openchamber-smolvm.service`, so it starts with it. The tunnel ingress configuration is not in this repository; it must point to `http://localhost:3000`.

- **Failure:** `serve` stops the machine and the guard and exits 1 when the guard or OpenChamber ends. `Restart=on-failure` starts it again after 5 s. More than 5 starts in 10 minutes stop the restarts.
- **Stop:** `KillMode=mixed` sends SIGTERM to `serve` only. `serve` stops the machine while the guard still runs, then the guard, and exits 0. `TimeoutStopSec=60`.

Install (edit the paths in both units first: the repository, the project folder, the `PATH` that holds `smolvm` and `cf`, and the tunnel ID):

```bash
mkdir -p ~/.config/systemd/user
cp openchamber-smolvm.service.example ~/.config/systemd/user/openchamber-smolvm.service
cp openchamber-tunnel.service.example ~/.config/systemd/user/openchamber-tunnel.service
systemctl --user daemon-reload
systemctl --user enable openchamber-tunnel
systemctl --user enable --now openchamber-smolvm
sudo loginctl enable-linger "$USER"   # start at boot, and keep running after logout
journalctl --user -u openchamber-smolvm -f
scripts/openchamber-smolvm.sh url
```

## Data Persistence

| Mount | Host | Guest | Mode |
| --- | --- | --- | --- |
| Project | `--project DIR` (default: the current folder) | `/workspace` | read-write |
| Home folder: OpenCode configuration and data, OpenChamber settings, the Claude and `gh` logins, Gradle, caches | `$state/home` (0700), seeded once from the image | `/home/agent` (`uid=1000,gid=1000`) | read-write |
| Android SDK | `$state/android-sdk`, seeded once from the image | `/opt/android-sdk` (`uid=1000,gid=1000`) | read-write |
| Secrets | `$state/secrets` | `/opt/openchamber-secrets` (`uid=1000,gid=1000`) | read-only |
| iOS signing | `$state/ios-signing` | `/opt/ios-signing` (`uid=1000,gid=1000`) | read-only |
| Guard CA | `$state/trust/ca.pem` (a copy) | `/opt/smolvm-guard/ca.pem` | read-only |
| adb socket | `$state/adb/adb.sock` | `/run/host-adb/adb.sock` | socket |
| usbmux socket | `~/.local/share/usbmux-relay/usbmuxd` | `/run/usbmux-relay/usbmuxd` | socket |

The home and SDK folders take the place of the Compose volumes `opencode-home` and `android-sdk`. An existing folder hides the image's later changes to `/home/agent` and `/opt/android-sdk`. To take the image SDK again, stop, delete the machine, move `$state/android-sdk` away, and start. Files outside these mounts are in the machine's container overlay. They survive `machine stop` and are lost at `machine delete`.

The state directory also holds `guard/` (`guard.toml`, `allow.d/`, `token`, the guard CA, and `guard.jsonl`, the decision log; host only) and `run/` (process IDs, the guard's stderr, the project and the mount layout of the machine, and the web UI address).

## Network Access

The guard decides every TCP flow that the machine opens, from the allow list parts in `$state/guard/allow.d/`. `smolvm-guard/allow.example.d/` is the template; `smolvm-guard/README.md`, "Allow list directory", gives the format and the merge rules. This repository adds `allow.example.d/60-opencode.txt` with `opencode.ai`, `models.dev`, `mcp.atlassian.com`, and `unpkg.com`. OpenCode also needs `registry.npmjs.org` (`20-javascript.txt`) for its plugins and `npx`, and the model and MCP hosts of `50-ai-and-mcp.txt`. A part that you add or delete applies at the next `start`. The hosts of the Atlassian MCP sign-in, the `openai` provider sign-in, the web search provider, and OpenChamber updates are Unknown; the VM journey finds them in `guard.jsonl` (`"reason":"not_allowed"`).

- **Claude subscription mode:** `openchamber-guard.example.toml` binds no key to `api.anthropic.com`, so the guard splices `api.anthropic.com`, `claude.ai`, and `platform.claude.com`, and the `claude auth login` of the claude-agent provider stays in the machine (`smolvm-guard/README.md`, "Claude subscription mode").
- **GitHub over https:** git over SSH is denied. Use https remotes. The two `[[key]]` tables let the guard add the token from `github.token` for the paths that you list (`smolvm-guard/README.md`, "GitHub over https").
- **Web UI:** `--auto-ports` publishes each guest listener on host `127.0.0.1` and `[::1]` only, with the same port number. The forwarded connection does not pass the guard. It also publishes every other guest listener on port 1024 or higher within about 1 s, for example the OpenCode server that OpenChamber starts (its port is Unknown). `--auto-ports-exclude 5037` keeps port 5037 off the host.

### Guest Trust

`--extra-ca-roots` puts the guard CA into `/run/smolvm/ca-bundle.pem` and sets `SSL_CERT_FILE`, `NODE_EXTRA_CA_CERTS`, `GIT_SSL_CAINFO`, and similar variables. The image also sets `SSL_CERT_FILE` and `NODE_EXTRA_CA_CERTS` to the Debian bundle; which value a `machine exec` process gets is Unknown (VM journey row 15). The guard terminates TLS only for the key-bound GitHub hosts, so only git and `gh` need the guard CA. The read-only CA mount is the fallback: `git config --global http.sslCAInfo /opt/smolvm-guard/ca.pem`.

## ADB Over a Unix Socket

The machine reaches the host adb server only through a Unix socket. `machine create --mount-socket $state/adb/adb.sock:/run/host-adb/adb.sock` makes the host socket a socket in the guest, and `serve` sets `ADB_SERVER_SOCKET=localfilesystem:/run/host-adb/adb.sock` for OpenChamber and its tools. The allow list has no CIDR line: adb has no SNI, so a guest flow to the host adb server through the gateway `100.96.0.1` needs a line `100.96.0.1/32`, and that line opens every host loopback port. Without it, the guard denies such a flow.

smolvm facts (v1.40.6): the guest path is a socket node that the guest agent binds and mounts, owner root, mode 0777 (`crates/smolvm-agent/src/publish_socket.rs:212-330`). Each guest connection opens a new connection to the host path, and smolvm does not check the host path at create or start (`src/agent/launcher.rs:2160-2195`; libkrun `src/devices/src/virtio/vsock/unix.rs:440-462`). So the host server can start after the machine, and a restarted server is reached by new connections.

**Host side, option A (tested without a VM):** run the host adb server on the socket. One adb server owns the USB devices, so host commands use the same socket:

```bash
sock=~/.local/state/openchamber-smolvm/adb/adb.sock
adb kill-server
adb -L "localfilesystem:$sock" start-server
export ADB_SERVER_SOCKET="localfilesystem:$sock"   # also in your host shell profile
adb devices
```

The socket has mode 0755 for the host user, so other host users cannot connect. Android Studio support for `ADB_SERVER_SOCKET` is Unknown.

**Host side, option B (not tested):** keep the host server on TCP port 5037 and bridge the socket with `socat`, as the usbmux relay does:

```bash
socat "UNIX-LISTEN:$HOME/.local/state/openchamber-smolvm/adb/adb.sock,fork,mode=600,unlink-early" TCP:127.0.0.1:5037
```

The adb client starts its own server when it cannot reach one, and no variable or flag turns this off (AOSP `packages/modules/adb` `client/adb_client.cpp:238-283`). A guest server without devices would then hide the host server. The client cannot do this when it cannot replace the socket path; in the guest the path is a mounted node (VM journey row 14).

`tests/adb-socket-bridge.sh` checks option A with the real `adb` of platform-tools 37.0.1, without a VM and without a device:

1. `adb devices` with `ADB_SERVER_SOCKET=localfilesystem:<socket>` reaches the server that `adb -L localfilesystem:<socket> server nodaemon` started: its log has `Sending device list`, and no other server listens on the socket.
2. That server holds no TCP listening socket (its socket inodes against `/proc/net/tcp` and `/proc/net/tcp6`).
3. With the server stopped and the socket folder not writable, `adb devices` fails and starts no server of its own.

## Android Emulator and Nested Virtualization

`--nested` gives the machine `/dev/kvm` when the host has nested KVM (smolvm `docs/nested-virtualization.md`). Check the host:

```bash
cat /sys/module/kvm_amd/parameters/nested 2>/dev/null || cat /sys/module/kvm_intel/parameters/nested
```

The value must be `1` or `Y`. To turn it on, add `options kvm_amd nested=1` (or `kvm_intel`) to a file in `/etc/modprobe.d/`, then reload the module or reboot the host. Set `OPENCHAMBER_SMOLVM_NESTED=0` before the first `start` on a host without nested KVM.

The image installs no emulator and no system image. Install them into the SDK folder with `sdkmanager` in the machine; `dl.google.com` is in `10-android-gradle.txt`. Whether the emulator runs in the machine is Unknown (VM journey row 9).

## iOS Signing and Device Access

- **Signing files:** put the `.p12`, the provisioning profiles, and `p12-password` in `$state/ios-signing/` (mode 0700, files 0600). The machine mounts the folder read-only at `/opt/ios-signing` with the owner `agent`. Read the password as `openssl … -passin file:/opt/ios-signing/p12-password`. The Compose paths `/home/node/ios-signing` and `/run/secrets/ios_p12_password` do not exist in the machine. Do not put the password in an environment variable. Keep the decrypted key inside the one guarded signing command and delete it after.
- **Artifacts:** write signed IPAs and build evidence to `~/ios-artifacts` in the machine. The host reads them in `$state/home/ios-artifacts`.
- **Devices:** the host usbmux relay (skill `kmp-ios-setup-linux`, reference `debian12.md`) makes `~/.local/share/usbmux-relay/usbmuxd`. `machine create --mount-socket` puts it at `/run/usbmux-relay/usbmuxd`, and `serve` sets `USBMUXD_SOCKET_ADDRESS=UNIX:/run/usbmux-relay/usbmuxd`.

## Optional GPU Access

`OPENCHAMBER_SMOLVM_GPU=1` creates the machine with `--gpu`: a virtio-gpu device with Venus, Vulkan forwarded to the host, not a passthrough of the host render node (smolvm `docs/gpu.md`). The host needs a Vulkan driver and `libEGL`, `libgbm`, and `libdrm`; whether it also needs `/dev/dri` access is Unknown. The image's `mesa-vulkan-drivers` package has the Venus driver `virtio_icd.json` (Debian trixie file list). smolvm's documentation says that ANGLE can use the Venus device for WebGL. With this image this is not tested, and the WebGL renderer is Unknown (VM journey row 10). Every process in the machine can use the GPU device.

[Compose GPU Access](#compose-gpu-access) gives the Compose container the host render node with a POSIX ACL entry and a udev rule. smolvm does not use that host change. To remove it when you no longer use Compose GPU access, run:

```bash
sudo rm /etc/udev/rules.d/99-openchamber-gpu.rules
sudo udevadm control --reload
sudo setfacl -x u:100999 /dev/dri/renderD128   # the host UID that you gave the installer
```

## Run with Docker Compose

`compose.yaml` runs the same OpenChamber and OpenCode in one restricted Docker container on the host. It builds the `compose` stage of the `Dockerfile`: the `openchamber` stage, with the user `node` and home `/home/node`, and the [GPU sysfs links](#compose-gpu-access). The guard, the machine, and the `scripts/openchamber-smolvm.sh` settings do not apply to Compose. Do not run the Compose service and the smolvm machine on the same port at the same time.

### Compose Quick Start

Clone the repository. Then enter the project directory.

Create the bind-mount directories:

```bash
mkdir -p cache config data workspace
```

Create the local environment file:

```bash
cp .env.example .env
```

Set a strong `OPENCHAMBER_UI_PASSWORD` value in `.env`. Git ignores this file.

Build the image:

```bash
docker compose build
```

Complete the UID/GID setup before you start the container.

### UID/GID Mapping Setup

Docker user-namespace remapping changes how container user IDs map to host user IDs. A host directory can appear as `root:root` in the container even when your host user owns it.

Inspect the container user and the namespace maps:

```bash
docker compose run --rm --entrypoint sh opencode -lc \
  'id; echo UID_MAP; cat /proc/self/uid_map; echo GID_MAP; cat /proc/self/gid_map'
```

Example output:

```text
uid=1000(node) gid=1000(node)
         0       1000          1
         1     100000      65536
```

Use this calculation for the example container UID:

```text
host UID = host range start + container UID - container range start
host UID = 100000 + 1000 - 1
host UID = 100999
```

Use the same calculation for the GID. Set the bind-mount ownership with the calculated values:

```bash
sudo chown -R 100999:100999 cache config data workspace
```

Inspect the mapping on each Docker host. Do not assume that all hosts use `100999`.

### Run the Container

Use this direct startup path only on hosts without the optional [ADB bind policy](adb-bind-policy/README.md). After adoption, use only the root systemd `openchamber-managed.service` to start or restart the container.

Set `OPENCHAMBER_UI_PASSWORD` in `.env`. Then run the service:

```bash
docker compose up
```

Do not use `OPENCHAMBER_ALLOW_UNAUTHENTICATED_LAN=true` on an untrusted network.

### Compose systemd User Service

Use this user service only on hosts without the optional ADB bind policy. Do not run the user service and the managed root service as two controllers of the same container.

The example user service starts Docker Compose and a Cloudflare tunnel. It does not require a root system service.

Copy the example:

```bash
mkdir -p ~/.config/systemd/user
cp openchamber.service.example ~/.config/systemd/user/openchamber.service
```

Edit `~/.config/systemd/user/openchamber.service`. Set `WorkingDirectory` to this repository when it is not at `%h/Projects/openchamber-isolated`. Replace `replace-with-your-tunnel-id` with your Cloudflare tunnel ID.

Reload systemd and start the service:

```bash
systemctl --user daemon-reload
systemctl --user enable --now openchamber.service
```

Inspect the service:

```bash
systemctl --user status openchamber.service
docker compose ps
```

Remove the optional service:

```bash
systemctl --user disable --now openchamber.service
rm ~/.config/systemd/user/openchamber.service
systemctl --user daemon-reload
```

### Optional Host ADB Bind Policy

Compose uses host networking. Reserve host TCP port `5037` for the host ADB server; the container must not bind that port.

The approved [ADB bind policy](adb-bind-policy/README.md) uses cgroup BPF, a kernel program attached to a process group, to reject container binds to port `5037` while allowing outbound ADB connections. This optional startup path is specific to host user `syamsudotdev`, UID `1000`, and checkout `/home/syamsudotdev/Projects/openchamber-isolated`. A separate checkout at `/workspace/personals/openchamber-isolated` does not change those host settings.

Before adoption, stop and disable the old user Compose service if it is enabled. Do not stop an already protected container merely to repeat setup. Avoid two startup controllers. After adoption, start or restart only through the root systemd `openchamber-managed.service`; direct Docker Compose or user-service startup bypasses policy attachment.

The installer is dormant: it does not enable the managed service. Follow the policy README to run the tests, then explicitly enable the service after verification. Host checks confirmed `EPERM` for explicit IPv4 and IPv6 binds to `5037`, `SUCCESS` for other binds, outbound ADB `OKAY`, and protection after container recreation. Reboot behavior remains untested.

### Compose GPU Access

Without a GPU, Chromium in the container has no hardware WebGL. This optional setting gives the container the host GPU render node `/dev/dri/renderD128`, so Chromium WebGL can use the AMD GPU through ANGLE (the Chromium graphics layer) on Vulkan with the Mesa RADV driver. The image installs `mesa-vulkan-drivers` for RADV. The setting applies to the Compose service only; smolvm uses `--gpu` ([Optional GPU Access](#optional-gpu-access)).

GPU access is off by default. `compose.yaml` contains this entry:

```yaml
devices:
  - ${OPENCODE_GPU_RENDER_NODE:-/dev/null}
```

When `OPENCODE_GPU_RENDER_NODE` is not set, the entry maps `/dev/null` onto itself. runc replaces its default `/dev/null` with a configured device of the same path, so this entry changes nothing and hosts without `/dev/dri` still start. Set the value only to `/dev/dri/renderD128`. Do not map `/dev/dri/card*` or the complete `/dev/dri` directory.

RADV also needs sysfs. libdrm `drmGetDevices2()` reads `/sys/dev/char/226:128/device` to find the PCI bus, vendor, and device of the render node. If these entries are missing, libdrm skips the node, RADV reports no physical device, and Chromium falls back to the `llvmpipe` software renderer. Rootless Docker with `network_mode: host` cannot mount sysfs, because the container user namespace does not own the host network namespace. The daemon then removes every mount under `/sys` except `/sys/fs/cgroup`, including bind mounts from `compose.yaml` (`removeSysfs` in moby `daemon/internal/rootless/specconv`). So the `compose` stage of the image contains the relative links `/sys/dev -> ../opt/host-sys/dev` and `/sys/devices -> ../opt/host-sys/devices`, and `compose.yaml` contains these read-only bind mounts:

```yaml
volumes:
  - ${OPENCODE_GPU_SYSFS:-./gpu-passthrough/no-sysfs}/dev/char:/opt/host-sys/dev/char:ro
  - ${OPENCODE_GPU_SYSFS:-./gpu-passthrough/no-sysfs}/devices:/opt/host-sys/devices:ro
```

When `OPENCODE_GPU_SYSFS` is not set, the mounts use empty directories from this repository. When Docker mounts a real sysfs at `/sys`, for example with rootful Docker or without host networking, that mount hides the links and the bind mounts have no effect. Set the value only to `/sys`.

The container user `node` maps to a host UID that is not in the host `render` group. The host installer gives that UID access with a POSIX ACL (access control list) entry on the render node. A udev rule applies the entry again after each device event and each reboot.

Do these steps on the host:

1. Make sure that the render node exists:

   ```bash
   ls -l /dev/dri/renderD128
   ```

   If the node does not exist, stop. Do not set `OPENCODE_GPU_RENDER_NODE`.

2. Calculate the host UID of the container user with the [UID/GID mapping](#uidgid-mapping-setup) calculation. The commands use the example value `100999`.

3. Install the ACL entry and the udev rule `/etc/udev/rules.d/99-openchamber-gpu.rules`:

   ```bash
   sudo bash gpu-passthrough/install.sh 100999
   ```

   The installer stops with an error and changes nothing when `/dev/dri/renderD128` does not exist. It also stops when `setfacl`, `getfacl`, or `udevadm` is missing, or when the ACL mask limits the new entry.

4. Set the variables in `.env`:

   ```bash
   OPENCODE_GPU_RENDER_NODE=/dev/dri/renderD128
   OPENCODE_GPU_SYSFS=/sys
   ```

5. Rebuild the image and recreate the container with your startup controller. The rebuild adds the `/sys` links. Without the optional ADB bind policy, use:

   ```bash
   docker compose build
   docker compose up -d
   ```

   With the ADB bind policy, rebuild the image, then restart only `openchamber-managed.service`.

6. Verify the renderer:

   ```bash
   docker compose exec -T opencode sh -s < gpu-passthrough/verify.sh
   ```

   The script reads `UNMASKED_RENDERER_WEBGL` through `WEBGL_debug_renderer_info` in headless Chromium. It passes only for an `AMD` or `RADV` string. It fails for `SwiftShader`, `llvmpipe`, or `lavapipe`, which are software renderers, and for a missing or inaccessible render node. Before it starts Chromium, it checks the sysfs entries that libdrm reads. It fails when `/sys/dev` is missing (rebuild the image), when `/sys/dev/char/226:128` is missing (set `OPENCODE_GPU_SYSFS`), when a PCI file is not readable, or when the PCI vendor is not AMD `0x1002`.

Start Chromium with these flags to use the GPU:

```text
--use-angle=vulkan --ignore-gpu-blocklist
```

For Playwright, pass `args: ['--use-angle=vulkan', '--ignore-gpu-blocklist']` and `executablePath: process.env.CHROME_PATH`. The flags were tested only with the full Chromium build at `CHROME_PATH`, not with the Playwright headless shell. Do not add `--enable-features=Vulkan --disable-vulkan-surface`: with these flags, headless Chromium 159 did not finish in the test.

Security impact:

- The container gets only the render node. The render node permits GPU rendering and compute work. It does not permit display mode setting, so the container cannot control the host display.
- Every process in the container can use the render node, including tools and downloaded code. The host GPU kernel driver becomes part of the attack surface. A container process can also use GPU memory or hang the GPU, which can affect the host desktop.
- The ACL entry applies to the host UID, not to one container. Another container that maps to the same host UID also gets access.
- `OPENCODE_GPU_SYSFS` makes host `/sys/dev/char` and `/sys/devices` readable in the container. The container cannot write to them. Every process in the container can read the device attributes that the host permits for all users: PCI and USB vendor, product, and serial attributes, the hardware model and firmware version under `/sys/devices/virtual/dmi/id` (the serial number files there are readable only by root), CPU topology, frequency, and vulnerability status, network interface names and MAC addresses, block device models and sizes, battery, thermal, and input device information. It does not expose host files, `/sys/fs/cgroup`, `/sys/kernel`, `/sys/firmware`, or `/sys/module`.
- `read_only`, `cap_drop: ALL`, and `no-new-privileges` do not change.

To turn GPU access off, remove `OPENCODE_GPU_RENDER_NODE` and `OPENCODE_GPU_SYSFS` from `.env` and recreate the container. To remove the host change, use the commands at the end of [Optional GPU Access](#optional-gpu-access).

### Compose Storage

Docker mounts the `opencode-home` named volume at `/home/node`. The complete container home directory is writable and persists across container replacement.

Docker stores this volume in Docker-managed disk storage. It does not modify your host home directory. Its default size limit is the available space on the filesystem that contains the Docker data directory.

Inspect the volume:

```bash
docker volume inspect openchamber-isolated_opencode-home
```

The nested `cache/`, `config/`, and `data/` bind mounts continue to use the project directories. They override the related paths in the named volume.

Compose mounts the writable `android-sdk` named volume at `/opt/android-sdk`. Docker copies the image SDK contents into a fresh empty volume on first use. The image assigns the SDK to `node:node`, so the seeded volume permits SDK installation and updates as `node`. An existing SDK volume masks the SDK of later image builds; update it with `sdkmanager`, or remove the volume to reseed it.

This command permanently removes the named home and Android SDK volumes, including runtime-installed SDK packages:

```bash
docker compose down -v
```

### Compose Variables

You can set these Compose variables in `.env`:

- `OPENCHAMBER_UI_PASSWORD` (required)
- `OPENCHAMBER_PORT` (default `3000`; set a different port for each instance on the same host, because Compose uses host networking)
- `FIGMA_API_KEY` (optional; add it to `.env` for the Figma integration; defaults to an empty value)
- `OPENCODE_CACHE`
- `OPENCODE_WORKSPACE`
- `OPENCODE_CONFIG`
- `OPENCODE_DATA`
- `OPENCODE_PIDS_LIMIT`
- `OPENCODE_MEMORY`
- `OPENCODE_MEMORY_SWAP`
- `OPENCODE_CPUS`
- `OPENCODE_TMP_SIZE`
- `OPENCODE_RUN_SIZE`
- `IOS_SIGNING_DIR` (default `./ios-signing`)
- `IOS_ARTIFACTS_DIR` (default `./ios-artifacts`)
- `IOS_P12_PASSWORD_FILE` (default `./ios-signing/p12-password`)
- `OPENCODE_GPU_RENDER_NODE` (optional; set `/dev/dri/renderD128` for [GPU access](#compose-gpu-access); unset by default)
- `OPENCODE_GPU_SYSFS` (optional; set `/sys` for [GPU access](#compose-gpu-access); unset by default)

Inspect the resolved configuration:

```bash
docker compose config
```

### Compose iOS Signing and Device Access

Compose mounts the host usbmux relay directory `~/.local/share/usbmux-relay` at `/run/usbmux-relay` and sets `USBMUXD_SOCKET_ADDRESS=UNIX:/run/usbmux-relay/usbmuxd`. The host must provide the relay socket in that directory.

Compose also mounts these host directories. They persist across container replacement and `docker compose down -v`. Git ignores them, and they stay outside `/workspace`:

- `IOS_SIGNING_DIR` at `/home/node/ios-signing`, read-only: the `.p12`, the provisioning profiles, and the password file.
- `IOS_ARTIFACTS_DIR` at `/home/node/ios-artifacts`, writable: signed IPAs and build evidence.

Compose provides the `.p12` password as the file secret `/run/secrets/ios_p12_password` from `IOS_P12_PASSWORD_FILE`. The container does not start when this file is missing. Without Swarm, Compose bind-mounts the host file read-only and ignores the long-syntax `uid`, `gid`, and `mode` options. Give each path the container `node` owner from the [UID/GID mapping](#uidgid-mapping-setup) calculation. The commands use the example value `100999`:

```bash
sudo install -d -o 100999 -g 100999 -m 700 ios-signing ios-artifacts
sudo install -o 100999 -g 100999 -m 600 /dev/null ios-signing/p12-password
read -rs PW && printf '%s' "$PW" | sudo tee ios-signing/p12-password >/dev/null; unset PW
```

`tee` writes into the existing file, so the file never has a wider mode.

Put the `.p12` and the profiles in `ios-signing/` with the same owner and mode `600`. Then recreate the container.

Read the password only as `openssl … -passin file:/run/secrets/ios_p12_password`. Do not put it in an environment variable, `.env`, or `-passin env:`, because every process inherits the environment and `docker inspect` shows it. The agent user `node` can read the password file. The file only removes the need to supply the password for each session; an OpenChamber secret card remains a fallback. Keep the decrypted key on the `/tmp` `tmpfs`, inside the one guarded signing command.

### Compose Security Model

The Compose service keeps these controls:

```yaml
read_only: true
cap_drop:
  - ALL
security_opt:
  - no-new-privileges:true
```

`init: true` runs Docker's init process as PID 1. It reaps ended child processes, so zombie processes do not fill `pids_limit`.

The service maps no host device by default. The optional [GPU access](#compose-gpu-access) maps only the render node `/dev/dri/renderD128` and binds host `/sys/dev/char` and `/sys/devices` read-only.

The root filesystem remains read-only. Docker named volumes make `/home/node` and `/opt/android-sdk` writable. The container uses temporary filesystems for `/tmp` (1 GB by default) and `/run`. Other `/opt` tools remain read-only. It uses bind mounts for the plugin cache, workspace, OpenCode configuration, and OpenCode data. The plugin cache and SDK volume permit downloaded code to run.

Compose has no egress guard. The container uses host networking, so it reaches every host and host loopback port that the host can reach, including the host ADB server on port `5037`. The host network configuration controls connectivity and exposure; container restrictions do not make network services private.

### Compose Troubleshooting

Inspect the cache directory:

```bash
docker compose run --rm --entrypoint sh opencode -lc \
  'id; stat -c "%n uid=%u gid=%g mode=%a" /home/node/.cache'
```

The directory must use container UID/GID `1000:1000`. The host `cache/` directory stores this data.

Inspect the bind mounts:

```bash
docker compose run --rm --entrypoint sh opencode -lc \
  'stat -c "%n uid=%u gid=%g mode=%a" /workspace /home/node/.config/opencode /home/node/.local/share/opencode'
```

Repeat the UID/GID mapping procedure if these paths use the wrong owner.

Open a shell without the normal entry point:

```bash
docker compose run --rm --entrypoint sh opencode
```

## Migrate from Docker Compose

Compose stays supported ([Run with Docker Compose](#run-with-docker-compose)). This section moves an existing Compose setup to smolvm. Compose keeps the home in the volume `<project>_opencode-home`, the SDK in `<project>_android-sdk`, and `cache/`, `config/`, `data/`, and `workspace/` in the checkout. `scripts/migrate-compose-volumes.sh` copies them into `$state/home` and `$state/android-sdk`. The script does not delete the Compose volumes or folders. Step 3 changes the owner of the Compose folders; to use them with Compose again, repeat the [UID/GID mapping](#uidgid-mapping-setup) `chown`.

1. Stop the Compose service. Without the ADB bind policy:

   ```bash
   systemctl --user disable --now openchamber.service
   docker compose down          # without -v: the volumes stay
   ```

   With the ADB bind policy, follow "Rollback" in [adb-bind-policy/README.md](adb-bind-policy/README.md).
2. Copy the data. Run it from the checkout folder that Compose used, or pass `--compose-dir DIR`; `--project NAME` overrides the Compose project name:

   ```bash
   scripts/migrate-compose-volumes.sh
   ```

   The script reads each source with `docker run --rm --network none --user 0:0 --entrypoint tar -v SRC:/src:ro opencode-local:latest -C /src -cf - .`, because rootless Docker gave the files a subordinate user ID. `MIGRATE_IMAGE` selects another local image. The host folders `config`, `data`, and `cache` replace `.config/opencode`, `.local/share/opencode`, and `.cache` in the copied home, as their bind mounts did. Each part is copied into `$state/.migrate` and moved into place only after the whole copy succeeded. An existing `$state/home` or `$state/android-sdk` is skipped, so a second run copies nothing.
3. Give the workspace and the signing files back to your user, then copy the signing files and the UI password:

   ```bash
   state=~/.local/state/openchamber-smolvm
   sudo chown -R "$(id -u):$(id -g)" workspace ios-signing ios-artifacts   # the folders that exist
   mkdir -p "$state/ios-signing" "$state/home/ios-artifacts"
   cp -a ios-signing/. "$state/ios-signing/"
   cp -a ios-artifacts/. "$state/home/ios-artifacts/"
   ```

   Write the `OPENCHAMBER_UI_PASSWORD` value of `.env` to `secrets/ui-password` ([UI Password](#ui-password)).
4. Run `scripts/openchamber-smolvm.sh serve --project workspace` or the systemd service. The seed skips the migrated folders.

`tests/migrate-compose-volumes.sh` checks the script with a fake `docker`: the exact `docker` calls, the copied trees, the overlay of the host folders, the skip on a second run, a missing volume, a failed copy that leaves no folder, and the default project name.

## Directory Layout

```text
Dockerfile                          Image definition; the compose stage is the Compose image, the last stage, agent, is the smolvm image
compose.yaml                        Docker Compose runtime configuration
.env.example                        Compose environment example
openchamber.service.example         systemd user unit for Compose and the Cloudflare tunnel
adb-bind-policy/                    Optional host ADB bind policy and managed Compose service
gpu-passthrough/                    Compose GPU access: host installer, container check, and sysfs links
entrypoint.sh                       OpenChamber startup script (yolo-entrypoint)
scripts/openchamber-smolvm.sh       Starts and stops the guard and the OpenChamber machine
scripts/migrate-compose-volumes.sh  Copies the Compose volumes and folders into the smolvm state
openchamber-smolvm.service.example  systemd user unit for `serve`
openchamber-tunnel.service.example  systemd user unit for the Cloudflare tunnel
openchamber-guard.example.toml      smolvm-guard configuration example
allow.example.d/60-opencode.txt     Allow list part for OpenChamber and OpenCode
smolvm-guard/                       Submodule: the guard, its allow list template, and scripts/smolvm-lib.sh
bootstrap/opencode/                 Bundled agents, skills, and nested assets
bootstrap/gradle/                   Bundled Gradle user settings and init scripts
opencode.jsonc                      Bundled OpenCode configuration
install-tools.sh                    Command-line tool installer
install-android.sh                  Java and Android tool installer
tests/                              Isolated tests
cache/ config/ data/ workspace/     Compose bind mounts (not tracked)
ios-signing/ ios-artifacts/         Compose iOS signing inputs and artifacts (not tracked)
```

## Configuration

The image defines these main paths:

- `OPENCODE_CONFIG_DIR=/home/agent/.config/opencode`
- `OPENCODE_DATA_DIR=/home/agent/.local/share/opencode`
- `OPENCHAMBER_DATA_DIR=/home/agent/.config/openchamber`
- `XDG_CACHE_HOME=/home/agent/.cache`

The `openchamber` stage, which CI and `tests/android-runtime.sh` use, and the `compose` stage have the same paths under `/home/node`. For the variables of the runner, see [Run OpenChamber](#run-openchamber). For the Compose variables, see [Compose Variables](#compose-variables). Do not store credentials in this repository.

### Bundled OpenCode Configuration

The image bundles root `opencode.jsonc` and the files in `bootstrap/opencode/`. The bundle includes agents, skills, and their nested assets. Startup copies missing files recursively into `OPENCODE_CONFIG_DIR`.

The bundled `opencode.jsonc` adds the remote Atlassian MCP server and the local Figma MCP server (`figma-developer-mcp@0.13.2` through `npx`, with `FIGMA_API_KEY`). The Atlassian server asks for sign-in at runtime. The bundled `oh-my-opencode-slim.json` selects the `claude` preset by default and keeps the `openai` preset.

The bundled skills are grouped in context folders under `skills/`: `agent-workflow`, `android`, `apple`, `code-quality`, `formal-methods`, `kotlin-footguns`, `ui-design`, and `writing`. OpenCode version 2.4.1 finds a skill in any folder up to six levels below `skills/` and uses the name of the folder that holds `SKILL.md` as the skill name, so the group folder does not change a skill name. A group folder must not contain its own `SKILL.md`. Keep each `*-footguns` skill in the same folder as `footgun-scan`, because `footgun-scan/scripts/scan.py` finds trap files in its sibling folders.

Startup preserves every existing destination. It does not replace user files, directories, or file symlinks, including dangling symlinks. A directory symlink or a file that blocks a required directory stops startup with an error. Startup does not follow destination directory symlinks. Do not change configuration paths concurrently with startup.

Rebuilding changes the image bundle. It does not replace existing files in the configuration of the home folder. New bundled files are added on the next startup. To adopt an updated bundled file, back up the mounted file and remove only that file before startup. The next startup copies the image version.

Edits to the live skills in `$state/home/.config/opencode/skills/` do not return to `bootstrap/opencode/skills/`. To track a changed skill, compare and copy it on the host, then review and commit the result:

```bash
live=~/.local/state/openchamber-smolvm/home/.config/opencode/skills
diff -ru bootstrap/opencode/skills/<group>/<name> "$live/<group>/<name>"
cp -R "$live/<group>/<name>/." bootstrap/opencode/skills/<group>/<name>/
```

A configuration from an image before the grouped layout keeps its flat `skills/<name>/` folders, and the next startup adds the grouped copies next to them. Two folders then give the same skill name. Before the first startup with the grouped layout, back up the live `skills/` folder on the host and remove its flat skill folders. Keep the group folders and any skill that you added yourself:

```bash
live=~/.local/state/openchamber-smolvm/home/.config/opencode/skills
cp -a "$live" "$live.backup"
for d in "$live"/*/; do n=$(basename "$d"); [ -f "$d/SKILL.md" ] && [ -n "$(find bootstrap/opencode/skills -mindepth 2 -maxdepth 2 -type d -name "$n")" ] && rm -rf -- "$d"; done
```

The loop keeps flat skill folders that the bundle no longer contains, such as the removed Matt Pocock and `ponytail` skills. Remove them by hand if you do not use them. Also update absolute paths in local files that point to a flat skill folder, such as `skills/footgun-scan/` in `agents/reviewer.md`. The bundled `agents/reviewer.md` uses `skills/kotlin-footguns/footgun-scan/`.

`OPENCODE_BOOTSTRAP_DIR` can override the source directory for isolated tests. Its default is `/opt/bootstrap/opencode`. Use only a trusted source directory. Bundled symlinks and special files are not supported.

Startup also copies missing files from `bootstrap/gradle/` into the Gradle user home, `GRADLE_USER_HOME` or `/home/node/.gradle` by default, with the same preservation rules. `GRADLE_BOOTSTRAP_DIR` overrides the source directory; its default is `/opt/bootstrap/gradle`. The bundled `gradle.properties` limits the Gradle daemon to 10 GB of heap, the Kotlin daemon to 4 GB, and Gradle to two workers, within the default 20 GiB of machine memory (`OPENCHAMBER_SMOLVM_MEM`) and the default 20 GB Compose memory limit (`OPENCODE_MEMORY`). It sets `java.io.tmpdir` to `/home/node/.cache/opencode-runtime/tmp`, so large temporary files stay in the home folder and not in the 1 GB Compose `/tmp` `tmpfs`; startup creates that directory. The bundled `init.d/test-forks.gradle` runs tests in up to two forks at a time and restarts each fork after every 20 test classes. Adjust or remove the files in the Gradle user home to change these limits.

The image sets `LANG=C.UTF-8` and `LC_ALL=C.UTF-8`.

The bundle excludes secrets and provider authentication state. Configure provider authentication in persistent application storage at runtime. Do not copy host credentials into the image. The bundled skills are a snapshot, not proof of their original authorship, license, or current upstream version. Verify uncertain provenance and license terms before redistribution.

The bundled `rtk` skill wraps the `RTK.md` instructions that `rtk init -g` generates in RTK OSS 1.0.0. RTK does not install an OpenCode skill itself; for OpenCode it installs only the plugin.

Known snapshot limitations remain. The vendored codemap script mishandles `.gitignore` negation rules. This preexisting snapshot issue is not fixed here.

### Bundled Command-Line Tools

The image uses Node.js 26 LTS on Debian 13 (trixie) through `node:26-trixie-slim`. The tag names the Debian release, so a later Debian release does not change the base without an edit. The image pins OpenChamber 2.9.0 (`@openchamber/web`) and OpenCode 2.4.6 (`@opencode/cli`). Each build installs the latest npm release of Playwright. The build argument `PLAYWRIGHT_VERSION` defaults to `latest`; an exact value in `--build-arg PLAYWRIGHT_VERSION=<version>` selects that version. npm verifies each package against the registry integrity hash. The build records each installed version in `/usr/local/share/image-versions.txt` and prints that file. The build requires Node >=24.14.0 before npm installation. The npm install allows the install scripts of `@opencode/cli` and `node-pty` explicitly through `--allow-scripts`.

The system Python is 3.13 on Debian 13. A virtual environment created with the Debian 12 system Python 3.11, such as a `uv tool` environment, does not work after an upgrade from a Debian 12 image. Recreate it, for example with `uv tool install --reinstall <tool>`. Libraries that were extracted from Debian 12 packages into the home volume can also fail; install the matching Debian 13 package instead. The image installs the latest releases of `uv` and `uvx`, RTK OSS, `fff-mcp`, GitHub CLI `gh`, `gitleaks`, Claude Code `claude`, `actionlint`, `sops`, `cosign`, and Maestro in `/usr/local/bin`. Maestro uses `/opt/maestro` and the link `/usr/local/bin/maestro`. The image also installs the Debian packages `age`, `shellcheck`, `librsvg2-bin`, which provides `rsvg-convert`, and `mesa-vulkan-drivers`, which provides the RADV Vulkan driver for [GPU access](#optional-gpu-access). `install-tools.sh` supports release assets for Docker `TARGETARCH=amd64` or `arm64`, but the complete image accepts only `amd64` because of the Android SDK. The variables `UV_VERSION`, `RTK_VERSION`, `FFF_VERSION`, `GH_VERSION`, `GITLEAKS_VERSION`, `CLAUDE_VERSION`, `ACTIONLINT_VERSION`, `SOPS_VERSION`, `COSIGN_VERSION`, and `MAESTRO_VERSION` default to `latest`; an exact value without a leading `v` selects that release.

The installer resolves `latest` through the `https://github.com/<repository>/releases/latest` redirect, not the rate-limited GitHub API. Claude Code has no GitHub release; the installer reads the version from `https://downloads.claude.ai/claude-code-releases/latest`. The installer downloads the checksum data that each release publishes: `uv-<target>.tar.gz.sha256`, RTK `checksums.txt`, `fff-mcp-<target>.sha256`, the `gh` and `gitleaks` `*_checksums.txt` files, the Claude Code `manifest.json`, the `actionlint`, `sops`, and `cosign` checksum files, and the Maestro `checksums_sha256.txt`. It verifies every download against the line or manifest value for its exact asset name before extraction or installation. A missing checksum file, a missing or duplicate line, or a mismatch stops the build. The checksum files come from the same release as the downloads, so they detect damaged downloads but not a compromised release. The installer appends each resolved version to `/usr/local/share/image-versions.txt`. Debian records the `age`, `shellcheck`, `librsvg2-bin`, and `mesa-vulkan-drivers` package versions in that file. The build checks that the RADV driver manifest `/usr/share/vulkan/icd.d/radeon_icd.json` exists. RTK uses the `rtk-oss` release assets under the Apache License 2.0, not the commercial edition. The image retains the archive's `LICENSE` at `/usr/local/share/licenses/rtk/LICENSE` with mode `0644`. The build checks that `rtk hook opencode --help` succeeds. This help check does not install a hook or modify user configuration. The bundled `rtk` skill and `plugins/rtk.ts` come from RTK OSS 1.0.0 and do not change when a build installs a newer RTK. The image retains the `gh` archive's `LICENSE` at `/usr/local/share/licenses/gh/LICENSE` with mode `0644`. The image does not contain GitHub authentication. Run `gh auth login` at runtime; `gh` stores its state in `/home/node/.config/gh` in the home volume. The image retains the `gitleaks` archive's `LICENSE` at `/usr/local/share/licenses/gitleaks/LICENSE` with mode `0644`. It retains the `actionlint` archive's `LICENSE.txt` at `/usr/local/share/licenses/actionlint/LICENSE.txt` with mode `0644`. The `sops` and `cosign` downloads are raw binaries with no license file in the release asset, like `fff-mcp`. Claude Code is proprietary and has no license file. The Maestro archive has no license file. The image sets `DISABLE_AUTOUPDATER=1`, because an image rebuild updates Claude Code; the installed copy in `/usr/local` does not replace itself. Maestro needs Java 17 or later; the image installs Temurin 25 later in the build.

The image installs the Playwright command-line tool through npm. The build runs `playwright install --with-deps chromium`, which installs the Chromium system libraries and the Chromium, Chromium headless shell, and FFmpeg builds of that Playwright version (approximately 680 MB for Playwright 1.64.1) into `PLAYWRIGHT_BROWSERS_PATH=/opt/ms-playwright`. `/usr/local/bin/chromium` links to that Chromium, and `CHROME_PATH` names the link. `image-versions.txt` records the Chromium version. `/opt/ms-playwright` belongs to `root`, so `playwright install` as `agent` cannot add browser builds. A project must use the Playwright version in `image-versions.txt` to find a browser build. A project with another Playwright version must pass `executablePath: process.env.CHROME_PATH` when it launches Chromium. Chromium in the machine needs `--no-sandbox`; Playwright adds it by default. The system libraries make an `LD_LIBRARY_PATH` setting unnecessary. A rebuild installs the latest Playwright and its browser build.

The bundled `bootstrap/opencode/plugins/rtk.ts` uses the official released RTK OpenCode V2 plugin. Startup preserves an existing mounted `plugins/rtk.ts`; rebuilding alone does not replace it. On the host, back up that mounted file before you explicitly replace it with the bundled version, or remove only that file to let startup copy the bundled version. Then restart the service. The upgrade does not automatically overwrite the plugin or modify user configuration.

The bundled configuration loads `oh-my-opencode-slim` without a version pin, so each fresh download can get a newer release. The `claude` preset uses the `claude-agent/opus` and `claude-agent/sonnet` models of OpenCode's built-in Claude Agent provider. Its `explorer` and `fixer` use `opencode-go/deepseek-v4.1-flash`, which requires the OpenCode Go provider. The Claude Agent provider runs the `claude` CLI with its own login: run `claude auth login`, then connect **Claude Agent** under Providers. These model IDs are Claude Code aliases, so they move to a newer model when Claude Code updates. The image sets `CLAUDE_CODE_ENTRYPOINT=opencode-claude`, because the Agent SDK otherwise sends `sdk-ts`, and `sdk-*` labels use the 5-hour limit faster ([anthropics/claude-code#97074](https://github.com/anthropics/claude-code/issues/97074)). Startup does not replace an existing `opencode.jsonc` or `oh-my-opencode-slim.json`; remove an old `/opt/opencode-claude` `plugins` entry and change old `claude-code/` models by hand. OpenCode still downloads `oh-my-opencode-slim` at runtime. Plugin transitive dependencies and other runtime downloads can change and require network access. Other optional tools mentioned by skills are not installed unless listed here. Plannotator is not installed.

### Java and Android Tools

The image preinstalls these tools through `install-android.sh`:

| Tool | Version or SDK package | Location |
| --- | --- | --- |
| Eclipse Temurin JDK | Latest Java 25 release, or `TEMURIN_VERSION` | `/opt/temurin-25` |
| Official Android CLI | Mutable `latest` | `/opt/android-cli/bin/android` |
| Android command-line tools | Latest stable | `/opt/android-sdk/cmdline-tools/latest` |
| Android platform-tools | Latest stable | `/opt/android-sdk/platform-tools` |
| Android API platform | `platforms;android-36` | `/opt/android-sdk/platforms/android-36` |
| Android build-tools | `build-tools;37.0.0` | `/opt/android-sdk/build-tools/37.0.0` |

`JAVA_HOME=/opt/temurin-25`. Both `ANDROID_HOME` and `ANDROID_SDK_ROOT` equal `/opt/android-sdk`. The image prepends these directories to `PATH`, in this order:

```text
/opt/android-cli/bin
/opt/temurin-25/bin
/opt/android-sdk/cmdline-tools/latest/bin
/opt/android-sdk/platform-tools
/opt/android-sdk/build-tools/37.0.0
```

Building the image accepts the Android SDK licenses through `sdkmanager`. The user explicitly authorized this acceptance. Review the [Android SDK License Agreement](https://developer.android.com/studio/terms) before building or distributing the image.

The installer reads Temurin's download link and SHA256 from the Adoptium API: `assets/latest/25/hotspot` for `latest`, or `assets/release_name/eclipse/jdk-<TEMURIN_VERSION>` for an exact value such as `25.0.5+8`. It reads the URLs and SHA1 checksums of the latest stable (`channel-0`) Linux command-line tools and platform-tools from Google's `repository2-3.xml`. It verifies each archive before it creates any destination, and it appends the resolved versions to `/usr/local/share/image-versions.txt`. The Android CLI uses the official mutable `latest` download and has no official immutable digest for this baseline. `platforms;android-36` selects an API level, not a fixed package revision. Its revision can change between builds. These downloads prevent full reproducibility.

The machine mounts the host folder `$state/android-sdk` at `/opt/android-sdk`, with the owner `agent`. The first start seeds it from the image ([Data Persistence](#data-persistence)). Compose mounts the named volume `android-sdk` there instead ([Compose Storage](#compose-storage)). Both Android environment variables continue to point to `/opt/android-sdk`. SDK packages and SDK lock and state files persist across machine deletion and a new image.

An existing SDK folder masks the image SDK directory, including SDK changes from later image builds. Rebuilding the image does not refresh that folder. Update packages in the folder with SDK `sdkmanager`, or back up needed data and move the SDK folder away before reseeding it from the new image. Moving the folder away loses runtime-installed packages and SDK state. Java, the Android CLI installation, and other `/opt` tools are in the image; change the installer and rebuild the image to update them. Emulator, NDK, CMake, AVD configuration, and device authentication data are not bundled.

The official Android CLI download is a binary downloader. This image does not initialize its payload during installation. The first launch with a fresh writable home downloads the payload and requires network access. The tools are not fully preinstalled for offline use. Runtime verification of the writable SDK folder is still required. The CLI cannot update its own installation path as `agent`, because `/opt/android-cli` belongs to `root`.

Image construction runs `java -version`, `javac -version`, `android -V`, `sdkmanager --sdk_root=/opt/android-sdk --version`, `adb version`, and `aapt2 version`. It also checks that `avdmanager` is executable. These checks fail the build when a command fails. The `android -V` check is not proof that the CLI works as `agent` with the mounted home folder. Disposable image testing is still required.

Java 25 requires a compatible Gradle wrapper and Android build configuration. Do not assume that every Android project can run with this Java version.

The image does not start or configure the host ADB server. `serve` points the bundled `adb` client to the host server through a Unix socket ([ADB Over a Unix Socket](#adb-over-a-unix-socket)). The Compose container uses host networking and reaches the host server on TCP port `5037`; the [ADB bind policy](#optional-host-adb-bind-policy) keeps the container from binding that port. Device access depends on that server's connectivity and authorization.

## Security Model

This section is about the smolvm machine. For Compose, see [Compose Security Model](#compose-security-model).

- **Boundary:** the machine has its own kernel. The host shares with it only the mounts and the two sockets of [Data Persistence](#data-persistence), the guard CA, and the published loopback ports.
- **Egress:** in mediated mode every TCP flow of the machine goes to the guard, which allows, splices, or denies it from the allow list. The guard holds the GitHub token; the machine holds the Claude login.
- **Inbound:** `--auto-ports` binds host loopback only. The script refuses `SMOLVM_PUBLISH_ADDR`, which would widen it.
- **Devices:** the adb socket gives the machine the full control of the host adb server over the connected Android devices, and the usbmux socket the same for iOS devices, as host networking and the relay mount do with Compose. Every process in the machine can use them.
- **Compose controls that smolvm lacks:** smolvm v1.40.6 has no flag for a read-only root file system, `cap_drop`, or `pids_limit`; an equivalent of `no-new-privileges` is Unknown. Processes run as `agent` (UID 1000); the container overlay is writable and is lost at `machine delete`. The microVM boundary and the guard replace these controls.
- **Downloaded code:** the home folder, the SDK folder, and the project are writable and keep downloaded code, as the Compose volumes do.

## Update Versions

The `Dockerfile` pins OpenCode and OpenChamber to exact versions:

```dockerfile
ARG OPENCODE_VERSION=2.4.6
ARG OPENCHAMBER_VERSION=2.9.0
```

Each build installs the latest release of each other tool. A cached Docker layer keeps the versions of an earlier build, and the `node:26-trixie-slim` tag can move to a newer base. Rebuild without the cache and with the newest base:

```bash
docker build --platform linux/amd64 --pull --no-cache -t openchamber-isolated:smolvm .
```

Then save the archive again and recreate the machine ([Build the Image](#build-the-image)). For Compose, run `docker compose build --pull --no-cache`, then recreate the container with your startup controller; `--build-arg` works the same way with `docker compose build`.

To select an exact version of one tool, pass its build argument, for example `docker build --platform linux/amd64 --no-cache --build-arg UV_VERSION=0.13.8 -t openchamber-isolated:smolvm .`. Each of these arguments defaults to `latest`:

| Build argument | Tool |
| --- | --- |
| `PLAYWRIGHT_VERSION` | Playwright and its Chromium build |
| `UV_VERSION` | `uv` and `uvx` |
| `RTK_VERSION` | RTK OSS |
| `FFF_VERSION` | `fff-mcp` |
| `GH_VERSION` | GitHub CLI `gh` |
| `GITLEAKS_VERSION` | `gitleaks` |
| `CLAUDE_VERSION` | Claude Code `claude` |
| `ACTIONLINT_VERSION` | `actionlint` |
| `SOPS_VERSION` | `sops` |
| `COSIGN_VERSION` | `cosign` |
| `MAESTRO_VERSION` | Maestro |
| `TEMURIN_VERSION` | Eclipse Temurin 25 JDK, such as `25.0.5+8` |

The Android command-line tools and platform-tools always use the latest stable entries of Google's SDK repository. `platforms;android-36` and `build-tools;37.0.0` stay fixed, because they are a project SDK choice. The build records every resolved version in `/usr/local/share/image-versions.txt`.

Builds are not fully reproducible: two builds on different days can install different versions of the tools that use `latest`. A new release can also break the build or the runtime. Builds require network access. The guard controls the network of the machine, not of the build.

The `Update versions` workflow runs daily at 20:00 in `America/Los_Angeles` and on a manual `workflow_dispatch` run from `main`. Each run does these steps in this order:

1. `scripts/update-versions.mjs` checks npm `latest` for exact stable `@opencode/cli` and `@openchamber/web` versions. It rejects downgrades, invalid metadata, and inconsistent pins before it changes files. It changes only the two `Dockerfile` pins and their README references.
2. If no pin changed, the run stops here and succeeds. It builds no image and creates no commit and no artifact.
3. The workflow removes unused preinstalled toolchains from the runner to free disk space.
4. The workflow builds the `openchamber` stage for `linux/amd64` with `--pull --no-cache`.
5. The workflow writes `image-versions.txt` to the job summary.
6. The workflow compares the installed `@opencode/cli` and `@openchamber/web` versions with the `Dockerfile` pins.
7. The workflow runs `tests/android-runtime.sh` against the image.
8. The workflow builds the `compose` stage as `opencode-local:latest` and the `agent` stage as `openchamber-isolated:smolvm` on the checked `openchamber` stage. It saves both tags in one `zstd` archive and uploads it as an artifact. See [Download the Image](#download-the-image).
9. The workflow commits only `Dockerfile` and `README.md` and pushes to `main` with `GITHUB_TOKEN`. Repository rules must permit this push.

A failure in any step prevents the push, so the next run tries the same update again. A concurrent change to `main` after the final fetch causes a normal non-fast-forward push rejection; the workflow never forces a push. The commit message records the changed packages, their old and new versions, and official release links. Missing or minimal release notes produce a comparison link marked `Release notes unavailable`. GitHub API errors other than a missing release stop the update.

GitHub runs scheduled workflows only from the default branch. Keep `main` as the default branch. Scheduled runs can be delayed or dropped under load. GitHub can disable scheduled workflows in public repositories after 60 days without repository activity. Check the Actions page if the runs stop.

### Download the Image

A run that updates a pin uploads the artifact `openchamber-isolated-opencode-<OPENCODE_VERSION>-openchamber-<OPENCHAMBER_VERSION>.tar.zst`. Open that run on the Actions page of the repository and download the file from its Artifacts section. You must sign in to GitHub to download it. GitHub deletes the artifact after 7 days.

The archive holds two images: `opencode-local:latest` (the `compose` stage) and `openchamber-isolated:smolvm` (the `agent` stage). Load both:

```bash
zstd -dc openchamber-isolated-opencode-*.tar.zst | docker load
```

`docker compose up` then uses `opencode-local:latest`. Do not run `docker compose build`, because it replaces the loaded image. For smolvm, save the `agent` image alone, then replace the machine as [Build the Image](#build-the-image) says:

```bash
state=~/.local/state/openchamber-smolvm
docker save openchamber-isolated:smolvm -o "$state/openchamber.tar"
```

## VM Journey

A manual check on a host with `/dev/kvm`. No row has run yet. Initial state: [Build the Image](#build-the-image) and [One-Time Setup](#one-time-setup) are done; `allow.d/` holds the template parts and `60-opencode.txt` without changes; `secrets/ui-password` exists; no machine `openchamber` exists; a project folder `~/Projects/demo` exists; the host adb server runs on `$state/adb/adb.sock` (option A) with an Android phone connected; the usbmux relay runs with an iPhone connected. Log: `$state/guard/guard.jsonl`. `x` below stands for `smolvm machine exec --name openchamber --`.

| # | Action | Expected result | Failure condition |
| --- | --- | --- | --- |
| 1 | `scripts/openchamber-smolvm.sh serve --project ~/Projects/demo` in a terminal, then on the host `curl -sS -o /dev/null -w '%{http_code}\n' http://127.0.0.1:3000/` | `guard: allow.d/60-opencode.txt 4 entries`, a `seed:` line, then `serve: ready on 127.0.0.1:3000`; curl prints an HTTP status (the login page) | a non-zero exit, no `allow_merged` line in the log, or no HTTP answer |
| 2 | On the host: `ss -ltn 'sport = :3000'` and `ss -ltnp \| grep smolvm` | only `127.0.0.1:3000` and `[::1]:3000`, and no smolvm listener on `0.0.0.0`, `*`, or port 5037 | any other address, or a port 5037 listener of smolvm |
| 3 | `systemctl --user start openchamber-tunnel`, then open the tunnel address in a browser on another computer and sign in with the UI password | the OpenChamber page opens after the password | no page, or a page without the password prompt |
| 4 | `scripts/openchamber-smolvm.sh login` (with `start`), sign in; in the UI, connect **Claude Agent**, select a `claude-agent` model, and send `Reply with the word ok` | the model answers; the log has `"host":"api.anthropic.com"` with `"reason":"allow_list"` (splice) and no `key_bound` line for it | an auth error, or a `key_bound` line for `api.anthropic.com` |
| 5 | In `~/Projects/demo`, a clone with the remote `https://github.com/<owner>/<repo>.git` from `guard.toml`: `x git -C /workspace push` of a test branch | the push succeeds without a credential prompt; the log has a `key_bound` line for `github.com` | a credential prompt, an auth error, or a TLS error (see row 15) |
| 6 | `x curl -sS -m 10 https://example.org/` | curl fails; the log has `"host":"example.org","verdict":"deny","reason":"not_allowed"` | curl gets a page, or no deny line |
| 7 | `x env ADB_SERVER_SOCKET=localfilesystem:/run/host-adb/adb.sock adb devices`, and on the host `adb devices` | both list the same phone serial; the guest output has no `daemon started` line | an empty list, a `daemon started` line, or another serial |
| 8 | `x ls -l /run/usbmux-relay/usbmuxd`, then, with the libimobiledevice tools that skill `kmp-ios-setup-linux` installs, `x env USBMUXD_SOCKET_ADDRESS=UNIX:/run/usbmux-relay/usbmuxd idevice_id -l` | a socket node; the iPhone UDID | no socket, or no UDID |
| 9 | Host: the nested check of [Android Emulator](#android-emulator-and-nested-virtualization); `x ls -l /dev/kvm`; install `emulator` with `sdkmanager`, then `x /opt/android-sdk/emulator/emulator -accel-check` | `1` or `Y`; `/dev/kvm` exists; `-accel-check` reports KVM usable | no `/dev/kvm`, or `-accel-check` reports no acceleration |
| 10 | Stop, delete the machine, start with `OPENCHAMBER_SMOLVM_GPU=1`, then run the WebGL probe below | record the renderer string; a software renderer (`SwiftShader`, `llvmpipe`) or `none` is an accepted result | the row is not recorded |
| 11 | `x sh -c 'mkdir -p ~/.gradle && echo kept > ~/.gradle/journey.txt'`, then `stop`, `smolvm machine delete --name openchamber --force`, `start`, then `x cat /home/agent/.gradle/journey.txt` and row 4 without `login` | `kept`; no `seed:` line; the model answers without a login | the file or the login is gone, or the start seeds again |
| 12 | During `serve`: `kill -9 "$(cat $state/run/guard.pid)"`; with the service: `systemctl --user show -p NRestarts openchamber-smolvm` after 10 s | `serve: the guard ended`, then the machine stops; with the service, `NRestarts` is 1 higher and all three run again | the machine runs while no guard runs |
| 13 | Migration, on a host with the Compose volumes: [Migrate from Docker Compose](#migrate-from-docker-compose) steps 1-4, then `scripts/migrate-compose-volumes.sh` again | `copied:` lines, then `skip:` lines on the second run; the UI shows the Compose sessions and settings; `$state/home/.local/share/opencode` has them on the host | a missing session or setting, or a `seed: copying home` line |
| 14 | `x curl -sS -m 5 http://100.96.0.1:5037/`; then on the host `adb kill-server`, and `x env ADB_SERVER_SOCKET=localfilesystem:/run/host-adb/adb.sock adb devices` and `x sh -c 'ps -eo args \| grep -c "[a]db .*server"'` | curl fails and the log has a deny line for `100.96.0.1`; with the host server down, `adb devices` fails and the count is `0` | curl connects, or a guest adb server runs |
| 15 | `x sh -c 'echo "$SSL_CERT_FILE $GIT_SSL_CAINFO"; grep -c BEGIN /run/smolvm/ca-bundle.pem'` | the variables name `/run/smolvm/ca-bundle.pem`, and the count is at least 1 more than the image bundle | the image bundle path: set `git config --global http.sslCAInfo /opt/smolvm-guard/ca.pem` and record it |
| 16 | During `serve`, on the host: `ps -eo args \| grep -c -F -f $state/secrets/ui-password` and `journalctl --user -u openchamber-smolvm \| grep -c -F -f $state/secrets/ui-password` | `0` and `0` | any other count |
| 17 | Option B of [ADB Over a Unix Socket](#adb-over-a-unix-socket): host server on TCP 5037 and the `socat` bridge, then row 7 | as row 7 | as row 7 |

The WebGL probe of row 10:

```bash
smolvm machine exec --name openchamber -- sh -c 'timeout 60 chromium --headless --no-sandbox --use-angle=vulkan --ignore-gpu-blocklist --dump-dom "data:text/html,<body><script>const g=document.createElement(\"canvas\").getContext(\"webgl\");const e=g&&g.getExtension(\"WEBGL_debug_renderer_info\");document.body.textContent=\"RENDERER=\"+(e?g.getParameter(e.UNMASKED_RENDERER_WEBGL):\"none\")</script></body>"' | sed -n 's/.*RENDERER=\([^<]*\)<.*/\1/p'
```

## Troubleshooting

### Permission Error in a Mounted Folder

The seeded folders and the read-only mounts use `uid=1000,gid=1000`, the `agent` user. A file without a recorded owner then belongs to `agent` in the machine. Inspect the owners in the machine:

```bash
smolvm machine exec --name openchamber -- stat -c '%n uid=%u gid=%g mode=%a' /workspace /home/agent /opt/android-sdk /opt/openchamber-secrets/ui-password
```

A project folder from Compose can still belong to the subordinate UID of rootless Docker, such as `100999`. Give it back to your user with `sudo chown -R "$(id -u):$(id -g)" <folder>`.

### The Machine Has Old Mounts

`start` refuses a machine of an older layout or with another project, and prints the `smolvm machine delete --name openchamber --force` command. The home and SDK folders are on the host and stay.

### OpenChamber Does Not Answer

Read the end of `$state/run/web.out` (the OpenChamber output of `serve`) and of `$state/run/guard.log`. A `not_allowed` line in `$state/guard/guard.jsonl` names a host that the allow list does not have.

## Development

Run the narrow tests without a VM:

```bash
sh tests/bootstrap.sh
sh tests/install-tools.sh
sh tests/android-install.sh
node --test tests/rtk-plugin.mjs
bash tests/openchamber-smolvm.sh
bash tests/readme-smolvm.sh
bash tests/migrate-compose-volumes.sh
bash tests/adb-socket-bridge.sh
sh tests/gpu-passthrough.sh
(cd smolvm-guard && cargo test --locked)
```

`tests/openchamber-smolvm.sh` runs `scripts/openchamber-smolvm.sh` with a fake smolvm on `PATH` and the real guard binary; it builds the guard with cargo unless `SMOLVM_GUARD_BIN` names one. It checks the exact `machine create` and `machine exec` arguments, that the guard runs before the machine, that `allow.example.d/60-opencode.txt` parses in the guard, the preflight refusals, and that no argument holds the UI password. `tests/readme-smolvm.sh` checks that this README shows each subcommand of the script and no other one. `tests/migrate-compose-volumes.sh` uses a fake `docker`. `tests/adb-socket-bridge.sh` needs the real `adb` of the Android platform-tools ([ADB Over a Unix Socket](#adb-over-a-unix-socket)).

The GPU test checks the opt-in `compose.yaml` entries, `.env.example`, the `Dockerfile` package, and the `/sys` links, and that only the `compose` stage copies the links and that `compose.yaml` builds that stage. It interpolates the GPU entries of `compose.yaml` with GPU access off and on and compares them with fixed values. It runs `gpu-passthrough/install.sh` against a temporary root with stub `id`, `setfacl`, `getfacl`, and `udevadm` commands, and `/dev/null` as the stand-in render node. It runs `gpu-passthrough/verify.sh` with a stub Chromium that prints fixed renderer strings and a temporary sysfs tree with the link layout of a host AMD render node. It does not use a GPU.

`tests/bootstrap.sh` uses temporary configuration, data, and cache directories, a stub `openchamber` command, and fixed example contents. It also checks the `OPENCHAMBER_UI_PASSWORD_FILE` and `FIGMA_API_KEY_FILE` variables. It does not validate Docker builds or the running applications.

The installer tests use download, checksum, extraction, and installation stubs. They check fixed release URLs and checksums for both architectures, RTK and `actionlint` license extraction and installation, license contents and permissions, unsupported architectures, checksum rejection, the Claude Code version and manifest lookup, Maestro archive extraction and linking, latest and exact version selection, and failed-download cleanup. They do not download or execute release binaries or write to live `/usr/local`. The plugin tests use a fake RTK process; they do not execute the live RTK binary.

Build and test a disposable Android runtime image:

```bash
docker build --platform linux/amd64 --target openchamber -t openchamber-verify .
sh tests/android-runtime.sh
```

The `Update versions` workflow and `tests/android-runtime.sh` use the `openchamber` stage, with the user `node`. The `compose` stage adds the GPU sysfs links for Compose. The last stage, `agent`, is the smolvm image. The Dockerfile defaults `TARGETARCH` to `amd64` for legacy builders. No `--progress` option is required. To test another image, pass its exact name as the first argument:

```bash
sh tests/android-runtime.sh openchamber-isolated:smolvm
```

The runtime test creates a unique disposable named SDK volume and runs two disposable Docker containers with that shared volume. Docker seeds the volume from the image. Both containers use host networking, a read-only root filesystem, user `node`, dropped capabilities, and `no-new-privileges`. The test checks the Android environment paths, SDK and home writes, rejected writes to other `/opt` tool directories, Java, Android CLI startup twice, SDK target listing, ADB and build-tool versions, API 36 files, build-tools 37.0.0, and `android --sdk="$ANDROID_HOME" sdk list`.

The first container checks that the requested packages are missing and runs `android --sdk="$ANDROID_HOME" sdk install build-tools/36.0.0 platforms/android-37.0` directly, without an availability precheck. If an exact package is unavailable, the test surfaces the Android CLI error and fails; it does not substitute another package. The image already contains accepted SDK licenses. The second container checks both installed package artifacts and a marker retained from the first container. It also checks a new SDK write after recreation. Each container uses a fresh anonymous `/home/node` volume, which Docker removes with `--rm`. The script removes the disposable SDK volume on exit.

The test requires Docker, a built image, network access for CLI and SDK downloads, and sufficient Docker storage. It does not start smolvm, the Compose service, or OpenChamber, and it does not check ADB server connectivity or the optional host ADB bind policy. It does not validate Gradle builds or emulator use.

## Unverified Statements

1. No row of the [VM journey](#vm-journey) has run. The runner is tested with a fake smolvm only.
2. The size of the `docker save` archive. The measured file system sum is approximately 5.1 GiB ([Image Size](#image-size)).
3. `--extra-ca-roots` with mediated egress, and which `SSL_CERT_FILE` a `machine exec` process gets (row 15).
4. The hosts that OpenCode providers, the Atlassian sign-in, and OpenChamber need beyond `60-opencode.txt` and the template parts.
5. ADB option A in a machine (rows 7 and 14), option B (row 17), and Android Studio with `ADB_SERVER_SOCKET`.
6. The usbmux socket in a machine (row 8), the emulator with `--nested` (row 9), and WebGL with `--gpu` (row 10).
7. `systemd-analyze verify` did not run on the example units: the development environment has no systemd.
8. The tunnel ingress target `http://localhost:3000` is in the Cloudflare configuration, not in this repository.
9. No Docker build or `docker compose up` ran for the Compose setup in this version. `docker compose config` resolved `compose.yaml`, and the restored Compose files match commit `508b52f` except the build target `compose`.

## License

This project uses the MIT License.

## Acknowledgements

This project uses OpenChamber and OpenCode.
