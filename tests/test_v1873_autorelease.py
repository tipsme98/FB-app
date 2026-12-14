"""V18.7.3 自動核對並解除封鎖；待結算注單補讀 Odds_History。"""
import ast
import time
import unittest
from pathlib import Path
from types import SimpleNamespace

import pandas as pd

APP = Path(__file__).resolve().parents[1] / "FB-app.py"
SOURCE = APP.read_text(encoding="utf-8")


def load(names, ns):
    for n in ast.parse(SOURCE).body:
        if isinstance(n, ast.FunctionDef) and n.name in names:
            exec(compile(ast.Module(body=[n], type_ignores=[]), "<v1873>", "exec"), ns)
    return ns


class State(dict):
    """Mimic st.session_state (dict + attribute access)."""
    def __getattr__(self, k):
        try:
            return self[k]
        except KeyError:
            raise AttributeError(k)

    def __setattr__(self, k, v):
        self[k] = v


def make_ns(found, session, cloud=None, hashes=None):
    ns = dict(
        pd=pd, time=time, V1873_RELEASE_GAP_SEC=45,
        st=SimpleNamespace(session_state=session),
        _v16410_read_sql_status=lambda ids: found,
        _v19_read_frame=lambda cols, ids=None, **k: cloud,
        _V19_CORE_COLS=['ID', 'Status'], DB_COLUMNS=['ID', 'Status'],
        enforce_columns=lambda d, c: d, process_legacy_columns=lambda d: d,
        _v1873_oh_hashes_for=lambda ids: hashes if hashes is not None else {},
        _v1512_fp=lambda d: {str(r): 'fp-' + str(r) for r in d['ID']},
        get_hkt_now=lambda: __import__('datetime').datetime(2026, 12, 2, 12, 0, 0),
    )
    load({'_v16410_unconfirmed_ids', '_v1873_auto_release'}, ns)
    return ns


class AutoReleaseTests(unittest.TestCase):
    def sess(self, **kw):
        base = {'df_db': pd.DataFrame({'ID': ['A', 'B', 'C'], 'Status': ['Open', 'Open', 'Settled']}),
                '_v1641_sql_base': {'A': 'x', 'B': 'x', 'C': 'x'}}
        base.update(kw)
        return State(base)

    def test_no_flags_does_nothing(self):
        s = self.sess()
        self.assertIsNone(make_ns({}, s)['_v1873_auto_release']())

    def test_present_rows_release_without_touching_data(self):
        s = self.sess(_v16410_bet_unconfirmed=['A', 'B'])
        ns = make_ns({'A': 'Open', 'B': 'Open'}, s)
        self.assertTrue(ns['_v1873_auto_release'](force=True))
        self.assertNotIn('_v16410_bet_unconfirmed', s)
        self.assertEqual(list(s['df_db']['ID']), ['A', 'B', 'C'])

    def test_absent_bets_removed_from_session_and_base(self):
        s = self.sess(_v16410_bet_unconfirmed=['A', 'B'])
        ns = make_ns({'A': 'Open'}, s)
        self.assertTrue(ns['_v1873_auto_release'](force=True))
        self.assertEqual(sorted(s['df_db']['ID']), ['A', 'C'])
        self.assertNotIn('B', s['_v1641_sql_base'])
        self.assertIn('未見 1 張', s['_v1873_note'])

    def test_settle_conflict_reloads_cloud_rows(self):
        s = self.sess(_v16412_settle_unconfirmed=['A'])
        s['df_db'].loc[0, 'Status'] = 'Settled'          # 本 session 以為已結算
        cloud = pd.DataFrame({'ID': ['A'], 'Status': ['Open']})
        ns = make_ns({'A': 'Open'}, s, cloud=cloud, hashes={'A': 'h'})
        self.assertTrue(ns['_v1873_auto_release'](force=True))
        row = s['df_db'][s['df_db']['ID'] == 'A'].iloc[0]
        self.assertEqual(row['Status'], 'Open')
        self.assertEqual(s['_v1641_sql_base']['A'], 'fp-A')
        self.assertEqual(s['_v19_oh_hash']['A'], 'h')

    def test_unreadable_db_keeps_block(self):
        s = self.sess(_v16410_bet_unconfirmed=['A'])
        ns = make_ns(None, s)
        self.assertFalse(ns['_v1873_auto_release'](force=True))
        self.assertEqual(s['_v16410_bet_unconfirmed'], ['A'])
        self.assertEqual(len(s['df_db']), 3)

    def test_reload_failure_keeps_block(self):
        s = self.sess(_v16412_settle_unconfirmed=['A'])
        ns = make_ns({'A': 'Open'}, s, cloud=None)
        self.assertFalse(ns['_v1873_auto_release'](force=True))
        self.assertEqual(s['_v16412_settle_unconfirmed'], ['A'])

    def test_throttle(self):
        s = self.sess(_v16410_bet_unconfirmed=['A'], _v1873_last_try=time.time())
        self.assertIsNone(make_ns({'A': 'Open'}, s)['_v1873_auto_release']())
        self.assertIn('_v16410_bet_unconfirmed', s)


class WiringTests(unittest.TestCase):
    def test_sidebar_calls_auto_release_before_banner(self):
        i = SOURCE.index("_v1873_auto_release()\n    if (_v16410_unconfirmed_ids()")
        self.assertGreater(i, SOURCE.index('st.sidebar.subheader("☁️ 數據同步狀態看板")'))

    def test_save_db_blocked_path_records_real_reason(self):
        seg = SOURCE.split("def save_db(df", 1)[1][:900]
        self.assertIn("_v163_sql_err", seg)

    def test_bet_save_clears_stale_error(self):
        self.assertIn("st.session_state.pop('_v163_sql_err', None)   # V18.7.3", SOURCE)

    def test_follow_open_design_hydrates_odds_history(self):
        seg = SOURCE.split("def _follow_open_design", 1)[1].split("def _follow_rule_states", 1)[0]
        self.assertIn("_v19_ensure(d, ['Odds_History']", seg)
        self.assertLess(seg.index("_v19_ensure"), seg.index("json.loads"))

    def test_version(self):
        self.assertIn("FB_APP_RELEASE = 'V18.7.11'", SOURCE)


if __name__ == "__main__":
    unittest.main()
