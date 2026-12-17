import copy
import io
import json
import unittest
from pathlib import Path
from src.common.scenario_catalog import (
    CatalogueError, load_job_release, select_release, team_master_key,
)

ROOT = Path(__file__).resolve().parents[1]
PREFIX = "sports/afl/scenarios/grand-final-winning-kick/v1/"


class LocalS3:
    def __init__(self):
        keys = ["catalog.json", PREFIX + "config.json", PREFIX + "video/config.json", "sports/afl/teams/v1.json"]
        self.files = {key: json.loads((ROOT / key).read_text()) for key in keys}
        self.reads = []

    def get_object(self, Bucket, Key):
        self.reads.append(Key)
        return {"Body": io.BytesIO(json.dumps(self.files[Key]).encode())}


class CatalogueTests(unittest.TestCase):
    def setUp(self):
        self.s3 = LocalS3()

    def select(self, team="carlton", sport="afl", scenario="grand-final-winning-kick"):
        return select_release(self.s3, "test", sport, scenario, team)

    def test_existing_release_resolves_all_18_teams(self):
        teams = self.s3.files["sports/afl/teams/v1.json"]["teams"]
        self.assertEqual(18, len(teams))
        keys = set()
        for t in teams:
            job, release = self.select(t["id"])
            self.assertEqual(PREFIX, job["scenarioAssetPrefix"])
            self.assertEqual(t, release["team"])
            self.assertEqual([4, 8, 5], [s["durationSeconds"] for s in release["sceneMetadata"]])
            for scene in ("scene1", "scene2", "scene3"):
                keys.add(team_master_key(job["sportId"], job["scenarioId"], job["scenarioVersion"], job["team"], scene))
        self.assertEqual(54, len(keys))

    def test_retry_remains_on_original_release(self):
        job, _ = self.select()
        self.s3.files["catalog.json"]["sports"][0]["scenarios"][0]["activeVersion"] = "v2"
        self.s3.files["catalog.json"]["sports"][0]["scenarios"][0]["enabled"] = False
        self.s3.reads.clear()
        self.assertEqual(PREFIX, load_job_release(self.s3, "test", job)["prefix"])
        self.assertNotIn("catalog.json", self.s3.reads)

    def test_rejects_disabled_and_unknown_selection(self):
        for args in (("unknown",), ("carlton", "unknown"), ("carlton", "afl", "unknown")):
            with self.assertRaises(CatalogueError):
                self.select(*args)
        self.s3.files["sports/afl/teams/v1.json"]["teams"][2]["enabled"] = False
        with self.assertRaises(CatalogueError):
            self.select()
        self.s3.files["catalog.json"]["sports"][0]["scenarios"][0]["enabled"] = False
        with self.assertRaises(CatalogueError):
            self.select()

    def test_rejects_path_traversal(self):
        for value in ("../afl", "afl/extra", "AFL", "", "a--b"):
            with self.assertRaises(CatalogueError):
                self.select(sport=value)
        job, _ = self.select()
        job["scenarioAssetPrefix"] = "wrong/"
        with self.assertRaises(CatalogueError):
            load_job_release(self.s3, "test", job)

    def test_rejects_mismatched_release_and_bad_scene(self):
        self.s3.files[PREFIX + "video/config.json"]["version"] = "v2"
        with self.assertRaises(CatalogueError):
            self.select()
        self.s3 = LocalS3()
        self.s3.files[PREFIX + "video/config.json"]["scenes"][0]["template"] = "../wrong.txt"
        with self.assertRaises(CatalogueError):
            self.select()

    def test_second_sport_and_scenario_fixture(self):
        afl = self.s3.files["catalog.json"]["sports"][0]
        second = copy.deepcopy(afl["scenarios"][0])
        second.update(id="offline-test", name="Offline Test")
        afl["scenarios"].append(second)
        second_prefix = "sports/afl/scenarios/offline-test/v1/"
        for suffix in ("config.json", "video/config.json"):
            config = copy.deepcopy(self.s3.files[PREFIX + suffix])
            config["scenarioId"] = "offline-test"
            self.s3.files[second_prefix + suffix] = config
        self.assertEqual(second_prefix, self.select(scenario="offline-test")[0]["scenarioAssetPrefix"])
        sport = copy.deepcopy(afl)
        sport.update(id="cricket", name="Cricket")
        sport["scenarios"] = [sport["scenarios"][0]]
        sport["scenarios"][0].update(id="winning-six", name="Winning Six")
        self.s3.files["catalog.json"]["sports"].append(sport)
        new_prefix = "sports/cricket/scenarios/winning-six/v1/"
        for suffix in ("config.json", "video/config.json"):
            config = copy.deepcopy(self.s3.files[PREFIX + suffix])
            config.update(sportId="cricket", scenarioId="winning-six")
            if suffix == "config.json":
                config["supportedTeams"] = ["test-team"]
            self.s3.files[new_prefix + suffix] = config
        teams = copy.deepcopy(self.s3.files["sports/afl/teams/v1.json"])
        teams.update(sportId="cricket", teams=[{"id":"test-team","name":"Test Team","uniformDescription":"white","enabled":True}])
        self.s3.files["sports/cricket/teams/v1.json"] = teams
        job, release = self.select(team="test-team", sport="cricket", scenario="winning-six")
        self.assertEqual(new_prefix, job["scenarioAssetPrefix"])
        self.assertEqual("Test Team", release["team"]["name"])


if __name__ == "__main__":
    unittest.main()
