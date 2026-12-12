---
type: adr-policy
id: ADR-POLICY
title: ADR consolidation, home, and namespacing policy (org go-forward)
status: accepted
date: 2026-07-02
owner: "@three-cubes/maintainers"
supersedes: []
superseded_by: []
related:
  - governance/decisions/ADR-INDEX.md
  - governance/STANDARDS.md
  - governance/AUTONOMOUS-DELIVERY-STANDARD.md
  - governance/standards/ai-sdlc-product-architecture.md
  - docs/IMPLEMENTATION.md
linear:
  - SGO-176
  - SGO-179
---

# ADR-POLICY — where architecture decisions live, and how they are numbered

> This is the **go-forward policy** for Architecture Decision Records across the Three Cubes
> paved road (tc-pipelines, tc-fitness, tc-agent-zone, kairix, kata). It records **one rule** —
> org-wide cross-cutting decisions are canon *here*; product decisions stay in their repo — and
> the **namespacing** that lets a cross-repo index exist without renumbering anything. The
> per-repo product decisions themselves are indexed in
> [`ADR-INDEX.md`](README.md); this file is the org register + the rules.

## Context

The org's paved-road decisions were made real in code and prose before they were ever written as
numbered ADRs. Roughly twenty org-wide, cross-cutting decisions are **embedded** across
`governance/STANDARDS.md`, `governance/gate-hardening.md`, `governance/AUTONOMOUS-DELIVERY-STANDARD.md`,
`governance/standards/ai-sdlc-product-architecture.md`, the `governance/`
templates (rulesets, CODEOWNERS, dependabot, renovate), and `docs/IMPLEMENTATION.md`. They already carry short, stable,
**prefixed handles** in that prose — `STD-MERGE`, `STD-IDENTITY`, `RULESET-D1`, `CODEOWNERS-D1`,
`GATE-HARDEN`, `DEP-D1`, `QG-CONVERGE`, `SONAR-HANDOFF`, `MUT-RATCHET`, `REPO-MERGE`, `WIF-D1..D5`,
`VERS-D1`, `COST-D1/2` — not `ADR-###` numbers.

Meanwhile each **product** repo keeps its own `ADR-###` series in its own `record_dir`
(tc-agent-zone `docs/decisions/`, kairix `docs/architecture/`, kata `docs/adr/`), enforced per-repo
by the tc-fitness `adr_number_unique` core check. Because every repo starts its own count, the same
number means different things in different repos (every repo has an `ADR-013`), and one repo
(tc-agent-zone) even has the **same number twice** across two directories. A naive "renumber
everything into one global series" would break every inbound cross-reference, churn `git blame`, and
violate `guard-forward-only` (Autonomous Delivery Platform decision D2 — no history rewrite).

We need a cross-repo index and a collision fix **without** a global renumber.

## Decision

1. **Org-wide, cross-cutting decisions are canonical in tc-pipelines under `governance/decisions/`.**
   They keep their existing **prefixed IDs** (`STD-*`, `*-D#`, `GATE-HARDEN`, `QG-CONVERGE`, ...) —
   they are **not** renumbered into an `ADR-###` series. This file is their single register (below);
   the authoritative prose each one points at remains the source of record and is not restated here.

2. **Product / repo-local ADRs stay in their repo.** They converge on the repo's `record_dir` and
   the filename pattern `^ADR-\d{3}-.+\.md`, keep **per-repo numbering** (no global renumber), and
   remain owned and evolved by that repo.

3. **Cross-repo disambiguation is by a frontmatter `alias`, not by renumbering.** Each product ADR
   gains a namespaced, org-unique handle via a `alias:` frontmatter field:
   - tc-agent-zone → `TAZ-ADR-###`
   - kairix → `KAI-ADR-###`
   - kata → `KATA-ADR-###`

   The alias is **additive**: the file name and the repo-local `id: ADR-###` are unchanged, so the
   cross-repo index and any cross-repo reference can name a decision unambiguously while each repo's
   own numbering is untouched.

   ```yaml
   ---
   type: adr
   id: ADR-017          # repo-local number — unchanged; the adr_number_unique key
   alias: KAI-ADR-017   # org-stable, cross-repo-unique handle (namespace + number)
   title: Deployment architecture
   status: accepted
   supersedes: []
   superseded_by: []
   ---
   ```

4. **`adr_number_unique` is preserved by construction.** The namespace lives in frontmatter, not in
   the filename, so no repo has to renumber and the check's within-`record_dir` invariant is never
   disturbed. Cross-repo same-numbers never collide because the `alias` disambiguates them. The one
   real violation the register must not paper over is **intra-repo, cross-directory** (see below).

5. **Additive and forward-only.** Decisions are appended, never deleted or renumbered. Supersession
   is recorded with a `superseded_by:` banner on the old record pointing at the new one (D2,
   guard-forward-only). Reconciling a product ADR against an org decision (e.g. kata `ADR-013` vs
   `STD-MERGE`) is done with an amendment/superseded-by banner on the product ADR, never by moving it
   out of its home repo.

6. **A status is one word of one list, and the index is generated (PLA-2339).** An ADR's status is Proposed, Accepted,
   Superseded, Withdrawn or Rejected, in its front matter `status:` or its `Status:` line, with any date after the word.
   `assurance/checks/adr_index.py` renders `README.md` from the files; the `structure` step fails a stale index and any
   other status word, with a `fix:` and a `next:` line.

## The org-level register (canonical here)

Home repo for every row below is **tc-pipelines**. Each is a decision already in force; this table
gives it a durable ID + one-line statement + its source of record. It does not restate the
authoritative text — read the source.

| ID | Decision (one line) | Source of record |
|---|---|---|
| `STD-IDENTITY` | Agents author every commit + PR as the canonical `three-cubes-agent` GitHub App, never a human identity — so review is possible and attribution is clean. | `STANDARDS.md` §4; `AUTONOMOUS-DELIVERY-STANDARD.md` D1; `README.md` (agent identity); `AGENTS.md` |
| `STD-MERGE` | Autonomous-on-green for ordinary work; HITL only on the control plane; de-churned (no forced up-to-date rebase, no stale-dismiss); never merge over a red gate. | `STANDARDS.md` §4–5; `AUTONOMOUS-DELIVERY-STANDARD.md` D3; `gate-hardening.md` |
| `RULESET-D1` | The org-level `main` rulesets: block deletion + force-push; PR required with **0 approvals (autonomous)** on product repos (**1** on CORE) + code-owner review; **not strict** (no forced rebase) + **no stale-dismiss** (approvals stick); required checks = Quality gate + no-attribution. | `governance/rulesets/main-product.json` / `main-core.json` / `main-baseline.json`; `governance/README.md` |
| `CODEOWNERS-D1` | Two-tier review routing: only the control plane (the gate's own definition) is owned — **no `* @OWNER`** — so work merges autonomously while gate-defining changes need a human. agent-platform's held set is defined by ADR-0047. | `governance/CODEOWNERS`; `governance/README.md`; ADR-0047 (agent-platform) |
| `GATE-HARDEN` | Before a repo flips to 0-review its gate must clear the Gate-Hardening bar — a hard bar on new/changed code + monotonic ratchet on legacy debt, determinism non-negotiable. **Harden then flip, never flip first.** | `governance/gate-hardening.md` |
| `QG-CONVERGE` | The reusable Python gate shrinks to `checkout → setup-uv-cached → uv run tc-fitness run`; every step lives in each repo's `[tool.tc_fitness]`, so `make check == CI` by construction. | `.github/workflows/python-quality-gate.yml`; `STANDARDS.md` §2–3; `CHANGELOG.md` |
| `MUT-RATCHET` | Mutation is diff-scoped and ratcheted: an escaped mutant on a changed line fails; the survivors baseline only ratchets down; Mutation is **not currently a required status check** (deferred: the shared `mutation-gate.yml` reusable was retired with no caller, PLA-971, so no mutation workflow is wired until one is built). | `governance/gate-hardening.md` |
| `DEP-D1` | Dependency policy: 3-day-cooldown, grouped updates, and the tc-fitness engine version pinned with no silent drift. **Amended 2026-10-14 (PLA-573): Renovate is the single updater; amended 2026-10-16: agent-platform drops the cooldown** (see "Amendments" below); the original Dependabot half (pip + npm + github-actions, security-toggle-off) is superseded for agent-platform. | agent-platform's `renovate.json`; superseded: `governance/dependabot.yml` |
| `REPO-MERGE` | Two CORE paved-road repos — tc-pipelines (reusable CI + governance templates) and tc-fitness (the gate engine); consumers pin `@v1` / engine `@vX` + lockfile SHA; **promote prior work up into CORE, never fork-and-inline.** | `AUTONOMOUS-DELIVERY-STANDARD.md` (paved road); `STANDARDS.md` §3 |
| `VERS-D1` | Semantic major pinning for reusables: `@vN` majors, breaking input/output changes cut a new major, **no `latest` tag** (undeclared moving targets break trust). | `docs/IMPLEMENTATION.md` (current compatibility versioning policy); `README.md` |
| `WIF-D1` | Azure deploys authenticate via Workload Identity Federation (OIDC): CI mints a short-lived token at runtime and stores no service-principal secret in GitHub. | `governance/agent-sdlc-access-and-hitl.md`; `README.md` |
| `WIF-D2` | One WIF identity per consumer repo limits deployment blast radius. | `governance/agent-sdlc-access-and-hitl.md` |
| `WIF-D3` | Federated subjects bind the approved repository ref or protected environment. | `governance/agent-sdlc-access-and-hitl.md` |
| `WIF-D4` | Bicep provisions identity, federated credential and RBAC state idempotently. | `infra/bicep/`; `governance/standards/deployment-verification.md` |
| `WIF-D5` | tc-pipelines publishes public, secret-free SDLC artefacts for consumption across repositories. | `governance/standards/ai-sdlc-product-architecture.md`; `README.md` |
| `COST-D1` | Every deploy-snapshotting consumer runs the reusable snapshot-prune action with a **48-hour** recovery window, including one legacy migration run after adoption. | `.github/workflows/prune-snapshots.yml` |
| `COST-D2` | Right-size / stop-when-idle always-on VMs and prefer ephemeral PR envs or smoke-on-prod over a permanently-paid staging tier. | [ADR-0056](ADR-0056-cost-is-a-design-requirement.md) |

## Accepted target decisions under implementation

These additive decisions define the approved target architecture. They do not
claim that the corresponding executable surfaces exist. Each becomes an
in-force operational contract only when its implementation tranche and consumer
acceptance evidence are complete.

| ID | Target decision | Implementation state | Source of record |
|---|---|---|---|
| `SDLC-PRODUCT-D1` | `tc-pipelines` becomes the released SDLC environment, task graph, hosted orchestration, evidence and governance product; `tc-fitness` remains its required evaluation engine and check catalogue. | Architecture accepted; executable foundation pending. | `governance/standards/ai-sdlc-product-architecture.md`; `docs/IMPLEMENTATION.md` |
| `SDLC-GRAPH-D1` | Local and hosted execution bind the same generated SDLC lock, task identities and canonical environment. | Task graph, lock generator and image pending. | `governance/standards/ai-sdlc-product-architecture.md`; `docs/MIGRATION.md` |
| `SDLC-CATALOGUE-D1` | One coordinated release catalogue binds package, workflow commit, image digest, schema and compatible fitness engine, and the upgrade command materialises those immutable references together. | Release catalogue and upgrade command pending. | `governance/standards/ai-sdlc-product-architecture.md`; `governance/standards/supply-chain-pinning.md` |

The broader `AUTONOMOUS-DELIVERY-STANDARD.md` locked decisions **D1–D8** (no-attribution, guard-forward-only,
safe lights-out merge, Linear-as-control-surface, and the D5–D8 defaults) sit above this register as
the program-level frame; `STD-IDENTITY` / `STD-MERGE` are their in-force paved-road expression and are
the rows you cite from CI and governance.

## Amendments

Per decision 5, a register row is amended by appending here, never by rewriting history; the
row above points at the amendment and the superseded half stays readable below.

### `DEP-D1` amended — Renovate is the single updater (2026-10-14, PLA-573)

**Decision.** In agent-platform, Renovate is the only dependency updater. It runs from
`.github/workflows/renovate.yml` as the `three-cubes-agent` App, under the root `renovate.json`, which extends
Renovate's own `config:best-practices` preset and adds only what the repository needs. **Amended 2026-10-16: the
3-day cooldown is dropped** for agent-platform: there is no `minimumReleaseAge`, no uv `exclude-newer` and no pnpm
`minimumReleaseAge`, and Renovate's release-age behaviour is the preset's default. The control that replaces it is the
code-owner review of the gate-critical inputs: CODEOWNERS held the manifests that pin them, and every gate-critical
dependency is pinned exactly there (`assurance/checks/tests/test_gate_critical_pins_are_exact.py`). **Amended 2026-10-18
(PLA-674): that hold is released.** The required jobs install the gate's tooling from the base, so a pull request's
lockfile or manifest cannot change what judges it ([ADR-0047](ADR-0047-codeowners-hold-the-control-plane-only.md)
amendment 4); the exact pins stay. Dependabot version updates are off
(`.github/dependabot.yml` is removed); Dependabot security alerts stay on as a signal only: Renovate opens the fix for a manifest dependency.
**Amended 2026-10-25 (PLA-959): lock-only (transitive) dependencies move from the steward to
Renovate's lock file maintenance**, which refreshes `uv.lock` and `pnpm-lock.yaml`; Renovate's vulnerability-alert pull
requests are grouped as `security fixes` and labelled `security`. **Amended 2026-11-29 (PLA-1842): lock file maintenance
runs weekly**, on every Monday run, so a lock-only fix reaches a pull request within the watchdog's 7 days: Renovate's
vulnerability alerts open nothing for a package only a lock holds, and the monthly schedule left 16 alerts overdue. The
concurrent limit applies to it, so it is created before ordinary updates (`prPriority`), and when every slot is held the
watchdog reports the overdue alert. The
Nightly watchdog fails when a Dependabot alert that has a published fix stays open longer than 7 days and alerts PLA-421
once for each distinct set of overdue alerts, so a dead updater, a blocking version cap or a stuck pull request is
seen; the steward fixes what it reports.
Nothing automerges: the dependency steward
(`execution/operations/runbooks/dependency-steward.md`) takes each pull request through review
and the merge queue.

**Why.** Dependabot could not do what the platform needs:

1. It cannot update the single pin files: `.tool-versions`, `scanner-versions.json` and
   Dockerfile digests.
2. Its pull requests are authored by `dependabot[bot]`, which `queue-pr` refuses
   (PLA-534), so agents fell back to raw `gh pr merge` around the queue. Renovate's are authored
   by the agent App, so `queue-pr` admits them.
3. It cannot run the generators that own derived files (Code Review Rule 5). Renovate's
   native lockfile updates regenerate `uv.lock` and `pnpm-lock.yaml` in the same branch, and one
   post-upgrade task regenerates OSV Scanner's checksums.
4. It could not group a tool family across ecosystems, so one version lived in several pull
   requests. Renovate moves a tool family everywhere it is pinned in one.

**Superseded.** The Dependabot half of the original row (pip + npm + github-actions,
security-toggle-off, grouped `dependabot.yml`) and the `dependabot-automerge` path for
agent-platform's own pull requests. `governance/dependabot.yml` stays a template for repositories
that keep Dependabot. The `dependabot/*` and `renovate/*` branch-name exemptions are unchanged.

## `adr_number_unique` — the one real collision, and the follow-up

Namespacing removes every *cross-repo* number clash. It does **not** by itself fix an *intra-repo,
cross-directory* clash, and tc-agent-zone has exactly one:

- `tc-agent-zone/docs/decisions/ADR-013-agent-constitution-conformance.md`, **and**
- `tc-agent-zone/docs/architecture/adr-013-infrastructure-scaling-triggers.md`

— two `ADR-013`s in one repo, in two directories. The current single-directory, uppercase-only
`adr_number_unique` scan misses this. The go-forward remediation (tracked as follow-ups in
[`ADR-INDEX.md`](README.md), owned by **SGO-176 / SGO-179**, out of scope for this additive policy
doc):

1. **SGO-179** hardens `adr_number_unique` to take a list of `record_dirs` + a case-insensitive
   `ADR-/adr-` prefix, so a cross-directory dupe is caught.
2. **SGO-176** resolves the collision by `git mv`-ing both `docs/architecture` ADRs
   (`adr-012-repo-consolidation`, `adr-013-infrastructure-scaling-triggers`) into `docs/decisions/`
   at fresh next-free numbers (**≥ 047**), sweeping every inbound reference (bare-number + path form)
   and using `git mv` (status `R`) so `guard-forward-only` holds.

This policy is **additive only** — new files under `governance/decisions/`. It does not perform the
migration or edit the tc-fitness check; it records the rule those changes converge on.

## Consequences

- A cross-repo ADR index becomes possible **without** renumbering anything (see `ADR-INDEX.md`).
- Org decisions have durable, greppable IDs that CI, rulesets, CODEOWNERS, and AGENTS.md already cite.
- Each repo's `adr_number_unique` invariant is preserved; the only outstanding violation has an owned
  follow-up.
- Adding an org decision = append a row here + point it at its source of record. Adding a product ADR =
  a normal `ADR-###` in the repo's `record_dir` with an `alias:` frontmatter line.
