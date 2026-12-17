import unittest
from deploy_multi_sport_cutover import canonical_changes,quiescent,immutable_put

class Guards(unittest.TestCase):
    def test_change_details_order_ignored_not_content(self):
        a={"ResourceChange":{"LogicalResourceId":"A","Action":"Modify","Replacement":"False","Details":[{"x":1},{"x":2}]}}
        b={"ResourceChange":{"LogicalResourceId":"A","Action":"Modify","Replacement":"False","Details":[{"x":2},{"x":1}]}}
        self.assertEqual(canonical_changes([a]),canonical_changes([b]))
        b["ResourceChange"]["Replacement"]="True"
        self.assertNotEqual(canonical_changes([a]),canonical_changes([b]))
    def test_running_jobs_block(self):
        class States:
            def list_executions(self,**kw): return {"executions":[{}]}
        with self.assertRaises(ValueError): quiescent(States())
    def test_owner_attestation_covers_only_access_denied(self):
        class Denied(Exception):
            response={"Error":{"Code":"AccessDenied"}}
        class States:
            def list_executions(self,**kw): raise Denied()
        with self.assertRaises(ValueError): quiescent(States())
        self.assertTrue(all(v=="UNVERIFIED_READ_DENIED" for v in quiescent(States(),owner_confirmed=True).values()))
        class Running:
            def list_executions(self,**kw): return {"executions":[{}]}
        with self.assertRaises(ValueError): quiescent(Running(),owner_confirmed=True)
    def test_idle_jobs_ok(self):
        class States:
            def list_executions(self,**kw): return {"executions":[]}
        quiescent(States())
    def test_immutable_conflict_never_writes(self):
        import io
        class S3:
            def get_object(self,**kw): return {"Body":io.BytesIO(b"existing")}
            def put_object(self,**kw): raise AssertionError("must not write")
        with self.assertRaises(ValueError): immutable_put(S3(),"x",b"new")
if __name__=="__main__": unittest.main()
