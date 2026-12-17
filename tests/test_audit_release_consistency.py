"""Offline checks for the read-only archive comparator."""
import io
from pathlib import Path
import tempfile
import unittest
import zipfile
from scripts.audit_release_consistency import compare_archive, compare_bytes, object_bytes, compare_frontend_config


class AuditTests(unittest.TestCase):
    def test_comparison_distinguishes_source_bytes_from_zip_packaging(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            (root / "handler.py").write_bytes(b"print(1)")
            for compression in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED):
                stream = io.BytesIO()
                with zipfile.ZipFile(stream, "w", compression=compression) as z:
                    z.writestr("handler.py", b"print(1)")
                self.assertEqual(compare_archive(stream.getvalue(), {"handler.py": "handler.py"}, root)["status"], "MATCH")
                self.assertEqual(compare_archive(stream.getvalue(), {"other.py": "handler.py"}, root)["source_entries"]["other.py"]["status"], "MISSING")
            (root / "handler.py").write_bytes(b"print(2)")
            self.assertEqual(compare_archive(stream.getvalue(), {"handler.py": "handler.py"}, root)["status"], "REVIEW")

    def test_unexpected_python_entry_is_not_silently_accepted(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            (root / "handler.py").write_bytes(b"ok")
            stream = io.BytesIO()
            with zipfile.ZipFile(stream, "w") as z:
                z.writestr("handler.py", b"ok")
                z.writestr("other.py", b"unexpected")
            self.assertEqual(compare_archive(stream.getvalue(), {"handler.py": "handler.py"}, root)["status"], "REVIEW")

    def test_byte_mismatch_and_size_limit(self):
        self.assertEqual(compare_bytes(b"a", b"b")["status"], "DIFFERENT")
        class Store:
            def get_object(self, **kwargs):
                return {"Body": io.BytesIO(b"too large"), "ContentLength": 9}
        with self.assertRaises(ValueError):
            object_bytes(Store(), "fixture", "test", 2)

    def test_generated_config_quoted_and_unquoted_keys(self):
        url = "https://example.invalid/dev"
        for raw in (b'window.AFL_CONFIG = {"apiBaseUrl": "https://example.invalid/dev"};',
                    b"window.AFL_CONFIG = { apiBaseUrl: 'https://example.invalid/dev' };"):
            self.assertEqual(compare_frontend_config(raw, url)["status"], "MATCH")
        self.assertEqual(compare_frontend_config(b'{"apiBaseUrl":"https://other.invalid/dev"}', url)["status"], "DIFFERENT")

    def test_iam_policy_fallback_never_claims_effective_permission(self):
        from scripts.audit_release_consistency import audit_runtime_permissions
        class Denied(Exception):
            response = {"Error": {"Code": "AccessDenied"}}
        class IAM:
            def simulate_principal_policy(self, **kwargs):
                raise Denied()
            def list_role_policies(self, **kwargs):
                return {"PolicyNames": ["recovery"]}
            def list_attached_role_policies(self, **kwargs):
                return {"AttachedPolicies": []}
            def get_role_policy(self, **kwargs):
                return {"PolicyDocument": {"Statement": [{"Effect": "Allow", "Action": ["states:RedriveExecution", "states:DescribeStateMachineForExecution"], "Resource": "*"}]}}
        result = audit_runtime_permissions(IAM())
        self.assertEqual(result["status"], "UNVERIFIED")
        self.assertEqual(result["identity_policy_matches"]["states:RedriveExecution"], [{"effect": "Allow", "conditional": False}])
