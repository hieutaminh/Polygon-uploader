"""Tests for complete-group subtasks and test_plan / total_tests."""
import json
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path

from polygon_upload import UploadError, load_problem, upload
from test_uploader import FakePolygon

GEN = {"name": "gen.cpp", "code": "int main(){}\n"}


class GroupsAndPlanTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = json.loads(Path(__file__).with_name("example.json").read_text(encoding="utf-8"))

    def load(self, **changes):
        data = dict(self.base, **changes)
        path = Path(self.tmp.name) / "p.json"
        path.write_text(json.dumps(data), encoding="utf-8")
        return load_problem(path)

    def test_plan_expands_script_and_subtasks(self):
        p = self.load(generators=[GEN], total_points=100, subtask_policy="complete_group",
                      subtasks=[{"points": 30, "tests": [3, 4, 5]}, {"points": 70, "tests": [6, 7], "depends_on": [1]}],
                      test_plan=[{"generator": "gen", "args": "10", "count": 2, "subtask": 1},
                                 {"generator": "gen", "args": "200000", "count": "auto", "subtask": 2}],
                      total_tests=15)
        lines = p["script"].splitlines()
        self.assertEqual(lines[0], "gen 10 8 > 8")
        self.assertEqual(lines[-1], "gen 200000 15 > 15")
        self.assertEqual(len(p["score_plan"]), 15)
        self.assertEqual(sum(Decimal(t["testPoints"]) for t in p["score_plan"]), Decimal(100))
        groups = {g["group"]: g for g in p["groups"]}
        self.assertEqual(groups["1"]["pointsPolicy"], "COMPLETE_GROUP")
        self.assertEqual(groups["2"]["dependencies"], "1")
        self.assertEqual(groups["0"]["pointsPolicy"], "EACH_TEST")
        by_index = {t["testIndex"]: t for t in p["score_plan"]}
        self.assertEqual(by_index[1]["testGroup"], "0")
        self.assertEqual(by_index[9]["testGroup"], "1")
        self.assertEqual(by_index[10]["testGroup"], "2")

    def test_total_tests_mismatch(self):
        with self.assertRaises(UploadError):
            self.load(total_tests=9)
        with self.assertRaises(UploadError):
            self.load(generators=[GEN], test_plan=[{"generator": "gen", "count": 3}], total_tests=12)
        with self.assertRaises(UploadError):
            self.load(generators=[GEN], test_plan=[{"generator": "nope", "count": 3}])

    def test_upload_sends_groups(self):
        p = self.load(generators=[GEN], subtasks=[{"points": 40, "tests": [3, 4, 5, 6, 7]},
                                                   {"points": 60, "tests": [], "policy": "complete_group"}],
                      test_plan=[{"generator": "gen", "args": "5", "count": 3, "subtask": 2}])
        api = FakePolygon()
        upload(api, p, log=lambda _: None)
        methods = [m for m, _ in api.calls]
        self.assertIn("problem.enableGroups", methods)
        self.assertLess(methods.index("problem.enableGroups"), methods.index("problem.saveTest"))
        saved = [v for m, v in api.calls if m == "problem.saveTestGroup"]
        self.assertEqual([g["pointsPolicy"] for g in saved], ["EACH_TEST", "EACH_TEST", "COMPLETE_GROUP"])
        generated = [v for m, v in api.calls if m == "problem.saveTest" and v["testIndex"] > 7]
        self.assertEqual({v["testGroup"] for v in generated}, {"2"})

    def test_no_subtasks_no_groups(self):
        api = FakePolygon()
        upload(api, self.load(), log=lambda _: None)
        self.assertNotIn("problem.enableGroups", [m for m, _ in api.calls])



class ProblemLinkTests(unittest.TestCase):
    URL = "https://polygon.codeforces.com/p8QBTdc/CoanMeoDiLac/dhsphn26-mai-che"

    def archive(self, streamed):
        import io, zipfile
        raw = io.BytesIO()
        target = raw
        if streamed:  # unseekable output forces data descriptors (flag bit 3)
            class Pipe(io.RawIOBase):
                def __init__(self, sink): self.sink = sink
                def writable(self): return True
                def write(self, b): return self.sink.write(b)
            target = Pipe(raw)
        with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr("tests/01", "1 2\n" * 1000)
            z.writestr("problem.xml", f'<problem revision="1" url="{self.URL}"></problem>')
        return raw.getvalue()

    def fetch(self, data):
        import io
        from unittest.mock import patch
        from polygon_upload import problem_link
        class API:
            key, secret, last_request = "k", "s", 0.0
            def call(self, method, **params):
                return [{"id": 5, "state": "READY"}, {"id": 7, "state": "FAILED"}]
        with patch("polygon_upload.urlopen", return_value=io.BytesIO(data)), patch("time.sleep"):
            return problem_link(API(), 653220)

    def test_reads_link_from_package(self):
        self.assertEqual(self.fetch(self.archive(False)), self.URL)
        self.assertEqual(self.fetch(self.archive(True)), self.URL)


if __name__ == "__main__":
    unittest.main()
