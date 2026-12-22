#!/usr/bin/env python3
"""
android-hardcoded のテスト（標準ライブラリの unittest のみ）。

    python3 -m unittest -v test_hardcoded.py

testdata/sample の行末に付けた `expect: <判定>/<用途> ...`（テストのファイルは `expect-test:`、次の行のことは
`expect-next:`）と、実際の結果が一致することを確かめる。XML は XML_EXPECTED と比べる。ビルドバリアントは、
android-common の variant-sample に testdata/variant-overlay を重ねて確かめ、期待結果を
testdata/variant-expected.json に置く。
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

import hardcoded as hc

HERE = os.path.dirname(os.path.abspath(__file__))
SAMPLE = os.path.join(HERE, "testdata", "sample")
VARIANT_SAMPLE = os.path.join(HERE, os.pardir, "android-common", "testdata", "variant-sample")
OVERLAY = os.path.join(HERE, "testdata", "variant-overlay")
VARIANT_EXPECTED = os.path.join(HERE, "testdata", "variant-expected.json")
MARK_RE = re.compile(r"expect(-test|-next)?: ((?:\w+/\w+ ?)+)")
RES = "app/src/main/res/"
XML_EXPECTED = Counter({
    ("app/src/main/AndroidManifest.xml", 2, "ui", "サンプル"): 1,
    (RES + "layout/activity_screen.xml", 8, "ui", "ログイン"): 1,
    (RES + "layout/activity_screen.xml", 11, "ui", "A & B"): 1,
    (RES + "layout/activity_screen.xml", 11, "ui", "説明"): 1,
    (RES + "layout/activity_screen.xml", 13, "ui", "VIP 会員"): 1,
    (RES + "layout/activity_screen.xml", 14, "string", "-"): 1,
    (RES + "layout/activity_screen.xml", 15, "ui", "必須"): 1,
    (RES + "menu/main.xml", 2, "ui", "共有"): 1,
    (RES + "navigation/nav.xml", 2, "ui", "ホーム"): 1,
    (RES + "xml/preferences.xml", 2, "ui", "ダーク"): 1,
    (RES + "xml/preferences.xml", 2, "ui", "オン"): 1,
})


def scan(root=SAMPLE, include_tests=True, excludes=(), variant=None, **kw):
    with redirect_stderr(io.StringIO()):
        return hc.run_scan(root, include_tests, list(excludes), verbose=False, variant=variant,
                           options=hc.Options(**kw))


def code_hits(src, kotlin=True, **kw):
    """[(判定/用途, 値)]。"""
    return [("%s/%s" % (h[2], h[3]), h[4]) for h in hc.Scanner(src, kotlin, hc.Options(**kw)).scan()]


def rows(data):
    files = data["files"]
    return [(files[f["f"]]["p"], f) for f in data["findings"]]


def expected_marks(include_tests=True):
    exp = Counter()
    for dirpath, _dirs, names in os.walk(SAMPLE):
        for name in names:
            if not name.endswith((".kt", ".java")):
                continue
            path = os.path.join(dirpath, name)
            rel = os.path.relpath(path, SAMPLE).replace(os.sep, "/")
            with open(path, encoding="utf-8") as f:
                for no, line in enumerate(f, 1):
                    m = MARK_RE.search(line)
                    if m and (include_tests or m.group(1) != "-test"):
                        for what in m.group(2).split():
                            exp[(rel, no + (m.group(1) == "-next"), what)] += 1
    return exp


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
    return {
        "files": {f["p"]: [f["s"], f["vl"]] for f in data["files"]},
        "findings": sorted("%s:%d %s %s" % (p, f["line"], f["status"], f["value"]) for p, f in rows(data)),
        "counts": data["meta"]["counts"],
        "outsideFiles": data["meta"]["outsideFiles"],
        "outsideFindings": data["meta"]["outsideFindings"],
    }


class SampleTest(unittest.TestCase):
    maxDiff = None

    @classmethod
    def setUpClass(cls):
        cls.data = scan()

    def code(self, data):
        return Counter((p, f["line"], "%s/%s" % (f["status"], f["use"])) for p, f in rows(data)
                       if not p.endswith(".xml"))

    def test_code_matches_expectations(self):
        act, exp = self.code(self.data), expected_marks()
        self.assertEqual((sorted((act - exp).elements()), sorted((exp - act).elements())), ([], []),
                         "(誤検出, 検出漏れ)")

    def test_xml_matches_expectations(self):
        act = Counter((p, f["line"], f["status"], f["value"]) for p, f in rows(self.data) if p.endswith(".xml"))
        self.assertEqual(act, XML_EXPECTED)

    def test_tests_are_excluded_by_default(self):
        data = scan(include_tests=False)
        self.assertEqual(self.code(data), expected_marks(include_tests=False))
        self.assertFalse(any("/src/test/" in f["p"] for f in data["files"]))

    def test_strings_in_variables_are_skipped(self):
        values = {f["value"] for _, f in rows(self.data)}
        for v in ("extra_id", "見出し", "定数の題", "auto", "題", "変数への代入", "組", "Legacy", "メッセージ"):
            self.assertNotIn(v, values)
        self.assertGreater(self.data["meta"]["skipped"][hc.SKIPPED_VARIABLE], 10)

    def test_snippet_marks_the_literal(self):
        for p, f in rows(self.data):
            marked = f["code"][f["a"]:f["b"]]
            if p.endswith(".xml"):
                self.assertTrue(marked and '"' not in marked.strip('"'), (p, f["line"], marked))
            elif "\n" not in f["value"]:
                self.assertEqual(marked, '"%s"' % f["value"] if f["kind"] == "string" else f["value"])

    def test_ignore_comments(self):
        self.assertEqual(self.data["meta"]["suppressed"], 3)
        self.assertFalse({"無視", "次の行も無視", "99"} & {f["value"] for _, f in rows(self.data)})

    def test_only(self):
        s, n = scan(only="strings"), scan(only="numbers")
        self.assertEqual({f["kind"] for f in s["findings"]}, {"string"})
        self.assertEqual({f["kind"] for f in n["findings"]}, {"number"})
        self.assertEqual(len(s["findings"]) + len(n["findings"]), len(self.data["findings"]))
        self.assertEqual(n["meta"]["xmlFiles"], 0)


class ScannerTest(unittest.TestCase):
    def test_variable_or_argument(self):
        self.assertEqual(code_hits('val a = "x"\nvar b: String = "y" + "z"\nval c = if (d) "p" else "q"'), [])
        self.assertEqual(code_hits('val a = f("x")\nval b = listOf("y")'), [("string/arg", "x"), ("string/arg", "y")])
        self.assertEqual(code_hits('class A { String a = "x"; void f() { a = "y"; g("z"); } }', False),
                         [("string/arg", "z")])
        self.assertEqual(code_hits('class A { String[] a = {"x", "y"}; }', False), [])
        # getter の本体は変数の値ではない
        self.assertEqual(code_hits('val g: List<Int> get() = "x"'), [("string/other", "x")])

    def test_ui_property_and_own_variable(self):
        self.assertEqual(code_hits('fun f() { view.title = "x"; title = "y" }'), [("ui/ui", "x"), ("ui/ui", "y")])
        self.assertEqual(code_hits('var title = ""\nfun f() { view.title = "x"; title = "y"; this.title = "z" }'),
                         [("ui/ui", "x")])

    def test_ui_call_option(self):
        src = 'showBanner("a", "b")'
        self.assertEqual([k for k, _ in code_hits(src)], ["string/arg"] * 2)
        self.assertEqual([k for k, _ in code_hits(src, ui_calls=[hc.parse_ui_call("showBanner:1")])],
                         ["string/arg", "ui/ui"])
        self.assertEqual(hc.parse_ui_call("f:0,2"), ("f", (0, 2)))
        for bad in ("a b", "f:", "f:x"):
            self.assertRaises(ValueError, hc.parse_ui_call, bad)

    def test_ignore_number_option(self):
        src = "f(2, -2, 100, 1.0, 0x64)"
        self.assertEqual([v for _, v in code_hits(src)], ["2", "-2", "100", "0x64"])
        self.assertEqual([v for _, v in code_hits(src, ignore_numbers=[hc.parse_ignore_number(x)
                                                                       for x in ("-2", "100")])], ["2"])
        self.assertRaises(ValueError, hc.parse_ignore_number, "abc")

    def test_statement_boundaries(self):
        # return の後の改行・for の ; で文が終わる
        self.assertEqual(code_hits('when (k) {\n"a" -> return\n"b" -> return\n}'),
                         [("string/compare", "a"), ("string/compare", "b")])
        self.assertEqual(code_hits("class A { void f() { for (int i = 2; i < 10; i++) {} } }", False)[1],
                         ("magic/compare", "10"))
        self.assertEqual(code_hits("f(-\n\n\n\n5)"), [("magic/arg", "-5")])

    def test_nested_templates(self):
        src = 'f("${m["{"]}")\nval x = 2\ng("後")'
        self.assertEqual(code_hits(src), [("string/key", "{"), ("named/value", "2"), ("text/arg", "後")])

    def test_broken_source_does_not_crash(self):
        with open(os.path.join(SAMPLE, "app/src/main/java/com/example/hc/Strings.kt"), encoding="utf-8") as f:
            src = f.read()
        for i in range(0, len(src), 7):
            code_hits(src[:i])
            code_hits(src[i:])
            code_hits(src[i:], False)


class OutputTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def run_main(self, *args):
        err = io.StringIO()
        with redirect_stderr(err):
            code = hc.main(list(args))
        return code, err.getvalue()

    def test_outputs_and_compare(self):
        page_path, js, cs = (os.path.join(self.tmp, "r." + e) for e in ("html", "json", "csv"))
        code, err = self.run_main(SAMPLE, "-o", page_path, "--json", js, "--csv", cs)
        self.assertEqual(code, 0)
        self.assertIn("判定別: 画面に出る文字列", err)
        self.assertIn(hc.SKIPPED_VARIABLE, err)
        with open(page_path, encoding="utf-8") as f:
            page = f.read()
        self.assertNotIn(hc.DATA_MARKER, page)
        for bad in ("<script src", "<link ", "@import", "url(http", "fetch(", "XMLHttpRequest", "WebSocket"):
            self.assertNotIn(bad, page)
        self.assertEqual(page.count("</script>"), 1)
        with open(js, encoding="utf-8") as f:
            out = json.load(f)
        self.assertEqual(out["meta"]["tool"], hc.TOOL_NAME)
        self.assertEqual(len(out["findings"]), sum(out["meta"]["counts"].values()))
        with open(cs, encoding="utf-8-sig", newline="") as f:
            table = list(csv.reader(f))
        self.assertEqual(table[0], hc.CSV_COLUMNS)
        self.assertEqual({len(r) for r in table}, {len(hc.CSV_COLUMNS)})
        self.assertEqual(len(table) - 1, len(out["findings"]))

        n = sum(1 for r in out["findings"] if r["file"].endswith("Numbers.kt"))
        code, err = self.run_main(SAMPLE, "-o", page_path, "--compare", js, "--exclude", "*/Numbers.kt")
        self.assertIn("解消 %d 件 / 新規 0 件" % n, err)
        code, err = self.run_main(SAMPLE, "-o", page_path, "--compare", js, "--include-tests", "--only", "strings")
        self.assertIn("前回とテストの扱いが異なります", err)
        self.assertIn("前回と --only の指定が異なります", err)

    def test_argument_errors(self):
        other = os.path.join(self.tmp, "other.json")
        with open(other, "w", encoding="utf-8") as f:
            json.dump({"meta": {"tool": "android-var-to-val"}}, f)
        for args in ([os.path.join(self.tmp, "nope")], [SAMPLE, "--compare", other], [SAMPLE, "--ui-call", "a b"],
                     [SAMPLE, "--ignore-number", "x"], [SAMPLE, "--variant", "nope"]):
            code, err = self.run_main(*(args + ["-o", os.path.join(self.tmp, "o.html")]))
            self.assertEqual(code, 2, args)
            self.assertTrue(err.startswith("エラー: "), err)


class VariantTest(unittest.TestCase):
    maxDiff = None

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp()
        cls.root = make_variant_project(cls.tmp)
        cls.data = scan(cls.root)
        cls.prod = scan(cls.root, include_tests=False)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp)

    def test_expected(self):
        with open(VARIANT_EXPECTED, encoding="utf-8") as f:
            exp = json.load(f)
        self.assertEqual(variant_summary(self.data), exp["withTests"])
        self.assertEqual(variant_summary(self.prod), exp["excludeTests"])

    def test_labels_and_outside(self):
        by = {f["value"]: self.data["files"][f["f"]] for f in self.data["findings"]
              if "Test" not in self.data["files"][f["f"]]["p"]}
        self.assertEqual({v: by[v]["vl"] for v in ("共通", "無料版", "500", "有料版", "latest", "古い")},
                         {"共通": "", "無料版": "free のみ", "500": "paid のみ", "有料版": "paid のみ",
                          "latest": "latest のみ", "古い": "ビルド外"})
        self.assertEqual(self.data["meta"]["outsideFindings"], 1)
        self.assertEqual(sum(self.data["meta"]["counts"].values()), len(self.data["findings"]) - 1)

    def test_selected_variant_matches_html_selection(self):
        names = self.data["meta"]["variants"]

        def hits(data, keep):
            return sorted((p, f["line"], f["value"], f["status"]) for p, f in rows(data)
                          if keep(data["files"][f["f"]]))
        for include_tests, base in ((True, self.data), (False, self.prod)):
            for name in ("freeDevDebug", "paidProdRelease", "freeLatestStaging"):
                v = names.index(name)
                d = scan(self.root, include_tests=include_tests, variant=name)
                self.assertEqual(hits(base, lambda f: f["v"] is None or v in f["v"]), hits(d, lambda f: True))
                self.assertEqual((d["meta"]["variants"], d["meta"]["outsideFindings"]), ([name], 0))

    def test_unknown_variant_and_list(self):
        with self.assertRaises(hc.av.VariantError):
            scan(self.root, variant="freeDebug")    # ライブラリのバリアント名
        out = io.StringIO()
        with redirect_stdout(out):
            self.assertEqual(hc.main([self.root, "--list-variants"]), 0)
        self.assertIn("アプリ :app: freeDevDebug", out.getvalue())

    def test_without_gradle(self):
        with tempfile.TemporaryDirectory() as d:
            os.makedirs(os.path.join(d, "src", "old"))
            with open(os.path.join(d, "src", "old", "A.kt"), "w", encoding="utf-8") as f:
                f.write('fun f() = g("x", 5)\n')
            data = scan(d)
            self.assertEqual([(f["v"], f["vl"]) for f in data["files"]], [(None, "")])
            self.assertEqual([f["value"] for f in data["findings"]], ["x", "5"])

    def test_many_variants_and_files_are_fast(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_variant_project(tmp)
            path = os.path.join(root, "app", "build.gradle.kts")
            with open(path, encoding="utf-8") as f:
                text = f.read()
            line = '        create("latest") { dimension = "env" }\n'
            self.assertIn(line, text)
            text = text.replace(line, line + "".join(
                '        create("e%d") { dimension = "env" }\n' % i for i in range(30)))
            with open(path, "w", encoding="utf-8") as f:
                f.write(text)
            for i in range(300):
                p = os.path.join(root, "app", "src", "e%d" % (i % 30), "java", "G%d.kt" % i)
                os.makedirs(os.path.dirname(p), exist_ok=True)
                with open(p, "w", encoding="utf-8") as f:
                    f.write('fun f(x: Int) { view.text = "文 $x"; if (x > 9) h(8, "k") }\n' * 20)
            t = time.time()
            data = scan(root)
            self.assertLess(time.time() - t, 20)
            self.assertEqual(len(data["meta"]["variants"]), 2 * 33 * 3)
            self.assertEqual(sum(1 for p, _ in rows(data) if "/src/e" in p), 300 * 20 * 4)


if __name__ == "__main__":
    unittest.main()
