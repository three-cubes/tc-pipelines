# MERGE-QUEUE-D1 — GitHub merge queue for PRODUCT repos (re-test vs latest tip)

Status: Accepted (canonical REST-importable template)
Scope: tc-pipelines (CORE governance templates), queue-eligible product repositories
Supersedes (for product repos): kata `docs/adr/ADR-013` (which removed
`merge_group` for "auto-merge, no queue"). See "Reconciliation" below.
Related: SGO-166 (auto-merge-on-green), SGO-168 (this note), SGO-180 (two-profile
rulesets), ADRs STD-MERGE / RULESET-D1 / GATE-HARDEN.

## Decision

Product repos merge to `main` through a **GitHub merge queue** so every PR is
**re-tested against the latest tip** before it lands (the "not-rocket-science"
rule: never merge a green-against-a-stale-base PR that would red `main`). Small
config/data repos may keep **auto-merge, no queue** — their change shape doesn't
carry the semantic-conflict risk a queue exists to catch. Private Team-plan
repositories that cannot enable GitHub merge queues use the documented
**queue-less** strict-status-check profile instead.

The canonical queue configuration lives in
[`governance/rulesets/merge-queue.json`](../rulesets/merge-queue.json):

- **grouping = ALLGREEN** — a group merges only if the whole group is green
  (one red entry fails the group, not just itself).
- **group size** — `min_entries_to_merge: 1`, `max_entries_to_merge: 5`,
  `min_entries_to_merge_wait_minutes: 0`, `max_entries_to_build: 2`.
  - Each entry is still tested once, on top of the entries ahead of it, so
    the group size changes no queue run. It caps how many green entries land
    on `main` in one merge: a burst lands as one push, so the default branch
    runs its post-merge workflows once instead of once per pull request. A
    quiet repository rarely fills a group, so the cap costs it nothing.
    A workflow that acts on each merged pull request after a push to `main`
    must therefore handle several in one push: list the merge commits on the
    push's first-parent chain and act on each.
  - The queue does not hold entries to fill a group
    (`min_entries_to_merge: 1`, no wait): entries already build side by side,
    so waiting would only add latency.
  - `max_entries_to_build` bounds how many entries build at once, and so how
    many runs one failure can throw away: when an entry fails, every entry
    built on top of it rebuilds. At 5, 141 queue runs (10,616 billed minutes,
    28% of the queue's minutes) were rebuilt between 22 and 30 November 2026
    (PLA-1879), so it is 2 (PLA-1883, Dan's decision of 30 November): a
    failure invalidates at most one other run. It was 3 until Amendment 1 made
    most queue runs the smoke tier, then 5 while rebuilds were cheap.
- **allowed merge method** — `MERGE` (the repository's merge-commit policy).
- **check-response timeout** — `check_response_timeout_minutes: 60`, above
  the longest legitimate full-tier run (49 minutes in the 245 queue runs measured
  for PLA-815), so only a hung run fails the entry (a required check that never
  reports within the window fails the entry, not hangs the queue).
- **human break-glass** — the `three-cubes/maintainers` team may bypass for a
  pull request only. GitHub Apps and integrations are not bypass actors, and a
  bypass remains visible in the pull-request audit trail.

## REST application

GitHub supports the `merge_queue` rule in the repository rulesets REST API. Apply
the canonical payload with an installation token that has repository
administration permission:

```sh
gh api "repos/${OWNER}/${REPOSITORY}/rulesets" \
  --method POST \
  --input governance/rulesets/merge-queue.json
```

For an existing ruleset, read its ID by name and use `PUT` with the same payload.
The source file intentionally contains no live numeric ruleset or repository IDs;
those are deployment state and must be discovered from the API at apply time.

## `on: merge_group` — the fan-in check must report on queue events

A merge queue builds a temporary `merge_group` ref and expects the required
checks to report against it. If a product repo's fan-in **"CI gate"** job does
not run on `merge_group` events, the queue can never go green. Add the trigger:

```yaml
on:
  pull_request:
  merge_group:      # required: the fan-in "CI gate" job must report here too
```

The job named **"CI gate"** (the fan-in check-run that
the former `auto-merge-on-green.yml` keyed off; GitHub's native auto-merge now does) must therefore report on BOTH `pull_request` and `merge_group`.

## Reconciliation with kata ADR-013

kata `docs/adr/ADR-013` deliberately **removed** `merge_group` to run
"auto-merge, no queue". This note does **not** reverse that decision globally —
it **scopes** it:

- **Product repos** (kairix): adopt the queue (re-test vs tip). ADR-013's
  no-queue stance is superseded **here only**.
- **Small config / data repos** (kata-shaped): may keep auto-merge-no-queue;
  their diffs don't carry the mid-air-collision risk the queue guards against.

## Rollout (per product repo)

1. Add `merge_group:` to the repo's `ci.yml` `on:` and confirm the "CI gate" job
   reports on it.
2. Harden the gate to `governance/gate-hardening.md` and verify it runs green and
   deterministic (never flip a queue on top of a flaky gate).
3. For a queue-eligible repository, apply
   `governance/rulesets/merge-queue.json` via the repository rulesets API. For a
   private Team-plan repository without merge-queue support, retain the
   queue-less strict-status-check profile.
4. Apply `governance/rulesets/main-product.json` (0-review) via the API.
5. Verify two stacked PRs are each re-tested against the updated tip before merge.

## Amendment 1 — risk-based admission in agent-platform (2026-10-21)

Decided by the maintainer, Dan McMahon, on 2026-10-21 (PLA-815), for agent-platform:

- **Merges are fast and follow risk.** A lane proves the full tier locally
  (`make preflight`) and passes an independent review before it pushes, so the
  queue does not repeat the full tier for every change.
- **The merge queue runs the smoke tier for a change outside the control plane,
  and the full tier for a change to it.** The control plane is everything
  admission and the daily full run trust: every workflow that runs the gate or
  the nightly, every file those workflows and `make preflight`, `check`, `gate`
  and `nightly-digest` execute (the Makefile only forwards to the held
  `gate.sh`), the tier and step definitions, and the CODEOWNERS and ruleset
  files. A change there can alter what judges it, or what justifies a smoke-tier
  merge, so only a fresh full-tier run and a maintainer review admit it.
  `.github/CODEOWNERS` holds that set (ADR-0047), and
  `test_codeowners_control_plane.py` derives it from the workflows and `gate.sh`
  and fails when a file in it is not held. `admission_tier.py` reads the base's
  CODEOWNERS, the single source, and fails closed to the full tier.
- **The full tier runs over `main` once a day.** A push to `main` runs no full
  tier. The scheduled nightly runs `make check-all`, with the host-only projects
  and the systemd boot, so it covers everything a smoke-tier merge skips; a
  change only a base-relative full-tier step can check (one the nightly cannot
  run) runs the full tier in the queue instead; a failure posts a digest of
  the failing steps, their log lines and the SHA on the standing Linear issue and
  sets the re-dispatch signal, and an agent fixes it.
- **Without a merge queue the same tiers apply to the pull request.** A
  repository whose plan has no merge queue (the queue-less profile above) runs a
  pull request at the smoke tier, or the full tier for a control-plane change,
  and merges it with auto-merge on the required checks.

Consequences: a defect that only the full tier finds, or a semantic conflict
between two low-risk changes, can reach `main` and is found by the next nightly,
within a day, rather than by the queue.

Residual risk, accepted: CI cannot verify that `make preflight` actually ran on
the head it admits; no attestation is built. A low-risk change that skipped it
merges on the smoke tier, and the nightly catches what the full tier would have
caught within 24 hours, for the agent loop to fix. For a single-maintainer
system this is the maintainer's accepted risk, not a gap to close. The queue still re-tests every change
against the tip at the smoke tier, so conflicts the static checks and the unit
and contract tests see still eject the entry. The rules are in
[merge admission](../../../execution/docs/standards/merge-admission.md), rule 3.

## Amendment 2 — a pull_request run skips the unit and contract tests behind a merge queue (2026-11-30)

Decided by the maintainer, Dan McMahon, on 2026-11-30 (PLA-1867, under PLA-1865), for agent-platform:

- **On a `pull_request` run the `Gate` job skips `fast-tests`** (all unit and contract tests), when the target branch has
  a merge-commit merge queue. The static steps, the rule catalogue, the secret scan, commit identity and the released
  fragment steps keep running on the pull request. The merge queue runs `fast-tests` on the exact merge result, as
  before, and so do a manual run and the nightly.
- **A control-plane pull request keeps its behaviour**, apart from the same skip on its `pull_request` run: the queue
  still runs its full tier.
- **A branch with no merge-commit queue keeps `fast-tests` on the pull request.** The pull request run is the only run
  before the merge there. The `admission` job reports `merge_queue` beside `tier` (`admission_tier.py --print queue`,
  the same `merge_queue_active` the tier uses); rules that cannot be read mean no queue, so the tests run.
- **The `Quality gate` context still reports on the head.** The `Gate` job runs on every head and skips one step, so the
  fan-in is unchanged; GitHub requires the context on the head before a pull request can enter the queue.
- **One place decides.** `PULL_REQUEST_SKIPPED_STEPS` in `quality-gate.yml` names the skipped step; the `Gate` step
  appends it to `GATE_SKIP`. `test_ci_wiring.py` holds the list to a smoke-tier step id and holds every other event to
  running it.

Measured saving (REST jobs method, each job rounded up to whole minutes): `fast-tests` was about 886 s of the ~22 minute
`Gate` job (run 46251998832, job 141312225443). Ten recent `pull_request` runs of `Quality gate` billed the `Gate` job
at 22, 23, 23, 22, 17, 22, 22, 22, 19 and 17 minutes (mean 20.9). The trusted gate runs the base's `gate.sh` and
`admission_tier.py` (ADR-0047 Amendment 4), so the pull request that introduced the skip ran without it (the `Gate` job
billed 22 minutes, of which `fast-tests` took about 14.5); the first `pull_request` run after the merge is the first
measured after figure, and it is recorded on PLA-1867.

Residual risk, accepted: a defect that `make preflight` missed, which `fast-tests` on the pull request would have
reported, is now found in the merge queue. It ejects the group the pull request is in and every entry behind it, and the
author fixes it from the queue's failure rather than from the pull request's check. The queue still runs the same tests on
the exact merge result, so no change merges without them. The non-required `Candidate gate`, which runs for a change to
the gate's tooling, still runs `fast-tests` on its pull request. The rules are in
[merge admission](../../../execution/docs/standards/merge-admission.md), rules 3 and 4.

## Amendment 3 — a failed shard cancels its sibling shards on a merge-queue run (2026-11-30)

Decided by the maintainer, Dan McMahon, on 2026-11-30 (PLA-1884, under PLA-1879 and PLA-1865), for agent-platform:

- **On a `merge_group` run of `quality-gate.yml`, the first `test-shard` to fail cancels the sibling shards still running.**
  The matrix sets `strategy.fail-fast: ${{ github.event_name == 'merge_group' }}`. A failed required check already drops the
  queue entry, so the shards still running billed minutes for a result nobody can use. What a run checks does not change.
- **`fail-fast` stops only the sibling shards of that one matrix, not the `Gate` job or the fragment jobs.** The shards are
  about 84 of the 133 minutes of a full-tier run; the rest runs to the end as before.
- **`pull_request`, `schedule` and `workflow_dispatch` keep `fail-fast` false**, so a lane sees all its defects at once.
- **`Quality gate` never succeeds on a cancelled shard.** The matrix job concludes `failure`, its fan-in counts any result but
  `success` as a failure, and `SKIPPED_PASSES` names skips only.
- **No job and no permission is added**: every gate job stays read-only (`test_codeowners_control_plane.py`).
- **Rejected:** a watcher job that polls the run and cancels it through the REST API. It needs `actions: write`, holds one
  runner for the whole wall time of every run, passing runs included (about 10,237 billed minutes over 22 to 30 Nov, against at
  most 10,657 saved), and it relaxes the read-only rule. Also rejected: a cancel step in every job (`actions: write` beside
  pull request code), and ordering the cheap checks first (the test shards are most of the minutes).

Measured before (REST jobs method, 22 to 30 Nov 2026): 78 failed full-tier queue runs billed 10,657 minutes, about 145 each
(PLA-1879). The first failing queue run after the merge is the first measured after figure, recorded on PLA-1884 and
PLA-1865. The rules are in [merge admission](../../../execution/docs/standards/merge-admission.md), rule 4.


## Amendment 4 — fast-tests through Nx, from a cache only main writes (2026-11-30)

Decided by the maintainer, Dan McMahon, on 2026-11-30 (PLA-1866, under PLA-1865; option 1 of the issue), for agent-platform.
Design: [`specs/1866-fast-tests-nx-cache/`](../../../specs/1866-fast-tests-nx-cache/plan.md).

The smoke tier's `fast-tests` step ran one `pytest` over the repository, outside Nx: 11,605 tests in 886 s on a 4-vCPU
runner, on every merge-queue run, with no cache and no selection. Merge admission rule 3 said both "the unit and
contract tests of the affected projects" and "every unit and contract test"; the code did the second.

- **Every unit and contract test still counts, so the rule is the second one and rule 3 now says only that.** The step
  runs each Python project's `fast-test` Nx target (the project's `test` inputs, the markers
  `(unit or contract) and not soak`, no coverage), plus a remainder run for any `pytest.toml` `testpaths` entry no
  project holds. A project that has no change in its task hash replays its earlier passing result instead of running.
  This is not affected-only selection (option 2, declined): a replay is a result recorded for an identical hash, and a
  project whose hash changed runs.
- **Only main writes the cache.** The nightly (`nightly.yml`) runs `fast-tests` with an empty cache directory
  (`FAST_TESTS_CACHE_MODE=record` empties it and makes the loopback cache server answer every read with a miss, so every project runs and every pass is stored; PLA-2129), then saves
  `.nx/fast-tests-cache` on `main` only. After every push to `main`, `fast-tests-cache.yml` restores the newest entry, runs
  `fast-tests` with `FAST_TESTS_CACHE_MODE=update` (a hit replays; a miss runs and is stored beside the others) and saves the
  directory when it stored something, so the queue restores main's latest passes rather than the nightly's (PLA-2224). `quality-gate.yml` restores it with `actions/cache/restore` on every event and
  saves nothing, so a pull request cannot write an entry another run trusts, and GitHub's per-ref cache scope keeps a
  pull request's own entries from reaching `main` or the queue. Nx stores only a task that passed.
- **A read audit holds the hash to what the tests read** (the failure of PLA-1538: an input the hash did not cover let
  five broken tests pass unseen). Each `fast-test` task runs under `assurance/checks/read_audit/`, which records the
  workspace files the tests open or probe, the directories they list, the directories the import system searches, and the
  programs they start, as a cached output of the task. `fast_tests.py` fails the step when a replayable project reads a file
  outside its project, its dependencies and its declared inputs (`[tool.tc_sdlc] test_inputs`), when a listed directory is not
  covered by a pattern for any file in it, and when the tests start a program the audit cannot see into, unless the project
  is declared non-replayable (`test_replay = false`), which runs every time and is not held to its inputs. No root file is
  exempt. What pytest, the editable-install finders and the import system do on their own is not a read by a test; the
  plugin the root `addopts` loads (`assurance/fitness/src`) is an input of every project. The directories every run's import
  system searches are covered by a digest of their Python module names (`read_audit/search_names.py`, a runtime input), so
  a module added ahead of the one imported reruns every project, and an edit to a module reruns none from there.
- **The nightly is also the backstop.** It runs every project fresh, so a stale entry the audit could not see is found
  within a day and the saved cache holds only that run's passes.

Consequences: a smoke-tier run costs the projects whose hash changed, and a project whose tests read most of the
repository (`assurance-checks`) declares most of it and runs on most changes. The audit makes that cost visible instead
of hiding a stale pass.

Residual risk, accepted: the audit sees Python's file, directory and probe events and the spawns it can classify. A
program the tests start that reads workspace files it was not handed, or reads of a path the import system loads from a
valid bytecode cache, are not seen; the nightly's empty-cache run finds a stale replay of either within a day, the same
24-hour bound as Amendment 1. The minutes saved are recorded in the pull request that introduced this
amendment.

## Amendment 5 — the merge queue is a thin check (2026-12-09)

Decided by the maintainer, Dan McMahon, on 2026-12-09 (PLA-2333, batch 2 of P-PLA-93), for agent-platform. Measured over 14 days:
594 queue runs for 369 merges, a median of 27 min from entering the queue to merging, 90 min at p90, and 4 clear real
catches among the failures. A full-tier entry billed 70 to 200 job-min and took 21 to 45 min, and every failure restarted the
entries behind it.

- **A pull request runs by risk.** A change to a held path (the control-plane list, or a queue-only step's paths) runs the
  full tier on the pull request; any other change runs the smoke tier. The `Quality gate` context is required to enter the
  queue, so the full tier has passed on the head before the queue sees it. (Before this, a pull request behind a
  merge-commit queue always ran the smoke tier.)
- **A merge-queue entry runs the smoke tier,** including the `fast-tests` of the affected projects on the merge result
  (Amendment 2 is unchanged), **unless a held path its pull request changed was also changed on the queue's base**, main and
  the entries ahead, since the pull request branched. Then the full tier did not see the combination and the entry runs the
  full tier. An entry git cannot read, or one that is not a merge commit, runs the full tier when it changes a held path.
- **`Main verify` backstops what the thin queue does not see.** `main-verify.yml` runs the full tier over main, checked every 6 hours, once 6 merges
  changed a held path since the last verified head (the Nightly is the floor below that), with `BASE` the head of the last successful `Main verify` or Nightly run, and raises
  `ci:main-verify:failing` when it fails (`report-run.yml`). A red run has the owner of a red Nightly: a Linear issue labelled
  `needs-redispatch` that the loop picks up. Any change that merged on the smoke tier is found after 6 held merges (about 12 hours), or by the Nightly, where
  Amendment 1 allowed 24.
- **`max_entries_to_build` stays 2.**

Consequences: a clash visible only to the full tier, between changes to different files, can reach main and stays there for up
to about 12 hours (24 at worst). A held change pays the full tier on its pull request, so its minutes move from the queue to the pull request and
the queue's cost per merge falls to the smoke entry's about 15 job-min. Rolled back by reverting the pull request that
introduced this amendment.
