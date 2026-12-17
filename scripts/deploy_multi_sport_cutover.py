#!/usr/bin/env python3
"""Explicit Winning Kick cutover; compare exact reviewed changes; no paid calls.

Stop on any error, preserve original templates/artifact keys and frontend backups.
No speculative retries or automatic cross-stack rollback after an uncertain execution.
"""
import json, os, time, sys
from pathlib import Path
from prepare_multi_sport_cutover import CANDIDATE, manifest_assets, check_assets, check_quiescence, read
from preview_multi_sport_migration import BUCKET, REGION, STACKS, FUNCTIONS, code_sha, sha, require, repack, run, assess, verify_dependencies, digest_parameters

FRONTEND="afl-app-dev-frontend-134387458447-ap-southeast-2"

def canonical_changes(changes):
    rows=[]
    for item in changes:
        row=dict(item["ResourceChange"])
        row["Scope"]=sorted(row.get("Scope",[]))
        row["Details"]=sorted(row.get("Details",[]),key=lambda x:json.dumps(x,sort_keys=True))
        rows.append(row)
    return sorted(rows,key=lambda x:x["LogicalResourceId"])

def immutable_put(s3,key,data,content_type="application/octet-stream"):
    prior=read(s3,key,optional=True)
    require(prior is None or prior==data,"Immutable object conflict: "+key)
    if prior is None:
        s3.put_object(Bucket=BUCKET,Key=key,Body=data,ContentType=content_type,IfNoneMatch="*")
    require(read(s3,key)==data,"Uploaded object did not verify: "+key)

def live_stack(cf,label):
    row=cf.describe_stacks(StackName=STACKS[label])["Stacks"][0]
    params={p["ParameterKey"]:p["ParameterValue"] for p in row["Parameters"]}
    return row,params

def create_exact(cf,lam,events,label,reviewed,pins,template,run_id):
    stack=STACKS[label]
    name=f"afl-multi-sport-deploy-{run_id}-{label}"
    info,params=live_stack(cf,label)
    plan=reviewed["stacks"][label]
    require(info["StackId"]==pins[label]["stack_id"] and info["StackStatus"] in ("UPDATE_COMPLETE","CREATE_COMPLETE"),"Stack identity/status changed")
    require(params==plan["original_parameters"],"Stack parameters changed")
    require(sha(cf.get_template(StackName=stack,TemplateStage="Original")["TemplateBody"].encode())==plan["original_sha256"],"Stack template changed")
    require(sha(template)==plan["candidate_sha256"],"Candidate template differs")
    created=False
    try:
        created=True
        change=cf.create_change_set(StackName=stack,ChangeSetName=name,ChangeSetType="UPDATE",
          TemplateBody=template.decode(),Parameters=[{"ParameterKey":k,"ParameterValue":v} for k,v in sorted(plan["proposed_parameters"].items())],
          Capabilities=["CAPABILITY_NAMED_IAM"],Description="Explicit reviewed Winning Kick migration")
        ident=change["Id"]
        for _ in range(90):
            result=cf.describe_change_set(StackName=stack,ChangeSetName=ident)
            if result["Status"] in ("CREATE_COMPLETE","FAILED"): break
            time.sleep(2)
        else: raise RuntimeError("Change set timed out")
        require(result["Status"]=="CREATE_COMPLETE" and result["ExecutionStatus"]=="AVAILABLE" and result["StackId"]==info["StackId"],"Change set unavailable")
        require({p["ParameterKey"]:p["ParameterValue"] for p in result["Parameters"]}==plan["proposed_parameters"],"Change-set parameters differ")
        changes=list(result.get("Changes",[])); token=result.get("NextToken")
        while token:
            page=cf.describe_change_set(StackName=stack,ChangeSetName=ident,NextToken=token)
            require(page["ChangeSetId"]==ident and page["StackId"]==info["StackId"],"Change-set pagination identity")
            changes.extend(page.get("Changes",[]));token=page.get("NextToken")
        result["Changes"]=changes
        require(canonical_changes(changes)==canonical_changes(reviewed["previews"][label]["changes"]),"CloudFormation differs from reviewed preview")
        verified=verify_dependencies(cf,lam,events,label,changes)
        require(not assess(label,result,verified),"New change set did not pass safety guard")
        return ident
    except Exception:
        if created:
            try: cf.delete_change_set(StackName=stack,ChangeSetName=name)
            except Exception: pass
        raise

def quiescent(states,owner_confirmed=False):
    checks=check_quiescence(states)
    allowed={"IDLE","UNVERIFIED_READ_DENIED"} if owner_confirmed else {"IDLE"}
    require(all(v in allowed for v in checks.values()),"Cannot verify quiescence: "+str(checks))
    # Explicit owner attestation only covers denied read operations; observed
    # running executions, unexpected errors and missing checks always block.
    require(len(checks)==5,"Incomplete execution inventory")
    return checks

def main():
    import boto3
    require(os.environ.get("DEPLOY_CONFIRMATION")=="DEPLOY_WINNING_KICK" and os.environ.get("JOBS_CONFIRMATION")=="NO_ACTIVE_JOBS","Explicit deployment/owner quiescence confirmation required")
    candidate=Path(sys.argv[1]);manifest=json.loads(Path(sys.argv[2]).read_text());out=Path(sys.argv[3]);out.mkdir(parents=True,exist_ok=True)
    reviewed=json.loads(Path("scripts/migration-reviewed-release.json").read_text());pins=json.loads(Path("scripts/migration-preview-pins.json").read_text())
    require(reviewed["candidate"]==CANDIDATE and reviewed["verdict"]=="PREVIEW_PASSED_NOT_AUTHORIZED_TO_DEPLOY","Reviewed plan missing")
    runid=os.environ["GITHUB_RUN_ID"]
    report=run(candidate,out/"baseline",pins,runid,False)
    require(report["packages"]==reviewed["packages"] and report["stacks"]==reviewed["stacks"],"Reviewed plan drift")
    s3=boto3.client("s3",region_name=REGION);cf=boto3.client("cloudformation",region_name=REGION);lam=boto3.client("lambda",region_name=REGION)
    events=boto3.client("events",region_name=REGION);states=boto3.client("stepfunctions",region_name=REGION)
    assets=manifest_assets(candidate,manifest);check_assets(s3,assets);initial_checks=quiescent(states,owner_confirmed=True)
    state={"candidate":CANDIDATE,"phase":"preflight","executed":[],"change_sets":{},"owner_confirmed_no_active_jobs":True,"initial_execution_checks":initial_checks}
    def save(): (out/"deployment.json").write_text(json.dumps(state,indent=2)+"\n")
    save()
    pending={}
    try:
        # Persist immutable rollback copies before first application change.
        for path in (out/"baseline").rglob("*"):
            if path.is_file():
                data=path.read_bytes(); immutable_put(s3,f"releases/multi-sport/rollback/{sha(data)}/{path.name}",data)
        for label,(stack,name,param,updates) in FUNCTIONS.items():
            plan=reviewed["packages"][label]
            raw=read(s3,plan["original_key"])
            value=repack(raw,plan["original_code_sha256"],candidate,updates,unchanged=(candidate/"src/google_video_worker/handler.py").read_bytes() if label=="google" else None)
            require(code_sha(value)==plan["proposed_code_sha256"],"Package differs from review")
            immutable_put(s3,plan["proposed_key"],value,"application/zip")
        # New layout is invisible to old runtime. Old objects stay intact.
        for path,data in sorted(assets.items()):
            if path!="catalog.json": immutable_put(s3,path,data,"image/png" if path.endswith(".png") else "application/json" if path.endswith(".json") else "text/plain")
        immutable_put(s3,"catalog.json",assets["catalog.json"],"application/json")
        state["phase"]="assets_staged";save()
        for label in ("google","backend"):
            template=(out/"baseline"/f"{label}-candidate.yaml").read_bytes()
            ident=create_exact(cf,lam,events,label,reviewed,pins,template,runid)
            pending[label]=ident;state["change_sets"][label]=ident;save()
        state["last_execution_checks"]=quiescent(states,owner_confirmed=True);save()
        for label in ("google","backend"):
            ident=pending.pop(label)
            state["phase"]="executing_"+label;save()
            cf.execute_change_set(StackName=STACKS[label],ChangeSetName=ident)
            cf.get_waiter("stack_update_complete").wait(StackName=STACKS[label],WaiterConfig={"Delay":10,"MaxAttempts":90})
            state["executed"].append(label);save()
            for _,(stack,name,param,_) in FUNCTIONS.items():
                if stack==label:
                    cfg=lam.get_function_configuration(FunctionName=name)
                    expected=next(reviewed["packages"][k]["proposed_code_sha256"] for k,v in FUNCTIONS.items() if v[1]==name)
                    require(cfg["CodeSha256"]==expected and cfg["State"]=="Active" and cfg["LastUpdateStatus"]=="Successful","Post-deploy Lambda mismatch "+name)
        # Verify all immutable inputs again after deployment and keep authenticated
        # API acceptance manual; no end-user API key is stored in GitHub.
        require(check_assets(s3,assets)==0,"Published asset missing")
        state["phase"]="backend_deployed_assets_verified";save()
        for filename,typ in (("app.js","application/javascript"),("styles.css","text/css"),("index.html","text/html")):
            data=(candidate/"frontend"/filename).read_bytes()
            s3.put_object(Bucket=FRONTEND,Key=filename,Body=data,ContentType=typ,CacheControl="no-cache")
            body=s3.get_object(Bucket=FRONTEND,Key=filename)["Body"]
            try: require(body.read()==data,"Frontend upload mismatch")
            finally: body.close()
        output=cf.describe_stacks(StackName="afl-app-dev-frontend")["Stacks"][0]["Outputs"]
        distribution=next(x["OutputValue"] for x in output if x["OutputKey"]=="DistributionId")
        boto3.client("cloudfront").create_invalidation(DistributionId=distribution,InvalidationBatch={"Paths":{"Quantity":1,"Items":["/*"]},"CallerReference":f"multi-sport-{runid}"})
        state["phase"]="deployed_manual_authenticated_catalogue_and_video_test_pending";save()
    except Exception:
        state["failed_phase"]=state["phase"];save()
        raise
    finally:
        for label,ident in pending.items():
            cf.delete_change_set(StackName=STACKS[label],ChangeSetName=ident)

if __name__=="__main__": main()
