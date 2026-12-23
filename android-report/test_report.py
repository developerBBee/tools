#!/usr/bin/env python3
"""
android-report のテスト（python3 test_report.py）。

testdata/sample（すべての改善項目に当たるダミーの Android プロジェクト）を一時ディレクトリにコピーし、
日時と作者を固定した git の履歴を付けて android-run-all を 2 回実行する（間でファイルを消して直す）。
その結果からレポートを作り、testdata/expected.json の期待結果と比べる。
android-common/testdata/variant-sample でも実行し、ビルド外・テストの除き方が各ツールの件数とそろうことを確かめる。
"""
import contextlib
import copy
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(REPO, "android-run-all"))

import report  # noqa: E402
import run_all  # noqa: E402

SAMPLE = os.path.join(HERE, "testdata", "sample")
EXPECTED = os.path.join(HERE, "testdata", "expected.json")
VARIANT_SAMPLE = os.path.join(REPO, "android-common", "testdata", "variant-sample")
CM_ARGS = "code-metrics=--max-class-lines 20 --max-function-lines 15"


def git(cwd, *args, date="2026-11-01T10:00:00", author="dev1"):
    env = dict(os.environ, GIT_AUTHOR_NAME=author, GIT_AUTHOR_EMAIL=author + "@example.com",
               GIT_COMMITTER_NAME=author, GIT_COMMITTER_EMAIL=author + "@example.com",
               GIT_AUTHOR_DATE=date, GIT_COMMITTER_DATE=date)
    subprocess.run(["git"] + list(args), cwd=cwd, env=env, check=True,
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def make_repo(src, dest):
    shutil.copytree(src, dest)
    git(dest, "init", "-q")
    git(dest, "add", "-A")
    git(dest, "commit", "-qm", "init")
    return dest


def run_all_quiet(argv):
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
        return run_all.main(argv)


def report_main(argv):
    err = io.StringIO()
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err):
        code = report.main(argv)
    return code, err.getvalue()


def load(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def run_dirs(out, name):
    d = os.path.join(out, name)
    return [os.path.join(d, n) for n in sorted(os.listdir(d)) if run_all.RUN_DIR_RE.match(n)]


class ReportTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="report-test-")
        cls.out = os.path.join(cls.tmp, "out")
        proj = make_repo(SAMPLE, os.path.join(cls.tmp, "sample"))
        with open(os.path.join(proj, "app/src/main/java/com/example/report/MainActivity.kt"), "a") as f:
            f.write("// 変更\n")
        git(proj, "commit", "-qam", "fix: 表示の不具合", date="2026-11-02T10:00:00")
        code = run_all_quiet([proj, "--output-root", cls.out, "-q", "--args", CM_ARGS])
        assert code == 0, code
        time.sleep(1.1)  # 実行日時のディレクトリを分ける
        git(proj, "rm", "-q", "app/src/main/java/com/example/report/Unused.kt",
            "app/src/test/java/com/example/report/BrokenTest.kt")
        git(proj, "commit", "-qm", "cleanup", date="2026-11-03T10:00:00", author="dev2")
        code = run_all_quiet([proj, "--output-root", cls.out, "-q", "--args", CM_ARGS])
        assert code == 0, code
        cls.run1, cls.run2 = run_dirs(cls.out, "sample")
        cls.rules1 = os.path.join(cls.tmp, "top1.json")
        with open(cls.rules1, "w", encoding="utf-8") as f:
            json.dump({"hotspotTop": 1}, f)

        vproj = make_repo(VARIANT_SAMPLE, os.path.join(cls.tmp, "variant"))
        code = run_all_quiet([vproj, "--output-root", cls.out, "-q", "-y"])
        assert code == 0, code
        cls.vrun = run_dirs(cls.out, "variant")[0]

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def make(self, run_dir, *extra):
        path = os.path.join(self.tmp, "r-%d.json" % len(os.listdir(self.tmp)))
        html_path = path[:-5] + ".html"
        code, err = report_main([run_dir, "-o", html_path, "--json", path, "-q"] + list(extra))
        self.assertEqual(code, 0, err)
        with open(html_path, encoding="utf-8") as f:
            return load(path), f.read()

    # ------------------------------------------------------------ 期待結果

    def test_expected_items_and_metrics(self):
        """1 回目の結果（hotspotTop 1）を期待結果と比べる。"""
        data, _ = self.make(self.run1, "--rules", self.rules1, "--no-compare")
        got = {
            "items": [{"id": it["id"], "priority": it["priority"], "basePriority": it["basePriority"],
                       "count": it["count"], "files": [f["file"] for f in it["topFiles"]]} for it in data["items"]],
            "metrics": {m["key"]: m["value"] for m in data["metrics"]},
            "hotspots": [f["file"] for f in data["hotspots"]],
        }
        self.assertEqual(got, load(EXPECTED))

    def test_run_all_writes_report(self):
        summary = load(os.path.join(self.run1, "summary.json"))
        self.assertEqual(summary["report"]["status"], "ok")
        self.assertEqual(summary["report"]["files"], ["report.html", "report.json", "report-items.csv"])
        with open(os.path.join(self.run1, "index.html"), encoding="utf-8") as f:
            self.assertIn('href="report.html"', f.read())
        self.assertIsNone(load(os.path.join(self.run1, "report.json"))["meta"]["previous"])

    # ------------------------------------------------------------ 前回との比較

    def test_compare_with_previous_run(self):
        data = load(os.path.join(self.run2, "report.json"))
        self.assertEqual(data["meta"]["previous"], os.path.basename(self.run1))
        metrics = {m["key"]: (m["value"], m["previous"]) for m in data["metrics"]}
        self.assertEqual(metrics["brokenTests"], (0, 1))
        self.assertEqual(metrics["unusedDeclarations"], (0, 2))
        self.assertEqual(metrics["cycles"], (1, 1))
        self.assertEqual(sorted(r["id"] for r in data["resolved"]), ["stale-tests.broken", "visibility.unused"])
        for it in data["items"]:
            self.assertEqual(it["previous"], it["count"], it["id"])
        with open(os.path.join(self.run2, "report.html"), encoding="utf-8") as f:
            page = f.read()
        self.assertIn("前回からなくなった項目", page)
        self.assertIn("−1（改善）", page)

    def test_explicit_compare_and_no_compare(self):
        data, _ = self.make(self.run2, "--no-compare")
        self.assertIsNone(data["meta"]["previous"])
        self.assertNotIn("previous", data["items"][0])
        data, _ = self.make(self.run1, "--compare", self.run2)
        self.assertEqual(data["meta"]["previous"], os.path.basename(self.run2))
        # 1 回目には、直前の実行がない
        self.assertIsNone(report.find_previous_run(self.run1))
        self.assertEqual(report.find_previous_run(self.run2), self.run1)

    def test_variant_mismatch_note(self):
        prev = os.path.join(self.tmp, "prev-variant")
        shutil.copytree(self.run1, prev)
        path = os.path.join(prev, "code-metrics", "code-metrics.json")
        d = load(path)
        d["meta"]["variant"] = "debug"
        with open(path, "w", encoding="utf-8") as f:
            json.dump(d, f)
        data, page = self.make(self.run2, "--compare", prev)
        self.assertEqual(len(data["meta"]["notes"]), 1)
        self.assertIn("解析したバリアントが違います", data["meta"]["notes"][0])
        self.assertIn("解析したバリアントが違います", page)

    # ------------------------------------------------------------ 規則

    def test_rules_override_off_and_boost(self):
        rules = os.path.join(self.tmp, "rules.json")
        with open(rules, "w", encoding="utf-8") as f:
            json.dump({"priorities": {"depgraph.cycles": "low", "deprecation.high": "medium",
                                      "deprecation.async-task": "off", "visibility.private": "high"},
                       "hotspotBoost": False}, f)
        data, _ = self.make(self.run1, "--rules", rules, "--no-compare")
        pri = {it["id"]: it["priority"] for it in data["items"]}
        self.assertEqual(pri["depgraph.cycles"], "low")
        self.assertEqual(pri["deprecation.viewmodel-providers"], "medium")
        self.assertNotIn("deprecation.async-task", pri)
        self.assertEqual(pri["visibility.private"], "high")
        self.assertFalse(any(it["boosted"] for it in data["items"]))
        # 並び順: 優先度、件数の多い順、id
        order = [(report.PRIORITIES.index(it["priority"]), -it["count"], it["id"]) for it in data["items"]]
        self.assertEqual(order, sorted(order))

    def test_boost_only_files_in_top(self):
        data, _ = self.make(self.run1, "--rules", self.rules1, "--no-compare")
        top = data["hotspots"][0]["file"]
        for it in data["items"]:
            hit = top in [f["file"] for f in it["topFiles"]] or it["fileCount"] > len(it["topFiles"])
            if it["boosted"]:
                self.assertTrue(hit, it["id"])
                self.assertNotEqual(it["basePriority"], "high")
            elif it["basePriority"] != "high":
                self.assertNotIn(top, [f["file"] for f in it["topFiles"]], it["id"])

    def test_rule_errors(self):
        cases = [({"unknown": 1}, "不明なキー"), ({"priorities": {"no.such": "high"}}, "不明な項目"),
                 ({"priorities": {"depgraph.cycles": "urgent"}}, "値が不正"), ({"hotspotTop": -1}, "hotspotTop"),
                 ({"hotspotBoost": "yes"}, "hotspotBoost"), ([], "オブジェクト")]
        for i, (content, word) in enumerate(cases):
            path = os.path.join(self.tmp, "bad%d.json" % i)
            with open(path, "w", encoding="utf-8") as f:
                json.dump(content, f)
            code, err = report_main([self.run1, "--rules", path, "-o", os.path.join(self.tmp, "x.html")])
            self.assertEqual(code, 2, content)
            self.assertTrue(err.startswith("エラー: "), err)
            self.assertIn(word, err)

    def test_print_rules_round_trip(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(report.main(["--print-rules"]), 0)
        path = os.path.join(self.tmp, "printed.json")
        with open(path, "w", encoding="utf-8") as f:
            f.write(out.getvalue())
        self.assertEqual(report.load_rules(path), report.default_rules())

    def test_argument_errors(self):
        for argv in ([os.path.join(self.tmp, "nope")], [self.tmp], [], [self.run1, "--compare", self.run2, "--no-compare"],
                     [self.run1, "--top-files", "0"], [self.run1, "--compare", os.path.join(self.tmp, "nope")]):
            code, err = report_main(argv + ["-o", os.path.join(self.tmp, "x.html")])
            self.assertEqual(code, 2, argv)
            self.assertTrue(err.startswith("エラー: "), err)

    # ------------------------------------------------------------ 各ツールの件数とそろうこと

    def check_consistency(self, run_dir):
        data, _ = self.make(run_dir, "--no-compare", "--rules", self.rules1)
        run = report.load_run(run_dir)
        items = {it["id"]: it["count"] for it in report.collect_items(run)}
        cm = run["data"]["code-metrics"]["totals"]
        for key, total in (("complexity", "overComplexity"), ("functionLines", "overFunctionLines"),
                           ("nesting", "overNesting"), ("params", "overParams"), ("classLines", "overClassLines")):
            self.assertEqual(items["code-metrics." + key], cm[total], key)
        self.assertEqual(items["code-metrics.java"], cm["javaFiles"])
        metrics = {m["key"]: m["value"] for m in data["metrics"]}
        self.assertEqual(metrics["files"], cm["files"])
        for r in run["data"]["deprecation-scan"]["rules"]:
            self.assertEqual(items.get("deprecation." + r["id"], 0), r["count"], r["id"])
        for tool in ("visibility", "var-to-val", "data-class"):
            for status, n in run["data"][tool]["meta"]["counts"].items():
                self.assertEqual(items.get("%s.%s" % (tool, status), 0), n, (tool, status))
        # hardcoded は、画面に出る文字列とマジックナンバーだけを改善項目にする
        counts = run["data"]["hardcoded"]["meta"]["counts"]
        for status in ("ui", "magic"):
            self.assertEqual(items["hardcoded." + status], counts[status])
        self.assertEqual({i for i in items if i.startswith("hardcoded.")}, {"hardcoded.ui", "hardcoded.magic"})
        # nonnull は、「NonNull にできる」だけを改善項目にする
        self.assertEqual(items["nonnull.nonnull"], run["data"]["nonnull"]["meta"]["counts"]["nonnull"])
        self.assertNotIn("nonnull.review", items)
        self.assertIn("gson-models", run["data"])
        st = {s["id"]: s["count"] for s in run["data"]["stale-tests"]["meta"]["statuses"]}
        for status in ("broken", "suspect", "disabled"):
            self.assertEqual(items["stale-tests." + status], st[status])
        self.assertEqual(items["depgraph.cycles"], len(run["data"]["depgraph"]["cycles"]))
        return data

    def test_gson_items(self):
        """「確実」のクラスの注意だけを、注意の種類ごとに数える。"""
        def row(status, flags, variants=""):
            return {"status": status, "flags": flags, "file": "A.kt", "variants": variants}
        d = {"findings": [row("confirmed", ["null", "default"]), row("confirmed", ["null", "jsonnull"]),
                          row("review", ["null"]), row("annotated", ["noname"]), row("confirmed", ["shape"], "ビルド外")]}
        self.assertEqual({it["id"]: it["count"] for it in report.items_gson(d)},
                         {"gson-models.null": 2, "gson-models.shape": 0, "gson-models.noname": 0, "gson-models.default": 1})
        metric = [m for m in report.collect_metrics({"data": {"gson-models": d}}) if m["key"] == "gsonNull"]
        self.assertEqual(metric[0]["value"], 2)

    def test_consistency_with_tools(self):
        self.check_consistency(self.run1)
        data = self.check_consistency(self.vrun)
        # ビルド外のファイルは、改善項目にもホットスポットの上位にも出さない
        outside = "app/src/old/java/com/example/v/OldThing.kt"
        for it in data["items"]:
            self.assertNotIn(outside, [f["file"] for f in it["topFiles"]])
        self.assertTrue(all(f["variants"] != "ビルド外" for f in data["hotspots"]))

    # ------------------------------------------------------------ HTML

    def test_html_is_self_contained(self):
        _, page = self.make(self.run2)
        self.assertNotRegex(page, r"""(src|href)\s*=\s*["']?(https?:)?//""")
        self.assertNotIn("@import", page)
        self.assertNotIn("<script", page)
        for heading in ("1. 全体の要約", "2. 改善項目の一覧", "3. ホットスポットの上位", "@page"):
            self.assertIn(heading, page)
        # 担当者の名前は載せない
        self.assertNotIn("dev1", page)
        self.assertNotIn("dev2", page)

    def test_missing_tools(self):
        run = os.path.join(self.tmp, "partial")
        shutil.copytree(self.run1, run)
        summary = load(os.path.join(run, "summary.json"))
        for t in summary["tools"]:
            if t["key"] == "hotspots":
                t["status"] = "skipped"
                t["note"] = "git リポジトリではないため実行しませんでした。"
        with open(os.path.join(run, "summary.json"), "w", encoding="utf-8") as f:
            json.dump(summary, f)
        os.remove(os.path.join(run, "depgraph", "depgraph.json"))
        data, page = self.make(run, "--no-compare")
        missing = {m["key"]: m["reason"] for m in data["meta"]["missing"]}
        self.assertEqual(set(missing), {"hotspots", "depgraph"})
        self.assertFalse(any(it["boosted"] for it in data["items"]))
        self.assertNotIn("depgraph.cycles", [it["id"] for it in data["items"]])
        self.assertIn("ホットスポットの結果がありません", page)

    def test_csv(self):
        path = os.path.join(self.tmp, "items.csv")
        code, _ = report_main([self.run1, "-o", os.path.join(self.tmp, "c.html"), "--csv", path, "-q"])
        self.assertEqual(code, 0)
        with open(path, encoding="utf-8-sig") as f:
            lines = f.read().splitlines()
        self.assertEqual(lines[0].split(","), report.CSV_HEADER)
        self.assertEqual(len(lines) - 1, len(load(os.path.join(self.run1, "report.json"))["items"]))

    def test_large_run_is_fast(self):
        """数千件の検出がある結果でも数秒以内に作れる。"""
        run = os.path.join(self.tmp, "large")
        shutil.copytree(self.run1, run)
        path = os.path.join(run, "visibility", "visibility.json")
        d = load(path)
        base = d["findings"][0]
        d["findings"] = []
        for i in range(20000):
            f = copy.deepcopy(base)
            f["file"] = "app/src/main/java/p%d/F%d.kt" % (i % 50, i)
            f["status"], f["variants"] = "unused", ""
            d["findings"].append(f)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(d, f)
        t0 = time.time()
        data, _ = self.make(run, "--no-compare")
        self.assertLess(time.time() - t0, 5)
        self.assertEqual(next(it for it in data["items"] if it["id"] == "visibility.unused")["count"], 20000)


if __name__ == "__main__":
    unittest.main()
