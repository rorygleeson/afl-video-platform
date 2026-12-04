"""Offline tests: isolated watchdog never retries a paid request or acts on old jobs."""
import importlib.util
import io
import os
from datetime import datetime, timezone, timedelta
from pathlib import Path
import unittest
from unittest.mock import MagicMock, patch

ROOT = Path(__file__).resolve().parents[1] / "src/handoff_watchdog/handler.py"
MACHINE = "arn:aws:states:ap-southeast-2:123456789012:stateMachine:"
NOW = datetime.now(timezone.utc)
ID = "a"*32

class WatchdogTests(unittest.TestCase):
    def setUp(self):
        import boto3
        self.ddb, self.states, self.api = MagicMock(), MagicMock(), MagicMock()

        self.states.describe_execution.return_value = {
            "status": "SUCCEEDED", "stopDate": NOW-timedelta(minutes=3)}
        self.api.invoke.return_value = {"Payload": io.BytesIO(b'{"status":"NEXT_SCENE_REQUESTED"}')}
        def resource(k, **kw):
            o=MagicMock(); o.Table.return_value=self.ddb; return o
        def client(k, **kw):
            return {"stepfunctions":self.states,"lambda":self.api}[k]
        env={"JOBS_TABLE":"jobs", "AWS_REGION":"ap-southeast-2",
             "IMAGE_STATE_MACHINE_ARN":MACHINE+"afl-app-dev-scene1-pilot",
             "GOOGLE_STATE_MACHINE_ARN":MACHINE+"afl-app-dev-google-omni",
             "API_LAMBDA_ARN":"arn:aws:lambda:ap-southeast-2:123456789012:function:afl-app-dev-api",
             "WATCHDOG_ACTIVATED_AT":(NOW-timedelta(days=1)).isoformat(),
             "WATCHDOG_MACHINE_ARN":MACHINE+"afl-app-dev-handoff-watchdog",
             "ASSEMBLY_STATE_MACHINE_ARN":MACHINE+"afl-app-dev-assembly"}
        with patch.dict(os.environ,env),patch.object(boto3,"client",side_effect=client),patch.object(boto3,"resource",side_effect=resource):
            spec=importlib.util.spec_from_file_location("isolated_watchdog",ROOT)
            self.w=importlib.util.module_from_spec(spec); spec.loader.exec_module(self.w)
        self.job={"jobId":ID,"createdAt":NOW.isoformat(),"status":"COMPLETED",
                  "autoVideoConsent":True,
                  "scenes":{s:{"status":"COMPLETED","resultKey":f"results/{ID}/{s}.png"} for s in ("scene1","scene2","scene3")}}
    def complete(self,scene):
        name=f"real-{ID}-{scene}"
        self.job.setdefault("paidVideoApprovals",{})[scene]={"executionName":name}
        self.job.setdefault("realVideos",{})[scene]={
            "status":"COMPLETED","requestId":name,
            "resultKey":f"videos/{ID}/{scene}.mp4",
            "completedAt":(NOW-timedelta(minutes=3)).isoformat()}
    def test_new_job_images_success_replays_existing_api_only(self):
        self.assertEqual(self.w.reconcile(self.job,NOW),"NEXT_SCENE_REQUESTED")
        self.assertEqual(self.api.invoke.call_count,1)
        self.assertIn(b"afl-app-dev-scene1-pilot",self.api.invoke.call_args.kwargs["Payload"])
        self.ddb.update_item.assert_not_called()
    def test_old_job_never_resubmitted(self):
        self.job["createdAt"]=(NOW-timedelta(days=5)).isoformat()
        self.assertEqual(self.w.reconcile(self.job,NOW),"SKIP_OLD_JOB")
        self.api.invoke.assert_not_called()
    def test_waits_for_two_minutes(self):
        self.states.describe_execution.return_value["stopDate"]=NOW-timedelta(seconds=80)
        self.assertEqual(self.w.reconcile(self.job,NOW),"WAIT_IMAGE_EXECUTION")
        self.api.invoke.assert_not_called()
    def test_skips_when_paid_reservation_exists(self):
        self.job["videoSequence"]={"status":"APPROVED"}
        self.job["paidVideoApprovals"]={"scene1":{"executionName":f"real-{ID}-scene1"}}
        self.assertEqual(self.w.reconcile(self.job,NOW),"SKIP_EXISTING_PAID_ATTEMPT")
        self.api.invoke.assert_not_called()
    def test_scene1_success_replays_to_advance_scene2(self):
        self.job["videoSequence"]={"status":"APPROVED"}
        self.complete("scene1")
        self.assertEqual(self.w.reconcile(self.job,NOW),"NEXT_SCENE_REQUESTED")
        self.assertIn(b"real-",self.api.invoke.call_args.kwargs["Payload"])
    def test_scene2_success_replays_to_advance_scene3(self):
        self.job["videoSequence"]={"status":"APPROVED"}
        self.complete("scene1");self.complete("scene2")
        # Already exists earlier? the watchdog returns before considering scene2,
        # so ensure it continues past an already reserved subsequent scene.
        self.assertEqual(self.w.reconcile(self.job,NOW),"NEXT_SCENE_REQUESTED")
    def test_scene3_success_replays_assembly_only(self):
        self.job["videoSequence"]={"status":"APPROVED"}
        for s in ("scene1","scene2","scene3"):self.complete(s)
        self.assertEqual(self.w.reconcile(self.job,NOW),"NEXT_SCENE_REQUESTED")
        self.assertIn(b"scene3",self.api.invoke.call_args.kwargs["Payload"])
    def test_assembly_reserved_never_replayed(self):
        self.job["assembly"]={"status":"QUEUED"}
        self.assertEqual(self.w.reconcile(self.job,NOW),"REVIEW_OR_COMPLETE_ASSEMBLY_RESERVED")
        self.api.invoke.assert_not_called()
    def test_google_unknown_or_failed_does_not_submit(self):
        self.job["videoSequence"]={"status":"APPROVED"}
        self.job["realVideos"]={"scene1":{"status":"SUBMISSION_UNKNOWN"}}
        self.assertEqual(self.w.reconcile(self.job,NOW),"SKIP_EXISTING_PAID_ATTEMPT")
        self.api.invoke.assert_not_called()
    def test_no_consent_no_action(self):
        self.job["autoVideoConsent"]=False
        self.assertEqual(self.w.reconcile(self.job,NOW),"SKIP_UNAUTHORISED")
        self.api.invoke.assert_not_called()
    def test_invalid_or_missing_execution_not_replayed(self):
        from botocore.exceptions import ClientError
        self.states.describe_execution.side_effect=ClientError(
            {"Error":{"Code":"ExecutionDoesNotExist","Message":"not found"}},"DescribeExecution")
        self.assertEqual(self.w.reconcile(self.job,NOW),"WAIT_IMAGE_EXECUTION")
        self.api.invoke.assert_not_called()
    def start_event(self):
        machine=self.w.IMAGE_ARN
        return {"source":"aws.states",
                "detail-type":"Step Functions Execution Status Change",
                "detail":{"stateMachineArn":machine,"status":"RUNNING",
                          "executionArn":self.w.arn_for(machine,ID)}}

    def test_image_start_event_creates_one_named_watchdog(self):
        self.ddb.get_item.return_value={"Item":self.job}
        status=self.w.lambda_handler(self.start_event(),None)
        self.assertEqual(status["status"],"MONITORING_STARTED")
        self.states.start_execution.assert_called_once()
        params=self.states.start_execution.call_args.kwargs
        self.assertEqual(params["name"],"watch-"+ID)
        self.assertEqual(params["stateMachineArn"],self.w.WATCHDOG_MACHINE_ARN)
        self.ddb.scan.assert_not_called()

    def test_duplicate_image_start_is_idempotent(self):
        self.ddb.get_item.return_value={"Item":self.job}
        self.states.exceptions.ExecutionAlreadyExists=type("ExecutionAlreadyExists",(Exception,),{})
        self.states.start_execution.side_effect=self.states.exceptions.ExecutionAlreadyExists()
        self.assertEqual(self.w.lambda_handler(self.start_event(),None)["status"],"ALREADY_MONITORING")

    def test_old_job_and_mismatched_start_event_ignored(self):
        self.ddb.get_item.return_value={"Item":self.job}
        self.job["createdAt"]=(NOW-timedelta(days=3)).isoformat()
        self.assertEqual(self.w.lambda_handler(self.start_event(),None)["status"],"IGNORED_OLD_JOB")
        self.states.start_execution.assert_not_called()
        event=self.start_event()
        event["detail"]["status"]="SUCCEEDED"
        self.assertEqual(self.w.lambda_handler(event,None)["status"],"IGNORED_EVENT")
        self.states.start_execution.assert_not_called()

    def test_job_check_single_get_no_scan_and_finished_stops(self):
        self.ddb.get_item.return_value={"Item":self.job}
        self.job["assembly"]={"status":"COMPLETED"}
        result=self.w.lambda_handler({"op":"check","input":{
            "jobId":ID,"startedAt":NOW.isoformat()}},None)
        self.assertEqual(result,{"continue":False,"status":"FINAL_VIDEO_COMPLETED"})
        self.ddb.get_item.assert_called_once()
        self.ddb.scan.assert_not_called()
        self.states.start_execution.assert_not_called()

    def test_active_job_check_continues(self):
        self.ddb.get_item.return_value={"Item":self.job}
        self.job["status"]="GENERATING_IMAGES"
        result=self.w.check_one({"jobId":ID,"startedAt":NOW.isoformat()})
        self.assertTrue(result["continue"])
        self.assertEqual(result["status"],"SKIP_UNAUTHORISED")
        self.ddb.scan.assert_not_called()

    def test_queued_assembly_reconciliation_uses_existing_api_only(self):
        self.ddb.get_item.return_value={"Item":self.job}
        self.job["assembly"]={"status":"QUEUED",
                              "createdAt":(NOW-timedelta(minutes=4)).isoformat()}
        self.api.invoke.return_value={"Payload":io.BytesIO(b'{"statusCode":202,"body":"{}"}')}
        result=self.w.check_one({"jobId":ID,"startedAt":NOW.isoformat()})
        self.assertEqual(result["status"],"ASSEMBLY_RECONCILED")
        self.assertTrue(result["continue"])
        payload=self.api.invoke.call_args.kwargs["Payload"]
        self.assertEqual(__import__("json").loads(payload)["op"],"reconcile_assembly")
        self.assertEqual(__import__("json").loads(payload)["jobId"],ID)
        self.states.start_execution.assert_not_called()
        self.ddb.update_item.assert_not_called()

    def test_recent_queued_assembly_is_not_restarted(self):
        self.ddb.get_item.return_value={"Item":self.job}
        self.job["assembly"]={"status":"QUEUED","createdAt":NOW.isoformat()}
        result=self.w.check_one({"jobId":ID,"startedAt":NOW.isoformat()})
        self.assertEqual(result["status"],"WAIT_ASSEMBLY_SETTLEMENT")
        self.api.invoke.assert_not_called()

    def test_failed_assembly_waits_during_one_bounded_retry(self):
        self.ddb.get_item.return_value={"Item":self.job}
        self.job["assembly"]={"status":"FAILED",
                              "updatedAt":(NOW-timedelta(minutes=4)).isoformat()}
        self.states.describe_execution.return_value={"status":"RUNNING"}
        result=self.w.check_one({"jobId":ID,"startedAt":NOW.isoformat()})
        self.assertEqual(result,{"continue":True,"status":"WAIT_ASSEMBLY_RETRY_SETTLEMENT"})
        self.api.invoke.assert_not_called()
        self.states.start_execution.assert_not_called()

    def test_failed_assembly_reports_terminal_after_retry(self):
        self.ddb.get_item.return_value={"Item":self.job}
        self.job["assembly"]={"status":"FAILED",
                              "updatedAt":(NOW-timedelta(minutes=4)).isoformat()}
        self.states.describe_execution.return_value={"status":"FAILED"}
        result=self.w.check_one({"jobId":ID,"startedAt":NOW.isoformat()})
        self.assertEqual(result,{"continue":False,"status":"REVIEW_ASSEMBLY_FAILED"})
        self.api.invoke.assert_not_called()

    def test_processing_assembly_timeout_never_resubmits(self):
        self.ddb.get_item.return_value={"Item":self.job}
        self.job["assembly"]={"status":"PROCESSING",
                              "updatedAt":(NOW-timedelta(minutes=4)).isoformat()}
        self.states.describe_execution.return_value={"status":"TIMED_OUT"}
        result=self.w.check_one({"jobId":ID,"startedAt":NOW.isoformat()})
        self.assertEqual(result,{"continue":False,"status":"REVIEW_ASSEMBLY_TIMED_OUT"})
        self.states.start_execution.assert_not_called()
        self.api.invoke.assert_not_called()

    def test_processing_assembly_active_does_not_restart(self):
        self.ddb.get_item.return_value={"Item":self.job}
        self.job["assembly"]={"status":"PROCESSING",
                              "updatedAt":(NOW-timedelta(minutes=4)).isoformat()}
        self.states.describe_execution.return_value={"status":"RUNNING"}
        result=self.w.check_one({"jobId":ID,"startedAt":NOW.isoformat()})
        self.assertTrue(result["continue"])
        self.assertEqual(result["status"],"WAIT_ASSEMBLY_PROCESSING")
        self.api.invoke.assert_not_called()

    def test_ambiguous_video_check_stops_without_retry(self):
        self.ddb.get_item.return_value={"Item":self.job}
        self.job["realVideos"]={"scene1":{"status":"SUBMISSION_UNKNOWN"}}
        result=self.w.check_one({"jobId":ID,"startedAt":NOW.isoformat()})
        self.assertEqual(result,{"continue":True,"status":"WAIT_UNKNOWN_PAID_SUBMISSION"})
        self.api.invoke.assert_not_called()

    def unresolved(self, status="SUBMISSION_UNKNOWN", interaction=None, age=300):
        name=f"real-{ID}-scene1"
        self.job["paidVideoApprovals"]={"scene1":{"executionName":name}}
        self.job["realVideos"]={"scene1":{"status":status,"requestId":name,
                                             "updatedAt":(NOW-timedelta(seconds=age)).isoformat()}}
        if interaction is not None:
            self.job["realVideos"]["scene1"]["interactionId"]=interaction
        self.ddb.get_item.return_value={"Item":self.job}
        return {"jobId":ID,"startedAt":NOW.isoformat()}

    def test_recent_unknown_waits_without_execution_lookup(self):
        self.assertEqual(self.w.check_one(self.unresolved(age=10))["status"],
                         "WAIT_UNKNOWN_PAID_SUBMISSION")
        self.states.describe_execution.assert_not_called()
        self.api.invoke.assert_not_called()

    def test_running_unknown_waits_without_paid_replay(self):
        self.states.describe_execution.return_value={"status":"RUNNING"}
        self.assertEqual(self.w.check_one(self.unresolved())["status"],
                         "WAIT_UNKNOWN_PAID_SUBMISSION")
        self.states.start_execution.assert_not_called()
        self.api.invoke.assert_not_called()

    def test_abandoned_unknown_acceptance_records_review_only(self):
        event=self.unresolved()
        self.states.describe_execution.return_value={"status":"FAILED","stopDate":NOW-timedelta(minutes=3)}
        self.api.invoke.return_value={"Payload":io.BytesIO(b'{"status":"RECOVERY_ISSUE_RECORDED"}')}
        result=self.w.lambda_handler({"op":"check","input":event},None)
        self.assertEqual(result,{"continue":False,"status":"REVIEW_UNKNOWN_GOOGLE_ACCEPTANCE"})
        self.assertEqual(__import__("json").loads(self.api.invoke.call_args.kwargs["Payload"]),
                         {"op":"record_recovery_issue","jobId":ID,"reason":"REVIEW_UNKNOWN_GOOGLE_ACCEPTANCE"})
        self.states.start_execution.assert_not_called()
        self.ddb.update_item.assert_not_called()

    def test_abandoned_known_interaction_is_classified_without_new_post(self):
        event=self.unresolved("PROCESSING","original-123")
        self.states.describe_execution.return_value={"status":"TIMED_OUT","stopDate":NOW-timedelta(minutes=3)}
        self.assertEqual(self.w.check_one(event),
                         {"continue":False,"status":"REVIEW_EXISTING_GOOGLE_INTERACTION"})
        self.api.invoke.assert_not_called()
        self.states.start_execution.assert_not_called()

    def test_known_failed_poll_candidate_uses_internal_api_only(self):
        event=self.unresolved("PROCESSING","original-123")
        self.states.describe_execution.return_value={"status":"FAILED","stopDate":NOW-timedelta(minutes=7)}
        self.api.invoke.side_effect=[
            {"Payload":io.BytesIO(b'{"status":"RECOVERY_ISSUE_RECORDED"}')},
            {"Payload":io.BytesIO(b'{"status":"RECOVERY_REDRIVE_STARTED"}')}]
        self.assertEqual(self.w.lambda_handler({"op":"check","input":event},None),
                         {"continue":True,"status":"RECOVERY_REDRIVE_STARTED"})
        payload=__import__("json").loads(self.api.invoke.call_args.kwargs["Payload"])
        self.assertEqual(payload,{"op":"recover_existing_google_interaction","jobId":ID,
                                  "sceneId":"scene1","requestId":f"real-{ID}-scene1"})
        self.states.start_execution.assert_not_called()

    def test_redrive_rejected_or_unknown_preserves_review(self):
        event=self.unresolved("PROCESSING","original-123")
        self.states.describe_execution.return_value={"status":"FAILED","stopDate":NOW-timedelta(minutes=7)}
        self.api.invoke.side_effect=[
            {"Payload":io.BytesIO(b'{"status":"RECOVERY_ISSUE_RECORDED"}')},
            RuntimeError("lost acknowledgement")]
        self.assertEqual(self.w.lambda_handler({"op":"check","input":event},None),
                         {"continue":False,"status":"REVIEW_EXISTING_GOOGLE_INTERACTION"})
        self.states.start_execution.assert_not_called()

    def test_redrive_wait_keeps_monitor_alive(self):
        event=self.unresolved("PROCESSING","original-123")
        self.states.describe_execution.return_value={"status":"FAILED","stopDate":NOW-timedelta(minutes=3)}
        self.api.invoke.side_effect=[
            {"Payload":io.BytesIO(b'{"status":"RECOVERY_ISSUE_RECORDED"}')},
            {"Payload":io.BytesIO(b'{"status":"RECOVERY_REDRIVE_WAIT"}')}]
        self.assertEqual(self.w.lambda_handler({"op":"check","input":event},None),
                         {"continue":True,"status":"RECOVERY_REDRIVE_WAIT"})
        self.states.start_execution.assert_not_called()

    def test_recently_terminated_execution_waits_for_settlement(self):
        event=self.unresolved()
        self.states.describe_execution.return_value={"status":"FAILED","stopDate":NOW-timedelta(seconds=20)}
        self.assertEqual(self.w.check_one(event)["status"],"WAIT_VIDEO_EXECUTION_SETTLEMENT")
        self.api.invoke.assert_not_called()

    def test_unverified_execution_status_waits(self):
        from botocore.exceptions import ClientError
        event=self.unresolved()
        self.states.describe_execution.side_effect=ClientError({"Error":{"Code":"AccessDenied"}},"DescribeExecution")
        self.assertEqual(self.w.check_one(event)["status"],"WAIT_VIDEO_EXECUTION_CHECK")
        self.states.start_execution.assert_not_called()

    def test_missing_execution_is_review_not_rejection(self):
        from botocore.exceptions import ClientError
        event=self.unresolved()
        self.states.describe_execution.side_effect=ClientError({"Error":{"Code":"ExecutionDoesNotExist"}},"DescribeExecution")
        self.assertEqual(self.w.check_one(event),{"continue":False,"status":"REVIEW_VIDEO_EXECUTION_MISSING"})
        self.states.start_execution.assert_not_called()

    def test_foreign_execution_never_inspected_or_replayed(self):
        event=self.unresolved()
        self.job["realVideos"]["scene1"]["requestId"]="foreign"
        self.assertEqual(self.w.check_one(event)["status"],"REVIEW_VIDEO_EXECUTION_OWNER")
        self.states.describe_execution.assert_not_called()
        self.states.start_execution.assert_not_called()

    def test_fallback_can_start_monitor_without_eventbridge_start_notification(self):
        self.ddb.get_item.return_value={"Item":self.job}
        self.states.describe_execution.return_value={"status":"RUNNING"}
        result=self.w.lambda_handler({"op":"ensure_monitor","jobId":ID},None)
        self.assertEqual(result["status"],"MONITORING_STARTED_BY_RECONCILER")
        self.states.start_execution.assert_called_once()
        self.assertEqual(self.states.start_execution.call_args.kwargs["name"],"watch-"+ID)
        self.api.invoke.assert_not_called()
        self.ddb.scan.assert_not_called()

    def test_fallback_duplicate_is_safe_and_not_paid(self):
        self.ddb.get_item.return_value={"Item":self.job}
        self.states.describe_execution.return_value={"status":"SUCCEEDED"}
        self.states.exceptions.ExecutionAlreadyExists=type("ExecutionAlreadyExists",(Exception,),{})
        self.states.start_execution.side_effect=self.states.exceptions.ExecutionAlreadyExists()
        result=self.w.lambda_handler({"op":"ensure_monitor","jobId":ID},None)
        self.assertEqual(result["status"],"ALREADY_MONITORING")
        self.api.invoke.assert_not_called()

    def test_fallback_rejects_missing_image_execution(self):
        from botocore.exceptions import ClientError
        self.ddb.get_item.return_value={"Item":self.job}
        self.states.describe_execution.side_effect=ClientError(
            {"Error":{"Code":"ExecutionDoesNotExist","Message":"none"}},"DescribeExecution")
        self.assertEqual(self.w.lambda_handler({"op":"ensure_monitor","jobId":ID},None)["status"],
                         "SKIP_IMAGE_EXECUTION_MISSING")
        self.states.start_execution.assert_not_called()

    def test_fallback_rejects_no_consent_old_or_terminal_job(self):
        self.ddb.get_item.return_value={"Item":self.job}
        self.job["autoVideoConsent"]=False
        self.assertEqual(self.w.lambda_handler({"op":"ensure_monitor","jobId":ID},None)["status"],"IGNORED_UNAUTHORISED")
        self.job["autoVideoConsent"]=True
        self.job["createdAt"]=(NOW-timedelta(days=3)).isoformat()
        self.assertEqual(self.w.lambda_handler({"op":"ensure_monitor","jobId":ID},None)["status"],"IGNORED_OLD_JOB")
        self.job["createdAt"]=NOW.isoformat()
        self.job["assembly"]={"status":"COMPLETED"}
        self.assertEqual(self.w.lambda_handler({"op":"ensure_monitor","jobId":ID},None)["status"],"SKIP_TERMINAL")
        self.states.start_execution.assert_not_called()


    def test_failed_video_stops_monitor_before_later_manual_retry(self):
        # Capture today's known gap before modifying lifecycle behaviour.
        self.ddb.get_item.return_value={"Item": self.job}
        self.job["videoSequence"]={"status":"APPROVED"}
        self.job["realVideos"]={"scene1":{"status":"FAILED"}}
        result=self.w.check_one({"jobId":ID,"startedAt":NOW.isoformat()})
        self.assertEqual(result,{"continue":False,"status":"REVIEW_VIDEO_FAILED"})
        self.api.invoke.assert_not_called()
        self.states.start_execution.assert_not_called()

    def test_near_deadline_still_active_and_expired_deadline_stops(self):
        self.ddb.get_item.return_value={"Item":self.job}
        self.job["status"]="GENERATING_IMAGES"
        near=self.w.check_one({"jobId":ID,"startedAt":(NOW-timedelta(seconds=7100)).isoformat()})
        self.assertTrue(near["continue"])
        expired=self.w.check_one({"jobId":ID,"startedAt":(NOW-timedelta(seconds=7300)).isoformat()})
        self.assertEqual(expired,{"continue":False,"status":"REVIEW_WATCHDOG_DEADLINE"})
        self.api.invoke.assert_not_called()
        self.states.start_execution.assert_not_called()

    def test_expired_job_watchdog_stops_without_api_call(self):
        result=self.w.check_one({"jobId":ID,"startedAt":(NOW-timedelta(hours=3)).isoformat()})
        self.assertEqual(result["continue"],False)
        self.ddb.get_item.assert_not_called()
        self.api.invoke.assert_not_called()

if __name__=="__main__":
    unittest.main()
