#!/usr/bin/env python3
"""
android-unused-resources のテスト（標準ライブラリの unittest のみ）。

    python3 -m unittest -v test_unused_resources.py

testdata/sample の各リソースの判定結果が testdata/sample/expected.json と一致することを確かめる。
ビルドバリアントの扱いは、android-common/testdata/variant-sample（ケースは CASES.md）の判定結果が
testdata/variant-expected.json と一致することで確かめる。
"""
import csv
import io
import json
import os
import shutil
import tempfile
import time
import unittest
from contextlib import redirect_stderr, redirect_stdout

import unused_resources as ur

HERE = os.path.dirname(os.path.abspath(__file__))
SAMPLE = os.path.join(HERE, "testdata", "sample")
VARIANT_SAMPLE = os.path.join(HERE, os.pardir, "android-common", "testdata", "variant-sample")


def scan(root=SAMPLE, keep=(), excludes=(), variant=None):
    with redirect_stderr(io.StringIO()):
        return ur.scan_project(root, list(excludes), list(keep), verbose=False, variant=variant)


def statuses(data):
    return {"%s/%s" % (r["t"], r["n"]): r["s"] for r in data["resources"]}


def find(data, ident):
    return next(r for r in data["resources"] if "%s/%s" % (r["t"], r["n"]) == ident)


class SampleTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = scan()
        with open(os.path.join(SAMPLE, "expected.json"), encoding="utf-8") as f:
            cls.expected = json.load(f)

    def test_statuses_match_expected(self):
        actual = statuses(self.data)
        diff = ["  %-40s 期待: %-9s 実際: %s" % (k, self.expected.get(k), actual.get(k))
                for k in sorted(set(actual) | set(self.expected)) if actual.get(k) != self.expected.get(k)]
        self.assertFalse(diff, "判定が期待と異なります:\n" + "\n".join(diff))

    def test_every_status_is_covered(self):
        with open(os.path.join(HERE, "testdata", "variant-expected.json"), encoding="utf-8") as f:
            variant_expected = json.load(f)["resources"]
        covered = set(self.expected.values()) | {v["status"] for v in variant_expected.values()} | {"other"}
        self.assertEqual(covered, set(ur.STATUSES))

    def test_generated_dirs_are_skipped(self):
        self.assertNotIn("string/generated_should_be_skipped", statuses(self.data))
        self.assertFalse(any("/build/" in f["p"] for f in self.data["files"]))

    def test_locations_and_sizes(self):
        banner = find(self.data, "drawable/banner")
        self.assertEqual(sorted(l[2] for l in banner["locs"]), ["hdpi", "xhdpi"])
        self.assertEqual(sum(l[3] for l in banner["locs"]), 3000)
        app_name = find(self.data, "string/app_name")
        quals = sorted((self.data["files"][l[0]]["s"], l[2]) for l in app_name["locs"])
        self.assertEqual(quals, [("debug", ""), ("main", ""), ("main", "ja")])
        unused = find(self.data, "string/unused_string")
        lines = {l[2]: l[1] for l in unused["locs"]}  # 修飾子 → values の要素の行番号
        self.assertEqual(lines, {"": 5, "ja": 4})

    def test_indirect_points_to_unused_referrer(self):
        res = self.data["resources"]
        r = find(self.data, "drawable/bg_only_from_unused")
        self.assertEqual(["layout/unused_layout"], ["%s/%s" % (res[i]["t"], res[i]["n"]) for i in r["inc"]])

    def test_code_reference_locations(self):
        r = find(self.data, "drawable/test_only_icon")
        (fid, line), = r["code"]["test"]
        self.assertTrue(self.data["files"][fid]["p"].endswith("ExampleTest.kt"))
        self.assertEqual(line, 5)
        self.assertEqual(len(self.data["meta"]["dynamicSites"]), 1)

    def test_keep_option(self):
        data = scan(keep=["color/unused_*", "dimen/ratio"])
        st = statuses(data)
        self.assertEqual(st["color/unused_color"], "kept")
        self.assertEqual(st["dimen/ratio"], "kept")
        self.assertEqual(find(data, "color/unused_color")["keep"], "--keep")

    def test_exclude(self):
        st = statuses(scan(excludes=["lib/*"]))
        self.assertNotIn("string/lib_unused", st)


class VariantTest(unittest.TestCase):
    """サンプルをコピーして一部を書き換えたときの判定。"""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.root = os.path.join(self.tmp, "sample")
        shutil.copytree(SAMPLE, self.root)

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def edit(self, rel, old, new):
        path = os.path.join(self.root, rel)
        with open(path, encoding="utf-8") as f:
            s = f.read()
        self.assertIn(old, s)
        with open(path, "w", encoding="utf-8") as f:
            f.write(s.replace(old, new))

    def test_without_get_identifier_flags_are_unused(self):
        self.edit("app/src/main/java/com/example/app/MainActivity.kt",
                  'resources.getIdentifier("flag_" + lang, "drawable", packageName)', "0")
        st = statuses(scan(self.root))
        self.assertEqual(st["drawable/flag_ja"], "unused")
        self.assertEqual(st["drawable/flag_en"], "unused")

    def test_broken_values_xml_falls_back_to_roots(self):
        self.edit("app/src/main/res/values/dimens.xml", "</resources>", "<broken></resources>")
        data = scan(self.root)
        self.assertTrue(any("dimens.xml" in w for w in data["meta"]["warnings"]))
        # themes.xml などほかのファイルは通常どおり解析する
        self.assertEqual(statuses(data)["style/UnusedStyle"], "unused")


class BuildVariantTest(unittest.TestCase):
    """android-common/testdata/variant-sample（ケースの番号は CASES.md）。"""

    @classmethod
    def setUpClass(cls):
        cls.data = scan(VARIANT_SAMPLE)
        with open(os.path.join(HERE, "testdata", "variant-expected.json"), encoding="utf-8") as f:
            cls.expected = json.load(f)["resources"]

    def test_matches_expected(self):
        actual = {"%s/%s" % (r["t"], r["n"]): {"status": r["s"], "usedIn": ur.used_in_label(r)}
                  for r in self.data["resources"]}
        diff = ["  %-32s 期待: %s 実際: %s" % (k, self.expected.get(k), actual.get(k))
                for k in sorted(set(actual) | set(self.expected)) if actual.get(k) != self.expected.get(k)]
        self.assertFalse(diff, "判定が期待と異なります:\n" + "\n".join(diff))

    def test_all_variants_are_judged(self):
        self.assertEqual(len(self.data["meta"]["variants"]), 18)
        self.assertIsNone(self.data["meta"]["variant"])

    def test_unregistered_dir_is_not_proof_of_use(self):
        # ケース 1・15: src/old・lib の amazon からの参照だけでは「使用中」にしない
        st = statuses(self.data)
        self.assertEqual(st["string/unused_main"], "unknown")
        self.assertEqual(st["string/amazon_store"], "unknown")
        dirs = [d for d, _ in self.data["meta"]["unknownDirs"]]
        self.assertIn("app/src/old", dirs)
        self.assertTrue(any("amazon" in d for d in dirs))

    def test_flavor_named_latest_is_production(self):
        # ケース 2
        st = statuses(self.data)
        self.assertEqual(st["string/latest_msg"], "used")
        self.assertEqual(st["layout/activity_latest"], "used")
        self.assertEqual(ur.used_in_label(find(self.data, "string/latest_msg")), "latest のみ")

    def test_overridden_declaration(self):
        # ケース 5・6: 上書きされた main の item_row の参照（legacy_icon）は数えない
        self.assertEqual(statuses(self.data)["drawable/legacy_icon"], "indirect")
        item_row = find(self.data, "layout/item_row")
        notes = {self.data["files"][l[0]]["p"]: l[4] for l in item_row["locs"]}
        self.assertEqual(notes["app/src/main/res/layout/item_row.xml"], "shadowed")
        self.assertEqual(notes["app/src/free/res/layout/item_row.xml"], "")
        self.assertEqual(ur.used_in_label(find(self.data, "string/main_layout_label")), "free のみ")
        self.assertEqual(ur.used_in_label(find(self.data, "string/paid_layout_label")), "paid のみ")

    def test_inactive_declaration(self):
        old = find(self.data, "string/old_label")
        self.assertEqual(old["s"], "unused")
        self.assertEqual(old["locs"][0][4], "inactive")

    def test_selected_variant(self):
        data = scan(VARIANT_SAMPLE, variant="paidProdRelease")
        st = statuses(data)
        self.assertEqual(data["meta"]["variant"], "paidProdRelease")
        self.assertEqual(st["layout/activity_debug_menu"], "other")   # debug でだけ使用
        self.assertEqual(st["string/upsell_msg"], "other")            # free でだけ使用
        self.assertEqual(st["string/paid_layout_label"], "used")
        self.assertEqual(st["string/truly_unused"], "unused")         # 未使用はどのバリアントでも未使用
        self.assertEqual(st["string/unused_main"], "unknown")
        # 指定したバリアントで使われていなくても、ほかで使われていれば「未使用」にはしない
        self.assertFalse([k for k, v in st.items() if v == "unused" and statuses(self.data)[k] != "unused"])

    def test_html_selection_matches_cli_variant(self):
        # template.html の applyVariant（全バリアントの結果 uv と s0 から、選んだバリアントの状態を作る）と、
        # --variant の結果が同じになること
        names = self.data["meta"]["variants"]

        def html_status(r, v):
            if r["keep"]:
                return "kept"
            if r["uv"] and v in r["uv"]:
                return "used"
            if r["uv"]:
                return "other"
            return r["s0"]
        for name in ("freeDevDebug", "paidProdRelease", "freeLatestStaging", "paidDevStaging"):
            v = names.index(name)
            html = {"%s/%s" % (r["t"], r["n"]): html_status(r, v) for r in self.data["resources"]}
            self.assertEqual(html, statuses(scan(VARIANT_SAMPLE, variant=name)), name)

    def test_unknown_variant(self):
        with self.assertRaises(ur.av.VariantError):
            scan(VARIANT_SAMPLE, variant="freeDebug")
        with redirect_stderr(io.StringIO()):
            self.assertEqual(ur.main([VARIANT_SAMPLE, "--variant", "freeDebug", "-o", os.devnull]), 2)

    def test_list_variants(self):
        buf = io.StringIO()
        with redirect_stdout(buf):
            self.assertEqual(ur.main([VARIANT_SAMPLE, "--list-variants"]), 0)
        self.assertIn("アプリ :app: freeDevDebug", buf.getvalue())

    def test_project_without_variants_falls_back(self):
        tmp = tempfile.mkdtemp()
        try:
            os.makedirs(os.path.join(tmp, "res", "values"))
            with open(os.path.join(tmp, "res", "values", "strings.xml"), "w", encoding="utf-8") as f:
                f.write('<resources><string name="a">a</string><string name="b">b</string></resources>')
            os.makedirs(os.path.join(tmp, "src", "x"))
            with open(os.path.join(tmp, "src", "x", "A.java"), "w", encoding="utf-8") as f:
                f.write("class A { int a = R.string.a; }")
            st = statuses(scan(tmp))  # Gradle のない Eclipse ADT の構成
            self.assertEqual(st, {"string/a": "used", "string/b": "unused"})
        finally:
            shutil.rmtree(tmp)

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
            values = os.path.join(root, "app", "src", "main", "res", "values", "many.xml")
            with open(values, "w", encoding="utf-8") as f:
                f.write("<resources>%s</resources>" % "".join(
                    '<string name="s%d">x</string>' % i for i in range(3000)))
            t = time.time()
            data = scan(root)
            self.assertEqual(len(data["meta"]["variants"]), 2 * 33 * 3)
            self.assertLess(time.time() - t, 20)
        finally:
            shutil.rmtree(tmp)


class HelperTest(unittest.TestCase):
    def test_binding_name(self):
        self.assertEqual(ur.layout_binding_name("activity_main"), "ActivityMainBinding")
        self.assertEqual(ur.layout_binding_name("item_row_v2"), "ItemRowV2Binding")

    def test_strip_code_collects_literals(self):
        clean, lits = ur.strip_code('val a = "x_$i" // R.string.c\nR.string.b', True)
        self.assertEqual(lits, ["x_$i"])
        self.assertNotIn("R.string.c", clean)
        self.assertIn("R.string.b", clean)
        self.assertEqual(len(clean), len('val a = "x_$i" // R.string.c\nR.string.b'))


class OutputTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def test_outputs(self):
        html, js, cs = (os.path.join(self.tmp, n) for n in ("r.html", "r.json", "r.csv"))
        with redirect_stderr(io.StringIO()):
            self.assertEqual(ur.main([SAMPLE, "-o", html, "--json", js, "--csv", cs]), 0)

        with open(html, encoding="utf-8") as f:
            page = f.read()
        self.assertNotIn(ur.DATA_MARKER, page)
        for bad in ("<script src", "<link ", "@import", "url(http", "fetch(", "XMLHttpRequest", "WebSocket"):
            self.assertNotIn(bad, page)
        self.assertEqual(page.count("</script>"), 1)

        with open(js, encoding="utf-8") as f:
            out = json.load(f)
        self.assertEqual(len(out["resources"]), 54)

        with open(cs, encoding="utf-8-sig") as f:
            rows = list(csv.DictReader(f))
        labels = {ur.STATUSES[s] for s in ur.CANDIDATES}
        self.assertTrue(rows and all(r["status"] in labels for r in rows))
        # 定義場所ごとに 1 行（unused_string は values と values-ja の 2 行）
        self.assertEqual(sum(1 for r in rows if r["name"] == "unused_string"), 2)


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
    def test_strip_code(self):
        out, lits = ur.strip_code(NESTED_TEMPLATE_SRC, True)
        self.assertEqual(len(out), len(NESTED_TEMPLATE_SRC))
        self.assertEqual((out.count("{"), out.count("}")), (2, 2))
        self.assertIn('${m["{"]}', lits)   # 文字列の中身（引用符を除く）

if __name__ == "__main__":
    unittest.main()
