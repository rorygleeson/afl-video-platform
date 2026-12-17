# Reviewed AFL Winning Kick migration — 18 December 2026

Scope: AFL Grand Final Winning Kick only. Candidate e87b986f478e3f39013768daca4b4aa1b93e557b. Do not publish or enable Spectacular Mark or another sport during this release.

## Evidence and approval

- [Reconciliation PR #118](https://github.com/rorygleeson/afl-video-platform/pull/118).
- [Successful scoped preview](https://github.com/rorygleeson/afl-video-platform/actions/runs/50163347806).
- [Read-only cutover preflight](https://github.com/rorygleeson/afl-video-platform/actions/runs/50165471357).
- Owner verified the actual API recovery policy, permissions boundary and publishing role. No broadening needed.
- Owner confirmed no active jobs on 18 December. Reconfirm immediately before dispatch; do not open or use the app until cutover completes. The role can inspect the image-pilot executions, but other execution lists deny read access. Explicit owner confirmation covers **only** these denied reads, not any observed running execution or unexpected inspection error.
- No user API key in GitHub. Authenticated API acceptance is manual from the existing app.

## Execute once

1. Merge the reviewed feature branch into main with a merge commit (not squash); do not change reviewed application, frontend, infrastructure or content files.
2. In Actions, select **Deploy reviewed Winning Kick migration (manual)** from main. Enter `DEPLOY_WINNING_KICK` and `NO_ACTIVE_JOBS` only if confirmed. Never rerun a failed execution blindly.
3. Workflow rechecks exact template/parameter and package hashes, verifies originals/current state and captures rollback copies in immutable S3 keys. Publishes content-addressed packages and versioned assets, then catalogue; old paths are retained. Creates both change sets and compares exact reviewed property/resource changes. Executes Google then backend, checks deployed code hashes and all asset bytes, then publishes frontend and requests CloudFront invalidation.
4. After success, open the app, use your usual API key locally, confirm the selector shows AFL / Grand Final Winning Kick, 18 teams and correct scene metadata. Run one explicitly authorized complete Winning Kick generation. Record result. This is not automated by deployment.

## If any step fails

Do not start or retry a generation. Download the workflow deployment-evidence artifact and inspect the failed phase, actual stack events/status, package hashes and S3 frontend bytes. The original stack parameters, templates (backend rollback includes the separately named GoogleVideoRecovery policy), original ZIPs and frontend files are retained. Backup files are also staged using `releases/multi-sport/rollback/<SHA256>/<filename>` in the artifact bucket before the stack updates.

For a partial update, create separate **review-only** rollback change sets using the corresponding `backend-rollback.yaml` and/or `google-rollback.yaml` and original parameter values in baseline/report.json; ensure only intended changes and verified dependency references, no unexpected replacement/removal. Do not execute against an unstable or rollback-in-progress stack. Review and explicitly authorize rollback before executing, generally backend then Google. Restore original frontend objects using the preserved files and invalidate CloudFront if frontend was changed. Old catalogue layout remains intact, and the old runtime ignores the new catalogue; do not delete immutable staged assets. Confirm original code hashes and live Winning Kick acceptance before resuming. There is intentionally no blind automatic cross-stack rollback after ambiguous execution.
