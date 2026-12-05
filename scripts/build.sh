#!/usr/bin/env bash
set -euo pipefail
if [[ $# -lt 2 ]]; then
    echo "Usage: build.sh ABI NDK_DIRECTORY [build.py options]" >&2
    exit 2
fi
root="$(cd -- "$(dirname -- "$0")/.." && pwd)"
ndk="$(realpath "$2")"
# Each native command gets the explicit sanitized environment in build.py.
exec python3 "$root/scripts/build.py" "$1" --ndk "$ndk" "${@:3}"
