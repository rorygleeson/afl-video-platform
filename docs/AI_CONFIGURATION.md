# AI generation and scenario configuration

Source baseline: main dde4c6e. The application uses one AFL scenario with team-specific masters and three scene definitions.

| Stage | Provider / implementation |
|---|---|
| Reference images | Direct Google Vertex AI gemini-3-pro-image; team-specific master and customer selfie |
| Animated clips | Gemini Omni 1.2 Flash via Google Interactions API; one reference image per scene, rendered scene prompt and configured duration |
| Final video | FFmpeg assembly and personalised message rendering in AWS |

The scenario configuration, team masters and prompt text are maintained under [scenarios](../scenarios). The image worker validates scenario configuration and uses team-specific keys. The video prompt renderer validates names and resolves approved scene templates and customer/team fields. A preview renders prompt metadata without requesting paid video generation.

Prompt and asset updates require separate review. This documentation cleanup does not modify any prompt, team artwork, provider model or configuration. See [security](SECURITY.md) for federation and [retries](RETRIES_AND_TIMEOUTS.md) for cost safety.

Source: [image worker](../src/image_worker/handler.py), [direct adapter](../src/image_worker/google_direct.py), [video prompt renderer](../src/api/video_prompts.py), [Google worker](../src/google_video_worker/handler.py).
