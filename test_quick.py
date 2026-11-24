import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from polygon_upload import load_problem
from quick import publish_batch
from qa import portable


class QuickTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.folder = Path(self.tmp.name)
        self.example = json.loads(Path(__file__).with_name("example.json").read_text(encoding="utf8"))

    def make(self, slug, minimal=True):
        data = dict(self.example, name=slug)
        if minimal:
            data.pop("checker", None)
            data.pop("validator", None)
        path = self.folder / (slug + ".json")
        path.write_text(json.dumps(data), encoding="utf8")
        return path

    def test_minimal_manifest(self):
        path = self.make("quick-minimal")
        problem = load_problem(path)
        self.assertEqual(problem["checker"]["name"], "token_checker.cpp")
        self.assertIn("checker", portable(path))

    def test_batch_starts_all_builds_first(self):
        a = self.make("quick-a")
        b = self.make("quick-b")
        events = []
        def fake_upload(api, problem, **kwargs):
            slug = problem["name"]
            events.append(("upload", slug))
            pid = 1 if slug == "quick-a" else 2
            kwargs["on_target"](pid)
            kwargs["on_package"](pid, pid+10, set(), 1)
        def fake_watch(api, pid, pkg, **kwargs):
            events.append(("watch", pid))
            return pid == 1
        with patch("quick.upload", side_effect=fake_upload), patch("quick.watch", side_effect=fake_watch):
            result = publish_batch([a,b], object(), lambda _:None, save_bank=False)
        self.assertEqual(events, [("upload","quick-a"),("upload","quick-b"),("watch",1),("watch",2)])
        self.assertEqual(result[0][1],"READY + VERIFIED")
        self.assertIn("chưa có", result[1][1])

    def test_bad_manifest_does_not_block_batch(self):
        good = self.make("quick-valid")
        bad = self.folder / "bad.json"
        bad.write_text("{}", encoding="utf8")
        def fake_upload(api, problem, **kwargs):
            kwargs["on_target"](8)
            kwargs["on_package"](8, 9, set(), 1)
        with patch("quick.upload", side_effect=fake_upload) as call, patch("quick.watch", return_value=True):
            result = publish_batch([bad,good,good], object(), lambda _:None, save_bank=False)
        self.assertEqual(call.call_count, 1)
        self.assertEqual(len(result), 3)
        self.assertEqual(sum(s=="LỖI" for _,s,_ in result),2)

