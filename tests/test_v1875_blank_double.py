"""V18.7.5：BET 寫入防呆 — 數值欄空白字串、NUL 字元、壞欄自動隔離、真實錯誤句不被截掉。"""
import ast
import unittest
from pathlib import Path

import pandas as pd
from sqlalchemy import create_engine, event, text
from sqlalchemy.pool import StaticPool

APP = Path(__file__).resolve().parents[1] / "FB-app.py"
SOURCE = APP.read_text(encoding="utf-8")
NAMES = {'_V1875Probe', '_v1875_root_msg', '_v1875_numeric_columns', '_v1875_clean_frame',
         '_v1875_insert_rows'}


def load():
    ns = dict(pd=pd, _V1875_BLANK={'', 'nan', 'NaN', 'None', 'NA', 'N/A', 'null', 'NULL', '<NA>'})
    for n in ast.parse(SOURCE).body:
        nm = getattr(n, 'name', None)
        if nm in NAMES:
            exec(compile(ast.Module(body=[n], type_ignores=[]), "<v1875>", "exec"), ns)
    return ns


def make_engine():
    eng = create_engine("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})

    @event.listens_for(eng, "connect")
    def _c(dbapi, _rec):
        dbapi.isolation_level = None
        dbapi.execute("ATTACH DATABASE ':memory:' AS public")

    @event.listens_for(eng, "begin")
    def _b(conn):
        conn.exec_driver_sql("BEGIN")

    with eng.begin() as c:
        c.execute(text('CREATE TABLE public.football_bets ("ID" TEXT, "Note" TEXT, "League_Size" DOUBLE PRECISION, '
                       '"Initial_Odds" DOUBLE PRECISION, "Selection" TEXT)'))
        c.execute(text("CREATE TRIGGER public.bad_sel BEFORE INSERT ON football_bets "
                       "WHEN NEW.Selection = 'BAD' BEGIN SELECT RAISE(ABORT, 'invalid input syntax for type double precision'); END"))
    return eng


class CleanFrameTests(unittest.TestCase):
    def test_blank_numeric_becomes_null_and_text_kept(self):
        ns = load()
        df = pd.DataFrame({'ID': ['a', 'b'], 'League_Size': ['', 12], 'Initial_Odds': [' ', '1.85'],
                           'Note': ['', 'x\x00y']})
        out = ns['_v1875_clean_frame'](df, {'League_Size', 'Initial_Odds'})
        self.assertTrue(pd.isna(out.loc[0, 'League_Size']))
        self.assertEqual(out.loc[1, 'League_Size'], 12)
        self.assertTrue(pd.isna(out.loc[0, 'Initial_Odds']))
        self.assertEqual(out.loc[1, 'Initial_Odds'], 1.85)
        self.assertEqual(out.loc[1, 'Note'], 'xy')
        self.assertEqual(out.loc[0, 'Note'], '')

    def test_nan_text_is_none(self):
        ns = load()
        df = pd.DataFrame({'ID': ['a', 'b'], 'Note': [float('nan'), 'x']}, dtype=object)
        out = ns['_v1875_clean_frame'](df, set())
        self.assertTrue(pd.isna(out.loc[0, 'Note']))


class RootMsgTests(unittest.TestCase):
    def test_deepest_message_first(self):
        ns = load()
        try:
            try:
                raise ValueError("invalid input syntax for type double precision: \"\"")
            except ValueError as inner:
                raise RuntimeError("Execution failed on sql 'INSERT INTO ...' " + "x" * 400) from inner
        except RuntimeError as e:
            msg = ns['_v1875_root_msg'](e)
        self.assertTrue(msg.startswith("ValueError: invalid input syntax"))


class InsertRowsTests(unittest.TestCase):
    def test_numeric_columns_detected(self):
        ns = load()
        eng = make_engine()
        with eng.begin() as c:
            cols = ns['_v1875_numeric_columns'](c, 'football_bets')
        self.assertEqual(cols, {'League_Size', 'Initial_Odds'})

    def test_clean_batch_inserts_without_fallback(self):
        ns = load()
        eng = make_engine()
        df = pd.DataFrame({'ID': ['a', 'b'], 'Note': ['', None], 'League_Size': [12.0, None],
                           'Initial_Odds': [1.9, 2.0], 'Selection': ['H', 'A']})
        with eng.begin() as c:
            bad = ns['_v1875_insert_rows'](c, df, 'football_bets')
        self.assertEqual(bad, [])
        with eng.connect() as c:
            self.assertEqual(c.execute(text('select count(*) from public.football_bets')).scalar(), 2)

    def test_bad_column_is_isolated_and_rest_saved(self):
        ns = load()
        eng = make_engine()
        df = pd.DataFrame({'ID': ['a', 'b', 'c'], 'Note': ['n1', 'n2', 'n3'], 'League_Size': [12.0, 12.0, 12.0],
                           'Initial_Odds': [1.9, 2.0, 2.1], 'Selection': ['H', 'BAD', 'A']})
        with eng.begin() as c:
            bad = ns['_v1875_insert_rows'](c, df, 'football_bets')
        self.assertEqual([(r, col) for r, col, _ in bad], [('b', 'Selection')])
        self.assertIn('double precision', bad[0][2])
        with eng.connect() as c:
            rows = c.execute(text('select "ID","Note","Selection" from public.football_bets order by 1')).fetchall()
        self.assertEqual(rows, [('a', 'n1', 'H'), ('b', 'n2', None), ('c', 'n3', 'A')])


class WiringTests(unittest.TestCase):
    def test_save_uses_new_helpers_and_release(self):
        self.assertIn("_v1875_insert_rows(conn, changed, table_name)", SOURCE)
        self.assertIn("_v1875_clean_frame(changed, _v1875_numeric_columns(conn, table_name))", SOURCE)
        self.assertIn("_v1875_root_msg(e, 200)", SOURCE)
        self.assertIn("FB_APP_RELEASE = 'V18.7.11'", SOURCE)


if __name__ == '__main__':
    unittest.main()
