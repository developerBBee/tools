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
import shutil
import tempfile
import time
import unittest
from contextlib import redirect_stderr, redirect_stdout

import ui_files as uf

HERE = os.path.dirname(os.path.abspath(__file__))
SAMPLE = os.path.join(HERE, "testdata", "sample")
VARIANT_SAMPLE = os.path.join(HERE, os.pardir, "android-common", "testdata", "variant-sample")


def scan(root=SAMPLE, keywords=("画面",), excludes=(), variant=None):
    with redirect_stderr(io.StringIO()):
        return uf.scan_project(root, list(excludes), list(keywords), verbose=False, variant=variant)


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


class BuildVariantTest(unittest.TestCase):
    """android-common/testdata/variant-sample（ケースの番号は CASES.md）。"""

    @classmethod
    def setUpClass(cls):
        cls.data = scan(VARIANT_SAMPLE)
        with open(os.path.join(HERE, "testdata", "variant-expected.json"), encoding="utf-8") as f:
            cls.expected = json.load(f)
        cls.cls = {short_v(c["id"]): c for c in cls.data["classes"]}
        cls.files = {v["path"]: v for l in cls.data["layouts"] for v in l["variants"]}

    def test_matches_expected(self):
        d, exp = self.data, self.expected
        self.assertEqual({k: {"kind": c["kind"], "sourceSet": c["sourceSet"], "inLabel": c["inLabel"],
                              "reached": c["reached"]} for k, c in self.cls.items()}, exp["classes"])
        self.assertEqual({p: {"inLabel": v["inLabel"], "note": v["note"]} for p, v in self.files.items()},
                         exp["layoutFiles"])
        self.assertEqual(sorted("%s -> %s : %s" % (short_v(e["f"]), short_v(e["t"]), e["inLabel"] or "すべて")
                                for e in d["edges"]), exp["edges"])
        for key in ("roots", "orphanRoots", "outsideRoots"):
            self.assertEqual([short_v(x) for x in d[key]], exp[key], key)

    def test_same_fqcn_is_kept_per_source_set(self):
        # ケース 4: free と paid の SettingsActivity を別々に残し、それぞれ自分のレイアウトだけにつなぐ
        free, paid = self.cls["c:SettingsActivity@free"], self.cls["c:SettingsActivity@paid"]
        self.assertTrue(free["file"].startswith("app/src/free/"))
        self.assertTrue(paid["file"].startswith("app/src/paid/"))
        targets = lambda nid: {e["t"] for e in self.data["edges"] if e["f"] == nid}
        self.assertEqual(targets(free["id"]), {"l:activity_settings_free"})
        self.assertEqual(targets(paid["id"]), {"l:activity_settings_paid"})

    def test_latest_flavor_is_not_test(self):
        # ケース 2
        self.assertEqual(self.cls["c:LatestFeature"]["inLabel"], "latest のみ")

    def test_custom_source_dir(self):
        # ケース 3: flavors/paid/java は paid のソースセット
        self.assertEqual(self.cls["c:PremiumHelper"]["sourceSet"], "paid")
        self.assertEqual(self.files["app/flavors/paid/res/layout/premium_banner.xml"]["inLabel"], "paid のみ")

    def test_outside_build(self):
        # ケース 1: 登録されていない src/old のクラスは「ビルド外」、そこからの参照も「ビルド外」
        old = self.cls["c:OldScreenActivity"]
        self.assertEqual(old["in"], [])
        self.assertFalse(old["reached"])
        self.assertNotIn(old["id"], self.data["roots"])
        edge = next(e for e in self.data["edges"] if e["f"] == old["id"])
        self.assertEqual(edge["in"], [])
        self.assertEqual(self.data["meta"]["outsideDirs"][1], ["app/src/old", 2])
        self.assertTrue(any("app/src/old" in w for w in self.data["meta"]["warnings"]))

    def test_overridden_layouts(self):
        # ケース 5・6: paid の activity_main は main を上書きし、item_row の main は全バリアントで上書きされる
        self.assertEqual(self.files["app/src/main/res/layout/activity_main.xml"]["inLabel"], "free のみ")
        self.assertEqual(self.files["app/src/main/res/layout/item_row.xml"]["note"], "shadowed")
        self.assertEqual(self.data["meta"]["shadowedLayouts"], 1)

    def test_build_type_source_sets(self):
        # ケース 7・8: debug は staging に含まれない
        self.assertEqual(self.cls["c:DebugMenuActivity"]["inLabel"], "debug のみ")
        self.assertEqual(self.cls["c:StagingBanner"]["inLabel"], "staging のみ")

    def test_selected_variant(self):
        d = scan(VARIANT_SAMPLE, variant="paidProdRelease")
        self.assertEqual(d["meta"]["variant"], "paidProdRelease")
        self.assertEqual(sorted(short_v(c["id"]) for c in d["classes"]),
                         ["c:ListActivity", "c:MainActivity", "c:PremiumHelper", "c:SettingsActivity@paid"])
        self.assertEqual(sorted(l["name"] for l in d["layouts"]),
                         ["activity_main", "activity_settings_paid", "item_row", "premium_banner"])
        item = next(l for l in d["layouts"] if l["name"] == "item_row")
        self.assertEqual([(v["sourceSet"], v["note"]) for v in item["variants"]], [("main", "shadowed"), ("paid", None)])
        self.assertTrue(all(x["in"] is None for x in d["classes"] + d["layouts"] + d["edges"]))
        self.assertEqual(d["outsideRoots"], [])

    def test_html_selection_matches_cli_variant(self):
        # HTML でバリアントを選んだときに使う in を、--variant の結果と比べる
        v = self.data["meta"]["variants"].index("freeLatestStaging")
        has = lambda x: x["in"] is None or v in x["in"]
        d = scan(VARIANT_SAMPLE, variant="freeLatestStaging")
        self.assertEqual(sorted(c["id"] for c in self.data["classes"] if has(c)), sorted(c["id"] for c in d["classes"]))
        self.assertEqual(sorted(l["id"] for l in self.data["layouts"] if has(l)), sorted(l["id"] for l in d["layouts"]))
        self.assertEqual(sorted((e["f"], e["t"]) for e in self.data["edges"] if has(e)),
                         sorted((e["f"], e["t"]) for e in d["edges"]))
        reached = sorted(c["id"] for c in self.data["classes"]
                         if c["reachedIn"] is None or v in (c["reachedIn"] or []))
        self.assertEqual(reached, sorted(c["id"] for c in d["classes"] if c["reached"]))

    def test_unknown_variant_is_rejected(self):
        # ライブラリだけのバリアント名（freeDebug）は受け付けない
        with self.assertRaises(uf.av.VariantError):
            scan(VARIANT_SAMPLE, variant="freeDebug")
        with tempfile.TemporaryDirectory() as d, redirect_stderr(io.StringIO()):
            self.assertEqual(uf.main([VARIANT_SAMPLE, "--variant", "freeDebug", "-o", os.path.join(d, "o.html")]), 2)

    def test_list_variants(self):
        out = io.StringIO()
        with redirect_stdout(out):
            self.assertEqual(uf.main([VARIANT_SAMPLE, "--list-variants"]), 0)
        self.assertIn("アプリ :app: freeDevDebug", out.getvalue())

    def test_without_gradle(self):
        # Gradle のファイルがなくても、すべてのファイルをまとめて解析する
        with tempfile.TemporaryDirectory() as d:
            os.makedirs(os.path.join(d, "src", "com", "x"))
            os.makedirs(os.path.join(d, "res", "layout"))
            with open(os.path.join(d, "src", "com", "x", "AActivity.kt"), "w", encoding="utf-8") as f:
                f.write("package com.x\nclass AActivity : Activity() { fun a() { setContentView(R.layout.a) } }\n")
            with open(os.path.join(d, "res", "layout", "a.xml"), "w", encoding="utf-8") as f:
                f.write("<FrameLayout/>")
            data = scan(d)
            self.assertEqual([(c["name"], c["in"]) for c in data["classes"]], [("AActivity", None)])
            self.assertEqual([(e["f"], e["t"], e["in"]) for e in data["edges"]], [("c:com.x.AActivity", "l:a", None)])

    def test_many_variants_are_fast(self):
        tmp = tempfile.mkdtemp()
        try:
            root = os.path.join(tmp, "p")
            shutil.copytree(VARIANT_SAMPLE, root)
            path = os.path.join(root, "app", "build.gradle.kts")
            with open(path, encoding="utf-8") as f:
                s = f.read()
            extra = "".join('        create("e%d") { dimension = "env" }\n' % i for i in range(30))
            s = s.replace('        create("latest") { dimension = "env" }\n',
                          '        create("latest") { dimension = "env" }\n' + extra)
            with open(path, "w", encoding="utf-8") as f:
                f.write(s)
            pkg = os.path.join(root, "app", "src", "main", "java", "com", "example", "v")
            lay = os.path.join(root, "app", "src", "main", "res", "layout")
            for i in range(300):
                with open(os.path.join(pkg, "Gen%dActivity.kt" % i), "w", encoding="utf-8") as f:
                    f.write("package com.example.v\nclass Gen%dActivity : Activity() {\n"
                            "  fun a() { setContentView(R.layout.gen_%d); Gen%dFragment() }\n}\n"
                            "class Gen%dFragment : Fragment(R.layout.gen_%d)\n" % (i, i, (i + 1) % 300, i, i))
                with open(os.path.join(lay, "gen_%d.xml" % i), "w", encoding="utf-8") as f:
                    f.write("<FrameLayout/>")
            t = time.time()
            data = scan(root)
            self.assertEqual(len(data["meta"]["variants"]), 2 * 33 * 3)
            self.assertLess(time.time() - t, 20)
        finally:
            shutil.rmtree(tmp)


def short_v(i):
    return i.replace("c:com.example.v.", "c:")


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
            self.assertEqual({len(r) for r in rows}, {len(uf.CSV_HEADER)})
            kinds = {r[0] for r in rows[1:]}
            self.assertEqual(kinds, {"クラス", "レイアウト"})
            with open(js, encoding="utf-8") as f:
                self.assertEqual(len(json.load(f)["classes"]), len(scan()["classes"]))


# 文字列テンプレートの ${ } の中に、{ } や " を含む文字列・文字・コメントがある本文（括弧の数がずれないこと）
NESTED_TEMPLATE_SRC = (
    'class A {\n'
    '    val a = "${m["{"]}"\n'
    '    val b = "${if (x) "}" else "{"} and ${"${y}"}"\n'
    "    val c = \"${c == '{'}\"\n"
    '    val e = """${"{"}"""\n'
    '    val g = "${x /* { */}"\n'
    '    fun f() {}\n'
    '}\n'
)


class NestedTemplateTest(unittest.TestCase):
    def test_tokenize(self):
        out, _ = uf.tokenize(NESTED_TEMPLATE_SRC, True)
        self.assertEqual(len(out), len(NESTED_TEMPLATE_SRC))
        self.assertEqual((out.count("{"), out.count("}")), (2, 2))

if __name__ == "__main__":
    unittest.main()
