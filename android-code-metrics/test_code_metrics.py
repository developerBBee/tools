#!/usr/bin/env python3
"""
android-code-metrics のテスト（標準ライブラリの unittest のみ）。

    python3 -m unittest -v test_code_metrics.py

testdata/sample のソースに書いた expect: / expect-class: の印と、実際の計測結果が一致することを確かめる。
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

import code_metrics as cm

HERE = os.path.dirname(os.path.abspath(__file__))
SAMPLE = os.path.join(HERE, "testdata", "sample")
VARIANT_SAMPLE = os.path.join(HERE, os.pardir, "android-common", "testdata", "variant-sample")
VARIANT_EXPECTED = os.path.join(HERE, "testdata", "variant-expected.json")
MARK_RE = re.compile(r"expect(-class)?: (.+?)((?:\s+\w+=\S+)*)\s*$")
FN_KEYS = {"cc": "complexity", "nest": "nesting", "params": "params", "lines": "lines", "compose": "composable"}
CLASS_KEYS = {"functions": "functions", "lines": "lines"}


def scan(root=SAMPLE, include_tests=True, excludes=(), limits=None, variant=None):
    with redirect_stderr(io.StringIO()):
        return cm.run_scan(root, include_tests, list(excludes), limits or dict(cm.DEFAULT_LIMITS), verbose=False,
                           variant=variant)


def variant_summary(data):
    """期待値と比べる形: ファイル → (ソースセット, テストか, バリアントの説明)、合計の一部、バリアントごとの合計。"""
    keys = ("files", "codeLines", "functions", "classes", "testCodeLines", "outsideFiles", "outsideCodeLines",
            "variantSpecificCodeLines")
    return {
        "files": {f["path"]: [f["sourceSet"], f["test"], f["inLabel"]] for f in data["files"]},
        "totals": {k: data["totals"][k] for k in keys},
        "variantTotals": {v["name"]: [v["files"], v["codeLines"]] for v in data["variantTotals"]},
    }


def read_marks(root):
    """{(path, line): (kind, name, {key: value})}"""
    marks = {}
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d != "build"]
        for f in filenames:
            if not f.endswith((".kt", ".java")):
                continue
            rel = os.path.relpath(os.path.join(dirpath, f), root).replace(os.sep, "/")
            with open(os.path.join(dirpath, f), encoding="utf-8") as fh:
                for no, line in enumerate(fh, 1):
                    m = MARK_RE.search(line)
                    if m:
                        attrs = dict(kv.split("=", 1) for kv in m.group(3).split())
                        marks[(rel, no)] = ("class" if m.group(1) else "fn", m.group(2), attrs)
    return marks


class SampleTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = scan()
        cls.marks = read_marks(SAMPLE)

    def path(self, item):
        return self.data["files"][item["file"]]["path"]

    def check(self, kind, items, keys):
        errors = []
        seen = set()
        for it in items:
            key = (self.path(it), it["line"])
            seen.add(key)
            mark = self.marks.get(key)
            label = "%s:%d %s" % (key[0], key[1], it["name"])
            if not mark or mark[0] != kind:
                errors.append("印のない%s: %s" % ("関数" if kind == "fn" else "クラス", label))
                continue
            _, name, attrs = mark
            if kind == "fn":
                if it["name"] != name or it["class"] != attrs.get("class", ""):
                    errors.append("%s: 名前 期待 %s / %s, 実際 %s / %s" % (
                        label, attrs.get("class", ""), name, it["class"], it["name"]))
            elif it["name"] != name:
                errors.append("%s: 名前 期待 %s, 実際 %s" % (label, name, it["name"]))
            for k, field in keys.items():
                if k in attrs and int(attrs[k]) != it[field]:
                    errors.append("%s: %s 期待 %s, 実際 %d" % (label, k, attrs[k], it[field]))
        for key, (k, name, _) in sorted(self.marks.items()):
            if k == kind and key not in seen:
                errors.append("検出されなかった: %s:%d %s" % (key[0], key[1], name))
        self.assertFalse(errors, "\n" + "\n".join(errors))

    def test_functions_match_marks(self):
        self.check("fn", self.data["functions"], FN_KEYS)

    def test_classes_match_marks(self):
        self.check("class", self.data["classes"], CLASS_KEYS)

    def test_line_counts(self):
        f = next(f for f in self.data["files"] if f["path"].endswith("Counts.kt"))
        self.assertEqual((f["lines"], f["code"], f["comment"], f["blank"]), (11, 5, 4, 2))
        self.assertEqual(f["package"], "com.example.app")

    def test_files_modules_and_generated_dirs(self):
        paths = [f["path"] for f in self.data["files"]]
        self.assertFalse(any("/build/" in p for p in paths))
        self.assertEqual(self.data["modules"], [":app", ":lib"])
        test_file = next(f for f in self.data["files"] if f["path"].endswith("ExampleTest.kt"))
        self.assertTrue(test_file["test"])
        self.assertEqual(test_file["sourceSet"], "test")

    def test_totals_exclude_tests(self):
        t = self.data["totals"]
        prod = [f for f in self.data["files"] if not f["test"]]
        self.assertEqual(t["files"], len(prod))
        self.assertEqual(t["codeLines"], sum(f["code"] for f in prod))
        self.assertEqual(t["codeLines"], t["kotlinCodeLines"] + t["javaCodeLines"])
        test_code = sum(f["code"] for f in self.data["files"] if f["test"])
        self.assertEqual(t["testCodeLines"], test_code)
        self.assertGreater(test_code, 0)
        self.assertEqual(t["functions"], sum(1 for f in self.data["functions"]
                                             if not self.data["files"][f["file"]]["test"]))

    def test_default_limits(self):
        t = self.data["totals"]
        # 既定の閾値を超えるのは deep（ネスト 5 > 4、引数 6 > 5）、longSignature（引数 6 > 5）、
        # DeepScreen（@Composable、ネスト 7 > 6）だけ。LoginForm（@Composable、ネスト 6・引数 7）は超えない
        self.assertEqual((t["overComplexity"], t["overFunctionLines"], t["overNesting"], t["overParams"]),
                         (0, 0, 2, 2))
        self.assertEqual(t["composableFunctions"], 3)

    def test_compose_limits(self):
        fns = {f["name"]: f for f in self.data["functions"]}
        lim = self.data["limits"]
        self.assertEqual(cm.over_flags(fns["LoginForm"], lim), [])
        self.assertEqual(cm.over_flags(fns["DeepScreen"], lim), ["nesting"])
        # Compose 用の閾値を通常と同じにすると、LoginForm も超える
        strict = dict(lim, composeNesting=lim["nesting"], composeParams=lim["params"])
        self.assertEqual(cm.over_flags(fns["LoginForm"], strict), ["nesting", "params"])
        t = scan(limits=strict)["totals"]
        self.assertEqual((t["overNesting"], t["overParams"]), (3, 3))

    def test_custom_limits(self):
        limits = dict(cm.DEFAULT_LIMITS, complexity=4, functionLines=10, classLines=50)
        t = scan(limits=limits)["totals"]
        prod = [f for f in self.data["functions"] if not self.data["files"][f["file"]]["test"]]
        self.assertEqual(t["overComplexity"], sum(1 for f in prod if f["complexity"] > 4))
        self.assertEqual(t["overFunctionLines"], sum(1 for f in prod if f["lines"] > 10))
        self.assertGreater(t["overComplexity"], 0)
        self.assertGreater(t["overClassLines"], 0)

    def test_exclude_options(self):
        data = scan(include_tests=False, excludes=["lib/*"])
        paths = [f["path"] for f in data["files"]]
        self.assertFalse(any(p.startswith("lib/") or "/test/" in p for p in paths))


class SnippetTest(unittest.TestCase):
    """小さなソースでの境界条件。"""

    def fns(self, src, kotlin=True):
        _, fns, _, _ = cm.analyze_source(src, kotlin)
        return [(f["name"], f["complexity"], f["lines"]) for f in fns]

    def test_unterminated_and_crlf(self):
        src = 'fun a() {\r\n    val s = "unterminated\r\n    if (x) y\r\n}\r\nfun b() = 1\r\n'
        self.assertEqual(self.fns(src), [("a", 2, 4), ("b", 1, 1)])

    def test_unbalanced_braces_do_not_crash(self):
        self.assertEqual(self.fns("fun a() {\n if (x) {\n"), [("a", 2, 2)])
        self.assertEqual(self.fns("class A {\n void b() { }\n", kotlin=False), [("b", 1, 1)])
        self.assertEqual(self.fns("}}}\nfun a() = 1\n"), [("a", 1, 1)])

    def test_expression_body_ends_at_next_declaration(self):
        src = "fun a() = listOf<Int>()\n    .size\nfun b(): Int = x!!\nval c = 1\n"
        self.assertEqual(self.fns(src), [("a", 1, 2), ("b", 1, 1)])

    def test_kotlin_string_template_with_nested_quotes(self):
        src = 'fun a() {\n    val s = "${m["}"]} {"\n    if (s) t\n}\n'
        self.assertEqual(self.fns(src), [("a", 2, 4)])

    def test_java_generics_wildcard_is_not_ternary(self):
        src = "class A {\n  void f(List<? extends B> x) {\n    Map<?, ?> m = x ? a : b;\n  }\n}\n"
        self.assertEqual(self.fns(src, kotlin=False), [("f", 2, 3)])


class OutputTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def run_main(self, *args):
        with redirect_stderr(io.StringIO()) as err:
            code = cm.main([SAMPLE] + list(args))
        return code, err.getvalue()

    def test_outputs(self):
        html, js, fcsv, filecsv = (os.path.join(self.tmp, n) for n in ("r.html", "r.json", "f.csv", "files.csv"))
        code, _ = self.run_main("-o", html, "--json", js, "--csv", fcsv, "--csv-files", filecsv)
        self.assertEqual(code, 0)

        with open(html, encoding="utf-8") as f:
            page = f.read()
        self.assertNotIn(cm.DATA_MARKER, page)
        for bad in ("<script src", "<link ", "@import", "url(http", "fetch(", "XMLHttpRequest", "WebSocket"):
            self.assertNotIn(bad, page)
        self.assertEqual(page.count("</script>"), 1)

        with open(js, encoding="utf-8") as f:
            out = json.load(f)
        self.assertEqual(out["meta"]["tool"], cm.TOOL_NAME)
        self.assertEqual([m["name"] for m in out["modules"]], [":app", ":lib"])
        self.assertEqual(len(out["functions"]), len(scan()["functions"]))

        with open(fcsv, encoding="utf-8-sig") as f:
            rows = list(csv.DictReader(f))
        deep = next(r for r in rows if r["function"] == "deep")
        self.assertEqual(deep["over"], "ネストの深さ 引数の数")
        login = next(r for r in rows if r["function"] == "LoginForm")
        self.assertEqual((login["composable"], login["over"]), ("1", ""))
        with open(filecsv, encoding="utf-8-sig") as f:
            rows = list(csv.DictReader(f))
        self.assertTrue(any(r["file"].endswith("Counts.kt") and r["code"] == "5" for r in rows))

    def test_compare(self):
        js = os.path.join(self.tmp, "prev.json")
        self.run_main("-o", os.path.join(self.tmp, "a.html"), "--json", js)
        with open(js, encoding="utf-8") as f:
            prev = json.load(f)
        prev["totals"]["javaCodeLines"] += 7
        prev["totals"]["overNesting"] = 0
        with open(js, "w", encoding="utf-8") as f:
            json.dump(prev, f)
        code, err = self.run_main("-o", os.path.join(self.tmp, "b.html"), "--compare", js)
        self.assertEqual(code, 0)
        self.assertRegex(err, r"うち Java +\d+ \(-7\)")
        self.assertRegex(err, r"ネストの深さ > 4 \(Compose 6\) +2 \(\+2\)")

    def test_compare_with_json_without_compose_limits(self):
        # Compose 用の閾値がない（古い版の）JSON と比べても、閾値が異なるとは扱わない
        js = os.path.join(self.tmp, "old.json")
        self.run_main("-o", os.path.join(self.tmp, "a.html"), "--json", js)
        with open(js, encoding="utf-8") as f:
            prev = json.load(f)
        for k in ("composeNesting", "composeParams"):
            del prev["limits"][k]
        with open(js, "w", encoding="utf-8") as f:
            json.dump(prev, f)
        _, err = self.run_main("-o", os.path.join(self.tmp, "b.html"), "--compare", js)
        self.assertNotIn("閾値が異なる", err)
        _, err = self.run_main("-o", os.path.join(self.tmp, "c.html"), "--compare", js, "--max-nesting", "3")
        self.assertIn("閾値が異なる", err)

    def test_compare_rejects_other_json(self):
        bad = os.path.join(self.tmp, "bad.json")
        with open(bad, "w", encoding="utf-8") as f:
            json.dump({"meta": {"tool": "android-deprecation-scan"}}, f)
        with self.assertRaises(SystemExit):
            self.run_main("--compare", bad, "-o", os.path.join(self.tmp, "x.html"))



class VariantTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = scan(VARIANT_SAMPLE)
        cls.prod = scan(VARIANT_SAMPLE, include_tests=False)
        with open(VARIANT_EXPECTED, encoding="utf-8") as f:
            cls.expected = json.load(f)

    def test_expected(self):
        self.assertEqual(variant_summary(self.data), self.expected["withTests"])
        self.assertEqual(variant_summary(self.prod), self.expected["excludeTests"])

    def test_latest_is_not_a_test_source_set(self):
        # "latest" は名前に test を含むが本番のフレーバー（以前は --exclude-tests で消えていた）
        paths = [f["path"] for f in self.prod["files"]]
        self.assertIn("app/src/latest/java/com/example/v/LatestFeature.kt", paths)
        self.assertFalse(any("/src/test" in p or "/src/androidTest" in p for p in paths))

    def test_outside_is_not_counted(self):
        # src/old・src/devRelease・lib/src/amazon は合計に含めず、別に数える
        t = self.prod["totals"]
        outside = [f for f in self.prod["files"] if f["outside"]]
        self.assertEqual(sorted(f["path"].split("/src/")[1].split("/")[0] for f in outside),
                         ["amazon", "devRelease", "old", "old"])
        self.assertEqual(t["outsideCodeLines"], sum(f["code"] for f in outside))
        self.assertEqual(t["codeLines"], sum(f["code"] for f in self.prod["files"] if not f["outside"]))

    def test_selected_variant_matches_html_selection(self):
        # HTML でバリアントを選んだときのファイル（in で絞る）と、--variant の結果を比べる
        names = self.data["meta"]["variants"]
        for name in ("freeDevDebug", "paidProdRelease", "freeLatestStaging"):
            v = names.index(name)
            d = scan(VARIANT_SAMPLE, variant=name)
            has = [f for f in self.data["files"] if f["in"] is None or v in f["in"]]
            self.assertEqual(sorted(f["path"] for f in has), sorted(f["path"] for f in d["files"]))
            prod = [f for f in has if not f["test"]]
            self.assertEqual(d["totals"]["codeLines"], sum(f["code"] for f in prod))
            self.assertEqual(d["totals"]["files"], len(prod))
            vt = self.data["variantTotals"][v]
            self.assertEqual((vt["files"], vt["codeLines"]), (d["totals"]["files"], d["totals"]["codeLines"]))
            self.assertEqual(d["totals"]["outsideFiles"], 0)
            self.assertEqual(d["meta"]["variants"], [name])

    def test_unknown_variant_is_rejected(self):
        with self.assertRaises(cm.av.VariantError):
            scan(VARIANT_SAMPLE, variant="freeDebug")
        with tempfile.TemporaryDirectory() as d, redirect_stderr(io.StringIO()):
            self.assertEqual(cm.main([VARIANT_SAMPLE, "--variant", "freeDebug", "-q", "-o", os.path.join(d, "o.html")]), 2)

    def test_list_variants(self):
        out = io.StringIO()
        with redirect_stdout(out):
            self.assertEqual(cm.main([VARIANT_SAMPLE, "--list-variants"]), 0)
        self.assertIn("アプリ :app: freeDevDebug", out.getvalue())

    def test_outputs_and_compare_notes(self):
        with tempfile.TemporaryDirectory() as d:
            js, fcsv = os.path.join(d, "a.json"), os.path.join(d, "f.csv")
            with redirect_stderr(io.StringIO()):
                self.assertEqual(cm.main([VARIANT_SAMPLE, "-o", os.path.join(d, "a.html"), "--json", js,
                                          "--csv-files", fcsv]), 0)
            with open(js, encoding="utf-8") as f:
                out = json.load(f)
            row = next(r for r in out["files"] if r["file"].endswith("free/java/com/example/v/Ads.kt"))
            self.assertEqual((row["variants"], len(row["in"])), ("free のみ", 9))
            self.assertEqual(len(out["variantTotals"]), 18)
            with open(fcsv, encoding="utf-8-sig") as f:
                rows = list(csv.DictReader(f))
            self.assertEqual(next(r for r in rows if r["file"].endswith("old/java/com/example/v/OldThing.kt"))["variants"],
                             "ビルド外")
            self.assertNotIn("in", rows[0])
            # バリアントを考慮していない（古い版の）JSON と比べると、数え方の違いを知らせる
            del out["meta"]["variants"]
            with open(js, "w", encoding="utf-8") as f:
                json.dump(out, f)
            with redirect_stderr(io.StringIO()) as err:
                cm.main([VARIANT_SAMPLE, "-o", os.path.join(d, "b.html"), "--compare", js])
            self.assertIn("ビルド外のファイル（4 ファイル）も合計に含めていた", err.getvalue())
            with open(os.path.join(d, "a.html"), encoding="utf-8") as f:
                self.assertIn('"variants":["freeDevDebug"', f.read())

    def test_without_gradle(self):
        # Gradle のファイルがなくても、すべてのファイルを数える（従来と同じモジュール名）
        with tempfile.TemporaryDirectory() as d:
            os.makedirs(os.path.join(d, "src", "com", "x"))
            with open(os.path.join(d, "src", "com", "x", "A.kt"), "w", encoding="utf-8") as f:
                f.write("package com.x\nclass A { fun a() = 1 }\n")
            data = scan(d)
            self.assertEqual(data["modules"], ["(no-gradle)"])
            self.assertEqual([(f["in"], f["outside"]) for f in data["files"]], [(None, False)])
            self.assertEqual(data["totals"]["files"], 1)

    def test_many_variants_are_fast(self):
        tmp = tempfile.mkdtemp()
        try:
            root = os.path.join(tmp, "p")
            shutil.copytree(VARIANT_SAMPLE, root)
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
                    f.write("class G%d { fun a() = %d }\n" % (i, i))
            t = time.time()
            data = scan(root)
            self.assertEqual(len(data["variantTotals"]), 2 * 33 * 3)
            self.assertLess(time.time() - t, 20)
            e0 = next(v for v in data["variantTotals"] if v["name"] == "freeE0Debug")
            dev = next(v for v in data["variantTotals"] if v["name"] == "freeDevDebug")
            self.assertEqual(e0["files"] - dev["files"], 10)
        finally:
            shutil.rmtree(tmp)


if __name__ == "__main__":
    unittest.main()
