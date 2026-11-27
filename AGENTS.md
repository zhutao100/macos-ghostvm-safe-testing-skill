# AGENTS.md

This repo is an **agent skill bundle**. The installable production artifact is:

- `ghostvm-safe-testing/`

Everything else exists to support that skill (scripts, assets, references).

## Repo map

- `ghostvm-safe-testing/SKILL.md` — primary entrypoint (keep it concise; progressive disclosure)
- `ghostvm-safe-testing/scripts/` — executable helpers used by agents
  - `ghostvm_doctor.sh` — host + VM sanity checks
  - `ghostvm_guest_ready.sh` — full developer readiness (CLT, optional Python, Rosetta, GhostTools and Xcode UI testing); `--python-network-only` checks the selected Python.app echo and console independently of developer tools
  - `ghostvm_guest_os_check.py` — read-only guest OS/build and usable-memory verification against the configured allocation
  - `ghostvm_guest_privacy_seed.py` — offline guest-disk seeding for Local Network defaults, Safari JavaScript-from-Apple-Events preference, baseline TCC rows, and Xcode UI-testing TCC candidates
  - `ghostvm_guest_tune_automation.py` — offline vanilla macOS tuning for disposable automation snapshots (updates, lock timing, Time Machine, Spotlight)
  - `ghostvm_automation_guard.py` — host-side preflight/apply/restore guard for GhostVM config and helper defaults
  - `ghostvm_guest_bootstrap_xcode_ui_testing.sh` — in-guest root bootstrap for Xcode UI-testing prompts (Automation Mode, Developer Tools, Xcode first launch)
  - `ghostvm_prepare_headless_automation.sh` — revert base snapshot → offline seed → optional priming → create prepared snapshot
  - `ghostvm_prepare_xcode_ui_testing.sh` — convenience wrapper for standard Xcode/XCTest UI-testing snapshot prep
  - `ghostvm_safe_test.sh` — safe ‘revert → copy → run → export’ loop
- `ghostvm-safe-testing/assets/` — copy-ready templates for per-project configuration
- `ghostvm-safe-testing/config/` — skill-local config templates and git-ignored machine-local VM inventory
  - `local-vms.example.json` — tracked machine-local VM resource template
  - `local-vms.json` — git-ignored local VM resource inventory; consult and update before asking users for VM paths/snapshots
- `ghostvm-safe-testing/references/` — deeper docs for edge cases / troubleshooting
  - `headless-automation-gating.md` — rationale + operational patterns for TCC and Local Network gating
  - `macos-dev-testing-ready.md` — fresh macOS readiness checklist
  - `automation-tuning.md` — guest tuning and GhostVM host-side guard rationale
  - `guest-os-upgrades.md` — in-guest upgrade boundaries, restart handling, OS/memory verification, and prepared-snapshot publication
  - `troubleshooting.md` — host/guest remediation steps
- `.agents/skills/update-ghostvm-safe-testing-skill/` — repo-internal skill for keeping this repo in sync with a local GhostVM source checkout

## Working conventions for edits

1. **Keep `SKILL.md` focused**
   - Aim for <500 lines.
   - Put deep troubleshooting and rationale in `references/` and link from `SKILL.md`.

2. **Prefer scripts over brittle prompt instructions** when determinism matters
   - For VM state transitions, snapshot operations, disk-image edits, or `config.json` mutation, prefer updating scripts.

3. **Default to snapshot-driven prep for privacy gating**
   - Treat `clean-state` → offline seed → `automation-ready` as the normal preparation path.
   - Treat `clean-state` → `--xcode-ui-testing` → `xcode-ui-ready` as the normal path for XCTest/macOS UI tests.
   - Do not delete or overwrite existing snapshots unless the user explicitly instructs it; pass `--replace-snapshot` only for that explicit overwrite.
   - Use interactive priming only for approvals that are intentionally outside the seeded baseline.

4. **Keep the prep boundary correct**
   - Edit privacy state while the VM is stopped.
   - Keep Automation Mode / Developer Tools setup as a guest-root bootstrap because it is not solved by `TCC.db` edits.
   - Allow `GHOSTVM_GUEST_SUDO_PASSWORD` only for disposable guests when noninteractive sudo is required; never persist guest passwords in docs/configs.
   - Do not move baseline TCC/Local Network setup back into guest-live instructions unless there is a concrete reason.
   - If a change depends on guest identity, extend `--tcc-client`, `--tcc-bundle-id`, `--appleevent-target`, `--user`, `--xcode-app`, or the references docs.
   - If you add shared folders in VM settings or `config.json`, especially temp/ephemeral host paths, remove them or restore the prior shared-folder settings before wrapping up.
   - Use `ghostvm_automation_guard.py` for temporary config/default changes instead of hand-editing `config.json` without a restore state.

5. **Be explicit about assumptions**
   - macOS 15+ on Apple Silicon
   - GhostVM installed
   - `vmctl` on PATH; test preparation's default argv with `/bin/bash` (stock macOS 3.2) and a mock `vmctl`, not only Homebrew Bash
   - prepared VM with GhostTools running
   - local VM resources may be documented in `ghostvm-safe-testing/config/local-vms.json`
   - for macOS 27 protected TCC stores, select the guest UID with `--user-uid`; read `ghostvm-safe-testing/references/runtime-compatibility.md` before changing discovery or cross-version behavior
   - host `/health` is not guest readiness; require a parsed successful guest `exitCode`
   - pin v2/v3 selection with a private wrapper directory on `PATH`, not a global CLI replacement
   - keep long jobs detached with atomic artifact completion; an exec timeout does not override v3's transport idle limit
   - use the shared `ghostvm_remote_exec.py --wait-ready` probe for startup gates; do not duplicate short shell retry loops or retry mutating guest commands
   - require completed guest results for Python, Local Network and Xcode prerequisites. The optional GhostTools-shell browse only triggers interaction; never use it or a transport timeout as a readiness or snapshot verdict. Test the intended launcher with real data.
   - for OS upgrades, follow `references/guest-os-upgrades.md`; do not use host IPSW restore or the reverting safe-test loop, and require target guest `sw_vers` plus healthy usable memory before publication
   - preparation reverts its base snapshot; after upgrading, create a new base rather than preparing from the old `clean-state`
   - guest exec is possible with a locked console; require an unlocked session and completed human-only Setup Assistant before UI validation or unattended snapshot publication
   - before consolidating upgrade candidates, inspect newer current sessions rather than reverting away completed onboarding; cold readiness can differ from resumed readiness

6. **Prefer keeping VMs running when reuse is likely**
   - Use `--keep-running` for safe-test runs that are likely to need follow-up guest commands, log inspection, or iterative UI work.
   - Validate the clone-local revert name before stopping a VM. Missing snapshots must not interrupt active jobs or implicitly capture the current disk. At the end of a kept-running session, stop and restore its guard.

7. **Error handling policy**
   - Scripts should fail fast with concrete, actionable output.
   - When prerequisites are missing, print an "ACTION REQUIRED (human)" section.
   - Do not edit a running Bash helper in place: its interpreter can read later blocks at stale file offsets. Stop/restore the owned run or test a separate staged copy.

## Local checks

### Static checks (no GhostVM required)

```bash
python3 tools/check.py
```

This checks every shell helper individually and captures noisy tests. Exercise changed CLI `--help` paths too. Keep native builds and UI tests inside owned disposable VMs, not on the host. Record exact native combinations and measured outcomes in `validation.json`.

For explicitly requested prepared-snapshot repair, follow `ghostvm-safe-testing/references/runtime-compatibility.md#prepared-snapshot-maintenance`. Preserve backups outside snapshot discovery and never boot/revert/discard-suspend the user's original current state. Verify publication from a new clone and compare original disk/config/saved-memory metadata before finishing.

For explicitly authorized whole-VM replacement without backups, use `ghostvm-safe-testing/references/guest-os-upgrades.md#whole-vm-consolidation` instead. Replace only the named originals and histories, remove obsolete task clones, verify the canonical destinations, and update inventory capabilities honestly when GUI prerequisites remain blocked.

### Runtime checks (requires GhostVM)

```bash
# Select the source VM and snapshot from the inventory; do not boot the source.
ghostvm-safe-testing/scripts/ghostvm_doctor.sh --vm "$vm" --snapshot "$snapshot" --no-start
# Use the snapshot created on the owned clone. The runtime doctor stops a clone it starts.
ghostvm-safe-testing/scripts/ghostvm_doctor.sh --vm "$clone" --snapshot "$clone_snapshot"

# dry-run config write
mkdir -p /tmp/ghostvm-ro-dry-run /tmp/ghostvm-rw-dry-run
ghostvm-safe-testing/scripts/ghostvm_configure_shares.py \
  --vm "$clone" \
  --ro /tmp/ghostvm-ro-dry-run \
  --rw /tmp/ghostvm-rw-dry-run \
  --dry-run

# build a prepared automation snapshot
ghostvm-safe-testing/scripts/ghostvm_prepare_headless_automation.sh \
  --vm "$clone" \
  --base-snapshot "$clone_snapshot" \
  --snapshot automation-ready

# Xcode/XCTest UI-testing snapshot
ghostvm-safe-testing/scripts/ghostvm_prepare_headless_automation.sh \
  --vm "$clone" \
  --base-snapshot "$clone_snapshot" \
  --snapshot xcode-ui-ready \
  --xcode-ui-testing \
  --user agent
```

## Style

- Bash: `set -euo pipefail`, small functions, `--help` support.
- Python: modern stdlib only; keep dependencies at 0.
- Avoid adding new required external tools (`jq`, `gsed`, etc.) unless you also provide a fallback.
