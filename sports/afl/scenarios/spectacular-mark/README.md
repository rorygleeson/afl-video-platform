# Spectacular Mark v1

Copy the template agent’s approved face and hair masked PNGs into the 18 existing folders under `v1/teams/`. Use the folder IDs exactly as supplied. The template agent’s recipe version 2 is independent of this first platform release, v1.

| File in each team folder | Starting frame | Video duration |
| --- | --- | --- |
| scene1-start-masked.png | Approach to the pack | 4 seconds |
| scene2-start-masked.png | High mark above the pack | 8 seconds |
| scene3-start-masked.png | Celebration | 5 seconds |

Use portrait 9:16 PNGs, preferably 1080 × 1920, minimum 720 × 1280, 100,000 to 15,000,000 bytes each. Review all 54 images for correct team, masked player, hand and ball placement, and continuity. Keep the three files directly in each team folder, for example `v1/teams/carlton/scene2-start-masked.png`.

Check the starting poses against the image instructions in `v1/config.json` and the timed prompts in `v1/video/scene1-video.txt`, `scene2-video.txt` and `scene3-video.txt`. Commentary and durations live in `v1/video/config.json`.

From the repository root run `python3 scripts/validate_scenario_assets.py`. This validates the configured packages and prints the publication manifest. It cannot judge the masks or scene content. Commit all PNGs on the feature branch and review the changes before merging. After validation and merge, run **Publish versioned sports scenario assets** on main with `PUBLISH_SCENARIOS`. The workflow verifies immutable files before updating the catalogue. Copying images alone does not publish.

In a fresh job, load AFL, switch between Winning Kick and Spectacular Mark, and verify 18 teams and the correct scene labels. Check the personalised images before approving paid video generation. Once published, make further content changes in a new version.
