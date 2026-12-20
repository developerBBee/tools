#!/usr/bin/env python3
"""
android-run-all のテスト。

android-hotspots/testdata/make_sample_repo.py で一時ディレクトリにダミーの git リポジトリを作り、
全ツールをまとめて実行して、出力の構成と前回との比較を確かめる。

    python3 test_run_all.py
"""
import contextlib
import io
import json
import os
import shutil
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "android-hotspots", "testdata"))

import run_all  # noqa: E402

CODESTYLE_SAMPLE = os.path.join(os.path.dirname(HERE), "android-codestyle", "testdata", "sample")
# ビルドフレーバーのあるサンプル（:app に free/paid × dev/prod × debug/staging/release）
FLAVOR_SAMPLE = os.path.join(os.path.dirname(HERE), "android-mermaid", "testdata", "sample")
import make_sample_repo as sample  # noqa: E402


def quiet_main(argv):
    with contextlib.redirect_stdout(io.StringIO()) as out:
        code = run_all.main(argv)
    return code, out.getvalue()


class RunAllTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="run-all-test-")
        sample.make(os.path.join(cls.tmp, "repo"))
        cls.project = os.path.join(cls.tmp, "repo", "android")
        # android-codestyle 用に、そのツールのサンプルのコードスタイル設定を置く
        shutil.copytree(os.path.join(CODESTYLE_SAMPLE, ".idea", "codeStyles"),
                        os.path.join(cls.project, ".idea", "codeStyles"))
        cls.out = os.path.join(cls.tmp, "out")

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def runs(self, name):
        d = os.path.join(self.out, name)
        return sorted(n for n in os.listdir(d) if run_all.RUN_DIR_RE.match(n))

    def test_01_all_tools(self):
        code, _ = quiet_main([self.project, "--output-root", self.out, "-q"])
        self.assertEqual(code, 0)
        runs = self.runs("android")
        self.assertEqual(len(runs), 1)
        run_dir = os.path.join(self.out, "android", runs[0])
        self.assertTrue(os.path.isfile(os.path.join(run_dir, "index.html")))
        with open(os.path.join(run_dir, "summary.json"), encoding="utf-8") as f:
            summary = json.load(f)
        self.assertEqual([t["key"] for t in summary["tools"]], run_all.TOOL_KEYS)
        for t in summary["tools"]:
            self.assertEqual(t["status"], "ok", t)
            self.assertIn(t["main"], t["files"], t["key"])
            self.assertTrue(os.path.isfile(os.path.join(run_dir, t["key"], "run.log")))
        hot = next(t for t in summary["tools"] if t["key"] == "hotspots")
        self.assertIn("--metrics", hot["command"])
        self.assertNotIn("--compare", next(t for t in summary["tools"] if t["key"] == "code-metrics")["command"])
        # 最後に android-report で印刷向けのレポートを作り、index.html からリンクする
        self.assertEqual(summary["report"]["status"], "ok")
        self.assertEqual(summary["report"]["files"], ["report.html", "report.json", "report-items.csv"])
        self.assertTrue(os.path.isfile(os.path.join(run_dir, "report.log")))
        with open(os.path.join(run_dir, "index.html"), encoding="utf-8") as f:
            self.assertIn('href="report.html"', f.read())

    def test_02_compare_with_previous(self):
        code, _ = quiet_main([self.project, "--output-root", self.out, "-q",
                              "--only", "code-metrics,deprecation-scan"])
        self.assertEqual(code, 0)
        runs = self.runs("android")
        self.assertEqual(len(runs), 2)
        with open(os.path.join(self.out, "android", runs[-1], "summary.json"), encoding="utf-8") as f:
            summary = json.load(f)
        for t in summary["tools"]:
            self.assertEqual(t["compare"].split("/")[1], runs[0])
            self.assertIn("--compare", t["command"])

    def test_03_no_compare(self):
        _, _ = quiet_main([self.project, "--output-root", self.out, "-q", "--only", "code-metrics", "--no-compare"])
        with open(os.path.join(self.out, "android", self.runs("android")[-1], "summary.json"), encoding="utf-8") as f:
            summary = json.load(f)
        self.assertNotIn("--compare", summary["tools"][0]["command"])

    def test_no_report(self):
        code, _ = quiet_main([self.project, "--output-root", self.out, "-q", "--name", "NoReport",
                              "--only", "code-metrics", "--no-report"])
        self.assertEqual(code, 0)
        run_dir = os.path.join(self.out, "NoReport", self.runs("NoReport")[-1])
        self.assertFalse(os.path.exists(os.path.join(run_dir, "report.html")))
        with open(os.path.join(run_dir, "summary.json"), encoding="utf-8") as f:
            self.assertNotIn("report", json.load(f))

    def test_report_failure_exit_code(self):
        saved = run_all.REPORT_SCRIPT
        run_all.REPORT_SCRIPT = os.path.join(self.tmp, "no-such-report.py")
        try:
            code, _ = quiet_main([self.project, "--output-root", self.out, "-q", "--name", "BadReport",
                                  "--only", "code-metrics"])
        finally:
            run_all.REPORT_SCRIPT = saved
        self.assertEqual(code, 1)
        run_dir = os.path.join(self.out, "BadReport", self.runs("BadReport")[-1])
        with open(os.path.join(run_dir, "summary.json"), encoding="utf-8") as f:
            self.assertEqual(json.load(f)["report"]["status"], "failed")
        with open(os.path.join(run_dir, "index.html"), encoding="utf-8") as f:
            self.assertIn("report.log", f.read())

    def test_non_git_skips_hotspots_and_failure_exit_code(self):
        nogit = os.path.join(self.tmp, "nogit")
        shutil.copytree(self.project, nogit, ignore=shutil.ignore_patterns(".git"))
        code, _ = quiet_main([nogit, "--output-root", self.out, "-q", "--name", "My App",
                              "--only", "ui-files,hotspots", "--args", "ui-files=--no-such-option"])
        self.assertEqual(code, 1)
        run_dir = os.path.join(self.out, "My_App", self.runs("My_App")[-1])
        with open(os.path.join(run_dir, "summary.json"), encoding="utf-8") as f:
            status = {t["key"]: t["status"] for t in json.load(f)["tools"]}
        self.assertEqual(status, {"ui-files": "failed", "hotspots": "skipped"})

    def test_dry_run_writes_nothing(self):
        out = os.path.join(self.tmp, "dry")
        code, printed = quiet_main([self.project, "--output-root", out, "-n", "--exclude-tests",
                                    "--only", "code-metrics,depgraph"])
        self.assertEqual(code, 0)
        self.assertFalse(os.path.exists(out))
        lines = [l for l in printed.splitlines() if "code_metrics.py" in l or "depgraph.py" in l]
        self.assertEqual(len(lines), 2)
        self.assertIn("--exclude-tests", lines[0])
        self.assertNotIn("--exclude-tests", lines[1])  # depgraph は既定でテストを含めない

    def test_codestyle_skipped_without_settings(self):
        nostyle = os.path.join(self.tmp, "nostyle")
        shutil.copytree(self.project, nostyle, ignore=shutil.ignore_patterns(".git", ".idea"))
        code, _ = quiet_main([nostyle, "--output-root", self.out, "-q", "--only", "codestyle"])
        self.assertEqual(code, 0)
        with open(os.path.join(self.out, "nostyle", self.runs("nostyle")[-1], "summary.json"), encoding="utf-8") as f:
            entry = json.load(f)["tools"][0]
        self.assertEqual(entry["status"], "skipped")
        self.assertIn(".idea/codeStyles", entry["note"])

    def test_codestyle_does_not_get_exclude(self):
        code, printed = quiet_main([self.project, "--output-root", os.path.join(self.tmp, "dry2"), "-n",
                                    "--exclude", "legacy/*", "--only", "codestyle,ui-files"])
        self.assertEqual(code, 0)
        style = next(l for l in printed.splitlines() if "codestyle.py" in l)
        ui = next(l for l in printed.splitlines() if "ui_files.py" in l)
        self.assertNotIn("--exclude", style)
        self.assertIn("--exclude", ui)

    def test_unknown_tool_name(self):
        with self.assertRaises(SystemExit):
            quiet_main([self.project, "--only", "nope"])

    def test_list_variants(self):
        code, printed = quiet_main([FLAVOR_SAMPLE, "--list-variants"])
        self.assertEqual(code, 0)
        self.assertIn(":app: freeDevDebug, freeDevRelease", printed)
        self.assertIn(":core: debug, release", printed)
        self.assertIn("既定: freeDevDebug", printed)

    def mermaid_line(self, argv):
        code, printed = quiet_main([FLAVOR_SAMPLE, "--output-root", os.path.join(self.tmp, "dry-v"), "-n"] + argv)
        self.assertEqual(code, 0)
        lines = printed.splitlines()
        # バリアントに対応していないツールには渡さない
        for t in run_all.TOOLS:
            if not t.get("variant"):
                for l in lines:
                    if t["script"] in l:
                        self.assertNotIn("--variant", l)
        return next(l for l in lines if "mermaid_diagrams.py" in l)

    def test_variant_is_passed_to_mermaid_only(self):
        self.assertTrue(self.mermaid_line(["--variant", "paidProdRelease"]).endswith("--variant paidProdRelease"))

    def unused_line(self, argv, only="mermaid,unused-resources"):
        code, printed = quiet_main([FLAVOR_SAMPLE, "--output-root", os.path.join(self.tmp, "dry-u"), "-n",
                                    "--only", only] + argv)
        self.assertEqual(code, 0)
        return next(l for l in printed.splitlines() if "unused_resources.py" in l)

    def test_unused_resources_gets_only_explicit_variant(self):
        # 既定（一覧から選んだ・既定のバリアント）は mermaid だけに渡し、unused-resources はすべてのバリアントで判定する
        self.assertNotIn("--variant", self.unused_line([]))
        self.assertTrue(self.unused_line(["--variant", "paidProdRelease"]).endswith("--variant paidProdRelease"))
        self.assertTrue(self.unused_line(["--variant", "paidProdRelease"], only="unused-resources")
                        .endswith("--variant paidProdRelease"))
        self.assertNotIn("--variant", self.unused_line([], only="unused-resources"))

    def test_ui_files_gets_only_explicit_variant(self):
        code, printed = quiet_main([FLAVOR_SAMPLE, "--output-root", os.path.join(self.tmp, "dry-ui"), "-n",
                                    "--only", "mermaid,ui-files"])
        self.assertEqual(code, 0)
        self.assertNotIn("--variant", next(l for l in printed.splitlines() if "ui_files.py" in l))
        code, printed = quiet_main([FLAVOR_SAMPLE, "--output-root", os.path.join(self.tmp, "dry-ui"), "-n",
                                    "--only", "ui-files", "--variant", "paidProdRelease"])
        self.assertEqual(code, 0)
        self.assertTrue(next(l for l in printed.splitlines() if "ui_files.py" in l).endswith("--variant paidProdRelease"))

    def test_stale_tests_gets_only_explicit_variant(self):
        code, printed = quiet_main([FLAVOR_SAMPLE, "--output-root", os.path.join(self.tmp, "dry-st"), "-n",
                                    "--only", "stale-tests"])
        self.assertEqual(code, 0)
        self.assertNotIn("--variant", next(l for l in printed.splitlines() if "stale_tests.py" in l))
        code, printed = quiet_main([FLAVOR_SAMPLE, "--output-root", os.path.join(self.tmp, "dry-st"), "-n",
                                    "--only", "stale-tests", "--variant", "paidProdRelease"])
        self.assertEqual(code, 0)
        self.assertTrue(next(l for l in printed.splitlines() if "stale_tests.py" in l).endswith("--variant paidProdRelease"))

    def test_depgraph_gets_only_explicit_variant(self):
        code, printed = quiet_main([FLAVOR_SAMPLE, "--output-root", os.path.join(self.tmp, "dry-dg"), "-n",
                                    "--only", "depgraph"])
        self.assertEqual(code, 0)
        self.assertNotIn("--variant", next(l for l in printed.splitlines() if "depgraph.py" in l))
        code, printed = quiet_main([FLAVOR_SAMPLE, "--output-root", os.path.join(self.tmp, "dry-dg"), "-n",
                                    "--only", "depgraph", "--variant", "paidProdRelease"])
        self.assertEqual(code, 0)
        self.assertTrue(next(l for l in printed.splitlines() if "depgraph.py" in l).endswith("--variant paidProdRelease"))

    def test_code_metrics_gets_only_explicit_variant(self):
        code, printed = quiet_main([FLAVOR_SAMPLE, "--output-root", os.path.join(self.tmp, "dry-cm"), "-n",
                                    "--only", "code-metrics"])
        self.assertEqual(code, 0)
        self.assertNotIn("--variant", next(l for l in printed.splitlines() if "code_metrics.py" in l))
        code, printed = quiet_main([FLAVOR_SAMPLE, "--output-root", os.path.join(self.tmp, "dry-cm"), "-n",
                                    "--only", "code-metrics", "--variant", "paidProdRelease"])
        self.assertEqual(code, 0)
        self.assertIn("--variant paidProdRelease", next(l for l in printed.splitlines() if "code_metrics.py" in l))

    def test_variant_default_without_terminal(self):
        # 端末から実行していない（テスト）ので、一覧から選ばせずに最初の debug のバリアントを使う
        self.assertTrue(self.mermaid_line([]).endswith("--variant freeDevDebug"))

    def test_variant_given_by_args_is_kept(self):
        line = self.mermaid_line(["--args", "mermaid=--variant paidDevDebug"])
        self.assertEqual(line.count("--variant"), 1)
        self.assertTrue(line.endswith("--variant paidDevDebug"))

    def test_unknown_variant(self):
        with self.assertRaises(SystemExit) as cm:
            quiet_main([FLAVOR_SAMPLE, "-n", "--only", "mermaid", "--variant", "nope"])
        self.assertEqual(cm.exception.code, 2)   # 引数の誤り

    def test_ask_variant(self):
        answers = iter(["99", "nope", "3"])
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(run_all.ask_variant(["a", "b", "c"], "b", input_fn=lambda p: next(answers)), "c")
            self.assertEqual(run_all.ask_variant(["a", "b", "c"], "b", input_fn=lambda p: ""), "b")
            self.assertEqual(run_all.ask_variant(["a", "b", "c"], "b", input_fn=lambda p: "a"), "a")

    def test_variant_in_summary(self):
        out = os.path.join(self.tmp, "variant-out")
        code, _ = quiet_main([FLAVOR_SAMPLE, "--output-root", out, "-q", "--only", "mermaid",
                              "--variant", "paidDevDebug"])
        self.assertEqual(code, 0)
        run_dir = os.path.join(out, "sample", os.listdir(os.path.join(out, "sample"))[0])
        with open(os.path.join(run_dir, "summary.json"), encoding="utf-8") as f:
            summary = json.load(f)
        self.assertEqual(summary["variant"], "paidDevDebug")
        self.assertEqual(summary["tools"][0]["variant"], "バリアント paidDevDebug")
        with open(os.path.join(run_dir, "index.html"), encoding="utf-8") as f:
            page = f.read()
        self.assertIn("<code>paidDevDebug</code>", page)
        self.assertIn("解析範囲: バリアント paidDevDebug", page)

    def test_variant_scope(self):
        tools = {t["key"]: t for t in run_all.TOOLS}
        self.assertEqual(run_all.variant_scope(tools["unused-resources"], ["x"]),
                         "すべてのバリアント（それぞれ判定して合わせる）")
        # バリアントに対応していないツール（名指しにすると、そのツールを改修するたびに壊れる）
        for t in run_all.TOOLS:
            if not t.get("variant") and t.get("exclude", True):
                self.assertEqual(run_all.variant_scope(t, ["x"]), "バリアントを区別しない（すべてのソースセット）")
        self.assertIn("ビルド外の検出は件数に含めず", run_all.variant_scope(tools["deprecation-scan"], ["x"]))
        self.assertIn("順位の最後", run_all.variant_scope(tools["hotspots"], ["x"]))
        self.assertIn("ビルド外のファイルは合計に含めず", run_all.variant_scope(tools["code-metrics"], ["x"]))
        self.assertIn("循環はバリアントごと", run_all.variant_scope(tools["depgraph"], ["x"]))
        self.assertIsNone(run_all.variant_scope(tools["codestyle"], ["x"]))
        self.assertIn("印を付ける", run_all.variant_scope(tools["ui-files"], ["x"]))
        self.assertEqual(run_all.variant_scope(tools["mermaid"], ["x", "--variant", "a"]), "バリアント a")

    def test_safe_name(self):
        self.assertEqual(run_all.safe_name("My App/../x"), "My_App_.._x")
        self.assertEqual(run_all.safe_name("..."), "project")


if __name__ == "__main__":
    unittest.main()
