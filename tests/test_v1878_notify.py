"""V18.7.8：Telegram 跟投提醒 — 條件判斷、訊息內容、去重登記、發送失敗重試。"""
import ast
import re
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pandas as pd

APP = Path(__file__).resolve().parents[1] / "FB-app.py"
SOURCE = APP.read_text(encoding="utf-8")
NAMES = {'_v1878_conditions', '_v1878_fmt_stake', '_v1878_build_message', '_v1878_candidates',
         '_v1878_kickoff', '_v1878_tick', '_v1878_tick_core', '_v1878_beat', '_v1878_hkt_naive',
         '_v1877_is_user_bet', '_follow_rule_line', '_v162_follow_record_time'}
CONSTS = {'V1878_RULES', 'V1878_MIN_MET', 'V1878_RECENT_HOURS', 'V1878_MAX_PER_TICK', 'V1878_APP_URL',
          'V1878_TG_USERNAME', 'V1878_NOTIFY_TABLE'}
NOW = datetime(2026, 12, 11, 20, 0)


class FakeSt:
    def __init__(self):
        self.session_state = {}


def load(**over):
    ns = dict(pd=pd, re=re, datetime=datetime, timedelta=timedelta, HKT=None,
              get_hkt_now=lambda: NOW, st=FakeSt(), tipsme_fetch_match_info=lambda m: {'kickoff': NOW + timedelta(minutes=25)})
    for n in ast.parse(SOURCE).body:
        if isinstance(n, ast.FunctionDef) and n.name in NAMES:
            exec(compile(ast.Module(body=[n], type_ignores=[]), "<v1878>", "exec"), ns)
        elif isinstance(n, ast.Assign) and any(getattr(t, 'id', '') in CONSTS for t in n.targets):
            exec(compile(ast.Module(body=[n], type_ignores=[]), "<v1878c>", "exec"), ns)
    ns.update(over)
    return ns


def bet(i, **kw):
    r = dict(ID=i, Date='2026-12-11 19:35', Status='Open', Tournament_Name='日職', Match='甲 vs 乙',
             Match_Date='2026-12-11', Bet_Type='讓球', Selection='Home', Initial_Line=-0.75, Initial_Odds=1.95,
             System_Stake=0, User_Stake=0, Note=None, Tipsme_Match_ID='123', Model_Prob=0.55, Market_Prob=0.51,
             Edge=0.04, Gate='ok')
    r.update(kw)
    return r


class Conditions(unittest.TestCase):
    def test_counts(self):
        ns = load()
        c = ns['_v1878_conditions']
        self.assertEqual(c(dict(n=150, roi=0.05, net=7.5, hit=0.6))[0], ['樣本', 'ROI', '單位盈虧', '命中率'])
        self.assertEqual(c(dict(n=150, roi=0.02, net=3.0, hit=0.5))[0], ['樣本'])   # 嚴格大於
        self.assertEqual(c(dict(n=50, roi=0.04, net=2, hit=0.56))[0], ['ROI', '命中率'])
        self.assertEqual(c({})[0], [])
        self.assertEqual(c(dict(n=None, roi=None))[0], [])


class Message(unittest.TestCase):
    def test_content(self):
        ns = load()
        info = dict(status='模擬候選', rule='R1', n=120, roi=0.05, hit=0.58, net=6.0,
                    rv_net=-6.0, rv_roi=-0.05, rv_hit=0.42)
        m = ns['_v1878_build_message']('日職', '甲 vs 乙', NOW + timedelta(minutes=25),
                                       [{'row': bet('B1'), 'info': info}], NOW)
        for part in ('甲 vs 乙', '日職', '12-11 20:25', '還有 25 分鐘', '讓球 Home -0.75 @1.95', '系統模擬注',
                     '符合 4/4', '看盤規則對照', '樣本 120', 'ROI +5.00%', '命中 +58.00%', '單位盈虧 +6.00 U',
                     '規則 R1', 'Edge 0.040', '?tab=2'):
            self.assertIn(part, m)
        self.assertNotIn('**', m)
        self.assertLessEqual(len(m), 3900)


class Candidates(unittest.TestCase):
    def test_filter(self):
        ns = load(HKT=timezone(timedelta(hours=8)))
        df = pd.DataFrame([bet('B1'), bet('B2F', Note='用家跟投', User_Stake=200),
                           bet('B3', Date='2026-12-11 10:00'), bet('B4', Status='Settled'),
                           bet('IP5', Bet_Type='讓球 (即場)', User_Stake=100)])
        got = ns['_v1878_candidates'](df, NOW)
        self.assertEqual(list(got['ID']), ['B1'])
        # V18.7.11：主程式 get_hkt_now() 是 aware (UTC+8)，相減不可再拋 TypeError
        aware = datetime(2026, 12, 11, 20, 0, tzinfo=timezone(timedelta(hours=8)))
        self.assertEqual(list(ns['_v1878_candidates'](df, aware)['ID']), ['B1'])


class Tick(unittest.TestCase):
    def setup(self, states, claimed=None, send_ok=True, ko_min=25):
        sent, store = [], set(claimed or [])
        ns = load(tipsme_fetch_match_info=lambda m: {'kickoff': NOW + timedelta(minutes=ko_min)})
        ns['_v1878_secret'] = lambda n: 'tok'
        ns['_v1878_already'] = lambda ids: {i for i in ids if i in store}
        def claim(ids, state):
            got = [i for i in sorted(set(ids)) if i not in store]
            store.update(got)
            return got
        ns['_v1878_claim'] = claim
        ns['_v1878_unclaim'] = lambda ids: store.difference_update(ids)
        ns['_follow_analysis'] = lambda df: {'ok': 1}
        ns['_follow_rule_states'] = lambda df, c, d: states
        def send(m):
            sent.append(m)
            return (send_ok, '已發送' if send_ok else 'boom')
        return ns, sent, store, send

    def df(self):
        return pd.DataFrame([bet('B1'), bet('B2', Bet_Type='入球大小', Selection='Under', Initial_Line=2.5),
                             bet('B3', Match='丙 vs 丁', Tipsme_Match_ID='456')])

    GOOD = dict(status='模擬候選', rule='R', n=150, roi=0.05, hit=0.6, net=7.5)
    ONE = dict(status='模擬候選', rule='R', n=150, roi=0.01, hit=0.5, net=1.0)

    def test_sends_only_qualified_once(self):
        ns, sent, store, send = self.setup({'B1': self.GOOD, 'B2': self.ONE, 'B3': self.ONE})
        r = ns['_v1878_tick'](self.df(), send=send)
        self.assertEqual(len(sent), 1)
        self.assertEqual(r['sent'], 1)
        self.assertIn('讓球 Home', sent[0])
        self.assertNotIn('Under', sent[0])
        r2 = ns['_v1878_tick'](self.df(), send=send)   # 再跑一次不重複
        self.assertEqual(len(sent), 1)
        self.assertEqual(r2['sent'], 0)

    def test_send_failure_unclaims_for_retry(self):
        ns, sent, store, send = self.setup({'B1': self.GOOD, 'B2': self.ONE, 'B3': self.ONE}, send_ok=False)
        r = ns['_v1878_tick'](self.df(), send=send)
        self.assertEqual(r['sent'], 0)
        self.assertNotIn('B1', store)      # 取消登記 → 下次重試
        self.assertIn('boom', r['msg'])

    def test_late_not_sent(self):
        ns, sent, store, send = self.setup({'B1': self.GOOD, 'B2': self.ONE, 'B3': self.ONE}, ko_min=-30)
        ns['_v1878_tick'](self.df(), send=send)
        self.assertEqual(sent, [])
        self.assertIn('B1', store)         # 已登記為 late，不再重算

    def test_missing_info_not_claimed(self):
        ns, sent, store, send = self.setup({})
        ns['_v1878_tick'](self.df(), send=send)
        self.assertEqual(sent, [])
        self.assertEqual(store, set())

    def test_no_token_noop(self):
        ns, sent, store, send = self.setup({'B1': self.GOOD})
        ns['_v1878_secret'] = lambda n: ''
        r = ns['_v1878_tick'](self.df(), send=send)
        self.assertEqual(sent, [])
        self.assertEqual(r['msg'], '未設定 Token')


class Wiring(unittest.TestCase):
    def test_hooks(self):
        self.assertIn("_fr2(_v1878_fragment_body)()", SOURCE)
        self.assertIn("_v1878_render_settings()", SOURCE)
        self.assertIn("FB_APP_RELEASE = 'V18.7.11'", SOURCE)
        self.assertNotIn("TELEGRAM_BOT_TOKEN = '", SOURCE)   # 不得把 token 寫進程式碼


if __name__ == "__main__":
    unittest.main()
