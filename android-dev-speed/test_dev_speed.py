#!/usr/bin/env python3
"""android-dev-speed のテスト（標準ライブラリだけ）。ダミーの git リポジトリを一時ディレクトリに作る。"""
import contextlib
import csv
import io
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "testdata"))
import dev_speed as ds  # noqa: E402
import make_sample_repo  # noqa: E402


def setUpModule():
    global TMP, REPO, ROOT, REFORMAT, OLD_TZ
    OLD_TZ = os.environ.get("TZ")
    os.environ["TZ"] = "Asia/Tokyo"     # 期間の区切りをそろえる
    if hasattr(time, "tzset"):
        time.tzset()
    TMP = tempfile.TemporaryDirectory()
    REPO = os.path.join(TMP.name, "repo")
    REFORMAT = make_sample_repo.make(REPO)
    ROOT = os.path.join(REPO, "android")


def tearDownModule():
    TMP.cleanup()
    os.environ.pop("TZ")
    if OLD_TZ is not None:
        os.environ["TZ"] = OLD_TZ
    if hasattr(time, "tzset"):
        time.tzset()


def scan(**kw):
    kw.setdefault("until", "2026-03-10")
    kw.setdefault("verbose", False)
    return ds.run_scan(kw.pop("root", ROOT), **kw)


def run_main(*args):
    err, out = io.StringIO(), io.StringIO()
    with contextlib.redirect_stderr(err), contextlib.redirect_stdout(out):
        code = ds.main(list(args))
    return code, out.getvalue(), err.getvalue()


def months(data):
    return {p["key"]: p for p in data["units"]["month"]["periods"]}


class MetricsTest(unittest.TestCase):
    def setUp(self):
        self.data = scan()
        self.m = months(self.data)

    def test_period_range(self):
        self.assertEqual(list(self.m), ["2025-12", "2026-01", "2026-02", "2026-03"])   # 履歴の始まりの月から
        self.assertEqual([p["partial"] for p in self.m.values()], [False, False, False, True])

    def test_commits(self):
        self.assertEqual([p["commits"] for p in self.m.values()], [1, 5, 5, 1])
        self.assertEqual((self.m["2026-01"]["added"], self.m["2026-01"]["files"], self.m["2026-01"]["authors"]), (36, 5, 2))
        self.assertEqual(self.m["2026-02"]["added"], 1005)      # README.md の 3 行は拡張子の対象外
        self.assertEqual(self.data["meta"]["counts"]["outsideCommits"], 3)     # server/ 2 件と build/ 1 件

    def test_merge_days(self):
        jan = self.m["2026-01"]
        self.assertEqual((jan["merges"], jan["direct"]), (2, 2))
        self.assertEqual(jan["mergeDays"], {"n": 2, "median": 7.0, "p75": 8.5})      # 4 日と 10 日
        feb = self.m["2026-02"]
        self.assertEqual((feb["merges"], feb["mergeDays"]["median"]), (1, 0.0))
        self.assertEqual(self.data["meta"]["counts"]["syncMerges"], 1)                # release/1.2
        self.assertEqual([h["count"] for h in self.data["mergeHistogram"]], [1, 0, 1, 1, 0, 0])

    def test_long_branch_pattern(self):
        feb = months(scan(long_branch_pattern=""))["2026-02"]
        self.assertEqual((feb["merges"], feb["mergeDays"]["median"]), (2, 0.5))

    def test_releases(self):
        rel = self.data["releases"]
        self.assertEqual([r["date"] for r in rel], ["2026-02-20", "2026-01-26", "2025-12-01"])
        self.assertEqual(sorted(rel[1]["tags"]), ["1.1.0-100", "v1.1.0"])
        self.assertEqual(rel[1]["days"], {"n": 5, "median": 16.0, "p75": 19.0})     # 21, 19, 16, 14, 1
        self.assertEqual(rel[0]["days"], {"n": 5, "median": 9.0, "p75": 11.0})      # 17, 11, 9, 7, 6
        self.assertTrue(rel[2]["first"])
        self.assertEqual(rel[2]["days"]["n"], 0)
        self.assertEqual(self.data["meta"]["counts"]["otherTags"], 1)               # v1.3.0-rc1

    def test_release_uses_commits_before_since(self):
        # 期間の前のコミットも、期間内のリリースの日数には入る
        d = scan(since="2026-02-15")
        self.assertEqual(d["total"]["releaseDays"]["n"], 5)
        self.assertEqual(d["total"]["commits"], 1)

    def test_fix_and_revert(self):
        feb = self.m["2026-02"]
        self.assertEqual((feb["fixes"], feb["reverts"], feb["fixRate"]), (1, 1, 20.0))
        self.assertIsNone(self.data["units"]["week"]["periods"][1]["fixRate"])     # コミットのない週
        self.assertEqual(scan(fix_pattern="")["total"]["fixes"], 0)

    def test_windows(self):
        w = self.data["units"]["month"]["windows"]
        self.assertEqual((w["recent"]["from"], w["recent"]["to"], w["recent"]["commits"]), ("2025-12", "2026-02", 11))
        self.assertEqual(w["recent"]["mergeDays"]["median"], 4.0)       # 0, 4, 10 から求め直す
        self.assertIsNone(w["previous"])

    def test_units_have_same_total(self):
        for d in (self.data, scan(since="2026-01-07", until="2026-02-12")):
            for unit in ds.UNITS:
                for k in ("commits", "added", "merges", "direct", "releases", "fixes"):
                    self.assertEqual(sum(p[k] for p in d["units"][unit]["periods"]), d["total"][k], (unit, k))

    def test_exclusions(self):
        d = scan(exclude_author=r"\[bot\]$", ignore_revs=[REFORMAT[:8]])
        self.assertEqual((d["total"]["commits"], months(d)["2026-02"]["added"]), (10, 4))
        self.assertEqual(scan(excludes=["*/res/*"])["total"]["commits"], 11)

    def test_whole_repo(self):
        d = scan(root=REPO)
        self.assertEqual((d["total"]["merges"], d["total"]["commits"]), (4, 15 - 1))   # server-only が入る。build/ は数えない

    def test_since_until_day_boundary(self):
        d = scan(since="2026-01-05", until="2026-01-05")
        self.assertEqual(d["total"]["commits"], 1)

    def test_no_names_in_output(self):
        text = json.dumps(self.data, ensure_ascii=False)
        for name in ("Alice", "Bob", "dep[bot]", "@example.com"):
            self.assertNotIn(name, text)


class HelperTest(unittest.TestCase):
    def test_tag_pattern(self):
        r = re.compile(ds.DEFAULT_TAG_PATTERN)
        for t in ("1.2", "v1.2.3", "V1.2.3", "release-1.2.3", "release/1.2.3", "app/v1.2.3", "v1.2.3+45", "1.2.3-45"):
            self.assertTrue(r.search(t), t)
        for t in ("v1.2.3-rc1", "1.2.3-beta", "nightly", "v1", "build-2026", "v1.2.0-SNAPSHOT"):
            self.assertFalse(r.search(t), t)

    def test_source_branch(self):
        for subject, name in (("Merge pull request #12 from owner/feature/a", "feature/a"),
                              ("Merge branch 'develop' into 'main'", "develop"),
                              ("Merge branch 'main' of github.com:o/r", "main"),
                              ("Merge remote-tracking branch 'origin/main' into x", "main"),
                              ("Merged in feature/b (pull request #3)", "feature/b"), ("ログイン画面を追加", None)):
            self.assertEqual(ds.source_branch(subject), name)

    def test_percentile(self):
        self.assertEqual(ds.stat([]), {"n": 0, "median": None, "p75": None})
        self.assertEqual(ds.stat([4, 1, 3, 2]), {"n": 4, "median": 2.5, "p75": 3.25})

    def test_periods(self):
        w = ds.make_periods("week", ds.midnight(ds.datetime.date(2026, 1, 1)), ds.midnight(ds.datetime.date(2026, 1, 12)))
        self.assertEqual([(p["key"], p["partial"]) for p in w], [("2025-12-29", True), ("2026-01-05", False)])


class CliTest(unittest.TestCase):
    def setUp(self):
        self.out = tempfile.TemporaryDirectory()
        self.addCleanup(self.out.cleanup)

    def p(self, name):
        return os.path.join(self.out.name, name)

    def test_outputs(self):
        code, out, _ = run_main(ROOT, "--until", "2026-03-10", "-o", self.p("a.html"), "--json", self.p("a.json"),
                                "--csv", self.p("a.csv"), "--csv-releases", self.p("r.csv"), "--title", "</script><!--")
        self.assertEqual(code, 0)
        self.assertIn("4.0 日（3 件の中央値）", out)
        with open(self.p("a.json"), encoding="utf-8") as f:
            data = json.load(f)
        self.assertEqual(data["meta"]["tool"], "android-dev-speed")
        with open(self.p("a.html"), encoding="utf-8") as f:
            page = f.read()
        self.assertEqual(page.count("</script>"), 1)
        self.assertNotRegex(page, r"(src|href)=[\"']https?:")
        # HTML のデータは JSON と同じ
        blob = re.search(r"^const D = (.*);$", page, re.M).group(1).replace("<\\!--", "<!--")
        self.assertEqual(json.loads(blob), data)
        with open(self.p("a.csv"), encoding="utf-8-sig", newline="") as f:
            rows = list(csv.reader(f))
        self.assertEqual([r[0] for r in rows], ["期間", "2025-12", "2026-01", "2026-02", "2026-03"])
        self.assertEqual(rows[2][11], "7.0")
        self.assertTrue(all(len(r) == len(rows[0]) for r in rows))

    def test_usage_errors(self):
        for args in (["/no/such/dir"], [ROOT, "--branch", "nope"], [ROOT, "--branch=--all"], [ROOT, "--tag-pattern", "("],
                     [ROOT, "--since", "2026-13-01"], [ROOT, "--since", "2026-02-01", "--until", "2026-01-01"],
                     [ROOT, "--ignore-revs-file", "/no/such/file"]):
            code, _, err = run_main(*args, "-q", "-o", self.p("x.html"))
            self.assertEqual((code, err[:5]), (2, "エラー: "), args)
        self.assertFalse(os.path.exists(self.p("x.html")))

    def test_not_git_and_empty(self):
        code, _, err = run_main(self.out.name, "-q", "-o", self.p("x.html"))
        self.assertEqual((code, err[:5]), (1, "エラー: "))
        subprocess.run(["git", "init", "-q", self.p("e")], check=True)
        code, _, err = run_main(self.p("e"), "-q", "-o", self.p("x.html"))
        self.assertEqual(code, 1)
        self.assertIn("コミットがありません", err)

    def test_warnings(self):
        r = make_sample_repo.Repo(self.p("w"))
        r.commit("2026-01-01", "a", "a.kt")
        r.run("checkout", "-q", "-b", "feature/x")
        w = " ".join(ds.run_scan(self.p("w"), verbose=False, until="2026-01-31")["meta"]["warnings"])
        for text in ("feature/x", "マージコミットがない", "タグがない"):
            self.assertIn(text, w)
        w = ds.run_scan(self.p("w"), verbose=False, since="2026-02-01", until="2026-02-02", branch="main")["meta"]["warnings"]
        self.assertIn("対象のコミットがありません", w[0])

    def test_shallow(self):
        subprocess.run(["git", "clone", "-q", "--depth", "3", "file://" + REPO, self.p("s")], check=True,
                       stderr=subprocess.DEVNULL)
        self.assertIn("浅いクローン", scan(root=self.p("s"))["meta"]["warnings"][0])


if __name__ == "__main__":
    unittest.main()
