#!/usr/bin/env python3
"""
android-ui-files のテスト（標準ライブラリの unittest のみ）。

    python3 -m unittest -v test_ui_files.py

testdata/sample の解析結果（クラスの種類・画面名・関連付け）が
testdata/sample/expected.json と一致することと、各部品の動きを確かめる。
"""
import csv
import io
import json
import os
import re
import tempfile
import unittest
from contextlib import redirect_stderr

import ui_files as uf

HERE = os.path.dirname(os.path.abspath(__file__))
SAMPLE = os.path.join(HERE, "testdata", "sample")


def scan(root=SAMPLE, keywords=("画面",), excludes=()):
    with redirect_stderr(io.StringIO()):
        return uf.scan_project(root, list(excludes), list(keywords), verbose=False)


def short(i):
    return i.replace("c:com.example.", "c:")


def edge_lines(data):
    return sorted("%s -> %s : %s" % (short(e["f"]), short(e["t"]), ",".join(e["via"])) for e in data["edges"])


class SampleTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = scan()
        with open(os.path.join(SAMPLE, "expected.json"), encoding="utf-8") as f:
            cls.expected = json.load(f)
        cls.cls = {c["fqn"].replace("com.example.", ""): c for c in cls.data["classes"]}
        cls.lay = {l["name"]: l for l in cls.data["layouts"]}

    def test_classes_match_expected(self):
        actual = {k: {"kind": c["kind"], "screen": [s["name"] for s in c["screen"]]} for k, c in self.cls.items()}
        self.assertEqual(actual, self.expected["classes"])

    def test_layout_screens_match_expected(self):
        actual = {k: [s["name"] for s in l["screen"]] for k, l in self.lay.items()}
        self.assertEqual(actual, self.expected["layouts"])

    def test_edges_match_expected(self):
        actual, expected = edge_lines(self.data), self.expected["edges"]
        missing = sorted(set(expected) - set(actual))
        extra = sorted(set(actual) - set(expected))
        self.assertFalse(missing or extra, "\n足りない:\n  %s\n余分:\n  %s" % ("\n  ".join(missing), "\n  ".join(extra)))

    def test_every_kind_is_covered(self):
        self.assertEqual({c["kind"] for c in self.data["classes"]}, set(uf.KINDS))

    def test_test_and_build_dirs_are_excluded(self):
        names = {c["name"] for c in self.data["classes"]}
        self.assertNotIn("FakeActivity", names)
        self.assertNotIn("GeneratedActivity", names)

    def test_non_ui_class_is_not_listed(self):
        self.assertNotIn("app.util.StringUtil", self.cls)
        self.assertIn("app.util.NotificationHelper", self.cls)  # レイアウトを使うので「その他」

    def test_indirect_inheritance(self):
        self.assertEqual(self.cls["app.ui.home.HomeFragment"]["chain"], ["BaseFragment", "Fragment"])

    def test_comments_inside_blocks_are_ignored(self):
        all_names = {s["name"] for c in self.data["classes"] for s in c["screen"]}
        all_names |= {s["name"] for l in self.data["layouts"] for s in l["screen"]}
        # クラスの中・関数の中・ルート要素の中・<data> の中・文字列の中
        for ng in ("メイン画面へ", "詳細画面", "設定画面へ", "ライセンス画面", "エラー画面", "アイコン画面", "編集画面"):
            self.assertNotIn(ng, all_names - {"メイン画面", "ユーザー詳細画面", "設定画面"})
        self.assertEqual([s["name"] for s in self.cls["app.ui.home.HomeFragment"]["screen"]], ["ホーム画面"])

    def test_layout_variants_are_merged(self):
        self.assertEqual([v["qualifier"] for v in self.lay["activity_login"]["variants"]], ["", "land"])

    def test_external_classes_in_layout(self):
        self.assertIn("androidx.navigation.fragment.NavHostFragment", self.lay["activity_main"]["external"])
        self.assertIn("androidx.recyclerview.widget.RecyclerView", self.lay["fragment_home"]["external"])

    def test_launcher_and_roots(self):
        self.assertTrue(self.cls["app.ui.login.LoginActivity"]["launcher"])
        self.assertEqual(self.data["roots"][0], "c:com.example.app.ui.login.LoginActivity")
        orphans = {short(r) for r in self.data["orphanRoots"]}
        self.assertEqual(orphans, {"c:app.ui.home.BaseFragment", "c:app.ui.home.OrphanFragment",
                                   "c:app.util.NotificationHelper"})
        self.assertFalse(self.lay["layout_unused"]["reached"])

    def test_edge_refs_point_to_code_first(self):
        e = next(e for e in self.data["edges"] if e["t"] == "l:activity_login" and e["f"].startswith("c:"))
        self.assertEqual(e["refs"][0]["via"], "setContentView")
        self.assertTrue(e["refs"][0]["file"].endswith("LoginActivity.kt"))

    def test_broken_xml_warns(self):
        self.assertTrue(any("activity_legacy.xml" in w for w in self.data["meta"]["warnings"]))

    def test_keyword_option(self):
        data = scan(keywords=["ダイアログ"])
        cls = {c["name"]: c for c in data["classes"]}
        lay = {l["name"]: l for l in data["layouts"]}
        self.assertEqual([s["name"] for s in cls["ConfirmDialogFragment"]["screen"]], ["確認ダイアログ"])
        self.assertEqual([s["name"] for s in cls["LoadingDialog"]["screen"]], ["読み込み中ダイアログ"])
        self.assertEqual([s["name"] for s in lay["dialog_confirm"]["screen"]], ["確認ダイアログ"])
        self.assertEqual(cls["LoginActivity"]["screen"], [])

    def test_exclude_option(self):
        data = scan(excludes=["lib/*"])
        self.assertNotIn("RoundButton", {c["name"] for c in data["classes"]})


class PhraseTest(unittest.TestCase):
    def ph(self, text, kws=("画面",)):
        return uf.screen_phrases(uf.clean_comment(text), list(kws))

    def test_basic(self):
        self.assertEqual(self.ph("/** ログイン画面 */"), ["ログイン画面"])
        self.assertEqual(self.ph("// 【設定画面】"), ["設定画面"])
        self.assertEqual(self.ph("<!-- ユーザー詳細を表示する画面です -->"), ["ユーザー詳細を表示する画面"])
        self.assertEqual(self.ph("// Login画面"), ["Login画面"])

    def test_multiple(self):
        self.assertEqual(self.ph("// ログイン画面とホーム画面"), ["ログイン画面", "ホーム画面"])
        self.assertEqual(self.ph("/**\n * A画面\n * B画面\n */"), ["A画面", "B画面"])

    def test_not_screen_name(self):
        self.assertEqual(self.ph("// 画面遷移はしない"), [])
        self.assertEqual(self.ph("// TODO 画面回転対応"), [])
        self.assertEqual(self.ph("// 画面サイズを取得"), [])
        self.assertEqual(self.ph("// 一覧画面一覧"), [])


class ParseTest(unittest.TestCase):
    def test_supers_kotlin(self):
        self.assertEqual(uf.parse_supers("(ctx: Context) : FrameLayout(ctx), View.OnClickListener ", True),
                         [("FrameLayout", True), ("View.OnClickListener", False)])
        self.assertEqual(uf.parse_supers("<T : View> : RecyclerView.Adapter<VH<T>>() ", True),
                         [("RecyclerView.Adapter", True)])
        self.assertEqual(uf.parse_supers(" : Fragment(R.layout.x) ", True), [("Fragment", True)])
        self.assertEqual(uf.parse_supers("(val a: Int)", True), [])

    def test_supers_java(self):
        self.assertEqual(uf.parse_supers(" extends BaseActivity<Foo> implements A, B.C ", False),
                         [("BaseActivity", True), ("A", False), ("B.C", False)])

    def test_comment_assignment(self):
        src = ("// ファイル先頭: A画面\npackage x\n\n/** B画面 */\nclass A : Fragment() {\n"
               "    // C画面へ\n    fun f() {}\n}\n\n// D画面\nclass B : Fragment()\n\nfun g() {\n    // E画面\n}\n")
        decls, _ = uf.parse_source(src, "x.kt", ":app", True)
        by = {d.name: [s["name"] for s in uf.screen_entries(d.screen, ["画面"])] for d in decls}
        self.assertEqual(by, {"A": ["A画面", "B画面"], "B": ["D画面"]})

    def test_nested_and_companion(self):
        src = ("package p\nclass Outer {\n  companion object Factory { fun make() = Outer() }\n"
               "  inner class Inner : RecyclerView.ViewHolder(v)\n}\n")
        decls, _ = uf.parse_source(src, "x.kt", ":app", True)
        self.assertEqual(sorted(d.fqn for d in decls), ["p.Outer", "p.Outer.Inner"])

    def test_class_without_body_ends_at_line(self):
        src = "package p\nclass A : Activity()\nclass B(\n  val x: Int\n)\n  : Fragment()\n{\n}\n"
        decls, _ = uf.parse_source(src, "x.kt", ":app", True)
        sup = {d.name: d.supers for d in decls}
        self.assertEqual(sup, {"A": [("Activity", True)], "B": [("Fragment", True)]})

    def test_binding_name(self):
        self.assertEqual(uf.layout_binding_name("activity_main"), "ActivityMainBinding")
        self.assertEqual(uf.layout_binding_name("item_2col"), "Item2colBinding")


class CliTest(unittest.TestCase):
    def test_outputs(self):
        with tempfile.TemporaryDirectory() as d:
            html, csvp, js = (os.path.join(d, n) for n in ("o.html", "o.csv", "o.json"))
            with redirect_stderr(io.StringIO()):
                self.assertEqual(uf.main([SAMPLE, "-o", html, "--csv", csvp, "--json", js, "-q"]), 0)
            with open(html, encoding="utf-8") as f:
                page = f.read()
            self.assertNotIn(uf.DATA_MARKER, page)
            self.assertIn("LoginActivity", page)
            # 外部リソースを読み込まない（xmlns などの文字列以外に http を含まない）
            self.assertFalse(re.search(r"""(src|href)\s*=\s*["']?https?:""", page))
            self.assertNotIn("@import", page)
            with open(csvp, encoding="utf-8-sig", newline="") as f:
                rows = list(csv.reader(f))
            self.assertEqual(rows[0], uf.CSV_HEADER)
            kinds = {r[0] for r in rows[1:]}
            self.assertEqual(kinds, {"クラス", "レイアウト"})
            with open(js, encoding="utf-8") as f:
                self.assertEqual(len(json.load(f)["classes"]), len(scan()["classes"]))


if __name__ == "__main__":
    unittest.main()
