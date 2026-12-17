"""Validate a complete configured content package before publishing any S3 objects.

No network, credentials, writes to S3 or generation. The JSON output lists the
exact allowlisted files and SHA-256 digests to support a later publisher.
"""
import argparse
import hashlib
import json
import struct
import sys
import zlib
from pathlib import Path
from string import Template

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from src.common.scenario_catalog import (  # noqa: E402
    SCENE_IDS, active_catalogue, indexed, load_job_release, read_json,
    release_prefix, team_master_key,
)

IMAGE_MODEL = "gemini-3-pro-image"
VIDEO_MODEL = "gemini-omni-1.2-flash"
MAX_PROMPT_BYTES = 12000


class LocalAssets:
    def __init__(self, root):
        self.root = root

    def get_object(self, Bucket, Key):
        return {"Body": (self.root / Key).open("rb")}


def require(condition, message):
    if not condition:
        raise ValueError(message)


def check_png(path):
    size = path.stat().st_size
    require(100_000 <= size <= 15_000_000, f"{path}: invalid PNG size")
    with path.open("rb") as stream:
        header = stream.read(33)
    require(len(header) == 33 and header[:8] == b"\x89PNG\r\n\x1a\n",
            f"{path}: not a PNG")
    require(header[8:16] == b"\x00\x00\x00\x0dIHDR", f"{path}: invalid IHDR")
    require(zlib.crc32(header[12:29]) == struct.unpack(">I", header[29:33])[0],
            f"{path}: invalid IHDR checksum")
    width, height = struct.unpack(">II", header[16:24])
    require(width >= 720 and height >= 1280 and abs(width * 16 - height * 9) <= max(width, height) // 50,
            f"{path}: expected vertical 9:16, at least 720x1280")


def check_prompts(root, release):
    image, video = release["image"], release["video"]
    prompt = image.get("identityOnlyPrompt")
    require(isinstance(prompt, str) and 100 <= len(prompt) <= 8000, "Invalid shared image instruction")
    for scene in image["scenes"]:
        instructions = scene.get("identityOnlyInstructions")
        require(scene.get("enabled") is True and scene.get("model") == IMAGE_MODEL
                and scene.get("operation") == "image_edit", "Invalid image scene")
        require(isinstance(instructions, str) and 100 <= len(instructions) <= 5000,
                "Invalid image scene instruction")
    require(video.get("model") == VIDEO_MODEL and video.get("requireExplicitPaidAction") is True
            and type(video.get("videoGenerationEnabled")) is bool
            and type(video.get("maxPaidScenesPerRequest")) is int
            and video["maxPaidScenesPerRequest"] == 1, "Invalid video model or payment controls")
    team = release["team"]
    variables = {"firstName": "Test", "lastName": "Player", "fullName": "Test Player",
                 "teamName": team["name"], "guernsey": team["uniformDescription"],
                 "uniformDescription": team["uniformDescription"]}
    declared = video.get("requiredVariables")
    require(isinstance(declared, list) and all(isinstance(v, str) for v in declared)
            and len(set(declared)) == len(declared)
            and set(declared) <= set(variables) | {"commentary"}, "Unexpected prompt variables")
    for scene in video["scenes"]:
        template = root / release["prefix"] / "video" / scene["template"]
        raw = template.read_bytes()
        require(0 < len(raw) <= MAX_PROMPT_BYTES, f"{template}: invalid template size")
        commentary = Template(scene["commentaryTemplate"]).substitute(variables)
        rendered = Template(raw.decode("utf-8")).substitute({**variables, "commentary": commentary})
        require(100 <= len(rendered) <= MAX_PROMPT_BYTES and "9:16" in rendered,
                f"{template}: invalid rendered prompt")


def validate(root):
    root = Path(root)
    s3 = LocalAssets(root)
    files = {"catalog.json"}
    catalogue = active_catalogue(s3, "local")
    for sport in indexed(catalogue["sports"], "sports").values():
        for scenario in indexed(sport["scenarios"], "scenarios").values():
            version = scenario["activeVersion"]
            prefix = release_prefix(sport["id"], scenario["id"], version)
            image = read_json(s3, "local", prefix + "config.json")
            team_ids = image.get("supportedTeams")
            require(isinstance(team_ids, list) and team_ids, "No supported teams")
            files.update((prefix + "config.json", prefix + "video/config.json"))
            for team in team_ids:
                release = load_job_release(s3, "local", {
                    "sportId": sport["id"], "scenarioId": scenario["id"],
                    "scenarioVersion": version, "team": team,
                })
                files.add(f"sports/{sport['id']}/teams/{release['image']['teamVersion']}.json")
                check_prompts(root, release)
                for scene in SCENE_IDS:
                    key = team_master_key(sport["id"], scenario["id"], version, team, scene)
                    check_png(root / key)
                    files.add(key)
                    files.add(prefix + f"video/{scene}-video.txt")
    return {"schemaVersion": 1, "files": [
        {"key": key, "sha256": hashlib.sha256((root / key).read_bytes()).hexdigest()}
        for key in sorted(files)
    ]}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=ROOT)
    args = parser.parse_args()
    print(json.dumps(validate(args.root), indent=2))
