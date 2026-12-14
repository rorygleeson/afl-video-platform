# CI/CD and deployment

Reviewed 4 December 2026 against the main-branch workflow and test definitions. This is the current release operating guide, not permission to deploy. The older [initial deployment instructions](DEPLOYMENT.md) are historical.

## Approach

We develop on feature branches, validate pull requests, merge reviewed changes to main and release only the intended components. The [unified release workflow](../.github/workflows/release.yml) is the preferred application release entry point. A merge is not evidence that AWS has been updated.

![Controlled CI/CD release workflow](ci-cd-pipeline.svg)

The approach is intended to protect a working application against accidental resource replacement, unreviewed changes and unnecessary Google generation costs. The 14 December static audit found 47 workflow files, including historical one-off deployment paths; consolidation is incomplete. Their presence is not permission to use them. The unified path does not yet replace every historical release capability. The repository has separate scenario asset publication, audits and controlled rollback workflows.

## Continuous integration

| Workflow | Purpose |
|---|---|
| [validate.yml](../.github/workflows/validate.yml) | Secret scanning, CloudFormation linting, deployment ownership checks, artifact validation, Python unit/regression suite and Node frontend polling tests. |
| [validate-docs.yml](../.github/workflows/validate-docs.yml) | Offline documentation contract checks: route inventory, retry semantics, diagrams and links. |
| [test-watchdog-item2.yml](../.github/workflows/test-watchdog-item2.yml) | Focused watchdog and image reconciliation tests. |

Tests use fixtures and mocked AWS/provider interactions where required. They verify such behaviour as duplicate submission protection, known interaction recovery, bounded retries, event handoffs, frontend polling and release guardrails. They do not prove a live Google request succeeds or that every AWS failure mode has been exercised. The full Python suite runs through unittest discovery; the frontend test runs through Node's test runner. See [tests](../tests).

A failed check is investigated before merge. Documentation-only PRs can run CI but do not require an application release.

## Controlled release modes

| Mode | Purpose |
|---|---|
| offline | Build/validate without requesting a deployment. |
| backend / google | Preview changes for the indicated stack. |
| deploy_backend | Controlled backend deployment using a separately reviewed same-commit preview and explicit confirmation. |
| google_worker_preview / deploy_google_worker | Scoped Google worker release with package and live baseline verification. |
| recovery_preview / deploy_recovery | Scoped API and watchdog recovery release with baseline and permission checks. |
| reference_migration_preview | Inspect proposed stable-reference CloudFormation changes; preview only, never execute. |

For the two scoped release modes, an explicit change to scripts/release_request.json can queue a preview from main. If auto_deploy is authorised, a successful preview queues the guarded deploy pinned to the same main commit. An unrelated main change between preview and deploy can invalidate the release. Do not introduce separate application deployment pipelines.

## Release safeguards

1. Confirm reviewed source commit, green CI and intended release scope.
2. Capture live baseline and compare the expected previous artifacts; stop when live state is unexpected.
3. Package the intended Lambda code, calculate hashes and publish versioned artifacts according to the release mode.
4. Inspect the CloudFormation change set or scoped preview. Reject changes outside the approved scope, especially replacements or deletions of live API resources.
5. Execute only the reviewed release. Wait for AWS completion and check the expected Lambda CodeSha256, active state and successful update where the mode supports these checks.
6. Record commit, preview and deployment run links, verification result and remaining live test gaps in the relevant document.

The scoped recovery release preserves the existing live template and validates the specific permission dependency allowed by its guard. Do not deploy a full source template simply because the source has changed. Release-specific baseline pins must match the latest verified deployed version.

## Security and rollback

AWS access for deployment uses GitHub Actions OIDC with the configured deployment role. Deployment permissions are separate from runtime Lambda permissions. Never include secrets, credentials or signed media URLs in documentation or logs.

The unified workflow prepares rollback evidence and checks rollback readiness for the backend release path. [Controlled backend rollback](../.github/workflows/rollback.yml) requires an explicit confirmation from main. Other scoped releases have their own baseline and verification safeguards; review the relevant release script before deciding how to restore a prior artifact. Rollback is not an automatic authorisation to replay a paid request.

## Troubleshooting

| Symptom | Action |
|---|---|
| CI fails | Inspect failing test; correct the cause before merge. |
| Preview detects drift or unexpected replacement | Stop; reconcile source and live resources before approving a release. |
| IAM permission denied | Identify the exact action and resource; do not broadly expand access. |
| Deployment fails or hash differs | Inspect the release logs and live state; use the verified baseline and applicable rollback procedure. |
| Provider request acceptance uncertain | Reconcile the existing job/interaction; never blindly submit a new paid request. |

## Evidence and limitations

The latest completed recovery release at the review baseline was [run 47272032737](https://github.com/rorygleeson/afl-video-platform/actions/runs/47272032737), following [preview 47271813012](https://github.com/rorygleeson/afl-video-platform/actions/runs/47271813012). It verified the scoped deployment of API and watchdog code for native poll redrive. Offline CI and resource verification are not live fault-injection proof. RA-04 is separate pending work, not a deployed capability in this baseline.

See the [resilience improvement register](RESILIENCY_ROADMAP.md) for open engineering work and the [documentation index](README.md) for other current contracts.
