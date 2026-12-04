import os
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import dispatch_scoped_release as release

SHA = "a" * 40


class DispatchTests(unittest.TestCase):
    def request(self, mode="recovery_preview", auto=True):
        return {"mode": mode, "auto_deploy": auto, "request_id": "ra-03"}

    def test_recovery_preview_is_pinned(self):
        self.assertEqual(release.preview_inputs(self.request(), SHA),
                         {"change_set_preview": "recovery_preview", "auto_deploy": "true",
                          "expected_release_sha": SHA})

    def test_reference_migration_cannot_auto_deploy(self):
        with self.assertRaises(ValueError):
            release.preview_inputs(self.request("reference_migration_preview"), SHA)
        self.assertEqual(release.preview_inputs(self.request("reference_migration_preview", False), SHA)
                         ["auto_deploy"], "false")

    def test_direct_deploy_and_unrecognised_modes_rejected(self):
        for mode in ("deploy_backend", "deploy_google_worker", "deploy_recovery", "backend", "offline", "other"):
            with self.subTest(mode=mode), self.assertRaises(ValueError):
                release.preview_inputs(self.request(mode), SHA)

    def test_strict_schema_and_types(self):
        for request in (self.request(auto="true"), {**self.request(), "extra": 1},
                        {**self.request(), "request_id": "bad id"}, {**self.request(), "mode": []}):
            with self.subTest(request=request), self.assertRaises(ValueError):
                release.preview_inputs(request, SHA)

    def test_deploy_carries_exact_review_run_and_confirmation(self):
        for preview, (mode, confirm) in release.DEPLOY.items():
            with self.subTest(preview=preview):
                self.assertEqual(release.deployment_inputs(preview, SHA, "123"),
                                 {"change_set_preview": mode, "deployment_confirmation": confirm,
                                  "reviewed_preview_run_id": "123", "expected_release_sha": SHA,
                                  "auto_deploy": "false"})

    def test_bad_deployment_run_or_mode_rejected(self):
        for mode, run in (("reference_migration_preview", "1"), ("recovery_preview", ""),
                          ("recovery_preview", "0"), ("recovery_preview", "x")):
            with self.subTest(mode=mode, run=run), self.assertRaises(ValueError):
                release.deployment_inputs(mode, SHA, run)

    def test_pinned_execution_and_manual_compatibility(self):
        release.verify(SHA, "true", SHA, "refs/heads/main")
        release.verify("", "false", SHA, "refs/heads/main")
        for expected, auto, actual, ref in (("", "true", SHA, "refs/heads/main"),
                                           (SHA, "true", "b" * 40, "refs/heads/main"),
                                           (SHA, "false", SHA, "refs/heads/other")):
            with self.subTest(expected=expected, ref=ref), self.assertRaises(ValueError):
                release.verify(expected, auto, actual, ref)

    @patch.object(release, "main_head", return_value="b" * 40)
    @patch.object(release.subprocess, "run")
    def test_stale_main_does_not_dispatch(self, run, head):
        with self.assertRaises(ValueError):
            release.dispatch(release.preview_inputs(self.request(), SHA))
        run.assert_not_called()

    @patch.object(release, "main_head", return_value=SHA)
    @patch.object(release.subprocess, "run")
    def test_dispatch_once_to_existing_workflow(self, run, head):
        release.dispatch(release.preview_inputs(self.request(), SHA))
        run.assert_called_once()
        self.assertIn("release.yml/dispatches", run.call_args.args[0][-3])

    @patch.dict(os.environ, {"GITHUB_REPOSITORY": release.REPO, "GITHUB_REF": "refs/heads/main",
                             "GITHUB_SHA": SHA, "GITHUB_RUN_ATTEMPT": "2",
                             "GITHUB_EVENT_NAME": "push"}, clear=True)
    @patch.object(release, "dispatch")
    def test_rerun_does_not_dispatch(self, dispatch):
        with self.assertRaises(ValueError):
            release.main("request")
        dispatch.assert_not_called()


    @patch.dict(os.environ, {"GITHUB_REPOSITORY": release.REPO, "GITHUB_REF": "refs/heads/main",
                             "GITHUB_SHA": SHA, "GITHUB_RUN_ATTEMPT": "1",
                             "GITHUB_EVENT_NAME": "push", "BEFORE_SHA": "b" * 40}, clear=True)
    @patch.object(release, "dispatch")
    @patch.object(release.subprocess, "run")
    def test_ordinary_push_does_not_dispatch(self, run, dispatch):
        run.return_value.returncode = 0
        release.main("request")
        dispatch.assert_not_called()

    @patch.dict(os.environ, {"GITHUB_REPOSITORY": release.REPO, "GITHUB_REF": "refs/heads/main",
                             "GITHUB_SHA": SHA, "GITHUB_RUN_ATTEMPT": "1",
                             "GITHUB_EVENT_NAME": "push", "BEFORE_SHA": "b" * 40}, clear=True)
    @patch.object(release, "dispatch")
    @patch.object(release.subprocess, "check_output")
    @patch.object(release.subprocess, "run")
    def test_changed_request_dispatches_only_preview(self, run, output, dispatch):
        run.return_value.returncode = 1
        output.return_value = '{"mode":"recovery_preview","auto_deploy":true,"request_id":"ra-03"}'
        release.main("request")
        dispatch.assert_called_once_with(release.preview_inputs(self.request(), SHA))

    @patch.dict(os.environ, {"GITHUB_REPOSITORY": release.REPO, "GITHUB_REF": "refs/heads/main",
                             "GITHUB_SHA": SHA, "GITHUB_RUN_ATTEMPT": "1",
                             "GITHUB_EVENT_NAME": "workflow_dispatch", "EXPECTED_RELEASE_SHA": SHA,
                             "AUTO_DEPLOY": "true", "RELEASE_MODE": "recovery_preview",
                             "GITHUB_RUN_ID": "123"}, clear=True)
    @patch.object(release, "dispatch")
    def test_followup_pinned_and_not_recursive(self, dispatch):
        release.main("followup")
        dispatch.assert_called_once_with(release.deployment_inputs("recovery_preview", SHA, "123"))
        with patch.dict(os.environ, {"AUTO_DEPLOY": "false"}):
            with self.assertRaises(ValueError):
                release.main("followup")
        dispatch.assert_called_once()


if __name__ == "__main__":
    unittest.main()
