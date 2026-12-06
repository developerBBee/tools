#!/usr/bin/env python3
"""
android-mermaid のテスト（標準ライブラリの unittest のみ）。

    python3 -m unittest -v test_mermaid_diagrams.py

testdata/sample（ダミーの Android プロジェクト）を解析し、バリアントで選ぶファイル、
クラス図・画面遷移図・ER 図・OpenAPI の内容が期待どおりかを確かめる。
"""
import io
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

    def test_bad_only(self):
        with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            md.parse_args([SAMPLE, "--only", "module"])


if __name__ == "__main__":
    unittest.main()
