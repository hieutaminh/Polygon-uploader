import hashlib
import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from polygon_upload import UploadError, load_problem, signed_parameters, upload, assign_points, update_scores
from decimal import Decimal


class FakePolygon:
    def __init__(self, existing=False, fail=None):
        self.calls = []
        self.existing = existing
        self.fail = fail

    def call(self, method, **params):
        self.calls.append((method, params))
        if method == self.fail:
            raise UploadError("mock failure")
        if method == "problems.list":
            return [{"name": params["name"]}] if self.existing else []
        if method == "problem.create":
            return {"id": 123}
        if method == "problem.commitChanges":
            return {"committed": True, "conflictOccurred": False}
        if method == "problem.accesses":
            return []
        return None


class UploaderTests(unittest.TestCase):
    def setUp(self):
        self.example = Path(__file__).with_name("example.json")
        self.problem = load_problem(self.example)

    def test_signing(self):
        p = signed_parameters("problem.create", {"name": "a-b"}, "key", "secret", stamp=123, nonce="abcdef")
        expected = hashlib.sha512(b"abcdef/problem.create?apiKey=key&name=a-b&time=123#secret").hexdigest()
        self.assertEqual(p["apiSig"], "abcdef" + expected)

    def test_example(self):
        self.assertEqual(len(self.problem["tests"]), 7)
        self.assertEqual(sum(t["testUseInStatements"] for t in self.problem["tests"]), 2)
        self.assertEqual(sum(Decimal(t["testPoints"]) for t in self.problem["tests"]), Decimal(100))
        self.assertTrue(all(t["testPoints"] == "0.00" for t in self.problem["tests"] if t["testUseInStatements"]))

    def test_subtasks_and_rounding(self):
        tests = [{"testUseInStatements": i == 0} for i in range(8)]
        assign_points({"total_points": 4, "subtasks": [{"points": 2.4, "tests": [2,3,4]}, {"points": 1.6, "tests": [5,6,7,8]}]}, tests)
        self.assertEqual([t["testPoints"] for t in tests], ["0.00", "0.80", "0.80", "0.80", "0.40", "0.40", "0.40", "0.40"])
        assign_points({"total_points": 4}, tests)
        self.assertEqual(sum(Decimal(t["testPoints"]) for t in tests), Decimal(4))

    def test_native_generator_scores(self):
        p = load_problem(Path(__file__).with_name("examples") / "native-generator.json")
        self.assertEqual(len(p["score_plan"]), 10)
        self.assertEqual(sum(Decimal(t["testPoints"]) for t in p["score_plan"]), Decimal(100))

    def test_scores_only(self):
        problem = self.problem
        class ScoresAPI(FakePolygon):
            def __init__(self):
                super().__init__()
                self.remote = [{"index": t["testIndex"], "input": t["testInput"], "useInStatements": t["testUseInStatements"], "points": 0} for t in problem["tests"]]
            def call(self, method, **params):
                if method == "problems.list":
                    return [{"id": 123, "name": problem["name"], "accessType": "OWNER", "modified": False}]
                if method == "problem.tests":
                    return self.remote
                if method == "problem.saveTest":
                    self.remote[params["testIndex"] - 1]["points"] = params["testPoints"]
                return super().call(method, **params)
        api = ScoresAPI()
        api.remote[2]["input"] = api.remote[2]["input"].rstrip("\n") + " \n"
        logs = []
        self.assertEqual(update_scores(api, problem, log=logs.append), 123)
        self.assertTrue(any("Uniform scoring" in line for line in logs))
        self.assertTrue(api.remote[2]["input"].endswith(" \n"))
        self.assertEqual(sum(Decimal(t["points"]) for t in api.remote), Decimal(100))
        self.assertNotIn("problem.saveStatement", [m for m, _ in api.calls])
        self.assertIn("problem.enablePoints", [m for m, _ in api.calls])
        self.assertIn("problem.commitChanges", [m for m, _ in api.calls])
        api = ScoresAPI()
        api.remote[2]["input"] = "different content\n"
        self.assertEqual(update_scores(api, problem, log=lambda _: None), 123)
        self.assertEqual(api.remote[2]["input"], "different content\n")
        problem["scoring"] = {"subtasks": [{"points": 100, "tests": [3, 4, 5, 6, 7]}]}
        api = ScoresAPI()
        api.remote[2]["input"] = "different content\n"
        with self.assertRaises(UploadError):
            update_scores(api, problem, log=lambda _: None)
        self.assertNotIn("problem.enablePoints", [m for m, _ in api.calls])

    def test_mock_upload(self):
        api = FakePolygon()
        self.assertEqual(upload(api, self.problem, build=True, log=lambda _: None), 123)
        methods = [m for m, _ in api.calls]
        self.assertEqual(methods[:2], ["problems.list", "problem.create"])
        self.assertEqual(methods.count("problem.saveTest"), 7)
        self.assertEqual(methods[-3:], ["problem.commitChanges", "problem.setAccess", "problem.buildPackage"])
        self.assertIn(("problem.setAccess", {"problemId": 123, "login": "codeforces", "accessType": "READ"}), api.calls)
        for _, params in api.calls[2:]:
            self.assertEqual(params["problemId"], 123)

    def test_duplicate(self):
        api = FakePolygon(existing=True)
        with self.assertRaises(UploadError):
            upload(api, self.problem, log=lambda _: None)
        self.assertEqual(len(api.calls), 1)

    def test_partial_failure(self):
        api = FakePolygon(fail="problem.saveStatement")
        with self.assertRaisesRegex(UploadError, "Problem 123"):
            upload(api, self.problem, log=lambda _: None)
        self.assertNotIn("problem.commitChanges", [m for m, _ in api.calls])

    def test_bad_sample(self):
        data = json.loads(self.example.read_text(encoding="utf-8"))
        del data["tests"][0]["output"]
        with TemporaryDirectory() as d:
            path = Path(d) / "bad.json"
            path.write_text(json.dumps(data), encoding="utf-8")
            with self.assertRaises(UploadError):
                load_problem(path)


if __name__ == "__main__":
    unittest.main()
