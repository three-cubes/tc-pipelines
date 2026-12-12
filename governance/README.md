# Governance library

> Start at [`standards/ai-sdlc-product-architecture.md`](standards/ai-sdlc-product-architecture.md)
> for the product boundary and [`STANDARDS.md`](STANDARDS.md) for the standards index.


The canonical baseline a Three Cubes repository adopts so its SDLC declaration,
fitness configuration, branch protection, review routing and dependency policy
use the shared product. The current compatibility payload is applied by
[`scripts/bootstrap-repo-governance.sh`](scripts/bootstrap-repo-governance.sh),
which wires a repo from these templates.

| File | What it sets | How it's applied |
|---|---|---|
| [`rulesets/`](rulesets) | agent-platform's own `main` ruleset, `agent-platform-main.json` (ADR-0047 amendment 9: approvals stand across pushes, and `Claude Approvals`, the reviewer's verdict on the exact head, is required from the `tc-agent-approvals` App; applied by `make -f execution/pipelines/privileged.mk approvals-app-setup`), and the **org-level** branch protection — four organization rulesets applied centrally, not committed per-repo: `org-main-product` / `org-main-core` / `org-main-baseline` guard `main` (block deletion + non-fast-forward; PR + **code-owner review** (HITL on control-plane paths only); **0 approvals** on product & baseline, **1** on core; **not strict** and **no stale-dismiss** — an approval persists through pushes; required checks **Quality gate** + **no-attribution**), and `org-branch-naming` natively enforces the Linear / Conventional-Branch / bot branch-name pattern on every non-`main` branch. Spec: [`CANONICAL-ORG-RULESET.md`](CANONICAL-ORG-RULESET.md). | imported at org level by the org-admin (`gh api orgs/<org>/rulesets --method POST`) |
| [`CODEOWNERS`](CODEOWNERS) | **Two-tier** review routing — only the control plane (the gate's own definition) is owned, so work merges autonomously on a green gate while gate-defining changes need a human. **No `* @OWNER`. Replace `@OWNER`** with your human team. | committed to the target repo's `.github/CODEOWNERS` |
| [`dependabot.yml`](dependabot.yml) | 3-day-cooldown dependency policy (pip + npm + github-actions), grouped, security-toggle-OFF. agent-platform itself does not use it: Renovate is its single updater (DEP-D1, amended). | committed to `.github/dependabot.yml` |
| [`pre-commit-config.yaml`](pre-commit-config.yaml) | The cheap local gate (hygiene + detect-secrets + actionlint + shellcheck + ruff + bandit) before the CI round-trip. | committed to `.pre-commit-config.yaml` |
| [`gitignore`](gitignore) | The canonical ignore baseline for local machine artefacts and build/test caches, including `.DS_Store`. | committed to `.gitignore` |
| [`agent-sdlc-access-and-hitl.md`](agent-sdlc-access-and-hitl.md) | The canonical SDLC-access + HITL standard: capability vs enforcement, canonical local commit metadata, and the brokered remote-write credential boundary. | read + apply per repo and agent host |
| [`agent-app-manifests/`](agent-app-manifests) | The canonical per-agent GitHub App set (`tc-agent-builder`/`shape`/`consultant`/`growth`) with tiered permissions. | one App created per manifest by the org owner; tokens minted only by trusted CI or host-broker surfaces |

These are a **starting baseline** — a repo trims/extends them (drop `npm` if it
ships no JS; add repo-specific CODEOWNERS paths or pre-commit hooks). The
ruleset's required-check contexts are the Golden Path contract and should not be
weakened.

Branch protection is applied at the **org** level so every repo enforces the
same required contexts. The fitness engine and check catalogue live in
[tc-fitness](https://github.com/three-cubes/tc-fitness). The environment, task
graph, hosted entrypoints and governance product live here in
[tc-pipelines](../../README.md).

The bar those checks must meet for a repo to run **autonomously** (0 approvals on work) is
the [**Gate-Hardening Standard**](gate-hardening.md) — harden a repo's gate to it and verify
it runs green *and deterministic* **before** flipping that repo to 0-review.
