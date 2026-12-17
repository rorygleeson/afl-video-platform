#!/usr/bin/env python3
"""Prepare the Google worker migration ZIP from a verified captured live ZIP.

Offline only. No AWS upload or deployment. Fail closed unless the captured
artifact matches the expected Lambda CodeSha256 and repository provider handler.
"""
import argparse
import base64
import copy
import hashlib
import io
from pathlib import Path
import zipfile

ROOT = Path(__file__).resolve().parents[1]
ADDITIONS = (
    "src/__init__.py",
    "src/common/__init__.py",
    "src/common/scenario_catalog.py",
)


def code_sha(data):
    return base64.b64encode(hashlib.sha256(data).digest()).decode("ascii")


def repack(previous, expected_code_sha, root=ROOT):
    if code_sha(previous) != expected_code_sha:
        raise ValueError("Captured ZIP does not match verified live Lambda CodeSha256")
    root = Path(root)
    provider_handler = (root / "src/google_video_worker/handler.py").read_bytes()
    replacement = (root / "src/api/video_prompts.py").read_bytes()
    additions = {name: (root / name).read_bytes() for name in ADDITIONS}
    for name, source in {"video_prompts.py": replacement, **additions}.items():
        compile(source, name, "exec")
    out = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(previous)) as old:
        names = old.namelist()
        if old.testzip() is not None or len(names) != len(set(names)) or not {"handler.py", "video_prompts.py"} <= set(names):
            raise ValueError("Unexpected original Google artifact")
        if old.read("handler.py") != provider_handler:
            raise ValueError("Live provider handler differs from repository; reconcile before migration")
        if set(additions) & set(names):
            raise ValueError("Unexpected existing scenario module paths in original artifact")
        with zipfile.ZipFile(out, "w") as new:
            new.comment = old.comment
            for item in old.infolist():
                new.writestr(copy.copy(item), replacement if item.filename == "video_prompts.py" else old.read(item.filename))
            for name, source in additions.items():
                info = zipfile.ZipInfo(name, (1980, 1, 1, 0, 0, 0))
                info.compress_type = zipfile.ZIP_DEFLATED
                info.external_attr = 0o644 << 16
                new.writestr(info, source)
        proposed = out.getvalue()
        with zipfile.ZipFile(io.BytesIO(proposed)) as new:
            if new.testzip() is not None or set(new.namelist()) != set(names) | set(additions):
                raise ValueError("Repacked artifact failed integrity verification")
            for name in names:
                expected = replacement if name == "video_prompts.py" else old.read(name)
                if new.read(name) != expected:
                    raise ValueError("Unexpected changed artifact entry: " + name)
            for name, content in additions.items():
                if new.read(name) != content:
                    raise ValueError("Scenario module packaging mismatch")
    return proposed


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--captured-zip", type=Path, required=True)
    p.add_argument("--expected-code-sha", required=True, help="Verified live Lambda CodeSha256 (base64)")
    p.add_argument("--output", type=Path, required=True)
    args = p.parse_args()
    data = repack(args.captured_zip.read_bytes(), args.expected_code_sha)
    if args.output.exists():
        raise SystemExit("Output already exists; refusing overwrite")
    args.output.write_bytes(data)
    print("Proposed CodeSha256:", code_sha(data))
