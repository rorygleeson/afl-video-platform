"""Offline cross-component pipeline regression; no AWS, Google or FFmpeg requests.

Real application modules run against a strict, narrow in-memory service
adapter. The harness drives the image/SFN callbacks in order, simulates
provider responses and the media binary, and verifies the resulting state.
It is not a substitute for a live provider or IAM integration test.
"""
import base64
import copy
import importlib.util
import io
import json
import os
from pathlib import Path
import re
import sys
from types import ModuleType, SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from src.api import video_prompts
from src.common.scenario_catalog import SCENE_IDS

ROOT = Path(__file__).resolve().parents[1]
ASSETS, UPLOADS = "fixture-assets", "fixture-uploads"
SELFIE = "uploads/" + "a" * 32 + ".png"


class ServiceError(Exception):
    def __init__(self, code):
        self.response = {"Error": {"Code": code}, "ResponseMetadata": {"HTTPStatusCode": 404}}


class AlreadyExists(Exception):
    pass


class MemoryS3:
    def __init__(self):
        self.files = {}
        self.reads = []
        self.downloads = []

    def put_object(self, Bucket, Key, Body, ContentType, **kwargs):
        self.files[Bucket, Key] = (bytes(Body), ContentType)

    def put_json(self, key, value):
        self.put_object(ASSETS, key, json.dumps(value).encode(), "application/json")

    def get_object(self, Bucket, Key):
        self.reads.append((Bucket, Key))
        if (Bucket, Key) not in self.files:
            raise ServiceError("NoSuchKey")
        raw, mime = self.files[Bucket, Key]
        return {"Body": io.BytesIO(raw), "ContentType": mime}

    def head_object(self, Bucket, Key):
        if (Bucket, Key) not in self.files:
            raise ServiceError("404")
        raw, mime = self.files[Bucket, Key]
        return {"ContentLength": len(raw), "ContentType": mime}

    def download_file(self, bucket, key, path):
        self.downloads.append(key)
        Path(path).write_bytes(self.get_object(bucket, key)["Body"].read())

    def upload_file(self, path, bucket, key, ExtraArgs):
        self.put_object(bucket, key, Path(path).read_bytes(), **ExtraArgs)

    def generate_presigned_url(self, operation, Params, ExpiresIn):
        assert operation == "get_object" and ExpiresIn == 300
        self.head_object(Params["Bucket"], Params["Key"])
        return "https://example.invalid/" + Params["Key"]


MISSING = object()


class MemoryJobs:
    """Only the DynamoDB expression subset used by this tested success path.

    Unrecognized expressions fail rather than silently bypassing a guard.
    """
    def __init__(self):
        self.items = {}

    def get_item(self, Key, ConsistentRead):
        assert ConsistentRead
        return {"Item": copy.deepcopy(self.items.get(Key["jobId"]))}

    def put_item(self, Item, ConditionExpression):
        assert ConditionExpression == "attribute_not_exists(jobId)"
        if Item["jobId"] in self.items:
            raise ServiceError("ConditionalCheckFailedException")
        self.items[Item["jobId"]] = copy.deepcopy(Item)

    def update_item(self, Key, UpdateExpression, ConditionExpression=None,
                    ExpressionAttributeNames=None, ExpressionAttributeValues=None):
        item = self.items[Key["jobId"]]
        names = ExpressionAttributeNames or {}
        values = ExpressionAttributeValues or {}

        def path(expr):
            return [names.get(p, p) for p in expr.strip().split(".")]

        def get(expr):
            value = item
            for part in path(expr):
                if not isinstance(value, dict) or part not in value:
                    return MISSING
                value = value[part]
            return value

        def condition(expr):
            expr = expr.strip()
            # Split only at top-level boolean operators (not within functions).
            for op in (" OR ", " AND "):
                depth = 0
                for i, char in enumerate(expr):
                    if char == "(":
                        depth += 1
                    elif char == ")":
                        depth -= 1
                    if depth == 0 and expr.startswith(op, i):
                        left, right = condition(expr[:i]), condition(expr[i+len(op):])
                        return (left or right) if op == " OR " else (left and right)
            if expr.startswith("(") and expr.endswith(")"):
                return condition(expr[1:-1])
            match = re.fullmatch(r"attribute_(not_exists|exists)\(([^()]+)\)", expr)
            if match:
                exists = get(match[2]) is not MISSING
                return exists if match[1] == "exists" else not exists
            match = re.fullmatch(r"([^ ]+) (=|<>) (:\w+)", expr)
            if match:
                actual = get(match[1])
                return actual is not MISSING and ((actual == values[match[3]]) == (match[2] == "="))
            raise AssertionError("Unexpected condition: " + expr)

        if ConditionExpression and not condition(ConditionExpression):
            raise ServiceError("ConditionalCheckFailedException")
        assert UpdateExpression.startswith("SET "), UpdateExpression
        for assignment in re.split(r", (?![^()]*\))", UpdateExpression[4:]):
            lhs, rhs = assignment.split(" = ", 1)
            match = re.fullmatch(r"if_not_exists\(([^,]+), (:\w+)\)", rhs)
            if match:
                if get(match[1]) is not MISSING:
                    continue
                rhs = match[2]
            assert rhs in values, assignment
            parts = path(lhs)
            target = item
            for part in parts[:-1]:
                target = target[part]
            target[parts[-1]] = copy.deepcopy(values[rhs])


class MemoryStates:
    exceptions = SimpleNamespace(ExecutionAlreadyExists=AlreadyExists)

    def __init__(self):
        self.executions = {}
        self.starts = []

    def start_execution(self, stateMachineArn, name, input):
        arn = stateMachineArn.replace(":stateMachine:", ":execution:") + ":" + name
        if arn in self.executions:
            raise AlreadyExists()
        self.executions[arn] = {"status": "RUNNING", "input": json.loads(input)}
        self.starts.append((stateMachineArn, name))
        return {"executionArn": arn}

    def describe_execution(self, executionArn):
        if executionArn not in self.executions:
            raise ServiceError("ExecutionDoesNotExist")
        return self.executions[executionArn]

    def succeeded(self, machine, name):
        arn = machine.replace(":stateMachine:", ":execution:") + ":" + name
        self.executions[arn]["status"] = "SUCCEEDED"
        return {"source": "aws.states", "detail-type": "Step Functions Execution Status Change",
                "detail": {"status": "SUCCEEDED", "stateMachineArn": machine, "executionArn": arn}}


def load_module(path, name):
    spec = importlib.util.spec_from_file_location(name, ROOT / path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def fixture_png(marker):
    # The image/provider contracts inspect PNG signature, IHDR and size.
    # Payload bytes are deliberately synthetic, not customer photos.
    return (b"\x89PNG\r\n\x1a\n" + (13).to_bytes(4, "big") + b"IHDR"
            + (720).to_bytes(4, "big") + (1280).to_bytes(4, "big")
            + marker.encode()).ljust(100_001, b"x")


def fixture_mp4(marker):
    # Mock output matches the worker's bounded MP4 signature contract.
    return (b"\x00\x00\x00\x18ftyp" + marker.encode()).ljust(180, b"x")


class MultiSportPipelineTests(unittest.TestCase):
    def setUp(self):
        self.s3, self.jobs, self.states = MemoryS3(), MemoryJobs(), MemoryStates()
        self.prefix = "arn:aws:states:ap-southeast-2:000000000000:stateMachine:"
        env = {"AWS_REGION": "ap-southeast-2", "UPLOAD_BUCKET": UPLOADS,
               "ASSET_BUCKET": ASSETS, "SCENARIO_ASSET_BUCKET": ASSETS,
               "JOBS_TABLE": "fixture-jobs", "ADMISSION_TABLE": "fixture-slots",
               "VIDEO_ADMISSION_TABLE": "", "FRONTEND_ORIGIN": "https://example.invalid",
               "IMAGE_STATE_MACHINE_ARN": self.prefix + "images",
               "GOOGLE_STATE_MACHINE_ARN": self.prefix + "videos",
               "ASSEMBLY_STATE_MACHINE_ARN": self.prefix + "assembly",
               "REAL_VIDEO_MODE": "ENABLED", "GOOGLE_VIDEO_MODEL": "gemini-omni-1.2-flash",
               "PAID_GENERATION_ENABLED": "true", "GOOGLE_VIDEO_OUTPUT_GCS_PREFIX": "",
               "GOOGLE_PROJECT_ID": "fixture", "GOOGLE_PROJECT_NUMBER": "0",
               "GOOGLE_WIF_POOL_ID": "fixture", "GOOGLE_WIF_PROVIDER_ID": "fixture",
               "GOOGLE_SERVICE_ACCOUNT": "fixture@example.invalid"}
        self.environment = patch.dict(os.environ, env)
        self.environment.start()
        self.addCleanup(self.environment.stop)
        # Replace SDKs during module loading. Any unexpected client request
        # fails; none can obtain credentials or contact an external endpoint.
        fake = {name: ModuleType(name) for name in (
            "boto3", "boto3.dynamodb", "boto3.dynamodb.conditions", "botocore",
            "botocore.config", "botocore.exceptions", "google", "google.auth",
            "google.auth.transport", "google.auth.transport.requests")}
        fake["boto3"].client = lambda service, **kw: {
            "s3": self.s3, "stepfunctions": self.states, "lambda": Mock()}[service]
        fake["boto3"].resource = lambda service: SimpleNamespace(Table=lambda name: self.jobs)
        fake["boto3.dynamodb.conditions"].Attr = Mock()
        fake["botocore.config"].Config = Mock()
        fake["botocore.exceptions"].ClientError = ServiceError
        fake["google.auth"].load_credentials_from_dict = Mock(side_effect=AssertionError("No authentication"))
        fake["google.auth.transport.requests"].Request = Mock(side_effect=AssertionError("No authentication"))
        fake["video_prompts"] = video_prompts
        with patch.dict(sys.modules, fake):
            self.api = load_module("src/api/handler.py", "fixture_api")
            self.image = load_module("src/image_worker/handler.py", "fixture_image")
            self.direct = load_module("src/image_worker/google_direct.py", "fixture_direct")
            self.video = load_module("src/google_video_worker/handler.py", "fixture_video")
            self.assembly = load_module("src/assembly_worker/handler.py", "fixture_assembly")
        # A mistaken unmocked network request fails even if a dependency changes.
        network = patch("socket.socket.connect", side_effect=AssertionError("Network forbidden in regression"))
        network.start()
        self.addCleanup(network.stop)
        self.s3.put_object(UPLOADS, SELFIE, fixture_png("selfie"), "image/png")
        self.catalog = json.loads((ROOT / "catalog.json").read_text())
        self.afl_teams = json.loads((ROOT / "sports/afl/teams/v1.json").read_text())
        self.s3.put_json("sports/afl/teams/v1.json", self.afl_teams)
        base = ROOT / "sports/afl/scenarios/grand-final-winning-kick/v1"
        for suffix in ("config.json", "video/config.json"):
            self.s3.put_json("sports/afl/scenarios/grand-final-winning-kick/v1/" + suffix,
                             json.loads((base / suffix).read_text()))
        self.catalog["sports"][0]["scenarios"].append(
            {"id": "spectacular-mark", "name": "Spectacular Mark", "activeVersion": "v1", "enabled": True})
        self.catalog["sports"].append({"id": "cricket", "name": "Cricket", "enabled": True,
                                       "scenarios": [{"id": "winning-six", "name": "Winning Six",
                                                      "activeVersion": "v1", "enabled": True}]})
        self.s3.put_json("sports/cricket/teams/v1.json", {
            "schemaVersion": 1, "sportId": "cricket", "version": "v1",
            "teams": [{"id": "fixture-xi", "name": "Fixture XI", "uniformDescription": "purple and silver", "enabled": True}]})
        self.s3.put_json("catalog.json", self.catalog)

    def release(self, sport, scenario, team, version, durations, labels):
        prefix = f"sports/{sport}/scenarios/{scenario}/{version}/"
        marker = f"{sport}-{scenario}-{version}"
        identity = {"schemaVersion": 1, "sportId": sport, "scenarioId": scenario, "version": version}
        self.s3.put_json(prefix + "config.json", {**identity, "teamVersion": "v1", "supportedTeams": [team],
            "sceneLabels": dict(zip(SCENE_IDS, labels)), "identityOnlyPrompt": marker + " preserve entire master image and replace only selfie identity. " * 3,
            "scenes": [{"id": scene, "operation": "image_edit", "model": "gemini-3-pro-image", "enabled": True,
                        "identityOnlyInstructions": f"{marker} {scene} " + "Do not alter any other subject or background. " * 3} for scene in SCENE_IDS]})
        self.s3.put_json(prefix + "video/config.json", {**identity, "model": "gemini-omni-1.2-flash",
            "videoGenerationEnabled": True, "requireExplicitPaidAction": True, "maxPaidScenesPerRequest": 1,
            "scenes": [{"id": scene, "template": scene + "-video.txt", "durationSeconds": duration,
                        "commentaryTemplate": f"{marker} {scene}: $fullName for $teamName!"}
                       for scene, duration in zip(SCENE_IDS, durations)]})
        for scene in SCENE_IDS:
            self.s3.put_object(ASSETS, prefix + f"teams/{team}/{scene}-start-masked.png",
                               fixture_png(marker + scene), "image/png")
            self.s3.put_object(ASSETS, prefix + f"video/{scene}-video.txt",
                               f"{marker} {scene} 9:16 $uniformDescription. $commentary".encode(), "text/plain")
        return prefix, marker

    def job(self, sport, scenario, team, token):
        event = {"body": json.dumps({"sportId": sport, "scenarioId": scenario, "team": team,
                                     "firstName": "Test", "lastName": "Player", "uploadKey": SELFIE,
                                     "confirmPaidSequence": True}),
                 "headers": {"Idempotency-Key": token}}
        response = self.api.create_job(event)
        return response, event

    def exercise(self, sport, scenario, team, durations, labels, uniform, team_name):
        prefix, marker = self.release(sport, scenario, team, "v1", durations, labels)
        self.release(sport, scenario, team, "v2", [3, 3, 3], ["Replacement"] * 3)
        # Add other scenario fixture so catalogue can enumerate both sports.
        other = ("cricket", "winning-six", "fixture-xi") if sport == "afl" else ("afl", "spectacular-mark", "carlton")
        self.release(*other, "v1", [4, 4, 4], ["Other"] * 3)
        catalogue = self.api.public_catalogue(self.s3, ASSETS)
        self.assertEqual({(s["sportId"], s["id"]) for s in catalogue["scenarios"]},
                         {("afl", "grand-final-winning-kick"), ("afl", "spectacular-mark"), ("cricket", "winning-six")})
        selected = next(s for s in catalogue["scenarios"] if (s["sportId"], s["id"]) == (sport, scenario))
        self.assertEqual(selected["teams"], [{"id": team, "name": team_name}])
        response, event = self.job(sport, scenario, team, "pipeline-fixture-request")
        self.assertEqual(response["statusCode"], 201)
        public = json.loads(response["body"])["job"]
        job_id = public["jobId"]
        self.assertEqual((public["sportId"], public["scenarioId"], public["scenarioVersion"]), (sport, scenario, "v1"))
        self.assertEqual([s["name"] for s in public["sceneMetadata"]], labels)
        self.assertEqual([s["durationSeconds"] for s in public["sceneMetadata"]], durations)
        self.assertEqual(self.jobs.items[job_id]["scenarioAssetPrefix"], prefix)
        self.assertEqual(self.api.start_images(job_id)["statusCode"], 202)
        self.assertEqual(self.image.prepare(job_id)["scenes"], list(SCENE_IDS))
        self.assertEqual(self.jobs.items[job_id]["teamMasterKeys"],
                         {s: prefix + f"teams/{team}/{s}-start-masked.png" for s in SCENE_IDS})

        output = fixture_png("generated")
        reply = {"candidates": [{"content": {"parts": [{"inlineData": {
            "mimeType": "image/png", "data": base64.b64encode(output).decode()}}]}}]}
        with patch.object(self.direct, "access_token", return_value="simulated"), \
             patch.object(self.direct, "post_json", side_effect=[self.direct.GoogleHTTPError(429), reply, reply, reply]) as post:
            self.assertEqual(self.direct.generate(self.image, job_id, "scene1")["status"], "RETRY_WAIT")
            for entry in self.catalog["sports"]:
                for row in entry["scenarios"]:
                    if (entry["id"], row["id"]) == (sport, scenario):
                        row["activeVersion"] = "v2"
            self.s3.put_json("catalog.json", self.catalog)
            # Idempotent old request stays on v1; a new job now selects v2.
            duplicate = self.api.create_job(event)
            self.assertEqual(duplicate["statusCode"], 200)
            self.assertEqual(json.loads(duplicate["body"])["job"]["scenarioVersion"], "v1")
            fresh, _ = self.job(sport, scenario, team, "pipeline-new-version-request")
            self.assertEqual(json.loads(fresh["body"])["job"]["scenarioVersion"], "v2")
            self.s3.reads.clear()
            for scene in SCENE_IDS:
                self.assertEqual(self.direct.generate(self.image, job_id, scene)["status"], "COMPLETED")
            self.assertEqual(post.call_count, 4)
            for call, scene in zip(post.call_args_list, ("scene1", *SCENE_IDS)):
                parts = call.args[1]["contents"][0]["parts"]
                self.assertIn(marker + " " + scene, parts[0]["text"])
                self.assertEqual(base64.b64decode(parts[1]["inlineData"]["data"]), fixture_png(marker + scene))
                self.assertEqual(base64.b64decode(parts[2]["inlineData"]["data"]), fixture_png("selfie"))
            self.assertNotIn((ASSETS, "catalog.json"), self.s3.reads)
        self.assertEqual(self.image.finalize(job_id)["status"], "COMPLETED")

        event = self.states.succeeded(self.api.IMAGE_STATE_MACHINE_ARN, job_id)
        self.assertEqual(self.api.image_sequence_event(event)["status"], "SEQUENCE_APPROVED")
        self.assertEqual(self.api.image_sequence_event(event)["status"], "ALREADY_APPROVED")
        # Exercise real preflight, claim, submit and poll; only provider HTTP is simulated.
        posts = []
        def google(method, url, payload=None, **kwargs):
            if method == "POST":
                posts.append(payload)
                return {"id": "interaction-" + str(len(posts))}
            self.assertEqual(method, "GET")
            scene = SCENE_IDS[int(url.rsplit("-", 1)[1]) - 1]
            return {"status": "completed", "steps": [{"type": "model_output", "content": [{
                "type": "video", "mime_type": "video/mp4", "data": base64.b64encode(fixture_mp4(scene)).decode()}]}]}
        with patch.object(self.video, "google_json", side_effect=google):
            for scene, duration in zip(SCENE_IDS, durations):
                request = f"real-{job_id}-{scene}"
                self.assertEqual(self.video.scene_preflight(job_id, scene)["durationSeconds"], duration)
                self.assertEqual(self.video.claim(job_id, scene, request)["status"], "PREPARED")
                self.assertEqual(self.video.submit(job_id, scene, request)["status"], "PROCESSING")
                with self.assertRaises(self.video.ContractError):
                    self.video.submit(job_id, scene, request)
                self.assertEqual(self.video.poll(job_id, scene, request)["status"], "COMPLETED")
                self.assertEqual(self.video.finalize(job_id, scene, request)["status"], "RELEASED")
                event = self.states.succeeded(self.api.GOOGLE_STATE_MACHINE_ARN, request)
                outcome = self.api.video_sequence_event(event)
                self.assertEqual(outcome["status"], "ASSEMBLY_REQUESTED" if scene == "scene3" else "NEXT_SCENE_REQUESTED")
                duplicate = self.api.video_sequence_event(event)
                self.assertIn(duplicate["status"], ("ALREADY_STARTED", "ASSEMBLY_ALREADY_REQUESTED"))
        self.assertEqual(len(posts), 3)
        for payload, duration, scene in zip(posts, durations, SCENE_IDS):
            self.assertEqual(payload["response_format"][0]["duration"], f"{duration}s")
            self.assertEqual(payload["input"][0]["text"],
                             f"{marker} {scene} 9:16 {uniform}. {marker} {scene}: Test Player for {team_name}!")
            self.assertEqual(base64.b64decode(payload["input"][1]["data"]), output)
        self.assertEqual(self.jobs.items[job_id]["assembly"]["status"], "QUEUED")
        self.assertEqual([name for _, name in self.states.starts],
                         [job_id, *[f"real-{job_id}-{s}" for s in SCENE_IDS], f"final-{job_id}"])
        self.assertNotIn((ASSETS, "catalog.json"), self.s3.reads)

        # FFmpeg itself is simulated; actual worker downloads, builds ordered
        # concat manifest, uploads final output and persists completion.
        def media(*args, **kwargs):
            if args[0] == self.assembly.FFPROBE:
                return json.dumps({"streams": [{"codec_type": "video", "width": 720, "height": 1280},
                                               {"codec_type": "audio"}], "format": {"duration": "5"}})
            dest = Path(args[-1])
            source = Path(args[args.index("-i") + 1])
            if dest.name == "final.mp4":
                names = source.read_text().splitlines()
                self.assertEqual(names, [f"file 'normalized-{i}.mp4'" for i in range(3)])
                dest.write_bytes(b"".join((dest.parent / f"normalized-{i}.mp4").read_bytes() for i in range(3)))
            else:
                dest.write_bytes(source.read_bytes())
            return ""
        with patch.object(self.assembly, "run", side_effect=media):
            self.assertEqual(self.assembly.assemble(job_id)["status"], "COMPLETED")
        self.assertEqual(self.s3.downloads, [f"videos/{job_id}/{s}.mp4" for s in SCENE_IDS])
        key = f"videos/{job_id}/final.mp4"
        self.assertEqual(self.s3.files[UPLOADS, key][0], b"".join(fixture_mp4(s) for s in SCENE_IDS))
        final = self.api.assembly_public(self.jobs.items[job_id])
        self.assertEqual(final["status"], "COMPLETED")
        self.assertTrue(final["downloadUrl"].endswith(key))
        self.assertEqual(self.jobs.items[job_id]["scenarioVersion"], "v1")

    def test_missing_cricket_master_fails_before_generation(self):
        prefix, _ = self.release("cricket", "winning-six", "fixture-xi", "v1",
                                 [5, 7, 10], ["Delivery", "Strike", "Victory"])
        del self.s3.files[ASSETS, prefix + "teams/fixture-xi/scene3-start-masked.png"]
        response, _ = self.job("cricket", "winning-six", "fixture-xi", "pipeline-missing-master")
        self.assertEqual(response["statusCode"], 201)
        job_id = json.loads(response["body"])["job"]["jobId"]
        with patch.object(self.direct, "post_json") as post:
            with self.assertRaisesRegex(RuntimeError, "incomplete"):
                self.image.prepare(job_id)
            post.assert_not_called()
        self.assertEqual(self.jobs.items[job_id]["status"], "AWAITING_IMAGE_PIPELINE")
        self.assertNotIn("teamMasterKeys", self.jobs.items[job_id])

    def test_second_afl_scenario(self):
        self.exercise("afl", "spectacular-mark", "carlton", [3, 6, 9],
                      ["Approach", "Leap", "Land"], "deep navy blue, solid colour, no chest monogram", "Carlton Blues")

    def test_second_sport(self):
        self.exercise("cricket", "winning-six", "fixture-xi", [5, 7, 10],
                      ["Delivery", "Strike", "Victory"], "purple and silver", "Fixture XI")


if __name__ == "__main__":
    unittest.main()
