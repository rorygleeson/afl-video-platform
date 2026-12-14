# HTTP API

Current main source baseline: 4 December 2026. See the [OpenAPI specification](openapi.json) for request/response schemas and [API handler](../src/api/handler.py) for implementation.

The browser uses API Gateway and Lambda for uploads, job creation, initial generation, status and media links. Backend events advance subsequent scenes. Developer diagnostics and explicit paid retry controls are not customer authentication or payment entitlement.

## Complete HTTP route inventory — 20 method/path combinations

The following entries have been checked against the **actual dispatcher**, not copied from old plans. Braces are explanatory placeholders, not literal path characters.

| # | Method | Route | Handler | Request/response and safeguards |
|---:|---|---|---|---|
| 1 | GET | `/scenarios` | Inline dispatcher | `200 {scenarios:[...]}`; `parallelScenes:true` refers to three concurrent **image** branches. |
| 2 | POST | `/uploads` | `presign_upload` | JSON `{contentType,sizeBytes}`; JPEG/PNG/WebP, 1 byte–10 MiB; returns `uploadKey`, presigned S3 POST `upload:{url,fields}`, `expiresInSeconds:300`. |
| 3 | POST | `/jobs` | `create_job` | Requires `Idempotency-Key`; `uploadKey,scenarioId,team,firstName,lastName,personalMessage?,confirmPaidSequence?`; S3 HEAD/type checks; returns `201 {job}`, matching replay `200`, conflicting fingerprint `409`. |
| 4 | GET | `/jobs/{jobId}` | `public_job + overall_job_progress` | `200 {job:{...,status,scenes,progress}}`; legacy `status` is **image job only**; `progress` covers full video job. |
| 5 | GET | `/jobs/{jobId}/selfie` | `selfie_for_job` | `200 {jobId,url,expiresInSeconds:300}` for saved selfie; GET only, never reuploads. May return 404 if reference absent. |
| 6 | POST | `/jobs/{jobId}/generate` | `start_images` | Named image workflow started once; `202` start/already requested, `200` already progressed, `409` terminal. No Idempotency-Key required. |
| 7 | GET | `/jobs/{jobId}/images` | `images_for_job` | `200 {jobId,status,scenes,images:[{sceneId,url}]}`; completed reference images signed individually. |
| 8 | GET | `/jobs/{jobId}/video/{scene}/preview` | `preview_video_prompt` | Developer-only rendered scene prompt/metadata, not a generated MP4 or provider request. |
| 9 | GET | `/jobs/{jobId}/video/scene1/preflight` | `scene1_preflight` | Read/validation diagnostic, not video generation. |
| 10 | GET | `/video/auth-check` | `google_auth_check` | Legacy Google worker auth diagnostic, no model-generation POST. |
| 11 | GET | `/video/paid-google-auth-check` | `paid_google_connectivity_check` | Google paid-worker auth diagnostic, **not** a paid generation request. |
| 12 | POST | `/jobs/{jobId}/real-videos/sequence` | `start_video_sequence` | `Idempotency-Key` + exact `{confirmPaidSequence:true}`; reserved sequential generation; current browser does **not** call this normally. |
| 13 | POST | `/jobs/{jobId}/real-videos/{scene}` | `start_real_scene` | `Idempotency-Key` + explicit `confirmPaidScene`; developer/manual scene admission only; checks predecessor MP4 and ownership. |
| 14 | POST | `/jobs/{jobId}/real-videos/{scene}/retry` | `retry_failed_real_scene` | `Idempotency-Key` + exact `{confirmRetryScene:"sceneN"}`; **manual** retry only after confirmed provider terminal failure and prior SFN success; max 10 authorised attempts per scene. |
| 15 | GET | `/jobs/{jobId}/real-videos/{scene}/diagnostics` | `failed_video_diagnostic` | Developer diagnostic for eligible failed interaction; may perform **read-only** Google operation lookup; no provider POST. |
| 16 | GET | `/jobs/{jobId}/videos` | `video_status` | `200 {jobId,videoGenerationMode,realVideoMode,scene1PaidApproved,sequence,paidScenes,videos,assembly,progress}`. |
| 17 | GET | `/jobs/{jobId}/videos/{scene}` | `video_status` | `200 {jobId,video}`; signs completed scene MP4 with fresh URL, does not restart it. |
| 18 | POST | `/jobs/{jobId}/videos/{scene}` | `start_mock_video` | **Legacy MOCK_ONLY**, `Idempotency-Key` required; never use to start real Google generation. |
| 19 | POST | `/jobs/{jobId}/assembly` | `start_assembly` | No Idempotency-Key header required; verifies three completed scene objects, reserves one `final-{jobId}` execution and reconciles QUEUED reservation. Current normal sequence uses EventBridge instead. |
| 20 | GET | `/jobs/{jobId}/assembly` | `assembly_public` | `200 {jobId,assembly:{status,ready,enabled,...}}`, with fresh final `url` and `downloadUrl` when completed. |

**Not HTTP endpoints:** `image_sequence_event` and `video_sequence_event` are IAM/EventBridge-delivered Lambda events. `op:"reconcile_assembly"`, `op:"record_recovery_issue"` and `op:"recover_existing_google_interaction"` are internal Lambda invocations, never public REST routes. The API Gateway OPTIONS mock isn't an application business endpoint.

## Shared rules

Use the same idempotency key and input when replaying a supported creation request. Signed URLs are short-lived; renew through read-only endpoints. Never treat a lost response as evidence that Google rejected a paid POST. The API supports internal EventBridge and IAM-invoked recovery operations which are not public HTTP endpoints. See [job statuses](JOB_STATUSES.md) and [recovery](RESILIENCE.md).

The existing OpenAPI JSON has not been changed in this documentation-only cleanup. Route inventory is checked by existing CI; schema-level alignment requires separate review.
