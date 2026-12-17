# Sports scenario onboarding

**Status:** Target workflow in multi-sport feature branch; not deployed. Do not publish content until the Winning Kick cutover is verified and approved in [the expansion roadmap](MULTI_SPORT_EXPANSION_PLAN.md).

## From your laptop to an enabled scenario

1. Create three master images for the desired sporting moment. Use the separate [Template Creation Agent](https://github.com/rorygleeson/afl-video-platform-template-creation-agent) to generate team variants; manually review and approve them. The agent never publishes live content.
2. Copy the three finished, face/hair-masked PNGs for each supported team into the new versioned scenario folder. Names must be `scene1-start-masked.png`, `scene2-start-masked.png` and `scene3-start-masked.png`. Prefer 1080×1920; validator requires portrait 9:16, at least 720×1280 and 100 KB–15 MB.
3. For a new sport, create `sports/<sport>/teams/v1.json` with team IDs, names, uniform descriptions and enabled flags. For existing sports reuse a team version or create a new version if metadata changes. Do not overwrite published files.
4. Create `sports/<sport>/scenarios/<scenario>/v1/config.json` and `video/config.json`, using the Winning Kick files as examples. Configure three ordered scenes, target image instructions, labels, video durations and per-scene commentary. Keep supported image/video models and explicit paid consent; scene duration 3–15 seconds. Write separate video prompt text files for scene1, scene2 and scene3. Prompt substitution variables include firstName, lastName, fullName, teamName, uniformDescription (existing guernsey alias supported) and commentary.
5. Register the sport/scenario and selected release in `catalog.json`; only enabled scenarios and teams become selectable. Do not enable an unfinished real scenario.
6. From repository root run `python scripts/validate_scenario_assets.py`. It checks config, rendered prompts and the required complete image set, and emits a SHA-256 asset manifest. Run unit tests and have the package reviewed. This check is structural, not a replacement for human visual review.
7. After the platform and publishing role are deployed and verified, run the manual **Publish versioned sports scenario assets** workflow from main with confirmation `PUBLISH_SCENARIOS`. It byte-verifies all assets, refuses content changes under an existing release path, and activates the catalogue last using conditional writes. No app deployment or paid generation occurs in this workflow.
8. Test the new scenario with one explicitly approved end-to-end job before treating it as ready. To disable it, publish a catalogue with its enabled flag false (leave immutable assets available for existing jobs). To roll back content, select the verified older immutable version.

## Example layout

```text
catalog.json
sports/
  afl/
    teams/v1.json
    scenarios/
      grand-final-winning-kick/v1/
        config.json
        teams/carlton/scene1-start-masked.png
        teams/carlton/scene2-start-masked.png
        teams/carlton/scene3-start-masked.png
        video/config.json
        video/scene1-video.txt
        video/scene2-video.txt
        video/scene3-video.txt
```

The release's teamVersion pins its team metadata. New jobs select the current activeVersion on the server; retries never switch versions. Preserve original releases referenced by live jobs, and do not publish temporary source artwork or agent run reports. The first migration includes only Winning Kick, all 18 teams and 54 existing reference images; Spectacular Mark and further sports remain deferred.

## Deployment prerequisites still open

The existing S3 publishing role needs least-privilege access to the new content keys (GetObject/PutObject and restricted listing for absent-key checks). Verify exact live bucket, policies, captured artifacts, CloudFormation change sets and rollback path. Do not use the old handler-only Google deployment helper to ship the new renderer. The offline `scripts/repack_multi_sport_google_worker.py` prepares a verified package from the captured live ZIP but does not deploy it.
