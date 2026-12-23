#!/usr/bin/env python3
"""
android-gson-models のテスト（標準ライブラリの unittest のみ）。

    python3 -m unittest -v test_gson_models.py

testdata/sample の、クラスの行に付けた `expect: <区分> <向き> [<注意>,...]`（テストのファイルは `expect-test:`）と、
実際の結果が一致することを確かめる。印のないクラスは、検出しないことを確かめる。ビルドバリアントは、android-common の
variant-sample に testdata/variant-overlay を重ねて確かめ、期待結果を testdata/variant-expected.json に置く。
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

import gson_models as gm
import gson_source as gs

HERE = os.path.dirname(os.path.abspath(__file__))
SAMPLE = os.path.join(HERE, "testdata", "sample")
VARIANT_SAMPLE = os.path.join(HERE, os.pardir, "android-common", "testdata", "variant-sample")
OVERLAY = os.path.join(HERE, "testdata", "variant-overlay")
VARIANT_EXPECTED = os.path.join(HERE, "testdata", "variant-expected.json")
EXPECT_RE = re.compile(r"expect(-test)?: (confirmed|review|annotated) (rw|r|w|-)(?: ([\w,]+))?")


def scan(root, **kw):
    kw.setdefault("verbose", False)
    return gm.run_scan(root, **kw)


def expected_marks(include_tests):
    out = {}
    for path, rel in gm.walk(SAMPLE, []):
        if rel.endswith((".kt", ".java")):
            with open(path, encoding="utf-8") as f:
                for i, line in enumerate(f, 1):
                    m = EXPECT_RE.search(line)
                    if m and (include_tests or not m.group(1)):
                        out[(rel, i)] = (m.group(2), m.group(3), sorted(m.group(4).split(",")) if m.group(4) else [])
    return out


def results(data):
    return {(data["files"][f["f"]]["p"], f["line"]): (f["status"], "".join(f["dirs"]) or "-", sorted(f["flags"]))
            for f in data["findings"]}


def scan_source(files, gradle="android { }", **kw):
    """{パス: 本文} の小さなプロジェクトを解析する。"""
    with tempfile.TemporaryDirectory() as d:
        files = dict(files)
        files["app/build.gradle"] = "plugins { id 'com.android.application' }\n" + gradle
        files["settings.gradle"] = 'include(":app")\n'
        for name, text in files.items():
            p = os.path.join(d, name if "/" in name or name.endswith(".gradle") else "app/src/main/java/" + name)
            os.makedirs(os.path.dirname(p), exist_ok=True)
            with open(p, "w", encoding="utf-8") as f:
                f.write(text)
        return scan(d, **kw)


def statuses(data):
    return {f["name"]: f["status"] for f in data["findings"]}


class SampleTest(unittest.TestCase):
    maxDiff = None

    @classmethod
    def setUpClass(cls):
        cls.data = scan(SAMPLE)

    def test_marks(self):
        self.assertEqual(results(self.data), expected_marks(False))

    def test_marks_with_tests(self):
        self.assertEqual(results(scan(SAMPLE, include_tests=True)), expected_marks(True))

    def test_unresolved_calls_are_listed(self):
        got = [(os.path.basename(self.data["files"][u["f"]]["p"]), "unresolved" in u["code"])
               for u in self.data["unresolved"]]
        self.assertEqual(got, [("Direct.kt", True)])

    def test_route(self):
        by = {f["name"]: f for f in self.data["findings"]}
        self.assertEqual([r["c"] for r in by["ParentField"]["route"]], ["Root", "Parent", "ParentField"])
        self.assertIn("ラッパー XmlReader.read", by["XmlItem"]["route"][0]["t"])
        self.assertRegex(by["XmlItem"]["route"][0]["p"], r"Wrappers\.kt:\d+$")

    def test_ignore_comment(self):
        self.assertNotIn("Hidden", statuses(self.data))
        self.assertEqual(self.data["meta"]["suppressed"], 1)


class UseTest(unittest.TestCase):
    """サンプルにない書き方。"""
    HEAD = "package a\nimport com.google.gson.*\nimport com.google.gson.reflect.TypeToken\n"

    def names(self, body, **kw):
        return statuses(scan_source({"A.kt": self.HEAD + body}, **kw))

    def test_result_of_read_is_written(self):
        got = scan_source({"A.kt": self.HEAD + "class M(val a: Int)\nfun f(g: Gson, s: String) {\n"
                           "  val v = g.fromJson(s, M::class.java)\n  g.toJson(v)\n}\n"})
        self.assertEqual(got["findings"][0]["dirs"], ["r", "w"])
        self.assertEqual(got["unresolved"], [])

    def test_scope_functions_and_extension(self):
        got = self.names("class A(val a: Int)\nclass B(val a: Int)\nclass C(val a: Int)\n"
                         "inline fun <reified T> Gson.read(s: String): T = fromJson(s, T::class.java)\n"
                         "class R(private val gson: Gson) {\n  private var c: C? = null\n"
                         "  fun f(s: String) { with(gson) { fromJson(s, A::class.java) }\n"
                         "    val b: B = gson.read(s)\n    c = gson.read(s) }\n}\n")
        self.assertEqual(got, {"A": "confirmed", "B": "confirmed", "C": "confirmed"})

    def test_gsonxml_wrapper_with_kclass_and_companion(self):
        src = ("package a\nimport com.stanfy.gsonxml.*\nimport kotlin.reflect.KClass\nclass X(val i: Y?)\nclass Y(val a: Int)\n"
               "class Conv private constructor(private val gsonXml: GsonXml) {\n"
               "  fun <T : Any> convert(xml: String, clazz: KClass<T>): T? = try { gsonXml.fromXml(xml, clazz.java) }"
               " catch (e: Exception) { null }\n"
               "  companion object { val instance: Conv by lazy { Conv(GsonXmlBuilder().create()) } }\n}\n"
               "fun use(s: String) = Conv.instance.convert(s, X::class)\n")
        self.assertEqual(statuses(scan_source({"A.kt": src})), {"X": "confirmed", "Y": "confirmed"})

    def test_gson_call_option(self):
        src = ("package a\nimport lib.XmlUtil\nimport lib.Other\nclass X(val a: Int)\nclass Y(val a: Int)\nclass Z(val a: Int)\n"
               "class W(val a: Int)\n"
               "fun use(s: String) {\n  XmlUtil.parse(s, X::class.java)\n  Other.parse(s, Y::class.java)\n"
               "  val z: Z = XmlUtil.parse(s)\n  XmlUtil.parse(W(1))\n}\n")
        self.assertEqual(statuses(scan_source({"A.kt": src})), {})
        got = scan_source({"A.kt": src}, gson_calls=["XmlUtil.parse"])
        self.assertEqual({f["name"]: f["dirs"] for f in got["findings"]}, {"X": ["r"], "Z": ["r"], "W": ["w"]})
        self.assertEqual(set(statuses(scan_source({"A.kt": src}, gson_calls=["parse"]))), {"X", "Y", "Z", "W"})
        got = scan_source({"A.kt": src}, gson_calls=["Nope.parse"])
        self.assertTrue(any("Nope.parse" in w for w in got["meta"]["warnings"]))

    def test_same_simple_name_is_resolved_by_import(self):
        files = {"a/M.kt": "package a\nclass M(val a: Int)\n", "b/M.kt": "package b\nclass M(val b: Int)\n",
                 "U.kt": "package c\nimport b.M\nimport com.google.gson.Gson\nfun f(s: String) = Gson().fromJson(s, M::class.java)\n"}
        files = {"app/src/main/java/" + k: v for k, v in files.items()}
        self.assertEqual([f["fqn"] for f in scan_source(files)["findings"]], ["b.M"])

    def test_retrofit_converters(self):
        api = ("package a\nimport retrofit2.http.GET\nclass U(val a: Int)\ninterface Api { @GET(\"u\") suspend fun u(): U }\n")
        use = "package a\nval f = %s\n"
        got = scan_source({"A.kt": api})
        self.assertEqual(got["findings"], [])
        self.assertTrue(any("--retrofit-gson" in w for w in got["meta"]["warnings"]))
        self.assertEqual(statuses(scan_source({"A.kt": api}, retrofit_gson=True)), {"U": "confirmed"})
        gsonf, moshi = "GsonConverterFactory.create()", "MoshiConverterFactory.create()"
        self.assertEqual(statuses(scan_source({"A.kt": api, "B.kt": use % gsonf})), {"U": "confirmed"})
        self.assertEqual(statuses(scan_source({"A.kt": api, "B.kt": use % moshi})), {})
        self.assertEqual(statuses(scan_source({"A.kt": api, "B.kt": use % (gsonf + " to " + moshi)})), {"U": "review"})
        # Retrofit 1 は、既定で Gson を使う
        old = "package a;\nimport retrofit.Callback;\nimport retrofit.http.GET;\nclass U { int a; }\n" \
              "interface Api { @GET(\"/u\") void u(Callback<U> cb); }\n"
        self.assertEqual(statuses(scan_source({"A.java": old})), {"U": "confirmed"})

    def test_guava_type_token_and_comments(self):
        src = ("package a\nimport com.google.common.reflect.TypeToken\nclass G(val a: Int)\nclass H(val a: Int)\n"
               "val t = object : TypeToken<G>() {}\n// Gson().fromJson(s, H::class.java)\nval s = \"Gson().fromJson(s, H::class.java)\"\n")
        self.assertEqual(statuses(scan_source({"A.kt": src})), {})

    def test_minify(self):
        src = {"A.kt": self.HEAD + "class M(val a: Int)\nfun f(s: String) = Gson().fromJson(s, M::class.java)\n"}
        flags = [scan_source(src, g, assume_minify=am)["findings"][0]["flags"] for g, am in (
            ("android { }", False), ("android { }", True),
            ("android { buildTypes { release { minifyEnabled true } } }", False),
            ("android { buildTypes { release { // minifyEnabled true\n } } }", False))]
        self.assertEqual(flags, [[], ["noname"], ["noname"], []])
        kept = dict(src)
        kept["app/proguard-rules.pro"] = "-dontobfuscate\n"
        self.assertEqual(scan_source(kept, assume_minify=True)["findings"][0]["flags"], [])

    def test_nested_template_does_not_break_braces(self):
        src = self.HEAD + "class M(val a: Int)\nfun a(m: Map<String, Int>) = \"${m[\"{\"]}\"\n" \
            "class R {\n  fun f(s: String) = Gson().fromJson(s, M::class.java)\n}\n"
        self.assertEqual(statuses(scan_source({"A.kt": src})), {"M": "confirmed"})
        code = gs.SourceFile("A.kt", src, False).code
        self.assertEqual(code.count("{"), code.count("}"))


class KeepTest(unittest.TestCase):
    def keeps(self, rule, src="package a.b\n@Model class C(val x: Int) : Base()\nopen class Base\n"):
        k = gm.KeepRules()
        k.add("p.pro", rule)
        sf = gs.SourceFile("A.kt", src, False)
        idx = gs.Index([sf])
        return k.keeps(idx.by_fq["a.b.C"][0], idx)

    def test_rules(self):
        for rule, want in (
                ("-keep class a.b.C { *; }", True), ("-keep class a.b.** { <fields>; }", True),
                ("-keepclassmembers class a.b.* {\n  private <fields>;\n}", True),
                ("-keep class a.b.C", False), ("-keep class a.b.C { <init>(); }", False),
                ("-keep class a.c.** { *; }", False), ("-keep,allowobfuscation class a.b.C { *; }", False),
                ("-keep class * extends a.b.Base { *; }", True), ("-keep class * extends a.b.Other { *; }", False),
                ("-keep @a.Model class * { *; }", True), ("-keep @a.Entity class * { *; }", False),
                ("-keep class a.b.C\n-keep class a.x.D { *; }", False), ("# -keep class a.b.C { *; }", False)):
            self.assertEqual(self.keeps(rule), want, rule)


class OutputTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def run_main(self, *args):
        err = io.StringIO()
        with redirect_stderr(err):
            code = gm.main(list(args))
        return code, err.getvalue()

    def test_outputs_and_compare(self):
        html, js, cs = (os.path.join(self.tmp, "r." + x) for x in ("html", "json", "csv"))
        code, err = self.run_main(SAMPLE, "-o", html, "--json", js, "--csv", cs)
        self.assertEqual(code, 0)
        self.assertIn("判定別: 確実", err)
        with open(html, encoding="utf-8") as f:
            page = f.read()
        self.assertNotIn(gm.DATA_MARKER, page)
        for bad in ("<script src", "<link ", "@import", "url(http", "fetch(", "XMLHttpRequest", "WebSocket"):
            self.assertNotIn(bad, page)
        self.assertEqual(page.count("</script>"), 1)
        with open(js, encoding="utf-8") as f:
            out = json.load(f)
        self.assertEqual(out["meta"]["tool"], gm.TOOL_NAME)
        self.assertEqual(len(out["findings"]), sum(out["meta"]["counts"].values()))
        with open(cs, encoding="utf-8-sig") as f:
            rows = list(csv.DictReader(f))
        self.assertEqual(list(rows[0].keys()), gm.CSV_COLUMNS)
        self.assertEqual(len(rows), len(out["findings"]))
        row = next(r for r in rows if r["name"] == "NonNullField")
        self.assertEqual((row["status"], row["directions"], row["risks"]), ("確実", "読み込み", "a: 項目がないと null"))
        n = sum(1 for r in out["findings"] if r["file"].endswith("Risks.kt"))
        code, err = self.run_main(SAMPLE, "-o", html, "--compare", js, "--exclude", "*/Risks.kt")
        self.assertIn("なくなった %d 件 / 新規 0 件" % n, err)
        code, err = self.run_main(SAMPLE, "-o", html, "--compare", js, "--gson-call", "x")
        self.assertIn("前回とラッパーの指定が異なります", err)

    def test_argument_errors(self):
        o = os.path.join(self.tmp, "o.html")
        other = os.path.join(self.tmp, "other.json")
        with open(other, "w", encoding="utf-8") as f:
            json.dump({"meta": {"tool": "android-nonnull"}}, f)
        for args in ((os.path.join(self.tmp, "nope"),), (SAMPLE, "--compare", other), (SAMPLE, "--gson-call", "a b"),
                     (SAMPLE, "--variant", "nope")):
            code, err = self.run_main(*(args + ("-o", o)))
            self.assertEqual(code, 2, args)
            self.assertTrue(err.startswith("エラー: "), err)
        self.assertFalse(os.path.exists(o))


def variant_summary(data):
    files = data["files"]
    return sorted([files[f["f"]]["p"], f["name"], f["status"], files[f["f"]]["s"], files[f["f"]]["vl"]]
                  for f in data["findings"])


class VariantTest(unittest.TestCase):
    maxDiff = None

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp()
        cls.root = os.path.join(cls.tmp, "p")
        shutil.copytree(VARIANT_SAMPLE, cls.root)
        for dp, _d, fs in os.walk(OVERLAY):
            for f in fs:
                dst = os.path.join(cls.root, os.path.relpath(os.path.join(dp, f), OVERLAY))
                os.makedirs(os.path.dirname(dst), exist_ok=True)
                shutil.copy(os.path.join(dp, f), dst)
        cls.data = scan(cls.root)
        cls.with_tests = scan(cls.root, include_tests=True)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp)

    def test_expected(self):
        with open(VARIANT_EXPECTED, encoding="utf-8") as f:
            exp = json.load(f)
        self.assertEqual(variant_summary(self.data), exp["excludeTests"])
        self.assertEqual(variant_summary(self.with_tests), exp["withTests"])

    def test_judgement(self):
        got = statuses(self.data)
        # main の SharedModel を使うのは free のコードだけなので、part の型は free の FlavorPart だけをたどる
        self.assertEqual(got["FreeInner"], "confirmed")
        self.assertNotIn("PaidInner", got)
        self.assertEqual(got["UsedByOld"], "review")        # ビルド外のコードだけが使う
        self.assertNotIn("UsedByTest", got)
        self.assertEqual(statuses(self.with_tests)["UsedByTest"], "confirmed")

    def test_outside_is_not_counted(self):
        out = [f["name"] for f in self.data["findings"] if self.data["files"][f["f"]]["v"] == []]
        self.assertEqual(out, ["OldModel"])
        self.assertEqual(sum(self.data["meta"]["counts"].values()), len(self.data["findings"]) - 1)

    def test_selected_variant_matches_html_selection(self):
        names = self.data["meta"]["variants"]

        def hits(data, key, keep):
            fs = data["files"]
            return sorted((fs[f["f"]]["p"], f["line"], f["name"]) for f in data[key] if keep(fs[f["f"]]))
        for name in ("freeDevDebug", "paidProdRelease", "freeLatestStaging"):
            v = names.index(name)
            d = scan(self.root, variant=name)
            for key in ("findings", "unresolved", "wrappers"):
                self.assertEqual(hits(self.data, key, lambda f: f["v"] is None or v in f["v"]), hits(d, key, lambda f: True))
            self.assertEqual(d["meta"]["variants"], [name])

    def test_unknown_and_list_variants(self):
        with self.assertRaises(gm.av.VariantError):
            scan(self.root, variant="freeDebug")   # ライブラリのバリアント名
        out = io.StringIO()
        with redirect_stdout(out):
            self.assertEqual(gm.main([self.root, "--list-variants"]), 0)
        self.assertIn("アプリ :app: freeDevDebug", out.getvalue())

    def test_without_gradle(self):
        with tempfile.TemporaryDirectory() as d:
            os.makedirs(os.path.join(d, "src", "a"))
            with open(os.path.join(d, "src", "a", "A.kt"), "w", encoding="utf-8") as f:
                f.write("import com.google.gson.Gson\nclass A(val a: Int)\nval a = Gson().fromJson(\"\", A::class.java)\n")
            self.assertEqual(statuses(scan(d)), {"A": "confirmed"})

    def test_many_files_and_variants_are_fast(self):
        flavors = "".join("        e%d { dimension 'env' }\n" % i for i in range(30))
        files = {"app/src/e%d/java/G%d.kt" % (i % 30, i):
                 "package p\nimport com.google.gson.Gson\nclass G%d(val next: G%d?)\n"
                 "fun f%d(s: String) = Util.parse(s, G%d::class.java)\n" % (i, (i + 30) % 300, i, i) for i in range(300)}
        files["U.kt"] = "package p\nimport com.google.gson.Gson\nobject Util {\n" \
                        "  fun <T> parse(s: String, c: Class<T>): T = Gson().fromJson(s, c)\n}\n"
        t = time.time()
        data = scan_source(files, "android {\n  flavorDimensions 'env'\n  productFlavors {\n%s  }\n}\n" % flavors)
        self.assertLess(time.time() - t, 20)
        self.assertEqual(data["meta"]["counts"]["confirmed"], 300)


if __name__ == "__main__":
    unittest.main()
