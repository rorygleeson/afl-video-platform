import io
import unittest
import zipfile
from pathlib import Path
from scripts.repack_multi_sport_google_worker import ADDITIONS, code_sha, repack

ROOT = Path(__file__).resolve().parents[1]


class GooglePackageTests(unittest.TestCase):
    def baseline(self, handler=None):
        out = io.BytesIO()
        with zipfile.ZipFile(out, "w") as archive:
            archive.writestr("handler.py", handler if handler is not None else (ROOT / "src/google_video_worker/handler.py").read_bytes())
            archive.writestr("video_prompts.py", b"old")
            archive.writestr("dependency/data.bin", b"untouched")
        return out.getvalue()

    def test_exact_provider_and_dependencies_preserved(self):
        previous = self.baseline()
        result = repack(previous, code_sha(previous))
        self.assertEqual(result, repack(previous, code_sha(previous)))
        with zipfile.ZipFile(io.BytesIO(result)) as archive:
            self.assertEqual(archive.read("dependency/data.bin"), b"untouched")
            self.assertEqual(archive.read("handler.py"), (ROOT / "src/google_video_worker/handler.py").read_bytes())
            self.assertEqual(archive.read("video_prompts.py"), (ROOT / "src/api/video_prompts.py").read_bytes())
            for name in ADDITIONS:
                self.assertEqual(archive.read(name), (ROOT / name).read_bytes())

    def test_refuses_wrong_live_hash(self):
        with self.assertRaises(ValueError):
            repack(self.baseline(), "wrong")

    def test_refuses_provider_handler_drift(self):
        previous = self.baseline(b"not current provider handler")
        with self.assertRaises(ValueError):
            repack(previous, code_sha(previous))
