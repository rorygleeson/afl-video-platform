#!/usr/bin/env python3
"""Pinned, preview-only migration. No artifact uploads, stack execution or model calls."""
import base64
import copy
import hashlib
import io
import json
import os
from pathlib import Path
import sys
import time
import zipfile

REGION = "ap-southeast-2"
BUCKET = "afl-video-bootstrap-artifactbucket-xiuriidgyft4"
STACKS = {"backend": "afl-app-dev-backend", "google": "afl-app-dev-google-video"}
TEMPLATES = {"backend": "backend.yaml", "google": "google-video.yaml"}
SHARED = {p:p for p in ("src/__init__.py", "src/common/__init__.py", "src/common/scenario_catalog.py")}
FUNCTIONS = {
    "api": ("backend", "afl-app-dev-api", "LambdaArtifactKey", {"handler.py":"src/api/handler.py","video_prompts.py":"src/api/video_prompts.py"}),
    "image": ("backend", "afl-app-dev-image-worker", "ImageWorkerArtifactKey", {"handler.py":"src/image_worker/handler.py","google_direct.py":"src/image_worker/google_direct.py"}),
    "google": ("google", "afl-app-dev-google-omni-worker", "GoogleWorkerArtifactKey", {"video_prompts.py":"src/api/video_prompts.py"}),
}
PROPERTIES = {
    "backend": {"ApiRole":{"Policies"}, "ImageWorkerRole":{"Policies"}, "ApiLambda":{"Code"}, "ImageWorkerLambda":{"Code","Environment"}, "ProxyAny":{"Integration"}},
    "google": {"GoogleWorkerRole":{"Policies"}, "GoogleWorkerLambda":{"Code"}},
}
def sha(data): return hashlib.sha256(data).hexdigest()
def code_sha(data): return base64.b64encode(hashlib.sha256(data).digest()).decode()
def digest_parameters(params): return sha(json.dumps(params,sort_keys=True,separators=(",",":")).encode())
def require(condition, reason):
    if not condition: raise ValueError(reason)
def repack(raw, expected, source, updates, unchanged=None):
    require(code_sha(raw)==expected,"Artifact does not match live CodeSha256")
    additions={p:(source/f).read_bytes() for p,f in SHARED.items()}
    changed={p:(source/f).read_bytes() for p,f in updates.items()}
    for name, content in {**additions, **changed}.items(): compile(content,name,"exec")
    out=io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(raw)) as old:
        names=old.namelist()
        require(len(names)==len(set(names)) and old.testzip() is None,"Invalid original ZIP")
        require(set(changed)<=set(names) and not set(additions)&set(names),"Unexpected old package layout")
        if unchanged:
            require(old.read("handler.py")==unchanged,"Google provider handler changed")
        with zipfile.ZipFile(out,"w") as new:
            new.comment=old.comment
            for item in old.infolist():
                new.writestr(copy.copy(item),changed.get(item.filename,old.read(item.filename)))
            for name, content in sorted(additions.items()):
                info=zipfile.ZipInfo(name,(1980,1,1,0,0,0))
                info.compress_type=zipfile.ZIP_DEFLATED
                info.external_attr=0o644<<16
                new.writestr(info,content)
        value=out.getvalue()
        with zipfile.ZipFile(io.BytesIO(value)) as new:
            require(new.testzip() is None and set(new.namelist())==set(names)|set(additions),"Repacked ZIP invalid")
            for name in names:
                require(new.read(name)==changed.get(name,old.read(name)),"Unexpected entry change")
            for name, content in additions.items():
                require(new.read(name)==content,"Shared module mismatch")
    return value

def rollback_backend(old, candidate):
    # Copy the separately named, console-verified inline policy into rollback.
    marker=b"        - PolicyName: GoogleVideoRecovery\n"
    end=b"  ApiLambda:\n"
    require(old.count(end)==1 and marker not in old and candidate.count(marker)==1,"Unexpected policy layout")
    policy=marker+candidate.split(marker,1)[1].split(end,1)[0]
    require(policy.count(b"states:DescribeStateMachineForExecution")==1 and policy.count(b"states:RedriveExecution")==1 and b"execution:afl-app-dev-google-omni:real-*" in policy,"Unexpected recovery policy")
    return old.replace(end,policy+end)

ROLE_REFS = {
    "ApiLambda": ("ApiRole.Arn", "afl-app-dev-api", "afl-app-dev-api-role"),
    "ImageWorkerLambda": ("ImageWorkerRole.Arn", "afl-app-dev-image-worker", "afl-app-dev-image-worker-role"),
    "GoogleWorkerLambda": ("GoogleWorkerRole.Arn", "afl-app-dev-google-omni-worker", "afl-app-dev-google-omni-role"),
}

def role_dependency(logical, detail, verified_roles):
    t=detail.get("Target",{})
    return (logical in verified_roles and logical in ROLE_REFS
            and t.get("Attribute")=="Properties" and t.get("Name")=="Role"
            and t.get("RequiresRecreation")=="Never"
            and detail.get("Evaluation")=="Dynamic" and detail.get("ChangeSource")=="ResourceAttribute"
            and detail.get("CausingEntity")==ROLE_REFS[logical][0])

def verify_dependencies(cf, lam, events, label, changes):
    from preview_release_change_set import verify_reconcile_permission
    from validate_change_set import expected_reconcile_permission, google_preflight_permission_only
    verified={"roles":[], "permissions":[]}
    for logical,(_,function,role) in ROLE_REFS.items():
        if logical not in PROPERTIES[label]: continue
        cfg=lam.get_function_configuration(FunctionName=function)
        if cfg.get("Role")==f"arn:aws:iam::134387458447:role/{role}":
            verified["roles"].append(logical)
    for item in changes:
        r=item.get("ResourceChange",{})
        logical=r.get("LogicalResourceId")
        if label=="backend" and expected_reconcile_permission(r,True):
            if verify_reconcile_permission(cf,lam,events,STACKS[label],changes):
                # Confirm the CFN physical permission ID also names the live policy statement.
                doc=json.loads(lam.get_policy(FunctionName="afl-app-dev-image-worker")["Policy"])
                if any(x.get("Sid")==r.get("PhysicalResourceId") and x.get("Action")=="lambda:InvokeFunction"
                       and x.get("Principal",{}).get("Service")=="events.amazonaws.com"
                       and x.get("Condition",{}).get("ArnLike",{}).get("AWS:SourceArn")=="arn:aws:events:ap-southeast-2:134387458447:rule/afl-app-dev-reconcile-images" for x in doc["Statement"]):
                    verified["permissions"].append(logical)
        if label=="google" and google_preflight_permission_only(r):
            resource=cf.describe_stack_resource(StackName=STACKS[label],LogicalResourceId=logical)["StackResourceDetail"]
            doc=json.loads(lam.get_policy(FunctionName="afl-app-dev-google-omni-worker")["Policy"])
            if resource.get("PhysicalResourceId")==r.get("PhysicalResourceId") and any(
                x.get("Sid")==r.get("PhysicalResourceId") and x.get("Effect")=="Allow"
                and x.get("Action")=="lambda:InvokeFunction"
                and x.get("Resource")=="arn:aws:lambda:ap-southeast-2:134387458447:function:afl-app-dev-google-omni-worker"
                and x.get("Principal",{}).get("AWS")=="arn:aws:iam::134387458447:role/afl-video-github-deploy-role"
                and not x.get("Condition") for x in doc["Statement"]):
                verified["permissions"].append(logical)
    return verified

def assess(label, result, verified=None):
    # Exact, live-verified dependency exceptions only. Other conditional replacements block.
    from validate_change_set import dependency_only, google_dependency_only, expected_reconcile_permission, google_preflight_permission_only
    verified=verified or {"roles":[], "permissions":[]}
    errors=[]
    if result["Status"]!="CREATE_COMPLETE": return ["Change set not CREATE_COMPLETE"]
    changes=result.get("Changes",[])
    seen=set()
    for item in changes:
        r=item.get("ResourceChange",{})
        logical=r.get("LogicalResourceId")
        seen.add(logical)
        if logical not in PROPERTIES[label]:
            if logical in verified["permissions"] and ((label=="backend" and expected_reconcile_permission(r,True)) or (label=="google" and google_preflight_permission_only(r))):
                continue
            if (label=="backend" and dependency_only(r)) or (label=="google" and google_dependency_only(r)):
                continue
            errors.append(f"{logical}: unexpected dependency/resource")
            continue
        if r.get("Action")!="Modify" or r.get("Replacement")!="False":
            errors.append(f"{logical}: not a non-replacing modification")
        details=r.get("Details",[])
        if not details: errors.append(f"{logical}: missing change detail")
        for d in details:
            t=d.get("Target",{})
            if role_dependency(logical,d,verified["roles"]): continue
            if t.get("Attribute")!="Properties" or t.get("Name") not in PROPERTIES[label][logical] or t.get("RequiresRecreation")!="Never":
                errors.append(f"{logical}: unexpected property {t.get('Name')}")
    for missing in set(PROPERTIES[label])-seen-{"ProxyAny"}:
        errors.append(f"{missing}: expected change absent")
    return errors

def preview(cf,lam,events,label,template,params,run):
    name=f"afl-multi-sport-preview-{run}-{label}"
    stack=STACKS[label]
    created=False
    try:
        cf.create_change_set(StackName=stack,ChangeSetName=name,ChangeSetType="UPDATE",
            TemplateBody=template.decode(),Parameters=[{"ParameterKey":k,"ParameterValue":v} for k,v in sorted(params.items())],
            Capabilities=["CAPABILITY_NAMED_IAM"],Description="Multi-sport migration PREVIEW ONLY - never execute")
        created=True
        for _ in range(90):
            result=cf.describe_change_set(StackName=stack,ChangeSetName=name)
            if result["Status"] in ("CREATE_COMPLETE","FAILED"): break
            time.sleep(2)
        else: raise RuntimeError("Change set preview timed out")
        changes=list(result.get("Changes",[]))
        token=result.get("NextToken")
        while token:
            page=cf.describe_change_set(StackName=stack,ChangeSetName=name,NextToken=token)
            require(page["ChangeSetId"]==result["ChangeSetId"],"Change set identity mismatch")
            changes.extend(page.get("Changes",[]));token=page.get("NextToken")
        result["Changes"]=changes
        verified={"roles":[], "permissions":[]}
        verification_error=None
        if result["Status"]=="CREATE_COMPLETE":
            try: verified=verify_dependencies(cf,lam,events,label,changes)
            except Exception as exc: verification_error=f"{type(exc).__name__}: {exc}"
        issues=assess(label,result,verified)
        if verification_error: issues.append(verification_error)
        return {"status":result["Status"],"reason":result.get("StatusReason",""),"changes":changes,"issues":issues,"live_dependency_checks":verified,"executed":False}
    finally:
        if created: cf.delete_change_set(StackName=stack,ChangeSetName=name)

def run(candidate,out,pins,run_id,create):
    import boto3
    cf=boto3.client("cloudformation",region_name=REGION)
    lam=boto3.client("lambda",region_name=REGION)
    s3=boto3.client("s3",region_name=REGION)
    require(boto3.client("sts").get_caller_identity()["Account"]=="134387458447","Unexpected AWS account")
    out.mkdir(parents=True,exist_ok=True)
    report={"candidate":os.environ.get("MIGRATION_CANDIDATE"),"deploy_permitted":False,"stacks":{},"packages":{},"previews":{},"verdict":"REVIEW_REQUIRED"}
    def save(): (out/"report.json").write_text(json.dumps(report,indent=2,default=str)+"\n")
    try:
        old={}; proposed={}; params={}
        for label,stack in STACKS.items():
            pin=pins[label]
            live=cf.describe_stacks(StackName=stack)["Stacks"][0]
            require(live["StackId"]==pin["stack_id"] and live["StackStatus"] in ("UPDATE_COMPLETE","CREATE_COMPLETE"),"Stack identity/status changed")
            params[label]={p["ParameterKey"]:p["ParameterValue"] for p in live["Parameters"]}
            require(digest_parameters(params[label])==pin["parameters_sha256"],"Live parameters changed")
            body=cf.get_template(StackName=stack,TemplateStage="Original")["TemplateBody"]
            require(isinstance(body,str),"Unexpected template format")
            old[label]=body.encode()
            require(sha(old[label])==pin["template_sha256"],"Live template changed")
            proposed[label]=(candidate/"infrastructure/app"/TEMPLATES[label]).read_bytes()
            require(sha(proposed[label])==pin["candidate_template_sha256"],"Candidate template changed")
            rollback=rollback_backend(old[label],proposed[label]) if label=="backend" else old[label]
            for name,data in (("original",old[label]),("candidate",proposed[label]),("rollback",rollback)):
                (out/f"{label}-{name}.yaml").write_bytes(data)
            report["stacks"][label]={"original_sha256":sha(old[label]),"candidate_sha256":sha(proposed[label]),"rollback_sha256":sha(rollback),"original_parameters":dict(params[label])}
        for name,expected in pins["lambda_hashes"].items():
            cfg=lam.get_function_configuration(FunctionName=name)
            require(cfg["CodeSha256"]==expected and cfg["State"]=="Active" and cfg["LastUpdateStatus"]=="Successful","Lambda changed: "+name)
        for label,(stack,name,key,updates) in FUNCTIONS.items():
            require(params[stack]["ArtifactBucketName"]==BUCKET,"Unexpected artifact bucket")
            prior_key=params[stack][key]
            body=s3.get_object(Bucket=BUCKET,Key=prior_key)["Body"]
            try: raw=body.read()
            finally: body.close()
            expected=pins["lambda_hashes"][name]
            value=repack(raw,expected,candidate,updates,unchanged=(candidate/"src/google_video_worker/handler.py").read_bytes() if label=="google" else None)
            target=f"releases/multi-sport/sha256/{sha(value)}/{label}.zip"
            params[stack][key]=target
            report["packages"][label]={"original_key":prior_key,"original_code_sha256":expected,"proposed_key":target,"proposed_code_sha256":code_sha(value),"bytes":len(value),"uploaded":False}
        for label in STACKS: report["stacks"][label]["proposed_parameters"]=params[label]
        # Frontend is publicly served; capture its exact four files for rollback.
        frontend_bucket="afl-app-dev-frontend-134387458447-ap-southeast-2"
        frontend=out/"frontend-original"; frontend.mkdir(exist_ok=True)
        hashes={
            "index.html":"2eccede70b46c07e06b3e3b77002d8d6438db532fa2d87ec32ea306f2424a882",
            "app.js":"c3757fde1307fd05426c48ad38dc4f34ec3040b777a17f090b6c0ed90daf7a87",
            "styles.css":"582cccb2849542ccc4c8db5590988ba21edb9d6af388ce41680a4f019428ae67",
            "config.js":"7e2e3e25c9af56ccb77f405e469e43790f41d0d60aa3b8dd527ce58127f118de",
        }
        for name,expected in hashes.items():
            body=s3.get_object(Bucket=frontend_bucket,Key=name)["Body"]
            try: data=body.read(2_000_001)
            finally: body.close()
            require(len(data)<=2_000_000 and sha(data)==expected,"Frontend baseline changed: "+name)
            (frontend/name).write_bytes(data)
        report["frontend_rollback_sha256"]=hashes
        save()
        if create:
            for label in STACKS:
                report["previews"][label]=preview(cf,lam,boto3.client("events",region_name=REGION),label,proposed[label],params[label],run_id)
                save()
            if not any(x["issues"] for x in report["previews"].values()):
                report["verdict"]="PREVIEW_PASSED_NOT_AUTHORIZED_TO_DEPLOY"
        else: report["verdict"]="OFFLINE_PLAN_ONLY"
    except Exception as exc:
        report["error"]=f"{type(exc).__name__}: {exc}"
        raise
    finally: save()
    return report

if __name__=="__main__":
    candidate=Path(sys.argv[1]);out=Path(sys.argv[2])
    pins=json.loads(Path("scripts/migration-preview-pins.json").read_text())
    run_id=os.environ["GITHUB_RUN_ID"]
    require(run_id.isdigit(),"Invalid run id")
    report=run(candidate,out,pins,run_id,True)
    print(report["verdict"])
    if report["verdict"]!="PREVIEW_PASSED_NOT_AUTHORIZED_TO_DEPLOY": sys.exit(1)
