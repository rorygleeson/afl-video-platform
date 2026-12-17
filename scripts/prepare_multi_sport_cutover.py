#!/usr/bin/env python3
"""Read-only cutover preflight and immutable asset staging. No stack execution."""
import json, os, sys
from pathlib import Path
from preview_multi_sport_migration import BUCKET, REGION, FUNCTIONS, code_sha, sha, repack, require, run

CANDIDATE="e87b986f478e3f39013768daca4b4aa1b93e557b"
PREFIX="sports/afl/scenarios/grand-final-winning-kick/v1/"
OLD="scenarios/afl-grand-final-winning-kick/v1/"
def read(s3,key,optional=False):
    try: result=s3.get_object(Bucket=BUCKET,Key=key)
    except Exception as exc:
        if optional and getattr(exc,"response",{}).get("Error",{}).get("Code") in ("NoSuchKey","NotFound","404"): return None
        raise
    body=result["Body"]
    try: return body.read()
    finally: body.close()

def manifest_assets(candidate, manifest):
    files=manifest["files"]
    assets={e["key"]:(candidate/e["key"]).read_bytes() for e in files}
    require(len(assets)==len(files)==61,"Expected 54 images, 5 scenario files, team metadata and catalogue")
    for entry in files: require(sha(assets[entry["key"]])==entry["sha256"],"Manifest SHA mismatch")
    catalogue=json.loads(assets["catalog.json"])
    sports=catalogue["sports"]
    require(len(sports)==1 and sports[0]["id"]=="afl" and sports[0]["enabled"] is True,"Wrong sport scope")
    scenarios=sports[0]["scenarios"]
    require(len(scenarios)==1 and scenarios[0]["id"]=="grand-final-winning-kick" and scenarios[0]["activeVersion"]=="v1" and scenarios[0]["enabled"] is True,"Wrong scenario scope")
    require(all(key in ("catalog.json","sports/afl/teams/v1.json") or key.startswith(PREFIX) for key in assets),"Unexpected content path")
    require(sum(key.endswith("-start-masked.png") for key in assets)==54,"Unexpected master count")
    return assets

def check_assets(s3,assets):
    new=0
    for key,data in assets.items():
        if key.endswith("-start-masked.png"):
            require(read(s3,OLD+key[len(PREFIX):])==data,"Original master differs: "+key)
        prior=read(s3,key,optional=True)
        require(prior is None or prior==data,"Existing immutable content conflicts: "+key)
        if prior is None: new+=1
    return new

def check_quiescence(states):
    names=("assembly","google-omni","handoff-watchdog","scene1-pilot","video")
    results={}
    for name in names:
        arn=f"arn:aws:states:{REGION}:134387458447:stateMachine:afl-app-dev-{name}"
        try:
            found=states.list_executions(stateMachineArn=arn,statusFilter="RUNNING",maxResults=1)
            results[name]="RUNNING" if found.get("executions") else "IDLE"
        except Exception as exc:
            if getattr(exc,"response",{}).get("Error",{}).get("Code") in ("AccessDenied","AccessDeniedException"):
                results[name]="UNVERIFIED_READ_DENIED"
            else: raise
    return results

def main():
    import boto3
    candidate=Path(sys.argv[1])
    manifest=json.loads(Path(sys.argv[2]).read_text())
    out=Path(sys.argv[3]);out.mkdir(parents=True,exist_ok=True)
    reviewed=json.loads(Path("scripts/migration-reviewed-release.json").read_text())
    pins=json.loads(Path("scripts/migration-preview-pins.json").read_text())
    require(reviewed["candidate"]==CANDIDATE and reviewed["verdict"]=="PREVIEW_PASSED_NOT_AUTHORIZED_TO_DEPLOY","Preview evidence not reviewed")
    report=run(candidate,out/"baseline",pins,os.environ["GITHUB_RUN_ID"],False)
    require(report["packages"]==reviewed["packages"],"Package plan differs from reviewed preview")
    require(report["stacks"]==reviewed["stacks"],"Stack plan differs from reviewed preview")
    s3=boto3.client("s3",region_name=REGION)
    assets=manifest_assets(candidate,manifest)
    result={"candidate":CANDIDATE,"asset_count":len(assets),"new_assets":check_assets(s3,assets),
            "quiescence":check_quiescence(boto3.client("stepfunctions",region_name=REGION)),
            "deploy_permitted":False,"aws_writes":False}
    (out/"cutover-preflight.json").write_text(json.dumps(result,indent=2)+"\n")
    print(json.dumps(result,indent=2))
    if any(v!="IDLE" for v in result["quiescence"].values()):
        print("Deployment requires fresh authorized quiescence confirmation; do not execute.")
    else: print("Read-only preflight passed; no deployment.")
if __name__=="__main__": main()
