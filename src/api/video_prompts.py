"""Deterministic, strictly validated preview of S3-hosted AFL video prompts.

No video model calls, no S3 writes and no billing. Templates and scenario
configuration originate in version-controlled GitHub and are published to S3.
"""
import re
from string import Template
from src.common.scenario_catalog import load_job_release

SCENE_IDS = ("scene1", "scene2", "scene3")
MAX_TEMPLATE_BYTES = 12000
NAME_RE = re.compile(r"^[^\W\d_]+(?:[ '-][^\W\d_]+)*$", re.UNICODE)



def validate_name(value, label):
    if not isinstance(value, str):
        raise ValueError(label + " is required")
    normalized = " ".join(value.strip().split())
    if len(normalized) > 40 or not NAME_RE.fullmatch(normalized):
        raise ValueError(label + " must be 1-40 letters with optional spaces, hyphens or apostrophes")
    return normalized


def render_scene(s3, asset_bucket, job, scene_id, *, allow_paid=False):
    if scene_id not in SCENE_IDS:
        raise ValueError("Unsupported scene")
    release = load_job_release(s3, asset_bucket, job)
    team = release["team"]
    first = validate_name(job.get("firstName"), "First name")
    last = validate_name(job.get("lastName"), "Surname")
    config = release["video"]
    if config.get("model") != "gemini-omni-1.2-flash" or config.get("requireExplicitPaidAction") is not True or config.get("maxPaidScenesPerRequest") != 1:
        raise ValueError("Invalid video model or paid-generation configuration")
    enabled = config.get("videoGenerationEnabled")
    if type(enabled) is not bool:
        raise ValueError("Invalid video generation configuration")
    # Paid approval cannot be inferred from S3 alone: the caller must
    # explicitly opt in, and the worker/API additionally enforce IAM+job gates.
    scenes = {scene["id"]: scene for scene in config["scenes"]}
    definition = scenes[scene_id]
    template_name = definition["template"]
    if template_name != scene_id + "-video.txt":
        raise ValueError("Unexpected scene template")
    uniform = team["uniformDescription"]
    variables = {
        "firstName": first,
        "lastName": last,
        "fullName": first + " " + last,
        "teamName": team["name"],
        "guernsey": uniform,
        "uniformDescription": uniform,
    }
    commentary = Template(definition["commentaryTemplate"]).substitute(variables)
    variables["commentary"] = commentary
    body = s3.get_object(Bucket=asset_bucket, Key=release["prefix"] + "video/" + template_name)["Body"]
    try:
        raw = body.read(MAX_TEMPLATE_BYTES + 1)
    finally:
        body.close()
    if not 0 < len(raw) <= MAX_TEMPLATE_BYTES:
        raise ValueError("Invalid video template size")
    prompt = raw.decode("utf-8")
    rendered = Template(prompt).substitute(variables)
    return {
        "sceneId": scene_id,
        "promptVersion": config["version"],
        "prompt": rendered,
        "commentary": commentary,
        "playerName": variables["fullName"],
        "teamName": variables["teamName"],
        "videoGenerationEnabled": enabled and allow_paid,
        "videoSubmissionAvailable": enabled and allow_paid,
        "durationSeconds": definition["durationSeconds"],
    }
