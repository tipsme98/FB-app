"""V18.7.6：時段結算二次核對（只比輸入欄）、結算失敗原因入日誌、自動補跑。"""
import ast
import re
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pandas as pd
from sqlalchemy import create_engine, event, text
from sqlalchemy.pool import StaticPool

APP = Path(__file__).resolve().parents[1] / "FB-app.py"
SOURCE = APP.read_text(encoding="utf-8")
FUNCS = {'_v1876_norm', '_v1876_slot_relaxed_check', '_v1876_try_catchup'}


def load(extra=None):
    ns = dict(pd=pd, re=re, timedelta=timedelta,
              _V1876_INPUT_COLS=('Bet_Type', 'Selection', 'Initial_Line', 'Initial_Odds', 'System_Stake',
                                 'User_Stake', 'Tipsme_Match_ID', 'Match_Date', 'Home_Team', 'Away_Team'),
              DB_COLUMNS=['ID', 'Status', 'Bet_Type', 'Selection', 'Initial_Line', 'Initial_Odds',
                          'System_Stake', 'User_Stake', 'Tipsme_Match_ID', 'Match_Date', 'Home_Team',
                          'Away_Team', 'Note', 'Odds_History', 'Home_Goal'],
              _V19_HEAVY_COLS=('Odds_History',), _V18_SETTLEMENT_COLUMNS=('Status', 'Home_Goal', 'Odds_History'),
              V1876_CATCHUP_GAP_SEC=20 * 60, V1876_CATCHUP_MAX_TRIES=3, V1876_CATCHUP_DAYS=3)
    ns.update(extra or {})
    for n in ast.parse(SOURCE).body:
        if isinstance(n, ast.FunctionDef) and n.name in FUNCS:
            exec(compile(ast.Module(body=[n], type_ignores=[]), "<v1876>", "exec"), ns)
    return ns


def engine_with_rows():
    eng = create_engine("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})

    @event.listens_for(eng, "connect")
    def _c(dbapi, _r):
        dbapi.isolation_level = None
        dbapi.execute("ATTACH DATABASE ':memory:' AS public")

    with eng.begin() as c:
        c.execute(text('CREATE TABLE public.football_bets ("ID" TEXT, "Status" TEXT, "Bet_Type" TEXT, "Selection" TEXT, '
                       '"Initial_Line" REAL, "Initial_Odds" REAL, "System_Stake" REAL, "User_Stake" REAL, '
                       '"Tipsme_Match_ID" TEXT, "Match_Date" TEXT, "Home_Team" TEXT, "Away_Team" TEXT, "Note" TEXT, '
                       '"Odds_History" TEXT, "Home_Goal" REAL)'))
        c.execute(text("INSERT INTO public.football_bets VALUES ('a','Open','讓球','主',-0.5,1.9,0,0,'116885','2026-12-04','甲','乙',NULL,'x',NULL)"))
        c.execute(text("INSERT INTO public.football_bets VALUES ('b','Open','大小','大',2.5,1.8,0,0,'116885','2026-12-04','甲','乙',NULL,'y',NULL)"))
    return eng


def session_frame(**over):
    base = pd.DataFrame({'ID': ['a', 'b'], 'Status': ['Settled', 'Settled'], 'Bet_Type': ['讓球', '大小'],
                         'Selection': ['主', '大'], 'Initial_Line': [-0.5, 2.5], 'Initial_Odds': [1.9, 1.8],
                         'System_Stake': [0, 0], 'User_Stake': [0, 0], 'Tipsme_Match_ID': ['116885.0', '116885'],
                         'Match_Date': ['2026-12-04', '2026-12-04'], 'Home_Team': ['甲', '甲'], 'Away_Team': ['乙', '乙'],
                         'Note': ['', ''], 'Odds_History': ['x', 'y'], 'Home_Goal': [1, 1]})
    for k, v in over.items():
        base[k] = v
    return base


class RelaxedCheckTests(unittest.TestCase):
    def run_check(self, frame):
        ns = load()
        eng = engine_with_rows()
        with eng.begin() as c:
            return ns['_v1876_slot_relaxed_check'](c, {'a': 'h', 'b': 'h'}, frame)

    def test_inputs_equal_passes_even_if_other_columns_differ(self):
        ok, why, diff = self.run_check(session_frame(Note=['跟投', '']))
        self.assertTrue(ok, why)
        self.assertEqual(diff, ['Note'])

    def test_changed_stake_is_rejected(self):
        ok, why, _ = self.run_check(session_frame(User_Stake=[100, 0]))
        self.assertFalse(ok)
        self.assertIn('User_Stake', why)

    def test_missing_row_is_rejected(self):
        ns = load()
        eng = engine_with_rows()
        with eng.begin() as c:
            ok, why, _ = ns['_v1876_slot_relaxed_check'](c, {'a': 'h', 'b': 'h', 'zz': 'h'}, session_frame())
        self.assertFalse(ok)

    def test_not_open_is_rejected(self):
        ns = load()
        eng = engine_with_rows()
        with eng.begin() as c:
            c.execute(text("UPDATE public.football_bets SET Status='Settled' WHERE ID='b'"))
            ok, why, _ = ns['_v1876_slot_relaxed_check'](c, {'a': 'h', 'b': 'h'}, session_frame())
        self.assertFalse(ok)
        self.assertIn('Open', why)


class NormTests(unittest.TestCase):
    def test_norm(self):
        n = load()['_v1876_norm']
        self.assertEqual(n(None), '')
        self.assertEqual(n(float('nan')), '')
        self.assertEqual(n('116885.0'), n('116885'))
        self.assertEqual(n('2026-12-04 00:00:00'), '2026-12-04')
        self.assertEqual(n(' 主 '), '主')


class CatchupTests(unittest.TestCase):
    def make(self, started=True, phase='closed'):
        now = datetime(2026, 12, 4, 9, 30)
        calls = []
        sess = {}
        ns = load(dict(
            get_hkt_now=lambda: now,
            st=SimpleNamespace(session_state=sess),
            _v15_status_phase=lambda r: phase, _v15_load_remote=lambda: {},
            _v18_start_slot_run=lambda key, day, t0, t1, claim=True: (calls.append((day.isoformat(), claim)) or started),
        ))
        # st.session_state.setdefault needs a dict-like object
        return ns, sess, calls

    def test_runs_oldest_day_first_without_claim(self):
        ns, sess, calls = self.make(started=True)
        self.assertTrue(ns['_v1876_try_catchup']())
        self.assertEqual(calls, [('2026-12-02', False)])

    def test_throttled_for_twenty_minutes(self):
        ns, sess, calls = self.make(started=False)
        ns['_v1876_try_catchup']()
        n = len(calls)
        self.assertFalse(ns['_v1876_try_catchup']())
        self.assertEqual(len(calls), n)

    def test_not_started_while_batch_running(self):
        ns, sess, calls = self.make(phase='running')
        self.assertFalse(ns['_v1876_try_catchup']())
        self.assertEqual(calls, [])

    def test_max_tries_per_day(self):
        ns, sess, calls = self.make(started=True)
        sess['_v1876_catchup_tries'] = {'2026-12-02': 3, '2026-12-03': 3}
        ns['_v1876_try_catchup']()
        self.assertEqual(calls, [('2026-12-04', False)])


class WiringTests(unittest.TestCase):
    def test_wiring(self):
        self.assertIn("_v1876_slot_relaxed_check(conn, slot_expected, changed)", SOURCE)
        self.assertIn("changed_ids = set(_slot_exp0) & set(ids)", SOURCE)
        self.assertIn("return _v1876_try_catchup() if cfg and cfg.get('settlement_slots') else False", SOURCE)
        self.assertIn("_warn_settle += f\" 原因：{_why_settle[:240]}\"", SOURCE)
        self.assertIn("if claim and not _v18_claim_slot(engine, key):", SOURCE)


if __name__ == '__main__':
    unittest.main()
