#!/usr/bin/env python3
"""
android-deprecation-scan のテスト（標準ライブラリの unittest のみ）。

    python3 -m unittest -v test_deprecation_scan.py

testdata/legacy-sample の各行に付けた `expect:` / `expect-next:` の印と、
実際の検出結果が一致することを確かめる。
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

import deprecation_scan as ds

HERE = os.path.dirname(os.path.abspath(__file__))
SAMPLE = os.path.join(HERE, "testdata", "legacy-sample")
VARIANT_SAMPLE = os.path.join(HERE, os.pardir, "android-common", "testdata", "variant-sample")
VARIANT_EXPECTED = os.path.join(HERE, "testdata", "variant-expected.json")
EXPECT_RE = re.compile(r"expect(-next)?:\s*([\w,-]+)")


def builtin_rules(**kw):
    return ds.load_rules([ds.RULES_PATH], kw.get("disabled", set()), kw.get("min_severity", "info"))


def scan(rules=None, include_tests=True, excludes=()):
    with redirect_stderr(io.StringIO()):
        return ds.run_scan(SAMPLE, rules or builtin_rules(), include_tests, list(excludes), verbose=False)


def actual_hits(data):
    return {(data["files"][fi]["p"], line, data["rules"][ri]["id"])
            for ri, fi, line, _c, _l, _code in data["findings"]}


def expected_hits(include_tests=True):
    files = ds.find_files(SAMPLE, include_tests, [], ds.av.SourceSetIndex(SAMPLE, ds.av.find_modules(SAMPLE)))
    exp = set()
    for path, rel, _kind, _ss in files:
        with open(path, encoding="utf-8") as f:
            for no, line in enumerate(f, 1):
                for m in EXPECT_RE.finditer(line):
                    target = no + 1 if m.group(1) else no
                    for rid in m.group(2).split(","):
                        exp.add((rel, target, rid))
    return exp


# どのファイルにも 1 件だけ当たるルール（空でないファイルの先頭の文字）。検査したすべてのファイルの所属を確かめるのに使う
ANY_FILE_RULE = {"id": "any-file", "severity": "info", "title": "ファイル", "targets": ["all"], "pattern": r"\A[\s\S]"}


def scan_variant(root=VARIANT_SAMPLE, include_tests=True, variant=None, any_file=True):
    rules = builtin_rules()
    if any_file:
        rules = rules + [ds.Rule(ANY_FILE_RULE, "test")]
    with redirect_stderr(io.StringIO()):
        return ds.run_scan(root, rules, include_tests, [], verbose=False, variant=variant)


def variant_summary(data):
    """ファイルごとの [ソースセット, バリアントの説明] と、any-file 以外の検出・件数。"""
    rid = [r["id"] for r in data["rules"]]
    files = data["files"]
    return {
        "files": {f["p"]: [f["s"], f["vl"]] for f in files},
        "findings": sorted("%s:%d %s" % (files[fi]["p"], line, rid[ri])
                           for ri, fi, line, _c, _l, _code in data["findings"] if rid[ri] != "any-file"),
        "counts": {r["id"]: [r["count"], r["outside"]] for r in data["rules"]
                   if (r["count"] or r["outside"]) and r["id"] != "any-file"},
        "scannedFiles": data["meta"]["scannedFiles"],
        "outsideFiles": data["meta"]["outsideFiles"],
    }


class RulesTest(unittest.TestCase):
    def test_builtin_rules_are_valid(self):
        rules = builtin_rules()
        self.assertGreater(len(rules), 50)
        ids = [r.id for r in rules]
        self.assertEqual(len(ids), len(set(ids)))
        for r in rules:
            self.assertTrue(r.message and r.replacement, r.id)

    def test_every_rule_is_covered_by_sample(self):
        covered = {rid for _, _, rid in expected_hits()}
        missing = [r.id for r in builtin_rules() if r.id not in covered]
        self.assertEqual(missing, [], "サンプルに検出例がないルール")

    def test_disable_and_min_severity(self):
        rules = builtin_rules(disabled={"kapt"}, min_severity="medium")
        self.assertNotIn("kapt", [r.id for r in rules])
        self.assertTrue(all(r.severity in ("high", "medium") for r in rules))
        with self.assertRaises(ValueError):
            builtin_rules(disabled={"no-such-rule"})

    def test_extra_rules_override_and_disable(self):
        tmp = tempfile.mkdtemp()
        try:
            path = os.path.join(tmp, "extra.json")
            with open(path, "w", encoding="utf-8") as f:
                json.dump({"rules": [
                    {"id": "async-task", "severity": "high", "title": "AsyncTask（社内では高）",
                     "targets": ["code"], "pattern": r"\bAsyncTask\b"},
                    {"id": "kapt", "disabled": True},
                    {"id": "legacy-util", "severity": "low", "title": "社内の旧ユーティリティ",
                     "targets": ["kotlin"], "pattern": r"\bLegacyUtil\b"},
                ]}, f)
            rules = {r.id: r for r in ds.load_rules([ds.RULES_PATH, path], set(), "info")}
            self.assertEqual(rules["async-task"].severity, "high")
            self.assertEqual(rules["async-task"].targets, ["kotlin", "java"])
            self.assertNotIn("kapt", rules)
            self.assertIn("legacy-util", rules)
        finally:
            shutil.rmtree(tmp)


class ScanTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = scan()

    def test_findings_match_expectations(self):
        actual, expected = actual_hits(self.data), expected_hits()
        unexpected = sorted(actual - expected)
        missed = sorted(expected - actual)
        msg = []
        if unexpected:
            msg.append("誤検出:\n" + "\n".join("  %s:%d %s" % h for h in unexpected))
        if missed:
            msg.append("検出漏れ:\n" + "\n".join("  %s:%d %s" % h for h in missed))
        self.assertFalse(msg, "\n".join(msg))

    def test_generated_dirs_are_skipped(self):
        self.assertFalse(any("/build/" in f["p"] for f in self.data["files"]))

    def test_ignore_comments(self):
        # MainActivity.kt の ignore 3 件 + activity_main.xml の ignore-next-line 1 件
        self.assertEqual(self.data["meta"]["suppressed"], 4)
        by_id = {r["id"]: r["suppressed"] for r in self.data["rules"]}
        self.assertEqual(by_id["async-task"], 3)
        self.assertEqual(by_id["xml-fragment-tag"], 1)

    def test_exclude_tests(self):
        data = scan(include_tests=False)
        self.assertEqual(actual_hits(data), expected_hits(include_tests=False))
        self.assertFalse(any("androidTest" in f["p"] for f in data["files"]))

    def test_exclude_glob(self):
        data = scan(excludes=["core/*"])
        self.assertFalse(any(f["p"].startswith("core/") for f in data["files"]))

    def test_modules_and_source_sets(self):
        files = {f["p"]: f for f in self.data["files"]}
        mods = self.data["modules"]
        f = files["app/src/main/java/com/example/legacy/MainActivity.kt"]
        self.assertEqual((mods[f["m"]], f["s"], f["k"]), (":app", "main", "kotlin"))
        self.assertEqual(mods[files["build.gradle"]["m"]], ":")
        self.assertEqual(files["core/build.gradle.kts"]["k"], "gradle")

    def test_snippet_highlight_points_to_match(self):
        for ri, _fi, _line, col, length, code in self.data["findings"]:
            self.assertGreaterEqual(col, 0)
            self.assertLessEqual(col + length, len(code))
            self.assertFalse(code[col:col + length].isspace(), self.data["rules"][ri]["id"])


class StripTest(unittest.TestCase):
    def test_positions_are_preserved(self):
        src = 'val a = "x // y" /* c\n d */ + \'"\' // e\nfoo()'
        for keep in (True, False):
            out = ds.strip_c_like(src, True, keep)
            self.assertEqual(len(out), len(src))
            self.assertEqual(out.count("\n"), src.count("\n"))
            self.assertTrue(out.endswith("foo()"))
        self.assertIn('"x // y"', ds.strip_c_like(src, True, True))
        self.assertNotIn("x // y", ds.strip_c_like(src, True, False))

    def test_toml_comment_respects_quotes(self):
        self.assertEqual(ds.strip_hash_comments('a = "x#y" # z', True), 'a = "x#y"    ')


class OutputTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def run_main(self, *args):
        err = io.StringIO()
        with redirect_stderr(err):
            code = ds.main(list(args))
        return code, err.getvalue()

    def test_outputs_and_compare(self):
        html = os.path.join(self.tmp, "r.html")
        js = os.path.join(self.tmp, "r.json")
        cs = os.path.join(self.tmp, "r.csv")
        code, _ = self.run_main(SAMPLE, "-o", html, "--json", js, "--csv", cs)
        self.assertEqual(code, 0)

        with open(html, encoding="utf-8") as f:
            page = f.read()
        self.assertNotIn(ds.DATA_MARKER, page)
        # 外部リソースを読み込まないこと
        for bad in ("<script src", "<link ", "@import", "url(http", "fetch(", "XMLHttpRequest", "WebSocket"):
            self.assertNotIn(bad, page)
        # 埋め込んだデータでスクリプトが壊れないこと（</script> などのエスケープ）
        self.assertEqual(page.count("</script>"), 1)

        with open(js, encoding="utf-8") as f:
            out = json.load(f)
        self.assertEqual(len(out["findings"]), sum(r["count"] for r in out["rules"]))

        with open(cs, encoding="utf-8-sig") as f:
            rows = f.read().splitlines()
        self.assertEqual(rows[0].split(",")[0], "severity")

        # 前回比較: jvm-default は MainActivity.kt にしかないので、除外すると「解消」になる
        code, err = self.run_main(SAMPLE, "-o", html, "--compare", js, "--exclude", "*/MainActivity.kt")
        self.assertEqual(code, 0)
        self.assertRegex(err, r"解消したルール: .*\bjvm-default\b")
        # 無効にしたルールは「解消」ではなく「対象外」
        code, err = self.run_main(SAMPLE, "-o", html, "--compare", js, "--disable", "async-task")
        self.assertNotIn("解消したルール", err)
        self.assertIn("対象外のルール（無効化・重要度の指定など）: async-task", err)
        async_count = next(r["count"] for r in out["rules"] if r["id"] == "async-task")
        self.assertIn("との差: 合計 %d (±0)" % (len(out["findings"]) - async_count), err)

    def test_fail_on(self):
        html = os.path.join(self.tmp, "r.html")
        self.assertEqual(self.run_main(SAMPLE, "-o", html, "-q", "--fail-on", "high")[0], 1)
        empty = os.path.join(self.tmp, "empty")
        os.mkdir(empty)
        self.assertEqual(self.run_main(empty, "-o", html, "-q", "--fail-on", "info")[0], 0)


class VariantTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = scan_variant()
        cls.prod = scan_variant(include_tests=False)
        with open(VARIANT_EXPECTED, encoding="utf-8") as f:
            cls.expected = json.load(f)

    def test_expected(self):
        self.assertEqual(variant_summary(self.data), self.expected["withTests"])
        self.assertEqual(variant_summary(self.prod), self.expected["excludeTests"])

    def test_latest_is_not_a_test_source_set(self):
        # "latest" は名前に test を含むが本番のフレーバー（以前は --exclude-tests で消えていた）
        paths = [f["p"] for f in self.prod["files"]]
        self.assertIn("app/src/latest/java/com/example/v/LatestFeature.kt", paths)
        self.assertFalse(any("/src/test" in p or "/src/androidTest" in p for p in paths))

    def test_custom_source_dir_and_module_files(self):
        files = {f["p"]: f for f in self.data["files"]}
        # sourceSets で追加した src/ の外のディレクトリは paid のソースセット
        self.assertEqual(files["app/flavors/paid/java/com/example/v/FeatureGate.kt"]["s"], "paid")
        # build.gradle はソースセットに属さないが、どのバリアントでも使われる
        self.assertIsNone(files["lib/build.gradle"]["v"])
        self.assertEqual(files["lib/build.gradle"]["vl"], "")

    def test_outside_is_not_counted(self):
        # src/old の AsyncTask は「ビルド外」。件数（count）と --fail-on には数えない
        r = next(r for r in self.data["rules"] if r["id"] == "async-task")
        self.assertEqual((r["count"], r["outside"]), (2, 1))
        self.assertEqual(self.data["meta"]["outsideFindings"], 1 + self.data["meta"]["outsideFiles"])  # any-file の分
        outside = sorted(f["p"] for f in self.data["files"] if f["v"] == [])
        self.assertTrue(outside and all("/src/old/" in p or "/src/devRelease/" in p or "/src/amazon/" in p
                                        for p in outside), outside)
        with tempfile.TemporaryDirectory() as d, redirect_stderr(io.StringIO()):
            # old だけにある検出なら --fail-on medium は 0
            self.assertEqual(ds.main([VARIANT_SAMPLE, "-q", "-o", os.path.join(d, "o.html"), "--fail-on", "medium",
                                      "--exclude", "app/src/free/*"]), 0)
            self.assertEqual(ds.main([VARIANT_SAMPLE, "-q", "-o", os.path.join(d, "o.html"), "--fail-on", "medium"]), 1)

    def test_selected_variant_matches_html_selection(self):
        # HTML でバリアントを選んだときの検出（v で絞る）と、--variant の結果を比べる
        names = self.data["meta"]["variants"]

        def hits(data, keep):
            fs = data["files"]
            return sorted((fs[fi]["p"], line, data["rules"][ri]["id"])
                          for ri, fi, line, _c, _l, _code in data["findings"] if keep(fs[fi]))
        for name in ("freeDevDebug", "paidProdRelease", "freeLatestStaging", "paidDevStaging"):
            v = names.index(name)
            d = scan_variant(variant=name)
            self.assertEqual(hits(self.data, lambda f: f["v"] is None or v in f["v"]), hits(d, lambda f: True))
            self.assertEqual(d["meta"]["variants"], [name])
            self.assertEqual((d["meta"]["outsideFiles"], d["meta"]["outsideFindings"]), (0, 0))
            self.assertTrue(all(f["v"] is None for f in d["files"]))

    def test_unknown_variant_is_rejected(self):
        with self.assertRaises(ds.av.VariantError):
            scan_variant(variant="freeDebug")   # ライブラリのバリアント名
        with tempfile.TemporaryDirectory() as d, redirect_stderr(io.StringIO()):
            self.assertEqual(ds.main([VARIANT_SAMPLE, "--variant", "freeDebug", "-q", "-o", os.path.join(d, "o.html")]), 2)

    def test_list_variants(self):
        out = io.StringIO()
        with redirect_stdout(out):
            self.assertEqual(ds.main([VARIANT_SAMPLE, "--list-variants"]), 0)
        self.assertIn("アプリ :app: freeDevDebug", out.getvalue())

    def test_outputs_and_compare_notes(self):
        with tempfile.TemporaryDirectory() as d:
            js, cs, html = os.path.join(d, "a.json"), os.path.join(d, "a.csv"), os.path.join(d, "a.html")
            with redirect_stderr(io.StringIO()):
                self.assertEqual(ds.main([VARIANT_SAMPLE, "-o", html, "--json", js, "--csv", cs]), 0)
            with open(js, encoding="utf-8") as f:
                out = json.load(f)
            row = next(r for r in out["findings"] if r["file"].endswith("free/java/com/example/v/FeatureGate.kt"))
            self.assertEqual((row["variants"], len(row["in"])), ("free のみ", 9))
            row = next(r for r in out["findings"] if r["file"].endswith("lib/build.gradle"))
            self.assertEqual((row["variants"], row["in"]), ("", None))
            self.assertEqual(out["meta"]["outsideFindings"], 1)
            with open(cs, encoding="utf-8-sig") as f:
                rows = list(csv.DictReader(f))
            self.assertEqual(next(r for r in rows if "/old/" in r["file"])["variants"], "ビルド外")
            self.assertNotIn("in", rows[0])
            self.assertEqual(list(rows[0].keys()), ds.CSV_COLUMNS)
            # バリアントを考慮していない（古い版の）JSON と比べると、数え方の違いを知らせる
            del out["meta"]["variants"]
            with open(js, "w", encoding="utf-8") as f:
                json.dump(out, f)
            with redirect_stderr(io.StringIO()) as err:
                ds.main([VARIANT_SAMPLE, "-o", html, "--compare", js])
            self.assertIn("ビルド外の検出（1 件）も件数に含めていた", err.getvalue())
            out["meta"]["variants"] = ["x"]
            with open(js, "w", encoding="utf-8") as f:
                json.dump(out, f)
            with redirect_stderr(io.StringIO()) as err:
                ds.main([VARIANT_SAMPLE, "-o", html, "--compare", js, "--variant", "freeDevDebug"])
            self.assertIn("前回と解析したバリアントが異なります（前回: すべて / 今回: freeDevDebug）", err.getvalue())

    def test_without_gradle(self):
        # Gradle のファイルがなくても、すべてのファイルを検査する（従来と同じモジュール名）
        with tempfile.TemporaryDirectory() as d:
            os.makedirs(os.path.join(d, "src", "old", "java"))
            with open(os.path.join(d, "src", "old", "java", "A.kt"), "w", encoding="utf-8") as f:
                f.write("import android.os.AsyncTask\n")
            data = scan_variant(d, any_file=False)
            self.assertEqual(data["modules"], ["(no-gradle)"])
            self.assertEqual([(f["v"], f["vl"]) for f in data["files"]], [(None, "")])
            self.assertEqual(next(r["count"] for r in data["rules"] if r["id"] == "async-task"), 1)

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
                    f.write("import android.os.AsyncTask\nclass G%d\n" % i)
            t = time.time()
            data = scan_variant(root, any_file=False)
            self.assertLess(time.time() - t, 20)
            self.assertEqual(len(data["meta"]["variants"]), 2 * 33 * 3)
            f = next(f for f in data["files"] if f["p"].endswith("/e0/java/G0.kt"))
            self.assertEqual(f["vl"], "e0 のみ")
        finally:
            shutil.rmtree(tmp)


if __name__ == "__main__":
    unittest.main()
