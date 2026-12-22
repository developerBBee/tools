#!/usr/bin/env python3
"""
android-visibility のテスト（標準ライブラリの unittest のみ）。

    python3 -m unittest -v test_visibility.py

testdata/sample の各行に付けた印と、実際の検出結果が一致することを確かめる。
- `expect: <判定>`          … 常に期待する判定
- `expect-internal: <判定>` … --suggest-internal のときだけ期待する判定
- `expect-test: <判定>`     … --include-tests のときだけ期待する判定（テストの宣言）
ビルドバリアントは、android-common の variant-sample に testdata/variant-overlay を重ねたプロジェクトで確かめ、
期待結果を testdata/variant-expected.json に置く。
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

import visibility as vis

HERE = os.path.dirname(os.path.abspath(__file__))
SAMPLE = os.path.join(HERE, "testdata", "sample")
VARIANT_SAMPLE = os.path.join(HERE, os.pardir, "android-common", "testdata", "variant-sample")
OVERLAY = os.path.join(HERE, "testdata", "variant-overlay")
VARIANT_EXPECTED = os.path.join(HERE, "testdata", "variant-expected.json")
EXPECT_RE = re.compile(r"expect(-test|-internal)?:\s*(private|test|unused|internal|review)\b")


def scan(root=SAMPLE, include_tests=True, excludes=(), variant=None, suggest_internal=False):
    with redirect_stderr(io.StringIO()):
        return vis.run_scan(root, include_tests, list(excludes), verbose=False, variant=variant,
                            suggest_internal=suggest_internal)


def actual(data):
    files = data["files"]
    return {(files[f["f"]]["p"], f["line"], f["status"]) for f in data["findings"]}


def expected(include_tests=True, suggest_internal=False):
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
                    if not m:
                        continue
                    if m.group(1) == "-test" and not include_tests:
                        continue
                    if m.group(1) == "-internal" and not suggest_internal:
                        continue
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


def by_name(data):
    return {(data["files"][f["f"]]["p"].rsplit("/", 1)[-1], f["name"]): f for f in data["findings"]}


class SampleTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = scan()

    def test_findings_match_expectations(self):
        act, exp = actual(self.data), expected()
        self.assertFalse(act ^ exp, diff_message(act, exp))

    def test_column_points_to_name(self):
        # android-refactor が書き換える位置: column は宣言の名前の位置
        rows = list(vis.readable_findings(self.data))
        self.assertTrue(rows)
        for r in rows:
            with open(os.path.join(SAMPLE, r["file"]), encoding="utf-8") as f:
                line = f.read().split("\n")[r["line"] - 1]
            self.assertTrue(line[r["column"] - 1:].lstrip("`").startswith(r["name"]), r)

    def test_tests_are_excluded_by_default(self):
        data = scan(include_tests=False)
        act, exp = actual(data), expected(include_tests=False)
        self.assertFalse(act ^ exp, diff_message(act, exp))
        self.assertFalse(any("/src/test/" in f["p"] for f in data["files"]))
        # テストからの参照は、テストを対象にしなくても数える
        self.assertEqual(by_name(data)[("Members.kt", "usedByTestOnly")]["status"], "test")

    def test_suggest_internal(self):
        data = scan(suggest_internal=True)
        act, exp = actual(data), expected(suggest_internal=True)
        self.assertFalse(act ^ exp, diff_message(act, exp))
        self.assertTrue(data["meta"]["suggestInternal"])
        self.assertTrue(data["meta"]["multiModule"])
        # core の format は app から使われるので、internal にしない
        self.assertNotIn(("core/src/main/java/com/example/core/Format.kt", 3, "internal"), act)
        # 指定しないときは件数だけ数える
        self.assertEqual(self.data["meta"]["skipped"][vis.SKIP_INTERNAL], data["meta"]["counts"]["internal"]
                         + sum(1 for f in data["findings"] if f["status"] == "review" and f["suggest"] == "internal"))

    def test_reasons_and_fields(self):
        by = by_name(self.data)
        self.assertEqual(by[("Members.kt", "injected")]["reasons"], ["アノテーション: @Inject"])
        self.assertIn("inline", by[("Members.kt", "inlineHelper")]["reasons"][0])
        self.assertIn("publicApi2", by[("Members.kt", "Exposed")]["reasons"][0])
        self.assertIn("exposing", by[("Utils.kt", "ExposedLocal")]["reasons"][0])
        self.assertIn("Fragment", by[("MainActivity.kt", "HelperFragment")]["reasons"][0])
        self.assertIn("data class", by[("Models.kt", "width")]["reasons"][0])
        self.assertIn("@Serializable", by[("Models.kt", "id")]["reasons"][0])
        f = by[("Members.kt", "protectedInside")]
        self.assertEqual((f["vis"], f["suggest"], f["kind"], f["container"]), ("protected", "private", "prop", "Members"))
        f = by[("Members.kt", "internalInside")]
        self.assertEqual((f["vis"], f["suggest"]), ("internal", "private"))
        f = by[("Members.kt", "TAG")]
        self.assertEqual((f["kind"], f["container"], f["nin"]), ("const", "Members.Companion", 2))
        self.assertEqual(by[("Members.kt", "Nested")]["kind"], "nested")
        self.assertEqual(by[("Utils.kt", "FileLocal")]["kind"], "class")
        self.assertEqual(by[("Utils.kt", "Handler")]["kind"], "typealias")
        self.assertEqual(by[("Utils.kt", "topUsedInFile")]["container"], "")
        f = by[("Members.kt", "usedByTestOnly")]
        self.assertEqual((f["ntest"], f["nout"]), (1, 0))
        self.assertEqual(f["where"], ["app/src/test/java/com/example/vis/MembersTest.kt:8"])

    def test_skipped_and_suppressed(self):
        meta = self.data["meta"]
        self.assertEqual(meta["suppressed"], 1)
        for reason in ("すでに private", "override", "operator（記号で呼ばれるため参照を探せない）", "main 関数",
                       "@VisibleForTesting（テストのために公開）", "テストランナーが使う（@Test など）",
                       "クラス・ファイルの外から参照あり", vis.SKIP_INTERNAL):
            self.assertIn(reason, meta["skipped"])

    def test_references_from_java_and_xml(self):
        names = {f["name"] for f in self.data["findings"]}
        # Java（calledFromJava・getTopProp）、レイアウト（onClick・@{vm.boundInLayout}・独自のビュー・
        # app:badgeText）、AndroidManifest.xml（.MainActivity）から参照されるものは private にしない
        for n in ("calledFromJava", "topProp", "onSaveClicked", "boundInLayout", "CustomBadge", "badgeText",
                  "MainActivity"):
            self.assertNotIn(n, names)
        # コメントの中の参照（Java の m.neverUsed()、Manifest の .CommentedActivity）は数えない
        self.assertIn("neverUsed", names)


class ReflectionTest(unittest.TestCase):
    """android-common の reflection-sample の、行末の印（vis:）と比べる。"""
    ROOT = os.path.join(HERE, os.pardir, "android-common", "testdata", "reflection-sample")

    def statuses(self, ignore=()):
        with redirect_stderr(io.StringIO()):
            data = vis.run_scan(self.ROOT, verbose=False, ignore_reflection=ignore)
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
                        m = re.search(r"//.*\bvis: (\w+)", line)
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
                self.assertRegex(" ".join(f["reasons"]), "アノテーション|data class|フレームワーク|より広い宣言")
        self.assertGreater(len(self.statuses()[1] - act), 10)


class ParseTest(unittest.TestCase):
    def test_class_body_after_default_lambda(self):
        kf = vis.KotlinFile(vis.clean_source(
            "class A(val cb: () -> Unit = {}, var x: Int = 0) : B({ 1 }) {\n  var y = 0\n  fun f() = 1\n}\n"))
        self.assertEqual([(d.name, d.kind) for d in kf.decls],
                         [("A", "class"), ("cb", "prop"), ("x", "prop"), ("y", "prop"), ("f", "fun")])

    def test_non_ascii_names(self):
        kf = vis.KotlinFile(vis.clean_source("class 画面 {\n  val 件数 = 0\n}\n"))
        self.assertEqual([d.name for d in kf.decls], ["画面", "件数"])
        self.assertIn("件数", vis.collect_occurrences(
            vis.KotlinFile(vis.clean_source("val a = x.件数\n")), {"件数"}))

    def test_string_templates_are_references(self):
        out = vis.clean_source('val a = "x $name ${b + 1} \\$c" // $d')
        self.assertIn("name", out)
        self.assertIn("(b + 1)", out)
        self.assertNotIn("$c", out)
        self.assertNotIn("c", out.split("1)")[1])
        self.assertNotIn("d", out.split("1)")[1])

    def test_occurrences_skip_declarations_and_named_args(self):
        kf = vis.KotlinFile(vis.clean_source(
            "class A(val x: Int, y: Int) {\n  fun f(z: Int) = g(x = 1, y = x + z)\n  val w: Int = y\n}\n"))
        kf.finish()
        occ = vis.collect_occurrences(kf, {"x", "y", "z", "w", "A", "f"})
        self.assertEqual(sorted((n, len(v)) for n, v in occ.items()), [("x", 1), ("y", 1), ("z", 1)])

    def test_declarations(self):
        kf = vis.KotlinFile(vis.clean_source(
            "package p\n@Ann class A(val x: Int) : B(), C {\n  companion object { const val K = 1 }\n"
            "  inner class In\n  fun Foo.ext() = 1\n  val v get() = 1\n}\ntypealias T = A\nfun top() {\n"
            "  val local = 1\n  fun localFun() = 0\n}\nval obj = object : B() { val hidden = 1 }\n"))
        kf.finish()
        got = [(d.name, d.kind, d.top, d.local) for d in kf.decls]
        self.assertEqual(got, [("A", "class", True, False), ("x", "prop", False, False),
                               ("K", "const", False, False), ("In", "nested", False, False),
                               ("ext", "fun", False, False), ("v", "prop", False, False),
                               ("T", "typealias", True, False), ("top", "fun", True, False),
                               ("obj", "prop", True, False), ("hidden", "prop", False, True)])
        a = kf.decls[0]
        self.assertEqual(a.annotations, ["Ann"])
        self.assertEqual(a.info.supers, ["B", "C"])
        self.assertEqual(kf.pkg, "p")
        # コンパニオンの private のメンバーは、外側のクラスから見える
        k = kf.decls[2]
        self.assertEqual(k.scope, kf.class_range(a.info))

    def test_xml_names(self):
        names = vis.xml_names('<a xmlns:app="x"><com.ex.MyView android:id="@+id/title" app:foo="@{vm.bar}" '
                              'android:onClick="save" android:text="@string/t" tools:context=".Main"/>'
                              '<!-- <b android:name=".Hidden"/> --></a>')
        self.assertTrue({"MyView", "foo", "vm", "bar", "save", "Main"} <= names)
        self.assertFalse({"title", "t", "Hidden", "id", "string"} & names)


class OutputTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def run_main(self, *args):
        err = io.StringIO()
        with redirect_stderr(err):
            code = vis.main(list(args))
        return code, err.getvalue()

    def test_outputs_and_compare(self):
        html = os.path.join(self.tmp, "r.html")
        js = os.path.join(self.tmp, "r.json")
        cs = os.path.join(self.tmp, "r.csv")
        code, err = self.run_main(SAMPLE, "-o", html, "--json", js, "--csv", cs)
        self.assertEqual(code, 0)
        self.assertIn("判定別: private にできる", err)
        self.assertNotIn("internal にできる", err.split("種類別")[0])
        self.assertIn("--suggest-internal で internal の提案を表示", err)
        with open(html, encoding="utf-8") as f:
            page = f.read()
        self.assertNotIn(vis.DATA_MARKER, page)
        for bad in ("<script src", "<link ", "@import", "url(http", "fetch(", "XMLHttpRequest", "WebSocket"):
            self.assertNotIn(bad, page)
        self.assertEqual(page.count("</script>"), 1)
        with open(js, encoding="utf-8") as f:
            out = json.load(f)
        self.assertEqual(out["meta"]["tool"], vis.TOOL_NAME)
        self.assertEqual(len(out["findings"]), sum(out["meta"]["counts"].values()))
        with open(cs, encoding="utf-8-sig") as f:
            rows = list(csv.DictReader(f))
        self.assertEqual(list(rows[0].keys()), vis.CSV_COLUMNS)
        self.assertEqual(len(rows), len(out["findings"]))
        self.assertIn(rows[0]["status"], vis.STATUS_LABELS.values())
        # HTML の CSV の列も同じ
        self.assertIn('const head = ["%s"];' % '", "'.join(vis.CSV_COLUMNS), page)

        # 前回比較: Utils.kt を除外すると、その分が「解消」になる（Utils.kt の中だけで使う宣言の判定は変わらない）
        utils = sum(1 for r in out["findings"] if r["file"].endswith("/vis/Utils.kt"))
        code, err = self.run_main(SAMPLE, "-o", html, "--compare", js, "--exclude", "*/vis/Utils.kt")
        self.assertEqual(code, 0)
        self.assertIn("解消 %d 件" % utils, err)
        code, err = self.run_main(SAMPLE, "-o", html, "--compare", js, "--suggest-internal")
        self.assertIn("前回と internal の提案の有無が異なります", err)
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

    def test_single_module_does_not_suggest_internal(self):
        with tempfile.TemporaryDirectory() as d:
            os.makedirs(os.path.join(d, "src"))
            with open(os.path.join(d, "src", "A.kt"), "w", encoding="utf-8") as f:
                f.write("class A {\n    fun a() = 1\n    fun b() = a()\n}\n")
            with open(os.path.join(d, "src", "B.kt"), "w", encoding="utf-8") as f:
                f.write("fun use() = A().b()\n")
            data = scan(d, suggest_internal=True)
            self.assertFalse(data["meta"]["suggestInternal"])
            self.assertTrue(any("モジュールが 1 つ" in w for w in data["meta"]["warnings"]))
            self.assertEqual(sorted((f["name"], f["status"]) for f in data["findings"]),
                             [("a", "private"), ("use", "unused")])
            self.assertNotIn(vis.SKIP_INTERNAL, data["meta"]["skipped"])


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

    def test_cross_variant_references(self):
        found = {(self.data["files"][f["f"]]["p"], f["name"]): f["status"] for f in self.data["findings"]}
        shared = "app/src/main/java/com/example/v/VisShared.kt"
        # free のコードが使う main のメンバーは、free のバリアントで外から参照があるので出さない
        self.assertNotIn((shared, "usedByFree"), found)
        # どのバリアントにも入らない src/old からの参照は、安全側に数える
        self.assertNotIn((shared, "usedByOld"), found)
        self.assertEqual(found[(shared, "usedByTestFree")], "test")
        self.assertEqual(found[(shared, "inner")], "private")
        # free と paid の同じ名前のクラス: free のコードからの参照は、同時に存在しない paid の level には数えない
        self.assertNotIn(("app/src/free/java/com/example/v/VisMeter.kt", "level"), found)
        self.assertEqual(found[("app/src/paid/java/com/example/v/VisMeter.kt", "level")], "private")
        # testPaid は free のバリアントに入らないので、free のクラスの参照にならない
        self.assertEqual(found[("app/src/free/java/com/example/v/VisFreeOnly.kt", "fromPaidTest")], "unused")

    def test_latest_and_custom_dir(self):
        files = {f["p"]: f for f in self.prod["files"]}
        self.assertEqual(files["app/src/latest/java/com/example/v/LatestFeature.kt"]["s"], "latest")
        self.assertEqual(files["app/flavors/paid/java/com/example/v/PremiumHelper.kt"]["s"], "paid")
        self.assertFalse(any("/src/test" in p or "/src/androidTest" in p for p in files))

    def test_outside_is_not_counted(self):
        outside = [f for f in self.data["findings"] if self.data["files"][f["f"]]["v"] == []]
        self.assertTrue(outside)
        self.assertEqual(self.data["meta"]["outsideFindings"], len(outside))
        self.assertEqual(sum(self.data["meta"]["counts"].values()), len(self.data["findings"]) - len(outside))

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
        with self.assertRaises(vis.av.VariantError):
            scan(self.root, variant="freeDebug")   # ライブラリのバリアント名
        err = io.StringIO()
        with redirect_stderr(err):
            code = vis.main([self.root, "--variant", "freeDebug", "-q", "-o", os.path.join(self.tmp, "o.html")])
        self.assertEqual(code, 2)
        self.assertTrue(err.getvalue().startswith("エラー: "))

    def test_list_variants(self):
        out = io.StringIO()
        with redirect_stdout(out):
            self.assertEqual(vis.main([self.root, "--list-variants"]), 0)
        self.assertIn("アプリ :app: freeDevDebug", out.getvalue())

    def test_outputs(self):
        js, cs = os.path.join(self.tmp, "a.json"), os.path.join(self.tmp, "a.csv")
        with redirect_stderr(io.StringIO()):
            self.assertEqual(vis.main([self.root, "-o", os.path.join(self.tmp, "a.html"), "--json", js, "--csv", cs]), 0)
        with open(js, encoding="utf-8") as f:
            out = json.load(f)
        row = next(r for r in out["findings"] if r["file"].endswith("paid/java/com/example/v/VisMeter.kt")
                   and r["name"] == "level")
        self.assertEqual((row["variants"], len(row["in"])), ("paid のみ", 9))
        row = next(r for r in out["findings"] if r["file"].endswith("VisShared.kt"))
        self.assertEqual((row["variants"], row["in"]), ("", None))
        with open(cs, encoding="utf-8-sig") as f:
            rows = list(csv.DictReader(f))
        self.assertEqual(next(r for r in rows if "/old/" in r["file"])["variants"], "ビルド外")

    def test_without_gradle(self):
        with tempfile.TemporaryDirectory() as d:
            os.makedirs(os.path.join(d, "src", "old", "java"))
            with open(os.path.join(d, "src", "old", "java", "A.kt"), "w", encoding="utf-8") as f:
                f.write("class A {\n    val x = 1\n    fun f() = x\n}\nfun main() = A().f()\n")
            data = scan(d)
            self.assertEqual(data["modules"], ["(no-gradle)"])
            self.assertEqual([(f["v"], f["vl"]) for f in data["files"]], [(None, "")])
            self.assertEqual([(f["name"], f["status"]) for f in data["findings"]], [("A", "private"), ("x", "private")])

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
                    f.write("package com.example.v\n\nclass G%d {\n    val count = 0\n    fun seen() = count\n"
                            "    fun shared() = VisShared().total()\n}\n" % i)
            t = time.time()
            data = scan(root)
            self.assertLess(time.time() - t, 20)
            self.assertEqual(len(data["meta"]["variants"]), 2 * 33 * 3)
            count = [f for f in data["findings"] if f["name"] == "count"]
            self.assertEqual(len(count), 300)
            self.assertEqual({f["status"] for f in count}, {"private"})
            f = next(f for f in count if data["files"][f["f"]]["p"].endswith("/e0/java/G0.kt"))
            self.assertEqual(data["files"][f["f"]]["vl"], "e0 のみ")
        finally:
            shutil.rmtree(tmp)


if __name__ == "__main__":
    unittest.main()
