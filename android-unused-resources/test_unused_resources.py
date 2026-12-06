#!/usr/bin/env python3
"""
android-unused-resources のテスト（標準ライブラリの unittest のみ）。

    python3 -m unittest -v test_unused_resources.py

testdata/sample の各リソースの判定結果が testdata/sample/expected.json と一致することを確かめる。
"""
import csv
import io
import json
import os
import shutil
import tempfile
import unittest
from contextlib import redirect_stderr

import unused_resources as ur

HERE = os.path.dirname(os.path.abspath(__file__))
SAMPLE = os.path.join(HERE, "testdata", "sample")


def scan(root=SAMPLE, keep=(), excludes=()):
    with redirect_stderr(io.StringIO()):
        return ur.scan_project(root, list(excludes), list(keep), verbose=False)


def statuses(data):
    return {"%s/%s" % (r["t"], r["n"]): r["s"] for r in data["resources"]}


def find(data, ident):
    return next(r for r in data["resources"] if "%s/%s" % (r["t"], r["n"]) == ident)


class SampleTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = scan()
        with open(os.path.join(SAMPLE, "expected.json"), encoding="utf-8") as f:
            cls.expected = json.load(f)

    def test_statuses_match_expected(self):
        actual = statuses(self.data)
        diff = ["  %-40s 期待: %-9s 実際: %s" % (k, self.expected.get(k), actual.get(k))
                for k in sorted(set(actual) | set(self.expected)) if actual.get(k) != self.expected.get(k)]
        self.assertFalse(diff, "判定が期待と異なります:\n" + "\n".join(diff))

    def test_every_status_is_covered(self):
        self.assertEqual(set(self.expected.values()), set(ur.STATUSES))

    def test_generated_dirs_are_skipped(self):
        self.assertNotIn("string/generated_should_be_skipped", statuses(self.data))
        self.assertFalse(any("/build/" in f["p"] for f in self.data["files"]))

    def test_locations_and_sizes(self):
        banner = find(self.data, "drawable/banner")
        self.assertEqual(sorted(l[2] for l in banner["locs"]), ["hdpi", "xhdpi"])
        self.assertEqual(sum(l[3] for l in banner["locs"]), 3000)
        app_name = find(self.data, "string/app_name")
        quals = sorted((self.data["files"][l[0]]["s"], l[2]) for l in app_name["locs"])
        self.assertEqual(quals, [("debug", ""), ("main", ""), ("main", "ja")])
        unused = find(self.data, "string/unused_string")
        lines = {l[2]: l[1] for l in unused["locs"]}  # 修飾子 → values の要素の行番号
        self.assertEqual(lines, {"": 5, "ja": 4})

    def test_indirect_points_to_unused_referrer(self):
        res = self.data["resources"]
        r = find(self.data, "drawable/bg_only_from_unused")
        self.assertEqual(["layout/unused_layout"], ["%s/%s" % (res[i]["t"], res[i]["n"]) for i in r["inc"]])

    def test_code_reference_locations(self):
        r = find(self.data, "drawable/test_only_icon")
        (fid, line), = r["code"]["test"]
        self.assertTrue(self.data["files"][fid]["p"].endswith("ExampleTest.kt"))
        self.assertEqual(line, 5)
        self.assertEqual(len(self.data["meta"]["dynamicSites"]), 1)

    def test_keep_option(self):
        data = scan(keep=["color/unused_*", "dimen/ratio"])
        st = statuses(data)
        self.assertEqual(st["color/unused_color"], "kept")
        self.assertEqual(st["dimen/ratio"], "kept")
        self.assertEqual(find(data, "color/unused_color")["keep"], "--keep")

    def test_exclude(self):
        st = statuses(scan(excludes=["lib/*"]))
        self.assertNotIn("string/lib_unused", st)


class VariantTest(unittest.TestCase):
    """サンプルをコピーして一部を書き換えたときの判定。"""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.root = os.path.join(self.tmp, "sample")
        shutil.copytree(SAMPLE, self.root)

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def edit(self, rel, old, new):
        path = os.path.join(self.root, rel)
        with open(path, encoding="utf-8") as f:
            s = f.read()
        self.assertIn(old, s)
        with open(path, "w", encoding="utf-8") as f:
            f.write(s.replace(old, new))

    def test_without_get_identifier_flags_are_unused(self):
        self.edit("app/src/main/java/com/example/app/MainActivity.kt",
                  'resources.getIdentifier("flag_" + lang, "drawable", packageName)', "0")
        st = statuses(scan(self.root))
        self.assertEqual(st["drawable/flag_ja"], "unused")
        self.assertEqual(st["drawable/flag_en"], "unused")

    def test_broken_values_xml_falls_back_to_roots(self):
        self.edit("app/src/main/res/values/dimens.xml", "</resources>", "<broken></resources>")
        data = scan(self.root)
        self.assertTrue(any("dimens.xml" in w for w in data["meta"]["warnings"]))
        # themes.xml などほかのファイルは通常どおり解析する
        self.assertEqual(statuses(data)["style/UnusedStyle"], "unused")


class HelperTest(unittest.TestCase):
    def test_binding_name(self):
        self.assertEqual(ur.layout_binding_name("activity_main"), "ActivityMainBinding")
        self.assertEqual(ur.layout_binding_name("item_row_v2"), "ItemRowV2Binding")

    def test_strip_code_collects_literals(self):
        clean, lits = ur.strip_code('val a = "x_$i" // R.string.c\nR.string.b', True)
        self.assertEqual(lits, ["x_$i"])
        self.assertNotIn("R.string.c", clean)
        self.assertIn("R.string.b", clean)
        self.assertEqual(len(clean), len('val a = "x_$i" // R.string.c\nR.string.b'))


class OutputTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def test_outputs(self):
        html, js, cs = (os.path.join(self.tmp, n) for n in ("r.html", "r.json", "r.csv"))
        with redirect_stderr(io.StringIO()):
            self.assertEqual(ur.main([SAMPLE, "-o", html, "--json", js, "--csv", cs]), 0)

        with open(html, encoding="utf-8") as f:
            page = f.read()
        self.assertNotIn(ur.DATA_MARKER, page)
        for bad in ("<script src", "<link ", "@import", "url(http", "fetch(", "XMLHttpRequest", "WebSocket"):
            self.assertNotIn(bad, page)
        self.assertEqual(page.count("</script>"), 1)

        with open(js, encoding="utf-8") as f:
            out = json.load(f)
        self.assertEqual(len(out["resources"]), 54)

        with open(cs, encoding="utf-8-sig") as f:
            rows = list(csv.DictReader(f))
        labels = {ur.STATUSES[s] for s in ("unused", "indirect", "test", "dynamic")}
        self.assertTrue(rows and all(r["status"] in labels for r in rows))
        # 定義場所ごとに 1 行（unused_string は values と values-ja の 2 行）
        self.assertEqual(sum(1 for r in rows if r["name"] == "unused_string"), 2)


if __name__ == "__main__":
    unittest.main()
