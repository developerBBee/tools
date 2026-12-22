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



class DependencyTest(unittest.TestCase):
    CATALOG = (
        "[versions]\ntimber = \"5.0.1\"\n\n[libraries]\n"
        "jakewharton-timber = { module = \"com.jakewharton.timber:timber\", version.ref = \"timber\" }\n"
        "timber-g = { group = \"com.jakewharton.timber\", name = \"timber\", version = \"5.0.1\" }\n"
        "junit = \"junit:junit:4.13.2\"  # コメント\n\n"
        "[bundles]\nlogging = [\n    \"jakewharton-timber\",\n    \"junit\",\n]\n"
    )

    def test_catalog_versions(self):
        """カタログのライブラリのバージョン（version.ref・version・文字列の書き方・{ strictly / ref }）。"""
        cat = av.parse_catalog(self.CATALOG)
        self.assertEqual(cat.lib_versions, {"jakewharton.timber": "5.0.1", "timber.g": "5.0.1", "junit": "4.13.2"})
        cat = av.parse_catalog('[versions]\na = { strictly = "4.7.1" }\n[libraries]\n'
                               'x = { group = "g", name = "n", version = { ref = "a" } }\n'
                               'y = { module = "g:y", version = { prefer = "2.0" } }\nz = { module = "g:z" }\n')
        self.assertEqual(cat.lib_versions, {"x": "4.7.1", "y": "2.0"})

    def lib(self, text, catalogs=None):
        cats = {"libs": av.parse_catalog(self.CATALOG)} if catalogs is None else catalogs
        return sorted(av.declared_library(text, cats, "com.jakewharton.timber", "timber"))

    def test_catalog(self):
        c = av.parse_catalog(self.CATALOG)
        self.assertEqual(c.libs["jakewharton.timber"], "com.jakewharton.timber:timber")
        self.assertEqual(c.libs["timber.g"], "com.jakewharton.timber:timber")
        self.assertEqual(c.libs["junit"], "junit:junit:4.13.2")
        self.assertEqual(c.bundles["logging"], ["jakewharton.timber", "junit"])

    def test_declared_library(self):
        self.assertEqual(self.lib("dependencies {\n    implementation 'com.jakewharton.timber:timber:5.0.1'\n}"),
                         [("main", "implementation")])
        self.assertEqual(self.lib('dependencies {\n    implementation("com.jakewharton.timber:timber:$v")\n}'),
                         [("main", "implementation")])
        self.assertEqual(self.lib("dependencies {\n    debugImplementation group: 'com.jakewharton.timber', "
                                  "name: 'timber', version: '5.0.1'\n}"), [("debug", "implementation")])
        self.assertEqual(self.lib("dependencies {\n    api(\n        libs.jakewharton.timber\n    )\n}"),
                         [("main", "api")])
        self.assertEqual(self.lib('dependencies {\n    "freeImplementation"(libs.bundles.logging)\n}'),
                         [("free", "implementation")])
        self.assertEqual(self.lib("dependencies {\n    testImplementation libs.timber.g\n"
                                  "    compileOnly 'com.jakewharton.timber:timber:5'\n}"),
                         [("main", "compileOnly"), ("test", "implementation")])
        # コメント・別のアーティファクト・カタログにない参照は数えない
        self.assertEqual(self.lib("dependencies {\n    // implementation 'com.jakewharton.timber:timber:5'\n"
                                  "    /* api libs.jakewharton.timber */\n"
                                  "    implementation 'com.jakewharton.timber:timber-lint:5'\n"
                                  "    implementation libs.other.timber\n}"), [])
        # カタログのアクセサー名が違えば読まない
        self.assertEqual(self.lib("dependencies { implementation(deps.jakewharton.timber) }"), [])

    def test_find_catalogs_and_projects(self):
        tmp = tempfile.mkdtemp()
        try:
            os.makedirs(os.path.join(tmp, "gradle"))
            with open(os.path.join(tmp, "gradle", "libs.versions.toml"), "w") as f:
                f.write(self.CATALOG)
            with open(os.path.join(tmp, "gradle", "shared.toml"), "w") as f:
                f.write("[libraries]\nlog = \"com.jakewharton.timber:timber:5.0.1\"\n")
            with open(os.path.join(tmp, "settings.gradle.kts"), "w") as f:
                f.write('dependencyResolutionManagement {\n    versionCatalogs {\n        create("deps") {\n'
                        '            from(files("gradle/shared.toml"))\n        }\n    }\n}\n')
            cats = av.find_catalogs(tmp)
            self.assertEqual(sorted(cats), ["deps", "libs"])
            self.assertEqual(self.lib("dependencies { implementation(deps.log) }", cats), [("main", "implementation")])
        finally:
            shutil.rmtree(tmp)
        self.assertEqual(av.project_dependencies("dependencies {\n    implementation project(':core')\n"
                                                 "    api(projects.featureLogin)\n"
                                                 "    // implementation project(':old')\n}"),
                         [(":core", "implementation"), ("~featureLogin", "api")])

    def test_dep_config(self):
        self.assertEqual(av.dep_source_set("testFreeImplementation"), "testFree")
        self.assertEqual(av.dep_source_set("implementation"), "main")
        self.assertEqual(av.dep_config_kind("freeDebugApi"), "api")
        self.assertEqual(av.dep_config_kind("kapt"), None)
        self.assertEqual(av.dep_config_kind("debugCompileOnly"), "compileOnly")


# 文字列テンプレートの ${ } の中に、{ } や " を含む文字列・文字・コメントがある本文（括弧の数がずれないこと）
NESTED_TEMPLATE_SRC = (
    'class A {\n'
    '    val a = "${m["{"]}"\n'
    '    val b = "${if (x) "}" else "{"} and ${"${y}"}"\n'
    "    val c = \"${c == '{'}\"\n"
    '    val e = """${"{"}"""\n'
    '    val g = "${x /* { */}"\n'
    '    fun f() {}\n'
    '}\n'
)


class NestedTemplateTest(unittest.TestCase):
    def test_literal_end(self):
        src = NESTED_TEMPLATE_SRC
        i = src.index('"${m[')
        self.assertEqual(src[i:av.literal_end(src, i)], '"${m["{"]}"')
        i = src.index('"""')
        self.assertEqual(src[i:av.literal_end(src, i)], '"""${"{"}"""')
        self.assertEqual(av.literal_end('x = "abc\nd', 4), 8)          # 閉じていなければ行末
        self.assertEqual(av.literal_end('"""a""""', 0), 8)               # Kotlin の raw 文字列の後ろの "
        self.assertEqual(av.literal_end(r'"""a\""""', 0, kotlin=False), 9)   # Java のテキストブロックの \"

    def test_strip_code(self):
        """括弧の数が合い、位置が変わらず、テンプレートの中の名前（m・x・y・c）は残る。"""
        out = av.strip_code(NESTED_TEMPLATE_SRC)
        self.assertEqual(len(out), len(NESTED_TEMPLATE_SRC))
        self.assertEqual(out.count("{"), out.count("}"))
        self.assertEqual(out.count("{"), 2)   # クラスと関数の本体だけ
        line = out.split("\n")[1]
        self.assertIn("m", line)
        self.assertNotIn('"', out)

if __name__ == "__main__":
    unittest.main()
