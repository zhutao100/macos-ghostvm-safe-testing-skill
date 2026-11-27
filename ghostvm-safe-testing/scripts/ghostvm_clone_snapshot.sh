#!/usr/bin/env bash
set -euo pipefail

usage() {
    printf '%s\n' 'Usage: ghostvm_clone_snapshot.sh <Source.GhostVM> <snapshot>' \
        'Create a stopped, disposable bundle beside the source and print its path.' \
        'The clone-local snapshot keeps the selected name. Use the source VM release on PATH.'
}

action_required() {
    printf 'ACTION REQUIRED (human)\n%s\n' "$*" >&2
    exit 1
}

if [[ ${1:-} == -h || ${1:-} == --help ]]; then
    usage
    exit 0
fi
[[ $# -eq 2 ]] || {
    usage >&2
    exit 1
}

source_arg="${1/#\~\//$HOME/}"
source_bundle="$(CDPATH='' cd -- "$source_arg" && pwd -P)" || action_required "Source bundle not found: $1"
source_name="${source_bundle##*/}"
snapshot="$2"
[[ "$source_name" == *.GhostVM ]] || action_required "Expected a .GhostVM bundle: $source_bundle"
[[ -n "$snapshot" && "$snapshot" != */* && "$snapshot" != . && "$snapshot" != .. ]] ||
    action_required "Specify an existing snapshot name, not a path."

scripts="$(cd -- "$(dirname "$0")" && pwd)"
"$scripts/ghostvm_doctor.sh" --bundle "$source_bundle" --snapshot "$snapshot" --no-start >&2

state="$(vmctl status "$source_bundle" | sed -n 's/^State: //p')"
case "$state" in
    stopped | suspended | suspended\ *) ;;
    *) action_required "Source state is '${state:-unknown}'. Use a stopped or suspended source; this helper will not stop it." ;;
esac

snapshot_dir="$source_bundle/Snapshots/$snapshot"
links="$(/usr/bin/find "$snapshot_dir" -type l -print -quit)"
[[ ! -L "$source_bundle/Snapshots" && -z "$links" ]] ||
    action_required "Expected a self-contained snapshot, not symlinks: $snapshot_dir"

id="$(uuidgen)"
clone="${source_bundle%/*}/${source_name%.GhostVM}-test-${id:0:8}.GhostVM"
mkdir "$clone"
trap 'rm -rf -- "$clone"' EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

/bin/cp -cR "$snapshot_dir/." "$clone/"
vmctl discard-suspend "$clone" >&2
vmctl snapshot "$clone" create "$snapshot" >&2

trap - EXIT INT TERM
printf '%s\n' "$clone"
