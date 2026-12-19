#!/usr/bin/env python3
"""
android-mermaid のテスト（標準ライブラリの unittest のみ）。

    python3 -m unittest -v test_mermaid_diagrams.py

testdata/sample（ダミーの Android プロジェクト）を解析し、バリアントで選ぶファイル、
クラス図・画面遷移図・ER 図・OpenAPI の内容が期待どおりかを確かめる。
"""
import io
import json
import os
import re
import shutil
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout

import mermaid_diagrams as md

HERE = os.path.dirname(os.path.abspath(__file__))
SAMPLE = os.path.join(HERE, "testdata", "sample")


def analyze(*extra):
    opts = md.parse_args([SAMPLE, "-q"] + list(extra))
    with redirect_stderr(io.StringIO()):
        project, diagrams, openapi, chosen, summary, modules, variants = md.analyze(SAMPLE, opts)
    return {"project": project, "diagrams": diagrams, "openapi": openapi, "variant": chosen,
            "variants": variants, "files": sorted(sf.rel for sf in project.files)}


VARIANT_SAMPLE = os.path.join(HERE, os.pardir, "android-common", "testdata", "variant-sample")


def analyze_variant_sample(*extra):
    opts = md.parse_args([VARIANT_SAMPLE, "-q", "--only", "class"] + list(extra))
    with redirect_stderr(io.StringIO()):
        project, _, _, chosen, _, _, _ = md.analyze(VARIANT_SAMPLE, opts)
    return chosen, sorted(sf.rel for sf in project.files)


def diagram(result, key):
    return next(d for d in result["diagrams"] if d.key == key)


def edges(code):
    """flowchart の矢印を (from, 矢印, ラベル, to) の集合にする。"""
    out = set()
    for m in re.finditer(r'^\s*(\w+)\s+(-->|-\.->)(?:\|"([^"]*)"\|)?\s+(\w+)\s*$', code, re.M):
        out.add((m.group(1), m.group(2), m.group(3) or "", m.group(4)))
    return out


class VariantTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.default = analyze()
        cls.paid = analyze("--variant", "paidProdRelease")

    def test_variants_from_flavors_and_build_types(self):
        names = list(self.default["variants"])
        self.assertIn("freeDevDebug", names)
        self.assertIn("paidProdStaging", names)
        self.assertEqual(len([n for n in names if n[0].islower() and any(c.isupper() for c in n)]), 12)

    def test_default_variant_is_first_debug(self):
        self.assertEqual(self.default["variant"], "freeDevDebug")

    def test_source_sets_for_free_debug(self):
        files = self.default["files"]
        # free は java.srcDirs = [...] で置き換え、main には += で legacy を追加
        self.assertIn("app/flavors/free/java/com/example/shop/feature/FlavorFeature.kt", files)
        self.assertIn("app/src/legacy/java/com/example/shop/legacy/OldUtil.java", files)
        self.assertIn("app/src/debug/java/com/example/shop/DebugTools.kt", files)
        self.assertFalse(any("/src/paid/" in f or "/src/release/" in f or "/src/test/" in f for f in files))

    def test_source_sets_for_paid_release(self):
        files = self.paid["files"]
        self.assertIn("app/src/paid/java/com/example/shop/feature/FlavorFeature.kt", files)
        self.assertIn("app/src/release/java/com/example/shop/ReleaseOnly.kt", files)
        self.assertFalse(any("flavors/free" in f or "/src/debug/" in f for f in files))

    def test_kts_src_dir_is_added(self):
        self.assertTrue(any(f.startswith("core/src/shared/java/") for f in self.default["files"]))

    def test_unknown_variant_fails(self):
        with self.assertRaises(SystemExit):
            analyze("--variant", "noSuchVariant")

    def test_shift_jis_file_is_read(self):
        self.assertIn("app/src/main/java/com/example/shop/legacy/LegacyListActivity.java", self.default["files"])
        self.assertTrue(any("Shift_JIS" in w for w in self.default["project"].warnings))


KTS = """
android {
    namespace = "com.example.kts"
    flavorDimensions += listOf("tier")
    productFlavors {
        // create("commented") {
        create("free") {
            dimension = "tier"
            buildConfigField("String", "API_URL", "\\"https://free.example.com/\\"")
        }
        register("paid") { dimension = "tier" }
    }
    buildTypes {
        getByName("release") { isMinifyEnabled = true }
        create("staging") { initWith(getByName("debug")) }
    }
    sourceSets {
        getByName("main") { java.srcDir("src/shared/java") }
        named("free") {
            java.setSrcDirs(listOf("flavors/free/java"))
        }
    }
}
"""


class GradleKtsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        path = os.path.join(self.tmp, "build.gradle.kts")
        with open(path, "w", encoding="utf-8") as f:
            f.write(KTS)
        self.mod = md.Module("")
        md.parse_gradle(self.mod, path)

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def test_flavors_and_build_types(self):
        self.assertEqual(list(self.mod.flavors), ["free", "paid"])
        self.assertEqual(self.mod.flavors["free"]["fields"].get("API_URL"), "https://free.example.com/")
        self.assertIn("staging", self.mod.build_types)
        self.assertIn("freeStaging", [v for v, _, _ in self.mod.variants()])

    def test_source_sets(self):
        self.assertEqual(self.mod.source_sets["main"]["java"], (False, ["src/shared/java"]))
        self.assertEqual(self.mod.source_sets["free"]["java"], (True, ["flavors/free/java"]))


class ClassDiagramTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.r = analyze("--only", "class")

    def test_one_diagram_per_package(self):
        keys = {d.key for d in self.r["diagrams"]}
        self.assertIn("class-packages", keys)
        self.assertIn("class-com-example-shop-ui", keys)
        self.assertIn("class-com-example-core-api-dto", keys)
        self.assertTrue(all(d.category == "class" for d in self.r["diagrams"]))

    def test_inheritance_and_injection(self):
        code = diagram(self.r, "class-com-example-shop-ui").code
        self.assertIn("BaseActivity <|-- MainActivity", code)
        self.assertIn("<<abstract>>", code)
        self.assertIn("MainActivity --> AppNavigator : @Inject navigator", code)
        self.assertIn('cssClass "AppNavigator" ext', code)  # ほかのパッケージのクラスは外部扱い

    def test_dagger_module_stereotype(self):
        code = diagram(self.r, "class-com-example-shop-di").code
        self.assertRegex(code, r"class LegacyModule \{\s*<<Dagger Module>>")

    def test_generics_use_tilde(self):
        code = "\n".join(d.code for d in self.r["diagrams"] if d.code)
        self.assertIn("~", code)
        self.assertNotRegex(code, r"class \w+<")

    def test_focus_limits_classes(self):
        r = analyze("--only", "class", "--focus", "DetailActivity")
        self.assertEqual(len(r["diagrams"]), 1)
        code = r["diagrams"][0].code
        self.assertIn("DetailActivity", code)
        self.assertIn("EditActivity", code)
        self.assertNotIn("OrphanActivity", code)

    def test_members_none(self):
        r = analyze("--only", "class", "--members", "none", "--focus", "BaseActivity")
        self.assertNotIn("openSettings", r["diagrams"][0].code)


class ScreenDiagramTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.code = analyze("--only", "screen")["diagrams"][0].code
        cls.edges = edges(cls.code)

    def has(self, src, dst, label=None, dotted=None):
        for f, arrow, lab, t in self.edges:
            if f == src and t == dst and (label is None or label in lab) and \
                    (dotted is None or (arrow == "-.->") == dotted):
                return True
        self.fail("%s -> %s（%s）がありません:\n%s" % (src, dst, label, self.code))

    def test_launcher(self):
        self.has("start", "MainActivity")

    def test_direct_intent_from_shift_jis_java(self):
        self.has("LegacyListActivity", "DetailActivity", "Intent", dotted=False)

    def test_activity_result(self):
        self.has("DetailActivity", "EditActivity", "結果")

    def test_helper_start_method(self):
        self.has("MainActivity", "DetailActivity", "DetailActivity.start()")

    def test_custom_navigator(self):
        self.has("MainActivity", "CartActivity", "AppNavigator.openCart()", dotted=True)

    def test_base_activity_method(self):
        self.has("MainActivity", "SettingsActivity", "BaseActivity.openSettings()")
        self.has("BaseActivity", "HelpActivity", "onOptionsItemSelected")

    def test_view_pager_and_fragment(self):
        self.has("MainActivity", "HomeFragment")
        self.has("MainActivity", "ProfileFragment", "ViewPager")

    def test_dialog(self):
        self.has("ProfileFragment", "ConfirmDialog", "ダイアログ")

    def test_implicit_intent(self):
        self.has("LegacyListActivity", "WebActivity", "暗黙的", dotted=True)

    def test_navigation_component(self):
        self.has("SettingsHomeFragment", "AccountFragment", "Navigation")
        self.has("SettingsActivity", "SettingsHomeFragment", "NavHost")

    def test_isolated_screen(self):
        iso = self.code.split('subgraph isolated', 1)[1]
        self.assertIn("OrphanActivity", iso)
        self.assertNotIn("HelpActivity", iso)


class ErDiagramTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        r = analyze("--only", "er")
        cls.d = {d.key: d for d in r["diagrams"]}

    def realm_java(self):
        return self.d["er-realm-realmmodule_apprealmmodule"].code

    def test_realm_java_sdk(self):
        code = self.realm_java()
        self.assertIn("Long id PK", code)
        self.assertIn("User ||--o| Address", code)            # 埋め込み
        self.assertIn("User |o..o{ Post", code)               # RealmList
        self.assertIn('Post }o..o| User : "author ⇄ authoredPosts"', code)  # @LinkingObjects

    def test_realm_kotlin_sdk(self):
        code = next(d.code for k, d in self.d.items() if k.startswith("er-realm-schema_"))
        self.assertIn("ObjectId _id PK", code)
        self.assertIn('Int price "保存名: price_yen"', code)
        self.assertIn('Product }o..o| Category : "category ⇄ products"', code)  # backlinks
        self.assertIn("Product ||--o{ Review", code)

    def test_sql(self):
        code = self.d["er-sql-shopdbhelper"].code
        self.assertIn("INTEGER order_id FK", code)
        self.assertIn('order_items }o--|| orders : "order_id"', code)
        self.assertIn('orders }o..o| customers : "推定: customer_id"', code)
        self.assertIn('TEXT status "ALTER で追加"', code)


class ApiTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        r = analyze("--only", "api")
        cls.api = r["openapi"]
        cls.table = r["diagrams"][0].table

    def test_server_from_build_config(self):
        # 既定の freeDevDebug では dev フレーバーの buildConfigField が優先される
        self.assertEqual(self.api["servers"][0]["url"], "https://dev.example.com/v1")
        prod = analyze("--only", "api", "--variant", "freeProdDebug")["openapi"]
        self.assertEqual(prod["servers"][0]["url"], "https://api.example.com/v1")

    def test_constant_path(self):
        self.assertIn("/legacy/users/{id}", self.api["paths"])

    def test_query_in_path_is_split(self):
        params = self.api["paths"]["/users"]["get"]["parameters"]
        sort = next(p for p in params if p["name"] == "sort")
        self.assertEqual(sort["schema"]["enum"], ["desc"])

    def test_generic_wrapper(self):
        op = self.api["paths"]["/products"]["get"]
        ref = op["responses"]["200"]["content"]["application/json"]["schema"]["$ref"]
        self.assertTrue(ref.endswith("/BaseResponse_ListProductDto"))
        data = self.api["components"]["schemas"]["BaseResponse_ListProductDto"]["properties"]["data"]
        self.assertEqual(data["type"], "array")
        self.assertTrue(data["items"]["$ref"].endswith("/ProductDto"))

    def test_field_names_and_required(self):
        dto = self.api["components"]["schemas"]["ProductDto"]
        self.assertIn("product_id", dto["properties"])
        self.assertIn("product_id", dto["required"])
        self.assertNotIn("tags", dto["required"])  # 既定値あり

    def test_enum_serialized_name(self):
        self.assertEqual(self.api["components"]["schemas"]["ProductState"]["enum"], ["on_sale", "sold_out"])

    def test_headers_and_bodies(self):
        rows = {r[2]: r for r in self.table["rows"]}
        self.assertEqual(rows["ShopApi.login"][3], "form")
        self.assertEqual(rows["ShopApi.uploadAvatar"][3], "multipart")
        self.assertEqual(rows["ShopApi.createOrder"][0], "POST")
        params = self.api["paths"]["/products"]["get"]["parameters"]
        self.assertIn(("X-Locale", "header"), [(p["name"], p["in"]) for p in params])

    def test_yaml_output(self):
        text = md.to_yaml(self.api)
        self.assertTrue(text.startswith("openapi: 3.0.3") or "openapi:" in text.splitlines()[0])
        self.assertIn("/legacy/users/{id}", text)
        self.assertNotIn("\t", text)


class HelperTest(unittest.TestCase):
    def test_strip_code_keeps_positions(self):
        src = 'val a = "x // y" // comment\n/* b */ val c = 1'
        out = md.strip_code(src)
        self.assertEqual(len(out), len(src))
        self.assertNotIn("comment", out)
        self.assertNotIn("x // y", out)
        self.assertIn("val c = 1", out)

    def test_read_text_cp932(self):
        tmp = tempfile.mkdtemp()
        try:
            path = os.path.join(tmp, "a.java")
            with open(path, "wb") as f:
                f.write("// 日本語のコメント\nclass A {}\n".encode("cp932"))
            text, enc = md.read_text(path)
            self.assertEqual(enc, "cp932")
            self.assertIn("日本語", text)
        finally:
            shutil.rmtree(tmp)

    def test_norm_table(self):
        self.assertEqual(md.norm_table("tbl_customers"), md.norm_table("customer"))

    def test_parse_type(self):
        self.assertEqual(md.type_str(md.parse_type("List<Foo?>?")), "List<Foo?>?")


class OutputTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def run_main(self, *extra):
        with redirect_stderr(io.StringIO()), redirect_stdout(io.StringIO()):
            return md.main([SAMPLE, "-o", self.tmp, "-q"] + list(extra))

    def test_writes_all_outputs(self):
        self.assertEqual(self.run_main("--html"), 0)
        for f in ("README.md", "classes.md", "screens.md", "er.md", "api.md", "openapi.yaml", "diagrams.html"):
            self.assertTrue(os.path.isfile(os.path.join(self.tmp, f)), f)
        mmd = os.listdir(os.path.join(self.tmp, "mmd"))
        self.assertIn("screens.mmd", mmd)
        with open(os.path.join(self.tmp, "screens.md"), encoding="utf-8") as f:
            self.assertIn("```mermaid", f.read())

    def test_html_is_self_contained(self):
        self.run_main("--html", "--only", "screen")
        with open(os.path.join(self.tmp, "diagrams.html"), encoding="utf-8") as f:
            html = f.read()
        self.assertNotRegex(html, r"<script[^>]+src=")
        self.assertNotRegex(html, r"<link[^>]+href=")
        self.assertIn("default-src 'none'", html)
        self.assertIn("OrphanActivity", html)

    def test_overwrite_needs_yes(self):
        self.run_main()
        with self.assertRaises(SystemExit):
            self.run_main()  # stdin は tty ではないので -y がないと止まる
        self.assertEqual(self.run_main("-y"), 0)

    def test_stale_mmd_is_removed(self):
        self.run_main()
        stale = os.path.join(self.tmp, "mmd", "old.mmd")
        open(stale, "w").close()
        self.run_main("-y", "--only", "screen")
        self.assertFalse(os.path.exists(stale))
        self.assertEqual(os.listdir(os.path.join(self.tmp, "mmd")), ["screens.mmd"])

    def test_sample_is_not_modified(self):
        before = {}
        for d, _, fs in os.walk(SAMPLE):
            for f in fs:
                p = os.path.join(d, f)
                before[p] = os.path.getmtime(p)
        self.run_main("--html")
        after = {os.path.join(d, f): os.path.getmtime(os.path.join(d, f))
                 for d, _, fs in os.walk(SAMPLE) for f in fs}
        self.assertEqual(before, after)

    def test_list_variants(self):
        buf = io.StringIO()
        with redirect_stdout(buf):
            md.main([SAMPLE, "--list-variants"])
        self.assertIn("freeProdDebug", buf.getvalue())

    def test_variant_sample_source_sets(self):
        # android-common/testdata/variant-sample（ケースは CASES.md）
        chosen, files = analyze_variant_sample("--variant", "paidLatestStaging")
        self.assertEqual(chosen, "paidLatestStaging")
        self.assertIn("app/flavors/paid/java/com/example/v/PremiumHelper.kt", files)  # 独自の srcDir
        self.assertIn("app/src/latest/java/com/example/v/LatestFeature.kt", files)
        self.assertIn("app/src/staging/java/com/example/v/StagingBanner.kt", files)
        self.assertIn("lib/src/debug/java/com/example/lib/LibDebug.kt", files)      # matchingFallbacks
        self.assertIn("lib/src/google/java/com/example/lib/Store.kt", files)        # missingDimensionStrategy
        for f in files:
            self.assertNotRegex(f, r"^app/src/(old|devRelease|debug|free)/|^lib/src/amazon/", f)

    def test_library_only_variant_is_rejected(self):
        with self.assertRaises(SystemExit):
            analyze_variant_sample("--variant", "freeDebug")
        # ほかのツールと同じく、「エラー: 」で始めて終了コード 2
        with tempfile.TemporaryDirectory() as d, redirect_stderr(io.StringIO()) as err:
            with self.assertRaises(SystemExit) as cm:
                md.main([VARIANT_SAMPLE, "-q", "-y", "-o", d, "--variant", "freeDebug"])
        self.assertEqual(cm.exception.code, 2)
        self.assertTrue(err.getvalue().startswith("エラー: "), err.getvalue())

    def test_bad_only(self):
        with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            md.parse_args([SAMPLE, "--only", "module"])


# ---------------------------------------------------------------------------
# 小さなプロジェクトをその場で作って確かめるテスト（レビューで指摘された不具合の再発防止）
# ---------------------------------------------------------------------------
GRADLE_APP = """
android {
    namespace "com.example.app"
    flavorDimensions "tier", "env"
    productFlavors {
        free { dimension "tier" }
        prod { dimension "env" }
    }
}
"""
MANIFEST = """<manifest xmlns:android="http://schemas.android.com/apk/res/android"
    xmlns:tools="http://schemas.android.com/tools">
  <application>%s</application>
</manifest>
"""
LAUNCHER = """<activity android:name=".MainActivity"><intent-filter>
  <action android:name="android.intent.action.MAIN"/><category android:name="android.intent.category.LAUNCHER"/>
</intent-filter></activity>"""
NAV = """<navigation xmlns:android="http://schemas.android.com/apk/res/android"
    xmlns:app="http://schemas.android.com/apk/res-auto" android:id="@+id/nav" app:startDestination="@id/a">%s</navigation>
"""


class TempProjectTest(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp()

    def tearDown(self):
        shutil.rmtree(self.root)

    def write(self, files):
        for rel, content in files.items():
            path = os.path.join(self.root, rel)
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w", encoding="utf-8") as f:
                f.write(content)

    def analyze(self, files, *extra):
        self.write(files)
        opts = md.parse_args([self.root, "-q"] + list(extra))
        with redirect_stderr(io.StringIO()):
            project, diagrams, openapi, _, _, _, _ = md.analyze(self.root, opts)
        return project, {d.key: d for d in diagrams}, openapi


class ConstantTest(TempProjectTest):
    def test_qualified_constants_keep_their_class(self):
        _, ds, _ = self.analyze({
            "src/com/ex/db/Users.java": "package com.ex.db;\npublic class Users {\n"
                                        "  public static final String TABLE_NAME = \"users\";\n}\n",
            "src/com/ex/db/Orders.java": "package com.ex.db;\npublic class Orders {\n"
                                         "  public static final String TABLE_NAME = \"orders\";\n}\n",
            "src/com/ex/db/Helper.java": "package com.ex.db;\npublic class Helper {\n  void onCreate(Object db) {\n"
                                         "    exec(\"CREATE TABLE \" + Users.TABLE_NAME + \" (_id INTEGER PRIMARY KEY)\");\n"
                                         "    exec(\"CREATE TABLE \" + Orders.TABLE_NAME + \" (_id INTEGER PRIMARY KEY)\");\n"
                                         "  }\n}\n",
        }, "--only", "er")
        code = ds["er-sql-helper"].code
        self.assertIn("users {", code)
        self.assertIn("orders {", code)

    def test_consecutive_kotlin_constants(self):
        _, _, api = self.analyze({
            "src/com/ex/Paths.kt": "package com.ex\n\nobject Paths {\n    const val USERS = \"users\"\n"
                                   "    const val ORDERS = \"orders\"\n}\n",
            "src/com/ex/Api.kt": "package com.ex\n\ninterface Api {\n    @GET(Paths.ORDERS)\n"
                                 "    fun orders(): Call<String>\n"
                                 "    @GET(Paths.USERS)\n    fun users(): Call<String>\n}\n",
        }, "--only", "api")
        self.assertIn("/orders", api["paths"])
        self.assertIn("/users", api["paths"])   # 1 つ目の定数が 2 つ目まで読み込まないこと

    def test_multiline_raw_string_without_trim_indent(self):
        project, ds, _ = self.analyze({
            "src/com/ex/Db.kt": 'package com.ex\n\nobject Db {\n    const val CREATE = """\n'
                                'CREATE TABLE notes (_id INTEGER PRIMARY KEY, body TEXT)\n"""\n'
                                '    const val OTHER = "x"\n}\n',
        }, "--only", "er")
        self.assertEqual(project.const_value("CREATE").strip(),
                         "CREATE TABLE notes (_id INTEGER PRIMARY KEY, body TEXT)")
        self.assertIn("TEXT body", ds["er-sql-db"].code)

    def test_trailing_comments_in_constants(self):
        _, _, api = self.analyze({
            "src/com/ex/Paths.kt": 'package com.ex\n\nobject Paths {\n    const val USERS = "users" // endpoint\n'
                                   '    const val ITEMS = /* a /* nested */ b */ "items"\n'
                                   '    const val URL = "http://x//y" // "//" in a string\n}\n',
            "src/com/ex/Api.kt": "package com.ex\n\ninterface Api {\n    @GET(Paths.USERS)\n    fun u(): Call<String>\n"
                                 "    @GET(Paths.ITEMS)\n    fun i(): Call<String>\n}\n",
        }, "--only", "api")
        self.assertIn("/users", api["paths"])
        self.assertIn("/items", api["paths"])

    def test_sql_columns_with_comparison_and_quoted_comma(self):
        _, ds, _ = self.analyze({
            "src/com/ex/Db.java": 'package com.ex;\npublic class Db {\n  void onCreate(Object db) {\n'
                                  '    exec("CREATE TABLE items (amount INTEGER CHECK(amount < 100), '
                                  "label TEXT DEFAULT 'a,b', name TEXT)\");\n  }\n}\n",
        }, "--only", "er")
        code = ds["er-sql-db"].code
        self.assertIn("INTEGER amount", code)
        self.assertIn("TEXT label", code)
        self.assertIn("TEXT name", code)
        self.assertNotIn(" b'", code)

    def test_build_config_of_each_module(self):
        gradle = 'android {\n  namespace "%s"\n  defaultConfig {\n' \
                 '    buildConfigField "String", "API_URL", "\\"%s\\""\n  }\n}\n'
        _, _, api = self.analyze({
            "app/build.gradle": gradle % ("com.ex.app", "https://app.example.com/"),
            "core/build.gradle": gradle % ("com.ex.core", "https://core.example.com/"),
            "core/src/main/java/com/ex/core/Net.kt":
                "package com.ex.core\n\nobject Net {\n"
                "    val retrofit = Retrofit.Builder().baseUrl(BuildConfig.API_URL).build()\n}\n",
            "core/src/main/java/com/ex/core/Api.kt":
                "package com.ex.core\n\ninterface Api {\n    @GET(\"x\")\n    fun x(): Call<String>\n}\n",
        }, "--only", "api")
        self.assertEqual(api["servers"][0]["url"], "https://core.example.com")


class SourceSetTest(TempProjectTest):
    def test_first_dimension_has_priority(self):
        nav = NAV % ('<fragment android:id="@+id/a" android:name="com.example.app.A">'
                     '<action android:id="@+id/go" app:destination="@id/%s"/></fragment>'
                     '<fragment android:id="@+id/b" android:name="com.example.app.B"/>'
                     '<fragment android:id="@+id/c" android:name="com.example.app.C"/>')
        _, ds, _ = self.analyze({
            "app/build.gradle": GRADLE_APP,
            "app/src/free/res/navigation/nav.xml": nav % "b",
            "app/src/prod/res/navigation/nav.xml": nav % "c",
        }, "--only", "screen", "--variant", "freeProdDebug")
        code = ds["screens"].code
        self.assertIn("A -->", code)
        self.assertRegex(code, r"A -->\S* B")      # free（1 つ目の次元）が prod より優先
        self.assertNotRegex(code, r"A -->\S* C")

    def test_java_and_kotlin_replacements_are_separate(self):
        project, _, _ = self.analyze({
            "app/build.gradle": 'android {\n  namespace "com.ex"\n  sourceSets {\n    main {\n'
                                "      java.srcDirs = ['javaSrc']\n      kotlin.srcDirs = ['kotlinSrc']\n"
                                "    }\n  }\n}\n",
            "app/javaSrc/com/ex/J.java": "package com.ex;\npublic class J {}\n",
            "app/kotlinSrc/com/ex/K.kt": "package com.ex\nclass K\n",
            "app/src/main/java/com/ex/Old.java": "package com.ex;\npublic class Old {}\n",
        }, "--only", "class")
        files = sorted(sf.rel for sf in project.files)
        self.assertEqual(files, ["app/javaSrc/com/ex/J.java", "app/kotlinSrc/com/ex/K.kt"])

    def test_exclude_applies_to_manifest_and_navigation(self):
        _, ds, _ = self.analyze({
            "AndroidManifest.xml": MANIFEST % LAUNCHER,
            "res/navigation/nav.xml": NAV % '<fragment android:id="@+id/a" android:name="com.ex.A">'
                                            '<action android:id="@+id/go" app:destination="@id/b"/></fragment>'
                                            '<fragment android:id="@+id/b" android:name="com.ex.B"/>',
            "src/com/ex/MainActivity.kt": "package com.ex\nclass MainActivity : Activity()\n",
        }, "--only", "screen", "--exclude", "AndroidManifest.xml", "--exclude", "res/navigation/*")
        code = ds["screens"].code
        self.assertNotIn("start", code)
        self.assertNotIn("Navigation", code)


class ScreenRegressionTest(TempProjectTest):
    def test_nav_host_removed_in_higher_priority_layout(self):
        _, ds, _ = self.analyze({
            "app/build.gradle": 'android {\n  namespace "com.ex"\n}\n',
            "app/src/main/AndroidManifest.xml": MANIFEST % LAUNCHER,
            "app/src/main/res/navigation/nav_main.xml":
                NAV % '<fragment android:id="@+id/a" android:name="com.ex.StartFragment"/>',
            "app/src/main/res/layout/activity_main.xml":
                '<FrameLayout xmlns:app="http://schemas.android.com/apk/res-auto" app:navGraph="@navigation/nav_main"/>\n',
            "app/src/debug/res/layout/activity_main.xml": '<FrameLayout/>\n',
            "app/src/main/java/com/ex/MainActivity.kt": "package com.ex\nclass MainActivity : Activity() {\n"
                                                        "    fun f() { setContentView(R.layout.activity_main) }\n}\n",
            "app/src/main/java/com/ex/StartFragment.kt": "package com.ex\nclass StartFragment : Fragment()\n",
        }, "--only", "screen", "--variant", "debug")
        self.assertNotIn("NavHost", ds["screens"].code)

    def test_same_named_graph_and_layout_in_other_module(self):
        layout = ('<FrameLayout xmlns:app="http://schemas.android.com/apk/res-auto" '
                  'app:navGraph="@navigation/nav_main"/>\n')
        _, ds, _ = self.analyze({
            "app/build.gradle": 'android {\n  namespace "com.ex"\n}\n',
            "core/build.gradle": 'android {\n  namespace "com.ex.core"\n}\n',
            "app/src/main/AndroidManifest.xml": MANIFEST % LAUNCHER,
            "app/src/main/res/navigation/nav_main.xml":
                NAV % '<fragment android:id="@+id/a" android:name="com.ex.AppStart">'
                      '<action android:id="@+id/go" app:destination="@id/b"/></fragment>'
                      '<fragment android:id="@+id/b" android:name="com.ex.AppNext"/>',
            "app/src/main/res/layout/activity_main.xml": layout,
            "core/src/main/res/navigation/nav_main.xml":
                NAV % '<fragment android:id="@+id/a" android:name="com.ex.core.CoreStart"/>',
            "core/src/main/res/layout/activity_main.xml": '<FrameLayout/>\n',
            "app/src/main/java/com/ex/MainActivity.kt": "package com.ex\nclass MainActivity : Activity() {\n"
                                                        "    fun f() { setContentView(R.layout.activity_main) }\n}\n",
            "core/src/main/java/com/ex/core/CoreActivity.kt":
                "package com.ex.core\nclass CoreActivity : Activity() {\n"
                "    fun f() { setContentView(R.layout.activity_main) }\n}\n",
        }, "--only", "screen")
        code = ds["screens"].code
        self.assertRegex(code, r"MainActivity -->\S* AppStart")      # app のレイアウト → app のグラフ
        self.assertRegex(code, r"AppStart -->\S* AppNext")           # app のグラフの action が残る
        self.assertNotRegex(code, r"MainActivity -->\S* CoreStart")
        self.assertNotRegex(code, r"CoreActivity -->")               # core のレイアウトには navGraph がない

    def test_external_nav_host_start(self):
        _, ds, _ = self.analyze({
            "AndroidManifest.xml": MANIFEST % LAUNCHER,
            "res/navigation/nav_main.xml": NAV % '<fragment android:id="@+id/a" android:name="com.lib.LibFragment"/>',
            "res/layout/activity_main.xml": '<FrameLayout xmlns:app="http://schemas.android.com/apk/res-auto" '
                                            'app:navGraph="@navigation/nav_main"/>\n',
            "src/com/ex/MainActivity.kt": "package com.ex\nclass MainActivity : Activity() {\n"
                                          "    fun f() { setContentView(R.layout.activity_main) }\n}\n",
        }, "--only", "screen")
        self.assertIn("LibFragment", ds["screens"].code)

    def test_manifest_node_remove(self):
        _, ds, _ = self.analyze({
            "app/build.gradle": 'android {\n  namespace "com.ex"\n}\n',
            "app/src/main/AndroidManifest.xml": MANIFEST % LAUNCHER,
            "app/src/debug/AndroidManifest.xml": MANIFEST % '<activity android:name=".MainActivity" tools:node="remove"/>',
            "app/src/main/java/com/ex/MainActivity.kt": "package com.ex\nclass MainActivity : Activity()\n",
        }, "--only", "screen", "--variant", "debug")
        self.assertNotIn("start", ds["screens"].code)

    def test_activity_alias_is_merged_into_target(self):
        alias = ('<activity android:name=".MainActivity"/>'
                 '<activity-alias android:name=".Launcher" android:targetActivity=".MainActivity">'
                 '<intent-filter><action android:name="android.intent.action.MAIN"/>'
                 '<category android:name="android.intent.category.LAUNCHER"/></intent-filter></activity-alias>')
        _, ds, _ = self.analyze({
            "AndroidManifest.xml": MANIFEST % alias,
            "src/com/ex/MainActivity.kt": "package com.ex\nclass MainActivity : Activity()\n",
        }, "--only", "screen")
        self.assertIn("start --> MainActivity", ds["screens"].code)


class ClassRegressionTest(TempProjectTest):
    def test_package_overview_direction_for_inheritance(self):
        _, ds, _ = self.analyze({
            "src/com/ex/core/Base.kt": "package com.ex.core\nopen class Base\n",
            "src/com/ex/app/Child.kt": "package com.ex.app\nimport com.ex.core.Base\nclass Child : Base()\n",
        }, "--only", "class")
        code = ds["class-packages"].code
        self.assertRegex(code, r"p_com_ex_app -->.* p_com_ex_core")
        self.assertNotRegex(code, r"p_com_ex_core -->.* p_com_ex_app")


class SchemaRegressionTest(TempProjectTest):
    DTO = ("package com.ex\n\n"
           "data class ProductDto(val id: Long)\n"
           "data class UserDto(val name: String)\n"
           "data class Box<T>(val value: T)\n"
           "data class Page<T>(val box: Box<T>)\n"
           "data class Pair2<out T, U>(val a: T, val b: U)\n"
           "data class AddressDto(val city: String)\n"
           "data class Profile(val address: AddressDto?, val tags: List<String?>)\n"
           "open class Envelope<T>(val data: T)\n"
           "class ProductEnvelope(data: ProductDto) : Envelope<ProductDto>(data)\n")
    API = ("package com.ex\n\ninterface Api {\n"
           "    @GET(\"p\") fun products(): Call<Page<ProductDto>>\n"
           "    @GET(\"u\") fun users(): Call<Page<UserDto>>\n"
           "    @GET(\"pair\") fun pair(): Call<Pair2<String, Int>>\n"
           "    @GET(\"profile\") fun profile(): Call<Profile>\n"
           "    @GET(\"env\") fun env(): Call<ProductEnvelope>\n}\n")

    def setUp(self):
        super().setUp()
        _, _, api = self.analyze({"src/com/ex/Dto.kt": self.DTO, "src/com/ex/Api.kt": self.API}, "--only", "api")
        self.schemas = api["components"]["schemas"]

    def test_nested_generic_specializations_are_distinct(self):
        self.assertIn("Box_ProductDto", self.schemas)
        self.assertIn("Box_UserDto", self.schemas)
        self.assertTrue(self.schemas["Page_UserDto"]["properties"]["box"]["$ref"].endswith("/Box_UserDto"))
        self.assertTrue(self.schemas["Box_UserDto"]["properties"]["value"]["$ref"].endswith("/UserDto"))

    def test_inherited_generic_property(self):
        data = self.schemas["ProductEnvelope"]["properties"]["data"]
        self.assertTrue(data["$ref"].endswith("/ProductDto"))

    def test_variance_keeps_type_parameter_positions(self):
        props = self.schemas["Pair2_String_Int"]["properties"]
        self.assertEqual(props["a"]["type"], "string")
        self.assertEqual(props["b"]["type"], "integer")

    def test_nullable_reference_and_items(self):
        props = self.schemas["Profile"]["properties"]
        self.assertEqual(props["address"]["nullable"], True)
        self.assertTrue(props["address"]["allOf"][0]["$ref"].endswith("/AddressDto"))
        self.assertTrue(props["tags"]["items"]["nullable"])
        self.assertNotIn("nullable", self.schemas["AddressDto"])
        self.assertEqual(self.schemas["Profile"]["required"], ["tags"])  # null 許容は必須にしない


class ServerTest(TempProjectTest):
    def test_leading_slash_path_ignores_base_url_path(self):
        _, _, api = self.analyze({
            "src/com/ex/Net.kt": 'package com.ex\n\nobject Net {\n'
                                 '    val r = Retrofit.Builder().baseUrl("https://api.example.com/v1/").build()\n}\n',
            "src/com/ex/Api.kt": 'package com.ex\n\ninterface Api {\n    @GET("/health") fun health(): Call<String>\n'
                                 '    @GET("items") fun items(): Call<String>\n}\n',
        }, "--only", "api")
        self.assertEqual(api["servers"][0]["url"], "https://api.example.com/v1")
        self.assertEqual(api["paths"]["/health"]["get"]["servers"][0]["url"], "https://api.example.com")
        self.assertNotIn("servers", api["paths"]["/items"]["get"])


class HtmlRegressionTest(TempProjectTest):
    def test_payload_is_valid_json_with_html_like_text(self):
        out = os.path.join(self.root, "out")
        with redirect_stderr(io.StringIO()), redirect_stdout(io.StringIO()):
            md.main([SAMPLE, "-o", out, "-q", "--html", "--only", "screen", "--title", "a<!--b</script>c"])
        with open(os.path.join(out, "diagrams.html"), encoding="utf-8") as f:
            html = f.read()
        m = re.search(r'<script type="application/json" id="data">(.*?)</script>', html, re.S)
        self.assertEqual(json.loads(m.group(1))["title"], "a<!--b</script>c")

    def test_existing_mmd_needs_yes(self):
        out = os.path.join(self.root, "out")
        os.makedirs(os.path.join(out, "mmd"))
        keep = os.path.join(out, "mmd", "mine.mmd")
        open(keep, "w").close()
        with redirect_stderr(io.StringIO()), redirect_stdout(io.StringIO()), self.assertRaises(SystemExit):
            md.main([SAMPLE, "-o", out, "-q", "--only", "screen"])
        self.assertTrue(os.path.exists(keep))

    def test_stale_reports_are_removed(self):
        out = os.path.join(self.root, "out")
        with redirect_stderr(io.StringIO()), redirect_stdout(io.StringIO()):
            md.main([SAMPLE, "-o", out, "-q", "--html"])
            md.main([SAMPLE, "-o", out, "-q", "-y", "--only", "screen"])
        self.assertEqual(sorted(os.listdir(out)), ["README.md", "mmd", "screens.md"])

    def test_table_sort_is_keyboard_accessible(self):
        with open(os.path.join(HERE, "template.html"), encoding="utf-8") as f:
            tpl = f.read()
        self.assertIn("aria-sort", tpl)
        self.assertIn('<button type="button" data-c=', tpl)


if __name__ == "__main__":
    unittest.main()
