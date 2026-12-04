"""Offline RA03.2b safety regressions. No AWS or Google requests."""
import importlib.util
import json
import os
import sys
import unittest
from datetime import datetime, timezone, timedelta
from pathlib import Path
from unittest.mock import MagicMock, patch
from botocore.exceptions import ClientError

ROOT = Path(__file__).resolve().parents[1]
JOB = "a" * 32
OWNER = f"real-{JOB}-scene1"
WORKER = "arn:aws:lambda:ap-southeast-2:123456789012:function:afl-app-dev-google-omni-worker"
MACHINE = "arn:aws:states:ap-southeast-2:123456789012:stateMachine:afl-app-dev-google-omni"


class PollRedriveTests(unittest.TestCase):
    def setUp(self):
        import boto3
        self.ddb, self.states = MagicMock(), MagicMock()
        def resource(*args, **kwargs):
            result = MagicMock()
            result.Table.return_value = self.ddb
            return result
        env = {"UPLOAD_BUCKET": "fixture", "JOBS_TABLE": "fixture",
               "FRONTEND_ORIGIN": "https://example.invalid", "AWS_REGION": "ap-southeast-2",
               "IMAGE_STATE_MACHINE_ARN": MACHINE, "GOOGLE_STATE_MACHINE_ARN": MACHINE,
               "GOOGLE_WORKER_ARN": WORKER, "REAL_VIDEO_MODE": "ENABLED"}
        sys.path.insert(0, str(ROOT / "src/api"))
        with patch.dict(os.environ, env), patch.object(boto3, "resource", side_effect=resource), \
                patch.object(boto3, "client", side_effect=lambda kind, **kw:
                             self.states if kind == "stepfunctions" else MagicMock()):
            spec = importlib.util.spec_from_file_location("poll_redrive_api", ROOT / "src/api/handler.py")
            self.api = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(self.api)
        self.job = {"jobId": JOB, "status": "COMPLETED", "autoVideoConsent": True,
            "videoSequence": {"status": "APPROVED"},
            "paidVideoApprovals": {"scene1": {"executionName": OWNER, "status": "REQUESTED"}},
            "realVideos": {"scene1": {"requestId": OWNER, "status": "PROCESSING",
                                       "interactionId": "original-123"}}}
        self.ddb.get_item.return_value = {"Item": self.job}
        self.execution = {"status": "FAILED", "redriveStatus": "REDRIVABLE", "redriveCount": 0,
                          "stopDate": datetime.now(timezone.utc) - timedelta(minutes=7)}
        self.states.describe_execution.return_value = self.execution
        self.event = {"op": "recover_existing_google_interaction", "jobId": JOB,
                      "sceneId": "scene1", "requestId": OWNER}
        # Parse the actual checked-in workflow, not a duplicate fixture.
        template = (ROOT / "infrastructure/app/google-video.yaml").read_text()
        definition = template.split("DefinitionString: !Sub |", 1)[1].split("\nOutputs:", 1)[0]
        self.definition = json.loads(definition.replace("${GoogleWorkerLambda.Arn}", WORKER))
        self.states.describe_state_machine_for_execution.return_value = {"definition": json.dumps(self.definition)}
        self.history = {"events": [
            {"id": 5, "type": "ExecutionFailed"},
            {"id": 4, "type": "TaskFailed"},
            {"id": 3, "type": "TaskStateEntered", "stateEnteredEventDetails": {"name": "PollVideo"}},
            {"id": 2, "type": "TaskStateExited", "stateExitedEventDetails": {"name": "Submit"}},
            {"id": 1, "type": "ExecutionStarted"}]}
        self.states.get_execution_history.return_value = self.history

    def run_recovery(self):
        return self.api.lambda_handler(self.event, None)["status"]

    def assert_no_replay(self):
        self.states.redrive_execution.assert_not_called()
        self.states.start_execution.assert_not_called()
        self.api.LAMBDA.invoke.assert_not_called()

    def test_paid_api_reservation_attaches_terminal_fence(self):
        self.api.paid_admission_update(Key={"jobId": JOB},
            UpdateExpression="SET paidVideoApprovals.#scene = :approval",
            ConditionExpression="attribute_not_exists(paidVideoApprovals.#scene)",
            ExpressionAttributeNames={"#scene": "scene1"},
            ExpressionAttributeValues={":approval": {"status": "REQUESTED"}})
        args = self.ddb.update_item.call_args.kwargs
        condition = args["ConditionExpression"]
        self.assertIn("attribute_not_exists(paidVideoApprovals.#scene)", condition)
        self.assertIn("#jobState = :fenceComplete", condition)
        self.assertIn("attribute_not_exists(assembly)", condition)
        self.assertIn("#fenceSeq.#fenceState <> :fenceBlocked", condition)
        for i in range(3):
            self.assertIn(f"#fenceApprovals.#fenceScene{i}.attemptNumber < :fenceLimit", condition)
        self.assertEqual(args["ExpressionAttributeValues"][":fenceLimit"], 10)

    def test_initial_scene_reservation_race_does_not_start_workflow(self):
        self.job["paidVideoApprovals"] = {}
        self.job["realVideos"] = {}
        self.job["scenes"] = {s: {"status": "COMPLETED", "resultKey": f"results/{JOB}/{s}.png"}
                              for s in ("scene1", "scene2", "scene3")}
        error = ClientError({"Error": {"Code": "ConditionalCheckFailedException"}}, "UpdateItem")
        self.ddb.update_item.side_effect = [None, error]
        result = self.api.start_real_scene(JOB, "scene1", {
            "body": json.dumps({"confirmPaidScene": "scene1"}),
            "headers": {"Idempotency-Key": "fixture-race-123"}})
        self.assertEqual(result["statusCode"], 409)
        self.assertIn("#jobState = :fenceComplete",
                      self.ddb.update_item.call_args.kwargs["ConditionExpression"])
        self.states.start_execution.assert_not_called()

    def test_proven_poll_redrive_reserved_once_with_stable_token(self):
        self.assertEqual(self.run_recovery(), "RECOVERY_REDRIVE_STARTED")
        self.ddb.update_item.assert_called_once()
        condition = self.ddb.update_item.call_args.kwargs["ConditionExpression"]
        self.assertIn("attribute_not_exists(realVideos.#scene.recoveryRedriveRequestedAt)", condition)
        self.assertIn("realVideos.#scene.interactionId = :interaction", condition)
        self.states.redrive_execution.assert_called_once()
        args = self.states.redrive_execution.call_args.kwargs
        self.assertEqual(args["executionArn"], MACHINE.replace(":stateMachine:", ":execution:") + ":" + OWNER)
        self.assertRegex(args["clientToken"], r"^[a-f0-9]{64}$")
        self.states.start_execution.assert_not_called()
        self.api.LAMBDA.invoke.assert_not_called()

    def test_submit_failure_cannot_redrive(self):
        self.history["events"][2]["stateEnteredEventDetails"]["name"] = "Submit"
        self.assertEqual(self.run_recovery(), "RECOVERY_REDRIVE_REVIEW")
        self.assert_no_replay()

    def test_no_proven_submit_exit_cannot_redrive(self):
        self.history["events"][3]["stateExitedEventDetails"]["name"] = "Claim"
        self.assertEqual(self.run_recovery(), "RECOVERY_REDRIVE_REVIEW")
        self.assert_no_replay()

    def test_modified_poll_graph_cannot_redrive(self):
        self.definition["States"]["PollVideo"]["Next"] = "Submit"
        self.states.describe_state_machine_for_execution.return_value = {"definition": json.dumps(self.definition)}
        self.assertEqual(self.run_recovery(), "RECOVERY_REDRIVE_REVIEW")
        self.assert_no_replay()

    def test_incomplete_history_cannot_redrive(self):
        self.history["nextToken"] = "more"
        self.assertEqual(self.run_recovery(), "RECOVERY_REDRIVE_REVIEW")
        self.assert_no_replay()

    def test_running_execution_is_not_redriven(self):
        self.execution["status"] = "RUNNING"
        self.assertEqual(self.run_recovery(), "RECOVERY_REDRIVE_RUNNING")
        self.assert_no_replay()

    def test_recent_failed_worker_must_settle(self):
        self.execution["stopDate"] = datetime.now(timezone.utc) - timedelta(minutes=3)
        self.assertEqual(self.run_recovery(), "RECOVERY_REDRIVE_WAIT")
        self.assert_no_replay()
        self.ddb.update_item.assert_not_called()

    def test_unknown_submission_never_redriven_even_with_id(self):
        self.job["realVideos"]["scene1"]["status"] = "SUBMISSION_UNKNOWN"
        self.assertEqual(self.run_recovery(), "RECOVERY_REDRIVE_REVIEW")
        self.assert_no_replay()

    def test_missing_id_or_foreign_owner_never_redriven(self):
        for key, value in (("interactionId", ""), ("requestId", "foreign")):
            record = self.job["realVideos"]["scene1"]
            original = record[key]
            record[key] = value
            self.assertEqual(self.run_recovery(), "RECOVERY_REDRIVE_REVIEW")
            record[key] = original
        self.assert_no_replay()

    def test_terminal_or_no_consent_never_redriven(self):
        self.job["videoSequence"]["status"] = "BLOCKED"
        self.assertEqual(self.run_recovery(), "RECOVERY_REDRIVE_REVIEW")
        self.job["videoSequence"]["status"] = "APPROVED"
        self.job["autoVideoConsent"] = False
        self.assertEqual(self.run_recovery(), "RECOVERY_REDRIVE_REVIEW")
        self.assert_no_replay()

    def test_already_attempted_redrive_is_not_repeated(self):
        record = self.job["realVideos"]["scene1"]
        record["recoveryRedriveRequestedAt"] = "already"
        self.assertEqual(self.run_recovery(), "RECOVERY_REDRIVE_REVIEW")
        record.pop("recoveryRedriveRequestedAt")
        self.execution["redriveCount"] = 1
        self.assertEqual(self.run_recovery(), "RECOVERY_REDRIVE_REVIEW")
        self.assert_no_replay()

    def test_reservation_race_or_unknown_write_cannot_redrive(self):
        self.ddb.update_item.side_effect = ClientError({"Error": {"Code": "ConditionalCheckFailedException"}}, "UpdateItem")
        self.assertEqual(self.run_recovery(), "RECOVERY_REDRIVE_REVIEW")
        self.assert_no_replay()

    def test_execution_changed_after_reservation_cannot_redrive(self):
        self.states.describe_execution.side_effect = [self.execution, {**self.execution, "status": "RUNNING"}]
        self.assertEqual(self.run_recovery(), "RECOVERY_REDRIVE_REVIEW")
        self.assert_no_replay()

    def test_unknown_redrive_ack_is_not_retried(self):
        self.states.redrive_execution.side_effect = TimeoutError()
        self.assertEqual(self.run_recovery(), "RECOVERY_REDRIVE_REVIEW")
        self.states.redrive_execution.assert_called_once()
        self.ddb.update_item.assert_called_once()
        self.states.start_execution.assert_not_called()

    def test_missing_history_permission_fails_closed(self):
        self.states.describe_state_machine_for_execution.side_effect = ClientError(
            {"Error": {"Code": "AccessDenied"}}, "DescribeStateMachineForExecution")
        self.assertEqual(self.run_recovery(), "RECOVERY_REDRIVE_REVIEW")
        self.assert_no_replay()

    def test_public_gateway_body_does_not_expose_internal_recovery(self):
        result = self.api.lambda_handler({"httpMethod": "POST", "path": "/unknown",
            "body": json.dumps(self.event)}, None)
        self.assertNotEqual(result.get("status"), "RECOVERY_REDRIVE_STARTED")
        self.assert_no_replay()


if __name__ == "__main__":
    unittest.main()
