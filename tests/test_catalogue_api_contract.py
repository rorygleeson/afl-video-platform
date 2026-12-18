"""Execute the actual API create/projection and image helpers without AWS SDK."""
import ast
import hashlib
import json
import re
import time
import unittest
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from unittest.mock import Mock

from scripts.validate_scenario_assets import LocalAssets
from src.api.video_prompts import validate_name
from src.common.scenario_catalog import identifier, public_catalogue, select_release

ROOT = Path(__file__).resolve().parents[1]


def functions(source, names, env):
    tree = ast.parse((ROOT / source).read_text())
    selected = [node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name in names]
    assert len(selected) == len(names)
    exec(compile(ast.Module(body=selected, type_ignores=[]), source, "exec"), env)
    return env


class CatalogueAPIContractTests(unittest.TestCase):
    def setUp(self):
        self.s3 = LocalAssets(ROOT)
        self.s3.head_object = Mock(return_value={"ContentLength": 1024, "ContentType": "image/png"})
        self.jobs = {}
        ddb = Mock()
        ddb.put_item.side_effect = lambda Item, **kwargs: self.jobs.update({Item["jobId"]: Item})
        self.get_job = Mock(side_effect=self.jobs.get)
        self.select = Mock(side_effect=select_release)
        self.env = functions("src/api/handler.py", {"create_job", "public_job", "body_json", "response", "validate_personal_message"}, {
            "hashlib": hashlib, "json": json, "datetime": datetime, "timezone": timezone, "time": time,
            "identifier": identifier, "select_release": self.select, "validate_name": validate_name,
            "UPLOAD_KEY_RE": re.compile(r"^uploads/[0-9a-f]{32}\.(jpg|png|webp)$"),
            "IDEMPOTENCY_RE": re.compile(r"^[A-Za-z0-9_-]{12,128}$"),
            "FRONTEND_ORIGIN": "https://example.invalid", "SCENARIO_ASSET_BUCKET": "assets",
            "UPLOAD_BUCKET": "uploads", "MAX_UPLOAD": 10*1024*1024, "MIME_EXT": {"image/png": "png"},
            "S3": self.s3, "DDB": ddb, "get_job": self.get_job,
        })
        self.data = {"sportId": "afl", "scenarioId": "grand-final-winning-kick", "team": "carlton",
                     "firstName": "Test", "lastName": "Player", "uploadKey": "uploads/" + "a"*32 + ".png"}

    def create(self, **updates):
        return self.env["create_job"]({"body": json.dumps({**self.data, **updates}), "headers": {"Idempotency-Key": "test-request-1234"}})

    def test_selected_version_and_metadata_saved_and_returned(self):
        response = self.create()
        self.assertEqual(response["statusCode"], 201)
        job = json.loads(response["body"])["job"]
        saved = self.jobs[job["jobId"]]
        self.assertEqual(saved["scenarioVersion"], "v1")
        self.assertEqual(saved["scenarioAssetPrefix"], "sports/afl/scenarios/grand-final-winning-kick/v1/")
        self.assertEqual(job["sportId"], "afl")
        self.assertNotIn("scenarioAssetPrefix", job)
        saved["sceneMetadata"][0]["durationSeconds"] = Decimal(4)
        self.assertEqual(self.env["public_job"](saved)["sceneMetadata"][0]["durationSeconds"], 4)

    def test_idempotent_retry_does_not_resolve_active_catalogue_again(self):
        self.assertEqual(self.create()["statusCode"], 201)
        self.select.side_effect = AssertionError("must not read current catalogue")
        self.assertEqual(self.create()["statusCode"], 200)
        self.assertEqual(self.create(team="geelong")["statusCode"], 409)
        self.assertEqual(self.s3.head_object.call_count, 1)

    def test_unknown_team_is_rejected_before_upload_check(self):
        with self.assertRaises(ValueError):
            self.create(team="unknown")
        self.s3.head_object.assert_not_called()

    def test_public_catalogue_has_all_teams_and_no_private_configuration(self):
        result = public_catalogue(self.s3, "assets")
        self.assertEqual(result["sports"], [{"id": "afl", "name": "AFL"}])
        kick, mark = result["scenarios"]
        self.assertEqual(kick["id"], "grand-final-winning-kick")
        self.assertEqual(mark["name"], "Spectacular Mark")
        self.assertEqual([x["name"] for x in mark["sceneMetadata"]],
                         ["Approach", "High mark", "Celebration"])
        self.assertEqual(len(kick["teams"]), 18)
        self.assertEqual(mark["teams"], kick["teams"])
        for scenario in (kick, mark):
            self.assertTrue(scenario["imageGenerationEnabled"])
            self.assertEqual([x["durationSeconds"] for x in scenario["sceneMetadata"]], [4, 8, 5])
        self.assertNotIn("identityOnlyPrompt", json.dumps(result))
        self.assertNotIn("uniformDescription", json.dumps(result))


    def test_mark_job_pins_its_own_references(self):
        response = self.create(scenarioId="spectacular-mark")
        self.assertEqual(response["statusCode"], 201)
        job = json.loads(response["body"])["job"]
        self.assertEqual(job["scenarioId"], "spectacular-mark")
        self.assertEqual(self.jobs[job["jobId"]]["scenarioAssetPrefix"],
                         "sports/afl/scenarios/spectacular-mark/v1/")
