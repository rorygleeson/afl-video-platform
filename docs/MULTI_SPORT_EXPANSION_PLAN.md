# Multi-sport expansion roadmap

**Status:** Implementation started on `feature/multi-sport-catalogue` — not deployed  
**Created:** 17 December 2026  
**Source audit baseline:** `dde4c6e767b5f2e9dcc39661557ddefef91a249d`  
**Scope of first release:** Refactor the existing AFL Grand Final Winning Kick only.

This is the task tracker for this change. It complements, but does not replace, the [resilience roadmap](RESILIENCY_ROADMAP.md). The current architecture documents remain authoritative for the deployed application until the corresponding changes are implemented and verified.

## Objective and decisions

- One platform, frontend, backend, S3 asset bucket, job table and shared generation pipeline; multiple sports and scenarios per sport.
- The first release exposes only AFL / Grand Final — Winning Kick, with all 18 teams and all 54 existing masked reference images. Spectacular Mark is expressly out of scope.
- Keep exactly three scenes for now. Existing models, rendered prompts, commentary, durations (4/8/5 seconds), paid consent, retry/timeouts, idempotency, event handoffs, watchdog, FFmpeg, auth and status semantics must not regress.
- Content onboarding should require configuration and assets only for compatible three-scene scenarios; no per-sport or per-scenario infrastructure or application code.
- Downtime is acceptable to the sole developer-user. No permanent legacy asset-path fallback or old-job migration is required. Quiesce generation and verify no paid requests/assembly executions are in flight before cutover; never blindly resubmit an ambiguous provider request.
- Preserve the exact live working baseline, verify Git vs S3 differences before copying, retain recoverable backups, and retain rollback capability. Do not delete old S3 objects until acceptance and explicit cleanup approval.
- Use the existing deployment and approval mechanisms. Do not introduce a new service or bypass change-set guards.

## Task tracker

Tick a task only after its acceptance evidence is recorded in this document or linked from the implementation PR/commit. Source, CI, deployment and live validation are distinct evidence levels.

### Phase 1 — Design and preparation

- [x] **MS-01 — Agree architecture and scope.** Review this roadmap; confirm config ownership, API shape, naming, release strategy, three-scene boundary and explicit exclusions. Evidence: recorded decisions and approved design.
- [ ] **MS-02 — Capture current baseline and backup.** Record Git commit, live stack templates, Lambda ZIP hashes, IAM, S3 object metadata/checksums, original rendered prompts, models, scene durations and existing job/status behaviour; note existing drift. Confirm a recoverable rollback plan and quiesce jobs before cutover.
- [ ] **MS-03 — Finalise configuration schemas.** Define catalogue, sport/team metadata, scenario release manifest, scene IDs, image and video configuration, enabled states, version pinning, path safety and missing/invalid configuration behaviour. Store schema examples and document ownership.

### Phase 2 — Configuration and assets

- [ ] **MS-04 — Reorganise existing Winning Kick content.** Move all 54 required masked images and original current image/video config and three prompt files into the new source hierarchy. Preserve bytes; retain historical/obsolete files in history or clearly marked archive, not active publishing. Do not move live S3 assets yet.
- [x] **MS-05 — Create catalogue and sport configuration.** Add AFL and Winning Kick as the sole enabled entries; all 18 teams, names, approved uniform descriptions and scene labels. Preserve original rendered prompt output even if a variable name is generalised.
- [ ] **MS-06 — Implement shared scenario resolver.** Proposed `src/common/scenario_catalog.py`; validated catalogue/ID lookup, job-scoped asset prefix/configuration, immutable release references, team lookup; no extra service. Resolve only server-trusted paths and reject unknown or disabled selections. Version or snapshot all inputs needed for consistent retries, including team metadata.
- [ ] **MS-07 — Generic scenario/asset validator.** Validate schema, three ordered scene IDs, supported models/durations, allowed template variables, required complete team masters, safe path segments, PNG format/size/aspect, prompt render and byte/hash manifest. Never start billable work with incomplete or malformed assets.

### Phase 3 — Application refactoring

- [ ] **MS-08 — API and job metadata.** `src/api/handler.py`: replace hardcoded scenario/team list, return dynamic catalogue via existing `GET /scenarios`, validate selections, persist server-resolved sport/scenario/version and release references in DynamoDB; include selection in idempotency contract, return public scene metadata, generalise download names. No new API Gateway or table.
- [ ] **MS-09 — Image generation.** `src/image_worker/handler.py` and `google_direct.py`: remove fixed config key/prefix, resolve exact job release, validate three masked masters before paid calls, use same paths on submission/retry, preserve identity-only prompt and provider/recovery behaviour.
- [ ] **MS-10 — Video generation.** `src/api/video_prompts.py` and `src/google_video_worker/handler.py` integration: dynamic prompt, team, commentary and duration lookup; remove fixed scenario path and AFL-only team dictionary. Preserve paid gates, provider submission ownership and ambiguous-outcome safety. Original rendered prompts must match baseline.
- [ ] **MS-11 — Frontend.** `frontend/index.html`, `app.js`, and only necessary CSS: dynamic sport/scenario/team selectors and scene names/durations; authenticated catalogue fetch, restore job selection safely, maintain reset/field lock/error handling and existing progress/preview/retry UX. Only AFL Winning Kick is visible initially.

### Phase 4 — Infrastructure and deployment

- [ ] **MS-12 — IAM and CloudFormation.** Update `infrastructure/app/backend.yaml` and `google-video.yaml` to allow least-privilege reads of new catalogue/assets, remove fixed config key, verify publishing-role scope. Explicit change set based on live baseline; no new resources or unrelated mutations.
- [ ] **MS-13 — Lambda artifact packaging.** Include shared resolver in API, image and Google video ZIPs; ensure both `handler.py` and updated `video_prompts.py` reach Google runtime. Keep existing dependencies, deterministic hashes and baseline guards. Update guarded Google release scope; current handler-only RA-03 replacement cannot ship this migration unchanged.
- [ ] **MS-14 — Scenario publishing.** Replace hardcoded scenario paths, 18-team/duration assumptions and one-off Carlton/Collingwood repairs in `.github/workflows/publish-scenario-assets.yml`. Validate complete release, publish/byte-verify assets first, activate catalogue last. Provide generic validation and read-only audit. No app deploy on subsequent asset-only release.
- [ ] **MS-15 — CI/CD and rollback.** Update `release.yml`, `validate.yml`, release planning/preview/validation/smoke tooling and scoped old deployment helpers as appropriate. Existing preview flow may use captured live templates rather than HEAD; explicitly approve the intended IAM/code/template diff and retain previous artifacts/templates/catalogue. Review competing historical workflows and retire or update stale path-specific helpers before reuse.

### Phase 5 — Verification and cutover

- [ ] **MS-16 — Update and extend tests.** Update existing path/config fixtures, browser state tests, deployment packaging checks and documentation contract tests. Add negative and version-pinning tests, second scenario and second sport fixtures (offline only); verify all original rendered prompts unchanged.
- [ ] **MS-17 — Full offline regression and documentation review.** Run Python/JS suites, infrastructure and asset validation, documentation checks; review intended diffs and no unintended model/prompt/resilience changes. Record CI URL and results. Update canonical docs before deploying; mark changes target/planned until verified.
- [ ] **MS-18 — Controlled AWS cutover.** Confirm no active/ambiguous paid work, capture/verify backup, publish new S3 assets and verify bytes, apply reviewed IAM/artifact/template changes, publish frontend and activate catalogue in compatible order with app maintenance if needed. Verify deployed hashes, permissions, config and read-only smoke tests. Roll back on failure.
- [ ] **MS-19 — Live Winning Kick acceptance.** Confirm all 18 teams and 54 masters readable; execute an explicitly authorised complete three-image/three-video/stitch job, check commentary, durations, names, visual quality, restore/refresh, downloads and recovery behaviour. Record actual job/run evidence; generative output need not be pixel-identical but original inputs/parameters must match. No unsafe paid failure tests or duplicate POSTs.
- [ ] **MS-20 — Documentation, sign-off and cleanup.** Finish documentation checklist below, record source/CI/deployment/live evidence and remaining gaps, obtain user sign-off; remove obsolete active paths only after successful acceptance and explicit cleanup approval (retain backups). No Spectacular Mark publishing in this phase.

## Target content layout

Proposed single layout in the existing source repository and existing scenario asset bucket:

```text
catalog.json
sports/
  afl/
    teams/v1.json
    scenarios/
      grand-final-winning-kick/
        v1/
          config.json
          teams/<team>/scene1-start-masked.png
          teams/<team>/scene2-start-masked.png
          teams/<team>/scene3-start-masked.png
          video/config.json
          video/scene1-video.txt
          video/scene2-video.txt
          video/scene3-video.txt
```

Catalogue selects enabled sports/scenarios and active versions. Immutable sport team configuration (`sports/<sport>/teams/<version>.json`) owns team metadata; scenario config owns supported teams, ordered scene labels and image instructions; video config owns durations, templates and commentary. Exact release references must be pinned per job. The scenario release's `teamVersion` pins the immutable sport team metadata. Only new-job selection reads `catalog.json`; retries resolve the stored sport/scenario/version. Never overwrite an existing published version. Frontend never supplies a trusted arbitrary S3 key. New releases must not overwrite active immutable release content. No permanent original Winning Kick path fallback.

## Source audit notes

The main fixed dependencies at the audit baseline are in:
- `src/api/handler.py` (fixed scenario ID, team list, static catalogue and AFL-specific filenames).
- `src/image_worker/handler.py` and `google_direct.py` (fixed config and master paths).
- `src/api/video_prompts.py` (fixed video prefix and team names); Google worker consumes this renderer.
- `frontend/index.html` and `app.js` (static selectors, labels, durations and filenames).
- `infrastructure/app/backend.yaml` and `google-video.yaml` (fixed asset prefix permissions).
- `.github/workflows/publish-scenario-assets.yml`, validation/audit workflows and `scripts/smoke_test_api.py` (single-scenario assumptions).
- `scripts/build_release_artifacts.py`, `release_google_worker.py`, `plan_release.py`, `preview_release_change_set.py`, `validate_change_set.py` and release workflow (module packaging and intentional IAM/template migration scope).

Assembly, watchdog and three-scene state-machine business logic should be unchanged, with regression tests proving their contracts. Verify live source divergence rather than inferring live state from Git.

## Documentation updates — mandatory, alongside code changes

- [ ] Root [README.md](../README.md): current user journey, sport/scenario/team selection, accurate scope (only Winning Kick until another release), and catalogue-based onboarding.
- [ ] [Documentation index](README.md): distinguish current operational docs, this planned roadmap and historical documents.
- [ ] [ARCHITECTURE.md](ARCHITECTURE.md): shared resolver, catalogue, dynamic asset selection, job version pinning, boundaries and high-level flow; update applicable SVG architecture diagrams with clear source/target status.
- [ ] [API_ENDPOINTS.md](API_ENDPOINTS.md) and [openapi.json](openapi.json): exact updated catalogue and job contracts, errors, selection metadata, auth and idempotency; keep route inventory accurate.
- [ ] [INFRASTRUCTURE.md](INFRASTRUCTURE.md): exact S3 layout/key rules, existing IAM scopes, Lambda ZIP modules/env and job metadata.
- [ ] [DEPLOYMENT.md](DEPLOYMENT.md) or canonical deployment guide: distinguish historical instructions; document approved migration, generic asset publishing and activation, new package validation, smoke checks and rollback without superseding guarded release controls.
- [ ] New `docs/SCENARIO_ONBOARDING.md`: developer workflow from sport/team config and approved Template Creation Agent PNGs to release validation, publication, activation/test/rollback; no runtime code change for compatible scenarios. Explain files, exact naming, dimensions, mask, prompts, commentary, durations and versioning. Manual promotion remains required.
- [ ] [EVENT_DRIVEN_ARCHITECTURE.md](EVENT_DRIVEN_ARCHITECTURE.md), [JOB_STATUSES.md](JOB_STATUSES.md), [RETRIES_AND_TIMEOUTS.md](RETRIES_AND_TIMEOUTS.md), [FAILURE_RECOVERY_RUNBOOK.md](FAILURE_RECOVERY_RUNBOOK.md) and resilience roadmap: check impact, revise only changed facts (e.g. job metadata/asset validation); explicitly record no change to existing resilience contracts if unchanged.
- [ ] Docs contract tests and diagrams: keep current route inventory and operational contracts aligned with source; preserve dated historical evidence.
- [ ] Final evidence log: commit, CI, actual AWS deployment and live test results plus limitations, linked from this roadmap.

## Release acceptance gate

- Winning Kick is the only active scenario; exactly 18 existing AFL teams supported and 54 masked masters verified.
- Original master bytes, effective image prompts, rendered video prompts, commentary, video models and 4/8/5-second durations preserved.
- Existing selfie → three images → three videos → FFmpeg pipeline works, with existing progress, restore, review, retry, watchdog and download contracts.
- Offline tests prove second sport/scenario discovery and resolution with fixtures only; no real additional sport is published.
- Existing resilience controls remain intact; no new AWS infrastructure required.
- Deployment, rollback and documentation evidence reviewed; user approves before legacy cleanup or Spectacular Mark work.

## Deferred work

Spectacular Mark (already generated 54 candidate references; not imported or enabled here), additional AFL scenarios, other sports, automatic Template Creation Agent promotion, variable scene counts and unrelated model/resilience/product changes. Start Spectacular Mark only after MS-19/MS-20 acceptance.

## Evidence and progress log

| Date | Task | Evidence / outcome |
|---|---|---|
| 17 Dec 2026 | Planning | Static audit baseline `dde4c6e`: 181 current application, infrastructure, scripts, workflow and test files inspected; 54 masked Winning Kick master paths confirmed. No live AWS checks, unit tests, code migration or deployment performed. MS-01 awaits review/sign-off. |

### First implementation checkpoint — 17 Dec 2026

- Branch: `feature/multi-sport-catalogue`, based on `5573b71bc3bdb490b7f279d62aaf9ceeaae5fcac`.
- MS-01: scope accepted for implementation; retain all existing generation behaviour and only Winning Kick. Use isolated branch until verification.
- MS-02: source baseline captured, but live AWS baseline and backup are **open** (execution environment has no AWS CLI/configured AWS connection; direct Git HTTPS certificate verification also failed, so GitHub connector is used). No live changes or paid operations.
- MS-03: initial schema v1 examples and resolver validation added; final schema/publishing validation remains open.
- MS-04: staged 54 masked masters and 3 video templates under the new hierarchy by reusing their exact Git blob SHAs. Old paths remain temporarily in the branch until integrations/tests are migrated; no permanent runtime fallback.
- MS-05: initial configuration added: one enabled sport/scenario, 18 existing names/uniform descriptions; original image instructions and video definitions unchanged. Team metadata lives at `sports/afl/teams/v1.json` rather than a mutable `teams.json`; release pins it by version.
- MS-06: first read-only resolver and six isolated tests implemented; packaging and runtime integration still pending. Offline tests passed (18 teams and 54 derived S3 object paths; invalid or disabled selections, unsafe paths, release mismatch, pinned retries, second sport and scenario fixtures). Not a full regression suite.
- MS-07: generic offline package validator implemented. It validates configuration and all team-rendered prompts, payment gates, required PNG header/size/aspect/checksum and allowlisted SHA-256 manifest. Full PNG byte validation still pending a complete checkout.
- MS-16: added original Winning Kick prompt baseline hashes from the existing renderer and configurations. All 54 rendered video prompts/commentaries and 3 image prompt strings matched in the isolated comparison with fixed test names; 10 focused tests pass. Runtime integration and full regression remain open.
- MS-08 onward (except initial MS-16 tests): open. Do not deploy branch or publish assets.

### Runtime integration checkpoint — 18 Dec 2026

- MS-06: shared resolver now supplies public catalogue metadata and job-pinned configuration to API, image and video implementations. API/image package source map includes explicit Python package files. Google ZIP packaging remains an MS-13 blocker.
- MS-08: API selection now validates sport/scenario/team from S3; persists scenario version, prefix and scene display metadata; idempotent repeats return original job before resolving active catalogue. Public projection handles DynamoDB decimal durations; no new API routes. Generic video filenames. Frontend migration still required, so do not deploy this intermediate branch.
- MS-09: prepare and direct image submission resolve the stored release; all three masters must exist. Retry/claim logic remains unchanged; configuration failures now use existing pre-submission diagnostic handling.
- MS-10: actual video renderer resolves versioned team, uniform, commentary, scene template and duration; paid opt-in retained. Existing Google provider submission code is unchanged.
- MS-16: ran 39 focused tests locally (catalogue/API contracts, actual runtime renderer and 54 original rendered prompt hashes, image prompt and master routing tests). Two local file-existence/image-directory checks not run without a complete binary checkout; AWS SDK dependency is unavailable locally, so AWS SDK-dependent and full regression suites remain open. No AWS actions/paid requests.
- MS-08/09/10 implementation is source-tested; keep task boxes open until runtime packaging, frontend integration and broader regression are verified. MS-02, live backup, remains open.

### Frontend and infrastructure source checkpoint — 18 Dec 2026

- MS-11: frontend catalogue loads after API key entry (with explicit reload button), sport filters scenarios and scenario filters teams. Version-pinned restored jobs retain scene labels/durations. Upload preflight rejects stale/unavailable selections before S3 upload. Existing polling, approval and final media logic retained; neutral download filename. All 90 browser tests pass (89 previous tests updated for dynamic headings plus offline multi-sport selection test).
- MS-12: repository IAM templates now grant access to the catalogue and versioned sport/team/scenario paths in the existing scenario asset bucket; removed fixed image worker config environment key. Both YAML files parse. No new resources. Actual live role/publisher permissions and CloudFormation change sets still need verification before deployment.
- MS-15/MS-16: generic read-only API smoke contract validates one or more sport/scenario entries and exactly three scenes per release; all three smoke unit tests pass. The complete release, Google ZIP and publisher migration are still open.
- Total focused local results this checkpoint: 39 Python backend/prompt/asset tests + 90 browser tests + 3 smoke tests = 132 passes. Complete AWS SDK-dependent regression, live S3 byte validation and cutover are not yet verified. Do not merge/deploy before remaining gates.

### Publishing and documentation source checkpoint — 18 Dec 2026

- MS-13: API/image package maps include the shared resolver. Added an offline Google migration ZIP repacker that requires the verified live CodeSha256 and identical repository provider handler, preserves all unrelated entry bytes, and refuses drift. Three isolated tests pass. No live ZIP captured or deployed; guarded migration release integration remains open.
- MS-14: generic publisher and manual confirmation workflow prepared; validate complete local assets, reject immutable content conflict, conditionally create new objects, verify bytes and update catalogue last. Three isolated mock-S3 tests pass. Live publishing role and conditional-write behavior not exercised; no AWS writes. Main-only manual dispatch replaces automatic publishing after the eventual approved merge.
- MS-15: validation workflow now runs generic scenario asset checks; existing release guards retained. Need explicit migration change sets including IAM/code/env changes and a tested rollback based on live baseline. Historical narrow release scripts must not be invoked for this migration.
- MS-20 documentation draft: API contract/OpenAPI, architecture, infrastructure, deployment cross-reference, root/index and onboarding updated; diagrams and final source/deployment evidence still outstanding. Documents clearly distinguish branch source from live behavior.
- Focused local total: 138 passes (132 earlier plus three package and three publisher tests). Full GitHub CI, actual PNG validation, baseline backup, release scope and live regression remain gates. Do not merge or deploy.

### CI readiness checkpoint — 18 Dec 2026

- Draft PR #118: watchdog regression and documentation contract passed. The Validate infrastructure workflow stopped at secret scanning, before CloudFormation or the full test suite ran. Manual review confirmed the one reported generic-api-key occurrence was ordinary text describing 54 derived S3 object paths. The exact historical finding fingerprint is recorded in `.gitleaksignore`; all other secret scanning remains enabled. Await rerun results before merge or deployment.

### Cross-sport pipeline regression checkpoint — 18 Dec 2026

- Previous PR head `cd0c51d`: GitHub CI passed all 461 Python and 90 frontend tests, infrastructure lint, immutable asset validation, deterministic package checks, secret scan, documentation and watchdog checks. [Infrastructure CI](https://github.com/rorygleeson/afl-video-platform/actions/runs/50151973887).
- Added `tests/test_multi_sport_pipeline.py`: the real API, image/Google video and assembly worker modules execute against in-memory S3, conditional job updates, named Step Functions and simulated provider/media boundaries. Test-only AFL Spectacular Mark and Cricket Winning Six have distinct teams, scene names, reference bytes, prompts, commentary and durations. Neither is added to the repository's deployed catalogue.
- Both complete simulated jobs verify catalogue discovery, job creation, image preflight, a rejected 429 image attempt, mid-job catalogue activation of v2 (existing job stays v1, new job selects v2), all three image payloads, sequential video claim/submit/poll, duplicate submission and event rejection, ordered assembly, and final download projection. A third test verifies an incomplete cricket reference set fails before generation. The media binary, provider responses, AWS service semantics and state-machine execution are simulated; actual AWS IAM, real media and provider output remain live acceptance gates.
- Local result: all three new tests passed, plus 21 related catalogue/API/prompt tests and all 90 frontend tests. Full CI on the new head is pending. MS-16 is source-tested; MS-02, MS-13/MS-15 release integration, MS-18/MS-19 deployment and live acceptance remain open. Do not merge or deploy yet.
