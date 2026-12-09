#!/usr/bin/env bash
# Checks that README.md matches the subcommands of scripts/openchamber-smolvm.sh.
# The expected subcommands are a literal list, not read from the script:
#   1. the dispatch of the script has exactly these subcommands
#   2. the usage lines at the top of the script name exactly these subcommands
#   3. the commands in the code blocks of README.md show each subcommand, and
#      no other one
#   4. README.md names no other subcommand
#   5. README.md has no Docker Sandboxes step
#   6. README.md has `docker compose` only in "Migrate from Docker Compose"
# Run from the repository root: bash tests/readme-smolvm.sh
set -euo pipefail

root=$(cd "$(dirname "$0")/.." && pwd)
script=${OPENCHAMBER_SMOLVM_SCRIPT:-$root/scripts/openchamber-smolvm.sh}
readme=${OPENCHAMBER_README:-$root/README.md}
expected='login
serve
start
status
stop
url'
failed=0
pass() { printf 'PASS: %s\n' "$1"; }
fail() { printf 'FAIL: %s\n' "$1"; failed=1; }
# A list as one line of words.
words() { tr '\n' ' ' <<<"$1" | sed 's/ *$//'; }
# The lines of $1 that are not in $2; both are sorted lists.
extra() { comm -23 <(printf '%s\n' "$1") <(printf '%s\n' "$2") | sed '/^$/d'; }

# 1. The case on $1 at the end of the script.
dispatch=$(sed -n '/^case \${1:-} in$/,/^esac$/p' "$script" | sed -n -E 's/^  ([a-z]+)\).*/\1/p' | sort -u)
if [[ $dispatch == "$expected" ]]; then pass "script dispatch: $(words "$dispatch")"
else fail "script dispatch: got '$(words "$dispatch")', want '$(words "$expected")'"; fi

# 2. The usage lines, "#   scripts/openchamber-smolvm.sh <subcommand> ...".
usage=$(sed -n -E 's|^#   scripts/openchamber-smolvm\.sh ([a-z]+).*|\1|p' "$script" | sort -u)
if [[ $usage == "$expected" ]]; then pass "script usage lines: $(words "$usage")"
else fail "script usage lines: got '$(words "$usage")', want '$(words "$expected")'"; fi

# 3. Command lines inside the fenced code blocks of README.md.
shown=$(awk '/^ *```/ { inside = !inside; next } inside' "$readme" \
  | sed -n -E 's|^ *scripts/openchamber-smolvm\.sh ([a-z]+).*|\1|p' | sort -u)
if [[ $shown == "$expected" ]]; then pass "README.md code blocks show: $(words "$shown")"
else fail "README.md code blocks: got '$(words "$shown")', want '$(words "$expected")'"; fi

# 4. Every mention of a subcommand, in code and in text.
named=$(grep -o -E 'openchamber-smolvm\.sh [a-z]+' "$readme" | sed 's/.* //' | sort -u || true)
unknown=$(extra "$named" "$expected")
if [[ -z $unknown ]]; then pass "README.md names only script subcommands"
else fail "README.md names subcommands that the script does not have: $(words "$unknown")"; fi

# 5. No Docker Sandboxes command, product name, kit schema, or kit kind.
hits=$(grep -n -i -E '\bsbx\b|docker sandboxes|sandbox-kit|kind: workload|com\.docker\.sandbox' "$readme" || true)
if [[ -z $hits ]]; then pass "README.md has no Docker Sandboxes step"
else fail "README.md still names Docker Sandboxes:
$hits"; fi

# 6. `docker compose` outside the migration section.
hits=$(awk '/^## / { migrate = ($0 == "## Migrate from Docker Compose") }
  /docker compose/ && !migrate { print NR ": " $0 }' "$readme")
if [[ -z $hits ]]; then pass "README.md has docker compose only in the migration section"
else fail "README.md has docker compose outside the migration section:
$hits"; fi

exit "$failed"
