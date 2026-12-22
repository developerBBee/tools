"""android-refactor のテスト（python3 -m unittest discover -p 'test_*.py'）。

testdata/sample をスクラッチの場所にコピーし、android-var-to-val・android-visibility で解析してから、
run-all と同じ形の結果のディレクトリを作って refactor を実行する。
"""

import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from contextlib import redirect_stderr

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(ROOT, "android-var-to-val"))
sys.path.insert(0, os.path.join(ROOT, "android-visibility"))

import refactor as rf          # noqa: E402
import var_to_val              # noqa: E402
import visibility              # noqa: E402

SAMPLE = os.path.join(HERE, "testdata", "sample")
EXPECTED_PATCH = os.path.join(HERE, "testdata", "expected.patch")
COUNTER = "app/src/main/java/com/example/rf/Counter.kt"


def analyze(project, out_dir, run_name="20261221-120000"):
    """run-all と同じ形の結果のディレクトリを作る。"""
    run_dir = os.path.join(out_dir, run_name)
    for key, mod, name in (("var-to-val", var_to_val, "var-to-val.json"),
                           ("visibility", visibility, "visibility.json")):
        d = os.path.join(run_dir, key)
        os.makedirs(d, exist_ok=True)
        code = mod.main([project, "-q", "-o", os.path.join(d, key + ".html"), "--json", os.path.join(d, name)])
        assert code == 0
    with open(os.path.join(run_dir, "summary.json"), "w", encoding="utf-8") as f:
        json.dump({"name": "sample", "run": run_name, "project": project, "tools": []}, f)
    return run_dir


def run(argv):
    err = io.StringIO()
    with redirect_stderr(err):
        code = rf.main(argv)
    return code, err.getvalue()


def read(path):
    with open(path, "rb") as f:
        return f.read()


def tree(root):
    out = {}
    for d, _, files in os.walk(root):
        if ".git" in d.split(os.sep):
            continue
        for n in files:
            p = os.path.join(d, n)
            out[os.path.relpath(p, root)] = read(p)
    return out


class RefactorTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.project = os.path.join(self.tmp, "sample")
        shutil.copytree(SAMPLE, self.project)
        self.out = os.path.join(self.tmp, "out")
        self.run_dir = analyze(self.project, self.out)

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def outputs(self, *extra):
        o = os.path.join(self.tmp, "r")
        os.makedirs(o, exist_ok=True)
        return ["-q", "-o", os.path.join(o, "refactor.html"), "--patch", os.path.join(o, "refactor.patch"),
                "--json", os.path.join(o, "refactor.json"), "--csv", os.path.join(o, "refactor.csv")] + list(extra)

    def result(self):
        o = os.path.join(self.tmp, "r")
        with open(os.path.join(o, "refactor.json"), encoding="utf-8") as f:
            data = json.load(f)
        with open(os.path.join(o, "refactor.patch"), encoding="utf-8", newline="") as f:
            return data, f.read()

    def plan(self, kinds=rf.KINDS, includes=(), excludes=(), select=None):
        project, sources, _, _ = rf.load_inputs(self.run_dir)
        return rf.build_plan(project, sources, kinds, includes, excludes, select)

    def test_old_results_are_warned(self):
        self.assertFalse(rf.load_inputs(self.run_dir)[3])
        path = os.path.join(self.run_dir, "var-to-val", "var-to-val.json")
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        del data["meta"]["ignoreReflection"]
        with open(path, "w", encoding="utf-8") as f:
            json.dump(data, f)
        self.assertIn("以前の版", rf.load_inputs(self.run_dir)[3][0])

    # -- 変更の内容 ------------------------------------------------------------
    def test_patch_matches_expected(self):
        before = tree(self.project)
        code, _ = run([self.run_dir] + self.outputs())
        self.assertEqual(code, 0)
        data, patch = self.result()
        with open(EXPECTED_PATCH, encoding="utf-8", newline="") as f:
            self.assertEqual(patch, f.read())
        self.assertEqual(tree(self.project), before, "既定（dry-run）ではファイルを書き換えない")
        self.assertEqual(data["meta"]["states"], {"ok": 16, "moved": 0, "stale": 0, "skip": 0})
        self.assertEqual(data["meta"]["selectedChanges"], 16)

    def test_only_target_status(self):
        data = self.plan()
        names = {(c["kind"], c["name"]) for c in data["changes"]}
        # var-to-val の「公開・代入なし」（start）、visibility の「要確認」（flag, Size, Area）・
        # 「参照が見つからない」（reset）・「テストからのみ参照」（Counter）は書き換えない
        for kind, name in (("val", "start"), ("private", "flag"), ("private", "Size"), ("private", "Area"),
                           ("private", "reset"), ("private", "Counter")):
            self.assertNotIn((kind, name), names)
        self.assertIn(("val", "total"), names)
        self.assertIn(("private", "INNER"), names)
        self.assertEqual(data["meta"]["counts"]["val"]["otherStatus"], 1)

    def test_apply_matches_git_apply(self):
        if shutil.which("git") is None:
            self.skipTest("git がありません")
        code, _ = run([self.run_dir] + self.outputs())
        self.assertEqual(code, 0)
        other = os.path.join(self.tmp, "by-git")
        shutil.copytree(SAMPLE, other)
        subprocess.run(["git", "init", "-q"], cwd=other, check=True)
        subprocess.run(["git", "apply", os.path.join(self.tmp, "r", "refactor.patch")], cwd=other, check=True)
        code, _ = run([self.run_dir, "--apply", "-y"] + self.outputs())
        self.assertEqual(code, 0)
        self.assertEqual(tree(self.project), tree(other))

    def test_apply_keeps_bom_crlf_and_last_line(self):
        code, _ = run([self.run_dir, "--apply", "-y"] + self.outputs())
        self.assertEqual(code, 0)
        src = os.path.join(self.project, "app/src/main/java/com/example/rf")
        legacy = read(os.path.join(src, "Legacy.kt"))
        self.assertTrue(legacy.startswith(b"\xef\xbb\xbfpackage"))
        self.assertTrue(legacy.endswith(b"Function\n}"))
        self.assertIn(b"    val veryLong", legacy)
        crlf = read(os.path.join(src, "Crlf.kt"))
        self.assertEqual(crlf, b"package com.example.rf\r\n\r\nfun crlf(): Int {\r\n    val n = 1\r\n"
                               b"    return n\r\n}\r\n")
        counter = read(os.path.join(src, "Counter.kt")).decode("utf-8")
        self.assertIn("    private val total = 0\n    private val limit = 10\n", counter)
        self.assertNotIn("private set", counter)

    def test_second_run_finds_nothing_to_apply(self):
        run([self.run_dir, "--apply", "-y"] + self.outputs())
        data = self.plan()
        self.assertEqual(data["meta"]["selectedChanges"], 0)
        self.assertEqual(data["meta"]["states"]["stale"], 16)

    # -- 古い結果 --------------------------------------------------------------
    def test_moved_lines(self):
        path = os.path.join(self.project, COUNTER)
        with open(path, encoding="utf-8") as f:
            text = f.read()
        with open(path, "w", encoding="utf-8") as f:
            f.write("// 追加した行\n" + text)
        data = self.plan()
        counter = [c for c in data["changes"] if c["file"] == COUNTER]
        self.assertTrue(counter)
        self.assertEqual({c["state"] for c in counter}, {"moved"})
        self.assertTrue(all(c["newLine"] == c["line"] + 1 for c in counter))
        rf.apply_plan(data)
        with open(path, encoding="utf-8") as f:
            new = f.read()
        self.assertTrue(new.startswith("// 追加した行\npackage"))
        self.assertIn("    private val total = 0\n    private val limit = 10\n", new)

    def test_changed_line_is_stale(self):
        path = os.path.join(self.project, COUNTER)
        with open(path, encoding="utf-8") as f:
            text = f.read()
        with open(path, "w", encoding="utf-8") as f:
            f.write(text.replace("var result = start + step", "var result = start * step"))
        data = self.plan()
        by = {(c["kind"], c["name"]): c for c in data["changes"]}
        self.assertEqual(by[("val", "result")]["state"], "stale")
        self.assertFalse(by[("val", "result")]["selected"])
        self.assertEqual(by[("val", "box")]["state"], "ok")
        patch = rf.make_patch(data)
        self.assertNotIn("val result", patch)

    def test_missing_file_is_stale(self):
        os.remove(os.path.join(self.project, "app/src/main/java/com/example/rf/Shapes.kt"))
        data = self.plan()
        shapes = [c for c in data["changes"] if c["file"].endswith("Shapes.kt")]
        self.assertEqual({c["state"] for c in shapes}, {"stale"})

    def test_old_json_without_column_and_setter(self):
        for key, name in (("var-to-val", "var-to-val.json"), ("visibility", "visibility.json")):
            path = os.path.join(self.run_dir, key, name)
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
            for x in data["findings"]:
                x.pop("column", None)
                x.pop("setter", None)
            with open(path, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False)
        data = self.plan()
        by = {(c["kind"], c["name"]): c for c in data["changes"]}
        # setter の有無が分からないメンバーは書き換えない
        self.assertEqual(by[("val", "total")]["state"], "skip")
        self.assertIn("以前の版", by[("val", "total")]["reason"])
        others = [c for c in data["changes"] if (c["kind"], c["name"]) != ("val", "total")]
        self.assertEqual({c["state"] for c in others}, {"ok"})
        patch = rf.make_patch(data)
        self.assertIn("\n+    private var total = 0\n", patch)
        self.assertNotIn("-        private set", patch)
        self.assertIn("\n+        val result = start + step\n", patch)

    # -- 絞り込み・選択 ----------------------------------------------------------
    def test_kind_matches_html_filter(self):
        # HTML の種類の絞り込み（c.kind が表示する種類に入るか）と、--kind の結果を比べる
        full = self.plan()

        def ids(changes):
            return sorted((c["id"], c["state"], c["selected"]) for c in changes)
        for kinds in (["val"], ["private"], ["val", "private"]):
            cli = self.plan(kinds=kinds)
            html = [c for c in full["changes"] if c["kind"] in kinds]
            self.assertEqual(ids(cli["changes"]), ids(html))

    def test_include_exclude(self):
        data = self.plan(includes=["app/src/main/*/Counter.kt"])
        self.assertEqual({c["file"] for c in data["changes"]}, {COUNTER})
        data = self.plan(excludes=["*/Counter.kt", "*/Shapes.kt"])
        self.assertFalse({c["file"] for c in data["changes"]} & {COUNTER, "app/src/main/java/com/example/rf/Shapes.kt"})
        self.assertTrue(data["changes"])

    def test_select(self):
        full = self.plan()
        pick = [c["id"] for c in full["changes"] if c["name"] in ("title", "Shapes")]
        sel = os.path.join(self.tmp, "sel.json")
        with open(sel, "w", encoding="utf-8") as f:
            json.dump({"tool": "android-refactor", "ids": pick + ["val:nothing.kt:1:x"]}, f)
        code, err = run([self.run_dir, "--select", sel] + self.outputs())
        self.assertEqual(code, 0)
        data, patch = self.result()
        self.assertEqual(sorted(c["id"] for c in data["changes"] if c["selected"]), sorted(pick))
        self.assertIn("val title", patch)
        self.assertIn("private class Shapes", patch)
        self.assertNotIn("val box", patch)
        self.assertTrue(any("--select" in w for w in data["meta"]["warnings"]))

    def test_outside_is_not_changed(self):
        path = os.path.join(self.run_dir, "visibility", "visibility.json")
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        n = 0
        for x in data["findings"]:
            if x["status"] == "private" and x["file"].endswith("Shapes.kt"):
                x["variants"] = "ビルド外"
                n += 1
        with open(path, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False)
        plan = self.plan()
        self.assertEqual(plan["meta"]["counts"]["private"]["outside"], n)
        self.assertFalse([c for c in plan["changes"] if c["kind"] == "private" and c["file"].endswith("Shapes.kt")])

    # -- 入力 ------------------------------------------------------------------
    def test_parent_dir_uses_latest_run(self):
        later = analyze(self.project, self.out, "20261221-120000-2")
        os.remove(os.path.join(later, "visibility", "visibility.json"))
        project, sources, run_dir, warnings = rf.load_inputs(self.out)
        self.assertEqual(run_dir, later)
        self.assertEqual(list(sources), ["val"])
        self.assertTrue(any("android-visibility" in w for w in warnings))

    def test_errors(self):
        cases = [
            [],
            [os.path.join(self.tmp, "none")],
            [self.tmp],   # summary.json がない
            ["--var-to-val", os.path.join(self.run_dir, "visibility", "visibility.json"), "--project", self.project],
            ["--visibility", os.path.join(self.run_dir, "visibility", "visibility.json")],   # プロジェクトが不明
            [self.run_dir, "--project", os.path.join(self.tmp, "none")],
            ["--visibility", os.path.join(self.run_dir, "visibility", "visibility.json"), "--project", self.project,
             "--kind", "val"],
            [self.run_dir, "--select", os.path.join(self.run_dir, "summary.json")],
        ]
        for argv in cases:
            code, err = run(argv + self.outputs())
            self.assertEqual(code, 2, argv)
            self.assertTrue(err.startswith("エラー: "), (argv, err))

    def test_apply_needs_confirmation(self):
        before = tree(self.project)
        stdin = sys.stdin
        sys.stdin = io.StringIO("")   # 端末ではない
        try:
            code, err = run([self.run_dir, "--apply"] + self.outputs())
        finally:
            sys.stdin = stdin
        self.assertEqual(code, 2)
        self.assertIn("-y", err)
        self.assertEqual(tree(self.project), before)

    def test_apply_refuses_file_changed_after_plan(self):
        data = self.plan()
        path = os.path.join(self.project, COUNTER)
        with open(path, "a", encoding="utf-8") as f:
            f.write("// 後から追加\n")
        with self.assertRaises(rf.InputError):
            rf.apply_plan(data)

    def test_html_embeds_data(self):
        code, _ = run([self.run_dir] + self.outputs())
        self.assertEqual(code, 0)
        with open(os.path.join(self.tmp, "r", "refactor.html"), encoding="utf-8") as f:
            html = f.read()
        self.assertNotIn(rf.DATA_MARKER, html)
        self.assertNotIn("http://", html.replace("http://www.w3.org", ""))
        self.assertNotIn("https://", html)


class SpeedTest(unittest.TestCase):
    def test_many_files(self):
        tmp = tempfile.mkdtemp()
        try:
            findings_v, findings_p = [], []
            for i in range(400):
                rel = "app/src/main/java/com/example/gen/F%03d.kt" % i
                lines = ["package com.example.gen", ""]
                for j in range(30):
                    lines.append("internal fun f%d_%d(): Int {" % (i, j))
                    lines.append("    var x%d = %d" % (j, j))
                    lines.append("    return x%d" % j)
                    lines.append("}")
                    findings_v.append({"status": "val", "kind": "local", "name": "x%d" % j, "file": rel,
                                       "line": 4 + j * 4, "column": 5, "code": "var x%d = %d" % (j, j),
                                       "setter": None, "variants": "", "container": ""})
                    findings_p.append({"status": "private", "kind": "fun", "name": "f%d_%d" % (i, j), "file": rel,
                                       "line": 3 + j * 4, "column": 14, "visibility": "internal",
                                       "code": "internal fun f%d_%d(): Int {" % (i, j), "variants": "",
                                       "container": ""})
                path = os.path.join(tmp, rel)
                os.makedirs(os.path.dirname(path), exist_ok=True)
                with open(path, "w", encoding="utf-8") as f:
                    f.write("\n".join(lines) + "\n")
            sources = {"val": ("v.json", {"meta": {"tool": "android-var-to-val"}, "findings": findings_v}),
                       "private": ("p.json", {"meta": {"tool": "android-visibility"}, "findings": findings_p})}
            t0 = time.time()
            plan = rf.build_plan(tmp, sources)
            patch = rf.make_patch(plan)
            elapsed = time.time() - t0
            self.assertEqual(plan["meta"]["selectedChanges"], 24000)
            self.assertEqual(patch.count("\n+internal") + patch.count("\n+    var"), 0)
            self.assertLess(elapsed, 10)
        finally:
            shutil.rmtree(tmp)


if __name__ == "__main__":
    unittest.main()
