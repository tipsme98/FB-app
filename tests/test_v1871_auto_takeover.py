"""V18.7.1 心跳逾期自動接手 (auto takeover) 的回歸測試。

背景：V18.6 把自動下注／時段結算／CLV 快照嚴格限制在「主裝置」分頁，
但當沒有任何分頁帶 runner=1 時，背景工作完全停擺，2026-12-01 15:00
泰國女足 vs 馬拉維女足因此沒有自動下注。V18.7.1 補回後備接手：
連續 12 分鐘沒有新鮮心跳時，載入中的分頁會自動標記為主裝置。
"""

import ast
import time
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

APP = Path(__file__).resolve().parents[1] / "FB-app.py"
SOURCE = APP.read_text(encoding="utf-8")
HKT = timezone(timedelta(hours=8))


def nodes(names):
    out = []
    for n in ast.parse(SOURCE).body:
        if isinstance(n, ast.FunctionDef) and n.name in names:
            out.append(n)
        elif isinstance(n, ast.Assign) and getattr(n.targets[0], "id", None) in names:
            out.append(n)
    return out


class FakeState(dict):
    pass


class FakeStreamlit:
    def __init__(self):
        self.session_state = FakeState()
        self.query_params = {}
        self.toasts = []

    def toast(self, *a, **k):
        self.toasts.append(a[0] if a else "")


class AutoTakeoverTests(unittest.TestCase):
    NAMES = [
        "V1648_RUNNER_KEY",
        "V1871_AUTO_TAKEOVER_KEY",
        "V1871_AUTO_TAKEOVER_SEC",
        "_v1648_auto_takeover",
        "_v162_is_runner",
        "_v162_runner_mode_on",
        "_v162_hb_write",
        "_v162_hb_fresh",
    ]

    def make(self, runner_mode=True, hb_age_min=None, auto=None, is_runner=False):
        hb = {"value": None}

        def hb_write():
            hb["value"] = time.time()
            return True

        def hb_fresh(max_min=12):
            if hb["value"] is None:
                return False
            return 0 <= (time.time() - hb["value"]) < max_min * 60

        st = FakeStreamlit()
        if auto is not None:
            st.session_state["_v1871_auto_takeover"] = auto
        st.session_state["_v1648_runner_selected"] = is_runner
        ns = {
            "st": st,
            "os": __import__("os"),
            "get_hkt_now": lambda: datetime.now(HKT),
            "_v16_clv_load": lambda: {"runner_mode": "1" if runner_mode else "0"},
            "V162_RUNNER_HB_FILE": "/nonexistent/hb.csv",
        }
        mod = ast.Module(body=nodes(self.NAMES), type_ignores=[])
        exec(compile(mod, "<v1871>", "exec"), ns)
        ns["_v162_hb_write"] = hb_write
        ns["_v162_hb_fresh"] = hb_fresh
        if hb_age_min is not None:
            hb["value"] = time.time() - hb_age_min * 60
        return ns, st, hb

    def test_takes_over_when_no_heartbeat(self):
        ns, st, hb = self.make(runner_mode=True)
        self.assertTrue(ns["_v1648_auto_takeover"]())
        self.assertTrue(ns["_v162_is_runner"]())
        self.assertEqual(st.query_params.get("runner"), "1")
        self.assertIsNotNone(hb["value"])
        self.assertIn("_v1871_claimed_at", st.session_state)

    def test_takes_over_when_heartbeat_stale(self):
        ns, st, hb = self.make(runner_mode=True, hb_age_min=20)
        self.assertTrue(ns["_v1648_auto_takeover"]())

    def test_stays_viewer_when_heartbeat_fresh(self):
        ns, st, hb = self.make(runner_mode=True, hb_age_min=2)
        self.assertFalse(ns["_v1648_auto_takeover"]())
        self.assertFalse(ns["_v162_is_runner"]())
        self.assertNotIn("runner", st.query_params)

    def test_existing_runner_refreshes_heartbeat_only(self):
        ns, st, hb = self.make(runner_mode=True, is_runner=True)
        self.assertFalse(ns["_v1648_auto_takeover"]())
        self.assertIsNotNone(hb["value"])
        self.assertNotIn("_v1871_claimed_at", st.session_state)

    def test_disabled_by_user_switch(self):
        ns, st, hb = self.make(runner_mode=True, auto=False)
        self.assertFalse(ns["_v1648_auto_takeover"]())
        self.assertFalse(ns["_v162_is_runner"]())

    def test_nothing_when_runner_mode_off(self):
        ns, st, hb = self.make(runner_mode=False)
        self.assertFalse(ns["_v1648_auto_takeover"]())
        self.assertFalse(ns["_v162_is_runner"]())


class WiringTests(unittest.TestCase):
    def test_gate_kept_and_takeover_called_in_main(self):
        self.assertIn("_v1648_auto_takeover()", SOURCE)
        main_src = SOURCE.split("def main():", 1)[1]
        head = main_src[:600]
        self.assertIn("_v1648_sync_runner()", head)
        self.assertIn("_v1648_auto_takeover()", head)

    def test_release_bumped(self):
        self.assertIn("FB_APP_RELEASE = 'V18.7.11'", SOURCE)

    def test_switch_present(self):
        self.assertIn('key="v1871_autotake"', SOURCE)


if __name__ == "__main__":
    unittest.main()
