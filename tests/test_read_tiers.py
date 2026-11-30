"""V19 兩層讀取：預設只讀核心欄、巨欄按需要補回、寫入前補回、指紋等價。

以假的 SQL 引擎記錄查詢，不需連線正式庫。
"""

import ast
from contextlib import contextmanager
import hashlib
from pathlib import Path
import re
import unittest

import pandas as pd

APP = Path(__file__).resolve().parents[1] / "FB-app.py"
SOURCE = APP.read_text(encoding="utf-8")

HEAVY = ("Home_Recent_Matches", "Away_Recent_Matches", "H2H_Records",
         "Home_League_Stats", "Away_League_Stats", "Bookmaker_Odds",
         "HKJC_Extra_Odds", "Odds_History")


def nodes(names):
    return [n for n in ast.parse(SOURCE).body
            if (isinstance(n, ast.FunctionDef) and n.name in names)
            or (isinstance(n, ast.Assign) and getattr(n.targets[0], "id", None) in names)]


def db_columns():
    match = re.search(r"^DB_COLUMNS = \[(.*?)^\]", SOURCE, re.S | re.M)
    return re.findall(r"'([^']+)'", match.group(1))


class SessionState(dict):
    pass


class Stub:
    def __init__(self):
        self.session_state = SessionState()


class FakeEngine:
    """記錄收到的 SQL；讀取由 FakePandas 代為回應。"""

    def __init__(self):
        self.statements = []

    @contextmanager
    def connect(self):
        yield self


class FakeCursor:
    def __init__(self, rows):
        self._rows = rows

    def fetchall(self):
        return self._rows


class FakePandas:
    """包著真 pandas，只改寫 read_sql_query 以模擬資料庫回應。"""

    def __init__(self, table, engine):
        self._table = table
        self._engine = engine
        self.queries = []

    def __getattr__(self, name):
        return getattr(pd, name)

    def read_sql_query(self, statement, conn, params=None):
        sql = str(statement)
        self.queries.append((sql, dict(params or {})))
        self._engine.statements.append(sql)
        selected = re.search(r"SELECT (.*?) FROM", sql, re.S).group(1)
        cols = [c.strip().strip('"') for c in selected.split(",")]
        ids = [v for k, v in (params or {}).items() if k.startswith("id")]
        frame = self._table
        if ids:
            frame = frame[frame["ID"].astype(str).isin(ids)]
        out = frame[[c for c in cols if c in frame.columns]].copy()
        for c in cols:
            if c not in out.columns:
                out[c] = pd.Series(dtype="object")
        return out[list(dict.fromkeys(cols))].reset_index(drop=True)


def build_namespace():
    st = Stub()
    columns = db_columns()
    table = pd.DataFrame({
        "ID": ["B1", "B2"],
        "Status": ["Open", "Settled"],
        "Match": ["甲 vs 乙", "丙 vs 丁"],
        "Home_Team": ["甲", "丙"],
        "Away_Team": ["乙", "丁"],
        "Bet_Type": ["入球大小", "入球大小"],
        "Odds_History": ['["a"]', '["b"]'],
        "HKJC_Extra_Odds": ['{"x":1}', '{"x":2}'],
        "H2H_Records": ['["h"]', '["h2"]'],
    })
    engine = FakeEngine()
    fake_pd = FakePandas(table, engine)
    namespace = {
        "pd": fake_pd,
        "st": st,
        "DB_COLUMNS": columns,
        "_v163_sql_engine": lambda: engine,
        "get_hkt_now": lambda: pd.Timestamp("2026-11-30 12:00:00"),
    }
    exec(compile(ast.Module(body=nodes(
        ["_V19_HEAVY_STORE", "_V19_FOLLOW_STORE", "_V19_WRITE_SEQ", "EMPTY_MD5",
         "_V19_HEAVY_COLS", "_V19_CORE_COLS", "_v19_quote", "_v19_read_frame",
         "_v19_oh_hashes", "_v19_merge_columns", "_v19_ensure", "_v19_heavy_all",
         "_v19_fill_from_cache", "_v19_hydrate_for_write"]), type_ignores=[]),
        str(APP), "exec"), namespace)
    return namespace, st, fake_pd, engine, table


class ReadLayer(unittest.TestCase):
    def setUp(self):
        self.ns, self.st, self.fake_pd, self.engine, self.table = build_namespace()

    def sql_seen(self):
        return [q for q, _ in self.fake_pd.queries]

    def test_default_projection_never_pulls_heavy_columns(self):
        frame = self.ns["_v19_read_frame"](self.ns["_V19_CORE_COLS"])
        self.assertIsNotNone(frame)
        sql = self.sql_seen()[-1]
        for col in HEAVY:
            self.assertNotIn(f'"{col}"', sql)
        self.assertEqual(len(self.ns["_V19_CORE_COLS"]), len(db_columns()) - len(HEAVY))
        self.assertIn('"Status"', sql)

    def test_core_projection_is_small(self):
        """核心欄只有 61 欄（不含 ID），巨欄全部不在其中。"""
        core = self.ns["_V19_CORE_COLS"]
        self.assertNotIsInstance(core, tuple)
        self.assertTrue(set(HEAVY).isdisjoint(core))

    def test_ensure_reads_only_requested_ids(self):
        frame = pd.DataFrame({"ID": ["B1", "B2"], "Odds_History": [None, None]})
        out = self.ns["_v19_ensure"](frame, ["Odds_History"], ids=["B1"])
        sql, params = self.fake_pd.queries[-1]
        self.assertIn('"ID" IN (:id0)', sql)
        for col in HEAVY:
            if col != "Odds_History":
                self.assertNotIn(f'"{col}"', sql)
        self.assertEqual(params, {"id0": "B1"})
        self.assertEqual(out.loc[out["ID"] == "B1", "Odds_History"].iloc[0], '["a"]')
        self.assertTrue(pd.isna(out.loc[out["ID"] == "B2", "Odds_History"].iloc[0]))

    def test_ensure_keeps_existing_content(self):
        frame = pd.DataFrame({"ID": ["B1"], "Odds_History": ['["keep"]']})
        out = self.ns["_v19_ensure"](frame, ["Odds_History"], ids=["B1"])
        self.assertEqual(out["Odds_History"].iloc[0], '["keep"]')

    def test_failure_never_fabricates_blanks(self):
        self.ns["_v163_sql_engine"] = lambda: None
        frame = pd.DataFrame({"ID": ["B1"], "Odds_History": ['["keep"]']})
        out = self.ns["_v19_ensure"](frame, ["Odds_History"], ids=["B1"])
        self.assertEqual(out["Odds_History"].iloc[0], '["keep"]')
        self.assertIsNone(self.ns["_v19_read_frame"](self.ns["_V19_CORE_COLS"]))

    def test_hydrate_for_write_covers_all_heavy_for_changed_rows(self):
        changed = pd.DataFrame({"ID": ["B2"], "Status": ["Settled"]})
        self.ns["_v19_hydrate_for_write"](changed)
        sql, params = self.fake_pd.queries[-1]
        for col in ("Odds_History", "HKJC_Extra_Odds", "H2H_Records"):
            self.assertIn(f'"{col}"', sql)
        self.assertEqual(params, {"id0": "B2"})

    def test_heavy_all_is_cached_until_write_stamp_changes(self):
        first = self.ns["_v19_heavy_all"](["Odds_History"])
        count = len(self.fake_pd.queries)
        second = self.ns["_v19_heavy_all"](["Odds_History"])
        self.assertEqual(len(self.fake_pd.queries), count)
        self.assertEqual(len(first), len(second))
        # 同一程序內其他 session 亦命中容器層快取
        self.st.session_state["_v19_write_stamp"] = 1
        self.ns["_v19_heavy_all"](["Odds_History"])
        self.assertEqual(len(self.fake_pd.queries), count)
        # 真正的寫入會推進 _V19_WRITE_SEQ 並清空容器層快取
        self.ns["_V19_WRITE_SEQ"][0] += 1
        self.ns["_V19_HEAVY_STORE"].clear()
        self.ns["_v19_heavy_all"](["Odds_History"])
        self.assertEqual(len(self.fake_pd.queries), count + 1)

    def test_write_aborts_when_history_cannot_be_read(self):
        """資料庫本來有賠率走勢、但讀取失敗 → 必須中止寫入，不可用空白覆蓋。"""
        self.st.session_state["_v19_oh_hash"] = {"B1": hashlib.md5(b'["a"]').hexdigest()}
        self.ns["_v163_sql_engine"] = lambda: None
        frame = pd.DataFrame({"ID": ["B1"], "Status": ["Settled"], "Odds_History": [None]})
        with self.assertRaises(RuntimeError):
            self.ns["_v19_hydrate_for_write"](frame)

    def test_write_allows_rows_that_were_empty_in_db(self):
        self.st.session_state["_v19_oh_hash"] = {"B1": self.ns["EMPTY_MD5"]}
        self.ns["_v163_sql_engine"] = lambda: None
        frame = pd.DataFrame({"ID": ["B1"], "Status": ["Open"], "Odds_History": [None]})
        out = self.ns["_v19_hydrate_for_write"](frame)
        self.assertEqual(list(out["ID"]), ["B1"])

    def test_oh_hashes_map(self):
        rows = [("B1", "abc"), ("B2", "def")]
        self.engine.execute = lambda *a, **k: FakeCursor(rows)
        self.assertEqual(self.ns["_v19_oh_hashes"](), {"B1": "abc", "B2": "def"})


class FingerprintEquivalence(unittest.TestCase):
    """核心快照（無 Odds_History 內容）與完整資料的指紋必須一樣。"""

    def build(self):
        ns, st, _, _, _ = build_namespace()
        exec(compile(ast.Module(body=nodes(["V1512_FP_COLS", "_RESULT_FP", "_v1512_fp"]),
                               type_ignores=[]), str(APP), "exec"), ns)
        ns["hashlib"] = hashlib
        return ns, st

    def row(self, **extra):
        base = {
            "ID": "B1", "Status": "Settled", "Bet_Type": "入球大小", "Selection": "Under",
            "Initial_Line": 2.5, "Initial_Odds": 1.95, "System_Stake": 0.0, "User_Stake": 0.0,
            "Result_Label": "贏", "System_Profit": 10.0, "User_Profit": 0.0, "Unit_Profit": 0.1,
            "Note": "", "Match_Date": "2026-11-20", "Date": "2026-11-20 12:00",
            "Match": "甲 vs 乙", "Home_Team": "甲", "Away_Team": "乙", "Half_Score": "1-0",
            "System_Payout": 0.0, "User_Payout": 0.0, "Tournament_Name": "測試",
            "Tournament_Category": "聯賽", "League_Size": 20, "Home_Rating": 1500,
            "Away_Rating": 1450, "Home_Form": "WWDLW", "Away_Form": "LWWDL",
            "Tipsme_Match_ID": 999001, "Home_Goal": 2, "Away_Goal": 1,
            "Home_Corner": 5, "Away_Corner": 3, "Home_Red": 0, "Away_Red": 0,
            "Home_Yellow": 1, "Away_Yellow": 2,
        }
        base.update(extra)
        return base

    def test_missing_history_content_matches_downloaded_content(self):
        ns, st = self.build()
        history = '[{"type": "入球大小", "line": 2.5, "upper": 1.9, "lower": 1.95}]'
        full = pd.DataFrame([self.row(Odds_History=history)])
        core = pd.DataFrame([self.row()])
        self.assertNotIn("Odds_History", core.columns)
        without_map = ns["_v1512_fp"](core)
        self.assertNotIn("Odds_History", core.columns)
        st.session_state["_v19_oh_hash"] = {"B1": hashlib.md5(history.encode()).hexdigest()}
        self.assertEqual(ns["_v1512_fp"](full), ns["_v1512_fp"](core))
        self.assertNotEqual(ns["_v1512_fp"](full), without_map)

    def test_changed_history_changes_fingerprint(self):
        ns, st = self.build()
        history = '["a"]'
        st.session_state["_v19_oh_hash"] = {"B1": hashlib.md5(history.encode()).hexdigest()}
        before = ns["_v1512_fp"](pd.DataFrame([self.row()]))
        st.session_state["_v19_oh_hash"] = {"B1": hashlib.md5(b'["a","b"]').hexdigest()}
        after = ns["_v1512_fp"](pd.DataFrame([self.row()]))
        self.assertNotEqual(before, after)

    def test_unrelated_columns_do_not_affect_fingerprint(self):
        ns, st = self.build()
        st.session_state["_v19_oh_hash"] = {"B1": hashlib.md5(b"[]").hexdigest()}
        left = ns["_v1512_fp"](pd.DataFrame([self.row()]))
        right = ns["_v1512_fp"](pd.DataFrame([self.row(Home_Possession=55, Gate="—")]))
        self.assertEqual(left, right)


if __name__ == "__main__":
    unittest.main()
