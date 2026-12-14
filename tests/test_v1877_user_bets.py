"""V18.7.7：用家下注 (賽前／即場／跟投) 不當重複注單；跟投可自訂即場盤口賠率；刪除前永久備份。"""
import ast
import re
import unittest
from pathlib import Path

import pandas as pd

APP = Path(__file__).resolve().parents[1] / "FB-app.py"
SOURCE = APP.read_text(encoding="utf-8")


def load_helper():
    ns = dict(pd=pd)
    for n in ast.parse(SOURCE).body:
        if isinstance(n, ast.FunctionDef) and n.name == '_v1877_is_user_bet':
            exec(compile(ast.Module(body=[n], type_ignores=[]), "<v1877>", "exec"), ns)
    return ns['_v1877_is_user_bet']


class UserBetFlag(unittest.TestCase):
    def test_flags(self):
        f = load_helper()
        df = pd.DataFrame({
            'ID': ['B2026121003360639320288504538463002', 'B202612100428550F', 'IP202612051327210',
                   'B2026120309354156669973283739811500', 'B2026120309354156669973283739811501'],
            'Note': [None, '用家跟投', None, None, None],
            'User_Stake': [0, 200, 200, 200, 0]})
        self.assertEqual(list(f(df)), [False, True, True, True, False])

    def test_missing_columns(self):
        f = load_helper()
        self.assertEqual(list(f(pd.DataFrame({'ID': ['B1', 'B2F']}))), [False, True])


class SourceGuards(unittest.TestCase):
    def test_audit_excludes_user_bets(self):
        i = SOURCE.index("def v11_data_audit(")
        seg = SOURCE[i:SOURCE.index("# 3) 同一比賽內資料不一致", i)]
        self.assertIn("dd = d.loc[~_v1877_is_user_bet(d)].copy()", seg)

    def test_delete_never_selects_user_bets(self):
        self.assertIn("sel = [i for i in sel if i not in _user_ids]", SOURCE)
        self.assertIn("if i.strip() and i.strip() not in _user_ids", SOURCE)

    def test_v152_audit_excludes_user_bets(self):
        self.assertIn("_pre = d[~_v1877_is_user_bet(d)]", SOURCE)

    def test_follow_form_custom_line_odds(self):
        self.assertIn("v1877_cu_", SOURCE)
        self.assertIn("_rec['Initial_Odds'] = float(_cu_odds)", SOURCE)
        # 來源模擬注不被修改：只改複製出的 _rec，且新列 Note=用家跟投、System_Stake=0
        i = SOURCE.index("_rec = dict(_src.iloc[0])")
        seg = SOURCE[i:i + 4500]
        self.assertIn("'Note': V162_USER_BET_NOTE", seg)
        self.assertIn("'System_Stake': 0.0", seg)
        self.assertNotIn("_dfw.loc[", seg)
        # 重複檢查含賠率，不同即場賠率可同時存在
        self.assertIn("(_dfw['Initial_Odds'], errors='coerce')", seg.replace("pd.to_numeric(", "(").replace("pd.to_numeric", ""))

    def test_archive_before_delete(self):
        a = SOURCE.index("_v1877_archive_rows(conn, deleted)")
        d = SOURCE.index("batched(conn, 'DELETE FROM public.\"football_bets\" WHERE \"ID\" IN :ids', deleted | write_ids)")
        self.assertLess(a, d)
        self.assertIn("def _v1877_restore_from_archive", SOURCE)
        self.assertIn("永久備份還原", SOURCE)

    def test_release(self):
        self.assertIn("FB_APP_RELEASE = 'V18.7.10'", SOURCE)


if __name__ == "__main__":
    unittest.main()
