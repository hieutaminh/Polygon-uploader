import unittest

from polygon_upload import grant_codeforces, grant_codeforces_all, UploadError


class MockAPI:
    def __init__(self):
        self.calls = []
    def call(self, method, **params):
        self.calls.append((method, params))
        if method == "problems.list":
            return [
                {"id": 1, "name": "owned-a", "accessType": "OWNER"},
                {"id": 2, "name": "owned-b", "accessType": "OWNER"},
                {"id": 3, "name": "shared", "accessType": "WRITE"},
                {"id": 4, "name": "deleted", "accessType": "OWNER", "deleted": True},
                {"id": 5, "name": "owned-c", "accessType": "OWNER"},
            ]
        if method == "problem.accesses":
            if params["problemId"] == 2:
                return [{"login":"codeforces","accessType":"WRITE"}]
            return []
        if method == "problem.setAccess" and params["problemId"] == 5:
            raise UploadError("mock protected problem")


class AccessTests(unittest.TestCase):
    def test_all_only_owned_and_preserve_access(self):
        api = MockAPI()
        self.assertEqual(grant_codeforces_all(api, log=lambda _: None), 1)
        self.assertEqual([p["problemId"] for m,p in api.calls if m == "problem.setAccess"], [1,5])
        self.assertTrue(all(p["login"] == "codeforces" and p["accessType"] == "READ"
                            for m,p in api.calls if m == "problem.setAccess"))

    def test_create_direct(self):
        api = MockAPI()
        self.assertTrue(grant_codeforces(api, 1, preserve_existing=False))
        self.assertEqual(api.calls, [("problem.setAccess", {"problemId":1,"login":"codeforces","accessType":"READ"})])
