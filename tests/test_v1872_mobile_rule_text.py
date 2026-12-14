"""V18.7.2 手機可讀的看盤規則文字對照。

背景：看盤規則對照原本只存在於 19 欄的 st.dataframe 內，手機寬度約 320px，
要橫向滑動才看到 ROI／命中率／單位盈虧等欄位，用家實際上等於看不到。
V18.7.2 把同一批已算好的數值另以文字行輸出，任何寬度都可閱讀。
"""

import ast
import unittest
from pathlib import Path

APP = Path(__file__).resolve().parents[1] / "FB-app.py"
SOURCE = APP.read_text(encoding="utf-8")


def load(name):
    for n in ast.parse(SOURCE).body:
        if isinstance(n, ast.FunctionDef) and n.name == name:
            ns = {}
            exec(compile(ast.Module(body=[n], type_ignores=[]), "<v1872>", "exec"), ns)
            return ns[name]
    raise AssertionError(f"{name} not found")


class RuleLineTests(unittest.TestCase):
    def setUp(self):
        self.fn = load("_follow_rule_line")
        self.info = {"status": "未入選", "n": 1201, "roi": 0.0328, "hit": 0.55,
                     "net": -3.32, "rv_net": 1.2, "rv_roi": -0.011, "rv_hit": 0.481,
                     "rule": "主隊近5場不敗 + 盤口降"}

    def test_two_lines_and_all_metrics(self):
        out = self.fn("讓球", "主隊 +0.5", self.info)
        self.assertEqual(len(out.split("  \n")), 2)
        for token in ("讓球", "主隊 +0.5", "未入選", "1,201", "+3.28%", "+55.00%",
                      "-3.32 U", "+1.20 U", "-1.10%", "+48.10%", "主隊近5場不敗"):
            self.assertIn(token, out)

    def test_missing_values_do_not_crash(self):
        out = self.fn("入球大小", None, {"status": "未入選"})
        self.assertIn("入球大小", out)
        self.assertIn("—", out)
        self.assertNotIn("None", out)
        self.assertNotIn("nan", out)

    def test_bad_numbers_fall_back(self):
        out = self.fn("角球大小", "大 9.5", {"n": "x", "roi": "y", "hit": None,
                                            "net": "", "rule": None})
        self.assertIn("角球大小", out)
        self.assertIn("—", out)


class WiringTests(unittest.TestCase):
    def test_text_block_rendered_after_table(self):
        src = SOURCE.split("def v162_render_follow_tab", 1)[1]
        self.assertIn("看盤規則對照（文字版", src)
        i_tbl = src.index("st.dataframe(_styled")
        i_txt = src.index("看盤規則對照（文字版")
        self.assertGreater(i_txt, i_tbl)

    def test_lines_collected_in_record_loop(self):
        src = SOURCE.split("def v162_render_follow_tab", 1)[1]
        loop = src[src.index("for _record in _rows.to_dict('records')"):]
        loop = loop[: loop.index("_display['看盤規則']")]
        self.assertIn("_lines.append(", loop)

    def test_release_bumped(self):
        self.assertIn("FB_APP_RELEASE = 'V18.7.10'", SOURCE)


if __name__ == "__main__":
    unittest.main()
