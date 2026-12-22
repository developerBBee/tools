#!/usr/bin/env python3
"""
android-var-to-val のテスト（標準ライブラリの unittest のみ）。

    python3 -m unittest -v test_var_to_val.py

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
from contextlib import redirect_stderr, redirect_stdout

import var_to_val as vv

HERE = os.path.dirname(os.path.abspath(__file__))
SAMPLE = os.path.join(HERE, "testdata", "sample")
VARIANT_SAMPLE = os.path.join(HERE, os.pardir, "android-common", "testdata", "variant-sample")
OVERLAY = os.path.join(HERE, "testdata", "variant-overlay")
VARIANT_EXPECTED = os.path.join(HERE, "testdata", "variant-expected.json")
EXPECT_RE = re.compile(r"expect(-test)?:\s*(val|public|review)\b")


def scan(root=SAMPLE, include_tests=True, excludes=(), variant=None):
    with redirect_stderr(io.StringIO()):
        return vv.run_scan(root, include_tests, list(excludes), verbose=False, variant=variant)


def actual(data):
    files = data["files"]
    return {(files[f["f"]]["p"], f["line"], f["status"]) for f in data["findings"]}


def expected(include_tests=True):
    exp = set()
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
                        exp.add((rel, no, m.group(2)))
    return exp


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
        self.assertFalse(act ^ exp, diff_message(act, exp))

    def test_column_and_setter_for_refactor(self):
        # android-refactor が書き換える位置: column は var の位置、setter は本体のない setter の範囲
        rows = list(vv.readable_findings(self.data))
        setters = {}
        for r in rows:
            with open(os.path.join(SAMPLE, r["file"]), encoding="utf-8") as f:
                lines = f.read().split("\n")
            self.assertEqual(lines[r["line"] - 1][r["column"] - 1:r["column"] + 2], "var", r)
            if r["setter"]:
                l1, c1, l2, c2 = r["setter"]
                self.assertEqual(l1, l2)
                setters[r["name"]] = lines[l1 - 1][c1 - 1:c2 - 1]
        self.assertEqual(setters, {"withPrivateSet": "private set"})

    def test_tests_are_excluded_by_default(self):
        data = scan(include_tests=False)
        act, exp = actual(data), expected(include_tests=False)
        self.assertFalse(act ^ exp, diff_message(act, exp))
        self.assertFalse(any("/src/test/" in f["p"] for f in data["files"]))
        # テストからの代入（Singleton.counter・Builder.body）は、テストを対象にしなくても再代入として数える
        names = {f["name"] for f in data["findings"]}
        self.assertNotIn("counter", names)
        self.assertNotIn("body", names)

    def test_reasons(self):
        by = {(self.data["files"][f["f"]]["p"].rsplit("/", 1)[-1], f["name"]): f for f in self.data["findings"]}
        self.assertEqual(by[("Properties.kt", "injected")]["reasons"], ["アノテーション: @Inject"])
        self.assertEqual(by[("Properties.kt", "volatileField")]["reasons"], ["アノテーション: @Volatile"])
        self.assertEqual(by[("Properties.kt", "suppressed")]["status"], "val")   # @Suppress は妨げない
        self.assertIn("Realm", by[("Models.kt", "name")]["reasons"][0])
        self.assertIn("@Entity", by[("Models.kt", "nickname")]["reasons"][0])
        self.assertIn("::referenced", by[("Properties.kt", "referenced")]["reasons"][0])
        self.assertIn("init", by[("Properties.kt", "initOnly")]["reasons"][0])
        self.assertTrue(by[("Locals.kt", "once")]["deferred"])
        self.assertIn("宣言と代入を分けている", by[("Locals.kt", "once")]["reasons"][0])
        self.assertIn("分岐ごと", by[("Locals.kt", "branch")]["reasons"][0])
        self.assertEqual(by[("Properties.kt", "withPrivateSet")]["vis"], "private")
        self.assertEqual(by[("Locals.kt", "unused")]["vis"], "")
        self.assertEqual(by[("Locals.kt", "unused")]["container"], "Locals.basic")
        self.assertEqual(by[("Properties.kt", "ctorPublic")]["kind"], "ctor")
        self.assertEqual(by[("Properties.kt", "ctorPublic")]["container"], "Properties")
        self.assertEqual(by[("Properties.kt", "companionNever")]["container"], "Properties.Companion")
        self.assertEqual(by[("Properties.kt", "topPublic")]["kind"], "top")
        self.assertEqual(by[("Locals.kt", "a, b")]["kind"], "local")

    def test_skipped_and_suppressed(self):
        meta = self.data["meta"]
        self.assertEqual(meta["suppressed"], 2)
        for reason in ("lateinit", "委譲（by）", "独自の get / set", "override", "interface のプロパティ",
                       "拡張プロパティ", "再代入あり"):
            self.assertIn(reason, meta["skipped"])

    def test_external_assignments(self):
        names = {f["name"] for f in self.data["findings"]}
        # Java の setJavaSet( / setEnabled(（isEnabled）、レイアウトの @={props.twoWay}
        for n in ("javaSet", "isEnabled", "twoWay"):
            self.assertNotIn(n, names)
        # コメント・文字列の中の setter 呼び出しと @={} は数えない
        self.assertIn("publicNever", names)
        self.assertIn("topPublic", names)


class ReflectionTest(unittest.TestCase):
    """android-common の reflection-sample の、行末の印（val:）と比べる。"""
    ROOT = os.path.join(HERE, os.pardir, "android-common", "testdata", "reflection-sample")

    def statuses(self, ignore=()):
        with redirect_stderr(io.StringIO()):
            data = vv.run_scan(self.ROOT, verbose=False, ignore_reflection=ignore)
        return data, {(data["files"][f["f"]]["p"], f["line"], f["status"]) for f in data["findings"]}

    def test_expected(self):
        exp = set()
        for dirpath, _dirs, names in os.walk(os.path.join(self.ROOT, "app", "src", "main")):
            for name in names:
                if not name.endswith(".kt"):
                    continue
                path = os.path.join(dirpath, name)
                rel = os.path.relpath(path, self.ROOT).replace(os.sep, "/")
                with open(path, encoding="utf-8") as f:
                    for no, line in enumerate(f, 1):
                        m = re.search(r"//.*\bval: (\w+)", line)
                        if m:
                            exp.add((rel, no, m.group(1)))
        act = self.statuses()[1]
        self.assertGreater(len(exp), 30)
        self.assertFalse(act ^ exp, diff_message(act, exp))

    def test_ignore_all(self):
        data, act = self.statuses(["all"])
        self.assertEqual(data["meta"]["ignoreReflection"], ["class", "keep", "model", "string"])
        # アノテーションによる「要確認」だけが残る
        for f in data["findings"]:
            if f["status"] == "review":
                self.assertRegex(" ".join(f["reasons"]), "アノテーション|data class|フレームワーク")
        self.assertGreater(len(self.statuses()[1] - act), 10)


class CleanTest(unittest.TestCase):
    def test_positions_are_preserved(self):
        src = 'val a = "x // y ${n++} $m" /* c\n /* d */ */ + \'"\' // e\nfoo()\n"""raw ${b} """'
        out = vv.clean_source(src)
        self.assertEqual(len(out), len(src))
        self.assertEqual(out.count("\n"), src.count("\n"))
        self.assertIn("(n++)", out)
        self.assertNotIn("x //", out)
        self.assertNotIn("$m", out)
        self.assertIn("(b)", out)
        self.assertTrue(out.split("\n")[2] == "foo()")

    def test_named_args_and_defaults_are_not_assignments(self):
        kf = vv.KotlinFile(vv.clean_source(
            "fun f(x: Int = 1) {\n  g(x = 2, y = 3)\n  @Ann(z = 1) val q = 0\n  val w: Int = 0\n  k = 4\n}\n"))
        self.assertEqual([(s.name, s.op) for s in kf.sites], [("k", "=")])

    def test_increment_forms(self):
        kf = vv.KotlinFile(vv.clean_source(
            "fun f() {\n  a++\n  --b\n  this.c++\n  ++d.e\n  arr[0]++\n  foo()\n  x = y--\n}\n"))
        self.assertEqual(sorted((s.name, s.qual) for s in kf.sites),
                         [("a", "none"), ("b", "none"), ("c", "this"), ("e", "other"), ("x", "none"), ("y", "none")])

    def test_increment_operands(self):
        kf = vv.KotlinFile(vv.clean_source(
            "fun f() {\n  if (c) ++a\n  while (c) --b\n  ++this@Outer.d\n  e!!++\n  ++l[0].g\n  ++h().i\n"
            "  1 and ++j\n  (k)++\n  ++(m)\n  n++ + 1\n  ++o[0]\n  p()++\n}\n"))
        self.assertEqual([(s.name, s.qual) for s in kf.sites],
                         [("a", "none"), ("b", "none"), ("d", "other"), ("e", "none"), ("g", "other"),
                          ("i", "other"), ("j", "none"), ("k", "none"), ("m", "none"), ("n", "none")])

    def test_labels_and_line_breaks(self):
        kf = vv.KotlinFile(vv.clean_source(
            "fun f() {\n  loop@ a = 1\n  b\n    = 2\n  this@Outer.c = 3\n  super.d = 4\n  this.e = 5\n}\n"))
        self.assertEqual([(s.name, s.qual) for s in kf.sites],
                         [("a", "none"), ("b", "none"), ("c", "other"), ("d", "other"), ("e", "this")])

    def test_class_body_after_default_lambda(self):
        kf = vv.KotlinFile(vv.clean_source(
            "class A(val cb: () -> Unit = {}, var x: Int = 0) : B({ 1 }) {\n  var y = 0\n}\n"))
        self.assertEqual([(d.names, d.kind) for d in kf.decls], [(["x"], "ctor"), (["y"], "member")])


class OutputTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def run_main(self, *args):
        err = io.StringIO()
        with redirect_stderr(err):
            code = vv.main(list(args))
        return code, err.getvalue()

    def test_outputs_and_compare(self):
        html = os.path.join(self.tmp, "r.html")
        js = os.path.join(self.tmp, "r.json")
        cs = os.path.join(self.tmp, "r.csv")
        code, err = self.run_main(SAMPLE, "-o", html, "--json", js, "--csv", cs)
        self.assertEqual(code, 0)
        self.assertIn("判定別: val にできる", err)
        with open(html, encoding="utf-8") as f:
            page = f.read()
        self.assertNotIn(vv.DATA_MARKER, page)
        for bad in ("<script src", "<link ", "@import", "url(http", "fetch(", "XMLHttpRequest", "WebSocket"):
            self.assertNotIn(bad, page)
        self.assertEqual(page.count("</script>"), 1)
        with open(js, encoding="utf-8") as f:
            out = json.load(f)
        self.assertEqual(out["meta"]["tool"], vv.TOOL_NAME)
        self.assertEqual(len(out["findings"]), sum(out["meta"]["counts"].values()))
        with open(cs, encoding="utf-8-sig") as f:
            rows = list(csv.DictReader(f))
        self.assertEqual(list(rows[0].keys()), vv.CSV_COLUMNS)
        self.assertEqual(len(rows), len(out["findings"]))
        self.assertIn(rows[0]["status"], vv.STATUS_LABELS.values())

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

    def test_cross_variant_assignments(self):
        found = {(self.data["files"][f["f"]]["p"], f["name"]) for f in self.data["findings"]}
        # free のコードだけが代入する main のプロパティは、free で再代入があるので出さない
        self.assertNotIn(("app/src/main/java/com/example/v/SharedState.kt", "level"), found)
        # free と paid の同じ名前のクラス: free の代入は、同時に存在しない paid の value には関係しない
        self.assertNotIn(("app/src/free/java/com/example/v/Meter.kt", "value"), found)
        self.assertIn(("app/src/paid/java/com/example/v/Meter.kt", "value"), found)
        # ビルド外（src/old）からの代入は、ビルドに入るか分からないので安全側に数える
        self.assertNotIn(("app/src/main/java/com/example/v/SharedState.kt", "mode"), found)
        # テストからの代入
        self.assertNotIn(("app/src/main/java/com/example/v/SharedState.kt", "debugName"), found)

    def test_latest_and_custom_dir(self):
        files = {f["p"]: f for f in self.prod["files"]}
        self.assertEqual(files["app/src/latest/java/com/example/v/LatestFlags.kt"]["s"], "latest")
        self.assertEqual(files["app/flavors/paid/java/com/example/v/PaidOptions.kt"]["s"], "paid")
        self.assertFalse(any("/src/test" in p or "/src/androidTest" in p for p in files))

    def test_outside_is_not_counted(self):
        outside = [f for f in self.data["findings"] if self.data["files"][f["f"]]["v"] == []]
        self.assertEqual([f["name"] for f in outside], ["n"])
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
        with self.assertRaises(vv.av.VariantError):
            scan(self.root, variant="freeDebug")   # ライブラリのバリアント名
        err = io.StringIO()
        with redirect_stderr(err):
            code = vv.main([self.root, "--variant", "freeDebug", "-q", "-o", os.path.join(self.tmp, "o.html")])
        self.assertEqual(code, 2)
        self.assertTrue(err.getvalue().startswith("エラー: "))

    def test_list_variants(self):
        out = io.StringIO()
        with redirect_stdout(out):
            self.assertEqual(vv.main([self.root, "--list-variants"]), 0)
        self.assertIn("アプリ :app: freeDevDebug", out.getvalue())

    def test_outputs(self):
        js, cs = os.path.join(self.tmp, "a.json"), os.path.join(self.tmp, "a.csv")
        with redirect_stderr(io.StringIO()):
            self.assertEqual(vv.main([self.root, "-o", os.path.join(self.tmp, "a.html"), "--json", js, "--csv", cs]), 0)
        with open(js, encoding="utf-8") as f:
            out = json.load(f)
        row = next(r for r in out["findings"] if r["file"].endswith("paid/java/com/example/v/Meter.kt"))
        self.assertEqual((row["variants"], len(row["in"])), ("paid のみ", 9))
        row = next(r for r in out["findings"] if r["file"].endswith("SharedState.kt"))
        self.assertEqual((row["variants"], row["in"]), ("", None))
        with open(cs, encoding="utf-8-sig") as f:
            rows = list(csv.DictReader(f))
        self.assertEqual(next(r for r in rows if "/old/" in r["file"])["variants"], "ビルド外")

    def test_without_gradle(self):
        with tempfile.TemporaryDirectory() as d:
            os.makedirs(os.path.join(d, "src", "old", "java"))
            with open(os.path.join(d, "src", "old", "java", "A.kt"), "w", encoding="utf-8") as f:
                f.write("class A {\n    private var x = 1\n    var y = 2\n    fun f() { y = 3 }\n}\n")
            data = scan(d)
            self.assertEqual(data["modules"], ["(no-gradle)"])
            self.assertEqual([(f["v"], f["vl"]) for f in data["files"]], [(None, "")])
            self.assertEqual([(f["name"], f["status"]) for f in data["findings"]], [("x", "val")])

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
                    f.write("class G%d {\n    var count = 0\n    private var seen = 0\n"
                            "    fun f(s: SharedState) {\n        var n = 0\n        n++\n        count++\n    }\n}\n" % i)
            t = time.time()
            data = scan(root)
            self.assertLess(time.time() - t, 20)
            self.assertEqual(len(data["meta"]["variants"]), 2 * 33 * 3)
            seen = [f for f in data["findings"] if f["name"] == "seen"]
            self.assertEqual(len(seen), 300)
            f = next(f for f in seen if data["files"][f["f"]]["p"].endswith("/e0/java/G0.kt"))
            self.assertEqual(data["files"][f["f"]]["vl"], "e0 のみ")
            gen = [f for f in data["findings"] if "/src/e" in data["files"][f["f"]]["p"]]
            self.assertEqual({f["name"] for f in gen}, {"seen"})
        finally:
            shutil.rmtree(tmp)


if __name__ == "__main__":
    unittest.main()
