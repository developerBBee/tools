"""android-add-log のテスト（python3 -m unittest discover -p 'test_*.py'）。

testdata/sample をスクラッチの場所にコピーして実行する（元のサンプルは書き換えない）。
"""

import io
import json
import re
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from collections import Counter
from contextlib import redirect_stderr

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import add_log as al   # noqa: E402

SAMPLE = os.path.join(HERE, "testdata", "sample")
EXPECTED_PATCH = os.path.join(HERE, "testdata", "expected.patch")
PKG = "app/src/main/java/com/example/log/"


def run(argv):
    err = io.StringIO()
    with redirect_stderr(err):
        code = al.main(argv)
    return code, err.getvalue()


def read(path):
    with open(path, "rb") as f:
        return f.read()


def tree(root):
    out = {}
    for d, _, files in os.walk(root):
        if ".git" in d.split(os.sep):
            continue
        for n in files:
            p = os.path.join(d, n)
            out[os.path.relpath(p, root)] = read(p)
    return out


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.project = os.path.join(self.tmp, "sample")
        shutil.copytree(SAMPLE, self.project)
        self.out = os.path.join(self.tmp, "out")
        os.makedirs(self.out)

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def args(self, *extra, name="r"):
        o = self.out
        return [self.project, "-q", "-o", os.path.join(o, name + ".html"), "--patch", os.path.join(o, name + ".patch"),
                "--json", os.path.join(o, name + ".json")] + list(extra)

    def run_json(self, *extra, name="r"):
        code, err = run(self.args(*extra, name=name))
        self.assertEqual(code, 0, err)
        with open(os.path.join(self.out, name + ".json"), encoding="utf-8") as f:
            return json.load(f)

    def by_name(self, data):
        return {(c["file"].split("/")[-1], c["name"]): c for c in data["changes"]}


class AddTest(Base):
    def test_expected_patch(self):
        """サンプルの差分が期待結果と同じ（パスはプロジェクトのルートからの相対）。"""
        self.run_json()
        with open(os.path.join(self.out, "r.patch"), encoding="utf-8", newline="") as f:
            got = f.read()
        with open(EXPECTED_PATCH, encoding="utf-8", newline="") as f:
            self.assertEqual(got, f.read())

    def test_states(self):
        data = self.run_json()
        d = self.by_name(data)
        st = {k: v["state"] for k, v in d.items()}
        self.assertEqual(st[("MainActivity.kt", "MainActivity.onCreate")], "add")
        self.assertEqual(st[("MainActivity.kt", "MainActivity.reset")], "add")             # private も既定で対象
        self.assertTrue(d[("MainActivity.kt", "MainActivity.reset")]["private"])
        self.assertEqual(st[("MainActivity.kt", "MainActivity.run")], "add")               # 無名オブジェクトのメソッド
        self.assertEqual(st[("MainActivity.kt", "MainActivity.typed")], "convert")
        self.assertEqual(st[("MainActivity.kt", "MainActivity.chained")], "convert")
        self.assertEqual(st[("MainActivity.kt", "MainActivity.branch")], "convert")
        self.assertEqual(st[("MainActivity.kt", "MainActivity.price")], "convert")
        self.assertEqual(st[("MainActivity.kt", "MainActivity.untyped")], "review")
        self.assertEqual(st[("MainActivity.kt", "MainActivity.isReady")], "review")       # contract
        self.assertEqual(st[("MainActivity.kt", "MainActivity.already")], "update")   # 以前の形（行番号なし）を直す
        self.assertEqual(st[("MainActivity.kt", "MainActivity.Greeting")], "excluded")    # @Composable
        self.assertEqual(st[("MainActivity.kt", "MainActivity.toString")], "excluded")
        self.assertEqual(st[("MainActivity.kt", "MainActivity.equals")], "excluded")
        self.assertEqual(st[("MainActivity.kt", "MainActivity.hashCode")], "excluded")
        self.assertEqual(st[("MainActivity.kt", "MainActivity.create")], "add")            # companion object は名前に入れない
        self.assertEqual(st[("MainActivity.kt", "MainActivity.Inner.work")], "add")
        self.assertEqual(st[("MainActivity.kt", "MainActivity.name with spaces")], "add")
        self.assertEqual(st[("Shapes.kt", "Session.<init>")], "excluded")
        self.assertEqual(st[("Shapes.kt", "Shape.describe")], "add")
        labels = sorted(c["state"] for c in data["changes"] if c["name"] == "Color.label")
        self.assertEqual(labels, ["add", "review"])                                         # 型のない式本体は要確認
        self.assertEqual(st[("Utils.kt", "Utils.topLevel")], "add")                        # トップレベルはファイル名
        self.assertEqual(st[("OtherTimber.kt", "OtherTimber.go")], "review")               # 別の Timber
        self.assertEqual(st[("LegacyHelper.java", "LegacyHelper.call")], "add")            # 無名クラス
        self.assertEqual(st[("LegacyHelper.java", "LegacyHelper.Listener.onOther")], "add")
        self.assertEqual(st[("LegacyHelper.java", "LegacyHelper.toString")], "excluded")
        names = {k[1] for k in d}
        for absent in ("MainActivity.local", "Shape.area", "Base.run", "Callback.call", "LegacyHelper.Listener.onEvent",
                       "MainActivityTest.testSomething", "OldThing.old"):
            self.assertNotIn(absent, names)   # ローカル関数・本体なし・テスト・ビルド外

    def test_options(self):
        d = self.by_name(self.run_json("--include-constructors", "--include-composable", "--include-object-methods",
                                       "--exclude-private"))
        st = {k: v["state"] for k, v in d.items()}
        self.assertEqual(st[("MainActivity.kt", "MainActivity.Greeting")], "add")
        self.assertEqual(st[("MainActivity.kt", "MainActivity.toString")], "convert")
        self.assertEqual(st[("Shapes.kt", "Session.<init>")], "add")
        self.assertEqual(st[("MainActivity.kt", "MainActivity.reset")], "excluded")
        java = {c["line"]: c for c in self.run_json("--include-constructors", name="j")["changes"]
                if c["file"].endswith("LegacyHelper.java") and c["name"] == "LegacyHelper.<init>"}
        rows = [r["text"].strip() for c in java.values() for r in c["lines"]]
        # Java のコンストラクタは super() / this() の後ろに足す
        self.assertLess(rows.index("super();"), [i for i, r in enumerate(rows) if '"[add-log] LegacyHelper.<init> (' in r][0])

    def test_tests_and_variant(self):
        files = {c["file"] for c in self.run_json("--include-tests")["changes"]}
        self.assertIn("app/src/test/java/com/example/log/MainActivityTest.kt", files)
        data = self.run_json("--variant", "freeDebug", name="v")
        self.assertNotIn("app/src/paid/java/com/example/log/PaidFeature.kt", {c["file"] for c in data["changes"]})
        self.assertEqual(data["meta"]["skipped"]["variant"], 1)
        paid = self.by_name(self.run_json(name="all"))[("PaidFeature.kt", "PaidFeature.unlock")]
        self.assertIn("paid", paid["variants"])

    def test_timber_modules(self):
        """Timber を implementation / api で宣言しているモジュールのファイルだけに足す。"""
        data = self.run_json()
        meta = data["meta"]
        self.assertEqual(meta["timberModules"], [":app", ":core", ":legacy", ":ui"])
        self.assertEqual(meta["skipped"]["noTimber"], 1)
        files = {c["file"] for c in data["changes"]}
        self.assertIn("core/src/main/java/com/example/core/CoreLog.kt", files)          # KTS・カタログの別名・複数行の api
        self.assertIn("ui/src/main/java/com/example/ui/UiHelper.java", files)           # カタログのバンドル
        self.assertNotIn("feature/src/main/java/com/example/feature/FeatureScreen.kt", files)   # 宣言なし（コメントのみ）
        self.assertTrue(any(":feature" in w and ":core" in w and "api" in w for w in meta["warnings"]))
        d = self.by_name(data)
        # debugImplementation だけ: main のファイルにも足すが、release でコンパイルできないことを示す
        boot = d[("LegacyMain.java", "LegacyMain.boot")]
        self.assertEqual(boot["state"], "add")
        self.assertIn("release", boot["reason"])
        self.assertEqual(d[("DebugTools.java", "DebugTools.dump")]["reason"], "")
        self.assertEqual(d[("CoreLog.kt", "CoreLog.start")]["reason"], "")
        # --variant で release を選ぶと、debug だけに Timber のあるファイルは対象外
        rel = self.run_json("--variant", "freeRelease", name="rel")
        rel_files = {c["file"] for c in rel["changes"]}
        self.assertNotIn("legacy/src/main/java/com/example/legacy/LegacyMain.java", rel_files)
        self.assertIn("core/src/main/java/com/example/core/CoreLog.kt", rel_files)

    def test_lang_matches_html_filter(self):
        """HTML の言語の絞り込み（カードの切り替え）と、CLI の --lang の結果が同じ。"""
        full = self.run_json(name="full")
        for lang in al.LANGS:
            cli = self.run_json("--lang", lang, name=lang)
            ids = [c["id"] for c in cli["changes"]]
            self.assertEqual(ids, [c["id"] for c in full["changes"] if c["lang"] == lang])
            self.assertTrue(ids)

    def test_apply_matches_patch_and_is_idempotent(self):
        """--apply の結果と、差分を git apply した結果が同じ。もう一度実行しても足さない。"""
        other = os.path.join(self.tmp, "other")
        shutil.copytree(SAMPLE, other)
        self.run_json()
        subprocess.run(["git", "init", "-q"], cwd=other, check=True)
        subprocess.run(["git", "apply", os.path.join(self.out, "r.patch")], cwd=other, check=True)
        code, err = run(self.args("--apply", "-y", name="a"))
        self.assertEqual(code, 0, err)
        self.assertEqual(tree(self.project), tree(other))
        again = self.run_json(name="again")
        self.assertEqual(again["meta"]["selectedChanges"], 0)
        self.assertEqual(again["meta"]["states"]["exists"], 45)
        # CRLF・BOM・最後の改行なしのファイルの形を保つ
        crlf = read(os.path.join(self.project, PKG + "Crlf.kt"))
        self.assertTrue(crlf.startswith(b"\xef\xbb\xbf"))
        self.assertNotIn(b"\n", crlf.replace(b"\r\n", b""))
        self.assertIn(b'Timber.v("[add-log] Crlf.hello (Crlf.kt:7) <- %s", Throwable().stackTrace.getOrNull(1)?.let', crlf)
        self.assertIn(b') // android-add-log\r\n', crlf)
        self.assertFalse(read(os.path.join(self.project, PKG + "NoEol.kt")).endswith(b"\n"))

    def test_remove_restores(self):
        """--remove で、足したログと import を消す（目印のない Timber の import は残す）。"""
        before = tree(self.project)
        code, err = run(self.args("--apply", "-y", name="a"))
        self.assertEqual(code, 0, err)
        code, err = run(self.args("--remove", "--apply", "-y", name="rm"))
        self.assertEqual(code, 0, err)
        after = tree(self.project)
        for rel, raw in before.items():
            text = after[rel].decode("utf-8")
            self.assertNotIn(al.MARKER, text.replace('Timber.v("MainActivity.already") // android-add-log', ""), rel)
            if rel.endswith("MainActivity.kt"):
                self.assertIn("import timber.log.Timber\n", text)   # 目印のない import は残す
                continue
            if rel.endswith(("Shapes.kt", "Utils.kt", "LegacyHelper.java")):
                continue   # 式本体・1 行の本体は、ブロックの形のまま残る
            self.assertEqual(after[rel], raw, rel)

    def test_prefix(self):
        """メッセージの接頭辞: 既定は "[add-log] "。--prefix で変えられ、"" で付けない。"""
        d = self.by_name(self.run_json("--no-caller"))
        self.assertEqual(d[("MainActivity.kt", "MainActivity.onCreate")]["message"],
                         "[add-log] MainActivity.onCreate (MainActivity.kt:14)")
        with open(os.path.join(self.out, "r.patch"), encoding="utf-8") as f:
            self.assertIn('Timber.v("[add-log] MainActivity.onCreate (MainActivity.kt:14)") // android-add-log', f.read())
        none = self.run_json("--prefix", "", "--no-caller", name="none")
        with open(os.path.join(self.out, "none.patch"), encoding="utf-8") as f:
            text = f.read()
        self.assertIn('Timber.v("MainActivity.onCreate (MainActivity.kt:14)") // android-add-log', text)
        self.assertEqual(none["meta"]["prefix"], "")
        # Kotlin の $ と、両方の " をエスケープする
        self.run_json("--prefix", '$x "q" ', "--no-caller", name="esc")
        with open(os.path.join(self.out, "esc.patch"), encoding="utf-8") as f:
            text = f.read()
        self.assertIn('Timber.v("\\$x \\"q\\" MainActivity.onCreate (MainActivity.kt:14)") // android-add-log', text)
        self.assertIn('Timber.v("$x \\"q\\" LegacyHelper.run (LegacyHelper.java:34)"); // android-add-log', text)
        code, err = run(self.args("--prefix", "a\nb"))
        self.assertEqual(code, 2)
        self.assertTrue(err.startswith("エラー: "))

    def test_caller(self):
        """呼び出し元: 既定で、Tree を植えたときだけスタックトレースの 1 つ上のフレームを付ける。"""
        data = self.run_json()
        with open(os.path.join(self.out, "r.patch"), encoding="utf-8") as f:
            text = f.read()
        # Timber 5（app）の Kotlin は Timber.treeCount、Timber 4（legacy）の Kotlin は Timber.treeCount()
        # 呼び出し元は「クラス名.関数名 (ファイル名:行番号)」（パッケージを除いたクラス名）
        frame = ('Throwable().stackTrace.getOrNull(1)?.let { addLogFrame -> addLogFrame.className.substringAfterLast(\'.\') '
                 '+ "." + addLogFrame.methodName + " (" + addLogFrame.fileName + ":" + addLogFrame.lineNumber + ")" }')
        self.assertIn('if (Timber.treeCount > 0) Timber.v("[add-log] MainActivity.onCreate (MainActivity.kt:14) <- %s", '
                      + frame + ') // android-add-log', text)
        self.assertIn('if (Timber.treeCount() > 0) Timber.v("[add-log] LegacyKotlin.greet (LegacyKotlin.kt:8) <- %s", '
                      + frame + ') // android-add-log', text)
        # Java は Timber 4 / 5 とも Timber.treeCount()。フレームが足りなければ null
        self.assertIn('if (Timber.treeCount() > 0) { StackTraceElement[] addLogStack = new Throwable().getStackTrace(); '
                      'StackTraceElement addLogFrame = addLogStack.length > 1 ? addLogStack[1] : null; '
                      'Timber.v("[add-log] LegacyMain.boot (LegacyMain.java:7) <- %s", addLogFrame == null ? null : '
                      'addLogFrame.getClassName().substring(addLogFrame.getClassName().lastIndexOf(\'.\') + 1) + "." + '
                      'addLogFrame.getMethodName() + " (" + addLogFrame.getFileName() + ":" + addLogFrame.getLineNumber() '
                      '+ ")"); } // android-add-log', text)
        # inline 関数は自分のフレームが積まれないので、0 番目のフレームの「クラス名.関数名」を出す（行番号は出さない）
        self.assertIn('if (Timber.treeCount > 0) Timber.v("[add-log] Utils.typeName (Utils.kt:18) <- %s (inline)", '
                      'Throwable().stackTrace.getOrNull(0)?.let { addLogFrame -> '
                      'addLogFrame.className.substringAfterLast(\'.\') + "." + addLogFrame.methodName }) // android-add-log', text)
        d = self.by_name(data)
        self.assertEqual(d[("MainActivity.kt", "MainActivity.onCreate")]["message"],
                         "[add-log] MainActivity.onCreate (MainActivity.kt:14) <- <呼び出し元>")
        self.assertEqual(d[("Utils.kt", "Utils.typeName")]["message"],
                         "[add-log] Utils.typeName (Utils.kt:18) <- <呼び出し元> (inline)")
        self.assertFalse(any("バージョン" in w for w in data["meta"]["warnings"]))
        # 書式を使うので、接頭辞の % は %% にする
        self.run_json("--prefix", "100% ", name="pct")
        with open(os.path.join(self.out, "pct.patch"), encoding="utf-8") as f:
            self.assertIn('Timber.v("100%% MainActivity.onCreate (MainActivity.kt:14) <- %s"', f.read())
        # 呼び出し元の有無を切り替えると「行番号などを直す」になり、どちらの形も --remove で消せる
        run(self.args("--apply", "-y", name="a"))
        states = self.run_json("--no-caller", name="nc")["meta"]["states"]
        self.assertEqual((states["add"], states["update"], states["exists"]), (0, 45, 0))
        run(self.args("--no-caller", "--apply", "-y", name="a2"))
        self.assertEqual(self.run_json("--no-caller", name="nc2")["meta"]["states"]["exists"], 45)
        self.assertEqual(self.run_json(name="c2")["meta"]["states"]["update"], 45)
        run(self.args("--apply", "-y", name="a3"))
        rm = self.run_json("--remove", name="rm")
        self.assertEqual(rm["meta"]["states"]["remove"], 45)
        names = {(c["file"].split("/")[-1], c["name"]) for c in rm["changes"]}
        self.assertIn(("MainActivity.kt", "[add-log] MainActivity.onCreate (MainActivity.kt:14)"), names)
        self.assertIn(("Utils.kt", "[add-log] Utils.typeName (Utils.kt:18)"), names)
        run(self.args("--remove", "--apply", "-y", name="rm2"))
        for rel, raw in tree(self.project).items():
            self.assertNotIn(al.MARKER.encode(), raw, rel)

    def test_caller_unknown_version(self):
        """Timber のバージョンを読めないモジュールの Kotlin は Timber 5 の書き方にし、注意を出す。"""
        path = os.path.join(self.project, "legacy", "build.gradle")
        with open(path, encoding="utf-8") as f:
            text = f.read()
        with open(path, "w", encoding="utf-8") as f:
            f.write(text.replace("version: '4.7.1'", "version: timberVersion"))
        data = self.run_json()
        self.assertTrue(any("バージョン" in w and ":legacy" in w for w in data["meta"]["warnings"]))
        with open(os.path.join(self.out, "r.patch"), encoding="utf-8") as f:
            self.assertIn('if (Timber.treeCount > 0) Timber.v("[add-log] LegacyKotlin.greet', f.read())
        # --no-caller なら注意は出さない
        data = self.run_json("--no-caller", name="nc")
        self.assertFalse(any("バージョン" in w for w in data["meta"]["warnings"]))

    def test_remove_other_prefix(self):
        """接頭辞を変えて足したログも、--remove で消せる（目印で見分ける）。"""
        run(self.args("--prefix", "", "--apply", "-y", name="a"))
        again = self.run_json(name="again")["meta"]["states"]
        # 接頭辞が違っても二重に足さない。今の接頭辞に直す
        self.assertEqual((again["add"], again["convert"], again["update"], again["exists"]), (0, 0, 45, 0))
        data = self.run_json("--remove", name="rm")
        self.assertEqual(data["meta"]["states"]["remove"], 45)

    def check_links(self):
        """書き換えた後のファイルで、目印の付いたログの (ファイル名:行番号) がその行と同じか。数を返す。"""
        n = 0
        for d, _, files in os.walk(self.project):
            for name in files:
                if not name.endswith((".kt", ".java")):
                    continue
                with open(os.path.join(d, name), encoding="utf-8-sig") as f:
                    for i, line in enumerate(f.read().split("\n"), 1):
                        m = re.search(r'Timber\.v\(".* \((\S+):(\d+)\)(?: <- %s(?: \(inline\))?)?"', line)
                        if m and al.MARKER in line:
                            self.assertEqual((m.group(1), int(m.group(2))), (name, i), line)
                            n += 1
        return n

    def test_line_links(self):
        """メッセージの末尾の (ファイル名:行番号) は、書き換えた後のファイルでのログの行。ずれたら再実行で直す。"""
        check = self.check_links
        code, err = run(self.args("--apply", "-y", name="a"))
        self.assertEqual(code, 0, err)
        self.assertEqual(check(), 45)
        path = os.path.join(self.project, PKG + "MainActivity.kt")
        with open(path, encoding="utf-8") as f:
            text = f.read()
        with open(path, "w", encoding="utf-8") as f:
            f.write(text.replace("    private var count = 0\n", "    private var count = 0\n\n    // 追加\n", 1))
        data = self.run_json(name="moved")
        self.assertEqual(data["meta"]["states"]["update"], 16)
        self.assertEqual(data["meta"]["states"]["add"], 0)
        code, err = run(self.args("--apply", "-y", name="b"))
        self.assertEqual(code, 0, err)
        self.assertEqual(check(), 45)
        self.assertEqual(self.run_json(name="c")["meta"]["selectedChanges"], 0)

    def test_line_links_with_select(self):
        """一部だけを選んだときも、選んだ変更だけを当てた後の行になる。"""
        data = self.run_json()
        ids = [c["id"] for c in data["changes"] if c["selected"]][::3]
        sel = os.path.join(self.out, "sel.json")
        with open(sel, "w", encoding="utf-8") as f:
            json.dump({"tool": al.TOOL_NAME, "ids": ids}, f)
        code, err = run(self.args("--select", sel, "--apply", "-y", name="s"))
        self.assertEqual(code, 0, err)
        self.assertEqual(self.check_links(), len(ids))

    def test_select(self):
        data = self.run_json()
        ids = [c["id"] for c in data["changes"] if c["file"].endswith("Utils.kt") and c["selected"]][:1]
        sel = os.path.join(self.out, "sel.json")
        with open(sel, "w", encoding="utf-8") as f:
            json.dump({"tool": al.TOOL_NAME, "ids": ids + ["nope"]}, f)
        got = self.run_json("--select", sel, name="s")
        self.assertEqual([c["id"] for c in got["changes"] if c["selected"]], ids)
        self.assertTrue(any("--select" in w for w in got["meta"]["warnings"]))

    def test_errors(self):
        code, err = run(self.args("--variant", "nope"))
        self.assertEqual(code, 2)
        self.assertTrue(err.startswith("エラー: "))
        code, err = run([os.path.join(self.tmp, "missing"), "-q"])
        self.assertEqual(code, 2)
        bad = os.path.join(self.out, "bad.json")
        with open(bad, "w", encoding="utf-8") as f:
            json.dump({"tool": "other", "ids": []}, f)
        code, err = run(self.args("--select", bad))
        self.assertEqual(code, 2)
        self.assertTrue(err.startswith("エラー: "))

    def test_missing_dependency_warning(self):
        gradle = os.path.join(self.project, "app", "build.gradle")
        with open(gradle, encoding="utf-8") as f:
            text = f.read()
        with open(gradle, "w", encoding="utf-8") as f:
            f.write(text.replace("implementation 'com.jakewharton.timber:timber:5.0.1'", ""))
        data = self.run_json()
        self.assertTrue(any("Timber" in w and "依存" in w for w in data["meta"]["warnings"]))

    def test_skipped_files(self):
        """書き換えないファイルを、理由とともに JSON（HTML の「書き換えないファイル・注意」）に出す。"""
        data = self.run_json()
        got = {f["file"]: (f["kind"], f["detail"]) for f in data["skippedFiles"]}
        self.assertEqual(got, {
            "app/src/old/java/com/example/log/OldThing.kt": ("outside", ""),
            "app/src/test/java/com/example/log/MainActivityTest.kt": ("test", ""),
            "feature/src/main/java/com/example/feature/FeatureScreen.kt": ("noTimber", ":feature"),
        })
        sk = data["meta"]["skipped"]
        self.assertEqual(len(data["skippedFiles"]), sk["test"] + sk["outside"] + sk["noTimber"])
        self.assertTrue(all(f["reason"] == al.SKIP_REASONS[f["kind"]] for f in data["skippedFiles"]))
        # --lang・--variant で外したファイルも、理由つきで出す
        data = self.run_json("--lang", "java", "--variant", "freeDebug", name="j")
        kinds = Counter(f["kind"] for f in data["skippedFiles"])
        self.assertEqual(kinds["lang"], data["meta"]["skipped"]["lang"])
        self.assertGreater(kinds["lang"], 0)
        self.assertEqual(kinds["variant"], data["meta"]["skipped"].get("variant", 0))
        # 関数が見つからないファイル・{ } の数が合わないファイル
        tmp = tempfile.mkdtemp()
        try:
            proj = os.path.join(tmp, "p")
            shutil.copytree(SAMPLE, proj)
            d = os.path.join(proj, "app", "src", "main", "java", "com", "example", "log")
            with open(os.path.join(d, "Consts.kt"), "w", encoding="utf-8") as f:
                f.write("package com.example.log\n\nconst val A = 1\n")
            with open(os.path.join(d, "Broken.kt"), "w", encoding="utf-8") as f:
                f.write("package com.example.log\n\nclass Broken {\n    fun f() {\n        if (a) {\n    }\n}\n")
            out = os.path.join(tmp, "o.json")
            code, err = run([proj, "-q", "-o", os.path.join(tmp, "o.html"), "--patch", os.path.join(tmp, "o.patch"),
                             "--json", out])
            self.assertEqual(code, 0, err)
            with open(out, encoding="utf-8") as f:
                data = json.load(f)
            got = {f["file"].split("/")[-1]: f["kind"] for f in data["skippedFiles"]}
            self.assertEqual(got["Consts.kt"], "noFunctions")
            self.assertEqual(got["Broken.kt"], "unbalanced")
            self.assertTrue(any("Broken.kt" in w for w in data["meta"]["warnings"]))
        finally:
            shutil.rmtree(tmp)

    def test_html_and_csv(self):
        csv_path = os.path.join(self.out, "r.csv")
        code, err = run(self.args("--csv", csv_path))
        self.assertEqual(code, 0, err)
        with open(os.path.join(self.out, "r.html"), encoding="utf-8") as f:
            html = f.read()
        self.assertNotIn(al.DATA_MARKER, html)
        self.assertNotIn("http://", html.replace("http://www.w3.org", ""))
        self.assertNotIn("https://", html)
        with open(csv_path, encoding="utf-8-sig") as f:
            header = f.readline().strip().split(",")
        self.assertEqual(header, al.CSV_COLUMNS)


class ParseTest(unittest.TestCase):
    def kotlin(self, src):
        c = al.clean_source(src)
        return {f.name_pos and src[f.name_pos:f.name_pos + f.name_len] or f.name: f for f in al.parse_kotlin(c, "F")}

    def test_kotlin_headers(self):
        src = (
            "class A<T>(val x: Int = if (1 < 2) 1 else 2) : B(), C {\n"
            "    fun a(): Map<String, (Int) -> Unit> {\n        return emptyMap()\n    }\n"
            "    fun b(f: (Int) -> Unit = {}): Int\n        where T : Any = 1\n"
            "    abstract fun c(): Int\n"
            "    fun d() {\n        val s = \"}\"\n    }\n"
            "    val e: Int\n        get() {\n            fun local() {}\n            return 1\n        }\n"
            "}\n"
            "class NoBody(val y: Int)\n"
            "fun top() = Unit\n"
        )
        fs = self.kotlin(src)
        self.assertEqual(sorted(fs), ["a", "b", "d", "top"])
        self.assertEqual(fs["a"].kind, "block")
        self.assertEqual(fs["b"].kind, "expr")
        self.assertTrue(fs["b"].ret_type)
        self.assertFalse(fs["top"].ret_type)
        self.assertEqual(fs["top"].owner, ["F"])

    def test_string_templates(self):
        """文字列テンプレートの中の文字列・文字・コメントにある { } を、括弧として数えない。"""
        d = "$"
        lines = [
            'val a = "' + d + '{m["{"]}"',
            'val b = "' + d + '{if (x) "}" else "{"} and ' + d + '{"' + d + '{y}"}"',
            "val c = \"" + d + "{c == '{'}\"",
            'val e = """' + d + '{"{"}"""',
            'val g = "' + d + '{x /* { */}"',
        ]
        src = "class A {\n" + "".join("    " + x + "\n" for x in lines) + "    fun f() {\n    }\n}\n"
        c = al.clean_source(src)
        self.assertEqual(c.count("{"), c.count("}"))
        fs = self.kotlin(src)
        self.assertEqual(fs["f"].owner, ["A"])
        # Java のテキストブロック
        j = 'class J {\n    String s = """\n        {\n        """;\n    void f() {\n    }\n}\n'
        fs = {f.name: f for f in al.parse_java(al.clean_source(j, kotlin=False), "J")}
        self.assertEqual(fs["f"].owner, ["J"])

    def test_expr_end(self):
        cases = [
            ("x + 1\nfun next()", "x + 1"),
            ("a\n    .b()\n    ?.c()\nval z = 1", "a\n    .b()\n    ?.c()"),
            ("a ?: \n b\n}", "a ?: \n b"),
            ("x!!\nfun f()", "x!!"),
            ("try { a() } catch (e: Exception) { b() }\n", "try { a() } catch (e: Exception) { b() }"),
            ("\"a\" + \"}\"\n", "\"a\" + \"}\""),
            ("when (x) {\n  1 -> 2\n  else -> 3\n}\nfun g()", "when (x) {\n  1 -> 2\n  else -> 3\n}"),
        ]
        for src, want in cases:
            c = al.clean_source(src)
            self.assertEqual(src[:al.expr_end(c, 0)], want, src)

    def test_import_position(self):
        class SF(al.SourceFile):
            def __init__(self, text):   # noqa: N802 （ファイルを読まずに作る）
                self.path, self.raw, self.bom, self.text = "", text.encode(), False, text
                self.starts = [0] + [i + 1 for i, ch in enumerate(text) if ch == "\n"]
                if self.starts[-1] == len(text) and len(self.starts) > 1:
                    self.starts.pop()
                self.crlf, self.nl = False, "\n"
        src = "package p\n\nimport a.B\nimport zed.Q\n\nclass X\n"
        sf = SF(src)
        edits, why = al.import_edit(sf, al.clean_source(src), "kotlin")
        out = al.apply_edits(src, edits)
        self.assertIn("import a.B\nimport timber.log.Timber // android-add-log\nimport zed.Q\n", out)
        src = "import timber.log.*\nclass X\n"
        self.assertEqual(al.import_edit(SF(src), al.clean_source(src), "kotlin"), ([], ""))
        src = "@file:JvmName(\"U\")\n\nfun f() {}\n"
        out = al.apply_edits(src, al.import_edit(SF(src), al.clean_source(src), "kotlin")[0])
        self.assertTrue(out.startswith("@file:JvmName(\"U\")\n\nimport timber.log.Timber"))


class PerformanceTest(unittest.TestCase):
    def test_many_files(self):
        """600 ファイル（Kotlin と Java）で数秒以内に終わる。"""
        tmp = tempfile.mkdtemp()
        try:
            src = os.path.join(tmp, "p", "app", "src", "main", "java", "p")
            os.makedirs(src)
            with open(os.path.join(tmp, "p", "app", "build.gradle"), "w") as f:
                f.write("plugins { id 'com.android.application' }\nandroid { }\n"
                        "dependencies { implementation 'com.jakewharton.timber:timber:5.0.1' }\n")
            body = "".join("    fun f%d(x: Int): Int {\n        val s = \"{}\"\n        return x + %d\n    }\n\n"
                           % (i, i) for i in range(40))
            jbody = "".join("    int g%d(int x) {\n        return x + %d;\n    }\n\n" % (i, i) for i in range(40))
            for i in range(300):
                with open(os.path.join(src, "K%d.kt" % i), "w") as f:
                    f.write("package p\n\nimport a.B\n\nclass K%d {\n%s}\n" % (i, body))
                with open(os.path.join(src, "J%d.java" % i), "w") as f:
                    f.write("package p;\n\nclass J%d {\n%s}\n" % (i, jbody))
            t0 = time.time()
            plan = al.build_plan(os.path.join(tmp, "p"))
            al.make_patch(plan)
            self.assertEqual(plan["meta"]["selectedChanges"], 600 * 40)
            self.assertLess(time.time() - t0, 20)
        finally:
            shutil.rmtree(tmp)


if __name__ == "__main__":
    unittest.main()
