# Per-agent GitHub App manifests (CANONICAL)

> Promoted into tc-pipelines governance (SGO-163) as the org-canonical per-agent
> App set. Consuming repos (tc-agent-zone, kairix) converge up to these rather
> than forking a parallel set.

Each agent gets its **own GitHub App** so its actions carry a distinct bot
identity in the audit log, mint **short-lived auto-rotating installation
tokens** (no long-lived PATs), and can be scoped to a **least-privilege tier**.
Full rationale + the runtime wiring: [`../agent-sdlc-access-and-hitl.md`](../agent-sdlc-access-and-hitl.md).

## Permission tiers

| App | Agent | Tier | What it can do |
|---|---|---|---|
| `tc-agent-builder` | Builder | **Full SDLC** | branch/commit/PR/merge, read+manage CI, edit workflows (CODEOWNERS-gated), triage security alerts, create deployments |
| `tc-agent-shape` | Shape | **Orchestration** | open + merge PRs, manage issues, read CI + branch protection. No workflow/security/deploy write |
| `three-cubes-agent` | The canonical org App (agent-platform's pull requests, Renovate, the merge queue, branch pruning) | **Pipeline operator** | contents, pull requests, issues, statuses and workflows write; checks, Dependabot alerts read. Plus, for the CI pool controller (PLA-2647), Actions and repository variables write and administration read (a maintainer grants them to the installation once). No deployments or security-events write |
| `tc-agent-consultant` | Consultant | **Contributor** | contribute docs/deliverables via PRs + issues |
| `tc-agent-growth` | Growth | **Contributor** | contribute content/collateral via PRs + issues |
| `tc-agent-approvals` | the approvals check | **Status only** | posts `Claude Approvals` (statuses write; reads pull requests, contents and checks). Only main's `claude-approvals.yml` mints its token (ADR-0047 amendment 9); no lane or other workflow can |

The `three-cubes-agent` row is derived, not chosen: its manifest is the union of every `permission-<name>` input a workflow
passes to the `github-app-token` action with agent-platform's CI vault (`kv-tc-agent-platform-ci`) and no `agent:`, at the
highest level asked (write over read). `assurance/checks/tests/test_app_permission_manifest.py` derives those asks from
`.github/workflows/` and fails, with a `fix:` and a `next:`, when a workflow asks for a permission the manifest does not
grant at that level. `agent-token` and `queue-pr` send no explicit permissions, so their tokens inherit the installation's
grant and need no row of their own.

The installation already grants `workflows: write`: Renovate's run 45098320192 (23 Nov) requested
`permission-workflows: write` and minted, and GitHub refuses a request beyond the installation's grant. Nobody has a
permission to click for it. The manifest is the record to compare the installation against, not a step to run.

No app is a repo **admin** — none can bypass the `main` ruleset or edit branch
protection. That boundary is what keeps a human in the loop.

## Create each app (org-owner action — one click per app)

These are **created via the GitHub App Manifest flow**, which pre-fills the
permissions from the JSON so you don't hand-tick them:

1. Open: `https://github.com/organizations/three-cubes/settings/apps/new`
2. Or use the manifest flow to pre-load a manifest: submit the matching
   `*.json` here as the App manifest (a small POST form — see the canon doc's
   "Create the apps" section for a ready-to-open HTML snippet).
3. After creation: **Generate a private key** (downloads a `.pem`), note the
   **App ID**, then **Install** the app on `three-cubes/tc-agent-zone`
   (and `three-cubes/kairix` if the agent works there) — note the **Installation ID**.
4. Hand the `App ID` + `.pem` to the platform owner to store in Key Vault
   (`kv-tc-agents`, as `github-app-<agent>-id` and `github-app-<agent>-key`
   — e.g. `github-app-builder-id`, `github-app-builder-key`).
   **Never commit the `.pem`.**

A trusted host broker mints an installation token per off-CI operation from the
App ID and private key, using [`agent-token`](https://github.com/three-cubes/tc-pipelines/blob/main/tools/README.md) as its
lower-level implementation. The broker confines the token to one remote-write
subprocess and never returns credentials or its Azure session to the agent
harness. In CI, the
[`github-app-token`](../../../execution/pipelines/.github/actions/github-app-token/action.yml)
composite mints the equivalent token over WIF for authorised workflow steps.
See the canon doc for the complete credential boundary.

## Secret-name contract

| Secret in `kv-tc-agents` | Holds |
|---|---|
| `github-app-<agent>-id` | the App ID (numeric) |
| `github-app-<agent>-key` | the App private key (`.pem` contents) |

`<agent>` is one of `builder`, `shape`, `consultant`, `growth`. The installation
id is discovered at mint time from the App JWT (no per-agent installation-id
secret to provision). The canonical org App (`three-cubes-agent`) keeps its
legacy secret names (`github-threecubes-agent-{app-id,installation-id,private-key}`)
for back-compat and remains the default when no agent is selected.

## Create `tc-agent-approvals` (one link, one click)

1. Open [this link](https://github.com/organizations/three-cubes/settings/apps/new?name=tc-agent-approvals&description=Posts+the+Claude+Approvals+status+for+agent-platform&url=https%3A%2F%2Fgithub.com%2Fthree-cubes%2Fagent-platform&public=false&webhook_active=false&statuses=write&pull_requests=read&contents=read&checks=read&metadata=read). GitHub's App form opens with the name, the permissions of
   [`tc-agent-approvals.json`](tc-agent-approvals.json) and no webhook already set. Click **Create GitHub App**.
2. On the App's page, note the **App ID**, click **Generate a private key** (a `.pem` downloads), then **Install App**
   on this repository only.
3. From an up-to-date main, signed in to Azure: `make -f execution/pipelines/privileged.mk approvals-app-setup
   APP_ID=<the App ID> KEY_FILE=<the .pem>`. It creates the App's own identity and vault (the profile's
   `azure.identities.approvals` and `azure.vaults.approvals`: only that identity reads the vault, and its one federated
   credential is `claude-approvals.yml` on main), sets the repository variable `AZURE_APPROVALS_CLIENT_ID`, stores the ID and key there as
   `github-app-approvals-id` and `github-app-approvals-key`, and applies the rulesets. Then delete the `.pem` yourself.
