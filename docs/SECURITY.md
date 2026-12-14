# Security and identity

Source baseline: main dde4c6e. Security responsibilities are separated across cloud services.

| Boundary | Mechanism |
|---|---|
| Browser and frontend | CloudFront serves a private S3 origin; API returns short-lived signed media URLs |
| API | Developer-mode API Gateway API key (usage plan; not customer authentication), input validation, job and attempt identifiers |
| AWS runtime | Lambda execution roles and scoped Step Functions invocation/inspection permissions |
| AWS to Google | Workload Identity Federation: AWS identity exchanged for Google credentials with service-account impersonation; no long-lived Google key required by this design |
| GitHub to AWS | OIDC deployment role, separate from runtime roles |

The image adapter and video worker obtain Google access credentials independently. Never log credentials, signed URLs, selfie bytes or raw provider responses. Provider diagnostics are bounded and sanitised. Paid approval is a generation-cost guard, not evidence of customer payment or entitlement.

Customer-scoped access, secure anonymous job recovery and Stripe/payment/refund controls remain outstanding. Do not describe developer-mode access as production customer authentication. Verify effective live IAM permissions and boundaries rather than assuming a source template has been deployed.

References: [backend template](../infrastructure/app/backend.yaml), [Google worker template](../infrastructure/app/google-video.yaml), [image adapter](../src/image_worker/google_direct.py), [video worker](../src/google_video_worker/handler.py), [CI/CD](CI_CD.md).
