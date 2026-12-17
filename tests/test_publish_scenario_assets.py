import io
import tempfile
import unittest
from pathlib import Path
from scripts.publish_scenario_assets import digest, publish_manifest


class Missing(Exception):
    response = {"Error": {"Code": "NoSuchKey"}}


class FakeS3:
    def __init__(self, objects=None):
        self.objects = objects or {}
        self.writes = []

    def get_object(self, Bucket, Key):
        if Key not in self.objects:
            raise Missing()
        return {"Body": io.BytesIO(self.objects[Key]), "ETag": digest(self.objects[Key])}

    def put_object(self, **kwargs):
        key = kwargs["Key"]
        if "IfNoneMatch" in kwargs and key in self.objects:
            raise ValueError("Object exists")
        if "IfMatch" in kwargs and kwargs["IfMatch"] != digest(self.objects[key]):
            raise ValueError("Catalogue changed")
        self.objects[key] = kwargs["Body"]
        self.writes.append((key, kwargs))


class PublisherTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.assets = {"catalog.json": b"new catalogue", "sports/test/teams/v1.json": b"team", "sports/test/scenarios/test/v1/config.json": b"config"}
        for key, data in self.assets.items():
            p = self.root / key
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(data)
        self.manifest = {"files": [{"key": k, "sha256": digest(v)} for k,v in self.assets.items()]}

    def test_immutable_assets_first_catalogue_last_and_repeat_is_noop(self):
        s3 = FakeS3({"catalog.json":b"old"})
        result = publish_manifest(s3, "assets", self.root, self.manifest)
        self.assertEqual(s3.writes[-1][0], "catalog.json")
        self.assertIn("IfMatch", s3.writes[-1][1])
        self.assertTrue(all("IfNoneMatch" in request for _,request in s3.writes[:-1]))
        self.assertEqual(result["newAssets"], 2)
        s3.writes.clear()
        publish_manifest(s3, "assets", self.root, self.manifest)
        self.assertEqual(s3.writes, [])

    def test_conflict_fails_before_any_write(self):
        s3 = FakeS3({"sports/test/teams/v1.json":b"different"})
        with self.assertRaisesRegex(ValueError, "Immutable release conflict"):
            publish_manifest(s3, "assets", self.root, self.manifest)
        self.assertEqual(s3.writes, [])

    def test_changed_local_file_is_rejected(self):
        (self.root / "sports/test/teams/v1.json").write_bytes(b"changed")
        s3 = FakeS3()
        with self.assertRaisesRegex(ValueError, "Local validated asset changed"):
            publish_manifest(s3, "assets", self.root, self.manifest)
        self.assertEqual(s3.writes, [])
