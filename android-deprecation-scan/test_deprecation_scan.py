#!/usr/bin/env python3
"""
android-deprecation-scan のテスト（標準ライブラリの unittest のみ）。

    python3 -m unittest -v test_deprecation_scan.py

testdata/legacy-sample の各行に付けた `expect:` / `expect-next:` の印と、
実際の検出結果が一致することを確かめる。
"""
import io
import json
import os
import re
import shutil
import tempfile
import unittest
from collections import defaultdict
from contextlib import redirect_stderr

import deprecation_scan as ds

HERE = os.path.dirname(os.path.abspath(__file__))
SAMPLE = os.path.join(HERE, "testdata", "legacy-sample")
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
    files, _ = ds.find_files(SAMPLE, include_tests, [])
    exp = set()
    for path, rel, _kind, _ss in files:
        with open(path, encoding="utf-8") as f:
            for no, line in enumerate(f, 1):
                for m in EXPECT_RE.finditer(line):
                    target = no + 1 if m.group(1) else no
                    for rid in m.group(2).split(","):
                        exp.add((rel, target, rid))
    return exp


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


if __name__ == "__main__":
    unittest.main()
