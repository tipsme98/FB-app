"""V18.5.0 單一分頁執行：只有被選中的分頁程式碼會執行。

同時驗證 ?tab=N 網址參數、分頁選擇在 session 內保持、以及自動批次 /
修改注單模式下賽前分頁必須繼續渲染。
"""

import ast
from pathlib import Path
import re
import unittest

APP = Path(__file__).resolve().parents[1] / "FB-app.py"
SOURCE = APP.read_text(encoding="utf-8")

LABELS = ["📝 賽前建檔與投注", "👤 用家跟投", "⏱️ 即場賽事與預測",
          "⚖ 賽果結算與管理", "🤖 全局模型", "📅 時間維度盈虧記錄分析",
          "🎲 本金模擬與讓球驗證"]


def nodes(names):
    out = []
    for n in ast.parse(SOURCE).body:
        if isinstance(n, ast.FunctionDef) and n.name in names:
            out.append(n)
        elif isinstance(n, ast.Assign) and getattr(n.targets[0], "id", None) in names:
            out.append(n)
    return out


class QueryParams(dict):
    def get(self, key, default=None):
        return dict.get(self, key, default)


class Stub:
    """模擬 streamlit 的最小介面。"""

    def __init__(self, params=None, chosen=None):
        self.session_state = {}
        self.query_params = QueryParams(params or {})
        self._chosen = chosen
        self.calls = []

    def segmented_control(self, label, options, key=None, label_visibility=None):
        self.calls.append({"options": list(options), "key": key})
        if self._chosen is None:
            # 模擬 widget 由 session_state 取得現值
            return self.session_state.get(key)
        return self._chosen


def load(stub_module):
    ns = {"st": stub_module}
    exec(compile(ast.Module(body=nodes(["_V185_TAB_LABELS", "_V185_TAB_PARAM",
                                        "v185_active_tab"]), type_ignores=[]),
                 "<v185>", "exec"), ns)
    return ns


class ActiveTabTests(unittest.TestCase):
    def test_default_is_pre_match_tab(self):
        stub = Stub()
        fn = load(stub)["v185_active_tab"]
        self.assertEqual(fn(), LABELS[0])
        self.assertEqual(stub.session_state["_v185_main_tab"], LABELS[0])

    def test_query_param_index_selects_follow_tab(self):
        stub = Stub({"tab": "2"})
        fn = load(stub)["v185_active_tab"]
        self.assertEqual(fn(), LABELS[1])

    def test_query_param_last_index(self):
        stub = Stub({"tab": "7"})
        fn = load(stub)["v185_active_tab"]
        self.assertEqual(fn(), LABELS[6])

    def test_query_param_label_text(self):
        stub = Stub({"tab": LABELS[3]})
        fn = load(stub)["v185_active_tab"]
        self.assertEqual(fn(), LABELS[3])

    def test_invalid_query_param_falls_back_to_default(self):
        for raw in ("99", "0", "-1", "abc", ""):
            stub = Stub({"tab": raw})
            fn = load(stub)["v185_active_tab"]
            self.assertEqual(fn(), LABELS[0], raw)

    def test_session_choice_survives_rerun_without_query_param(self):
        stub = Stub()
        stub.session_state["_v185_main_tab"] = LABELS[2]
        fn = load(stub)["v185_active_tab"]
        self.assertEqual(fn(), LABELS[2])

    def test_deselect_falls_back_to_previous_choice(self):
        stub = Stub(chosen=None)
        stub.session_state["_v185_main_tab"] = LABELS[4]
        fn = load(stub)["v185_active_tab"]
        self.assertEqual(fn(), LABELS[4])

    def test_options_are_the_seven_main_tabs(self):
        stub = Stub()
        fn = load(stub)["v185_active_tab"]
        fn()
        self.assertEqual(stub.calls[0]["options"], LABELS)

    def test_query_param_never_rewritten(self):
        stub = Stub({"tab": "2"})
        fn = load(stub)["v185_active_tab"]
        fn()
        self.assertEqual(dict(stub.query_params), {"tab": "2"})


class StructureTests(unittest.TestCase):
    def main_body(self):
        fn = [n for n in ast.parse(SOURCE).body
              if isinstance(n, ast.FunctionDef) and n.name == "main"][0]
        return fn

    def test_no_top_level_st_tabs_for_the_seven_panels(self):
        """主分頁不可再用 st.tabs (它會執行全部分頁)。"""
        fn = self.main_body()
        top_level = [ast.unparse(n) for n in fn.body]
        self.assertFalse([n for n in top_level if n.startswith("t_pre,")])
        self.assertFalse([n for n in top_level
                          if re.match(r"^\w+(, \w+)* = st\.tabs\(", n)
                          and "賽前建檔與投注" in n])

    def test_each_panel_guarded_by_its_own_label(self):
        fn = self.main_body()
        guards = []
        for node in fn.body:
            if isinstance(node, ast.If):
                text = ast.unparse(node.test)
                if "!=" in text:      # 自動批次提示列，不是分頁守衛
                    continue
                for i in range(len(LABELS)):
                    if f"_V185_TAB_LABELS[{i}]" in text or (
                            i == 0 and "_v185_show_pre" in text):
                        guards.append(i)
        self.assertEqual(sorted(guards), list(range(7)))
        self.assertEqual(len(guards), 7)

    def test_pre_match_guard_also_covers_auto_batch_and_edit_mode(self):
        fn = self.main_body()
        assign = [n for n in fn.body if isinstance(n, ast.Assign)
                  and getattr(n.targets[0], "id", None) == "_v185_show_pre"]
        self.assertTrue(assign, "_v185_show_pre 未定義")
        text = ast.unparse(assign[0].value)
        self.assertIn("_v185_auto_running", text)
        self.assertIn("editing_bet_id", text)
        guard = [n for n in fn.body if isinstance(n, ast.If)
                 and "_v185_show_pre" in ast.unparse(n.test)]
        self.assertEqual(len(guard), 1)

    def test_settle_panel_forced_during_auto_settlement_steps(self):
        fn = self.main_body()
        assign = [n for n in fn.body if isinstance(n, ast.Assign)
                  and getattr(n.targets[0], "id", None) == "_v185_show_settle"]
        self.assertTrue(assign, "_v185_show_settle 未定義")
        text = ast.unparse(assign[0].value)
        self.assertIn("_v185_auto_running", text)
        self.assertIn("SETTLE_READ", text)
        self.assertIn("SETTLE_CONFIRM", text)
        guard = [ast.unparse(n.test) for n in fn.body
                 if isinstance(n, ast.If) and "_v185_show_settle" in ast.unparse(n.test)]
        self.assertEqual(len(guard), 1)
        self.assertIn("_V185_TAB_LABELS[3]", guard[0])

    def test_follow_rules_analysis_is_opt_in(self):
        """跟投分頁的看盤規則對照由開關控制；V18.7.0 起預設開啟（用家要求），
        並以容器層及磁碟快取避免每次重開都重算。"""
        fn = [n for n in ast.parse(SOURCE).body
              if isinstance(n, ast.FunctionDef) and n.name == "v162_render_follow_tab"][0]
        calls = [n for n in ast.walk(fn)
                 if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)
                 and n.func.id == "_follow_analysis"]
        self.assertEqual(len(calls), 1)
        guards = [ast.unparse(n.test) for n in ast.walk(fn)
                  if isinstance(n, ast.If) and "_v185_rules_on" in ast.unparse(n.test)]
        self.assertTrue(guards)
        toggle = [n for n in ast.walk(fn)
                  if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
                  and n.func.attr == "toggle"]
        self.assertTrue(toggle, "缺少控制開關")
        kw = {k.arg: ast.unparse(k.value) for k in toggle[0].keywords}
        self.assertEqual(kw.get("value"), "True")

    def test_release_bumped_to_18_5(self):
        match = re.search(r"FB_APP_RELEASE = 'V(\d+)\.(\d+)\.(\d+)'", SOURCE)
        self.assertIsNotNone(match)
        self.assertTrue((int(match.group(1)), int(match.group(2))) >= (18, 5))


if __name__ == "__main__":
    unittest.main()
