#!/usr/bin/env python3
"""
android-data-class のテスト（標準ライブラリの unittest のみ）。

    python3 -m unittest -v test_data_class.py

testdata/sample の各クラスの行に付けた `expect: <判定>`（テストのファイルは `expect-test:`）と
`skip: <理由のキー>` の印と、実際の結果が一致することを確かめる。ビルドバリアントは、android-common の
variant-sample に testdata/variant-overlay を重ねたプロジェクトで確かめ、期待結果を testdata/variant-expected.json に置く。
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

import data_class as dc

HERE = os.path.dirname(os.path.abspath(__file__))
SAMPLE = os.path.join(HERE, "testdata", "sample")
VARIANT_SAMPLE = os.path.join(HERE, os.pardir, "android-common", "testdata", "variant-sample")
OVERLAY = os.path.join(HERE, "testdata", "variant-overlay")
VARIANT_EXPECTED = os.path.join(HERE, "testdata", "variant-expected.json")
EXPECT_RE = re.compile(r"expect(-test)?:\s*(ready|move|review)\b")
SKIP_RE = re.compile(r"skip:\s*(\w+)")
# 印の skip: option は、この指定で除外する
SAMPLE_OPTIONS = {"exclude_annotations": ["Excluded"], "exclude_supers": ["Marked"]}


def scan(root=SAMPLE, include_tests=True, excludes=(), variant=None, **kw):
    with redirect_stderr(io.StringIO()):
        return dc.run_scan(root, include_tests, list(excludes), verbose=False, variant=variant,
                           collect_skipped=True, **kw)


def actual(data):
    files = data["files"]
    return {(files[f["f"]]["p"], f["line"], f["status"]) for f in data["findings"]}


def marks(regex, group, include_tests=True):
    exp = set()
    for dirpath, _dirs, names in os.walk(SAMPLE):
        for name in names:
            if not name.endswith(".kt"):
                continue
            path = os.path.join(dirpath, name)
            rel = os.path.relpath(path, SAMPLE).replace(os.sep, "/")
            with open(path, encoding="utf-8") as f:
                for no, line in enumerate(f, 1):
                    m = regex.search(line)
                    if m and (include_tests or regex is not EXPECT_RE or not m.group(1)):
                        exp.add((rel, no, m.group(group)))
    return exp


def expected(include_tests=True):
    return marks(EXPECT_RE, 2, include_tests)


def diff_message(act, exp):
    msg = []
    if act - exp:
        msg.append("誤検出:\n" + "\n".join("  %s:%d %s" % h for h in sorted(act - exp)))
    if exp - act:
        msg.append("検出漏れ:\n" + "\n".join("  %s:%d %s" % h for h in sorted(exp - act)))
    return "\n".join(msg)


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
        "skipped": sorted("%s:%d %s" % s for s in data["skippedClasses"]),
        "counts": data["meta"]["counts"],
        "scannedFiles": data["meta"]["scannedFiles"],
        "outsideFiles": data["meta"]["outsideFiles"],
        "outsideFindings": data["meta"]["outsideFindings"],
    }


class SampleTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = scan(**SAMPLE_OPTIONS)

    def test_findings_match_expectations(self):
        act, exp = actual(self.data), expected()
        self.assertFalse(act ^ exp, diff_message(act, exp))

    def test_skipped_match_expectations(self):
        act, exp = set(self.data["skippedClasses"]), marks(SKIP_RE, 1)
        self.assertFalse(act ^ exp, diff_message(act, exp))
        self.assertEqual(sum(self.data["meta"]["skipped"].values()), len(act))
        for key in self.data["meta"]["skipped"]:
            self.assertIn(key, dc.SKIP_LABELS)

    def test_tests_are_excluded_by_default(self):
        data = scan(include_tests=False, **SAMPLE_OPTIONS)
        act, exp = actual(data), expected(include_tests=False)
        self.assertFalse(act ^ exp, diff_message(act, exp))
        self.assertFalse(any("/src/test/" in f["p"] for f in data["files"]))

    def test_options_are_needed_for_option_skips(self):
        data = scan()
        names = {f["name"]: f["status"] for f in data["findings"]}
        self.assertEqual(names.get("Exotic"), "ready")
        self.assertEqual(names.get("AnnotatedOut"), "ready")
        # @ を付けても、完全修飾名でも指定できる
        data = scan(exclude_annotations=["@Excluded"], exclude_supers=["com.example.dc.Marked"])
        names = {f["name"] for f in data["findings"]}
        self.assertNotIn("Exotic", names)
        self.assertNotIn("AnnotatedOut", names)

    def test_exclude_super_follows_project_classes(self):
        # BaseModel を除外すると、それを継承する Child も外れる
        data = scan(exclude_supers=["BaseModel"])
        self.assertNotIn("Child", {f["name"] for f in data["findings"]})

    def test_reasons_flags_and_props(self):
        by = {f["name"]: f for f in self.data["findings"]}
        self.assertEqual(by["Money"]["flags"], ["manual"])
        self.assertIn("equals / hashCode / toString", by["Money"]["reasons"][0])
        self.assertEqual(by["Place"]["flags"], ["lib"])
        self.assertEqual(len(by["Place"]["reasons"]), 1)   # @Parcelize があれば Parcelable の注意は出さない
        self.assertEqual(by["GsonModel"]["flags"], ["lib"])
        self.assertIn("Gson", by["GsonModel"]["reasons"][0])
        self.assertEqual(by["Point"]["flags"], [])
        self.assertEqual(by["User"]["props"], ["id", "name", "tags", "scores"])
        self.assertEqual(by["Validated"]["props"], ["value"])   # value は修飾子にもなる名前
        self.assertEqual(by["Bytes"]["props"], ["data", "list"])
        self.assertEqual(len(by["Bytes"]["reasons"]), 2)
        self.assertEqual(by["Settings"]["props"], ["theme", "fontSize"])
        self.assertEqual(by["Converted"]["props"], ["name", "age"])
        self.assertIn("本体の同じ名前のプロパティを消す", by["Converted"]["reasons"][0])
        self.assertEqual(len(by["Converted"]["reasons"]), 1)
        self.assertIn("load", by["Repository"]["reasons"][0])
        self.assertIn("minus, plus", by["Amount"]["reasons"][0])
        self.assertIn("private", by["Secret"]["reasons"][0])
        self.assertIn("BaseModel", by["Child"]["reasons"][0])
        self.assertIn("created", by["Mixed"]["reasons"][0])
        self.assertIn("component1", by["Destructure"]["reasons"][0])
        self.assertEqual(by["Nested"]["container"], "Outer")
        self.assertEqual(by["Local"]["container"], "Outer")
        self.assertEqual(by["Point"]["container"], "")
        self.assertEqual(self.data["meta"]["suppressed"], 2)
        self.assertEqual(self.data["meta"]["flagCounts"], {"manual": 1, "lib": 2})

    def test_comments_strings_and_class_literals_are_ignored(self):
        names = {f["name"] for f in self.data["findings"]} | \
            {dc.KotlinFile(dc.clean_source("class A")).classes[0].name}
        for n in ("Commented", "InString"):
            self.assertNotIn(n, names)


class ParseTest(unittest.TestCase):
    def classes(self, src):
        return {k.name: k for k in dc.KotlinFile(dc.clean_source(src)).classes}

    def test_header_forms(self):
        ks = self.classes(
            "class A<T : Comparable<T>, R>(val a: Map<String, List<T>> = mapOf(\"x\" to listOf()), val b: R)\n"
            "class B\n(val x: Int)\n"   # 次の行の ( はコンストラクタではない（Kotlin でも別の文）
            "class C(\n    val c: Int,\n) : D(c),\n    E,\n    F by G()\n{\n    val z get() = 1\n}\n"
            "class H @Inject internal constructor(@Named(\"x\") private val h: String)\n")
        self.assertEqual([p.name for p in ks["A"].params], ["a", "b"])
        self.assertEqual(ks["A"].params[0].type, "Map<String, List<T>>")
        self.assertTrue(ks["A"].params[0].default)
        self.assertFalse(ks["B"].has_ctor)
        self.assertEqual(ks["C"].supers, [("D", True), ("E", False), ("F", False)])
        self.assertEqual([(m.name, m.state) for m in ks["C"].members], [("z", False)])
        self.assertEqual(ks["H"].ctor_annotations, ["Inject"])
        self.assertEqual(ks["H"].ctor_vis, "internal")
        self.assertEqual((ks["H"].params[0].vis, ks["H"].params[0].annotations), ("private", ["Named"]))

    def test_body_members(self):
        k = self.classes(
            "class K(val a: Int) {\n"
            "    val b = listOf(1).map { val inner = it; inner }\n"
            "    private val c: String\n"
            "        get() = \"c\"\n"
            "    val d: Int\n"
            "    val e by lazy { 1 }\n"
            "    val String.f get() = length\n"
            "    init { d = 1 }\n"
            "    fun <T> g(x: T) = x\n"
            "    fun Int.h() = this\n"
            "    override fun toString() = \"K\"\n"
            "    val anon = object : Runnable { override fun run() {} }\n"
            "    companion object { fun make() = K(1); val zero = 0 }\n"
            "    class Nested { fun n() = 1 }\n"
            "}\n")["K"]
        props = [(m.name, m.state) for m in k.members if m.kind == "prop"]
        self.assertEqual(props, [("b", True), ("c", False), ("d", True), ("e", False), ("f", False),
                                 ("anon", True)])
        funs = [(m.name, "override" in m.mods) for m in k.members if m.kind == "fun"]
        self.assertEqual(funs, [("g", False), ("h", False), ("toString", True)])

    def test_modifiers_and_annotations(self):
        ks = self.classes(
            "@Parcelize\n@Suppress(\"x\")\ninternal data class A(val a: Int)\n"
            "@get:JvmName(\"x\") val y = 1\nclass B(val b: Int)\n"
            "foo()\nclass C(val c: Int)\n")
        self.assertEqual(ks["A"].mods, {"internal", "data"})
        self.assertEqual(ks["A"].annotations, ["Parcelize", "Suppress"])
        self.assertEqual(ks["B"].annotations, [])
        self.assertEqual(ks["C"].annotations, [])

    def test_java_classes(self):
        got = dc.java_classes(dc.clean_source(
            "public class A<T extends B> extends Base<T> implements X, Y<Z> {\n}\n"
            "class C {\n}\ninterface D extends E {}\n// class F extends G {\n"))
        self.assertEqual(got, [("A", ["Base", "X", "Y"]), ("C", []), ("D", ["E"])])


class OutputTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def run_main(self, *args):
        err = io.StringIO()
        with redirect_stderr(err):
            code = dc.main(list(args))
        return code, err.getvalue()

    def test_outputs_and_compare(self):
        html = os.path.join(self.tmp, "r.html")
        js = os.path.join(self.tmp, "r.json")
        cs = os.path.join(self.tmp, "r.csv")
        code, err = self.run_main(SAMPLE, "-o", html, "--json", js, "--csv", cs)
        self.assertEqual(code, 0)
        self.assertIn("判定別: data class にできる", err)
        self.assertIn("候補にしなかったクラス: すでに data class 1", err)
        with open(html, encoding="utf-8") as f:
            page = f.read()
        self.assertNotIn(dc.DATA_MARKER, page)
        self.assertNotIn("skippedClasses", page)
        for bad in ("<script src", "<link ", "@import", "url(http", "fetch(", "XMLHttpRequest", "WebSocket"):
            self.assertNotIn(bad, page)
        self.assertEqual(page.count("</script>"), 1)
        with open(js, encoding="utf-8") as f:
            out = json.load(f)
        self.assertEqual(out["meta"]["tool"], dc.TOOL_NAME)
        self.assertEqual(len(out["findings"]), sum(out["meta"]["counts"].values()))
        with open(cs, encoding="utf-8-sig") as f:
            rows = list(csv.DictReader(f))
        self.assertEqual(list(rows[0].keys()), dc.CSV_COLUMNS)
        self.assertEqual(len(rows), len(out["findings"]))
        self.assertIn(rows[0]["status"], dc.STATUS_LABELS.values())
        money = next(r for r in rows if r["name"] == "Money")
        self.assertEqual((money["flags"], money["properties"]), ("equals などを手書き", "amount, currency"))

        # 前回比較: Reviews.kt を除外すると、その分が「解消」になる
        n = sum(1 for r in out["findings"] if r["file"].endswith("Reviews.kt"))
        code, err = self.run_main(SAMPLE, "-o", html, "--compare", js, "--exclude", "*/Reviews.kt")
        self.assertEqual(code, 0)
        self.assertIn("解消 %d 件 / 新規 0 件" % n, err)
        code, err = self.run_main(SAMPLE, "-o", html, "--compare", js, "--include-tests")
        self.assertIn("前回とテストの扱いが異なります", err)
        self.assertIn("新規 1 件", err)

    def test_argument_errors(self):
        code, err = self.run_main(os.path.join(self.tmp, "nope"), "-o", os.path.join(self.tmp, "o.html"))
        self.assertEqual(code, 2)
        self.assertTrue(err.startswith("エラー: "))
        other = os.path.join(self.tmp, "other.json")
        with open(other, "w", encoding="utf-8") as f:
            json.dump({"meta": {"tool": "android-var-to-val"}}, f)
        code, err = self.run_main(SAMPLE, "-o", os.path.join(self.tmp, "o.html"), "--compare", other)
        self.assertEqual(code, 2)
        self.assertIn("エラー: --compare", err)
        code, err = self.run_main(SAMPLE, "-o", os.path.join(self.tmp, "o.html"), "--exclude-super", "a b")
        self.assertEqual(code, 2)
        self.assertTrue(err.startswith("エラー: "))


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

    def test_superclass_is_resolved_per_variant(self):
        found = {(self.data["files"][f["f"]]["p"].rsplit("/", 1)[-1], f["name"]): f["status"]
                 for f in self.data["findings"]}
        skipped = {(p.rsplit("/", 1)[-1], line): key for p, line, key in self.data["skippedClasses"]}
        # main の SharedScreen は、free では Activity を継承するので候補にしない
        self.assertEqual(skipped[("SharedScreen.kt", 4)], "framework")
        # paid だけの PaidScreen は、paid の FlavorBase（値のクラス）だけをたどる
        self.assertEqual(found[("FlavorBase.kt", "PaidScreen")], "review")

    def test_latest_and_custom_dir(self):
        files = {f["p"]: f for f in self.prod["files"]}
        self.assertEqual(files["app/src/latest/java/com/example/v/LatestInfo.kt"]["s"], "latest")
        self.assertEqual(files["app/flavors/paid/java/com/example/v/PaidPrice.kt"]["s"], "paid")
        self.assertFalse(any("/src/test" in p or "/src/androidTest" in p for p in files))

    def test_outside_is_not_counted(self):
        outside = [f for f in self.data["findings"] if self.data["files"][f["f"]]["v"] == []]
        self.assertEqual([f["name"] for f in outside], ["OldModel"])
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
        with self.assertRaises(dc.av.VariantError):
            scan(self.root, variant="freeDebug")   # ライブラリのバリアント名
        err = io.StringIO()
        with redirect_stderr(err):
            code = dc.main([self.root, "--variant", "freeDebug", "-q", "-o", os.path.join(self.tmp, "o.html")])
        self.assertEqual(code, 2)
        self.assertTrue(err.getvalue().startswith("エラー: "))

    def test_list_variants(self):
        out = io.StringIO()
        with redirect_stdout(out):
            self.assertEqual(dc.main([self.root, "--list-variants"]), 0)
        self.assertIn("アプリ :app: freeDevDebug", out.getvalue())

    def test_outputs(self):
        js, cs = os.path.join(self.tmp, "a.json"), os.path.join(self.tmp, "a.csv")
        with redirect_stderr(io.StringIO()):
            self.assertEqual(dc.main([self.root, "-o", os.path.join(self.tmp, "a.html"), "--json", js, "--csv", cs]), 0)
        with open(js, encoding="utf-8") as f:
            out = json.load(f)
        row = next(r for r in out["findings"] if r["name"] == "PaidPrice")
        self.assertEqual((row["variants"], len(row["in"])), ("paid のみ", 9))
        row = next(r for r in out["findings"] if r["name"] == "Coordinates")
        self.assertEqual((row["variants"], row["in"]), ("", None))
        with open(cs, encoding="utf-8-sig") as f:
            rows = list(csv.DictReader(f))
        self.assertEqual(next(r for r in rows if "/old/" in r["file"])["variants"], "ビルド外")

    def test_without_gradle(self):
        with tempfile.TemporaryDirectory() as d:
            os.makedirs(os.path.join(d, "src", "old", "java"))
            with open(os.path.join(d, "src", "old", "java", "A.kt"), "w", encoding="utf-8") as f:
                f.write("class A(val a: Int)\nclass B(var b: Int)\n")
            data = scan(d)
            self.assertEqual(data["modules"], ["(no-gradle)"])
            self.assertEqual([(f["v"], f["vl"]) for f in data["files"]], [(None, "")])
            self.assertEqual([(f["name"], f["status"]) for f in data["findings"]], [("A", "ready")])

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
                    f.write("open class Base%d\nclass G%d(val a: Int, val b: String) : Base%d() {\n"
                            "    override fun toString() = \"G\"\n}\nclass H%d(val c: Int)\n" % (i, i, i, i))
            t = time.time()
            data = scan(root)
            self.assertLess(time.time() - t, 20)
            self.assertEqual(len(data["meta"]["variants"]), 2 * 33 * 3)
            gen = [f for f in data["findings"] if "/src/e" in data["files"][f["f"]]["p"]]
            self.assertEqual(len(gen), 600)
            f = next(f for f in gen if data["files"][f["f"]]["p"].endswith("/e0/java/G0.kt") and f["name"] == "H0")
            self.assertEqual((f["status"], data["files"][f["f"]]["vl"]), ("ready", "e0 のみ"))
        finally:
            shutil.rmtree(tmp)


if __name__ == "__main__":
    unittest.main()
