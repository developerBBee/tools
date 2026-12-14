#!/usr/bin/env python3
"""
android-codestyle のテスト（標準ライブラリの unittest のみ）。

    python3 -m unittest -v test_codestyle.py

testdata/sample の .idea/codeStyles を解析し、言語ごとのまとめ方・値の読み替え・
import の並び・並び替えルール・codeStyleConfig.xml の判定・各出力を確かめる。
"""
import csv
import io
import json
import os
import re
import shutil
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout

import codestyle as cs

HERE = os.path.dirname(os.path.abspath(__file__))
SAMPLE = os.path.join(HERE, "testdata", "sample")
PROJECT_XML = os.path.join(SAMPLE, ".idea", "codeStyles", "Project.xml")


def section(data, key):
    return next(s for s in data["sections"] if s["key"] == key)


def item(data, key, name, source=None):
    for g in section(data, key)["groups"]:
        if source and g["source"] != source:
            continue
        for it in g["items"]:
            if it["name"] == name:
                return it
    raise KeyError(name)


class SampleTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = cs.scan(SAMPLE)

    def test_meta_and_paths(self):
        m = self.data["meta"]
        self.assertEqual(m["scheme"], "Project")
        self.assertEqual(m["version"], "173")
        self.assertEqual(m["project_xml"], os.path.join(".idea", "codeStyles", "Project.xml"))
        self.assertEqual(m["warnings"], [])

    def test_section_order(self):
        self.assertEqual([s["key"] for s in self.data["sections"]], ["general", "kotlin", "java", "xml"])
        self.assertEqual([g["title"] for g in section(self.data, "xml")["groups"]],
                         ["XML の固有設定", "Android の XML の設定", "共通の設定", "インデント"])

    def test_decode_values(self):
        d = self.data
        self.assertEqual(item(d, "general", "LINE_SEPARATOR")["display"], "LF（\\n）")
        self.assertEqual(item(d, "general", "FORMATTER_TAGS_ENABLED")["display"], "はい")
        self.assertEqual(item(d, "kotlin", "CALL_PARAMETERS_WRAP")["display"], "長い場合は 1 項目ずつ折り返す（5）")
        self.assertEqual(item(d, "kotlin", "WRAP_ON_TYPING")["display"], "折り返す（1）")
        self.assertEqual(item(d, "java", "BRACE_STYLE")["display"], "次の行（2）")
        self.assertEqual(item(d, "java", "IF_BRACE_FORCE")["display"], "常に付ける（3）")
        self.assertEqual(item(d, "xml", "FORCE_REARRANGE_MODE")["display"], "常に並び替える（1）")
        self.assertEqual(item(d, "kotlin", "NAME_COUNT_TO_USE_STAR_IMPORT")["display"],
                         "ワイルドカード import にしない（2147483647）")
        self.assertEqual(item(d, "kotlin", "CODE_STYLE_DEFAULTS", "JetCodeStyleSettings")["display"],
                         "Kotlin コーディング規約（KOTLIN_OFFICIAL）")

    def test_unknown_option_is_kept(self):
        it = item(self.data, "kotlin", "SOME_FUTURE_OPTION")
        self.assertEqual((it["label"], it["display"]), ("", "42"))

    def test_package_lists(self):
        self.assertEqual(item(self.data, "kotlin", "PACKAGES_TO_USE_STAR_IMPORTS")["entries"],
                         ["java.util.*", "kotlinx.android.synthetic.*（サブパッケージを含む）"])
        self.assertEqual(item(self.data, "kotlin", "PACKAGES_IMPORT_LAYOUT")["entries"][-1],
                         "別名つきの import（import ... as ...）すべて")
        self.assertEqual(item(self.data, "java", "IMPORT_LAYOUT_TABLE")["entries"],
                         ["android.*（サブパッケージを含む）", "（空行）", "その他すべての import", "（空行）",
                          "static その他すべての import"])

    def test_nested_options(self):
        it = item(self.data, "xml", "LAYOUT_SETTINGS")
        self.assertIsNone(it["entries"])
        self.assertEqual([(s["name"], s["display"]) for s in it["sub"]], [("INSERT_BLANK_LINE_BEFORE_TAG", "いいえ")])

    def test_arrangement(self):
        xml = section(self.data, "xml")["arrangement"]
        rules = [r for sec in xml["sections"] for r in sec["rules"]]
        self.assertEqual(rules[0]["match"], "名前: xmlns:android かつ XML 属性 かつ 名前空間: ^$")
        self.assertEqual(rules[2]["order"], "名前順")
        java = section(self.data, "java")["arrangement"]
        self.assertEqual(java["groups"], ["GETTERS_AND_SETTERS（元の順）"])
        self.assertEqual(java["sections"][0]["rules"][0]["match"], "FIELD かつ FINAL かつ PUBLIC かつ STATIC")

    def test_summary(self):
        sm = self.data["summary"]
        cards = {c[0]: c[1] for c in sm["cards"]}
        self.assertEqual(cards["使われる設定"], "Project.xml（プロジェクトの設定）")
        self.assertEqual(cards["右マージン"], "140")
        self.assertEqual(cards["設定されている項目"], "33")
        kt = next(l for l in sm["languages"] if l["key"] == "kotlin")
        self.assertEqual((kt["indent"], kt["continuation"], kt["right_margin"], kt["use_tab"]), ("4", "4", "120", "いいえ"))
        xml = next(l for l in sm["languages"] if l["key"] == "xml")
        self.assertEqual(xml["rules"], 3)
        self.assertEqual(len(sm["imports"]), 7)

    def test_editorconfig(self):
        ec = self.data["editorconfig"]
        self.assertEqual(ec["preamble"], [["root", "true"]])
        self.assertEqual([s["name"] for s in ec["sections"]], ["*", "*.{kt,kts}"])

    def test_outputs(self):
        with tempfile.TemporaryDirectory() as tmp:
            html, csv_path, js = (os.path.join(tmp, n) for n in ("a.html", "a.csv", "a.json"))
            with redirect_stderr(io.StringIO()):
                self.assertEqual(cs.main([SAMPLE, "-o", html, "--csv", csv_path, "--json", js]), 0)
            with open(html, encoding="utf-8") as f:
                page = f.read()
            self.assertNotIn(cs.DATA_MARKER, page)
            self.assertIsNone(re.search(r"(src|href)=\"https?:", page))
            with open(csv_path, encoding="utf-8-sig") as f:
                rows = list(csv.reader(f))
            self.assertEqual(rows[0], cs.CSV_HEADER)
            self.assertIn(["XML", "Android の XML の設定", "LAYOUT_SETTINGS.INSERT_BLANK_LINE_BEFORE_TAG",
                           "タグの前に空行を入れる", "いいえ", "false", "AndroidXmlCodeStyleSettings"], rows)
            self.assertIn(["全般", "全般", "LINE_SEPARATOR", "改行コード", "LF（\\n）", "\\n", "code_scheme"], rows)
            with open(js, encoding="utf-8") as f:
                self.assertEqual(json.load(f)["meta"]["scheme"], "Project")

    def test_text(self):
        out = io.StringIO()
        with redirect_stdout(out), redirect_stderr(io.StringIO()):
            cs.main([SAMPLE, "--text", "--no-html"])
        text = out.getvalue()
        self.assertIn("■ Kotlin", text)
        self.assertIn("    - kotlinx.android.synthetic.*（サブパッケージを含む）", text)
        self.assertIn("名前: .* かつ XML 属性 かつ 名前空間: .*（名前順）", text)


class InputTest(unittest.TestCase):
    def test_resolve_variants(self):
        for target in (SAMPLE, os.path.join(SAMPLE, ".idea"), os.path.dirname(PROJECT_XML), PROJECT_XML):
            root, proj, cfg = cs.resolve_paths(target)
            self.assertEqual(root, SAMPLE, target)
            self.assertEqual(proj, PROJECT_XML, target)
            self.assertTrue(cfg.endswith("codeStyleConfig.xml"), target)

    def test_not_found(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(FileNotFoundError):
                cs.scan(tmp)
            with redirect_stderr(io.StringIO()):
                self.assertEqual(cs.main([tmp, "--no-html"]), 1)

    def _project(self, tmp, config=None, project=None):
        d = os.path.join(tmp, ".idea", "codeStyles")
        os.makedirs(d)
        if project is not None:
            with open(os.path.join(d, "Project.xml"), "w", encoding="utf-8") as f:
                f.write(project)
        if config is not None:
            with open(os.path.join(d, "codeStyleConfig.xml"), "w", encoding="utf-8") as f:
                f.write(config)

    def test_ide_scheme_used(self):
        with tempfile.TemporaryDirectory() as tmp:
            shutil.copytree(os.path.join(SAMPLE, ".idea"), os.path.join(tmp, ".idea"))
            with open(os.path.join(tmp, ".idea", "codeStyles", "codeStyleConfig.xml"), "w", encoding="utf-8") as f:
                f.write('<component name="ProjectCodeStyleConfiguration"><state>'
                        '<option name="PREFERRED_PROJECT_CODE_STYLE" value="MyStyle" /></state></component>')
            data = cs.scan(tmp)
            self.assertIs(data["config"]["use_per_project"], False)
            self.assertEqual(data["config"]["preferred"], "MyStyle")
            with open(os.path.join(tmp, ".idea", "codeStyles", "codeStyleConfig.xml"), "w", encoding="utf-8") as f:
                f.write('<component name="ProjectCodeStyleConfiguration"><state>'
                        '<option name="USE_PER_PROJECT_SETTINGS" value="false" />'
                        '<option name="PREFERRED_PROJECT_CODE_STYLE" value="MyStyle" /></state></component>')
            data = cs.scan(tmp)
            self.assertEqual(data["summary"]["cards"][0][1], "IDE のスキーム「MyStyle」")
            self.assertTrue(any("MyStyle" in w for w in data["meta"]["warnings"]))
            self.assertIsNone(data["editorconfig"])

    def test_config_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            self._project(tmp, config='<component><state><option name="USE_PER_PROJECT_SETTINGS" value="true"/>'
                                      '</state></component>')
            data = cs.scan(tmp)
            self.assertIn("Project.xml がありません。IDE のスキームが使われます", data["meta"]["warnings"])
            self.assertEqual([s["key"] for s in data["sections"]], ["general"])

    def test_broken_xml(self):
        with tempfile.TemporaryDirectory() as tmp:
            self._project(tmp, project="<component><code_scheme>")
            data = cs.scan(tmp)
            self.assertTrue(any("XML として読めません" in w for w in data["meta"]["warnings"]))
            self.assertTrue(any("codeStyleConfig.xml がありません" in w for w in data["meta"]["warnings"]))

    def test_exported_scheme_and_other_tags(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "MyStyle.xml")
            with open(path, "w", encoding="utf-8") as f:
                f.write('<code_scheme name="MyStyle" version="173">'
                        '<option name="OTHER_INDENT_OPTIONS"><value><option name="INDENT_SIZE" value="2"/></value></option>'
                        '<UnknownSettings><option name="FOO" value="bar"/></UnknownSettings>'
                        '<codeStyleSettings language="Groovy"><option name="IF_BRACE_FORCE" value="1"/>'
                        '<arrangement><rules><section><rule><match><OR><NAME>a</NAME><NAME>b</NAME></OR></match>'
                        '</rule></section></rules></arrangement></codeStyleSettings></code_scheme>')
            data = cs.scan(path)
            self.assertEqual(data["meta"]["scheme"], "MyStyle")
            self.assertEqual([s["key"] for s in data["sections"]], ["general", "groovy", "__other__"])
            gen = item(data, "general", "OTHER_INDENT_OPTIONS")
            self.assertEqual(gen["sub"][0]["display"], "2")
            self.assertEqual(item(data, "groovy", "IF_BRACE_FORCE")["display"], "複数行の場合は付ける（1）")
            rule = section(data, "groovy")["arrangement"]["sections"][0]["rules"][0]
            self.assertEqual(rule["match"], "名前: a または 名前: b")
            self.assertEqual(section(data, "__other__")["groups"][0]["title"], "UnknownSettings")


if __name__ == "__main__":
    unittest.main()
