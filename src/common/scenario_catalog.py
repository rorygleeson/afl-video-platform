"""Read-only catalogue and immutable three-scene release resolution.

This module is packaged into the existing API, image and video Lambda ZIPs.
It never starts generation, publishes content, or accepts client-supplied S3 keys.
"""
import json
import re

SCENE_IDS = ("scene1", "scene2", "scene3")
MAX_JSON_BYTES = 65536
_ID = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")
_VERSION = re.compile(r"v[1-9][0-9]{0,8}")


class CatalogueError(ValueError):
    """Invalid or unavailable catalogue selection/configuration."""


def identifier(value):
    if not isinstance(value, str) or len(value) > 80 or not _ID.fullmatch(value):
        raise CatalogueError("Invalid identifier")
    return value


def version_id(value):
    if not isinstance(value, str) or not _VERSION.fullmatch(value):
        raise CatalogueError("Invalid release version")
    return value


def release_prefix(sport, scenario, version):
    return f"sports/{identifier(sport)}/scenarios/{identifier(scenario)}/{version_id(version)}/"


def team_master_key(sport, scenario, version, team, scene):
    if scene not in SCENE_IDS:
        raise CatalogueError("Invalid scene")
    return release_prefix(sport, scenario, version) + f"teams/{identifier(team)}/{scene}-start-masked.png"


def read_json(s3, bucket, key):
    body = s3.get_object(Bucket=bucket, Key=key)["Body"]
    try:
        data = body.read(MAX_JSON_BYTES + 1)
    finally:
        body.close()
    if len(data) > MAX_JSON_BYTES:
        raise CatalogueError("Configuration exceeds size limit")
    try:
        obj = json.loads(data)
    except (ValueError, UnicodeError) as exc:
        raise CatalogueError("Invalid JSON configuration") from exc
    if not isinstance(obj, dict) or type(obj.get("schemaVersion")) is not int or obj["schemaVersion"] != 1:
        raise CatalogueError("Unsupported configuration schema")
    return obj


def indexed(items, label):
    if not isinstance(items, list) or not items:
        raise CatalogueError(f"Missing {label}")
    result = {}
    for item in items:
        if not isinstance(item, dict):
            raise CatalogueError(f"Invalid {label} entry")
        key = identifier(item.get("id"))
        if key in result:
            raise CatalogueError(f"Duplicate {label} entry")
        if type(item.get("enabled")) is not bool or not isinstance(item.get("name"), str) or not item["name"].strip():
            raise CatalogueError(f"Invalid {label} metadata")
        result[key] = item
    return result


def active_catalogue(s3, bucket):
    catalogue = read_json(s3, bucket, "catalog.json")
    sports = indexed(catalogue.get("sports"), "sports")
    for sport in sports.values():
        scenarios = indexed(sport.get("scenarios"), "scenarios")
        for scenario in scenarios.values():
            version_id(scenario.get("activeVersion"))
    return catalogue


def select_release(s3, bucket, sport_id, scenario_id, team_id):
    """New job selection only; enabled flags are checked here."""
    sport_id, scenario_id, team_id = map(identifier, (sport_id, scenario_id, team_id))
    sports = indexed(active_catalogue(s3, bucket)["sports"], "sports")
    sport = sports.get(sport_id)
    scenario = indexed(sport["scenarios"], "scenarios").get(scenario_id) if sport and sport["enabled"] else None
    if not scenario or not scenario["enabled"]:
        raise CatalogueError("Unsupported or disabled scenario")
    job = {"sportId": sport_id, "scenarioId": scenario_id, "scenarioVersion": scenario["activeVersion"], "team": team_id}
    release = load_job_release(s3, bucket, job)
    if not release["team"]["enabled"]:
        raise CatalogueError("Unsupported or disabled team")
    job["scenarioAssetPrefix"] = release["prefix"]
    return job, release


def ordered_scenes(config):
    scenes = config.get("scenes")
    if not isinstance(scenes, list) or not all(isinstance(scene, dict) for scene in scenes):
        raise CatalogueError("Invalid scenes")
    if tuple(scene.get("id") for scene in scenes) != SCENE_IDS:
        raise CatalogueError("Exactly three ordered scenes are required")
    return scenes


def load_scenario_release(s3, bucket, sport, scenario, version):
    """Resolve one immutable release independent of team or active catalogue."""
    prefix = release_prefix(sport, scenario, version)
    image = read_json(s3, bucket, prefix + "config.json")
    video = read_json(s3, bucket, prefix + "video/config.json")
    for config in (image, video):
        if (config.get("sportId"), config.get("scenarioId"), config.get("version")) != (sport, scenario, version):
            raise CatalogueError("Release identity mismatch")
        ordered_scenes(config)
    team_version = version_id(image.get("teamVersion"))
    team_config = read_json(s3, bucket, f"sports/{sport}/teams/{team_version}.json")
    if (team_config.get("sportId"), team_config.get("version")) != (sport, team_version):
        raise CatalogueError("Team configuration identity mismatch")
    teams = indexed(team_config.get("teams"), "teams")
    supported = image.get("supportedTeams")
    if not isinstance(supported, list) or not supported:
        raise CatalogueError("Missing supported teams")
    supported_ids = [identifier(value) for value in supported]
    if len(set(supported_ids)) != len(supported_ids) or not set(supported_ids) <= set(teams):
        raise CatalogueError("Invalid supported teams")
    for entry in teams.values():
        if not isinstance(entry.get("uniformDescription"), str) or not entry["uniformDescription"].strip():
            raise CatalogueError("Invalid uniform description")
    labels = image.get("sceneLabels")
    if not isinstance(labels, dict) or set(labels) != set(SCENE_IDS) or not all(isinstance(v, str) and v.strip() for v in labels.values()):
        raise CatalogueError("Invalid scene labels")
    for definition in video["scenes"]:
        duration = definition.get("durationSeconds")
        if type(duration) is not int or duration not in range(3, 16):
            raise CatalogueError("Invalid video duration")
        if definition.get("template") != definition["id"] + "-video.txt":
            raise CatalogueError("Invalid video template path")
    return {
        "prefix": prefix,
        "image": image,
        "video": video,
        "teams": {key: teams[key] for key in supported_ids},
        "sceneMetadata": [{"id": s["id"], "name": labels[s["id"]], "durationSeconds": s["durationSeconds"]} for s in video["scenes"]],
    }

def load_job_release(s3, bucket, job):
    """Existing jobs resolve their pinned version, never the active catalogue."""
    sport, scenario, version, team = (job.get(k) for k in ("sportId", "scenarioId", "scenarioVersion", "team"))
    prefix = release_prefix(sport, scenario, version)
    team = identifier(team)
    if "scenarioAssetPrefix" in job and job["scenarioAssetPrefix"] != prefix:
        raise CatalogueError("Scenario asset path mismatch")
    release = load_scenario_release(s3, bucket, sport, scenario, version)
    if team not in release["teams"]:
        raise CatalogueError("Unsupported team for scenario")
    return {**release, "team": release["teams"][team]}


def public_catalogue(s3, bucket):
    """Only public enabled selections, no prompts, asset keys or credentials."""
    sports, scenarios = [], []
    for sport in active_catalogue(s3, bucket)["sports"]:
        if not sport["enabled"]:
            continue
        available = []
        for scenario in sport["scenarios"]:
            if not scenario["enabled"]:
                continue
            release = load_scenario_release(s3, bucket, sport["id"], scenario["id"], scenario["activeVersion"])
            teams = [{"id": t["id"], "name": t["name"]} for t in release["teams"].values() if t["enabled"]]
            if not teams:
                continue
            available.append({
                "sportId": sport["id"], "id": scenario["id"], "name": scenario["name"],
                "version": scenario["activeVersion"], "sceneCount": len(SCENE_IDS),
                "sceneMetadata": release["sceneMetadata"], "teams": teams,
                "imageGenerationEnabled": all(s.get("enabled") is True for s in release["image"]["scenes"]),
                "parallelScenes": True,
            })
        if available:
            sports.append({"id": sport["id"], "name": sport["name"]})
            scenarios.extend(available)
    return {"sports": sports, "scenarios": scenarios}
