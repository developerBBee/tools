#!/usr/bin/env python3
"""
android-hotspots のテスト（標準ライブラリの unittest のみ）。

    python3 -m unittest -v test_hotspots.py

testdata/make_sample_repo.py で一時ディレクトリにダミーの git リポジトリを作り、集計結果を確かめる。
git コマンドが必要です。
"""
import csv
import io
import json
import os
import shutil
import sys
import tempfile
import unittest
from contextlib import redirect_stderr

import hotspots as hs

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "testdata"))
import make_sample_repo as sample  # noqa: E402

MAIN = "app/src/main/java/com/example/MainActivity.kt"
TEST = "app/src/test/java/com/example/MainActivityTest.kt"
REPO = "app/src/main/java/com/example/UserRepository.kt"
API = "core/src/main/java/com/example/core/UserApi.kt"
LEGACY = "app/src/main/java/com/example/util/LegacyHelper.java"
STABLE = "core/src/main/java/com/example/core/Stable.kt"
SINCE = "2026-01-01"


def scan(root, **kw):
    kw.setdefault("since", SINCE)
    with redirect_stderr(io.StringIO()):
        return hs.run_scan(root, verbose=False, **kw)


def by_path(data):
    return {f["path"]: f for f in data["files"]}


def coupling_pairs(data):
    files = data["files"]
    return {(files[c["a"]]["path"], files[c["b"]]["path"]): c for c in data["couplings"]}


@unittest.skipUnless(shutil.which("git"), "git コマンドがありません")
class SampleRepoTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="hotspots-test-")
        cls.formatting = sample.make(cls.tmp)
        cls.root = os.path.join(cls.tmp, "android")
        cls.data = scan(cls.root)
        cls.files = by_path(cls.data)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def test_target_files(self):
        # 生成物（build/）とプロジェクトの外（server/）、名前を変える前のパスは含まない
        self.assertEqual(sorted(self.files), sorted([MAIN, TEST, REPO, API, LEGACY, STABLE]))

    def test_revisions(self):
        expect = {MAIN: 9, TEST: 6, REPO: 7, API: 7, LEGACY: 4, STABLE: 1}
        self.assertEqual({p: f["revisions"] for p, f in self.files.items()}, expect)

    def test_since_all_includes_old_commits(self):
        files = by_path(scan(self.root, since=""))
        self.assertEqual(files[STABLE]["revisions"], 2)
        self.assertEqual(files[MAIN]["revisions"], 9)

    def test_until(self):
        files = by_path(scan(self.root, until="2026-01-31"))
        self.assertEqual(files[MAIN]["revisions"], 5)
        self.assertEqual(files[REPO]["revisions"], 1)

    def test_rename_is_followed(self):
        f = self.files[LEGACY]
        self.assertEqual(f["authors"], 3)
        self.assertEqual(f["mainAuthor"], self.data["authors"].index("Carol"))
        self.assertEqual(f["fixes"], 1)  # "Bug fix in helper"

    def test_authors_and_fixes(self):
        f = self.files[MAIN]
        self.assertEqual(f["authors"], 2)
        self.assertEqual(self.data["authors"][f["mainAuthor"]], "Alice")
        self.assertEqual(f["mainAuthorShare"], 66.7)
        self.assertEqual(f["fixes"], 3)

    def test_fix_pattern_custom(self):
        files = by_path(scan(self.root, fix_pattern=r"^Sync"))
        self.assertEqual(files[REPO]["fixes"], 5)
        self.assertEqual(files[MAIN]["fixes"], 0)
        files = by_path(scan(self.root, fix_pattern=""))
        self.assertEqual(files[MAIN]["fixes"], 0)

    def test_score_uses_code_lines_without_metrics(self):
        self.assertEqual(self.data["meta"]["complexity"], "lines")
        f = self.files[MAIN]
        self.assertEqual(f["complexity"], f["code"])
        self.assertEqual(f["score"], 9 * f["code"])
        self.assertEqual(f["rank"], 1)
        self.assertEqual(f["scoreNorm"], 100.0)
        ranks = sorted(f["rank"] for f in self.data["files"])
        self.assertEqual(ranks, list(range(1, len(ranks) + 1)))

    def test_ignore_revs(self):
        data = scan(self.root, ignore_revs={self.formatting[:10]})
        files = by_path(data)
        self.assertEqual(files[MAIN]["revisions"], 8)
        self.assertEqual(files[STABLE]["revisions"], 0)
        self.assertEqual(files[STABLE]["score"], 0)
        self.assertTrue(any("--ignore-revs-file" in w for w in data["meta"]["warnings"]))

    def test_couplings(self):
        pairs = coupling_pairs(self.data)
        c = pairs[(REPO, API)] if (REPO, API) in pairs else pairs[(API, REPO)]
        self.assertEqual(c["shared"], 7)
        self.assertEqual(c["degree"], 100.0)
        self.assertFalse(c["sameModule"])
        self.assertFalse(c["withTest"])
        t = pairs[(MAIN, TEST)]
        self.assertEqual(t["shared"], 6)
        self.assertEqual(t["degree"], 80.0)  # 6 / ((9 + 6) / 2)
        self.assertTrue(t["withTest"])

    def test_coupling_thresholds(self):
        self.assertEqual(scan(self.root, min_shared=7)["couplings"].__len__(), 1)
        self.assertEqual(len(scan(self.root, min_coupling=90)["couplings"]), 1)
        # 一括の変更を 5 ファイル以下にすると、整形のコミット（6 ファイル）は結合に数えない
        pairs = coupling_pairs(scan(self.root, max_changeset=5))
        c = pairs.get((REPO, API)) or pairs.get((API, REPO))
        self.assertEqual(c["shared"], 6)

    def test_exclude_tests_and_globs(self):
        files = by_path(scan(self.root, include_tests=False))
        self.assertNotIn(TEST, files)
        files = by_path(scan(self.root, excludes=["core/*"]))
        self.assertNotIn(API, files)
        self.assertNotIn(STABLE, files)
        self.assertIn(MAIN, files)

    def test_ext(self):
        files = by_path(scan(self.root, exts=["java"]))
        self.assertEqual(list(files), [LEGACY])

    def test_modules(self):
        mods = self.data["modules"]
        self.assertEqual(mods[self.files[MAIN]["module"]], ":app")
        self.assertEqual(mods[self.files[API]["module"]], ":core")

    def test_anonymize(self):
        data = scan(self.root, anonymize=True)
        self.assertEqual(sorted(data["authors"]), ["開発者 1", "開発者 2", "開発者 3"])
        joined = json.dumps(hs.html_data(data), ensure_ascii=False)
        for name in ("Alice", "Bob", "Carol"):
            self.assertNotIn('"%s"' % name, joined)

    def test_metrics_json(self):
        metrics = {"meta": {"tool": "android-code-metrics", "generated": "2026-12-01 10:00"},
                   "files": [{"file": MAIN, "code": 100, "sumComplexity": 50, "maxComplexity": 12},
                             {"file": STABLE, "code": 200, "sumComplexity": 300, "maxComplexity": 3}]}
        path = os.path.join(self.tmp, "metrics.json")
        with open(path, "w", encoding="utf-8") as f:
            json.dump(metrics, f)
        data = scan(self.root, metrics_path=path)
        files = by_path(data)
        self.assertEqual(data["meta"]["complexity"], "sum")
        self.assertEqual(files[MAIN]["complexity"], 50)
        self.assertEqual(files[MAIN]["code"], 100)
        self.assertEqual(files[MAIN]["score"], 450)
        self.assertEqual(files[STABLE]["score"], 300)
        self.assertIsNone(files[REPO]["complexity"])
        self.assertEqual(files[REPO]["score"], 0)
        self.assertTrue(any("--metrics" in w for w in data["meta"]["warnings"]))
        files = by_path(scan(self.root, metrics_path=path, complexity="max"))
        self.assertEqual(files[MAIN]["complexity"], 12)

    def test_metrics_wrong_tool(self):
        path = os.path.join(self.tmp, "other.json")
        with open(path, "w", encoding="utf-8") as f:
            json.dump({"meta": {"tool": "something"}}, f)
        with self.assertRaises(ValueError):
            scan(self.root, metrics_path=path)
        with self.assertRaises(ValueError):
            scan(self.root, complexity="sum")

    def test_not_git_repo(self):
        d = tempfile.mkdtemp(prefix="hotspots-nogit-")
        try:
            with self.assertRaises(hs.GitError):
                scan(d)
        finally:
            shutil.rmtree(d, ignore_errors=True)

    def test_cli_outputs(self):
        out = os.path.join(self.tmp, "out")
        os.makedirs(out, exist_ok=True)
        html, js, c1, c2 = (os.path.join(out, n) for n in ("h.html", "h.json", "f.csv", "c.csv"))
        ignore = os.path.join(out, "ignore-revs")
        with open(ignore, "w") as f:
            f.write("# formatting\n%s\n" % self.formatting)
        err = io.StringIO()
        with redirect_stderr(err):
            rc = hs.main([self.root, "-o", html, "--json", js, "--csv", c1, "--csv-coupling", c2,
                          "--since", SINCE, "--ignore-revs-file", ignore, "--min-shared", "3"])
        self.assertEqual(rc, 0)
        self.assertIn("ホットスポット", err.getvalue())
        with open(html, encoding="utf-8") as f:
            text = f.read()
        self.assertNotIn("/*__HOTSPOTS_DATA__*/null", text)
        self.assertNotRegex(text, r"(src|href)=[\"']https?:")
        with open(js, encoding="utf-8") as f:
            j = json.load(f)
        self.assertEqual(j["meta"]["tool"], "android-hotspots")
        self.assertEqual(j["files"][0]["file"], MAIN)
        self.assertEqual(j["files"][0]["revisions"], 8)
        with open(c1, encoding="utf-8-sig") as f:
            rows = list(csv.DictReader(f))
        self.assertEqual(len(rows), 6)
        self.assertEqual(rows[0]["mainAuthor"], "Alice")
        with open(c2, encoding="utf-8-sig") as f:
            rows = list(csv.DictReader(f))
        self.assertTrue(any(r["withTest"] == "1" for r in rows))

    def test_cli_since_all(self):
        out = os.path.join(self.tmp, "all.json")
        with redirect_stderr(io.StringIO()):
            rc = hs.main([self.root, "-o", os.path.join(self.tmp, "all.html"), "--json", out, "--since", "all", "-q"])
        self.assertEqual(rc, 0)
        with open(out, encoding="utf-8") as f:
            j = json.load(f)
        self.assertEqual(j["meta"]["since"], "")
        self.assertEqual({r["file"]: r["revisions"] for r in j["files"]}[STABLE], 2)


class ParseTest(unittest.TestCase):
    def test_parse_log(self):
        out = ("\x1eaaa\x1fAlice\x1f100\x1ffix: x\0\n3\t1\tsrc/A.kt\0-\t-\timg.png\0"
               "\x1ebbb\x1fBob\x1f50\x1fmove\0\n0\t0\t\0src/Old.kt\0src/A.kt\0")
        commits = hs.parse_log(out)
        self.assertEqual(len(commits), 2)
        self.assertEqual(commits[0]["changes"], [("src/A.kt", 3, 1, None), ("img.png", 0, 0, None)])
        self.assertEqual(commits[1]["changes"], [("src/A.kt", 0, 0, "src/Old.kt")])

    def test_resolve_renames_chain(self):
        # 新しい順: B→C の名前の変更、A→B の名前の変更、A の変更
        commits = [
            {"changes": [("C.kt", 1, 0, "B.kt")]},
            {"changes": [("B.kt", 0, 0, "A.kt")]},
            {"changes": [("A.kt", 5, 2, None), ("X.kt", 1, 1, None)]},
        ]
        self.assertEqual(hs.resolve_renames(commits),
                         [[("C.kt", 1, 0)], [("C.kt", 0, 0)], [("C.kt", 5, 2), ("X.kt", 1, 1)]])

    def test_count_code_lines(self):
        src = "package a\n\n// c\n/* b\n  c */\nval x = 1 /* t */\n/* a */ val y = 2\nval s = 3 // e\n  * not comment\n"
        self.assertEqual(hs.count_code_lines(src), 5)

    def test_generated_paths(self):
        self.assertTrue(hs.is_generated_path("app/build/generated/A.kt"))
        self.assertFalse(hs.is_generated_path("app/src/main/java/build/A.kt"))
        self.assertTrue(hs.is_generated_path(".idea/A.kt"))


if __name__ == "__main__":
    unittest.main()
