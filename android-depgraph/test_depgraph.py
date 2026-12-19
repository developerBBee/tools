#!/usr/bin/env python3
"""android-depgraph のテスト。

    python3 -m unittest -v test_depgraph.py

ビルドバリアントの扱いは、android-common/testdata/variant-sample に対する期待値
（testdata/variant-expected.json）と、一時ディレクトリに作る小さなプロジェクトで確かめる。
"""
import io
import json
import os
import shutil
import tempfile
import time
import unittest
from contextlib import redirect_stderr, redirect_stdout

import depgraph as dg

HERE = os.path.dirname(os.path.abspath(__file__))
VARIANT_SAMPLE = os.path.join(HERE, os.pardir, "android-common", "testdata", "variant-sample")
EXPECTED = os.path.join(HERE, "testdata", "variant-expected.json")


def write_files(root, files):
    for rel, text in files.items():
        path = os.path.join(root, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)


def readable(root, **kw):
    """write_json と同じ形の結果（一時ファイルを経由する）。"""
    data = dg.build_graph(root, kw.pop("include_tests", False), kw.pop("excludes", []), verbose=False, **kw)
    with tempfile.TemporaryDirectory() as d:
        path = os.path.join(d, "o.json")
        dg.write_json(data, path)
        with open(path, encoding="utf-8") as f:
            return json.load(f)


def summary(r):
    """期待値と比べる形: ノード → バリアントの説明、依存 → バリアントの説明、循環。"""
    return {
        "nodes": {n["id"]: n["inLabel"] for n in r["nodes"]},
        "edges": {"%s -> %s" % (e["from"], e["to"]): e["inLabel"] for e in r["edges"]},
        "cycles": [[c["nodes"], c["inLabel"]] for c in r["cycles"]],
    }


GRADLE_FLAVORS = """plugins { id 'com.android.application' }
android {
    namespace 'com.c'
    flavorDimensions "tier"
    productFlavors {
        free { dimension "tier" }
        paid { dimension "tier" }
    }
}
"""

CYCLE_PROJECT = {
    "settings.gradle": "include ':app'\n",
    "app/build.gradle": GRADLE_FLAVORS,
    # free の Gate だけが Store を使う: Store ⇄ Gate の循環は free だけ
    "app/src/main/java/com/c/Store.kt": "package com.c\nclass Store { val g: Gate? = null }\n",
    "app/src/free/java/com/c/Gate.kt": "package com.c\nclass Gate { val s: Store? = null }\n",
    "app/src/paid/java/com/c/Gate.kt": "package com.c\nclass Gate\n",
    # パッケージ a → b は free だけ、b → a は paid だけ（パッケージ単位で合わせると循環に見える）
    "app/src/main/java/com/c/a/A.kt": "package com.c.a\nclass A\n",
    "app/src/main/java/com/c/b/B.kt": "package com.c.b\nclass B\n",
    "app/src/free/java/com/c/a/A2.kt": "package com.c.a\nimport com.c.b.B\nclass A2 { val b: B? = null }\n",
    "app/src/paid/java/com/c/b/B2.kt": "package com.c.b\nimport com.c.a.A\nclass B2 { val a: A? = null }\n",
}


class VariantSampleTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.r = readable(VARIANT_SAMPLE)
        cls.rt = readable(VARIANT_SAMPLE, include_tests=True)
        with open(EXPECTED, encoding="utf-8") as f:
            cls.expected = json.load(f)

    def test_expected(self):
        self.assertEqual(summary(self.r), self.expected["main"])
        self.assertEqual(summary(self.rt), self.expected["withTests"])

    def test_latest_is_not_a_test_source_set(self):
        # "latest" は名前に test を含むが、本番のフレーバー（以前はテストとして除外していた）
        self.assertIn("com.example.v.LatestFeature", summary(self.r)["nodes"])

    def test_same_fqn_is_kept_per_source_set(self):
        n = {x["id"]: x for x in self.r["nodes"]}
        self.assertEqual(n["com.example.v.SettingsActivity@free"]["sourceSet"], "free")
        self.assertEqual(n["com.example.v.SettingsActivity@paid"]["sourceSet"], "paid")
        self.assertNotIn("com.example.v.SettingsActivity", n)
        # free の FeatureGate からは free の UpsellActivity だけ、paid からは PremiumHelper だけ
        e = summary(self.r)["edges"]
        self.assertIn("com.example.v.FeatureGate@free -> com.example.v.UpsellActivity", e)
        self.assertIn("com.example.v.FeatureGate@paid -> com.example.v.PremiumHelper", e)
        self.assertNotIn("com.example.v.FeatureGate@free -> com.example.v.PremiumHelper", e)

    def test_outside_source_prefers_its_own_copy(self):
        # ビルド外の lib/src/amazon の Store が自分の名前を使っても、google の Store にはつながない
        self.assertNotIn("com.example.lib.Store@amazon -> com.example.lib.Store@google", summary(self.r)["edges"])
        self.assertEqual(self.r["meta"]["outside"], 4)

    def test_selected_variant_matches_html_selection(self):
        # HTML でバリアントを選んだときに使う in と、--variant の結果を比べる
        for name in ("freeDevDebug", "paidProdRelease", "freeLatestStaging"):
            for full, kw in ((self.r, {}), (self.rt, {"include_tests": True})):
                has = lambda x: x["in"] is None or name in x["in"]
                d = readable(VARIANT_SAMPLE, variant=name, **kw)
                self.assertEqual(d["meta"]["variants"], [name])
                self.assertEqual(sorted(n["id"] for n in full["nodes"] if has(n)), sorted(n["id"] for n in d["nodes"]))
                self.assertEqual(sorted((e["from"], e["to"]) for e in full["edges"] if has(e)),
                                 sorted((e["from"], e["to"]) for e in d["edges"]))
                self.assertEqual(sorted(c["nodes"] for c in full["cycles"] if has(c)),
                                 sorted(c["nodes"] for c in d["cycles"]))

    def test_unknown_variant_is_rejected(self):
        # ライブラリだけのバリアント名（freeDebug）は受け付けない
        with self.assertRaises(dg.av.VariantError):
            dg.build_graph(VARIANT_SAMPLE, False, [], verbose=False, variant="freeDebug")
        with tempfile.TemporaryDirectory() as d, redirect_stderr(io.StringIO()):
            self.assertEqual(dg.main([VARIANT_SAMPLE, "--variant", "freeDebug", "-q", "-o", os.path.join(d, "o.html")]), 2)

    def test_list_variants(self):
        out = io.StringIO()
        with redirect_stdout(out):
            self.assertEqual(dg.main([VARIANT_SAMPLE, "--list-variants"]), 0)
        self.assertIn("アプリ :app: freeDevDebug", out.getvalue())

    def test_html_embeds_variants(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "o.html")
            self.assertEqual(dg.main([VARIANT_SAMPLE, "-q", "-o", path]), 0)
            with open(path, encoding="utf-8") as f:
                html = f.read()
        self.assertIn('"variants":["freeDevDebug"', html)
        self.assertNotIn("edgeLabels", html)
        self.assertNotIn("<script src", html)


class CycleTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        write_files(self.tmp, CYCLE_PROJECT)

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def test_cycle_only_in_one_flavor(self):
        r = readable(self.tmp)
        self.assertEqual([[c["nodes"], c["in"], c["inLabel"]] for c in r["cycles"]],
                         [[["com.c.Gate@free", "com.c.Store"], ["freeDebug", "freeRelease"], "free のみ"]])
        self.assertEqual(readable(self.tmp, variant="paidDebug")["cycles"], [])

    def test_no_cycle_across_variants(self):
        # A2(free) → B と B2(paid) → A は、どのバリアントでも循環にならない
        r = readable(self.tmp)
        self.assertFalse(any("com.c.a.A2" in c["nodes"] or "com.c.b.B2" in c["nodes"] for c in r["cycles"]))
        e = summary(r)["edges"]
        self.assertEqual(e["com.c.a.A2 -> com.c.b.B"], "free のみ")
        self.assertEqual(e["com.c.b.B2 -> com.c.a.A"], "paid のみ")

    def test_nested_only_cycle_is_ignored(self):
        write_files(self.tmp, {"app/src/main/java/com/c/Outer.kt":
                               "package com.c\nclass Outer { val i: Inner? = null\n class Inner { val o: Outer? = null } }\n"})
        self.assertFalse(any("com.c.Outer" in c["nodes"] for c in readable(self.tmp)["cycles"]))


class LayoutTest(unittest.TestCase):
    def test_without_gradle(self):
        # Gradle のファイルがなくても、すべてのファイルをまとめて解析する（従来と同じモジュール名）
        with tempfile.TemporaryDirectory() as d:
            write_files(d, {"src/com/x/A.kt": "package com.x\nclass A { val b: B? = null }\n",
                            "src/com/x/B.kt": "package com.x\nclass B\n"})
            r = readable(d)
            self.assertEqual([(n["id"], n["module"], n["in"]) for n in r["nodes"]],
                             [("com.x.A", "(no-gradle)", None), ("com.x.B", "(no-gradle)", None)])
            self.assertEqual([(e["from"], e["to"], e["in"]) for e in r["edges"]], [("com.x.A", "com.x.B", None)])

    def test_registered_dir_outside_src(self):
        # sourceSets で src/ の外に追加したディレクトリ（flavors/paid/java）は paid のソースセット
        n = {x["id"]: x for x in readable(VARIANT_SAMPLE)["nodes"]}
        self.assertEqual((n["com.example.v.PremiumHelper"]["sourceSet"], n["com.example.v.PremiumHelper"]["inLabel"]),
                         ("paid", "paid のみ"))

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
            files = {}
            for i in range(300):
                files["app/src/main/java/com/example/v/Gen%d.kt" % i] = (
                    "package com.example.v\nclass Gen%d { val n: Gen%d? = null; val f: FeatureGate? = null }\n"
                    % (i, (i + 1) % 300))
            write_files(root, files)
            t = time.time()
            r = readable(root)
            self.assertEqual(len(r["meta"]["variants"]), 2 * 33 * 3)
            self.assertLess(time.time() - t, 20)
            self.assertEqual(len(r["cycles"]), 1)
            self.assertEqual(len(r["cycles"][0]["nodes"]), 300)
            self.assertIsNone(r["cycles"][0]["in"])
        finally:
            shutil.rmtree(tmp)


if __name__ == "__main__":
    unittest.main()
