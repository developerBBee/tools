#!/usr/bin/env python3
"""
android-stale-tests のテスト（標準ライブラリの unittest のみ）。

    python3 -m unittest -v test_stale_tests.py

testdata/sample の判定結果（ファイルごとの状態・種類・テスト数・検出ルール）が
testdata/sample/expected.json と一致することと、各部品の動きを確かめる。
"""
import csv
import io
import json
import os
import shutil
import tempfile
import time
import unittest
from collections import defaultdict
from contextlib import redirect_stderr, redirect_stdout

import stale_tests as st

HERE = os.path.dirname(os.path.abspath(__file__))
SAMPLE = os.path.join(HERE, "testdata", "sample")
VARIANT_SAMPLE = os.path.join(HERE, os.pardir, "android-common", "testdata", "variant-sample")


def scan(root=SAMPLE, **kw):
    with redirect_stderr(io.StringIO()):
        return st.scan_project(root, verbose=False, **kw)


def write_files(root, files):
    for rel, text in files.items():
        path = os.path.join(root, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)


class SampleTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = scan()
        with open(os.path.join(SAMPLE, "expected.json"), encoding="utf-8") as f:
            cls.expected = json.load(f)
        cls.files = {f["path"]: f for f in cls.data["files"]}

    def test_files_match_expected(self):
        actual = {p: {"status": f["status"], "kind": f["kind"], "tests": f["tests"],
                      "rules": sorted({x["rule"] for x in f["findings"]})} for p, f in self.files.items()}
        self.assertEqual(actual, self.expected["files"])

    def test_sets_match_expected(self):
        actual = {s["module"] + "/" + s["set"]: sorted(x["rule"] for x in s["findings"]) for s in self.data["sets"]}
        self.assertEqual(actual, self.expected["sets"])

    def msgs(self, path, rule):
        return [x["msg"] for x in self.files[path]["findings"] if x["rule"] == rule]

    def test_legacy_test_details(self):
        p = "app/src/test/java/com/example/app/user/UserRepositoryLegacyTest.kt"
        self.assertIn("DateFormatter に formatDate が見つかりません", self.msgs(p, "missing-member"))
        self.assertTrue(any("repository.fetchUser" in m for m in self.msgs(p, "missing-instance-member")))
        self.assertTrue(any("R.string.old_title" in m for m in self.msgs(p, "missing-resource")))
        self.assertTrue(any(m.startswith("UserMapper ") for m in self.msgs(p, "unresolved-type")))
        lines = {x["rule"]: (x["line"], x["code"]) for x in self.files[p]["findings"]}
        self.assertEqual(lines["unresolved-import"], (5, "import com.example.app.user.cache.UserCache"))

    def test_argument_mismatch_details(self):
        p = "app/src/test/java/com/example/app/user/UserRepositoryArgsTest.kt"
        got = [(x["line"], x["rule"], x["msg"]) for x in self.files[p]["findings"]]
        self.assertEqual(got, [
            (15, "argument-mismatch", "User(...): 引数 3 個の呼び出しが宣言に合いません（宣言: User(id, name)）"),
            (17, "argument-mismatch", "User(...): 名前付き引数 userName が宣言にありません（宣言: User(id, name)）"),
            (22, "argument-mismatch", "UserRepository.create(...): 引数 0 個の呼び出しが宣言に合いません（宣言: create(api)）"),
            (16, "argument-mismatch-instance", "repository.loadUser(...)（UserRepository）: 名前付き引数 force が"
                                               "宣言にありません（宣言: loadUser(id)）"),
        ])

    def test_dependency_in_other_source_set(self):
        p = "app/src/androidTest/java/com/example/app/MockInAndroidTest.kt"
        self.assertTrue(any("test 用の依存関係にしかありません" in m for m in self.msgs(p, "missing-dependency")))

    def test_well_maintained_test_has_no_findings(self):
        self.assertEqual(self.files["app/src/test/java/com/example/app/user/UserRepositoryTest.kt"]["findings"], [])
        self.assertEqual(self.files["app/src/test/java/com/example/app/settings/SettingsViewModelTest.java"]["findings"],
                         [])

    def test_meta_counts(self):
        meta = self.data["meta"]
        self.assertTrue(meta["androidx"])
        counts = {s["id"]: s["count"] for s in meta["statuses"]}
        self.assertEqual(sum(counts.values()), meta["testFiles"])
        self.assertEqual(meta["helperFiles"], 2)


class OutputTest(unittest.TestCase):
    def test_html_csv_json(self):
        tmp = tempfile.mkdtemp()
        try:
            out = os.path.join(tmp, "r.html")
            with redirect_stderr(io.StringIO()):
                st.main([SAMPLE, "-o", out, "--csv", os.path.join(tmp, "r.csv"), "--json",
                         os.path.join(tmp, "r.json"), "--title", "T</script>"])
            with open(out, encoding="utf-8") as f:
                html = f.read()
            self.assertNotIn(st.DATA_MARKER, html)
            self.assertNotIn("T</script>", html)
            self.assertNotRegex(html, r"(?i)<(?:script|link)[^>]+(?:src|href)\s*=\s*[\"']?https?:")
            with open(os.path.join(tmp, "r.csv"), encoding="utf-8-sig") as f:
                rows = list(csv.reader(f))
            self.assertEqual(rows[0], st.CSV_HEADER)
            self.assertTrue(any(r[7] == "testInstrumentationRunner がない" for r in rows[1:]))
            with open(os.path.join(tmp, "r.json"), encoding="utf-8") as f:
                self.assertEqual(json.load(f)["meta"]["title"], "T</script>")
        finally:
            shutil.rmtree(tmp)


class OptionTest(unittest.TestCase):
    def test_exclude(self):
        data = scan(excludes=["feature-login/*"])
        self.assertFalse(any(f["module"] == ":feature-login" for f in data["files"]))

    def test_external_package(self):
        data = scan(external_packages=["com.example.feature.login.old"])
        f = next(f for f in data["files"] if f["path"].endswith("LoginViewModelTest.kt"))
        self.assertNotIn("unresolved-import", {x["rule"] for x in f["findings"]})

    def test_git_option_without_repo(self):
        tmp = tempfile.mkdtemp()
        try:
            shutil.copytree(SAMPLE, os.path.join(tmp, "s"))
            data = scan(os.path.join(tmp, "s"), use_git=True)
            self.assertTrue(data["meta"]["git"])
            self.assertTrue(all("gitTest" in f for f in data["files"]))
        finally:
            shutil.rmtree(tmp)


class ParseTest(unittest.TestCase):
    def parse(self, text, kotlin=True):
        ext, gen = defaultdict(set), set()
        ctx = st.parse_source(text, "a/src/main/java/X." + ("kt" if kotlin else "java"), "a", "main", "main",
                              kotlin, ext, gen)
        return ctx, ext, gen

    def test_kotlin_decls_and_members(self):
        ctx, ext, gen = self.parse(
            "package p\n"
            "enum class Color(val rgb: Int) { RED(1), GREEN(2); fun hex() = \"\" }\n"
            "data class User(val id: String, var name: String = \"\") {\n"
            "  fun greet() {}\n"
            "  companion object { const val MAX = 1; fun of() = User(\"\") }\n"
            "}\n"
            "fun String.shout() = this\n"
            "fun <T> T.debug() = this\n"
            "val topLevel = 1\n")
        decls = {d.name: d for d in ctx.decls}
        self.assertEqual(set(decls), {"Color", "User", "Companion"})
        self.assertTrue({"RED", "GREEN", "hex", "rgb"} <= decls["Color"].members)
        self.assertIn("enum", decls["Color"].kinds)
        self.assertTrue({"id", "name", "getName", "greet", "MAX", "of"} <= decls["User"].members)
        self.assertIn("data", decls["User"].kinds)
        self.assertEqual(ctx.toplevel, {"shout", "debug", "topLevel", "getTopLevel", "setTopLevel"})
        self.assertIn("shout", ext["String"])
        self.assertIn("debug", gen)

    def test_java_members(self):
        ctx, _, _ = self.parse(
            "package p;\n"
            "public class Repo extends Base implements Api {\n"
            "  private static final int LIMIT = 3;\n"
            "  private String name;\n"
            "  public Repo(String n) { this.name = n; }\n"
            "  public String getName() { if (true) { return name; } return null; }\n"
            "  static class Inner {}\n"
            "}\n", kotlin=False)
        repo = next(d for d in ctx.decls if d.name == "Repo")
        self.assertTrue({"LIMIT", "name", "getName", "Repo"} <= repo.members)
        self.assertNotIn("if", repo.members)
        self.assertEqual(repo.supers, ["Base", "Api"])
        self.assertIn("Inner", repo.nested)

    def test_backtick_names_are_ignored(self):
        ctx, _, _ = self.parse("package p\nclass T {\n  fun `Login Works When Valid`() {}\n}\n")
        self.assertNotIn("Login", ctx.code)

    def test_catalog(self):
        cat = st.parse_catalog(
            "[libraries]\n"
            "junit = { group = \"junit\", name = \"junit\", version = \"4\" }\n"
            "mockk-core = { module = \"io.mockk:mockk\" }\n"
            "truth = \"com.google.truth:truth:1.0\"\n"
            "[bundles]\n"
            "test = [\"junit\",\n  \"mockk-core\"]\n")
        self.assertEqual(cat.libs, {"junit": "junit:junit", "mockk.core": "io.mockk:mockk",
                                    "truth": "com.google.truth:truth:1.0"})
        self.assertEqual(cat.bundles["test"], ["junit", "mockk.core"])

    def test_dep_category(self):
        self.assertEqual(st.dep_category("testImplementation"), "unit")
        self.assertEqual(st.dep_category("androidTestImplementation"), "android")
        self.assertEqual(st.dep_category("debugImplementation"), "prod")
        self.assertEqual(st.dep_category("testFixturesApi"), "fixtures")
        self.assertIsNone(st.dep_category("kaptTest"))

    def test_dep_source_set(self):
        self.assertEqual(st.dep_source_set("testFreeImplementation"), "testFree")
        self.assertEqual(st.dep_source_set("implementation"), "main")
        self.assertEqual(st.dep_source_set("freeImplementation"), "free")
        self.assertEqual(st.dep_source_set("androidTestImplementation"), "androidTest")
        self.assertEqual(st.dep_source_set("testFixturesApi"), "testFixtures")

    def test_quoted_kts_configuration(self):
        # ケース 14: KTS の "testFreeImplementation"(...)
        mod = st.Module("app", 'dependencies {\n    "testFreeImplementation"("org.mockito:mockito-core:5.0.0")\n}\n')
        st.parse_dependencies(mod, {}, {})
        self.assertEqual([(sset, "mockito" in t) for t, sset in mod.deps["unit"]], [("testFree", True)])

    def test_set_kind(self):
        self.assertEqual(st.set_kind("test"), "test")
        self.assertEqual(st.set_kind("testDebug"), "test")
        self.assertEqual(st.set_kind("androidTest"), "androidTest")
        self.assertEqual(st.set_kind("sharedTest"), "shared")
        self.assertEqual(st.set_kind("testFixtures"), "fixtures")
        self.assertEqual(st.set_kind("debug"), "main")
        self.assertEqual(st.set_kind("testCommon", {"testCommon"}), "shared")


class SetKindTest(unittest.TestCase):
    def test_unregistered_dir_names_use_prefix_rule(self):
        # 登録されていないディレクトリも、接頭辞（と続く大文字）でテストかを判定する（docs/variant-support.md の P5）
        cases = {"test": "test", "testFree": "test", "androidTestDebug": "androidTest", "testFixtures": "fixtures",
                 "sharedTest": "shared", "testdata": "main", "testing": "main", "latest": "main", None: "main"}
        self.assertEqual({k: st.set_kind(k) for k in cases}, cases)


class BuildVariantTest(unittest.TestCase):
    """android-common/testdata/variant-sample（ケースの番号は CASES.md）。"""

    @classmethod
    def setUpClass(cls):
        cls.data = scan(VARIANT_SAMPLE)
        with open(os.path.join(HERE, "testdata", "variant-expected.json"), encoding="utf-8") as f:
            cls.expected = json.load(f)
        cls.files = {f["path"].rsplit("/", 1)[-1]: f for f in cls.data["files"]}

    def test_matches_expected(self):
        actual = {f["path"]: {"set": f["set"], "status": f["status"], "inLabel": f["inLabel"],
                              "findings": sorted(x["rule"] + ("@" + x["inLabel"] if x.get("inLabel") else "")
                                                 for x in f["findings"])} for f in self.data["files"]}
        self.assertEqual(actual, self.expected["files"])
        self.assertEqual({s["set"]: sorted(x["rule"] for x in s["findings"]) for s in self.data["sets"]},
                         self.expected["sets"])

    def test_kts_quoted_dependency_is_read(self):
        # ケース 14: testFree の Mockito は "testFreeImplementation"(...) で追加している
        self.assertEqual(self.files["FeatureGateTest.kt"]["findings"], [])

    def test_custom_source_dir_is_read(self):
        # ケース 3: PremiumHelper は flavors/paid/java にある
        self.assertEqual(self.files["PremiumTest.kt"]["status"], "ok")

    def test_shared_test_using_flavor_class(self):
        # ケース 12: src/test は全バリアント共通。free にしかない UpsellActivity は paid でコンパイルできない
        f = self.files["CrossVariantTest.kt"]
        x = next(x for x in f["findings"] if x["rule"] == "invisible-class")
        self.assertEqual((f["status"], x["sev"], x["inLabel"]), ("broken", "error", "paid"))
        self.assertIn("paid のバリアントで発生", x["msg"])
        self.assertEqual(len(x["in"]), 9)

    def test_flavor_test_using_other_flavor(self):
        # ケース 13: testPaid から free にしかないメンバー（FeatureGate.legacy）とクラスを使う
        f = self.files["PaidWrongTest.kt"]
        self.assertEqual(f["status"], "broken")
        self.assertEqual(f["inLabel"], "paid")
        msgs = {x["rule"]: x["msg"] for x in f["findings"]}
        self.assertIn("legacy", msgs["missing-member"])
        self.assertIn("UpsellActivity", msgs["invisible-class"])
        self.assertTrue(all("in" not in x for x in f["findings"]))  # このテストのバリアントすべてで当てはまる

    def test_selected_variant(self):
        free = scan(VARIANT_SAMPLE, variant="freeDevDebug")
        st_free = {f["path"].rsplit("/", 1)[-1]: f["status"] for f in free["files"]}
        self.assertEqual(st_free, {"CrossVariantTest.kt": "ok", "UtilTest.kt": "ok", "FeatureGateTest.kt": "ok",
                                   "DebugMenuTest.kt": "suspect"})
        paid = scan(VARIANT_SAMPLE, variant="paidProdRelease")
        st_paid = {f["path"].rsplit("/", 1)[-1]: f["status"] for f in paid["files"]}
        # release では androidTest はコンパイルされない（testBuildType は debug）
        self.assertEqual(st_paid, {"CrossVariantTest.kt": "broken", "UtilTest.kt": "ok", "PaidWrongTest.kt": "broken",
                                   "PremiumTest.kt": "ok"})
        self.assertEqual(paid["meta"]["variant"], "paidProdRelease")

    def test_html_selection_matches_cli_variant(self):
        # HTML でバリアントを選んだときの絞り込み（in で絞って状態を数え直す）が、--variant の結果と同じになる
        for name in ("freeLatestStaging", "paidDevDebug"):
            v = self.data["meta"]["variants"].index(name)
            expected = {f["path"]: f["status"] for f in scan(VARIANT_SAMPLE, variant=name)["files"]}
            actual = {}
            for f in self.data["files"]:
                if f["in"] is not None and v not in f["in"]:
                    continue
                fs = [x for x in f["findings"] if x.get("in") is None or v in x["in"]]
                sevs = {x["sev"] for x in fs}
                disabled = f["classIgnored"] or (f["tests"] and f["ignored"] >= f["tests"])
                actual[f["path"]] = ("broken" if "error" in sevs else "suspect" if "warning" in sevs
                                     else "disabled" if disabled else "ok")
            self.assertEqual(actual, expected, name)

    def test_unknown_variant_is_rejected(self):
        with self.assertRaises(st.av.VariantError):
            scan(VARIANT_SAMPLE, variant="freeDebug")   # ライブラリだけのバリアント名
        with tempfile.TemporaryDirectory() as d, redirect_stderr(io.StringIO()):
            self.assertEqual(st.main([VARIANT_SAMPLE, "--variant", "freeDebug", "-o", os.path.join(d, "o.html")]), 2)

    def test_list_variants(self):
        out = io.StringIO()
        with redirect_stdout(out):
            self.assertEqual(st.main([VARIANT_SAMPLE, "--list-variants"]), 0)
        self.assertIn("アプリ :app: freeDevDebug", out.getvalue())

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
            for i in range(200):
                files["app/src/main/java/com/example/v/Gen%d.kt" % i] = (
                    "package com.example.v\nclass Gen%d { fun a() = %d }\n" % (i, i))
                files["app/src/test/java/com/example/v/Gen%dTest.kt" % i] = (
                    "package com.example.v\nimport org.junit.Test\n"
                    "class Gen%dTest { @Test fun a() { Gen%d().a(); Gen%d().b() } }\n" % (i, i, i))
            write_files(root, files)
            t = time.time()
            data = scan(root)
            self.assertEqual(len(data["meta"]["variants"]), 2 * 33 * 3)
            self.assertLess(time.time() - t, 20)
            gen = next(f for f in data["files"] if f["path"].endswith("/Gen0Test.kt"))
            self.assertEqual([x["rule"] for x in gen["findings"]], ["missing-member"])
        finally:
            shutil.rmtree(tmp)


class ScenarioTest(unittest.TestCase):
    """小さなプロジェクトを作って、個別の判定を確かめる。"""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def run_scan(self, files):
        base = {
            "settings.gradle": "include ':app'\n",
            "app/build.gradle": "android { namespace 'com.acme.app'\n"
                                "  testOptions { unitTests.all { useJUnitPlatform() } } }\n"
                                "dependencies {\n  testImplementation deps.junit5\n"
                                "  testImplementation 'org.mockito:mockito-core:4.0.0'\n}\n",
            "build.gradle": "ext.deps = [junit5: 'org.junit.jupiter:junit-jupiter:5.10.0']\n",
            "app/src/main/java/com/acme/app/Repo.kt": "package com.acme.app\n\n"
                                                    "open class Base { fun baseCall() {} }\n"
                                                    "class Repo : Base() { fun load() {} }\n"
                                                    "class Ext : android.app.Activity() {}\n",
        }
        base.update(files)
        write_files(self.tmp, base)
        data = scan(self.tmp)
        return {f["path"].rsplit("/", 1)[-1]: f for f in data["files"]}

    def rules(self, f):
        return sorted({x["rule"] for x in f["findings"]})

    def test_inherited_members_and_external_super(self):
        files = self.run_scan({"app/src/test/java/com/acme/app/RepoTest.kt": (
            "package com.acme.app\n\n"
            "import org.junit.jupiter.api.Test\n"
            "import org.mockito.Mockito.mock\n\n"
            "class RepoTest {\n"
            "    private val repo: Repo = Repo()\n"
            "    private val ext: Ext = Ext()\n"
            "    @Test fun a() { repo.load(); repo.baseCall(); repo.removed(); ext.finish() }\n"
            "}\n")})
        f = files["RepoTest.kt"]
        self.assertEqual(self.rules(f), ["missing-instance-member"])
        self.assertIn("repo.removed", f["findings"][0]["msg"])

    def test_ext_dependency_resolved_and_junit5_enabled(self):
        files = self.run_scan({"app/src/test/java/com/acme/app/RepoTest.kt": (
            "package com.acme.app\n\nimport org.junit.jupiter.api.Test\n\n"
            "class RepoTest { @Test fun a() { Repo().load() } }\n")})
        self.assertEqual(self.rules(files["RepoTest.kt"]), [])

    def test_external_package_wildcard_disables_type_check(self):
        files = self.run_scan({
            "app/src/test/java/com/acme/app/RepoATest.kt": (
                "package com.acme.app\n\nimport org.junit.jupiter.api.*\n\n"
                "class RepoATest { @Test fun a() { Unknown() } }\n"),
            "app/src/test/java/com/acme/app/RepoBTest.kt": (
                "package com.acme.app\n\nimport org.junit.jupiter.api.Test\n\n"
                "class RepoBTest { @Test fun a() { Unknown() } }\n")})
        self.assertEqual(self.rules(files["RepoATest.kt"]), [])
        self.assertEqual(self.rules(files["RepoBTest.kt"]), ["unresolved-type"])

    def test_one_line_dependencies_block(self):
        files = self.run_scan({
            "app/build.gradle": "android { namespace 'com.acme.app' }\n"
                                "dependencies { testImplementation 'junit:junit:4.13.2' }\n",
            "app/src/test/java/com/acme/app/RepoTest.kt": (
                "package com.acme.app\n\nimport org.junit.Test\n\nclass RepoTest { @Test fun a() {} }\n")})
        self.assertEqual(self.rules(files["RepoTest.kt"]), [])

    def test_missing_dependency(self):
        files = self.run_scan({"app/src/test/java/com/acme/app/RepoTest.kt": (
            "package com.acme.app\n\nimport io.mockk.mockk\nimport org.junit.jupiter.api.Test\n\n"
            "class RepoTest { @Test fun a() { mockk<Repo>() } }\n")})
        f = files["RepoTest.kt"]
        self.assertEqual(self.rules(f), ["missing-dependency"])
        self.assertIn("MockK", f["findings"][0]["msg"])

    def test_ignored_methods(self):
        files = self.run_scan({"app/src/test/java/com/acme/app/RepoTest.kt": (
            "package com.acme.app\n\nimport org.junit.jupiter.api.Disabled\nimport org.junit.jupiter.api.Test\n\n"
            "class RepoTest {\n  @Disabled @Test fun a() {}\n  @Disabled\n  @Test fun b() {}\n}\n")})
        f = files["RepoTest.kt"]
        self.assertEqual(f["status"], "disabled")
        self.assertEqual((f["tests"], f["ignored"], f["classIgnored"]), (2, 2, False))

    def test_cross_module_test_class_is_invisible(self):
        files = self.run_scan({
            "settings.gradle": "include ':app', ':lib'\n",
            "lib/build.gradle": "android { namespace 'com.acme.lib' }\n",
            "lib/src/test/java/com/acme/lib/FakeClock.kt": "package com.acme.lib\n\nclass FakeClock\n",
            "app/src/test/java/com/acme/app/ClockTest.kt": (
                "package com.acme.app\n\nimport com.acme.lib.FakeClock\nimport org.junit.jupiter.api.Test\n\n"
                "class ClockTest { @Test fun a() { FakeClock() } }\n")})
        self.assertEqual(self.rules(files["ClockTest.kt"]), ["invisible-class", "subject-missing"])

    def test_java_test_calling_kotlin_facade(self):
        files = self.run_scan({
            "app/src/main/java/com/acme/app/Strings.kt": "package com.acme.app\n\nfun trimAll(s: String) = s\n",
            "app/src/test/java/com/acme/app/StringsTest.java": (
                "package com.acme.app;\n\nimport org.junit.jupiter.api.Test;\n\n"
                "public class StringsTest {\n  @Test public void a() { StringsKt.trimAll(\"a\"); StringsKt.gone(); }\n}\n")})
        f = files["StringsTest.java"]
        self.assertEqual(self.rules(f), ["missing-member"])
        self.assertIn("StringsKt に gone", f["findings"][0]["msg"])

    def test_dependency_only_for_one_flavor(self):
        # src/test（全バリアント）で、testFreeImplementation にしかない MockK を使う → paid のバリアントで見つからない
        files = self.run_scan({
            "app/build.gradle": "plugins { id 'com.android.application' }\n"
                                "android { namespace 'com.acme.app'\n  flavorDimensions 'tier'\n"
                                "  productFlavors { free { dimension 'tier' }\n paid { dimension 'tier' } } }\n"
                                "dependencies {\n  testImplementation 'junit:junit:4.13.2'\n"
                                "  testFreeImplementation 'io.mockk:mockk:1.13.0'\n}\n",
            "app/src/test/java/com/acme/app/RepoTest.kt": (
                "package com.acme.app\n\nimport org.junit.Test\nimport io.mockk.mockk\n\n"
                "class RepoTest { @Test fun a() { mockk<Repo>() } }\n")})
        x = next(x for x in files["RepoTest.kt"]["findings"] if x["rule"] == "missing-dependency")
        self.assertEqual(x["inLabel"], "paid")

    def test_unregistered_and_unused_test_dirs(self):
        # 登録されていない src/testOld と、testBuildType 以外の androidTestRelease はコンパイルされない
        files = self.run_scan({
            "app/build.gradle": "plugins { id 'com.android.application' }\nandroid { namespace 'com.acme.app' }\n"
                                "dependencies { testImplementation 'junit:junit:4.13.2'\n"
                                "  androidTestImplementation 'junit:junit:4.13.2' }\n",
            "app/src/testOld/java/com/acme/app/RepoTest.kt": (
                "package com.acme.app\n\nimport org.junit.Test\n\nclass RepoTest { @Test fun a() { Repo().load() } }\n"),
            "app/src/androidTestRelease/java/com/acme/app/BaseTest.kt": (
                "package com.acme.app\n\nimport org.junit.Test\n\nclass BaseTest { @Test fun a() { Repo().load() } }\n")})
        for name in ("RepoTest.kt", "BaseTest.kt"):
            self.assertEqual(self.rules(files[name]), ["not-in-build"], name)
            self.assertEqual(files[name]["inLabel"], "ビルド外")

    def test_shared_test_dir_registered_in_both(self):
        files = self.run_scan({
            "app/build.gradle": "plugins { id 'com.android.application' }\nandroid { namespace 'com.acme.app'\n"
                                "  sourceSets {\n    test { java.srcDirs += 'src/sharedTest/java' }\n"
                                "    androidTest { java.srcDirs += 'src/sharedTest/java' }\n  }\n}\n"
                                "dependencies { testImplementation 'junit:junit:4.13.2'\n"
                                "  androidTestImplementation 'junit:junit:4.13.2' }\n",
            "app/src/sharedTest/java/com/acme/app/ExtTest.kt": (
                "package com.acme.app\n\nimport org.junit.Test\n\nclass ExtTest { @Test fun a() { Repo().load() } }\n")})
        f = files["ExtTest.kt"]
        self.assertEqual((f["setKind"], f["findings"]), ("shared", []))

    def test_member_after_constructor_call(self):
        files = self.run_scan({"app/src/test/java/com/acme/app/RepoTest.kt": (
            "package com.acme.app\n\nimport org.junit.jupiter.api.Test\n\n"
            "class RepoTest { @Test fun a() { Repo().load(); Repo().gone(); Repo().baseCall() } }\n")})
        msgs = [x["msg"] for x in files["RepoTest.kt"]["findings"] if x["rule"] == "missing-member"]
        self.assertEqual(len(msgs), 1)
        self.assertIn("gone", msgs[0])

    ARG_MAIN = {
        "app/src/main/java/com/acme/app/Model.kt": (
            "package com.acme.app\n\n"
            "data class User(val id: Int, val name: String = \"\", val tags: List<String> = emptyList())\n"
            "open class Base(val x: Int) { fun baseCall(a: Int) {} }\n"
            "class Store(private val repo: Repo, val cache: Map<String, Int> = mapOf()) : Base(1) {\n"
            "    constructor(repo: Repo, a: Int, b: Int) : this(repo)\n"
            "    fun load(id: Int, force: Boolean = false): User = User(id)\n"
            "    fun load(name: String, block: (User) -> Unit) {}\n"
            "    fun many(vararg ids: Int) {}\n"
            "    fun withLambda(onDone: () -> Unit) {}\n"
            "    val callback: (Int) -> Unit = {}\n"
            "    companion object { fun create(repo: Repo): Store = Store(repo) }\n"
            "    class Inner(val v: Int)\n"
            "}\n"
            "object Config { fun setUp(env: String, debug: Boolean) {} }\n"
            "class Factory(val a: Int) { companion object { operator fun invoke(): Factory = Factory(1) } }\n"
            "fun formatUser(user: User, upper: Boolean = false): String = user.name\n"
            "fun pair(a: (Int, Int) -> Unit = { x, y -> }, b: Int = 0) {}\n"
            "open class Widget(ctx: Any) : android.view.View(ctx) { fun draw(x: Int) {} }\n"),
        "app/src/main/java/com/acme/app/Calc.java": (
            "package com.acme.app;\n\npublic class Calc {\n"
            "    public Calc(int base) {}\n    public Calc(int base, String name) { this(base); }\n"
            "    public int add(int a, int b) { return a + b; }\n"
            "    public int add(int a, int b, int c) { return a + b + c; }\n"
            "    public static int max(int... xs) { return 0; }\n"
            "    public void listen(Runnable r) {}\n"
            "    public void named(@Named(\"x, y\") String s, int b) {}\n}\n"),
    }

    def test_argument_mismatch_not_reported_for_valid_calls(self):
        files = dict(self.ARG_MAIN)
        files["app/src/test/java/com/acme/app/StoreTest.kt"] = (
            "package com.acme.app\n\nimport org.junit.jupiter.api.Test\n\n"
            "class FakeStore(repo: Repo) : Store(repo) {\n    fun extra() {}\n}\n\n"
            "class StoreTest {\n"
            "    private val store: Store = Store(\n        Repo(),\n        mapOf(\"a, b\" to 1)\n    )\n"
            "    private val w: Widget = Widget(1)\n"
            "    @Test fun a() {\n"
            "        Store(Repo(), 1, 2); Store(repo = Repo(), cache = mapOf())\n"
            "        User(1); User(1, \"a, b\"); User(id = 1, tags = listOf(\"x\")); User(1).copy(name = \"x\")\n"
            "        store.load(1); store.load(1, true); store.load(\"n\") { }; store.load(id = 1, force = false,)\n"
            "        store.load(if (1 < 2) 1 else 2); store.load(mapOf<String, Int>().size)\n"
            "        store.load(1)\n        {\n        }\n"
            "        store.many(); store.many(1, 2, 3); store.withLambda { }; store.baseCall(1); store.callback(1)\n"
            "        Store.create(Repo()); Config.setUp(\"dev\", true); Store.Inner(1); Factory()\n"
            "        formatUser(User(1)); formatUser(User(1), upper = true); pair(); pair({ a, b -> }, 1)\n"
            "        Calc(1).add(1, 2); Calc(1, \"x\"); Calc.max(1, 2, 3); Calc(1).listen { }; Calc(1).named(\"a\", 1)\n"
            "        w.draw()\n"
            "        val local = { x: Int -> x }\n        local(1)\n"
            "        object : Base(1) {}\n"
            "    }\n}\n")
        files["app/src/test/java/com/acme/app/CalcTest.java"] = (
            "package com.acme.app;\n\nimport org.junit.jupiter.api.Test;\n\n"
            "public class CalcTest {\n    @Test public void a() {\n"
            "        Calc c = new Calc(1);\n        c.add(1, 2);\n        new Calc(1, \"x, y\");\n"
            "        Calc.max();\n        new User(1, \"x\", null);\n        new Store(null);\n    }\n}\n")
        files = self.run_scan(files)
        self.assertEqual(files["StoreTest.kt"]["findings"], [])
        self.assertEqual(files["CalcTest.java"]["findings"], [])

    def test_argument_mismatch_reported(self):
        files = dict(self.ARG_MAIN)
        files["app/src/test/java/com/acme/app/StoreTest.kt"] = (
            "package com.acme.app\n\nimport org.junit.jupiter.api.Test\n\n"
            "class StoreTest {\n"
            "    private val store: Store = Store(Repo())\n"
            "    @Test fun a() {\n"
            "        Store()\n"
            "        User(); User(1, \"a\", listOf(), 3); User(userId = 1)\n"
            "        store.load(); store.load(1, true, 3); store.baseCall(); store.withLambda(1) { }\n"
            "        Store.create(); Config.setUp(\"dev\"); Store.Inner()\n"
            "        formatUser(); formatUser(User(1), lower = true)\n"
            "        Calc(); Calc(1).add(1)\n"
            "    }\n}\n")
        files["app/src/test/java/com/acme/app/CalcTest.java"] = (
            "package com.acme.app;\n\nimport org.junit.jupiter.api.Test;\n\n"
            "public class CalcTest {\n    @Test public void a() {\n"
            "        Calc c = new Calc(1);\n        c.add(1);\n        new Calc();\n        new User();\n    }\n}\n")
        files = self.run_scan(files)
        got = sorted((x["rule"], x["msg"].split(":")[0]) for x in files["StoreTest.kt"]["findings"])
        A, I = "argument-mismatch", "argument-mismatch-instance"
        self.assertEqual(got, sorted([
            (A, "Store(...)"), (A, "User(...)"), (A, "User(...)"), (A, "User(...)"),
            (I, "store.load(...)（Store）"), (I, "store.load(...)（Store）"), (I, "store.baseCall(...)（Store）"),
            (I, "store.withLambda(...)（Store）"),
            (A, "Store.create(...)"), (A, "Config.setUp(...)"), (A, "Store.Inner(...)"),
            (A, "formatUser(...)"), (A, "formatUser(...)"), (A, "Calc(...)"), (A, "Calc(...).add(...)")]))
        msgs = [x["msg"] for x in files["StoreTest.kt"]["findings"]]
        self.assertIn("User(...): 名前付き引数 userId が宣言にありません（宣言: User(id, name = …, tags = …)）", msgs)
        self.assertIn("formatUser(...): 名前付き引数 lower が宣言にありません（宣言: formatUser(user, upper = …)）", msgs)
        self.assertIn("Store(...): 引数 0 個の呼び出しが宣言に合いません（宣言: Store(repo, cache = …) / "
                      "Store(repo, a, b)）", msgs)
        self.assertEqual(len(msgs), 15)
        self.assertEqual(files["StoreTest.kt"]["status"], "broken")
        java = sorted((x["rule"], x["msg"].split(":")[0]) for x in files["CalcTest.java"]["findings"])
        self.assertEqual(java, [(A, "Calc(...)"), (A, "User(...)"), (I, "c.add(...)（Calc）")])

    def test_argument_mismatch_only_in_one_flavor(self):
        # free と paid で引数の違う Store がある → src/test の Store(1) は paid でだけ合わない
        files = self.run_scan({
            "app/build.gradle": "plugins { id 'com.android.application' }\n"
                                "android { namespace 'com.acme.app'\n  flavorDimensions 'tier'\n"
                                "  productFlavors { free { dimension 'tier' }\n paid { dimension 'tier' } } }\n"
                                "dependencies { testImplementation 'junit:junit:4.13.2' }\n",
            "app/src/free/java/com/acme/app/Store.kt": "package com.acme.app\n\nclass Store(val a: Int)\n",
            "app/src/paid/java/com/acme/app/Store.kt": "package com.acme.app\n\nclass Store(val a: Int, val b: Int)\n",
            "app/src/test/java/com/acme/app/StoreTest.kt": (
                "package com.acme.app\n\nimport org.junit.Test\n\nclass StoreTest { @Test fun a() { Store(1) } }\n"),
            "app/src/testPaid/java/com/acme/app/PaidStoreTest.kt": (
                "package com.acme.app\n\nimport org.junit.Test\n\nclass PaidStoreTest { @Test fun a() { Store(1, 2) } }\n")})
        x = [x for x in files["StoreTest.kt"]["findings"] if x["rule"] == "argument-mismatch"]
        self.assertEqual(len(x), 1)
        self.assertEqual(x[0]["inLabel"], "paid")
        self.assertIn("（paid のバリアントで発生）", x[0]["msg"])
        self.assertEqual(files["PaidStoreTest.kt"]["findings"], [])


class ArgumentParseTest(unittest.TestCase):
    def test_parse_params(self):
        self.assertEqual(st.parse_params("@Ann(\"x\") val a: Map<String, Int> = mapOf(), vararg b: Int, "
                                         "c: (Int, Int) -> Unit = { x, y -> }", True),
                         [("a", True, False), ("b", False, True), ("c", True, False)])
        self.assertEqual(st.parse_params("final java.util.Map<String, Integer> m, String... rest", False),
                         [("m", False, False), ("rest", False, True)])
        self.assertIsNone(st.parse_params("1, 2", False))
        self.assertEqual(st.parse_params("", True), [])

    def test_sig_accepts(self):
        sig = st.Sig([("a", False, False), ("b", True, False), ("f", False, False)], True)
        self.assertTrue(st.sig_accepts(sig, 1, [], True))          # f(1) { }
        self.assertTrue(st.sig_accepts(sig, 2, ["f"], False))
        self.assertFalse(st.sig_accepts(sig, 1, [], False))        # f が足りない
        self.assertFalse(st.sig_accepts(sig, 1, ["a"], True))      # a に 2 回
        self.assertFalse(st.sig_accepts(sig, 3, [], True))
        java = st.Sig([("xs", False, True)], False)
        self.assertTrue(st.sig_accepts(java, 0, [], False))
        self.assertTrue(st.sig_accepts(java, 5, [], False))
        self.assertTrue(st.sig_accepts(java, 0, ["anything"], False))   # Java の宣言への名前付き引数は判定しない

    def test_parse_call(self):
        body = 'f(a, b = 1) { }\ng(*xs)\nh(1)\n{ }\nk(a < b, c)'
        self.assertEqual(st.parse_call(body, 1, True), (1, ["b"], True))
        self.assertIsNone(st.parse_call(body, body.index("g(") + 1, True))
        self.assertIsNone(st.parse_call(body, body.index("h(") + 1, True))
        self.assertEqual(st.parse_call(body, body.index("k(") + 1, True), (2, [], False))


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
    def test_tokenize(self):
        lits = []
        out = st.tokenize(NESTED_TEMPLATE_SRC, True, lits)
        self.assertEqual(len(out), len(NESTED_TEMPLATE_SRC))
        self.assertEqual((out.count("{"), out.count("}")), (2, 2))
        self.assertIn('"${m["{"]}"', [NESTED_TEMPLATE_SRC[a:b] for a, b in lits])

if __name__ == "__main__":
    unittest.main()
