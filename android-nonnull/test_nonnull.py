#!/usr/bin/env python3
"""
android-nonnull のテスト（標準ライブラリの unittest のみ）。

    python3 -m unittest -v test_nonnull.py

testdata/sample の各行に付けた `expect: <判定>`（テストのファイルは `expect-test:`）の印と、
実際の検出結果が一致することを確かめる。ビルドバリアントは、android-common の variant-sample に
testdata/variant-overlay を重ねたプロジェクトで確かめ、期待結果を testdata/variant-expected.json に置く。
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
from collections import Counter
from contextlib import redirect_stderr, redirect_stdout

import kotlin_source as ks
import nonnull as nl

HERE = os.path.dirname(os.path.abspath(__file__))
SAMPLE = os.path.join(HERE, "testdata", "sample")
VARIANT_SAMPLE = os.path.join(HERE, os.pardir, "android-common", "testdata", "variant-sample")
OVERLAY = os.path.join(HERE, "testdata", "variant-overlay")
VARIANT_EXPECTED = os.path.join(HERE, "testdata", "variant-expected.json")
EXPECT_RE = re.compile(r"expect(-test)?:((?:\s*(?:nonnull|review)\b)+)")


def scan(root=SAMPLE, include_tests=True, excludes=(), variant=None, ignore=()):
    with redirect_stderr(io.StringIO()):
        return nl.run_scan(root, include_tests, list(excludes), verbose=False, variant=variant, ignore_reflection=ignore)


def actual(data):
    files = data["files"]
    return Counter((files[f["f"]]["p"], f["line"], f["status"]) for f in data["findings"])


def expected(include_tests=True):
    """1 行に複数の検出があるときは、判定を空白で並べて書く（expect: nonnull nonnull）。"""
    exp = Counter()
    for dirpath, _dirs, names in os.walk(SAMPLE):
        for name in names:
            if not name.endswith(".kt"):
                continue
            path = os.path.join(dirpath, name)
            rel = os.path.relpath(path, SAMPLE).replace(os.sep, "/")
            with open(path, encoding="utf-8") as f:
                for no, line in enumerate(f, 1):
                    m = EXPECT_RE.search(line)
                    if m and (include_tests or not m.group(1)):
                        exp.update((rel, no, s) for s in m.group(2).split())
    return exp


def diff_message(act, exp):
    return "\n".join(["誤検出: %s:%d %s" % h for h in sorted(act - exp)] +
                     ["検出漏れ: %s:%d %s" % h for h in sorted(exp - act)])


def scan_source(src, **files):
    """1 つの Kotlin のソース（と、ほかのファイル）を解析した {名前: 判定}。"""
    with tempfile.TemporaryDirectory() as d:
        for name, text in dict({"A_kt": src}, **files).items():
            with open(os.path.join(d, name.replace("_", ".")), "w", encoding="utf-8") as f:
                f.write(text)
        return {f["name"]: f["status"] for f in scan(d)["findings"]}


def make_variant_project(tmp):
    root = os.path.join(tmp, "variant-sample")
    shutil.copytree(VARIANT_SAMPLE, root)
    for dirpath, _dirs, names in os.walk(OVERLAY):
        for name in names:
            src = os.path.join(dirpath, name)
            dst = os.path.join(root, os.path.relpath(src, OVERLAY))
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            shutil.copy(src, dst)
    return root


def variant_summary(data):
    files = data["files"]
    return {
        "files": {f["p"]: [f["s"], f["vl"]] for f in files},
        "findings": sorted("%s:%d %s %s" % (files[f["f"]]["p"], f["line"], f["name"], f["status"])
                           for f in data["findings"]),
        "counts": data["meta"]["counts"],
        "scannedFiles": data["meta"]["scannedFiles"],
        "outsideFiles": data["meta"]["outsideFiles"],
        "outsideFindings": data["meta"]["outsideFindings"],
    }


class SampleTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = scan()

    def test_findings_match_expectations(self):
        act, exp = actual(self.data), expected()
        self.assertEqual(act, exp, diff_message(act, exp))

    def test_tests_are_excluded_by_default(self):
        act, exp = actual(scan(include_tests=False)), expected(False)
        self.assertEqual(act, exp, diff_message(act, exp))

    def test_nullable_at_points_to_question_mark(self):
        for r in nl.readable_findings(self.data):
            with open(os.path.join(SAMPLE, r["file"]), encoding="utf-8") as f:
                lines = f.read().split("\n")
            line, col = r["nullableAt"]
            self.assertEqual(lines[line - 1][col - 1], "?", r)
            self.assertTrue(r["type"].endswith("?"), r)

    def test_mark_is_the_type(self):
        for f in self.data["findings"]:
            if f["mark"]:
                at, n = f["mark"]
                self.assertEqual(f["code"][at:at + n], f["type"])

    def reasons(self, name, data=None):
        return " / ".join(next(f["reasons"] for f in (data or self.data)["findings"]
                               if f["name"] == name and "Models.kt" in (data or self.data)["files"][f["f"]]["p"]))

    def test_deserialization_reasons(self):
        self.assertIn("JSON などのモデル", self.reasons("address"))
        self.assertIn("ApiUser.title は JSON などのモデルのプロパティ", self.reasons("t"))
        self.assertIn("マイグレーション", self.reasons("key"))

    def test_ignore_reflection(self):
        data = scan(ignore=["all"])
        found = {f["name"]: f["status"] for f in data["findings"] if "Models.kt" in data["files"][f["f"]]["p"]}
        self.assertEqual((found["address"], found["t"], found["key"]), ("nonnull", "nonnull", "review"))

    def test_suppressed(self):
        self.assertEqual(self.data["meta"]["suppressed"], 2)


class ValueTest(unittest.TestCase):
    """値が NonNull と言い切れないものを、出さないこと。"""

    def check(self, src, exp, **files):
        self.assertEqual(scan_source(src, **files), exp)

    def test_project_functions_win_over_library_names(self):
        self.check("fun String.trim(): String? = null\nfun listOf(a: Int): List<Int>? = null\n"
                   "class P(val x: Int) { companion object { operator fun invoke(): String? = null }\n"
                   "  operator fun plus(o: Int): String? = null\n  infix fun mix(a: Int): String? = null }\n"
                   'val a: String? = "x".trim()\nval b: List<Int>? = listOf(1)\nval c: String? = P()\n'
                   "val d: String? = P(1) + 1\nval e: String? = P(1) mix 2\n", {})

    def test_generics_and_aliases(self):
        self.check("typealias A = String?\nfun al(): A = null\nclass T<X>(val t: X) { fun g(): X? = t }\n"
                   "fun f(t: T<String?>) { val a: String? = t.t; println(a) }\nval b: String? = al()\n"
                   "val c: List<String?>? = listOf(null)\n", {"c": "nonnull"})

    def test_shadowed_names(self):
        self.check("class H(val name: String) {\n  fun a(name: String?) { val z: String? = name; println(z) }\n"
                   "  fun b(xs: List<String?>) { xs.forEach { name -> val z: String? = name; println(z) } }\n"
                   "  fun c(xs: List<String?>) { for (name in xs) { val z: String? = name; println(z) } }\n"
                   "  fun d(p: Pair<String?, Int>) { val (name, _) = p; val z: String? = name; println(z) }\n"
                   "  fun e(p: Q) { p.apply { val z: String? = name; println(z) } }\n}\nclass Q { val name: String? = null }\n", {})

    def test_assignments_from_anywhere(self):
        self.check('class C { var a: String? = "a"; var b: String? = "b"; var c: String? = "c"; var d: String? = "d"\n'
                   "  inner class I { fun f() { a = null } } }\nfun C.ext() { b = null }\nfun f(x: C?) { x?.c = null }\n",
                   {"d": "nonnull"})

    def test_calls_in_templates_and_spread(self):
        self.check('fun p(a: String?) = println(a)\nfun q(a: String?) = println(a)\nfun v(vararg a: Int, b: String?) = println(b)\n'
                   'fun f(xs: IntArray) { p("a"); println("${p(null)}"); q("${"{"}"); v(*xs, b = "b") }\n', {"a": "nonnull"})

    def test_java_null(self):
        java = "class J { void f(C c, String s) { new C(null); c.m(s); c.n(\"a\" + s); c.setP(s); } }"
        self.check('class C(val x: String?) { fun m(y: String?) = println(y)\n fun n(z: String?) = println(z)\n'
                   '  var p: String? = "p"\n  fun f() { m("a"); n("a"); C("a") } }\n', {"z": "nonnull"}, J_java=java)

    def test_boxed_boolean_of_when_without_else(self):
        self.check('fun f(a: Int): String? = when (a) {\n  1 -> "a"\n  else -> null\n}\n'
                   'fun g(a: Int): String? = when (a) {\n  1 -> "a"\n  else -> "b"\n}\n', {"g": "nonnull"})

    def test_unbalanced_file_is_warned(self):
        with tempfile.TemporaryDirectory() as d:
            with open(os.path.join(d, "A.kt"), "w", encoding="utf-8") as f:
                f.write("class A {\n  fun f() { \n")
            self.assertTrue(any("括弧の対応" in w for w in scan(d)["meta"]["warnings"]))

    def test_model_through_wrapper(self):
        """fromJson などを包んだ関数に渡しているクラスの、中のクラスもモデルとみなす。"""
        got = scan_source('class Outer(val part: Part? = Part())\nclass Part(val name: String? = "n")\n'
                          'class Plain(val title: String? = "t")\n'
                          "class Conv(private val xml: GsonXml) {\n"
                          "  fun <T> parse(s: String, c: Class<T>): T = xml.fromXml(s, c)\n}\n"
                          "fun f(conv: Conv) { conv.parse(\"\", Outer::class.java); Outer(); Part(); Plain() }\n")
        self.assertEqual((got["part"], got["name"], got["title"]), ("review", "review", "nonnull"))


class ParserTest(unittest.TestCase):
    def test_nested_template_braces(self):
        kf = ks.KtFile("A.kt", 'fun f() = "${map["{"]}${"}" + g("a")}"\nfun h(): String? = "x"\n')
        self.assertEqual(kf.unbalanced, 0)
        self.assertEqual([f.name for f in kf.top_funs["f"] + kf.top_funs["h"]], ["f", "h"])
        self.assertEqual([c.name for c in kf.calls], ["g"])

    def test_types(self):
        kf = ks.KtFile("A.kt", "val a: () -> String? = x\nval b: (() -> String)? = x\nval c: Map<String, List<Int?>>? = x\n"
                       "val d: Foo.(Int) -> Unit = x\nval e: a.b.C<*>? = x\n")
        self.assertEqual([(d.ty.name, d.ty.nullable) for d in kf.decls],
                         [("()", False), ("()", True), ("Map", True), ("()", False), ("a.b.C", True)])

    def test_modifiers_are_not_shared(self):
        kf = ks.KtFile("A.kt", "fun a() = 1\nopen class B { open fun c() = 2\n fun d() = 3 }\nfun e() = 4\n")
        self.assertEqual([sorted(f.mods) for f in kf.funs], [[], ["open"], [], []])


class OutputTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def run_main(self, *args):
        err = io.StringIO()
        with redirect_stderr(err):
            code = nl.main(list(args))
        return code, err.getvalue()

    def test_outputs_and_compare(self):
        html = os.path.join(self.tmp, "r.html")
        js = os.path.join(self.tmp, "r.json")
        cs = os.path.join(self.tmp, "r.csv")
        code, err = self.run_main(SAMPLE, "-o", html, "--json", js, "--csv", cs)
        self.assertEqual(code, 0)
        self.assertIn("判定別: NonNull にできる", err)
        with open(html, encoding="utf-8") as f:
            page = f.read()
        self.assertNotIn(nl.DATA_MARKER, page)
        for bad in ("<script src", "<link ", "@import", "url(http", "fetch(", "XMLHttpRequest", "WebSocket"):
            self.assertNotIn(bad, page)
        self.assertEqual(page.count("</script>"), 1)
        with open(js, encoding="utf-8") as f:
            out = json.load(f)
        self.assertEqual(out["meta"]["tool"], nl.TOOL_NAME)
        self.assertEqual(len(out["findings"]), sum(out["meta"]["counts"].values()))
        with open(cs, encoding="utf-8-sig") as f:
            rows = list(csv.DictReader(f))
        self.assertEqual(list(rows[0].keys()), nl.CSV_COLUMNS)
        self.assertEqual(len(rows), len(out["findings"]))
        self.assertIn(rows[0]["status"], nl.STATUS_LABELS.values())

        # 前回比較: Models.kt を除外すると、その分が「解消」になる
        models = sum(1 for r in out["findings"] if r["file"].endswith("Models.kt"))
        code, err = self.run_main(SAMPLE, "-o", html, "--compare", js, "--exclude", "*/Models.kt")
        self.assertEqual(code, 0)
        self.assertIn("解消 %d 件 / 新規 0 件" % models, err)
        code, err = self.run_main(SAMPLE, "-o", html, "--compare", js, "--include-tests")
        self.assertIn("前回とテストの扱いが異なります", err)
        self.assertIn("新規 1 件", err)

    def test_argument_errors(self):
        code, err = self.run_main(os.path.join(self.tmp, "nope"), "-o", os.path.join(self.tmp, "o.html"))
        self.assertEqual(code, 2)
        self.assertTrue(err.startswith("エラー: "))
        other = os.path.join(self.tmp, "other.json")
        with open(other, "w", encoding="utf-8") as f:
            json.dump({"meta": {"tool": "android-deprecation-scan"}}, f)
        code, err = self.run_main(SAMPLE, "-o", os.path.join(self.tmp, "o.html"), "--compare", other)
        self.assertEqual(code, 2)
        self.assertIn("エラー: --compare", err)


class VariantTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp()
        cls.root = make_variant_project(cls.tmp)
        cls.data = scan(cls.root, include_tests=True)
        cls.prod = scan(cls.root, include_tests=False)
        with open(VARIANT_EXPECTED, encoding="utf-8") as f:
            cls.expected = json.load(f)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp)

    def test_expected(self):
        self.assertEqual(variant_summary(self.data), self.expected["withTests"])
        self.assertEqual(variant_summary(self.prod), self.expected["excludeTests"])

    def test_cross_variant_values(self):
        found = {(self.data["files"][f["f"]]["p"].split("/src/")[-1].replace("java/com/example/v/", ""), f["name"], f["kind"])
                 for f in self.data["findings"]}
        # main から見える Meter.unit は、paid では Nullable なので出さない。size はどちらでも NonNull
        self.assertNotIn(("main/SharedNames.kt", "unit", "member"), found)
        self.assertIn(("main/SharedNames.kt", "size", "member"), found)
        # free のコードだけが null を入れる・渡すもの、ビルド外・テストが null を入れるものは出さない
        for name in ("byFree", "byOld", "byTest", "text"):
            self.assertFalse([f for f in found if f[1] == name], name)
        self.assertIn(("main/SharedNames.kt", "both", "member"), found)
        # free の Meter(null) は、同時に存在しない paid の Meter には関係しない
        self.assertNotIn(("free/Meter.kt", "name", "ctor"), found)
        self.assertIn(("paid/Meter.kt", "name", "ctor"), found)

    def test_latest_is_not_a_test(self):
        files = {f["p"]: f for f in self.prod["files"]}
        self.assertEqual(files["app/src/latest/java/com/example/v/LatestNames.kt"]["s"], "latest")
        self.assertFalse(any("/src/test" in p or "/src/androidTest" in p for p in files))

    def test_outside_is_not_counted(self):
        outside = [f for f in self.data["findings"] if self.data["files"][f["f"]]["v"] == []]
        self.assertEqual([f["name"] for f in outside], ["old"])
        self.assertEqual(self.data["meta"]["outsideFindings"], 1)
        self.assertEqual(sum(self.data["meta"]["counts"].values()), len(self.data["findings"]) - 1)

    def test_selected_variant_matches_html_selection(self):
        # HTML でバリアントを選んだときの一覧（v で絞る）と、--variant の結果を比べる
        names = self.data["meta"]["variants"]

        def hits(data, keep):
            fs = data["files"]
            return sorted((fs[f["f"]]["p"], f["line"], f["name"], f["status"])
                          for f in data["findings"] if keep(fs[f["f"]]))
        for include_tests, base in ((True, self.data), (False, self.prod)):
            for name in ("freeDevDebug", "paidProdRelease", "freeLatestStaging", "paidDevStaging"):
                v = names.index(name)
                d = scan(self.root, include_tests=include_tests, variant=name)
                self.assertEqual(hits(base, lambda f: f["v"] is None or v in f["v"]), hits(d, lambda f: True))
                self.assertEqual(d["meta"]["variants"], [name])
                self.assertEqual((d["meta"]["outsideFiles"], d["meta"]["outsideFindings"]), (0, 0))
                self.assertTrue(all(f["v"] is None for f in d["files"]))

    def test_unknown_variant_is_rejected(self):
        with self.assertRaises(nl.av.VariantError):
            scan(self.root, variant="freeDebug")   # ライブラリのバリアント名
        err = io.StringIO()
        with redirect_stderr(err):
            code = nl.main([self.root, "--variant", "freeDebug", "-q", "-o", os.path.join(self.tmp, "o.html")])
        self.assertEqual(code, 2)
        self.assertTrue(err.getvalue().startswith("エラー: "))

    def test_list_variants(self):
        out = io.StringIO()
        with redirect_stdout(out):
            self.assertEqual(nl.main([self.root, "--list-variants"]), 0)
        self.assertIn("アプリ :app: freeDevDebug", out.getvalue())

    def test_outputs(self):
        js, cs = os.path.join(self.tmp, "a.json"), os.path.join(self.tmp, "a.csv")
        with redirect_stderr(io.StringIO()):
            self.assertEqual(nl.main([self.root, "-o", os.path.join(self.tmp, "a.html"), "--json", js, "--csv", cs]), 0)
        with open(js, encoding="utf-8") as f:
            out = json.load(f)
        row = next(r for r in out["findings"] if r["file"].endswith("paid/java/com/example/v/Meter.kt"))
        self.assertEqual((row["variants"], len(row["in"])), ("paid のみ", 9))
        row = next(r for r in out["findings"] if r["file"].endswith("SharedNames.kt"))
        self.assertEqual((row["variants"], row["in"]), ("", None))
        with open(cs, encoding="utf-8-sig") as f:
            rows = list(csv.DictReader(f))
        self.assertEqual(next(r for r in rows if "/old/" in r["file"])["variants"], "ビルド外")

    def test_without_gradle(self):
        with tempfile.TemporaryDirectory() as d:
            os.makedirs(os.path.join(d, "src", "old", "java"))
            with open(os.path.join(d, "src", "old", "java", "A.kt"), "w", encoding="utf-8") as f:
                f.write('class A {\n    val x: String? = "x"\n    val y: String? = null\n}\n')
            data = scan(d)
            self.assertEqual(data["modules"], ["(no-gradle)"])
            self.assertEqual([(f["v"], f["vl"]) for f in data["files"]], [(None, "")])
            self.assertEqual([(f["name"], f["status"]) for f in data["findings"]], [("x", "nonnull")])

    def test_many_variants_are_fast(self):
        tmp = tempfile.mkdtemp()
        try:
            root = make_variant_project(tmp)
            path = os.path.join(root, "app", "build.gradle.kts")
            with open(path, encoding="utf-8") as f:
                text = f.read()
            extra = "".join('        create("e%d") { dimension = "env" }\n' % i for i in range(30))
            text = text.replace('        create("latest") { dimension = "env" }\n',
                                '        create("latest") { dimension = "env" }\n' + extra)
            with open(path, "w", encoding="utf-8") as f:
                f.write(text)
            for i in range(300):
                p = os.path.join(root, "app", "src", "e%d" % (i % 30), "java", "G%d.kt" % i)
                os.makedirs(os.path.dirname(p), exist_ok=True)
                with open(p, "w", encoding="utf-8") as f:
                    f.write('class G%d(val id: String?) {\n    private val tag: String? = "t"\n'
                            '    fun save(a: String?): String? {\n        return "x"\n    }\n'
                            '    fun f(o: G%d) {\n        o.save("a")\n        G%d("b")\n        println(o.id)\n    }\n}\n'
                            % (i, i, i))
            t = time.time()
            data = scan(root)
            self.assertLess(time.time() - t, 20)
            self.assertEqual(len(data["meta"]["variants"]), 2 * 33 * 3)
            gen = Counter(f["name"] for f in data["findings"] if "/src/e" in data["files"][f["f"]]["p"])
            self.assertEqual(gen, {"id": 300, "tag": 300, "save": 300, "a": 300})
            self.assertEqual(next(f for f in data["files"] if f["p"].endswith("/e0/java/G0.kt"))["vl"], "e0 のみ")
        finally:
            shutil.rmtree(tmp)


if __name__ == "__main__":
    unittest.main()
