#!/usr/bin/env python3
"""
android_variants のテスト（標準ライブラリの unittest のみ）。

    python3 -m unittest -v test_android_variants.py

testdata/variant-sample（ケースの一覧は testdata/variant-sample/CASES.md）を使う。
"""
import os
import shutil
import tempfile
import unittest

import android_variants as av

HERE = os.path.dirname(os.path.abspath(__file__))
SAMPLE = os.path.join(HERE, "testdata", "variant-sample")


def write(root, rel, text):
    p = os.path.join(root, rel)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "w", encoding="utf-8") as f:
        f.write(text)


class TestKindTest(unittest.TestCase):
    def test_test_source_sets(self):
        for name, kind in [("test", "test"), ("testFree", "test"), ("testFreeDevDebug", "test"),
                           ("androidTest", "androidTest"), ("androidTestDebug", "androidTest"),
                           ("testFixtures", "testFixtures"), ("testFixturesPaid", "testFixtures")]:
            self.assertEqual(av.test_kind(name), kind, name)

    def test_names_containing_test_are_not_tests(self):
        # ケース 2: 名前に test を含むフレーバー
        for name in ("latest", "contest", "latestDebug", "tester", "testing", "main", "", None):
            self.assertIsNone(av.test_kind(name), name)

    def test_unregistered_dir_that_looks_like_test(self):
        self.assertTrue(av.looks_like_test_dir("sharedTest"))
        self.assertFalse(av.looks_like_test_dir("latest"))
        self.assertFalse(av.looks_like_test_dir(None))


class GradleTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.modules = av.find_modules(SAMPLE)
        cls.app = cls.modules["app"]
        cls.lib = cls.modules["lib"]

    def test_application_and_library(self):
        self.assertTrue(self.app.is_application)
        self.assertFalse(self.lib.is_application)
        self.assertFalse(self.modules[""].has_android)

    def test_flavors_and_build_types(self):
        self.assertEqual(self.app.dimensions, ["tier", "env"])
        self.assertEqual(list(self.app.flavors), ["free", "paid", "dev", "prod", "latest"])
        self.assertEqual(list(self.app.build_types), ["debug", "release", "staging"])
        self.assertEqual(list(self.lib.flavors), ["free", "paid", "google", "amazon"])  # Groovy

    def test_fallbacks_and_strategies(self):
        self.assertEqual(self.app.build_type_fallbacks, {"staging": ["debug"]})
        self.assertEqual(self.app.missing_strategies, {"store": ["google"]})

    def test_custom_source_dirs(self):
        # ケース 3
        self.assertEqual(self.app.dirs_for("paid", "java"),
                         ["src/paid/java", "flavors/paid/java", "src/paid/kotlin"])
        self.assertEqual(self.app.dirs_for("paid", "res"), ["src/paid/res", "flavors/paid/res"])

    def test_groovy_variants_and_test_build_type(self):
        tmp = tempfile.mkdtemp()
        try:
            write(tmp, "build.gradle", """
apply plugin: 'com.android.application'
android {
    testBuildType "staging"
    buildTypes {
        staging { matchingFallbacks = ['qa', 'debug'] }
    }
    productFlavors {
        demo { missingDimensionStrategy 'store', 'google', 'amazon' }
    }
}
""")
            mod = av.find_modules(tmp)[""]
            self.assertTrue(mod.is_application)
            self.assertEqual(mod.test_build_type, "staging")
            self.assertEqual(mod.build_type_fallbacks, {"staging": ["qa", "debug"]})
            self.assertEqual(mod.flavors["demo"]["missing"], {"store": ["google", "amazon"]})
            self.assertEqual(mod.test_source_set_names(("demo",), "debug", "androidTest"), [])
            self.assertEqual(mod.test_source_set_names(("demo",), "staging", "androidTest"),
                             ["androidTest", "androidTestDemo", "androidTestStaging", "androidTestDemoStaging"])
        finally:
            shutil.rmtree(tmp)

    def test_application_by_application_id(self):
        tmp = tempfile.mkdtemp()
        try:
            write(tmp, "build.gradle.kts", """
plugins { id("my.convention.plugin") }
android { defaultConfig { applicationId = "a.b" } }
""")
            self.assertTrue(av.find_modules(tmp)[""].is_application)
        finally:
            shutil.rmtree(tmp)

    def test_android_module_without_android_block(self):
        tmp = tempfile.mkdtemp()
        try:
            write(tmp, "feature/build.gradle.kts", 'plugins { id("myapp.android.library") }\n')
            write(tmp, "feature/src/main/AndroidManifest.xml", "<manifest />")
            mod = av.find_modules(tmp)["feature"]
            self.assertTrue(mod.has_android)
            self.assertEqual([v for v, _, _ in mod.variants()], ["debug", "release"])
            self.assertTrue(mod.warnings)
        finally:
            shutil.rmtree(tmp)


class VariantTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.modules = av.find_modules(SAMPLE)

    def test_project_variants_are_app_variants(self):
        names = av.project_variants(self.modules)
        self.assertEqual(len(names), 18)
        self.assertEqual(next(iter(names)), "freeDevDebug")
        self.assertIn("paidLatestStaging", names)
        self.assertNotIn("freeGoogleDebug", names)  # ライブラリだけのバリアント
        self.assertEqual(av.default_variant(self.modules), "freeDevDebug")

    def test_library_only_name_is_rejected(self):
        # 前回の確認での不具合: ライブラリのバリアント名が警告なしで通った
        with self.assertRaises(av.VariantError):
            av.plan_variant(self.modules, "freeDebug")

    def test_source_sets_of_a_variant(self):
        sets = av.active_source_sets(self.modules, av.plan_variant(self.modules, "freeDevDebug"))
        self.assertEqual(sets["app"]["main"], ["main", "dev", "free", "freeDev", "debug", "freeDevDebug"])
        self.assertEqual(sets["app"]["test"][:3], ["test", "testDev", "testFree"])
        self.assertIn("androidTestDebug", sets["app"]["androidTest"])
        # ケース 15: missingDimensionStrategy で google
        self.assertEqual(sets["lib"]["main"], ["main", "google", "free", "freeGoogle", "debug", "freeGoogleDebug"])

    def test_staging(self):
        plan = av.plan_variant(self.modules, "paidLatestStaging")
        sets = av.active_source_sets(self.modules, plan)
        # ケース 7・8: staging は src/debug を含まない
        self.assertIn("staging", sets["app"]["main"])
        self.assertNotIn("debug", sets["app"]["main"])
        self.assertEqual(sets["app"]["androidTest"], [])
        # ケース 16: lib は matchingFallbacks で debug
        self.assertEqual(tuple(plan["lib"]), (("paid", "google"), "debug"))
        self.assertEqual(plan["lib"].notes, [])

    def test_unresolved_dimension_is_noted(self):
        app = self.modules["app"]
        lib = self.modules["lib"]
        saved = dict(app.missing_strategies)
        app.missing_strategies = {}
        try:
            mv = av.match_module(lib, app, ("free", "dev"), "debug")
            self.assertEqual(mv.flavors, ("free",))
            self.assertTrue(any("store" in n for n in mv.notes))
        finally:
            app.missing_strategies = saved

    def test_variant_plans(self):
        plans, notes = av.variant_plans(self.modules)
        self.assertEqual(len(plans), 18)
        self.assertEqual(notes, [])
        name, flavors, bt, sets = plans[0]
        self.assertEqual((name, flavors, bt), ("freeDevDebug", ("free", "dev"), "debug"))
        self.assertIn("freeDevDebug", sets["app"]["main"])
        one, _ = av.variant_plans(self.modules, "paidProdRelease")
        self.assertEqual([p[0] for p in one], ["paidProdRelease"])
        with self.assertRaises(av.VariantError):
            av.variant_plans(self.modules, "freeDebug")
        # Gradle を読めない（モジュールがない）ときは、sets が None の仮のバリアント 1 つ
        self.assertEqual(av.variant_plans({}), ([("(すべて)", (), None, None)], []))

    def test_describe_variant_set(self):
        plans, _ = av.variant_plans(self.modules)
        idx = lambda pred: [i for i, p in enumerate(plans) if pred(p)]
        self.assertEqual(av.describe_variant_set(range(18), plans), "")
        self.assertEqual(av.describe_variant_set(idx(lambda p: p[1][0] == "paid"), plans), "paid")
        self.assertEqual(av.describe_variant_set(idx(lambda p: p[1][0] == "free" and p[2] == "debug"), plans),
                         "free × debug")
        self.assertEqual(av.describe_variant_set(idx(lambda p: p[2] in ("debug", "staging")), plans), "debug/staging")
        # 直積で表せないときは名前を並べる
        self.assertEqual(av.describe_variant_set([0, 17], plans), "freeDevDebug, paidLatestStaging")

    def test_describe(self):
        lines = av.describe_variants(self.modules)
        self.assertTrue(lines[0].startswith("アプリ :app: freeDevDebug"))
        self.assertTrue(lines[1].startswith("ライブラリ :lib:"))


class ClassifyTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.index = av.SourceSetIndex(SAMPLE, av.find_modules(SAMPLE))

    def check(self, rel, module, source_set, kind=None, is_test=False):
        loc = self.index.classify(rel)
        self.assertEqual((loc.module, loc.source_set), (module, source_set), rel)
        if kind:
            self.assertEqual(loc.kind, kind, rel)
        self.assertEqual(loc.is_test, is_test, rel)
        return loc

    def test_registered(self):
        self.check("app/src/main/java/com/example/v/MainActivity.kt", "app", "main", "java")
        self.check("app/src/main/res/values/strings.xml", "app", "main", "res")
        self.check("app/src/main/AndroidManifest.xml", "app", "main", "manifest")
        self.check("app/src/latest/java/com/example/v/LatestFeature.kt", "app", "latest")          # ケース 2
        self.check("app/flavors/paid/java/com/example/v/PremiumHelper.kt", "app", "paid", "java")  # ケース 3
        self.check("app/flavors/paid/res/layout/premium_banner.xml", "app", "paid", "res")
        self.check("app/src/freeDevDebug/AndroidManifest.xml", "app", "freeDevDebug", "manifest")  # ケース 9
        self.check("app/src/testFree/java/com/example/v/FeatureGateTest.kt", "app", "testFree", is_test=True)
        self.check("app/src/androidTestDebug/java/com/example/v/DebugMenuTest.kt", "app", "androidTestDebug",
                   is_test=True)
        self.check("lib/src/amazon/java/com/example/lib/Store.kt", "lib", "amazon")  # 登録はされている

    def test_unregistered(self):
        loc = self.check("app/src/old/java/com/example/v/OldThing.kt", "app", None)  # ケース 1
        self.assertEqual(loc.dir_name, "old")
        self.assertFalse(loc.registered)
        loc = self.check("app/src/devRelease/java/com/example/v/Banner.kt", "app", None)  # ケース 10
        self.assertEqual(loc.label, "devRelease")
        self.check("app/build.gradle.kts", "app", None)

    def test_shared_test_dir(self):
        loc = self.index.classify("app/src/sharedTest/java/A.kt")
        self.assertIsNone(loc.source_set)
        self.assertTrue(loc.is_test)

    def test_classify_all_shared_registration(self):
        with tempfile.TemporaryDirectory() as d:
            os.makedirs(os.path.join(d, "app"))
            with open(os.path.join(d, "app", "build.gradle"), "w", encoding="utf-8") as f:
                f.write("plugins { id 'com.android.application' }\nandroid {\n  sourceSets {\n"
                        "    test { java.srcDirs += 'src/sharedTest/java' }\n"
                        "    androidTest { java.srcDirs += 'src/sharedTest/java' }\n  }\n}\n")
            modules = av.find_modules(d)
            index = av.SourceSetIndex(d, modules)
            locs = index.classify_all("app/src/sharedTest/java/A.kt")
            self.assertEqual(sorted(l.source_set for l in locs), ["androidTest", "test"])
            self.assertEqual([l.source_set for l in index.classify_all("app/src/main/java/A.kt")], ["main"])
            self.assertEqual([l.source_set for l in index.classify_all("app/src/old/A.kt")], [None])


if __name__ == "__main__":
    unittest.main()
