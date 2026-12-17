"""Read-only comparison of exact CFN artifact ZIP entries and published assets.

Never invokes Lambda/Step Functions, reads customer media, writes AWS, or prints
object contents, environment variables, IAM policy documents or signed URLs.
The report distinguishes byte matches, mismatches and inaccessible checks.
"""
import base64
import hashlib
import io
import json
import os
from pathlib import Path
import re
import zipfile

ROOT = Path(__file__).resolve().parents[1]
REGION = "ap-southeast-2"
ACCOUNT = "134387458447"
ARTIFACT_BUCKET = "afl-video-bootstrap-artifactbucket-xiuriidgyft4"
STACKS = {
    "backend": "afl-app-dev-backend", "google": "afl-app-dev-google-video",
    "assembly": "afl-app-dev-assembly", "frontend": "afl-app-dev-frontend",
    "watchdog": "afl-app-dev-handoff-watchdog", "mock": "afl-app-dev-video",
}
FUNCTIONS = {
    "api": ("backend", "afl-app-dev-api", "ArtifactBucketName", "LambdaArtifactKey",
            {"handler.py": "src/api/handler.py", "video_prompts.py": "src/api/video_prompts.py"}),
    "image": ("backend", "afl-app-dev-image-worker", "ArtifactBucketName", "ImageWorkerArtifactKey",
              {"handler.py": "src/image_worker/handler.py", "google_direct.py": "src/image_worker/google_direct.py"}),
    "google": ("google", "afl-app-dev-google-omni-worker", "ArtifactBucketName", "GoogleWorkerArtifactKey",
               {"handler.py": "src/google_video_worker/handler.py", "video_prompts.py": "src/api/video_prompts.py"}),
    "assembly": ("assembly", "afl-app-dev-assembly", "ArtifactBucketName", "AssemblyWorkerArtifactKey",
                 {"handler.py": "src/assembly_worker/handler.py"}),
    "legacy": ("backend", "afl-app-dev-video-worker", "ArtifactBucketName", "VideoWorkerArtifactKey",
               {"handler.py": "src/video_worker/handler.py"}),
    "watchdog": ("watchdog", "afl-app-dev-handoff-watchdog", "ArtifactBucket", "ArtifactKey",
                 {"handler.py": "src/handoff_watchdog/handler.py"}),
    "mock": ("mock", "afl-app-dev-video-mock-worker", "ArtifactBucketName", "VideoMockWorkerArtifactKey",
             {"handler.py": "src/video_mock_worker/handler.py"}),
}
SCENARIO = "scenarios/afl-grand-final-winning-kick/v1"
API_ROLE = f"arn:aws:iam::{ACCOUNT}:role/afl-app-dev-api-role"
REDDRIVE_ACTIONS = ["states:DescribeStateMachineForExecution", "states:RedriveExecution"]
REDDRIVE_RESOURCE = (f"arn:aws:states:{REGION}:{ACCOUNT}:execution:afl-app-dev-google-omni:"
                     "real-00000000000000000000000000000000-scene1")


def sha(data):
    return hashlib.sha256(data).hexdigest()


def live_sha(data):
    return base64.b64encode(hashlib.sha256(data).digest()).decode("ascii")


def compare_bytes(expected, actual):
    return {"status": "MATCH" if expected == actual else "DIFFERENT",
            "source_sha256": sha(expected), "live_sha256": sha(actual)}


def compare_archive(data, mapping, root=ROOT):
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        entries = archive.infolist()
        names = [e.filename for e in entries]
        if (len(names) != len(set(names)) or len(names) > 30000
                or sum(e.file_size for e in entries) > 600_000_000):
            raise ValueError("Unexpected archive layout")
        results = {}
        for entry, source in mapping.items():
            if entry not in names:
                results[entry] = {"status": "MISSING"}
                continue
            if archive.getinfo(entry).file_size > 2_000_000:
                raise ValueError("Unexpected source entry size")
            results[entry] = compare_bytes((root / source).read_bytes(), archive.read(entry))
        extras = sorted(n for n in names if n not in mapping and "/" not in n and n.endswith(".py"))
        return {"source_entries": results, "other_top_level_python_entries": extras,
                "total_archive_entries": len(names),
                "status": "MATCH" if all(v["status"] == "MATCH" for v in results.values()) and not extras else "REVIEW"}



def compare_frontend_config(raw, expected):
    # The generated JS can have a quoted object key (JSON) or a JS identifier.
    # Match the exact API target without exposing the configuration contents.
    pattern = r"""(?:["']apiBaseUrl["']|\bapiBaseUrl)\s*[:=]\s*(["'])([^"']+)\1"""
    found = [value for _, value in re.findall(pattern, raw.decode("utf-8"))]
    return {"status": "MATCH" if found == [expected] else "DIFFERENT",
            "live_sha256": sha(raw), "api_target_count": len(found),
            "expected_target_present": expected in found}


def audit_runtime_permissions(iam):
    # A simulator result is advisory. If not permitted, collect narrower
    # identity-policy evidence, without claiming effective permissions.
    try:
        response = iam.simulate_principal_policy(PolicySourceArn=API_ROLE,
            ActionNames=REDDRIVE_ACTIONS, ResourceArns=[REDDRIVE_RESOURCE])
    except Exception as exc:
        if getattr(exc, "response", {}).get("Error", {}).get("Code") not in ("AccessDenied", "AccessDeniedException"):
            raise
    else:
        decisions = {item["EvalActionName"]: item["EvalDecision"] for item in response["EvaluationResults"]}
        return {"status": "MATCH" if decisions == dict.fromkeys(REDDRIVE_ACTIONS, "allowed") else "REVIEW",
                "decisions": decisions, "meaning": "advisory IAM simulator only"}
    role = API_ROLE.rsplit("/", 1)[1]
    try:
        inline = iam.list_role_policies(RoleName=role)
        attached = iam.list_attached_role_policies(RoleName=role)
        if inline.get("IsTruncated") or attached.get("IsTruncated"):
            raise ValueError("Policy inventory truncated")
        policies = [iam.get_role_policy(RoleName=role, PolicyName=name)["PolicyDocument"] for name in inline["PolicyNames"]]
        for link in attached["AttachedPolicies"]:
            arn = link["PolicyArn"]
            version = iam.get_policy(PolicyArn=arn)["Policy"]["DefaultVersionId"]
            policies.append(iam.get_policy_version(PolicyArn=arn, VersionId=version)["PolicyVersion"]["Document"])
        results = {}
        from fnmatch import fnmatchcase
        for action in REDDRIVE_ACTIONS:
            matches = []
            for doc in policies:
                statements = doc.get("Statement", [])
                for stmt in statements if isinstance(statements, list) else [statements]:
                    actions = stmt.get("Action", [])
                    resources = stmt.get("Resource", [])
                    if isinstance(actions, str): actions = [actions]
                    if isinstance(resources, str): resources = [resources]
                    if any(fnmatchcase(action.lower(), a.lower()) for a in actions) and any(fnmatchcase(REDDRIVE_RESOURCE, r) for r in resources):
                        matches.append({"effect": stmt.get("Effect"), "conditional": bool(stmt.get("Condition"))})
            results[action] = matches
        return {"status": "UNVERIFIED", "reason": "SimulationDenied", "identity_policy_matches": results,
                "meaning": "matching identity statements only; effective permission not established"}
    except Exception as exc:
        code = getattr(exc, "response", {}).get("Error", {}).get("Code", type(exc).__name__)
        safe = code if isinstance(code, str) and re.fullmatch(r"[A-Za-z0-9_]{1,80}", code) else "Unknown"
        return {"status": "UNVERIFIED", "reason": "SimulationDenied", "policy_inspection": safe}


def object_bytes(s3, bucket, key, limit):
    result = s3.get_object(Bucket=bucket, Key=key)
    body = result["Body"]
    try:
        if result.get("ContentLength", 0) > limit:
            raise ValueError("Object exceeds audit limit")
        data = body.read(limit + 1)
        if len(data) > limit:
            raise ValueError("Object exceeds audit limit")
        return data
    finally:
        body.close()


def audit(session, root=ROOT):
    cf, s3, lam, iam = [session.client(name) for name in ("cloudformation", "s3", "lambda", "iam")]
    report = {"commit": os.environ.get("GITHUB_SHA", "offline"), "functions": {},
              "frontend": {}, "scenario_assets": {}, "runtime_iam": {}, "stacks": {}}
    problems = []
    def inspect(label, fn):
        try:
            return fn()
        except Exception as exc:
            code = getattr(exc, "response", {}).get("Error", {}).get("Code", type(exc).__name__)
            code = code if isinstance(code, str) and re.fullmatch(r"[A-Za-z0-9_]{1,80}", code) else "Unknown"
            problems.append(label + ": " + code)
            return {"status": "UNVERIFIED", "reason": code}

    stacks = {}
    for label, name in STACKS.items():
        def get_stack():
            stack = cf.describe_stacks(StackName=name)["Stacks"][0]
            if stack["StackStatus"] not in ("CREATE_COMPLETE", "UPDATE_COMPLETE"):
                raise ValueError("Stack not steady")
            stacks[label] = stack
            return {"status": "MATCH", "stack_status": stack["StackStatus"]}
        report["stacks"][label] = inspect("stack " + label, get_stack)

    def params(label):
        return {p["ParameterKey"]: p["ParameterValue"] for p in stacks[label]["Parameters"]}
    def outputs(label):
        return {p["OutputKey"]: p["OutputValue"] for p in stacks[label]["Outputs"]}

    for label, (stack, function, bucket_name, key_name, mapping) in FUNCTIONS.items():
        def check():
            p = params(stack)
            if p[bucket_name] != ARTIFACT_BUCKET:
                raise ValueError("Unexpected artifact bucket")
            cfg = lam.get_function_configuration(FunctionName=function)
            if cfg["State"] != "Active" or cfg["LastUpdateStatus"] != "Successful":
                raise ValueError("Lambda not steady")
            raw = object_bytes(s3, ARTIFACT_BUCKET, p[key_name], 100_000_000)
            if live_sha(raw) != cfg["CodeSha256"]:
                return {"status": "REVIEW", "cloudformation_artifact": "DIFFERENT",
                        "live_code_sha256": cfg["CodeSha256"], "artifact_sha256": live_sha(raw)}
            checked = compare_archive(raw, mapping, root)
            return {**checked, "cloudformation_artifact": "MATCH", "live_code_sha256": cfg["CodeSha256"]}
        report["functions"][label] = inspect("function " + label, check)

    def frontend_bucket():
        bucket = outputs("frontend")["FrontendBucketName"]
        if bucket != f"afl-app-dev-frontend-{ACCOUNT}-{REGION}":
            raise ValueError("Unexpected frontend bucket")
        return bucket
    for name in ("index.html", "app.js", "styles.css"):
        report["frontend"][name] = inspect("frontend " + name, lambda:
            compare_bytes((root / "frontend" / name).read_bytes(),
                          object_bytes(s3, frontend_bucket(), name, 2_000_000)))
    def frontend_config():
        raw = object_bytes(s3, frontend_bucket(), "config.js", 100_000)
        expected = outputs("backend")["ApiBaseUrl"]
        return compare_frontend_config(raw, expected)
    report["frontend"]["config.js"] = inspect("frontend config.js", frontend_config)

    def assets():
        bucket = params("backend")["ScenarioAssetsBucket"]
        config = json.loads((root / SCENARIO / "config.json").read_text())
        teams = sorted(config["teamGuernseys"])
        if len(teams) != 18 or any(not re.fullmatch(r"[a-z0-9-]+", t) for t in teams):
            raise ValueError("Unexpected team list")
        paths = ["config.json", "video/config.json"] + [f"video/scene{i}-video.txt" for i in (1, 2, 3)]
        paths += [f"teams/{t}/scene{i}-start-masked.png" for t in teams for i in (1, 2, 3)]
        checks = {}
        for rel in paths:
            key = SCENARIO + "/" + rel
            checks[rel] = inspect("asset " + rel, lambda:
                compare_bytes((root / key).read_bytes(), object_bytes(s3, bucket, key, 15_000_000)))
        return checks
    report["scenario_assets"] = inspect("scenario asset inventory", assets)

    report["runtime_iam"] = inspect("runtime IAM simulation", lambda: audit_runtime_permissions(iam))
    report["inspection_errors"] = problems
    groups = (report["stacks"], report["functions"], report["frontend"], report["scenario_assets"])
    report["verdict"] = "PASS" if (not problems and all(
        isinstance(v, dict) and v.get("status") == "MATCH" for group in groups for v in group.values())
        and report["runtime_iam"].get("status") == "MATCH") else "REVIEW_REQUIRED"
    return report


def main():
    import boto3
    if os.environ.get("GITHUB_REF") != "refs/heads/main":
        raise SystemExit("Audit must use main")
    session = boto3.Session(region_name=REGION)
    identity = session.client("sts").get_caller_identity()
    if identity["Account"] != ACCOUNT or ":assumed-role/afl-video-github-deploy-role/" not in identity["Arn"]:
        raise SystemExit("Unexpected audit identity")
    report = audit(session)
    Path("release-consistency.json").write_text(json.dumps(report, indent=2) + "\n")
    for group in ("functions", "frontend", "scenario_assets"):
        values = report[group]
        if "status" in values:
            print(group, values["status"])
        else:
            counts = {}
            for entry in values.values():
                status = entry["status"]
                counts[status] = counts.get(status, 0) + 1
            print(group, counts)
    print("Runtime IAM", report["runtime_iam"]["status"])
    print("Verdict:", report["verdict"], "(read-only; no AWS changes)")
    if report["verdict"] != "PASS":
        raise SystemExit(1)


if __name__ == "__main__":
    main()
