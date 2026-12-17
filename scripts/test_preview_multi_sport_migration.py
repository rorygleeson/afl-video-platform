import io
from pathlib import Path
import tempfile
import unittest
import zipfile
from preview_multi_sport_migration import code_sha, repack, rollback_backend, SHARED, role_dependency, assess

class PackageTest(unittest.TestCase):
    def test_preserve_dependencies_and_google_handler(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            for p in [*SHARED, "new.py"]:
                f=root/p
                f.parent.mkdir(parents=True, exist_ok=True)
                f.write_text("X=1\n")
            raw=io.BytesIO()
            with zipfile.ZipFile(raw,"w") as z:
                z.writestr("handler.py",b"provider")
                z.writestr("video_prompts.py",b"old")
                z.writestr("dependency.bin",b"unchanged")
            data=raw.getvalue()
            result=repack(data,code_sha(data),root,{"video_prompts.py":"new.py"},unchanged=b"provider")
            with zipfile.ZipFile(io.BytesIO(result)) as z:
                self.assertEqual(z.read("handler.py"),b"provider")
                self.assertEqual(z.read("dependency.bin"),b"unchanged")
                self.assertEqual(z.read("video_prompts.py"),b"X=1\n")
                self.assertTrue(set(SHARED)<=set(z.namelist()))
            with self.assertRaises(ValueError): repack(data,"bad hash",root,{"video_prompts.py":"new.py"})
            with self.assertRaises(ValueError): repack(data,code_sha(data),root,{"video_prompts.py":"new.py"},unchanged=b"wrong")
    def test_rollback_preserves_manual_policy(self):
        root=Path(__file__).resolve().parents[1]
        old=(root/"live/dist/release/deployed-templates/backend.yaml").read_bytes() if (root/"live").exists() else b"  ApiLambda:\n"
        marker=b"        - PolicyName: GoogleVideoRecovery\n"
        policy=marker+b"          states:DescribeStateMachineForExecution states:RedriveExecution execution:afl-app-dev-google-omni:real-*\n"
        candidate=policy+b"  ApiLambda:\n"
        result=rollback_backend(old,candidate)
        self.assertIn(policy,result)
        self.assertEqual(result.replace(policy,b""),old)
        with self.assertRaises(ValueError): rollback_backend(old,b"bad")

    def test_dynamic_role_needs_exact_live_match(self):
        detail={"Target":{"Attribute":"Properties","Name":"Role","RequiresRecreation":"Never"},
                "Evaluation":"Dynamic","ChangeSource":"ResourceAttribute","CausingEntity":"ApiRole.Arn"}
        self.assertTrue(role_dependency("ApiLambda",detail,["ApiLambda"]))
        self.assertFalse(role_dependency("ApiLambda",detail,[]))
        detail["CausingEntity"]="UnexpectedRole.Arn"
        self.assertFalse(role_dependency("ApiLambda",detail,["ApiLambda"]))
    def test_conditional_permission_is_not_blanket_approved(self):
        r={"LogicalResourceId":"DeveloperPreflightInvokePermission","Action":"Modify","Replacement":"Conditional",
           "Details":[{"Target":{"Attribute":"Properties","Name":"FunctionName","RequiresRecreation":"Always"},
                       "Evaluation":"Dynamic","ChangeSource":"ResourceAttribute","CausingEntity":"GoogleWorkerLambda.Arn"}]}
        doc={"Status":"CREATE_COMPLETE","Changes":[{"ResourceChange":r}]}
        self.assertTrue(any("DeveloperPreflightInvokePermission" in e for e in assess("google",doc)))
        self.assertFalse(any("DeveloperPreflightInvokePermission" in e for e in assess("google",doc,{"roles":[],"permissions":["DeveloperPreflightInvokePermission"]})))
        r["Details"][0]["CausingEntity"]="UnrelatedLambda.Arn"
        self.assertTrue(any("DeveloperPreflightInvokePermission" in e for e in assess("google",doc,{"roles":[],"permissions":["DeveloperPreflightInvokePermission"]})))

if __name__=="__main__": unittest.main()
