#!/usr/bin/env bash

# Return 0 for an exact clone-local name, 1 for absent, 2 for an unreadable inventory.
snapshot_exists() {
    local bundle=$1 name=$2 listing line
    listing="$(vmctl snapshot "$bundle" list)" || return 2
    [[ -n "$name" ]] || return 1
    # Disambiguate the empty-list message from a real snapshot with that literal name.
    [[ "$listing" != "No snapshots." || -d "$bundle/Snapshots/No snapshots." ]] || return 1
    while IFS= read -r line; do
        [[ "$line" == "$name" ]] && return 0
    done <<<"$listing"
    return 1
}

require_revert_snapshot() {
    local bundle=$1 name=$2 option=$3
    if snapshot_exists "$bundle" "$name"; then
        return 0
    elif [[ $? -eq 2 ]]; then
        printf 'Could not list snapshots for %q.\n' "$bundle" >&2
    else
        printf 'Snapshot %q not found on %q.\n' "$name" "$bundle" >&2
    fi
    printf 'No VM state was changed. List snapshots on this clone, then retry with %s and an existing name:\n  vmctl snapshot %q list\n' "$option" "$bundle" >&2
    return 1
}
