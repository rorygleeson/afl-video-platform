"""Offline recovery release permission guard tests."""
import copy
import json
import sys
import unittest
from pathlib import Path
from unittest.mock import Mock
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from release_recovery_tracking import (inspected_changes, verify_watchdog_permission,
                                       watchdog_permission_dependency, REGION, ACCOUNT,
                                       WATCHDOG_FUNCTION, WATCHDOG_RULE)


class RecoveryPermissionTests(unittest.TestCase):
    def setUp(self):
        self.cf, self.lam = Mock(), Mock()
        self.permission = {"LogicalResourceId": "InvokeFromEventBridge",
            "ResourceType": "AWS::Lambda::Permission", "Action": "Modify",
            "Replacement": "Conditional", "Details": [
                {"Evaluation": "Dynamic", "ChangeSource": "ResourceAttribute",
                 "CausingEntity": cause, "Target": {"Attribute": "Properties",
                 "Name": prop, "RequiresRecreation": "Always"}}
                for prop, cause in (("FunctionName", "WatchdogLambda.Arn"),
                                    ("SourceArn", "EveryMinute.Arn"))]}
        self.code = {"LogicalResourceId": "WatchdogLambda", "ResourceType": "AWS::Lambda::Function",
                     "Action": "Modify", "Replacement": "False", "Details": [
                     {"Target": {"Attribute": "Properties", "Name": "Code", "RequiresRecreation": "Never"}}]}
        self.sid = "existing-permission"
        self.statement = {"Sid": self.sid, "Effect": "Allow",
                          "Principal": {"Service": "events.amazonaws.com"},
                          "Action": "lambda:InvokeFunction",
                          "Resource": f"arn:aws:lambda:{REGION}:{ACCOUNT}:function:{WATCHDOG_FUNCTION}",
                          "Condition": {"ArnLike": {"AWS:SourceArn":
                              f"arn:aws:events:{REGION}:{ACCOUNT}:rule/{WATCHDOG_RULE}"}}}
        self.cf.describe_stack_resource.side_effect = lambda **kw: {"StackResourceDetail": {
            "PhysicalResourceId": {"WatchdogLambda": WATCHDOG_FUNCTION,
                                   "EveryMinute": WATCHDOG_RULE,
                                   "InvokeFromEventBridge": self.sid}[kw["LogicalResourceId"]]}}
        self.set_policy()

    def set_policy(self):
        self.lam.get_policy.return_value = {"Policy": json.dumps({"Statement": [self.statement]})}

    def test_only_exact_dynamic_permission_dependency(self):
        self.assertTrue(watchdog_permission_dependency(self.permission))
        for prop, value in (("Replacement", "True"), ("Action", "Remove"),
                            ("LogicalResourceId", "OtherPermission")):
            change = {**self.permission, prop: value}
            self.assertFalse(watchdog_permission_dependency(change))
        for field, value in (("Evaluation", "Static"), ("CausingEntity", "OtherLambda.Arn"),
                             ("ChangeSource", "DirectModification")):
            change = copy.deepcopy(self.permission)
            change["Details"][0][field] = value
            self.assertFalse(watchdog_permission_dependency(change))
        change = copy.deepcopy(self.permission)
        change["Details"][0]["Target"]["Name"] = "Principal"
        self.assertFalse(watchdog_permission_dependency(change))

    def test_exact_policy_and_recreated_sid_equivalent(self):
        before = verify_watchdog_permission(self.cf, self.lam)
        self.sid = "new-permission"
        self.statement["Sid"] = self.sid
        self.set_policy()
        self.assertEqual(before, verify_watchdog_permission(self.cf, self.lam))

    def test_unexpected_rule_or_broader_policy_rejected(self):
        for key, value in (("Principal", "*"), ("Condition", {}),
                           ("Resource", "*"), ("Action", "lambda:*")):
            original = self.statement[key]
            self.statement[key] = value
            self.set_policy()
            with self.assertRaises(ValueError):
                verify_watchdog_permission(self.cf, self.lam)
            self.statement[key] = original
        self.cf.describe_stack_resource.side_effect = None
        self.cf.describe_stack_resource.return_value = {"StackResourceDetail": {"PhysicalResourceId": "foreign"}}
        with self.assertRaises(ValueError):
            verify_watchdog_permission(self.cf, self.lam)

    def test_conditional_dependency_requires_verified_policy(self):
        self.cf.describe_change_set.return_value = {"Status": "CREATE_COMPLETE", "ChangeSetId": "fixture",
            "Changes": [{"ResourceChange": x} for x in (self.permission, self.code)]}
        with self.assertRaises(ValueError):
            inspected_changes(self.cf, "stack", "set", "WatchdogLambda")
        _, result = inspected_changes(self.cf, "stack", "set", "WatchdogLambda", True)
        self.assertTrue(any(x.get("verified_existing_eventbridge_grant") for x in result))

if __name__ == "__main__":
    unittest.main()
