"""V18.6.0 三項修正的回歸測試。

1. 賽果日期模式要看到 Tipsme「延遲 (9) / 待定 (13)」賽事，並可作廢相關注單 (Void)。
2. 背景 CLV 快照／時段結算嚴格只在主裝置執行。
3. 數據質素檢查有容器層快取，賽前頁不再被迫重算。
"""

import ast
import json
import os
import tempfile
import time
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pandas as pd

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


def exec_nodes(names, ns):
    mod = ast.Module(body=nodes(names), type_ignores=[])
    exec(compile(mod, "<v186>", "exec"), ns)
    return ns


def page_html(rows, date_str, has_next=False, page=1):
    payload = {"props": {"pageProps": {"matchResults": rows, "hasNextPage": has_next,
                                       "page": page, "filters": {"date": date_str}}}}
    return ('<html><body><script id="__NEXT_DATA__" type="application/json">'
            + json.dumps(payload) + '</script></body></html>')


class DateResultsTests(unittest.TestCase):
    """延遲／待定賽事要出現在清單，但不得當成已完場。"""

    def setUp(self):
        def fetch(url, timeout=25, marker=None):
            date_str = url.split("date=")[1].split("&")[0]
            if date_str == "2026-11-28":
                rows = [
                    {"matchId": 116536, "matchStatus": "9", "matchTime": "03:00",
                     "home": "多德勒支", "away": "維迪斯", "leagueName": "荷蘭乙組聯賽",
                     "score": "0-0", "halfScore": "", "corner": "0-0",
                     "homeRedCard": "0", "awayRedCard": "0",
                     "homeYellowCard": "1", "awayYellowCard": "2"},
                    {"matchId": 116542, "matchStatus": "13", "matchTime": "03:00",
                     "home": "芬洛", "away": "華域克", "leagueName": "荷蘭乙組聯賽",
                     "score": "0-0", "halfScore": "", "corner": "0-0"},
                    {"matchId": 116700, "matchStatus": "8", "matchTime": "20:00",
                     "home": "格羅寧根", "away": "NAC", "leagueName": "荷蘭甲組聯賽",
                     "score": "1-2", "halfScore": "1-1", "corner": "3-4",
                     "homeRedCard": "0", "awayRedCard": "0",
                     "homeYellowCard": "2", "awayYellowCard": "3"},
                ]
                return page_html(rows, date_str)
            return page_html([], date_str)

        def kickoff(x):
            try:
                return datetime.strptime("2026-11-28 " + str(x.get("matchTime")), "%Y-%m-%d %H:%M").replace(tzinfo=HKT)
            except Exception:
                return None

        def score_pair(v):
            s = str(v or "").strip()
            if not s or "-" not in s:
                return None, None
            a, b = s.split("-")[:2]
            return int(a), int(b)

        ns = {"re": __import__("re"), "json": json, "datetime": datetime,
              "timedelta": timedelta, "HKT": HKT,
              "_tipsme_fetch_page_html": fetch, "_tipsme_hkt_kickoff": kickoff,
              "_tipsme_score_pair": score_pair}
        exec_nodes(["tipsme_fetch_day_results"], ns)
        self.fetch_day = ns["tipsme_fetch_day_results"]

    def test_delayed_and_tbd_matches_are_listed_without_result(self):
        matches, msg = self.fetch_day("2026-11-28")
        self.assertIsNotNone(matches)
        by_id = {m["hkjc_match_id"]: m for m in matches}
        self.assertEqual(set(by_id), {116536, 116542, 116700})

        delayed = by_id[116536]
        self.assertFalse(delayed["finished"])
        self.assertEqual(delayed["tipsme_state"], "delayed")
        self.assertIsNone(delayed["home_goal"])
        self.assertIsNone(delayed["away_goal"])
        self.assertIsNone(delayed["home_corner"])

        tbd = by_id[116542]
        self.assertEqual(tbd["tipsme_state"], "tbd")
        self.assertFalse(tbd["finished"])

        done = by_id[116700]
        self.assertTrue(done["finished"])
        self.assertEqual(done["tipsme_state"], "finished")
        self.assertEqual((done["home_goal"], done["away_goal"]), (1, 2))
        self.assertEqual((done["home_corner"], done["away_corner"]), (3, 4))

        self.assertIn("1 場已完場", msg)
        self.assertIn("2 場延期", msg)

    def test_delayed_matches_never_enter_auto_settlement_queue(self):
        matches, _ = self.fetch_day("2026-11-28")
        ns = {"pd": pd, "datetime": datetime, "HKT": HKT,
              "v14_find_duplicate_match": lambda *a, **k: None,
              "_v15_sched_date": lambda m: datetime.fromtimestamp(m["match_time"], HKT).date()}
        exec_nodes(["_v15_build_queue_date"], ns)
        queue = ns["_v15_build_queue_date"](matches, None, "2026-11-28")
        self.assertEqual([m["hkjc_match_id"] for m in queue], [116700])


class VoidTests(unittest.TestCase):
    """作廢：Void 狀態、零盈虧、本金退回、不動比分。"""

    def setUp(self):
        self.df = pd.DataFrame([
            {"ID": "B1", "Status": "Open", "Tipsme_Match_ID": "116536",
             "Home_Team": "多德勒支", "Away_Team": "維迪斯", "Match_Date": "2026-11-28",
             "System_Stake": "100", "User_Stake": "50", "System_Profit": None,
             "User_Profit": None, "Unit_Profit": None, "System_Payout": None,
             "User_Payout": None, "Result_Label": None, "Home_Goal": None, "Away_Goal": None},
            {"ID": "B2", "Status": "Open", "Tipsme_Match_ID": "116700",
             "Home_Team": "格羅寧根", "Away_Team": "NAC", "Match_Date": "2026-11-28",
             "System_Stake": "100", "User_Stake": "50", "System_Profit": None,
             "User_Profit": None, "Unit_Profit": None, "System_Payout": None,
             "User_Payout": None, "Result_Label": None, "Home_Goal": None, "Away_Goal": None},
        ])
        ns = {"re": __import__("re"), "pd": pd, "V15_VOID_LABEL": "⏸ 賽事延期作廢 (退回本金)",
              "v11_clean_name": lambda s: str(s or "").strip(),
              "v10_md_series": lambda d: d["Match_Date"]}
        exec_nodes(["v15_void_match_bets"], ns)
        self.void = ns["v15_void_match_bets"]

    def test_void_only_targets_the_given_match(self):
        new_df, voided = self.void(self.df, "116536")
        self.assertEqual(list(voided["ID"]), ["B1"])
        row = new_df[new_df["ID"] == "B1"].iloc[0]
        self.assertEqual(row["Status"], "Void")
        self.assertEqual(row["Result_Label"], "⏸ 賽事延期作廢 (退回本金)")
        self.assertEqual(float(row["System_Profit"]), 0.0)
        self.assertEqual(float(row["User_Profit"]), 0.0)
        self.assertEqual(float(row["System_Payout"]), 100.0)
        self.assertEqual(float(row["User_Payout"]), 50.0)
        self.assertTrue(pd.isna(row["Home_Goal"]))
        self.assertEqual(new_df[new_df["ID"] == "B2"].iloc[0]["Status"], "Open")

    def test_void_returns_none_when_nothing_open(self):
        new_df, voided = self.void(self.df, "999999")
        self.assertIsNone(voided)
        self.assertTrue((new_df["Status"] == "Open").all())

    def test_integrity_check_accepts_void_rows(self):
        ns = {"pd": pd}
        exec_nodes(["verify_db_integrity"], ns)
        df = pd.DataFrame([{"ID": "B" + "1" * 15, "Status": "Void", "Match": "A vs B"}])
        issues, stats = ns["verify_db_integrity"](df)
        self.assertEqual(stats["void"], 1)
        self.assertFalse([i for i in issues if "未知狀態" in i[1]])


class RunnerGateTests(unittest.TestCase):
    """主裝置模式開啟時，非主裝置不得自動執行背景工作。"""

    def load(self, mode_on, is_runner, hb_fresh=True):
        ns = {"st": type("S", (), {"session_state": {}}),
              "_v162_runner_mode_on": lambda: mode_on,
              "_v162_is_runner": lambda: is_runner,
              "_v162_hb_fresh": lambda: hb_fresh}
        exec_nodes(["_v162_runner_gate", "_v162_can_automate"], ns)
        return ns

    def test_runner_mode_off_allows_any_session(self):
        ns = self.load(False, False)
        self.assertFalse(ns["_v162_runner_gate"]())
        self.assertTrue(ns["_v162_can_automate"]())

    def test_runner_mode_on_blocks_viewers_even_when_heartbeat_stale(self):
        ns = self.load(True, False, hb_fresh=False)
        self.assertTrue(ns["_v162_runner_gate"]())
        self.assertFalse(ns["_v162_can_automate"]())

    def test_runner_mode_on_allows_runner(self):
        ns = self.load(True, True)
        self.assertFalse(ns["_v162_runner_gate"]())
        self.assertTrue(ns["_v162_can_automate"]())

    def test_unconfirmed_bet_flag_still_blocks_runner(self):
        ns = self.load(True, True)
        ns["st"].session_state["_v16410_bet_unconfirmed"] = ["B1"]
        self.assertFalse(ns["_v162_can_automate"]())


class AuditCacheTests(unittest.TestCase):
    """容器層快取：允許只讀快取，沒有快取時不強制計算。"""

    def setUp(self):
        self.path = os.path.join(tempfile.gettempdir(), "fb_app_v11_audit_cache_test.pkl")
        if os.path.exists(self.path):
            os.unlink(self.path)
        self.calls = []

        def compute(sig):
            self.calls.append(sig)
            return pd.DataFrame([{"類別": "重複注單", "嚴重程度": "🔴 高"}])

        ns = {"os": os, "time": time, "pickle": pickle_module(), "pd": pd,
              "_V11_AUDIT_STORE": {}, "_V11_AUDIT_TTL": 3600, "_V11_AUDIT_DISK": self.path,
              "_V11_AUDIT_HOLDER": {}, "_v14_sig_of": lambda d: "sig1",
              "_v11_data_audit_sig": compute}
        exec_nodes(["_v11_audit_disk_load", "_v11_audit_disk_save", "v11_get_audit"], ns)
        self.get_audit = ns["v11_get_audit"]
        self.store = ns["_V11_AUDIT_STORE"]
        self.df = pd.DataFrame([{"Status": "Settled"}])

    def tearDown(self):
        if os.path.exists(self.path):
            os.unlink(self.path)

    def test_read_only_lookup_does_not_compute(self):
        self.assertIsNone(self.get_audit(self.df, allow_compute=False))
        self.assertEqual(self.calls, [])

    def test_first_compute_then_container_cache_hit(self):
        first = self.get_audit(self.df)
        second = self.get_audit(self.df)
        self.assertEqual(len(self.calls), 1)
        self.assertIsNotNone(second)
        self.assertEqual(len(first), len(second))

    def test_disk_cache_survives_new_container_store(self):
        self.get_audit(self.df)
        self.store.clear()
        again = self.get_audit(self.df, allow_compute=False)
        self.assertIsNotNone(again)
        self.assertEqual(len(self.calls), 1)


def pickle_module():
    import pickle
    return pickle


if __name__ == "__main__":
    unittest.main()
