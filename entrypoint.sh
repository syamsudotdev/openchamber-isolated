#!/bin/sh
set -eu

bootstrap_error() {
  printf 'OpenCode bootstrap: %s\n' "$*" >&2
  exit 1
}

# Check each component before mkdir or copy can follow a destination symlink.
check_directory() (
  directory=$1
  while [ "$directory" != / ] && [ "${directory%/}" != "$directory" ]; do
    directory=${directory%/}
  done
  case "$directory" in
    /) return ;;
    '') bootstrap_error 'empty configuration directory' ;;
  esac
  parent=$(dirname "$directory")
  if [ "$parent" != "$directory" ]; then
    check_directory "$parent"
  fi
  if [ -L "$directory" ]; then
    bootstrap_error "unsafe directory symlink: $directory"
  fi
  if [ -e "$directory" ] && [ ! -d "$directory" ]; then
    bootstrap_error "directory collision: $directory"
  fi
)

seed_directory() (
  source_dir=$1
  destination_dir=$2
  check_directory "$destination_dir"
  mkdir -p "$destination_dir"
  for source in "$source_dir"/* "$source_dir"/.[!.]* "$source_dir"/..?*; do
    [ -e "$source" ] || [ -L "$source" ] || continue
    destination=$destination_dir/${source##*/}
    if [ -L "$source" ]; then
      bootstrap_error "unsupported bundled symlink: $source"
    elif [ -d "$source" ]; then
      seed_directory "$source" "$destination"
    elif [ -f "$source" ]; then
      # -L also detects dangling symlinks, which belong to the user.
      if [ ! -e "$destination" ] && [ ! -L "$destination" ]; then
        cp -n "$source" "$destination"
      fi
    else
      bootstrap_error "unsupported bundled file: $source"
    fi
  done
)

bootstrap_source=${OPENCODE_BOOTSTRAP_DIR:-/opt/bootstrap/opencode}
[ -d "$bootstrap_source" ] || bootstrap_error "missing source directory: $bootstrap_source"
seed_directory "$bootstrap_source" "$OPENCODE_CONFIG_DIR"

gradle_source=${GRADLE_BOOTSTRAP_DIR:-/opt/bootstrap/gradle}
[ -d "$gradle_source" ] || bootstrap_error "missing source directory: $gradle_source"
seed_directory "$gradle_source" "${GRADLE_USER_HOME:-$HOME/.gradle}"

# The bundled gradle.properties points java.io.tmpdir here; Java does not create it.
mkdir -p \
  "$OPENCODE_DATA_DIR" \
  "$XDG_CACHE_HOME/opencode" \
  "$XDG_CACHE_HOME/opencode-runtime/tmp" \
  "$OPENCHAMBER_DATA_DIR"

# NAME_FILE names a file that holds the value of NAME, so the value stays out
# of the `smolvm machine exec` arguments. The file wins over NAME.
load_secret() {
  [ -n "$2" ] || return 0
  [ -r "$2" ] || bootstrap_error "cannot read $1_FILE $2"
  secret=$(cat "$2")
  [ -n "$secret" ] || bootstrap_error "empty $1_FILE $2"
  export "$1=$secret"
}
load_secret OPENCHAMBER_UI_PASSWORD "${OPENCHAMBER_UI_PASSWORD_FILE:-}"
load_secret FIGMA_API_KEY "${FIGMA_API_KEY_FILE:-}"
unset secret

exec openchamber \
  --foreground \
  --host 0.0.0.0 \
  --port "${OPENCHAMBER_PORT:-3000}"
