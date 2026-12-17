#!/usr/bin/env python3
"""Read-only API smoke test via the deployed API Gateway endpoint.

GET only. Never creates jobs, uploads images or calls paid generation.
"""
import argparse
import json
import os
import urllib.error
import urllib.request



def verify_payload(status, data):
    if status != 200:
        raise ValueError(f"Unexpected API status {status}")
    sports = data.get("sports")
    scenarios = data.get("scenarios")
    if not isinstance(sports, list) or not sports or not isinstance(scenarios, list) or not scenarios:
        raise ValueError("Expected a nonempty sport and scenario catalogue")
    sport_ids = {sport["id"] for sport in sports if isinstance(sport, dict) and sport.get("id") and sport.get("name")}
    if len(sport_ids) != len(sports):
        raise ValueError("Invalid sports")
    selections = {}
    for scenario in scenarios:
        if not isinstance(scenario, dict) or scenario.get("sportId") not in sport_ids or not scenario.get("id") or not scenario.get("name") or not scenario.get("version") or scenario.get("sceneCount") != 3:
            raise ValueError("Scenario metadata is invalid")
        scenes = scenario.get("sceneMetadata")
        if not isinstance(scenes, list) or len(scenes) != 3 or [s.get("id") for s in scenes] != ["scene1","scene2","scene3"]:
            raise ValueError("Invalid scene metadata")
        if any(not scene.get("name") or type(scene.get("durationSeconds")) is not int or not 3 <= scene["durationSeconds"] <= 15 for scene in scenes):
            raise ValueError("Invalid scene timing")
        teams = scenario.get("teams")
        if not isinstance(teams, list) or not teams or any(not isinstance(t, dict) or not t.get("id") or not t.get("name") for t in teams) or len({t["id"] for t in teams}) != len(teams):
            raise ValueError("Invalid scenario teams")
        key = scenario["sportId"] + "/" + scenario["id"]
        if key in selections:
            raise ValueError("Duplicate sport/scenario")
        selections[key] = len(teams)
    return selections


def main():
    import boto3
    p = argparse.ArgumentParser()
    p.add_argument("--stack", default="afl-app-dev-backend")
    args = p.parse_args()
    cf = boto3.client("cloudformation", region_name="ap-southeast-2")
    stack = cf.describe_stacks(StackName=args.stack)["Stacks"][0]
    outputs = {o["OutputKey"]: o["OutputValue"] for o in stack.get("Outputs", [])}
    endpoints = [v.rstrip("/") for k, v in outputs.items()
                 if "api" in k.lower() and v.startswith("https://")]
    if len(endpoints) != 1:
        raise SystemExit("FAIL: exactly one API Gateway HTTPS output is required")
    url = endpoints[0] + "/scenarios"
    key = os.environ.get("AFL_API_KEY", "")
    if not key:
        raise SystemExit("FAIL: AFL_API_KEY required; refusing unauthenticated API smoke test")
    request = urllib.request.Request(url, headers={"Accept": "application/json", "x-api-key": key}, method="GET")
    try:
        with urllib.request.urlopen(request, timeout=15) as response:
            status = response.status
            data = json.loads(response.read(65536))
    except (urllib.error.URLError, ValueError) as exc:
        raise SystemExit(f"FAIL: API smoke test failed: {type(exc).__name__}") from exc
    selections = verify_payload(status, data)
    print(f"PASS: deployed API /scenarios read-only smoke test; scenarios={selections}")


if __name__ == "__main__":
    main()
