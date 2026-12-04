"""Dispatch only explicitly requested, guarded modes of the unified release."""
import json
import os
import re
import subprocess
import sys

REPO = "rorygleeson/afl-video-platform"
REQUEST = "scripts/release_request.json"
DEPLOY = {"google_worker_preview": ("deploy_google_worker", "DEPLOY_GOOGLE_WORKER"),
          "recovery_preview": ("deploy_recovery", "DEPLOY_RECOVERY")}
PREVIEWS = set(DEPLOY) | {"reference_migration_preview"}


def sha_valid(value):
    return bool(re.fullmatch(r"[0-9a-f]{40}", value or "")) and value != "0" * 40


def preview_inputs(record, sha):
    if not sha_valid(sha):
        raise ValueError("Invalid release SHA")
    if type(record) is not dict or set(record) != {"mode", "auto_deploy", "request_id"}:
        raise ValueError("Invalid release request schema")
    mode, auto, request_id = (record[k] for k in ("mode", "auto_deploy", "request_id"))
    if not isinstance(mode, str) or mode not in PREVIEWS or type(auto) is not bool:
        raise ValueError("Unsupported release request")
    if not isinstance(request_id, str) or not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,63}", request_id):
        raise ValueError("Invalid request ID")
    if auto and mode not in DEPLOY:
        raise ValueError("Preview-only mode cannot deploy")
    return {"change_set_preview": mode, "auto_deploy": str(auto).lower(),
            "expected_release_sha": sha}


def deployment_inputs(mode, sha, run_id):
    if mode not in DEPLOY or not sha_valid(sha) or not re.fullmatch(r"[1-9][0-9]*", run_id):
        raise ValueError("Invalid reviewed-preview deployment request")
    target, confirmation = DEPLOY[mode]
    return {"change_set_preview": target, "deployment_confirmation": confirmation,
            "reviewed_preview_run_id": run_id, "expected_release_sha": sha,
            "auto_deploy": "false"}


def verify(expected, auto, sha, ref):
    if auto not in ("true", "false", ""):
        raise ValueError("Invalid automation flag")
    if expected or auto == "true":
        if not sha_valid(expected) or sha != expected or ref != "refs/heads/main":
            raise ValueError("Release commit or branch changed")


def main_head():
    return subprocess.check_output(["gh", "api", f"repos/{REPO}/git/ref/heads/main",
                                    "--jq", ".object.sha"], text=True).strip()


def dispatch(inputs):
    expected = inputs["expected_release_sha"]
    if main_head() != expected:
        raise ValueError("Main advanced; refusing to dispatch stale release")
    subprocess.run(["gh", "api", "--method", "POST",
                    f"repos/{REPO}/actions/workflows/release.yml/dispatches", "--input", "-"],
                   input=json.dumps({"ref": "main", "inputs": inputs}), text=True, check=True)
    print("QUEUED", inputs["change_set_preview"], expected, flush=True)


def main(stage):
    env = os.environ
    sha, ref = env["GITHUB_SHA"], env["GITHUB_REF"]
    if env.get("GITHUB_REPOSITORY") != REPO or ref != "refs/heads/main":
        raise ValueError("Unexpected repository or branch")
    expected, auto = env.get("EXPECTED_RELEASE_SHA", ""), env.get("AUTO_DEPLOY", "false")
    if stage == "verify":
        verify(expected, auto, sha, ref)
        if expected and main_head() != expected:
            raise ValueError("Main advanced before execution")
        return
    if env.get("GITHUB_RUN_ATTEMPT") != "1":
        raise ValueError("Automatic dispatch cannot be rerun")
    if stage == "request" and env.get("GITHUB_EVENT_NAME") == "push":
        before = env.get("BEFORE_SHA", "")
        if not sha_valid(before) or not sha_valid(sha):
            raise ValueError("Invalid push range")
        diff = subprocess.run(["git", "diff", "--quiet", before, sha, "--", REQUEST])
        if diff.returncode == 0:
            print("No new scoped release request")
            return
        if diff.returncode != 1:
            raise ValueError("Cannot verify changed release request")
        raw = subprocess.check_output(["git", "show", f"{sha}:{REQUEST}"], text=True)
        dispatch(preview_inputs(json.loads(raw), sha))
    elif stage == "followup" and env.get("GITHUB_EVENT_NAME") == "workflow_dispatch":
        verify(expected, auto, sha, ref)
        if auto != "true":
            raise ValueError("Automatic deployment not requested")
        dispatch(deployment_inputs(env["RELEASE_MODE"], sha, env["GITHUB_RUN_ID"]))
    else:
        raise ValueError("Unexpected dispatch stage or event")


if __name__ == "__main__":
    main(sys.argv[1])
