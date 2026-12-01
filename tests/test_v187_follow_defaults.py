"""V18.7.0 用家跟投預設值的回歸測試。

1. 看盤規則對照預設開啟（欄位不再留空）。
2. 跟投注碼預設：讓球 200，入球大小／角球大小 100。
3. 看盤規則重播結果有磁碟快取，容器重啟後不必重算。
"""

import ast
import os
import pickle
import tempfile
import time
import unittest
from pathlib import Path

SOURCE = (Path(__file__).resolve().parents[1] / "FB-app.py").read_text(encoding="utf-8")


def nodes(names):
    out = []
    for n in ast.parse(SOURCE).body:
        if isinstance(n, ast.FunctionDef) and n.name in names:
            out.append(n)
        elif isinstance(n, ast.Assign) and getattr(n.targets[0], "id", None) in names:
            out.append(n)
    return out


class FollowDefaultsTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.mkdtemp()
        ns = {
            "os": os, "time": time, "pickle": pickle,
            "gettempdir": lambda: tmp,
        }
        exec(compile(ast.Module(body=nodes([
            "_V19_FOLLOW_DISK", "_V19_FOLLOW_TTL",
            "_v19_follow_disk_load", "_v19_follow_disk_save",
            "_v19_follow_disk_clear", "_follow_default_stake",
        ]), type_ignores=[]), "<v187>", "exec"), ns)
        self.ns = ns

    def test_stake_defaults(self):
        f = self.ns["_follow_default_stake"]
        self.assertEqual(f("讓球"), 200.0)
        self.assertEqual(f("入球大小"), 100.0)
        self.assertEqual(f("角球大小"), 100.0)
        self.assertEqual(f(None), 100.0)
        self.assertEqual(f(" 讓球 "), 200.0)

    def test_disk_cache_roundtrip(self):
        save, load = self.ns["_v19_follow_disk_save"], self.ns["_v19_follow_disk_load"]
        sig = (120, "2026-12-01", "B-1")
        save(sig, {"k": [1, 2, 3]})
        self.assertEqual(load(sig), {"k": [1, 2, 3]})
        self.assertIsNone(load((121, "2026-12-01", "B-2")))

    def test_disk_cache_expires(self):
        save, load = self.ns["_v19_follow_disk_save"], self.ns["_v19_follow_disk_load"]
        sig = (7, "2026-12-01", "A")
        save(sig, {"v": 1})
        path = self.ns["_V19_FOLLOW_DISK"]
        with open(path, "rb") as f:
            blob = pickle.load(f)
        blob["ts"] = time.time() - self.ns["_V19_FOLLOW_TTL"] - 60
        with open(path, "wb") as f:
            pickle.dump(blob, f)
        self.assertIsNone(load(sig))

    def test_disk_clear(self):
        save, clear = self.ns["_v19_follow_disk_save"], self.ns["_v19_follow_disk_clear"]
        save((1, "d", "i"), {"v": 1})
        self.assertTrue(os.path.exists(self.ns["_V19_FOLLOW_DISK"]))
        clear()
        self.assertFalse(os.path.exists(self.ns["_V19_FOLLOW_DISK"]))

    def test_rules_toggle_defaults_on(self):
        self.assertIn("value=True, key='v187_follow_rules'", SOURCE)
        self.assertNotIn("value=False, key='v185_follow_rules'", SOURCE)

    def test_stake_input_uses_helper(self):
        self.assertIn("value=_follow_default_stake(_bt)", SOURCE)


if __name__ == "__main__":
    unittest.main()
