import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import bank
import author
import polygon_upload as uploader
from test_uploader import FakePolygon


class UpdateAPI(FakePolygon):
    def call(self, method, **params):
        if method == "problems.list":
            return [{"id":321,"revision":7,"accessType":"OWNER","modified":False,
                     "name":"tutor-sum-two-integers"}]
        if method == "problem.packages":
            if any(m=="problem.buildPackage" for m,_ in self.calls):
                return [{"id":99,"revision":7,"state":"READY"}]
            return []
        if method == "problem.invocations":
            return [{"id":4,"status":"FINISHED","violateTag":False}]
        return super().call(method, **params)


class V2Tests(unittest.TestCase):
    def setUp(self):
        self.path = Path(__file__).with_name("example.json")
        self.p = uploader.load_problem(self.path)

    def test_target_and_generated_tests(self):
        api = UpdateAPI()
        self.p["generators"]=[{"name":"gen.cpp","file":"int main(){}"}]
        self.p["script"]="gen 2 > 8"
        uploader.upload(api,self.p,update=321,wait=True,build=True,log=lambda _:None)
        self.assertNotIn("problem.create",[m for m,_ in api.calls])
        test = next(v for m,v in api.calls if m=="problem.saveTest")
        self.assertEqual(test["problemId"],321)
        self.assertFalse(test["checkExisting"])
        self.assertTrue(any(m=="problem.saveScript" for m,_ in api.calls))

    def test_wrong_target(self):
        api = UpdateAPI()
        with self.assertRaises(uploader.UploadError):
            uploader.upload(api,self.p,update=123)
        self.assertFalse(api.calls)

    def test_failed_package(self):
        class Failed(UpdateAPI):
            def call(self,method,**params):
                if method=="problem.packages":
                    return [{"id":8,"state":"FAILED","comment":"compile error"}]
                return super().call(method,**params)
        with self.assertRaises(uploader.UploadError):
            uploader.watch(Failed(),321,8,log=lambda _:None)

    def test_bank(self):
        with tempfile.TemporaryDirectory() as temp, patch.dict(os.environ,LOCALAPPDATA=temp):
            slug=bank.put(self.path)
            bank.classify(slug,"Dễ","Buổi 1")
            bank.bind(slug,321)
            bank.put(self.path)
            self.assertEqual(bank.rows("Buổi 1")[0]["pid"],321)
            self.assertEqual(json.loads(bank.manifest(slug))["name"],slug)

    def test_retry_reads_only(self):
        api=uploader.Polygon("dummy","dummy")
        with patch.object(api,"_send",side_effect=[uploader.TransientError("busy"),[]]) as send, patch("time.sleep"):
            self.assertEqual(api.call("problems.list"),[])
            self.assertEqual(send.call_count,2)
        with patch.object(api,"_send",side_effect=uploader.TransientError("lost")) as send:
            with self.assertRaises(uploader.TransientError):
                api.call("problem.create",name="x")
            self.assertEqual(send.call_count,1)

    def test_ai_draft(self):
        import io
        obj={"status":"completed","output":[{"content":[{"type":"output_text","text":self.path.read_text(encoding="utf8")}]}]}
        with tempfile.TemporaryDirectory() as temp, patch.dict(os.environ,OPENAI_API_KEY="dummy"), patch("author.urlopen",return_value=io.BytesIO(json.dumps(obj).encode())):
            author.draft("mảng",1,Path(temp),"mock",log=lambda _:None)
            self.assertEqual(len(list(Path(temp).glob("*.json"))),1)

