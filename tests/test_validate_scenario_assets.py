import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from src.api.video_prompts import render_scene
from scripts.validate_scenario_assets import LocalAssets, check_prompts, check_png
from src.common.scenario_catalog import load_job_release

ROOT = Path(__file__).resolve().parents[1]
JOB = {"sportId": "afl", "scenarioId": "grand-final-winning-kick", "scenarioVersion": "v1", "team": "carlton"}


class AssetValidationTests(unittest.TestCase):
    def test_all_18_team_prompts_render(self):
        teams = json.loads((ROOT / "sports/afl/teams/v1.json").read_text())["teams"]
        for team in teams:
            release = load_job_release(LocalAssets(ROOT), "local", {**JOB, "team": team["id"]})
            check_prompts(ROOT, release)

    def test_mark_prompts_for_every_team(self):
        assets = LocalAssets(ROOT)
        for team in json.loads((ROOT / "sports/afl/teams/v1.json").read_text())["teams"]:
            job = {**JOB, "scenarioId": "spectacular-mark", "team": team["id"],
                   "firstName": "Test", "lastName": "Player"}
            release = load_job_release(assets, "local", job)
            check_prompts(ROOT, release)
            for scene in release["video"]["scenes"]:
                result = render_scene(assets, "local", job, scene["id"])
                self.assertIn(result["commentary"], result["prompt"])
                self.assertIn(team["uniformDescription"], result["prompt"])
                self.assertFalse(result["videoGenerationEnabled"])

    def test_bad_payment_gate_is_rejected(self):
        release = load_job_release(LocalAssets(ROOT), "local", JOB)
        release["video"]["requireExplicitPaidAction"] = False
        with self.assertRaises(ValueError):
            check_prompts(ROOT, release)

    def test_missing_and_invalid_png_fail(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "missing.png"
            with self.assertRaises(FileNotFoundError):
                check_png(path)
            path.write_bytes(b"x" * 100_000)
            with self.assertRaises(ValueError):
                check_png(path)

    def test_original_rendered_prompt_hashes_preserved(self):
        baseline = json.loads((ROOT / "tests/fixtures/winning_kick_prompt_baseline.json").read_text())
        def digest(value):
            return hashlib.sha256(value.encode()).hexdigest()
        for team, expected in baseline["videoPrompts"].items():
            release = load_job_release(LocalAssets(ROOT), "local", {**JOB, "team": team})
            image = release["image"]
            for scene in image["scenes"]:
                prompt = image["identityOnlyPrompt"] + "\n\n" + scene["identityOnlyInstructions"]
                self.assertEqual(baseline["imagePrompts"][scene["id"]], digest(prompt))
            for scene in release["video"]["scenes"]:
                result = render_scene(LocalAssets(ROOT), "local", {
                    **JOB, "team": team, "firstName": baseline["firstName"], "lastName": baseline["lastName"]
                }, scene["id"])
                self.assertEqual(expected[scene["id"]], {
                    "prompt": digest(result["prompt"]), "commentary": digest(result["commentary"]),
                    "durationSeconds": result["durationSeconds"]})
                self.assertFalse(result["videoGenerationEnabled"])
