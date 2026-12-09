#!/usr/bin/env bash
# Copy the Docker Compose volumes and bind folders into the smolvm state
# folder, once. A target folder that exists is skipped.
#
#   scripts/migrate-compose-volumes.sh [--compose-dir DIR] [--project NAME]
#
# The volumes are <project>_opencode-home, the container home, and
# <project>_android-sdk, the container SDK. Where Compose mounted a host
# folder of the checkout over the home volume, the host folder wins.
#
# The copy reads each source as root of the container, because rootless Docker
# maps the owners to a subordinate user ID that the host user cannot read.
#
# Environment: OPENCHAMBER_SMOLVM_HOME, XDG_STATE_HOME (state folder),
# COMPOSE_PROJECT_NAME (default project), MIGRATE_IMAGE (default
# opencode-local:latest, not pulled).
set -euo pipefail

repo=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
state=${OPENCHAMBER_SMOLVM_HOME:-${XDG_STATE_HOME:-$HOME/.local/state}/openchamber-smolvm}
image=${MIGRATE_IMAGE:-opencode-local:latest}
compose_dir=$repo
project=
stage=$state/.migrate
created=()

die() { printf 'migrate-compose-volumes: %s\n' "$*" >&2; exit 1; }
say() { printf '%s\n' "$*"; }

usage() {
  sed -n '2,9p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'
  exit 2
}

# Removes the staging folder. A failed run also removes the target folders
# that this run moved into place, so a retry starts clean.
cleanup() {
  local rc=$?
  trap - EXIT
  rm -rf "$stage"
  if ((rc != 0 && ${#created[@]})); then rm -rf "${created[@]}"; fi
  exit "$rc"
}

# Copies the tree at SRC (a volume name or an absolute host folder) into DEST.
# docker reads SRC as root; the host tar writes without the foreign owner.
copy_tree() {
  docker run --rm --network none --user 0:0 --entrypoint tar \
    -v "$1:/src:ro" "$image" -C /src -cf - . \
    | tar -C "$2" -xf - --no-same-owner
}

require_volume() {
  docker volume inspect "$1" >/dev/null 2>&1 \
    || die "no docker volume $1; start Compose once so that it creates it"
}

migrate_android_sdk() {
  local target=$state/android-sdk volume=${project}_android-sdk
  if [[ -d $target ]]; then
    say "skip: $target exists"
    return 0
  fi
  require_volume "$volume"
  mkdir "$stage/android-sdk"
  copy_tree "$volume" "$stage/android-sdk" || die "copy of $volume failed"
  mv "$stage/android-sdk" "$target"
  created+=("$target")
  say "copied: $volume -> $target"
}

# The bind folder hid the volume content at its guest path, so the host folder
# replaces that subfolder of the staged home.
migrate_home() {
  local target=$state/home volume=${project}_opencode-home
  local spec src path
  if [[ -d $target ]]; then
    say "skip: $target exists"
    return 0
  fi
  require_volume "$volume"
  mkdir "$stage/home"
  copy_tree "$volume" "$stage/home" || die "copy of $volume failed"
  for spec in "config .config/opencode" "data .local/share/opencode" "cache .cache"; do
    src=$compose_dir/${spec%% *}
    path=${spec#* }
    if [[ ! -d $src ]]; then
      say "note: no $src; kept the volume copy"
      continue
    fi
    rm -rf "${stage:?}/home/$path"
    mkdir -p "$stage/home/$path"
    copy_tree "$src" "$stage/home/$path" || die "copy of $src failed"
    say "copied: $src -> $target/$path"
  done
  mv "$stage/home" "$target"
  created+=("$target")
  chmod 700 "$target"
  say "copied: $volume -> $target"
}

parse_args() {
  while (($#)); do
    case $1 in
      --compose-dir)
        [[ $# -ge 2 ]] || usage
        compose_dir=$2
        shift 2
        ;;
      --project)
        [[ $# -ge 2 ]] || usage
        project=$2
        shift 2
        ;;
      *) usage ;;
    esac
  done
}

trap cleanup EXIT
command -v docker >/dev/null || die "docker is not on PATH"
parse_args "$@"

[[ -d $compose_dir ]] || die "no compose folder $compose_dir"
compose_dir=$(cd "$compose_dir" && pwd)
if [[ -z $project ]]; then project=${COMPOSE_PROJECT_NAME:-}; fi
if [[ -z $project ]]; then
  # The Compose default: the folder name in lower case, without the characters
  # that a project name cannot hold.
  project=$(basename "$compose_dir" | tr '[:upper:]' '[:lower:]' | tr -cd 'a-z0-9_-')
fi
[[ -n $project ]] || die "no project name; use --project or set COMPOSE_PROJECT_NAME"

rm -rf "$stage"
(umask 077 && mkdir -p "$stage")

migrate_android_sdk
migrate_home
