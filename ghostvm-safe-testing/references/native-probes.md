# Qualify a Native Call From Its Intended Launcher

Use `--native-probe terminal` for a command meant to run in guest Terminal; use `ghosttools` for a guest-agent shell. The runner launches once, from the staged guest-local workspace. Terminal opens a local `.command` via Launch Services and retains its own TTY and login environment. The requested launcher is not proof of which executable macOS attributes a particular permission to.

## Run the Reference Fixture

From the skill directory, select a [disposable clone](../SKILL.md#select-and-clone) and set an output directory. No extra staging or project-specific script is needed:

```bash
scripts/ghostvm_safe_test.sh --bundle "$clone" --snapshot "$snapshot" \
  --ro "$PWD/assets/native-probe" --rw "$artifacts" --timeout 60 \
  --native-probe terminal --cmd '/bin/bash ./check-finder.sh workspace'
```

`workspace` verifies that the guest's native running-app registry returns Finder's bundle ID. It does not send Finder an Apple Event. To test that separate boundary, use `check-finder.sh apple-event`: it asks Finder for a disk count, reports whether real data came back and does not print disk names. The OS may present a prompt. For a launcher comparison, repeat only a read-only fixture, intentionally, from the same snapshot with the other launcher. The ordinary runner still reverts the clone before each run.

## Interpret the Result

After job submission, read `<run>/native_result.json`: `runner` is the **host** disposition (`passed`, `failed`, `deadline` or `launch_uncertain`); `next` gives the resulting action. `observation` is the last atomic **guest** sample or `null` if none arrived. While a job runs, inspect `<run>/native_observation.json` for its phase, `started`, `before`/`last` console observations and `panel_owners_seen` across samples. Boot or mount failures can precede both files. `--timeout` is the job deadline; transport readiness has its own budget.

| Evidence | Next decision |
|---|---|
| `awaiting_start` vs `running` | Launch acknowledgement is not command start. A started job is not a returned call. Never resend an uncertain launch. |
| `console_unavailable` | Inspect the guest login/onboarding state. Terminal was not launched. A frontmost `loginwindow` or healthy host socket does not establish lock state. |
| `panel_owners` contains `CoreServicesUIAgent`, `UserNotificationCenter`, `SecurityAgent` or `Setup Assistant` | Inspect the actual guest dialog and match its named sender and target. A first-open check, Automation request, unrelated Local Network prompt and administrator sheet require different decisions. The owner alone identifies none of them. |
| `panel_owners: []` / `null` | No known owner observed / observer unavailable. Neither means permission granted or no prompt. A locked or sleeping display may need attention in the guest. |
| `automation_denied` vs `sender_rejected` | For the former, check the actual sender/receiver pair and the sender's Apple Events usage description. For the latter, compare the same read through the service's supported client. A generic `-10000`, `-609` or timeout does not identify either cause. |
| `accessibility_required`, `screen_recording_required`, `approval_denied` or `approval_cancelled` | Record exactly which prerequisite or app decision the call returned. A cancellation can verify the approval path; it cannot verify a screen read. Leave human decisions to the guest operator. |
| `runtime_missing` or `config_mismatch` | Compare the real helper path, profile and resolved CLI under that launcher with the [pinned build](first-launch.md#pin-the-input-before-opening-it). Another `PATH` or profile can change the result without changing consent. |

On a deadline (exit 124) or uncertain launch the runner stops the clone and restores its guard even with `--keep-running`. Inspect a dialog while the sample is live. If the clone already stopped, preserve the result and arrange an attended read-only run if attribution matters; do not replay a write. A completed negative result can remain available with `--keep-running`; use the printed restore command. A timeout has no inferred cause. The passive sampler runs before launch, periodically while pending, and at completion. It does not send Apple Events, inspect titles, capture screenshots, open Settings or answer prompts. It can miss short-lived or unobservable panels. The stricter [snapshot readiness check](headless-automation-gating.md) is a separate operation.

## Adapt a Project Fixture

Use the actual call result, not a model's final prose, echoed arguments, tool list or a successful outer process. Have the fixture write **one** UTF-8 JSON object (at most 8 KiB) to its fresh guest-local `$GHOSTVM_NATIVE_RESULT` before exiting:

| Receipt | What it establishes |
|---|---|
| `{"verified":"native_read"}` | The fixture checked the expected data or fixture identity in the returned payload. Report the specific read; listing an app is not reading its window. |
| `{"verified":"action_readback"}` | The fixture independently read back the expected change. Submission alone is not proof. |
| `{"verified":"discovery"}` | Handshake or tool discovery only; the runner returns nonzero. |
| `{"osstatus":-1743}` or `{"error":"…"}` | Pass only the code or diagnostic from the native reply (including a tool-level error inside an exit-zero client). The supervisor exports a category, not the message. Unrecognized or localized text stays `native_error`. |

Only a verified read/readback **and** workload exit zero pass. A completed negative returns runner exit 1; `workload_exit` records the separate command result. Missing, contradictory or malformed receipts do not pass. The runner does not independently know your application's data contract: keep its assertion in the fixture. Keep command lines free of secrets; the ordinary runner records `--cmd`. Under this profile routine workload output stays in guest Terminal or the guest-local `native-job/launcher.log`, and no Git patch is exported. Export only selected additional artifacts using `$GHOSTVM_ARTIFACT_DIR`.
