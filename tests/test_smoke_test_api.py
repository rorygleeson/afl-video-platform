import sys
import unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from smoke_test_api import verify_payload

class ApiSmokeTests(unittest.TestCase):
    def test_valid_scenario(self):
        sports = [{"id":"afl","name":"AFL"}]
        scenario = {"sportId":"afl","id":"grand-final-winning-kick","name":"Winning Kick","version":"v1","sceneCount":3,
                    "sceneMetadata":[{"id":f"scene{n}","name":f"Scene {n}","durationSeconds":4} for n in (1,2,3)],
                    "teams":[{"id":"carlton","name":"Carlton Blues"}]}
        self.assertEqual({"afl/grand-final-winning-kick":1}, verify_payload(200, {"sports":sports,"scenarios":[scenario]}))
        self.assertEqual({"afl/grand-final-winning-kick":1,"afl/other":1}, verify_payload(200, {"sports":sports,"scenarios":[scenario,{**scenario,"id":"other"}]}))
    def test_rejects_wrong_status(self):
        with self.assertRaises(ValueError):
            verify_payload(403, {"scenarios": []})
    def test_rejects_invalid_payload(self):
        with self.assertRaises(ValueError):
            verify_payload(200, {"scenarios": [{"id": "x", "sceneCount": 2}]})
if __name__ == "__main__":
    unittest.main()
