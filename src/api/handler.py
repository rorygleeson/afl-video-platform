"""AFL API with explicitly started three-scene image generation."""
import hashlib
import json
import logging
import os
import re
import time
import uuid
from datetime import datetime, timezone

import boto3
from botocore.config import Config
from botocore.exceptions import ClientError
from video_prompts import validate_name, render_scene

LOG = logging.getLogger(__name__)
LOG.setLevel(logging.INFO)

UPLOAD_BUCKET = os.environ["UPLOAD_BUCKET"]
JOBS_TABLE = os.environ["JOBS_TABLE"]
FRONTEND_ORIGIN = os.environ["FRONTEND_ORIGIN"]
IMAGE_STATE_MACHINE_ARN = os.environ["IMAGE_STATE_MACHINE_ARN"]
VIDEO_WORKER_ARN = os.environ.get("VIDEO_WORKER_ARN")
GOOGLE_WORKER_ARN = os.environ.get("GOOGLE_WORKER_ARN")
GOOGLE_STATE_MACHINE_ARN = os.environ.get("GOOGLE_STATE_MACHINE_ARN")
REAL_VIDEO_MODE = os.environ.get("REAL_VIDEO_MODE", "DISABLED")
ASSEMBLY_STATE_MACHINE_ARN = os.environ.get("ASSEMBLY_STATE_MACHINE_ARN", "")
SCENARIO_ASSET_BUCKET = os.environ.get("SCENARIO_ASSET_BUCKET")
VIDEO_STATE_MACHINE_ARN = os.environ.get("VIDEO_STATE_MACHINE_ARN")
VIDEO_MODE = os.environ.get("VIDEO_MODE", "DISABLED")
VIDEO_ADMISSION_TABLE = os.environ.get("VIDEO_ADMISSION_TABLE")
ADMISSION = (boto3.resource("dynamodb").Table(VIDEO_ADMISSION_TABLE)
             if VIDEO_ADMISSION_TABLE else None)
VIDEO_SCENES = ("scene1", "scene2", "scene3")
MAX_VIDEO_ATTEMPTS = 10

# Presigned browser POSTs must target the bucket's regional endpoint and use
# Signature Version 4. The default client can generate a global endpoint with
# legacy signature fields, triggering cross-origin redirects from browsers.
S3 = boto3.client(
    "s3",
    region_name=os.environ["AWS_REGION"],
    config=Config(signature_version="s3v4", s3={"addressing_style": "virtual"}),
)
DDB = boto3.resource("dynamodb").Table(JOBS_TABLE)
STATES = boto3.client("stepfunctions")
LAMBDA = boto3.client("lambda")

MAX_UPLOAD = 10 * 1024 * 1024
MIME_EXT = {
    "image/jpeg": "jpg",
    "image/png": "png",
    "image/webp": "webp",
}
SCENARIO_ID = "afl-grand-final-winning-kick"
TEAMS = {
    "adelaide", "brisbane", "carlton", "collingwood", "essendon",
    "fremantle", "geelong", "gold-coast", "gws", "hawthorn",
    "melbourne", "north-melbourne", "port-adelaide", "richmond",
    "st-kilda", "sydney", "west-coast", "western-bulldogs",
}
UPLOAD_KEY_RE = re.compile(r"^uploads/[0-9a-f]{32}\.(jpg|png|webp)$")
IDEMPOTENCY_RE = re.compile(r"^[A-Za-z0-9_-]{12,128}$")
JOB_RE = re.compile(r"^[0-9a-f]{32}$")


def response(status, payload):
    return {
        "statusCode": status,
        "headers": {
            "Content-Type": "application/json; charset=utf-8",
            "Access-Control-Allow-Origin": FRONTEND_ORIGIN,
            "Access-Control-Allow-Headers": "Content-Type,x-api-key,Idempotency-Key",
            "Access-Control-Allow-Methods": "GET,POST,OPTIONS",
            "Cache-Control": "no-store",
        },
        "body": json.dumps(payload, separators=(",", ":")),
    }


def body_json(event):
    body = event.get("body") or "{}"
    if len(body) > 32768 or event.get("isBase64Encoded"):
        raise ValueError("Invalid request body")
    try:
        data = json.loads(body)
    except (TypeError, json.JSONDecodeError) as exc:
        raise ValueError("Request body must be JSON") from exc
    if not isinstance(data, dict):
        raise ValueError("Request body must be a JSON object")
    return data


def presign_upload(event):
    data = body_json(event)
    content_type = data.get("contentType")
    size = data.get("sizeBytes")
    if content_type not in MIME_EXT:
        raise ValueError("Only JPEG, PNG and WebP photos are supported")
    if type(size) is not int or not (1 <= size <= MAX_UPLOAD):
        raise ValueError("Selfie must be between 1 byte and 10 MB")

    object_key = f"uploads/{uuid.uuid4().hex}.{MIME_EXT[content_type]}"
    form = S3.generate_presigned_post(
        Bucket=UPLOAD_BUCKET,
        Key=object_key,
        Fields={"Content-Type": content_type},
        Conditions=[
            {"Content-Type": content_type},
            ["content-length-range", 1, MAX_UPLOAD],
        ],
        ExpiresIn=300,
    )
    return response(200, {
        "uploadKey": object_key,
        "upload": form,
        "expiresInSeconds": 300,
    })


def get_job(job_id):
    if not JOB_RE.fullmatch(job_id):
        return None
    result = DDB.get_item(Key={"jobId": job_id}, ConsistentRead=True)
    return result.get("Item")


def public_job(item):
    return {
        "jobId": item["jobId"],
        "scenarioId": item["scenarioId"],
        "team": item["team"],
        "firstName": item.get("firstName"),
        "lastName": item.get("lastName"),
        "personalMessage": item.get("personalMessage", ""),
        "status": item["status"],
        "createdAt": item["createdAt"],
        "imageCount": sum(1 for scene in item.get("scenes", {}).values() if scene.get("status") == "COMPLETED"),
        "sceneCount": 3,
        "completedScenes": sum(1 for scene in item.get("scenes", {}).values() if scene.get("status") == "COMPLETED"),
        "failedScenes": sum(1 for scene in item.get("scenes", {}).values() if scene.get("status") == "FAILED"),
        "scenes": {
            scene_id: {
                "status": item.get("scenes", {}).get(scene_id, {}).get("status", "PENDING"),
                **({"errorCode": item["scenes"][scene_id]["errorCode"]}
                   if item.get("scenes", {}).get(scene_id, {}).get("status") == "FAILED"
                   and item.get("scenes", {}).get(scene_id, {}).get("errorCode")
                   else {}),
                **({key: (int(item["scenes"][scene_id][key])
                          if key in ("providerCandidateCount", "providerImageParts")
                          else item["scenes"][scene_id][key])
                    for key in (
                    "providerFinishReason", "providerBlockReason",
                    "providerBlockedCategories", "providerCandidateCount",
                    "providerImageParts", "providerTextOnly")
                    if key in item["scenes"][scene_id]}
                   if item.get("scenes", {}).get(scene_id, {}).get("status") == "FAILED"
                   else {}),
                **({"retryCount": int(item["scenes"][scene_id].get("retryCount", 0)),
                    "maxRetries": int(item["scenes"][scene_id].get("maxRetries", 7)),
                    "nextRetryAt": int(item["scenes"][scene_id].get("nextRetryAt", 0))}
                   if item.get("scenes", {}).get(scene_id, {}).get("status")
                   in ("RETRY_WAIT", "SUBMITTING", "GENERATING")
                   and item.get("scenes", {}).get(scene_id, {}).get("retryCount")
                   else {}),
            }
            for scene_id in ("scene1", "scene2", "scene3")
        },
    }




# Durable stage records are the source of truth. Never terminalise an uncertain
# Google POST, a transient scene failure with remaining retries, or an AWS
# execution that merely needs reconciliation.
TERMINAL_FAILURE_MESSAGES = {
    "CONTENT_BLOCKED": "Video generation stopped because the content did not meet generation guidelines. No further scenes will be generated.",
    "REFERENCE_IMAGES_FAILED": "We couldn't prepare all three reference images, so this video could not be created.",
    "VIDEO_ATTEMPTS_EXHAUSTED": "Video generation could not be completed after the permitted attempts. No further scenes will be generated.",
    "STITCHING_FAILED": "We couldn't assemble the finished video. Generation has stopped.",
}


def assembly_failure_disposition(job):
    """Read-only assembly disposition, confirmed from the named SFN execution.

    A worker-persisted FAILED is an *attempt* failure, not a final job result:
    the assembly workflow may be waiting 15s to run its one safe FFmpeg retry.
    Fail closed for missing/inaccessible executions, hard timeouts, and retries
    that never persisted a second failure. Never submit or restart work here.
    """
    record = job.get("assembly") or {}
    if record.get("status") != "FAILED":
        return None
    if not ASSEMBLY_STATE_MACHINE_ARN:
        return "REVIEW_REQUIRED"
    arn = (ASSEMBLY_STATE_MACHINE_ARN.replace(
        ":stateMachine:", ":execution:", 1) + ":final-" + job["jobId"])
    try:
        execution = STATES.describe_execution(executionArn=arn)
    except ClientError:
        LOG.warning("Cannot verify named FFmpeg workflow after worker failure")
        return "REVIEW_REQUIRED"
    status = execution.get("status")
    if status == "RUNNING":
        # First failure is waiting/retrying, or the second attempt has yet
        # to finish the state machine. Neither is a customer terminal exit.
        return "RETRYING"
    if status == "FAILED" and record.get("retryCount") == 1:
        # Second worker actually ran and durably FAILED; then the named
        # execution ended. This is the definitive exhausted retry.
        return "FAILED"
    # FAILED without a persisted second failure could mean the retry was
    # never admitted. ABORTED/TIMED_OUT/SUCCEEDED with FAILED worker state
    # is inconsistent or uncertain and needs review, not auto-refund.
    return "REVIEW_REQUIRED"


def definitive_failure(job):
    """Derive an immutable customer outcome from durable DynamoDB checkpoints.

    Deliberately excludes REVIEW_REQUIRED, SUBMISSION_UNKNOWN, ordinary failed
    videos with eligible retries, and unfinalised image jobs. Only a FAILED
    assembly attempts read-only DescribeExecution of its *named* workflow.
    """
    sequence = job.get("videoSequence") or {}
    if sequence.get("status") == "BLOCKED" and sequence.get("failureCode") == "CONTENT_BLOCKED":
        scene = sequence.get("failedScene")
        if scene in VIDEO_SCENES:
            return {"currentStage": f"VIDEO_{VIDEO_SCENES.index(scene) + 1}",
                    "stageStatus": "BLOCKED", "failureCode": "CONTENT_BLOCKED",
                    "failedScene": scene, "terminalAt": sequence.get("terminalAt")}
    # The image worker finalises these statuses only after all three branches
    # have ended (or the stalled-image watchdog has recovered them).
    if job.get("status") in ("FAILED", "PARTIAL_SUCCESS"):
        return {"currentStage": "IMAGES", "stageStatus": "FAILED",
                "failureCode": "REFERENCE_IMAGES_FAILED",
                "terminalAt": job.get("completedAt")}
    # A first failed FFmpeg worker attempt is *not* terminal: Step Functions
    # waits 15s and may retry once. Only exhausted confirmed retry is final.
    assembly = job.get("assembly") or {}
    if assembly_failure_disposition(job) == "FAILED":
        return {"currentStage": "STITCHING", "stageStatus": "FAILED",
                "failureCode": "STITCHING_FAILED",
                "terminalAt": assembly.get("updatedAt")}
    for number, scene in enumerate(VIDEO_SCENES, 1):
        video = (job.get("realVideos") or {}).get(scene) or {}
        approval = (job.get("paidVideoApprovals") or {}).get(scene) or {}
        try:
            attempts = int(approval.get("attemptNumber", 1))
        except (TypeError, ValueError, OverflowError):
            attempts = 1
        if (video.get("status") == "FAILED" and
                video.get("providerFinalStatus") in
                ("failed", "cancelled", "incomplete", "budget_exceeded") and
                attempts >= MAX_VIDEO_ATTEMPTS):
            return {"currentStage": f"VIDEO_{number}", "stageStatus": "FAILED",
                    "failureCode": "VIDEO_ATTEMPTS_EXHAUSTED", "failedScene": scene,
                    "terminalAt": video.get("providerFailureObservedAt") or video.get("updatedAt")}
    return None


def terminal_failure_progress(job):
    failure = definitive_failure(job)
    return ({**failure, "terminal": True, "outcome": "FAILED",
             "retryable": False, "canStartNewJob": True,
             "finalVideoReady": False,
             "message": TERMINAL_FAILURE_MESSAGES[failure["failureCode"]]}
            if failure else None)


def overall_job_progress(job):
    """Read-only end-to-end progress derived from existing per-stage job records.

    Keep job.status as the image pipeline status for backwards compatibility.
    Do not persist an independently maintained overall status or start any work.
    """
    scenes = job.get("scenes") or {}
    image_statuses = [scenes.get(scene, {}).get("status", "PENDING")
                      for scene in VIDEO_SCENES]
    images_completed = image_statuses.count("COMPLETED")
    videos = job.get("realVideos") or {}
    videos_completed = sum(
        videos.get(scene, {}).get("status") == "COMPLETED"
        and videos[scene].get("resultKey") == f"videos/{job['jobId']}/{scene}.mp4"
        for scene in VIDEO_SCENES
    )

    progress = {
        "terminal": False,
        "outcome": None,
        "currentStage": "IMAGES",
        "stageStatus": "PENDING",
        "imagesCompleted": images_completed,
        "imagesTotal": len(VIDEO_SCENES),
        "videosCompleted": videos_completed,
        "videosTotal": len(VIDEO_SCENES),
        "finalVideoReady": False,
    }

    terminal_failure = terminal_failure_progress(job)
    if terminal_failure:
        progress.update(terminal_failure)
        return progress

    if images_completed != len(VIDEO_SCENES):
        if job.get("status") in ("FAILED", "PARTIAL_SUCCESS"):
            progress["stageStatus"] = "FAILED"
        elif "RETRY_WAIT" in image_statuses:
            progress["stageStatus"] = "RETRYING"
        elif job.get("status") == "GENERATING_IMAGES":
            progress["stageStatus"] = "PROCESSING"
        elif job.get("status") == "AWAITING_IMAGE_PIPELINE":
            progress["stageStatus"] = "PENDING"
        else:
            progress["stageStatus"] = "REVIEW_REQUIRED"
        return progress

    # Scene writes can finish just before the image workflow's Finalize task.
    # Keep reporting IMAGES until the overall image job is terminal-success.
    if job.get("status") != "COMPLETED":
        progress["stageStatus"] = (
            "PROCESSING" if job.get("status") == "GENERATING_IMAGES"
            else "REVIEW_REQUIRED"
        )
        return progress

    # All three images and the image workflow have completed successfully.
    for index, scene in enumerate(VIDEO_SCENES, start=1):
        video = videos.get(scene) or {}
        expected = f"videos/{job['jobId']}/{scene}.mp4"
        if video.get("status") == "COMPLETED" and video.get("resultKey") == expected:
            continue

        progress["currentStage"] = f"VIDEO_{index}"
        if video.get("status") == "COMPLETED":
            # A COMPLETED marker with a missing/unexpected S3 key is not
            # a safely delivered clip. Never advance to the next stage.
            progress["stageStatus"] = "REVIEW_REQUIRED"
            return progress
        if job.get("videoSequence") and job["videoSequence"].get("status") != "APPROVED":
            progress["stageStatus"] = "REVIEW_REQUIRED"
            return progress
        if (not job.get("videoSequence")
                and not job.get("paidVideoApprovals", {}).get(scene)
                and not video):
            progress["stageStatus"] = "WAITING_FOR_ACTION"
            return progress

        # Reuse the existing video status projection; it already detects
        # failed/timed-out/missing Step Functions executions without mutation.
        reported = video_scene_public(job, scene)
        state = reported["status"]
        if state == "REVIEW_REQUIRED":
            progress["stageStatus"] = "REVIEW_REQUIRED"
        elif state == "FAILED":
            progress["stageStatus"] = "FAILED"
        elif state == "NOT_REQUESTED":
            progress["stageStatus"] = "PENDING"
        else:
            # REQUESTED, PREPARED, SUBMISSION_UNKNOWN and PROCESSING are all
            # in-flight from the customer's perspective. SUBMISSION_UNKNOWN
            # is normal briefly before the interaction ID is persisted;
            # video_scene_public() raises REVIEW_REQUIRED if AWS fails.
            progress["stageStatus"] = "PROCESSING"
        return progress

    progress["currentStage"] = "STITCHING"
    assembly = assembly_public(job)
    state = assembly["status"]
    if state == "COMPLETED" and "url" in assembly:
        progress["currentStage"] = "COMPLETED"
        progress["stageStatus"] = "COMPLETED"
        progress["finalVideoReady"] = True
        progress["terminal"] = True
        progress["outcome"] = "COMPLETED"
        progress["retryable"] = False
        progress["canStartNewJob"] = True
    elif state == "READY":
        progress["stageStatus"] = "WAITING_FOR_ACTION"
    elif state in ("QUEUED", "PROCESSING"):
        progress["stageStatus"] = "PROCESSING"
    elif state == "RETRYING":
        progress["stageStatus"] = "RETRYING"
        progress["message"] = "We are retrying the final video assembly. No new scenes are being generated."
    elif state in ("FAILED", "REVIEW_REQUIRED"):
        progress["stageStatus"] = "REVIEW_REQUIRED" if state == "FAILED" else state
    else:
        progress["stageStatus"] = "REVIEW_REQUIRED"
    return progress


def validate_personal_message(value):
    """Optional on-video message; guard FFmpeg text rendering and readable output."""
    if value is None:
        return ""
    if not isinstance(value, str):
        raise ValueError("Personal message must be text")
    value = value.strip()
    if len(value) > 80 or any(ord(char) < 32 or ord(char) == 127 for char in value):
        raise ValueError("Personal message must be up to 80 printable characters")
    return value


def create_job(event):
    data = body_json(event)
    scenario_id = data.get("scenarioId")
    team = data.get("team")
    first_name = validate_name(data.get("firstName"), "First name")
    last_name = validate_name(data.get("lastName"), "Surname")
    personal_message = validate_personal_message(data.get("personalMessage"))
    upload_key = data.get("uploadKey")
    auto_video_consent = data.get("confirmPaidSequence") is True
    if scenario_id != SCENARIO_ID:
        raise ValueError("Unsupported scenario")
    if not isinstance(team, str) or team not in TEAMS:
        raise ValueError("Unsupported team")
    if not isinstance(upload_key, str) or not UPLOAD_KEY_RE.fullmatch(upload_key):
        raise ValueError("Invalid selfie upload key")

    headers = {str(k).lower(): str(v) for k, v in (event.get("headers") or {}).items()}
    idem = headers.get("idempotency-key", "")
    if not IDEMPOTENCY_RE.fullmatch(idem):
        raise ValueError("Idempotency-Key header is required (12-128 characters)")

    # Make retries of the same request safe without storing the client's API key.
    fingerprint = hashlib.sha256(
        json.dumps(
            {"scenarioId": scenario_id, "team": team, "uploadKey": upload_key,
             "firstName": first_name, "lastName": last_name,
              "personalMessage": personal_message,
              "confirmPaidSequence": auto_video_consent},
            sort_keys=True, separators=(",", ":"),
        ).encode()
    ).hexdigest()
    job_id = hashlib.sha256(
        ("afl-video-job-v1:" + idem).encode()
    ).hexdigest()[:32]

    # Recheck the file at job creation: a signed form alone doesn't prove upload.
    try:
        head = S3.head_object(Bucket=UPLOAD_BUCKET, Key=upload_key)
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code") in {"404", "NoSuchKey", "NotFound"}:
            raise ValueError("Selfie upload not found") from exc
        raise
    size = head.get("ContentLength", 0)
    if not (1 <= size <= MAX_UPLOAD):
        raise ValueError("Uploaded selfie exceeds the size limit")
    ext = upload_key.rsplit(".", 1)[-1]
    if MIME_EXT.get(head.get("ContentType")) != ext:
        raise ValueError("Uploaded selfie type doesn't match its extension")

    now = datetime.now(timezone.utc).isoformat()
    item = {
        "jobId": job_id,
        "scenarioId": scenario_id,
        "team": team,
        "firstName": first_name,
        "lastName": last_name,
        "personalMessage": personal_message,
        "uploadKey": upload_key,
        "requestFingerprint": fingerprint,
        "autoVideoConsent": auto_video_consent,
        "status": "AWAITING_IMAGE_PIPELINE",
        "createdAt": now,
        "expiresAt": int(time.time()) + 7 * 86400,
    }
    try:
        DDB.put_item(Item=item, ConditionExpression="attribute_not_exists(jobId)")
        return response(201, {"job": public_job(item)})
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code") != "ConditionalCheckFailedException":
            raise
        existing = get_job(job_id)
        if existing and existing.get("requestFingerprint") == fingerprint:
            return response(200, {"job": public_job(existing)})
        return response(409, {"error": "Idempotency-Key has already been used for a different request"})


def start_images(job_id):
    """Explicitly start three parallel paid image edits, one execution per job."""
    job = get_job(job_id)
    if not job:
        return response(404, {"error": "Job not found"})
    if definitive_failure(job):
        return response(409, {"status": "JOB_TERMINAL_FAILED",
                              "error": "This job has permanently ended"})
    if job.get("status") != "AWAITING_IMAGE_PIPELINE":
        return response(200, {"jobId": job_id, "status": job["status"], "job": public_job(job), "message": "Job already started"})
    try:
        STATES.start_execution(
            stateMachineArn=IMAGE_STATE_MACHINE_ARN,
            name=job_id,
            input=json.dumps({"jobId": job_id}, separators=(",", ":")),
        )
    except STATES.exceptions.ExecutionAlreadyExists:
        return response(202, {"jobId": job_id, "status": "GENERATING_IMAGES",
                              "message": "Generation already requested"})
    return response(202, {"jobId": job_id, "status": "GENERATING_IMAGES",
                          "message": "Three parallel scene edits started; these may incur Replicate charges"})



def selfie_for_job(job):
    """Read-only short-lived preview of this job's uploaded selfie.

    Reuses the existing developer API key gate and S3 uploads/* GetObject IAM.
    Never exposes uploadKey in the job's public status projection, and never
    starts provider work or creates a new upload.
    """
    key = job.get("uploadKey")
    if not isinstance(key, str) or not UPLOAD_KEY_RE.fullmatch(key):
        return response(404, {"error": "Selfie not available"})
    return response(200, {
        "jobId": job["jobId"],
        "url": S3.generate_presigned_url(
            "get_object",
            Params={"Bucket": UPLOAD_BUCKET, "Key": key},
            ExpiresIn=300,
        ),
        "expiresInSeconds": 300,
    })


def images_for_job(job):
    images = []
    for scene_id in ("scene1", "scene2", "scene3"):
        scene = job.get("scenes", {}).get(scene_id, {})
        key = scene.get("resultKey")
        if key and scene.get("status") == "COMPLETED":
            images.append({
                "sceneId": scene_id,
                "url": S3.generate_presigned_url(
                    "get_object", Params={"Bucket": UPLOAD_BUCKET, "Key": key},
                    ExpiresIn=300,
                ),
            })
    return response(200, {"jobId": job["jobId"], "status": job["status"],
                          "scenes": public_job(job)["scenes"], "images": images})


def safe_execution_failure_code(execution_arn):
    """Inspect existing SFN execution events, never start/retry an execution.

    Provider response bodies can contain sensitive information. Only return an
    allowlisted HTTP status code or a generic worker/orchestration category.
    """
    try:
        history = STATES.get_execution_history(
            executionArn=execution_arn, maxResults=30,
            reverseOrder=True, includeExecutionData=False)
        for event in history.get("events", []):
            detail = (event.get("taskFailedEventDetails") or
                      event.get("lambdaFunctionFailedEventDetails") or
                      event.get("executionFailedEventDetails") or {})
            if not detail:
                continue
            cause = str(detail.get("cause", ""))[:16000]
            http = re.search(r"Google (?:POST|GET) HTTP (400|401|403|404|409|429|500|502|503|504)", cause)
            if http:
                return "GOOGLE_HTTP_" + http.group(1)
            if "UNKNOWN_SUBMISSION_REQUIRES_MANUAL_RECONCILIATION" in cause:
                return "GOOGLE_SUBMISSION_UNCONFIRMED"
            if "PRE_SUBMISSION_VALIDATION_FAILED" in cause:
                return "PRE_SUBMISSION_VALIDATION_FAILED"
            if "SCENARIO_VIDEO_GENERATION_DISABLED" in cause:
                return "SCENARIO_VIDEO_DISABLED"
            if "Runtime.ImportModuleError" in cause:
                return "WORKER_IMPORT_FAILED"
            if "TaskTimedOut" in cause or "timed out" in cause.lower():
                return "WORKER_TIMEOUT"
            return "WORKER_FAILED"
    except ClientError as exc:
        LOG.warning("Could not inspect video failure history: %s",
                    exc.response.get("Error", {}).get("Code", "UNKNOWN")[:60])
    return "FAILURE_DETAILS_UNAVAILABLE"


def assembly_public(job):
    """Expose final assembly state, never mock clips as real."""
    job_id = job["jobId"]
    record = job.get("assembly", {})
    ready = all(
        job.get("realVideos", {}).get(scene, {}).get("status") == "COMPLETED"
        and job["realVideos"][scene].get("resultKey") == f"videos/{job_id}/{scene}.mp4"
        for scene in VIDEO_SCENES
    )
    status = record.get("status", "READY" if ready else "NOT_READY")
    result = {"status": status, "ready": ready, "enabled": bool(ASSEMBLY_STATE_MACHINE_ARN)}
    if status in ("QUEUED", "PROCESSING") and ASSEMBLY_STATE_MACHINE_ARN:
        arn = (ASSEMBLY_STATE_MACHINE_ARN.replace(":stateMachine:", ":execution:", 1)
               + ":final-" + job_id)
        try:
            execution = STATES.describe_execution(executionArn=arn)
            if execution["status"] in ("FAILED", "TIMED_OUT", "ABORTED"):
                result["status"] = "REVIEW_REQUIRED"
                result["errorCode"] = "ASSEMBLY_WORKFLOW_" + execution["status"]
        except ClientError:
            result["workflowStatus"] = "UNKNOWN"
    if status == "FAILED":
        disposition = assembly_failure_disposition(job)
        result["status"] = disposition
        result["errorCode"] = record.get("errorCode", "ASSEMBLY_FAILED")
    if status == "COMPLETED" and record.get("resultKey") == f"videos/{job_id}/final.mp4":
        key = record["resultKey"]
        result["url"] = S3.generate_presigned_url(
            "get_object", Params={"Bucket": UPLOAD_BUCKET, "Key": key}, ExpiresIn=300)
        result["downloadUrl"] = S3.generate_presigned_url(
            "get_object", Params={"Bucket": UPLOAD_BUCKET, "Key": key,
                                  "ResponseContentDisposition": 'attachment; filename="afl-grand-final.mp4"',
                                  "ResponseContentType": "video/mp4"}, ExpiresIn=300)
    return result


def ensure_assembly_execution(job_id):
    """Reconcile a durable QUEUED reservation with its one named workflow.

    Safe on duplicate requests: Step Functions Standard execution names are
    unique. Never re-submit paid Google jobs or create another assembly name.
    """
    execution_name = "final-" + job_id
    execution_arn = ASSEMBLY_STATE_MACHINE_ARN.replace(
        ":stateMachine:", ":execution:", 1) + ":" + execution_name
    try:
        existing = STATES.describe_execution(executionArn=execution_arn)
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code") != "ExecutionDoesNotExist":
            LOG.exception("Cannot verify reserved assembly execution")
            return response(503, {"status": "HANDOFF_UNKNOWN",
                                  "error": "Check status; do not retry"})
    else:
        if existing.get("status") in ("FAILED", "TIMED_OUT", "ABORTED"):
            return response(409, {"status": "ASSEMBLY_WORKFLOW_NEEDS_REVIEW",
                                  "executionStatus": existing.get("status"),
                                  "jobId": job_id})
        return response(202, {"status": "ALREADY_REQUESTED",
                              "executionStatus": existing.get("status"),
                              "jobId": job_id})
    try:
        STATES.start_execution(
            stateMachineArn=ASSEMBLY_STATE_MACHINE_ARN,
            name=execution_name,
            input=json.dumps({"jobId": job_id}, separators=(",", ":")))
    except STATES.exceptions.ExecutionAlreadyExists:
        return response(202, {"status": "ALREADY_REQUESTED", "jobId": job_id})
    except Exception:
        LOG.exception("Assembly handoff uncertain")
        return response(503, {"status": "HANDOFF_UNKNOWN",
                              "error": "Check status; do not retry"})
    return response(202, {"status": "QUEUED", "jobId": job_id})


def start_assembly(job_id):
    """Reserve one assembly, verify all three actual files, then start workflow."""
    if not ASSEMBLY_STATE_MACHINE_ARN:
        return response(503, {"error": "Assembly is not deployed"})
    job = get_job(job_id)
    if not job:
        return response(404, {"error": "Job not found"})
    if definitive_failure(job):
        return response(409, {"status": "JOB_TERMINAL_FAILED",
                              "error": "This job has permanently ended"})
    assembly = job.get("assembly") or {}
    if assembly and assembly.get("status") != "QUEUED":
        return response(200, {"jobId": job_id, "assembly": assembly_public(job)})
    for scene in VIDEO_SCENES:
        video = job.get("realVideos", {}).get(scene, {})
        key = f"videos/{job_id}/{scene}.mp4"
        if video.get("status") != "COMPLETED" or video.get("resultKey") != key:
            return response(409, {"error": "All three real scene MP4s must be completed"})
        try:
            head = S3.head_object(Bucket=UPLOAD_BUCKET, Key=key)
            if head.get("ContentLength", 0) < 128:
                return response(409, {"error": "A scene MP4 is empty"})
        except ClientError:
            return response(409, {"error": "A scene MP4 is not available in S3"})
    if not assembly:
        try:
            DDB.update_item(
                Key={"jobId": job_id},
                UpdateExpression="SET assembly = :record",
                ConditionExpression="attribute_exists(jobId) AND attribute_not_exists(assembly)",
                ExpressionAttributeValues={":record": {
                    "status": "QUEUED", "createdAt": datetime.now(timezone.utc).isoformat()}})
        except ClientError as exc:
            if exc.response.get("Error", {}).get("Code") != "ConditionalCheckFailedException":
                raise
            # A racing caller may have already reserved (or started) assembly.
            # Re-read before deciding whether it is safe to reconcile.
            winner = get_job(job_id) or {}
            if (winner.get("assembly") or {}).get("status") != "QUEUED":
                return response(202, {"status": "ALREADY_REQUESTED", "jobId": job_id})
    return ensure_assembly_execution(job_id)


def video_scene_public(job, scene_id):
    """Mock states never pretend to contain playable MP4s."""
    real = job.get("realVideos", {}).get(scene_id, {})
    approval = job.get("paidVideoApprovals", {}).get(scene_id, {})
    item = real or ({"status": "REQUESTED"} if approval else job.get("videos", {}).get(scene_id, {}))
    status = item.get("status", "NOT_REQUESTED")
    result = {"sceneId": scene_id, "status": status,
              "mode": "REAL" if (real or approval) else ("MOCK_ONLY" if VIDEO_MODE == "MOCK_ONLY" else "DISABLED")}
    # Only confirmed terminal provider failures are eligible for a new paid
    # attempt. Never offer retry for uncertain, processing or completed videos.
    attempt_number = int(approval.get("attemptNumber", 1))
    result["attemptNumber"] = attempt_number
    result["maxAttempts"] = MAX_VIDEO_ATTEMPTS
    # Google exposes multiple *terminal* interaction outcomes. A new paid
    # attempt is safe to offer only after our poll persisted one of them.
    # A failed AWS workflow or ambiguous POST is not proof of a failed Google
    # interaction. Never enable retry for those states.
    content_blocked = (job.get("videoSequence", {}).get("status") == "BLOCKED"
                       and job.get("videoSequence", {}).get("failureCode") == "CONTENT_BLOCKED")
    confirmed_terminal = real.get("providerFinalStatus") in (
        "failed", "cancelled", "incomplete", "budget_exceeded")
    result["retryAvailable"] = bool(
        not content_blocked and REAL_VIDEO_MODE == "ENABLED" and status == "FAILED"
        and confirmed_terminal
        and attempt_number < MAX_VIDEO_ATTEMPTS and not job.get("assembly")
    )
    if content_blocked:
        result["retryBlockedReason"] = "CONTENT_BLOCKED"
    if status in ("MOCK_CLAIMED", "MOCK_GENERATING", "MOCK_COMPLETED", "MOCK_FAILED"):
        result["mock"] = True
    if item.get("errorCode") and status in ("FAILED", "MOCK_FAILED", "SUBMISSION_UNKNOWN"):
        result["errorCode"] = item["errorCode"]
    # Operator diagnostics: stored metadata only, never raw Google payloads.
    if real:
        for key in ("interactionId", "requestId", "submissionStartedAt",
                    "submittedAt", "providerFailureObservedAt", "providerFinalStatus",
                    "providerErrorCode", "providerErrorCategory", "completedAt"):
            value = real.get(key)
            if isinstance(value, str) and len(value) <= 256:
                result[key] = value
    if (real or approval) and status not in ("COMPLETED", "FAILED") and GOOGLE_STATE_MACHINE_ARN:
        # Read-only reconciliation of Step Functions failures. Never issue a new
        # paid request or infer that a failed workflow was not charged.
        execution_name = (approval.get("executionName") or
                          "real-" + job["jobId"] + "-" + scene_id)
        arn = (GOOGLE_STATE_MACHINE_ARN.replace(":stateMachine:", ":execution:", 1)
               + ":" + execution_name)
        try:
            execution = STATES.describe_execution(executionArn=arn)
            if execution.get("status") in ("FAILED", "TIMED_OUT", "ABORTED"):
                result["status"] = "REVIEW_REQUIRED"
                result["errorCode"] = "WORKFLOW_" + execution["status"]
                result["failureCode"] = safe_execution_failure_code(arn)
                if real.get("errorCode"):
                    result["failureCode"] = real["errorCode"]
            elif execution.get("status") == "RUNNING":
                result["workflowStatus"] = "RUNNING"
        except ClientError as exc:
            code = exc.response.get("Error", {}).get("Code")
            if code == "ExecutionDoesNotExist":
                # Newly reserved executions may not be visible immediately.
                # After two minutes, surface a clear review-required problem
                # instead of displaying an indefinite REQUESTED state.
                submitted_at = approval.get("createdAt", "")
                try:
                    age_seconds = (datetime.now(timezone.utc) -
                        datetime.fromisoformat(submitted_at.replace("Z", "+00:00"))).total_seconds()
                except (ValueError, AttributeError, TypeError):
                    age_seconds = 0
                if age_seconds > 120:
                    result["status"] = "REVIEW_REQUIRED"
                    result["failureCode"] = "WORKFLOW_EXECUTION_NOT_FOUND"
                    result["workflowStatus"] = "NOT_FOUND"
            else:
                LOG.warning("Could not read real scene workflow status: %s", str(code)[:60])
                result["workflowStatus"] = "UNKNOWN"

    # Every failed scene returns a machine-readable reason when no retry
    # button is available; the frontend must not silently hide it.
    if (result["status"] in ("FAILED", "REVIEW_REQUIRED") and
            not result["retryAvailable"] and not content_blocked):
        if job.get("assembly"):
            result["retryBlockedReason"] = "ASSEMBLY_STARTED"
        elif attempt_number >= MAX_VIDEO_ATTEMPTS:
            result["retryBlockedReason"] = "MAX_ATTEMPTS_REACHED"
        elif result["status"] == "REVIEW_REQUIRED":
            result["retryBlockedReason"] = "WORKFLOW_REVIEW_REQUIRED"
        elif not confirmed_terminal:
            result["retryBlockedReason"] = "GOOGLE_FAILURE_NOT_CONFIRMED"
        else:
            result["retryBlockedReason"] = "RETRY_UNAVAILABLE"

    # Future real-provider stage may record MP4 metadata, but NEVER expose mock JSON as video.
    if status == "COMPLETED" and item.get("resultKey"):
        key = item["resultKey"]
        if key == f"videos/{job['jobId']}/{scene_id}.mp4":
            result["url"] = S3.generate_presigned_url(
                "get_object", Params={"Bucket": UPLOAD_BUCKET, "Key": key}, ExpiresIn=300)
            # Separate attachment link: a fresh status GET signs each download,
            # without restarting generation or affecting an existing video player.
            result["downloadUrl"] = S3.generate_presigned_url(
                "get_object", Params={
                    "Bucket": UPLOAD_BUCKET, "Key": key,
                    "ResponseContentDisposition": f'attachment; filename="afl-{scene_id}.mp4"',
                    "ResponseContentType": "video/mp4",
                }, ExpiresIn=300)
    return result


def video_status(job_id, scene_id=None):
    job = get_job(job_id)
    if not job:
        return response(404, {"error": "Job not found"})
    if scene_id:
        return response(200, {"jobId": job_id, "video": video_scene_public(job, scene_id)})
    return response(200, {"jobId": job_id, "videoGenerationMode": VIDEO_MODE,
                          "realVideoMode": REAL_VIDEO_MODE,
                          "scene1PaidApproved": REAL_VIDEO_MODE == "ENABLED",
                          "sequence": {k: v for k, v in job.get("videoSequence", {}).items()
                                       if k in ("status", "mode", "approvedAt")},
                          "paidScenes": {scene: REAL_VIDEO_MODE == "ENABLED" and not job.get("paidVideoApprovals", {}).get(scene) and not job.get("realVideos", {}).get(scene) for scene in VIDEO_SCENES},
                          "videos": {scene: video_scene_public(job, scene) for scene in VIDEO_SCENES},
                          "assembly": assembly_public(job),
                          "progress": overall_job_progress(job)})


def start_mock_video(job_id, scene_id, event):
    """Stage 4 is strictly mock-only. Named execution enforces once-per-scene."""
    if VIDEO_MODE != "MOCK_ONLY" or not VIDEO_STATE_MACHINE_ARN:
        return response(503, {"error": "Video mock integration is disabled"})
    headers = {str(k).lower(): str(v) for k, v in (event.get("headers") or {}).items()}
    token = headers.get("idempotency-key", "")
    if not IDEMPOTENCY_RE.fullmatch(token):
        return response(400, {"error": "Idempotency-Key required (12-128 characters)"})
    job = get_job(job_id)
    if not job:
        return response(404, {"error": "Job not found"})
    if any(job.get("scenes", {}).get(s, {}).get("status") != "COMPLETED"
           or not job.get("scenes", {}).get(s, {}).get("resultKey")
           for s in VIDEO_SCENES):
        return response(409, {"error": "Complete all three reference images before video testing"})
    scene = job.get("scenes", {}).get(scene_id, {})
    key = scene.get("resultKey")
    if scene.get("status") != "COMPLETED" or not isinstance(key, str) or not key.startswith(
            f"results/{job_id}/{scene_id}."):
        return response(409, {"error": "Complete the matching reference image first"})
    try:
        S3.head_object(Bucket=UPLOAD_BUCKET, Key=key)
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code") in ("404", "NoSuchKey", "NotFound"):
            return response(409, {"error": "Reference image has expired or is missing"})
        raise
    current = job.get("videos", {}).get(scene_id)
    if current:
        return response(200, {"jobId": job_id, "video": video_scene_public(job, scene_id),
                              "message": "Scene already requested; no new execution created"})
    if ADMISSION and ADMISSION.get_item(Key={"slotId": "GLOBAL_VIDEO_SLOT_0"}, ConsistentRead=True).get("Item"):
        return response(409, {"error": "Another mock scene is running. Try after it finishes."})
    # Stable per idempotency key, but a new explicit click can retry when an
    # earlier mock execution lost admission before creating a scene record.
    # The DynamoDB worker slot remains the hard guard against parallel work.
    token_hash = hashlib.sha256(token.encode()).hexdigest()[:16]
    execution_name = f"v-{job_id}-{scene_id}-{token_hash}"
    try:
        STATES.start_execution(
            stateMachineArn=VIDEO_STATE_MACHINE_ARN,
            name=execution_name,
            input=json.dumps({"jobId": job_id, "sceneId": scene_id}, separators=(",", ":")),
        )
    except STATES.exceptions.ExecutionAlreadyExists:
        return response(202, {"jobId": job_id, "sceneId": scene_id,
                              "status": "ALREADY_REQUESTED",
                              "message": "Same mock execution already submitted"})
    return response(202, {"jobId": job_id, "sceneId": scene_id,
                          "status": "MOCK_REQUESTED",
                          "message": "Mock execution started. No paid generation."})


def preview_video_prompt(job_id, scene_id):
    """No paid video API call. Resolve exact versioned prompt from private S3."""
    job = get_job(job_id)
    if not job:
        return response(404, {"error": "Job not found"})
    if not SCENARIO_ASSET_BUCKET:
        return response(503, {"error": "Prompt assets not configured"})
    result = render_scene(S3, SCENARIO_ASSET_BUCKET, job, scene_id)
    return response(200, result)



def failed_video_diagnostic(job_id, scene_id):
    """Read-only Google interaction lookup. No Step Functions or paid POST."""
    if not GOOGLE_WORKER_ARN:
        return response(503, {"error": "Google diagnostic worker unavailable"})
    job = get_job(job_id)
    if not job:
        return response(404, {"error": "Job not found"})
    record = job.get("realVideos", {}).get(scene_id, {})
    if (record.get("status") not in ("FAILED", "REVIEW_REQUIRED") or
            not job.get("paidVideoApprovals", {}).get(scene_id)):
        return response(409, {"error": "No failed paid attempt to inspect"})
    # Fallback survives expired or unavailable Google interactions. These are
    # allowlisted fields written by our own worker, never raw provider text.
    stored = {
        "status": "UNAVAILABLE",
        "source": "DYNAMODB",
        "recordedStatus": record.get("status", "UNKNOWN"),
        "recordedErrorCode": record.get("errorCode", "NOT_RECORDED"),
        "errorCategory": record.get("providerErrorCategory", "UNSPECIFIED"),
        "reason": "GOOGLE_LOOKUP_UNAVAILABLE",
        "paidGenerationStarted": False,
    }
    if record.get("providerErrorCode"):
        stored["errorCode"] = record["providerErrorCode"]
    for key in ("interactionId", "requestId", "submissionStartedAt", "submittedAt",
                "providerFailureObservedAt", "providerFinalStatus", "completedAt"):
        value = record.get(key)
        if isinstance(value, str) and len(value) <= 256:
            stored[key] = value
    try:
        invocation = LAMBDA.invoke(
            FunctionName=GOOGLE_WORKER_ARN,
            InvocationType="RequestResponse",
            Payload=json.dumps({"op": "diagnose_failed_interaction",
                                "jobId": job_id, "sceneId": scene_id}).encode(),
        )
        if invocation.get("FunctionError"):
            return response(200, {"jobId": job_id, "sceneId": scene_id,
                                  "diagnostic": {**stored, "reason": "DIAGNOSTIC_WORKER_FAILED"}})
        details = json.loads(invocation["Payload"].read())
        if not isinstance(details, dict) or details.get("status") not in (
                "READ_ONLY_DIAGNOSTIC", "UNAVAILABLE", "RECORDED_PROVIDER_FAILURE"):
            return response(200, {"jobId": job_id, "sceneId": scene_id,
                                  "diagnostic": {**stored, "reason": "INVALID_DIAGNOSTIC_RESPONSE"}})
        return response(200, {"jobId": job_id, "sceneId": scene_id,
                              "diagnostic": details})
    except Exception:
        LOG.exception("Read-only Google failure diagnostic unavailable")
        return response(200, {"jobId": job_id, "sceneId": scene_id,
                              "diagnostic": stored})


def paid_admission_condition(names, values):
    """Atomic fence for new paid work; never use for accepted-result writes."""
    names.update({"#jobState": "status", "#fenceSeq": "videoSequence",
                  "#fenceState": "status", "#fenceVideos": "realVideos",
                  "#fenceApprovals": "paidVideoApprovals"})
    values.update({":fenceComplete": "COMPLETED", ":fenceBlocked": "BLOCKED",
                   ":fenceFailed": "FAILED", ":fenceLimit": MAX_VIDEO_ATTEMPTS,
                   ":fenceP1": "failed", ":fenceP2": "cancelled",
                   ":fenceP3": "incomplete", ":fenceP4": "budget_exceeded"})
    terms = ["#jobState = :fenceComplete", "attribute_not_exists(assembly)",
             "(attribute_not_exists(#fenceSeq) OR #fenceSeq.#fenceState <> :fenceBlocked)"]
    for i, scene in enumerate(VIDEO_SCENES):
        key = f"#fenceScene{i}"
        names[key] = scene
        video = f"#fenceVideos.{key}"
        approval = f"#fenceApprovals.{key}"
        terms.append(f"(attribute_not_exists({video}.#fenceState) OR "
                     f"{video}.#fenceState <> :fenceFailed OR "
                     f"attribute_not_exists({video}.providerFinalStatus) OR "
                     f"NOT ({video}.providerFinalStatus IN (:fenceP1, :fenceP2, :fenceP3, :fenceP4)) OR "
                     f"attribute_not_exists({approval}.attemptNumber) OR "
                     f"{approval}.attemptNumber < :fenceLimit)")
    return " AND ".join(terms)


def paid_admission_update(**kwargs):
    """Attach the terminal fence to the same conditional reservation write."""
    names = kwargs.setdefault("ExpressionAttributeNames", {})
    values = kwargs.setdefault("ExpressionAttributeValues", {})
    kwargs["ConditionExpression"] = (
        "(" + kwargs["ConditionExpression"] + ") AND " + paid_admission_condition(names, values))
    return DDB.update_item(**kwargs)


def start_real_scene(job_id, scene_id, event):
    """Explicit, atomic, one-attempt-per-scene paid submission for this job."""
    if REAL_VIDEO_MODE != "ENABLED" or not GOOGLE_STATE_MACHINE_ARN:
        return response(503, {"status": "PAID_GENERATION_DISABLED"})
    if scene_id not in VIDEO_SCENES:
        return response(404, {"error": "Unknown scene"})
    data = body_json(event)
    if data != {"confirmPaidScene": scene_id}:
        return response(400, {"error": "Explicit confirmation for this paid scene required"})
    headers = {str(k).lower(): str(v) for k, v in (event.get("headers") or {}).items()}
    token = headers.get("idempotency-key", "")
    if not IDEMPOTENCY_RE.fullmatch(token):
        return response(400, {"error": "Idempotency-Key required (12-128 characters)"})
    job = get_job(job_id)
    if not job:
        return response(404, {"error": "Job not found"})
    if definitive_failure(job):
        return response(409, {"status": "JOB_TERMINAL_FAILED",
                              "error": "This job has permanently ended"})
    if job.get("paidVideoApprovals", {}).get(scene_id) or job.get("realVideos", {}).get(scene_id):
        return response(409, {"error": "This scene already has a paid request; check status, do not retry"})
    if any(job.get("scenes", {}).get(scene, {}).get("status") != "COMPLETED"
           or not job.get("scenes", {}).get(scene, {}).get("resultKey")
           for scene in VIDEO_SCENES):
        return response(409, {"error": "All three reference images must be complete"})
    # Server-side sequencing guard: a client cannot bypass the one-at-a-time
    # contract by POSTing scene2 or scene3 early (or from another browser).
    # Only a real, completed, persisted MP4 from each previous scene unlocks
    # the next initial paid submission. Existing failed-scene retries are
    # handled separately and never discard earlier successful MP4s.
    for previous in VIDEO_SCENES[:VIDEO_SCENES.index(scene_id)]:
        prior = job.get("realVideos", {}).get(previous, {})
        expected = f"videos/{job_id}/{previous}.mp4"
        if prior.get("status") != "COMPLETED" or prior.get("resultKey") != expected:
            return response(409, {"error": f"{previous} must complete before {scene_id} starts",
                                  "status": "PREVIOUS_VIDEO_NOT_COMPLETED",
                                  "waitingFor": previous})
        try:
            obj = S3.head_object(Bucket=UPLOAD_BUCKET, Key=expected)
            if obj.get("ContentLength", 0) < 128:
                return response(409, {"error": f"{previous} MP4 is empty",
                                      "status": "PREVIOUS_VIDEO_NOT_VERIFIED"})
        except ClientError:
            return response(409, {"error": f"{previous} MP4 is missing",
                                  "status": "PREVIOUS_VIDEO_NOT_VERIFIED"})
    source = job["scenes"][scene_id]["resultKey"]
    if not re.fullmatch(r"results/" + re.escape(job_id) + "/" + scene_id + r"\.(png|jpg|jpeg|webp)", source):
        return response(409, {"error": "Unexpected reference image key"})
    try:
        S3.head_object(Bucket=UPLOAD_BUCKET, Key=source)
    except ClientError:
        return response(409, {"error": "Reference image missing or expired"})
    name = "real-" + job_id + "-" + scene_id
    # Ensure the map exists. No paid request is submitted by this initialisation.
    DDB.update_item(
        Key={"jobId": job_id},
        UpdateExpression="SET paidVideoApprovals = if_not_exists(paidVideoApprovals, :empty)",
        ConditionExpression="attribute_exists(jobId)",
        ExpressionAttributeValues={":empty": {}},
    )
    # Reserve the scene atomically BEFORE starting the workflow. An ambiguous
    # Step Functions response never authorises a second chargeable attempt.
    try:
        paid_admission_update(
            Key={"jobId": job_id},
            UpdateExpression="SET paidVideoApprovals.#scene = :approval",
            ConditionExpression=("attribute_exists(jobId) AND attribute_not_exists(paidVideoApprovals.#scene) "
                                 "AND attribute_not_exists(realVideos.#scene) "
                                 "AND (attribute_not_exists(videoSequence) OR videoSequence.#seqStatus <> :blocked)"),
            ExpressionAttributeNames={"#scene": scene_id, "#seqStatus": "status"},
            ExpressionAttributeValues={":blocked": "BLOCKED", ":approval": {
                "status": "REQUESTED", "executionName": name,
                "createdAt": datetime.now(timezone.utc).isoformat(),
                "requestFingerprint": hashlib.sha256(token.encode()).hexdigest(),
            }},
        )
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code") == "ConditionalCheckFailedException":
            return response(409, {"error": "This scene already has a paid request"})
        raise
    try:
        STATES.start_execution(
            stateMachineArn=GOOGLE_STATE_MACHINE_ARN, name=name,
            input=json.dumps({"jobId": job_id, "sceneId": scene_id}, separators=(",", ":")),
        )
    except STATES.exceptions.ExecutionAlreadyExists:
        return response(202, {"status": "ALREADY_REQUESTED", "sceneId": scene_id})
    except Exception:
        LOG.exception("Paid workflow handoff uncertain for scene %s", scene_id)
        return response(503, {"status": "SUBMISSION_STATUS_UNKNOWN",
                              "error": "Please check status; do not retry this scene"})
    return response(202, {"status": "REAL_VIDEO_REQUESTED", "sceneId": scene_id})




def start_video_sequence(job_id, event):
    """One explicit paid consent authorises three ORIGINAL scenes in order.

    The browser submits this once. Google terminal-success events advance the
    sequence on AWS; no paid status GET and no browser timer starts a scene.
    Failed scenes still require a separately confirmed paid manual retry.
    """
    if REAL_VIDEO_MODE != "ENABLED" or not GOOGLE_STATE_MACHINE_ARN:
        return response(503, {"status": "PAID_GENERATION_DISABLED"})
    if body_json(event) != {"confirmPaidSequence": True}:
        return response(400, {"error": "Explicit confirmation of three sequential paid scenes required"})
    headers = {str(k).lower(): str(v) for k, v in (event.get("headers") or {}).items()}
    token = headers.get("idempotency-key", "")
    if not IDEMPOTENCY_RE.fullmatch(token):
        return response(400, {"error": "Idempotency-Key required (12-128 characters)"})
    job = get_job(job_id)
    if not job:
        return response(404, {"error": "Job not found"})
    if definitive_failure(job):
        return response(409, {"status": "JOB_TERMINAL_FAILED",
                              "error": "This job has permanently ended"})
    if job.get("assembly"):
        return response(409, {"error": "Final assembly already started"})
    if any(job.get("scenes", {}).get(scene, {}).get("status") != "COMPLETED"
           or not job.get("scenes", {}).get(scene, {}).get("resultKey")
           for scene in VIDEO_SCENES):
        return response(409, {"error": "All three reference images must be complete"})
    existing_sequence = job.get("videoSequence")
    if existing_sequence and existing_sequence.get("status") != "APPROVED":
        return response(409, {"status": "SEQUENCE_NEEDS_REVIEW",
                              "error": "Existing paid sequence cannot be resumed automatically"})
    if not existing_sequence:
        try:
            paid_admission_update(
                Key={"jobId": job_id},
                # The manual approval activates the same AWS watchdog and
                # recovery path used by jobs approved during creation.
                UpdateExpression="SET videoSequence = :approval, autoVideoConsent = :consent",
                ConditionExpression="attribute_exists(jobId) AND attribute_not_exists(videoSequence)",
                ExpressionAttributeValues={":approval": {
                    "status": "APPROVED", "mode": "AWS_EVENT_DRIVEN",
                    "approvedAt": datetime.now(timezone.utc).isoformat(),
                    "requestFingerprint": hashlib.sha256(token.encode()).hexdigest(),
                }, ":consent": True},
            )
        except ClientError as exc:
            if exc.response.get("Error", {}).get("Code") != "ConditionalCheckFailedException":
                raise
            # Another request won the approval race. Reconcile its consent
            # without triggering any already-reserved paid scene.
            latest = get_job(job_id)
            if not latest or latest.get("videoSequence", {}).get("status") != "APPROVED":
                return response(409, {"status": "SEQUENCE_NEEDS_REVIEW"})
            job = latest
    # Reuse the existing per-scene atomic reservation and named SFN execution.
    # A previously successful Scene 1/2 may be reused without paying again.
    # Resume at the FIRST missing scene, never skip a failed/in-flight scene.
    for scene in VIDEO_SCENES:
        record = job.get("realVideos", {}).get(scene, {})
        if record or job.get("paidVideoApprovals", {}).get(scene):
            if record.get("status") == "COMPLETED" and record.get("resultKey") == f"videos/{job_id}/{scene}.mp4":
                continue
            break
        result = start_real_scene(job_id, scene, {
            "body": json.dumps({"confirmPaidScene": scene}),
            "headers": {"Idempotency-Key": "seq-" + job_id + "-" + scene},
        })
        if result["statusCode"] != 202:
            return response(503, {"status": "SEQUENCE_HANDOFF_NEEDS_REVIEW",
                                  "error": "Check existing scene status; never resubmit automatically"})
        break
    return response(202, {"status": "ALREADY_APPROVED" if existing_sequence else "SEQUENCE_APPROVED",
                          "jobId": job_id,
                          "sequence": {"status": "APPROVED", "mode": "AWS_EVENT_DRIVEN"}})


def image_sequence_event(event):
    """Advance only consented jobs with three successfully finished images.

    Uses the existing atomic paid-video reservations; retries of this AWS event
    cannot create another paid Google attempt.
    """
    detail = event.get("detail") or {}
    if (event.get("source") != "aws.states" or
            event.get("detail-type") != "Step Functions Execution Status Change" or
            detail.get("status") != "SUCCEEDED" or
            detail.get("stateMachineArn") != IMAGE_STATE_MACHINE_ARN):
        return {"status": "IGNORED"}
    arn = detail.get("executionArn", "")
    prefix = IMAGE_STATE_MACHINE_ARN.replace(":stateMachine:", ":execution:", 1) + ":"
    if not isinstance(arn, str) or not arn.startswith(prefix):
        return {"status": "IGNORED"}
    job_id = arn[len(prefix):]
    if not JOB_RE.fullmatch(job_id):
        return {"status": "IGNORED"}
    job = get_job(job_id)
    if not job or job.get("autoVideoConsent") is not True or definitive_failure(job):
        return {"status": "IGNORED_NOT_AUTHORISED"}
    if job.get("status") != "COMPLETED" or any(
            job.get("scenes", {}).get(scene, {}).get("status") != "COMPLETED"
            for scene in VIDEO_SCENES):
        return {"status": "IGNORED_IMAGES_NOT_COMPLETE"}
    result = start_video_sequence(job_id, {
        "body": json.dumps({"confirmPaidSequence": True}),
        "headers": {"Idempotency-Key": "seq-" + job_id + "-image-complete"},
    })
    status = json.loads(result["body"]).get("status", "UNKNOWN")
    if result["statusCode"] != 202:
        raise RuntimeError("Authorised image-to-video handoff needs review: " + status)
    return {"status": status, "jobId": job_id}


def video_sequence_event(event):
    """EventBridge only: advance after the existing Step Functions execution SUCCEEDED.

    The Google worker must have durably persisted a COMPLETED real MP4.
    Workflow success for a Google FAILED result is deliberately ignored.
    EventBridge duplicates are harmless because start_real_scene atomically
    reserves each original paid scene exactly once.
    """
    detail = event.get("detail") or {}
    if (event.get("source") != "aws.states" or
            event.get("detail-type") != "Step Functions Execution Status Change" or
            detail.get("status") != "SUCCEEDED" or
            detail.get("stateMachineArn") != GOOGLE_STATE_MACHINE_ARN):
        return {"status": "IGNORED"}
    arn = detail.get("executionArn", "")
    if not isinstance(arn, str):
        return {"status": "IGNORED"}
    expected_prefix = GOOGLE_STATE_MACHINE_ARN.replace(":stateMachine:", ":execution:", 1) + ":"
    if not arn.startswith(expected_prefix):
        return {"status": "IGNORED"}
    name = arn[len(expected_prefix):]
    match = re.fullmatch(r"real-([0-9a-f]{32})-(scene[123])(?:-r(?:[2-9]|10))?", name)
    if not match:
        return {"status": "IGNORED"}
    job_id, scene_id = match.groups()
    job = get_job(job_id)
    if (not job or definitive_failure(job)
            or job.get("videoSequence", {}).get("status") != "APPROVED"
            or (scene_id != "scene3" and job.get("assembly"))):
        return {"status": "IGNORED_NO_SEQUENCE"}
    approval = job.get("paidVideoApprovals", {}).get(scene_id, {})
    if approval.get("executionName") != name:
        return {"status": "IGNORED_SUPERSEDED_ATTEMPT"}
    video = job.get("realVideos", {}).get(scene_id, {})
    key = f"videos/{job_id}/{scene_id}.mp4"
    if video.get("status") != "COMPLETED" or video.get("resultKey") != key:
        return {"status": "WAITING_FOR_MANUAL_RETRY_OR_REVIEW"}
    # The completed MP4 must be durable before any downstream handoff.
    object_head = S3.head_object(Bucket=UPLOAD_BUCKET, Key=key)
    if object_head.get("ContentLength", 0) < 128:
        raise RuntimeError("Completed scene MP4 not yet verifiable")
    if scene_id == "scene3":
        # Final assembly does not submit paid Google requests. Reuse the existing
        # atomic DynamoDB reservation and stable final-{jobId} execution.
        # start_assembly independently verifies all three real MP4s in S3.
        result = start_assembly(job_id)
        body = json.loads(result["body"])
        if result["statusCode"] == 202:
            return {"status": "ASSEMBLY_REQUESTED" if body.get("status") == "QUEUED"
                    else "ASSEMBLY_ALREADY_REQUESTED"}
        if result["statusCode"] == 200:
            return {"status": "ASSEMBLY_ALREADY_REQUESTED"}
        if body.get("status") == "HANDOFF_UNKNOWN":
            return {"status": "ASSEMBLY_HANDOFF_NEEDS_REVIEW"}
        # Transiently missing preceding MP4s may be retried by EventBridge;
        # neither retries nor duplicate events can reserve another assembly.
        raise RuntimeError("Completed video assembly preflight not ready")
    next_scene = VIDEO_SCENES[VIDEO_SCENES.index(scene_id) + 1]
    if (job.get("paidVideoApprovals", {}).get(next_scene) or
            job.get("realVideos", {}).get(next_scene)):
        # Reservation can exist when StartExecution's response was lost.
        # Never treat a DynamoDB flag alone as proof Google generation began.
        next_approval = job.get("paidVideoApprovals", {}).get(next_scene, {})
        execution_name = next_approval.get("executionName")
        if not isinstance(execution_name, str):
            return {"status": "NEXT_SCENE_HANDOFF_NEEDS_REVIEW", "sceneId": next_scene}
        execution_arn = (GOOGLE_STATE_MACHINE_ARN.replace(":stateMachine:", ":execution:", 1)
                         + ":" + execution_name)
        try:
            execution = STATES.describe_execution(executionArn=execution_arn)
        except ClientError as exc:
            if exc.response.get("Error", {}).get("Code") == "ExecutionDoesNotExist":
                LOG.error("Video sequence next scene reserved but workflow absent: %s", next_scene)
                return {"status": "NEXT_SCENE_HANDOFF_NEEDS_REVIEW", "sceneId": next_scene}
            raise
        if execution.get("status") not in ("RUNNING", "SUCCEEDED"):
            return {"status": "NEXT_SCENE_HANDOFF_NEEDS_REVIEW", "sceneId": next_scene}
        return {"status": "ALREADY_STARTED", "sceneId": next_scene}
    result = start_real_scene(job_id, next_scene, {
        "body": json.dumps({"confirmPaidScene": next_scene}),
        "headers": {"Idempotency-Key": f"seq-{job_id}-{next_scene}"},
    })
    if result["statusCode"] == 202:
        LOG.info("Server-side video sequence advanced %s to %s", scene_id, next_scene)
        return {"status": "NEXT_SCENE_REQUESTED", "sceneId": next_scene}
    # An atomic concurrent reservation may win, or the Step Functions start
    # response may be lost after DynamoDB is reserved. Do not claim success
    # without checking the named workflow. Never repeat the paid POST.
    refreshed = get_job(job_id)
    if refreshed and refreshed.get("paidVideoApprovals", {}).get(next_scene):
        next_name = refreshed["paidVideoApprovals"][next_scene].get("executionName")
        if isinstance(next_name, str):
            arn = (GOOGLE_STATE_MACHINE_ARN.replace(":stateMachine:", ":execution:", 1)
                   + ":" + next_name)
            try:
                found = STATES.describe_execution(executionArn=arn)
            except ClientError as exc:
                if exc.response.get("Error", {}).get("Code") == "ExecutionDoesNotExist":
                    LOG.error("Video handoff reserved but execution not found for %s", next_scene)
                    return {"status": "NEXT_SCENE_HANDOFF_NEEDS_REVIEW", "sceneId": next_scene}
                raise
            if found.get("status") in ("RUNNING", "SUCCEEDED"):
                return {"status": "ALREADY_STARTED", "sceneId": next_scene}
    return {"status": "NEXT_SCENE_HANDOFF_NEEDS_REVIEW", "sceneId": next_scene}


def retry_failed_real_scene(job_id, scene_id, event):
    """User-confirmed, scene-specific new paid attempt after terminal failure.

    Preserve the other two scenes and all completed reference images.
    A conditional DynamoDB replacement archives the previous attempt and
    prevents duplicate/concurrent retries.
    """
    if REAL_VIDEO_MODE != "ENABLED" or not GOOGLE_STATE_MACHINE_ARN:
        return response(503, {"status": "PAID_GENERATION_DISABLED"})
    if scene_id not in VIDEO_SCENES:
        return response(404, {"error": "Unknown scene"})
    if body_json(event) != {"confirmRetryScene": scene_id}:
        return response(400, {"error": "Explicit paid retry confirmation required"})
    headers = {str(k).lower(): str(v) for k, v in (event.get("headers") or {}).items()}
    token = headers.get("idempotency-key", "")
    if not IDEMPOTENCY_RE.fullmatch(token):
        return response(400, {"error": "Idempotency-Key required (12-128 characters)"})
    fingerprint = hashlib.sha256(token.encode()).hexdigest()
    job = get_job(job_id)
    if not job:
        return response(404, {"error": "Job not found"})
    if definitive_failure(job):
        return response(409, {"status": "JOB_TERMINAL_FAILED",
                              "error": "This job has permanently ended"})
    approval = job.get("paidVideoApprovals", {}).get(scene_id, {})
    current = job.get("realVideos", {}).get(scene_id, {})
    # Replaying the same API request cannot create a third attempt, including
    # when the first response was lost after Step Functions start_execution.
    if (approval.get("attemptNumber", 1) > 1
            and approval.get("requestFingerprint") == fingerprint):
        return response(202, {"status": "ALREADY_REQUESTED", "sceneId": scene_id})
    attempt = int(approval.get("attemptNumber", 1))
    if (current.get("status") != "FAILED"
            or current.get("providerFinalStatus") not in (
                "failed", "cancelled", "incomplete", "budget_exceeded")
            or attempt >= MAX_VIDEO_ATTEMPTS or job.get("assembly")):
        return response(409, {"error": "Only confirmed failed scenes may be retried (maximum 10 paid attempts)"})
    old_name = approval.get("executionName")
    if not isinstance(old_name, str) or not re.fullmatch(
            r"real-" + re.escape(job_id) + "-" + scene_id + r"(?:-r(?:[2-9]|10))?", old_name):
        return response(409, {"error": "Original video workflow ownership invalid"})
    old_request = current.get("requestId")
    if old_request != old_name:
        return response(409, {"error": "Original video attempt requires reconciliation"})
    # The original workflow must have fully stopped before we replace its
    # attempt record: it may otherwise still be running Finalize.
    old_arn = GOOGLE_STATE_MACHINE_ARN.replace(":stateMachine:", ":execution:", 1) + ":" + old_name
    try:
        execution = STATES.describe_execution(executionArn=old_arn)
    except ClientError:
        return response(409, {"error": "Original workflow status unavailable; do not retry"})
    if execution.get("status") != "SUCCEEDED":
        return response(409, {"error": "Original video workflow not safely completed"})
    if any(job.get("scenes", {}).get(scene, {}).get("status") != "COMPLETED"
           for scene in VIDEO_SCENES):
        return response(409, {"error": "Reference images must remain completed"})
    original_key = current.get("sourceImageKey")
    if original_key != job.get("scenes", {}).get(scene_id, {}).get("resultKey"):
        return response(409, {"error": "Reference image changed since original generation"})
    try:
        S3.head_object(Bucket=UPLOAD_BUCKET, Key=original_key)
    except ClientError:
        return response(409, {"error": "Reference image missing or expired"})
    new_attempt = attempt + 1
    name = f"real-{job_id}-{scene_id}-r{new_attempt}"
    previous = list(approval.get("history", []))
    if len(previous) >= MAX_VIDEO_ATTEMPTS - 1:
        return response(409, {"error": "Video retry history limit reached"})
    # Keep the previous provider interaction ID, failure reason and timestamps
    # for operator audit; never erase successful videos in other scene keys.
    previous.append({"approval": {k: approval.get(k) for k in (
        "executionName", "createdAt", "requestFingerprint", "attemptNumber")},
        "video": current})
    next_approval = {
        "status": "REQUESTED", "executionName": name,
        "attemptNumber": new_attempt, "createdAt": datetime.now(timezone.utc).isoformat(),
        "requestFingerprint": fingerprint, "history": previous,
    }
    try:
        paid_admission_update(
            Key={"jobId": job_id},
            UpdateExpression="SET paidVideoApprovals.#scene = :approval REMOVE realVideos.#scene",
            ConditionExpression=(
                "attribute_exists(jobId) AND realVideos.#scene.#status = :failed "
                "AND realVideos.#scene.requestId = :request "
                "AND paidVideoApprovals.#scene.executionName = :oldname "
                "AND (attribute_not_exists(videoSequence) OR videoSequence.#seqStatus <> :blocked)"
            ),
            ExpressionAttributeNames={"#scene": scene_id, "#status": "status",
                                      "#seqStatus": "status"},
            ExpressionAttributeValues={
                ":approval": next_approval, ":failed": "FAILED",
                ":request": old_request, ":oldname": old_name,
                ":blocked": "BLOCKED",
            },
        )
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code") == "ConditionalCheckFailedException":
            return response(409, {"error": "Scene already retried or changed; refresh status"})
        raise
    # The reservation is permanent if handoff is uncertain. Do not make a
    # second paid workflow invocation merely because this API call timed out.
    try:
        STATES.start_execution(
            stateMachineArn=GOOGLE_STATE_MACHINE_ARN, name=name,
            input=json.dumps({"jobId": job_id, "sceneId": scene_id}, separators=(",", ":")),
        )
    except STATES.exceptions.ExecutionAlreadyExists:
        return response(202, {"status": "ALREADY_REQUESTED", "sceneId": scene_id})
    except Exception:
        LOG.exception("Paid retry handoff uncertain for %s", scene_id)
        return response(503, {"status": "SUBMISSION_STATUS_UNKNOWN",
                              "error": "Check existing scene; do not resubmit"})
    return response(202, {"status": "REAL_VIDEO_RETRY_REQUESTED",
                          "sceneId": scene_id, "attemptNumber": new_attempt})


def scene1_preflight(job_id):
    """Read-only validation of Scene 1 S3 image and Google payload."""
    if not GOOGLE_WORKER_ARN:
        return response(503, {"status": "NOT_CONFIGURED", "paidGenerationEnabled": False})
    if not get_job(job_id):
        return response(404, {"error": "Job not found"})
    result = LAMBDA.invoke(
        FunctionName=GOOGLE_WORKER_ARN,
        InvocationType="RequestResponse",
        Payload=json.dumps({"op": "scene_preflight", "jobId": job_id,
                            "sceneId": "scene1", "requestId": "freepreflight"}).encode(),
    )
    if result.get("FunctionError"):
        return response(409, {"status": "PREFLIGHT_FAILED",
                              "error": "Scene 1 image or prompt validation failed",
                              "paidGenerationEnabled": False})
    data = json.loads(result["Payload"].read())
    if data.get("status") != "READY" or data.get("googleSubmissionMade") is not False:
        return response(502, {"status": "PREFLIGHT_FAILED", "paidGenerationEnabled": False})
    return response(200, data)


def paid_google_connectivity_check():
    """Free WIF connectivity check for the *actual paid-video* worker."""
    if not GOOGLE_WORKER_ARN:
        return response(503, {"status": "NOT_CONFIGURED", "errorCode": "GOOGLE_WORKER_UNAVAILABLE"})
    try:
        invocation = LAMBDA.invoke(
            FunctionName=GOOGLE_WORKER_ARN,
            InvocationType="RequestResponse",
            Payload=json.dumps({"op": "auth_check"}).encode(),
        )
        if invocation.get("FunctionError"):
            return response(502, {"status": "AUTHENTICATION_FAILED",
                                  "errorCode": "GOOGLE_WORKER_RUNTIME_ERROR"})
        result = json.loads(invocation["Payload"].read())
    except (ClientError, ValueError, TypeError):
        LOG.exception("Paid Google connection check could not complete")
        return response(502, {"status": "AUTHENTICATION_FAILED",
                              "errorCode": "GOOGLE_WORKER_CONNECTIVITY_ERROR"})
    if result.get("status") != "AUTHENTICATED":
        return response(502, {"status": "AUTHENTICATION_FAILED",
                              "errorCode": result.get("errorCode", "GOOGLE_AUTH_ERROR")})
    return response(200, {"status": "AUTHENTICATED", "videoGenerationEnabled": False,
                          "paidGenerationTriggered": False})


def google_auth_check():
    """Keyless Google authentication test; never starts a model job."""
    if not VIDEO_WORKER_ARN:
        return response(503, {"status": "NOT_CONFIGURED", "videoGenerationEnabled": False})
    invocation = LAMBDA.invoke(
        FunctionName=VIDEO_WORKER_ARN,
        InvocationType="RequestResponse",
        Payload=json.dumps({"op": "auth_check"}).encode(),
    )
    if invocation.get("FunctionError"):
        # Lambda may have failed before the worker's safe exception handler ran,
        # e.g. an import error during cold start. Only expose an allowlisted
        # runtime error category, not Lambda's raw error message or stack trace.
        try:
            failure = json.loads(invocation["Payload"].read())
        except (ValueError, TypeError):
            failure = {}
        runtime_type = failure.get("errorType", "") if isinstance(failure, dict) else ""
        if runtime_type in {"Runtime.ImportModuleError", "Runtime.UserCodeSyntaxError"}:
            # The module name is public package metadata, not a credential.
            # Extract only a constrained Python identifier from the Lambda
            # runtime error, never return the raw message or traceback.
            module_match = re.search(
                r"No module named ['\\\"]([A-Za-z_][A-Za-z0-9_.]{0,100})['\\\"]",
                failure.get("errorMessage", "") if isinstance(failure, dict) else "",
            )
            code = ("VIDEO_WORKER_MISSING_MODULE_" + module_match.group(1)
                    if module_match else "VIDEO_WORKER_IMPORT_ERROR")
        elif runtime_type in {"Runtime.ExitError", "Runtime.OutOfMemory", "Runtime.Unknown"}:
            code = "VIDEO_WORKER_RUNTIME_EXIT"
        elif runtime_type in {"TaskTimedOut", "TimeoutError"}:
            code = "VIDEO_WORKER_TIMEOUT"
        else:
            code = "VIDEO_WORKER_INVOCATION_ERROR"
        LOG.warning("Google auth probe runtime failure code=%s type=%s", code, runtime_type[:80])
        return response(502, {
            "status": "AUTHENTICATION_FAILED",
            "videoGenerationEnabled": False,
            "errorCode": code,
            "message": "Video worker failed before completing Google authentication",
        })
    result = json.loads(invocation["Payload"].read())
    if result.get("status") != "AUTHENTICATED":
        return response(502, {
            "status": "AUTHENTICATION_FAILED",
            "errorCode": result.get("errorCode", "GOOGLE_AUTH_ERROR"),
            "videoGenerationEnabled": False,
        })
    return response(200, {"status": "AUTHENTICATED", "videoGenerationEnabled": False})



RECOVERY_REASON_RE = re.compile(
    r"^(?:REVIEW_[A-Z0-9_]{3,64}|NEXT_SCENE_HANDOFF_NEEDS_REVIEW|ASSEMBLY_HANDOFF_NEEDS_REVIEW)$"
)


def record_recovery_issue(event):
    """Persist a bounded, deduplicated review incident; never mutate job status.

    Only IAM-authorised direct Lambda callers can reach this internal operation.
    Recovery records do not approve, launch or retry paid Google work.
    """
    job_id = event.get("jobId")
    reason = event.get("reason")
    if (not isinstance(job_id, str) or not JOB_RE.fullmatch(job_id)
            or not isinstance(reason, str) or not RECOVERY_REASON_RE.fullmatch(reason)):
        return {"status": "INVALID_RECOVERY_ISSUE"}
    occurred_at = datetime.now(timezone.utc).isoformat()
    issue = {"reason": reason, "status": "NEEDS_REVIEW", "firstDetectedAt": occurred_at}
    try:
        DDB.update_item(
            Key={"jobId": job_id},
            UpdateExpression=(
                "SET recoveryIssueCodes = list_append(if_not_exists(recoveryIssueCodes, :empty), :codes), "
                "recoveryIssues = list_append(if_not_exists(recoveryIssues, :empty), :issues)"
            ),
            ConditionExpression=(
                "attribute_exists(jobId) AND "
                "(attribute_not_exists(recoveryIssueCodes) OR NOT contains(recoveryIssueCodes, :reason))"
            ),
            ExpressionAttributeValues={
                ":empty": [], ":codes": [reason], ":issues": [issue], ":reason": reason,
            },
        )
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code") != "ConditionalCheckFailedException":
            raise
        # A missing job and a duplicate review event must not be confused.
        existing = get_job(job_id)
        if not existing:
            return {"status": "RECOVERY_JOB_MISSING"}
        if reason in (existing.get("recoveryIssueCodes") or []):
            return {"status": "RECOVERY_ISSUE_ALREADY_RECORDED"}
        raise RuntimeError("Could not persist recovery issue after concurrent job update")
    LOG.error("RECOVERY_ISSUE_RECORDED jobId=%s reason=%s", job_id, reason)
    return {"status": "RECOVERY_ISSUE_RECORDED"}


# Native redrive is allowed only for an explicitly verified post-Submit
# execution. Wait beyond the deployed worker's 300-second Lambda timeout
# so an old in-flight invocation cannot compete with a recovered poll.
POLL_REDRIVE_SETTLE_SECONDS = 360


def approved_poll_redrive_definition(definition):
    """Fail closed on historical ASL drift; the resumed suffix cannot Submit."""
    if not isinstance(definition, dict) or not GOOGLE_WORKER_ARN:
        return False
    states = definition.get("States")
    if not isinstance(states, dict) or set(states) != {
            "PaidGate", "Claim", "Submit", "WaitForVideo", "PollVideo",
            "InspectVideo", "Finalize", "UnexpectedStatus"}:
        return False
    def task(op, **extra):
        return {"Type": "Task", "Resource": "arn:aws:states:::lambda:invoke",
                "Parameters": {"FunctionName": GOOGLE_WORKER_ARN, "Payload": {
                    "op": op, "jobId.$": "$.jobId", "sceneId.$": "$.sceneId",
                    "requestId.$": "$$.Execution.Name"}}, **extra}
    expected = {
        "Submit": task("submit", ResultPath="$.submit", Next="WaitForVideo"),
        "WaitForVideo": {"Type": "Wait", "Seconds": 20, "Next": "PollVideo"},
        "PollVideo": task("poll", ResultPath="$.polled", Retry=[{
            "ErrorEquals": ["States.TaskFailed"], "IntervalSeconds": 10,
            "MaxAttempts": 3, "BackoffRate": 2}], Next="InspectVideo"),
        "InspectVideo": {"Type": "Choice", "Choices": [
            {"Variable": "$.polled.Payload.status", "StringEquals": value, "Next": target}
            for value, target in (("WAITING", "WaitForVideo"),
                                  ("COMPLETED", "Finalize"), ("FAILED", "Finalize"))],
            "Default": "UnexpectedStatus"},
        "Finalize": task("finalize", End=True),
        "UnexpectedStatus": {"Type": "Fail", "Error": "UnexpectedGoogleStatus",
                             "Cause": "Manual reconciliation is required. Do not resubmit."},
    }
    return (set(definition) <= {"Comment", "StartAt", "TimeoutSeconds", "States"}
            and definition.get("StartAt") == "PaidGate"
            and definition.get("TimeoutSeconds") == 3600
            and all(states.get(name) == state for name, state in expected.items()))


def approved_poll_redrive_history(history):
    """One complete bounded reverse history; no raw execution data needed."""
    if history.get("nextToken"):
        return False
    events = history.get("events") or []
    if not events or events[0].get("type") != "ExecutionFailed":
        return False
    ids = [e.get("id") for e in events]
    if any(type(i) is not int for i in ids) or ids != list(range(ids[0], 0, -1)):
        return False
    if events[-1].get("type") != "ExecutionStarted":
        return False
    if any(e.get("type") == "ExecutionRedriven" for e in events):
        return False
    last_entered = next((e for e in events if str(e.get("type", "")).endswith("StateEntered")), {})
    if (last_entered.get("type") != "TaskStateEntered"
            or last_entered.get("stateEnteredEventDetails", {}).get("name") != "PollVideo"):
        return False
    submit_exits = [e for e in events if e.get("type") == "TaskStateExited"
                    and e.get("stateExitedEventDetails", {}).get("name") == "Submit"]
    return (len(submit_exits) == 1
            and submit_exits[0]["id"] < last_entered["id"])


def recover_existing_google_interaction(event):
    """IAM-internal, one native redrive of a proven failed poll. Never StartExecution."""
    job_id, scene, owner = (event.get(k) for k in ("jobId", "sceneId", "requestId"))
    review = {"status": "RECOVERY_REDRIVE_REVIEW"}
    if (not isinstance(job_id, str) or not JOB_RE.fullmatch(job_id)
            or scene not in VIDEO_SCENES or not isinstance(owner, str)
            or not re.fullmatch(rf"real-{job_id}-{scene}(?:-r(?:[2-9]|10))?", owner)
            or not GOOGLE_STATE_MACHINE_ARN or REAL_VIDEO_MODE != "ENABLED"):
        return review
    job = get_job(job_id)
    if (not job or job.get("status") != "COMPLETED"
            or job.get("autoVideoConsent") is not True or job.get("assembly")
            or (job.get("videoSequence") or {}).get("status") != "APPROVED"
            or definitive_failure(job)):
        return review
    approval = (job.get("paidVideoApprovals") or {}).get(scene) or {}
    record = (job.get("realVideos") or {}).get(scene) or {}
    interaction = record.get("interactionId")
    if (approval.get("executionName") != owner or approval.get("status") != "REQUESTED"
            or record.get("requestId") != owner or record.get("status") != "PROCESSING"
            or not isinstance(interaction, str)
            or not re.fullmatch(r"[A-Za-z0-9_-]{1,256}", interaction)):
        return review
    arn = GOOGLE_STATE_MACHINE_ARN.replace(":stateMachine:", ":execution:", 1) + ":" + owner
    try:
        execution = STATES.describe_execution(executionArn=arn)
        if execution.get("status") == "RUNNING":
            return {"status": "RECOVERY_REDRIVE_RUNNING"}
        if (execution.get("status") != "FAILED" or execution.get("redriveStatus") != "REDRIVABLE"
                or execution.get("redriveCount") != 0 or record.get("recoveryRedriveRequestedAt")):
            return review
        stopped = execution.get("stopDate")
        if not isinstance(stopped, datetime) or stopped.tzinfo is None:
            return review
        if (datetime.now(timezone.utc) - stopped).total_seconds() < POLL_REDRIVE_SETTLE_SECONDS:
            return {"status": "RECOVERY_REDRIVE_WAIT"}
        historical = STATES.describe_state_machine_for_execution(executionArn=arn)
        if not approved_poll_redrive_definition(json.loads(historical["definition"])):
            return review
        history = STATES.get_execution_history(executionArn=arn, reverseOrder=True,
                                               maxResults=1000, includeExecutionData=False)
        if not approved_poll_redrive_history(history):
            return review
    except (ClientError, ValueError, KeyError, TypeError):
        LOG.warning("Existing Google operation could not be safely verified for redrive")
        return review
    # Reserve once before asking AWS to redrive. Unknown reservation or AWS
    # acknowledgement is not permission to try again. No new provider POST.
    try:
        DDB.update_item(Key={"jobId": job_id},
            UpdateExpression="SET realVideos.#scene.recoveryRedriveRequestedAt = :now",
            ConditionExpression=(
                "#state = :completed AND autoVideoConsent = :yes "
                "AND videoSequence.#state = :approved AND attribute_not_exists(assembly) "
                "AND paidVideoApprovals.#scene.executionName = :owner "
                "AND paidVideoApprovals.#scene.#state = :requested "
                "AND realVideos.#scene.requestId = :owner "
                "AND realVideos.#scene.#state = :processing "
                "AND realVideos.#scene.interactionId = :interaction "
                "AND attribute_not_exists(realVideos.#scene.recoveryRedriveRequestedAt)"),
            ExpressionAttributeNames={"#scene": scene, "#state": "status"},
            ExpressionAttributeValues={":now": datetime.now(timezone.utc).isoformat(),
                ":completed": "COMPLETED", ":yes": True, ":approved": "APPROVED",
                ":owner": owner, ":requested": "REQUESTED", ":processing": "PROCESSING",
                ":interaction": interaction})
    except Exception:
        LOG.warning("Existing interaction redrive reservation unavailable; no redrive sent")
        return review
    try:
        # Check AWS once more after the atomic reservation. Never redrive a
        # running, already redriven or otherwise changed execution.
        current = STATES.describe_execution(executionArn=arn)
        if (current.get("status") != "FAILED" or current.get("redriveStatus") != "REDRIVABLE"
                or current.get("redriveCount") != 0 or current.get("stopDate") != stopped):
            return review
        token = hashlib.sha256(("poll-redrive:" + arn).encode()).hexdigest()
        STATES.redrive_execution(executionArn=arn, clientToken=token)
    except Exception:
        LOG.warning("Existing interaction redrive outcome requires review; reservation retained")
        return review
    return {"status": "RECOVERY_REDRIVE_STARTED"}


def lambda_handler(event, context):
    # Internal IAM-authorised watchdog invocation only. Public API Gateway
    # wraps caller JSON inside "body", not the top-level Lambda event.
    if event.get("op") == "recover_existing_google_interaction":
        return recover_existing_google_interaction(event)
    if event.get("op") == "record_recovery_issue":
        return record_recovery_issue(event)
    if event.get("op") == "reconcile_assembly":
        job_id = event.get("jobId")
        if not isinstance(job_id, str) or not re.fullmatch(r"[0-9a-f]{32}", job_id):
            return {"status": "IGNORED_INVALID_JOB_ID"}
        job = get_job(job_id)
        if not job or (job.get("assembly") or {}).get("status") != "QUEUED":
            return {"status": "IGNORED_NOT_QUEUED"}
        return start_assembly(job_id)
    # AWS EventBridge cannot be invoked through the public API Gateway path.
    # This branch uses only AWS IAM-protected Lambda event delivery.
    if event.get("source") == "aws.states":
        if (event.get("detail") or {}).get("stateMachineArn") == IMAGE_STATE_MACHINE_ARN:
            return image_sequence_event(event)
        return video_sequence_event(event)
    method = (event.get("httpMethod") or "").upper()
    path = event.get("path") or ""
    try:
        assembly_match = re.fullmatch(r"/jobs/([0-9a-f]{32})/assembly", path)
        if assembly_match:
            if method == "POST":
                return start_assembly(assembly_match.group(1))
            if method == "GET":
                job = get_job(assembly_match.group(1))
                if not job:
                    return response(404, {"error": "Job not found"})
                return response(200, {"jobId": job["jobId"], "assembly": assembly_public(job)})
        diagnostic_match = re.fullmatch(
            r"/jobs/([0-9a-f]{32})/real-videos/(scene[123])/diagnostics", path)
        if method == "GET" and diagnostic_match:
            return failed_video_diagnostic(diagnostic_match.group(1),
                                           diagnostic_match.group(2))
        retry_match = re.fullmatch(r"/jobs/([0-9a-f]{32})/real-videos/(scene[123])/retry", path)
        if method == "POST" and retry_match:
            return retry_failed_real_scene(retry_match.group(1), retry_match.group(2), event)
        sequence_match = re.fullmatch(r"/jobs/([0-9a-f]{32})/real-videos/sequence", path)
        if method == "POST" and sequence_match:
            return start_video_sequence(sequence_match.group(1), event)
        real_match = re.fullmatch(r"/jobs/([0-9a-f]{32})/real-videos/(scene[123])", path)
        if method == "POST" and real_match:
            return start_real_scene(real_match.group(1), real_match.group(2), event)
        preflight_match = re.fullmatch(r"/jobs/([0-9a-f]{32})/video/scene1/preflight", path)
        if method == "GET" and preflight_match:
            return scene1_preflight(preflight_match.group(1))
        if method == "GET" and path == "/video/auth-check":
            return google_auth_check()
        if method == "GET" and path == "/video/paid-google-auth-check":
            return paid_google_connectivity_check()
        if method == "GET" and path == "/scenarios":
            return response(200, {
                "scenarios": [{
                    "id": SCENARIO_ID,
                    "name": "AFL Grand Final — Winning Kick",
                    "sceneCount": 3,
                    "imageGenerationEnabled": True,
                    "parallelScenes": True,
                }]
            })
        if method == "POST" and path == "/uploads":
            return presign_upload(event)
        if method == "POST" and path == "/jobs":
            return create_job(event)
        preview_match = re.fullmatch(r"/jobs/([0-9a-f]{32})/video/(scene[123])/preview", path)
        if method == "GET" and preview_match:
            return preview_video_prompt(preview_match.group(1), preview_match.group(2))
        video_scene_match = re.fullmatch(r"/jobs/([0-9a-f]{32})/videos/(scene[123])", path)
        if video_scene_match:
            if method == "POST":
                return start_mock_video(video_scene_match.group(1), video_scene_match.group(2), event)
            if method == "GET":
                return video_status(video_scene_match.group(1), video_scene_match.group(2))
        video_all_match = re.fullmatch(r"/jobs/([0-9a-f]{32})/videos", path)
        if method == "GET" and video_all_match:
            return video_status(video_all_match.group(1))
        generate_match = re.fullmatch(r"/jobs/([0-9a-f]{32})/generate", path)
        if method == "POST" and generate_match:
            return start_images(generate_match.group(1))
        selfie_match = re.fullmatch(r"/jobs/([0-9a-f]{32})/selfie", path)
        if method == "GET" and selfie_match:
            job = get_job(selfie_match.group(1))
            if not job:
                return response(404, {"error": "Job not found"})
            return selfie_for_job(job)
        match = re.fullmatch(r"/jobs/([0-9a-f]{32})(/images)?", path)
        if method == "GET" and match:
            job = get_job(match.group(1))
            if not job:
                return response(404, {"error": "Job not found"})
            if match.group(2):
                return images_for_job(job)
            return response(200, {"job": {**public_job(job), "progress": overall_job_progress(job)}})
        return response(404, {"error": "Unknown endpoint"})
    except ValueError as exc:
        return response(400, {"error": str(exc)})
    except Exception:
        LOG.exception("AFL API request failed")
        return response(500, {"error": "Internal server error"})
