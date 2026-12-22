#!/usr/bin/env python3
"""android-code-reader のテスト: python3 -m unittest discover -p 'test_*.py'"""
import contextlib
import io
import itertools
import json
import os
import re
import sys
import tempfile
import time
import unittest

TOOL_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, TOOL_DIR)
sys.path.insert(0, os.path.join(TOOL_DIR, "testdata"))
import code_reader as cr  # noqa: E402
import random_program as rp  # noqa: E402

SAMPLE = os.path.join(TOOL_DIR, "testdata", "sample")
JAVA_DIR = os.path.join(SAMPLE, "app", "src", "main", "java", "com", "example")
KT = os.path.join(JAVA_DIR, "OrderPresenter.kt")
JAVA = os.path.join(JAVA_DIR, "LegacySync.java")
# ランダムなプログラムの数（もっと多く確かめるときは READER_SEEDS=2000 などを指定する）
SEEDS = int(os.environ.get("READER_SEEDS", "120"))
SEED_FROM = int(os.environ.get("READER_SEED_FROM", "0"))
OLD = os.path.join(SAMPLE, "app", "src", "old", "java", "com", "example", "Old.kt")


def analyze_source(src, kotlin=True, **kw):
    with tempfile.TemporaryDirectory() as d:
        path = os.path.join(d, "X.kt" if kotlin else "X.java")
        with open(path, "w", encoding="utf-8") as f:
            f.write(src)
        return cr.analyze([path], **kw)


def fn(data, name):
    return next(f for f in data["functions"] if f["name"] == name)


def conds(f, line):
    return [f["conditions"][c[0]]["text"] for c in f["lineConditions"].get(str(line), [])]


def line_of(f, text, nth=0):
    hits = [i for i, s in enumerate(f["source"]) if text in s]
    return f["startLine"] + hits[nth]


def var(f, name, kind=None):
    return next(v for v in f["variables"] if v["name"] == name and kind in (None, v["kind"]))


def run(argv):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            code = cr.main(argv)
        except SystemExit as e:
            code = e.code
    return code, out.getvalue(), err.getvalue()


class ConditionTest(unittest.TestCase):
    def test_sample_kotlin(self):
        f = fn(cr.analyze([KT]), "submit")
        base = ["`user` が null でない", "`view == null` が false", "`items.isEmpty()` が false"]
        self.assertEqual(conds(f, line_of(f, "if (view == null")), base[:1])
        self.assertEqual(conds(f, line_of(f, "var total")), base)
        self.assertEqual(conds(f, line_of(f, "total += item"))[3:],
                         ["`for (item in items)`（22 行目）の繰り返しの中", "`item.deleted` が false"])
        self.assertEqual(conds(f, line_of(f, 'log("too many")'))[3:],
                         ["`state` が `STATE_IDLE` / `STATE_ERROR` のどれかに一致", "`force` が false", "`retry > 3` が true"])
        self.assertIn("`onSuccess`（61 行目）が呼ばれたとき", conds(f, line_of(f, "state = STATE_DONE")))
        self.assertIn("`code != 200` が false", conds(f, line_of(f, "state = STATE_DONE")))
        self.assertIn("try（75 行目）の中で `IllegalStateException` が起きなかった", conds(f, line_of(f, "return state ==")))

    def test_stale(self):
        """条件のあとで変数に代入していれば、その変数を示す（別の枝の代入は数えない）。"""
        f = fn(cr.analyze([KT]), "submit")
        after = f["lineConditions"][str(line_of(f, "val request"))]
        self.assertTrue(any(c[1:] == [["state"]] for c in after))
        for text in ("STATE_SENDING -> return", 'log("unknown'):
            self.assertTrue(all(len(c) == 1 for c in f["lineConditions"][str(line_of(f, text))]), text)

    def test_sample_java(self):
        f = fn(cr.analyze([JAVA]), "sync")
        self.assertIn("`mode` が `0` / `1` / `2` のどれかに一致", conds(f, line_of(f, "done++")))     # fallthrough
        self.assertIn("`mode` が `0` / `1` のどれかに一致", conds(f, line_of(f, "count++")))
        self.assertIn("`dryRun` が false", conds(f, line_of(f, "return done")))
        self.assertEqual(conds(f, line_of(f, "save(errors)"))[-2:], ["`run`（54 行目）が呼ばれたとき", "`errors > 0` が false"])
        self.assertIn("`x.isEmpty()` が false", conds(f, line_of(f, "cache.remove(x)")))
        # ラムダの中の return は、ラムダの後ろの行の条件にならない
        self.assertFalse(any("x.isEmpty" in s for s in conds(f, line_of(f, "new Thread"))))

    def test_guards_and_elvis(self):
        f = fn(cr.analyze([KT]), "checkUser")
        self.assertEqual(conds(f, line_of(f, "requireNotNull")), [])
        self.assertEqual(conds(f, line_of(f, "return found")),
                         ["`id` が null でない", "`id.isNotEmpty()` が true",
                          "`api.find(id) ?: api.findOld(id)` が null でない"])

    def test_short_circuit(self):
        """&& の右辺の ?: return は、左辺が true のときだけ通る。"""
        f = analyze_source("fun f(a: Boolean, b: Int?) {\n  val x = a && g(b ?: return)\n  h()\n}\n")["functions"][0]
        self.assertEqual(conds(f, 3), ["次がすべて成り立つことはない: `a` が true かつ `b` が null"])

    def test_negated_and_not_split(self):
        src = "void f(boolean a, boolean b) {\n if (a && b) return;\n g();\n if (!(a || b)) return;\n h();\n}"
        f = analyze_source("class X {\n%s\n}" % src, kotlin=False)["functions"][0]
        self.assertEqual(conds(f, 4), ["`a && b` が false"])
        self.assertEqual(conds(f, 6), ["`a && b` が false", "`a || b` が true"])

    def evaluate(self, item, env):
        """条件が env で成り立つか。式でないもの（ループの中など）は None。"""
        if item["kind"] == "c":
            x = item["x"].replace("&&", " and ").replace("||", " or ").replace("!", " not ")
            return bool(eval(x, {}, dict(env))) == item["value"]
        if item["kind"] == "m":
            hit = env["m"] in [int(s) for s in item["labels"]]
            return hit == item["value"]
        if item["kind"] == "not":
            rs = [self.evaluate(x, env) for x in item["items"]]
            return None if None in rs else not all(rs)
        if item["kind"] == "dead":
            return False
        return None

    def test_random_programs(self):
        """ランダムな関数を実行し、通った行の条件がすべて成り立つことを確かめる。"""
        envs = [dict(zip("abcdem", v)) for v in itertools.product(*([(False, True)] * 5 + [range(4)]))]
        checked = 0
        for kotlin in (True, False):
            for seed in range(SEED_FROM, SEED_FROM + SEEDS):
                prog = rp.Program(seed, kotlin)
                f = analyze_source(prog.source, kotlin)["functions"][0]
                visited = {}
                for i, env in enumerate(envs):
                    prog.run(env, lambda line: visited.setdefault(line, set()).add(i))
                for line, ids in visited.items():
                    for c in f["lineConditions"].get(str(line), []):
                        item = f["conditions"][c[0]]
                        for i in ids:
                            r = self.evaluate(item, envs[i])
                            if r is False:
                                self.fail("seed %d %s 行 %d: %s\n%s\n%s" % (
                                    seed, "kt" if kotlin else "java", line, item["text"], envs[i],
                                    "\n".join("%3d %s" % (n + 1, s) for n, s in enumerate(prog.lines))))
                            checked += r is True
        self.assertGreater(checked, 100 * SEEDS)


class VariableTest(unittest.TestCase):
    def test_sample(self):
        f = fn(cr.analyze([KT]), "submit")
        self.assertEqual([(o[0], o[3]) for o in var(f, "total")["occ"]],
                         [(21, "d"), (24, "u"), (25, "r"), (31, "u"), (52, "r")])
        self.assertEqual([o[0] for o in var(f, "user", "field")["occ"]], [15])      # val user = user ?: … の右辺
        self.assertEqual([o[0] for o in var(f, "user", "local")["occ"]], [15, 51])
        self.assertEqual([o[0] for o in var(f, "item")["occ"]], [22, 23, 24, 24, 26])   # "${item.name}" も数える
        for v in f["variables"]:
            for l, c, n, _ in v["occ"]:
                self.assertEqual(f["source"][l - f["startLine"]][c:c + n], v["name"])

    def test_java(self):
        f = fn(cr.analyze([JAVA]), "sync")
        self.assertEqual([(o[0], o[3]) for o in var(f, "errors")["occ"]],
                         [(37, "r"), (38, "u"), (42, "w"), (44, "u"), (55, "r"), (56, "r")])
        self.assertEqual(var(f, "cache")["type"], "Map<String, List<String>>")
        self.assertEqual([o[0] for o in var(f, "skipped")["occ"]], [13, 19, 43, 44])

    def test_named_argument(self):
        f = analyze_source("fun f(x: Int, m: Map<String, Int>) {\n  g(x = 1, y = x)\n}\n")["functions"][0]
        self.assertEqual([(o[0], o[1], o[3]) for o in var(f, "x")["occ"]], [(1, 6, "d"), (2, 15, "r")])
        self.assertEqual(var(f, "x")["type"], "Int")


class ContextTest(unittest.TestCase):
    def ctx(self, f, line):
        return [(c["w"], c["s"], c["sure"]) for c in f["context"] if c["l"] == line]

    def test_sample(self):
        f = fn(cr.analyze([KT]), "submit")
        self.assertEqual(self.ctx(f, line_of(f, "it.length")), [("it", "`coupon`（`let` の it）", True)])
        self.assertEqual(self.ctx(f, line_of(f, "$it")), [("it", "`coupon`（`let` の it）", True)])
        self.assertEqual(self.ctx(f, line_of(f, "this.amount")), [("this", "`Request()`（`apply` の受け手）", True)])
        self.assertEqual(self.ctx(f, line_of(f, "it.isEnabled")),
                         [("it", "`setOnClickListener` から渡される引数", False)])
        self.assertIn("無名オブジェクト", self.ctx(f, line_of(f, "this.toString"))[0][1])

    def test_nested(self):
        src = ("class T {\n  fun f(xs: List<A>) {\n    xs.forEach {\n      it.b?.also { println(it) }\n      with(it) { g(this) }\n"
               "      it.run { h(this@T, it) }\n    }\n  }\n  fun Foo.e() = this.x\n}\n")
        data = analyze_source(src)
        f = fn(data, "f")
        self.assertEqual([c[1] for c in self.ctx(f, 4)], ["`xs` の要素（`forEach`）", "`it.b`（`also` の it）"])
        self.assertEqual([c[1] for c in self.ctx(f, 5)], ["`xs` の要素（`forEach`）", "`it`（`with` の受け手）"])
        self.assertEqual([c[1] for c in self.ctx(f, 6)],
                         ["`xs` の要素（`forEach`）", "クラス `T` のインスタンス", "`xs` の要素（`forEach`）"])
        self.assertEqual(self.ctx(fn(data, "e"), 9)[0][1], "拡張関数の受け手 `Foo`")


class StructureTest(unittest.TestCase):
    def test_outline(self):
        f = fn(cr.analyze([KT]), "submit")
        titles = [o["x"] for o in f["outline"]]
        self.assertIn("クーポンの割引を計算する", titles)
        when = next(o for o in f["outline"] if o["x"] == "状態ごとに送る")
        self.assertEqual([k["code"] for k in when["kids"]], ["STATE_IDLE, STATE_ERROR →", "STATE_SENDING →", "else →"])
        self.assertTrue(all(f["bodyLine"] <= o["l"] <= o["e"] <= f["endLine"] for o in f["outline"]))

    def test_calls(self):
        f = fn(cr.analyze([KT]), "submit")
        calls = {(c["recv"], c["name"]): c for c in f["calls"]}
        self.assertEqual(calls[("", "log")]["defs"], [106])
        self.assertEqual(calls[("api", "send")]["defs"], [])
        self.assertTrue(calls[("", "Request")]["ctor"])
        self.assertNotIn(("coupon", "let"), calls)

    def flat(self, nodes):
        for n in nodes or []:
            yield n
            for key in ("then", "els", "body", "final"):
                yield from self.flat(n.get(key))
            for key in ("branches", "catches"):
                for br in n.get(key, []):
                    yield from self.flat(br["body"])

    def test_flow(self):
        f = fn(cr.analyze([KT]), "submit")
        nodes = list(self.flat(f["flow"]))
        kinds = {n["t"] for n in nodes}
        self.assertEqual(kinds, {"simple", "jump", "if", "switch", "loop", "try", "lambda"})
        # 出口の数は、フローチャートの return / throw の数と合う
        self.assertEqual(sorted(n["l"] for n in nodes if n["t"] == "jump" and n["kw"] in ("return", "throw")
                                and n["l"] not in (54, 64)), sorted(e["l"] for e in f["exits"]))
        j = fn(cr.analyze([JAVA]), "sync")
        self.assertNotIn(28, [n["l"] for n in self.flat(j["flow"])])      # case の最後の break は、合流として描く
        sw = next(n for n in self.flat(j["flow"]) if n["t"] == "switch")
        self.assertEqual([(b["x"], b["fall"]) for b in sw["branches"]],
                         [("0, 1", True), ("2", False), ("3", False), ("default", False)])

    def test_metrics_match(self):
        """複雑度などは android-code-metrics と同じ。"""
        for path, kotlin in ((KT, True), (JAVA, False)):
            _, fns, _, _ = cr.cm.analyze_source(cr.cm.read_text(path), kotlin)
            got = {(f["name"], f["line"]): (f["complexity"], f["lines"], f["nesting"])
                   for f in cr.analyze([path])["functions"]}
            self.assertEqual(got, {(f["name"], f["line"]): (f["complexity"], f["lines"], f["nesting"]) for f in fns})

    def test_repository_samples(self):
        """リポジトリにあるサンプルすべてを、例外なく解析できる。"""
        root = os.path.dirname(TOOL_DIR)
        n = 0
        for d, _, names in os.walk(root):
            if "testdata" not in d:
                continue
            for name in names:
                if name.endswith((".kt", ".java")):
                    try:
                        data = cr.analyze([os.path.join(d, name)])
                    except cr.InputError as e:
                        self.assertIn("本体のある関数", str(e))
                        continue
                    json.dumps(data)
                    n += 1
        self.assertGreater(n, 50)

    def test_broken_source(self):
        """書きかけのソースでも止まらない。"""
        src = cr.cm.read_text(KT)
        for cut in range(200, len(src), 97):
            try:
                analyze_source(src[:cut])
            except cr.InputError:
                pass


class CliTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.html = os.path.join(self.tmp.name, "o.html")
        self.json = os.path.join(self.tmp.name, "o.json")

    def names(self, *argv):
        code, _, err = run([KT, "-q", "-o", self.html, "--json", self.json] + list(argv))
        self.assertEqual(code, 0, err)
        with open(self.json, encoding="utf-8") as f:
            return [x["name"] for x in json.load(f)["functions"]]

    def test_select(self):
        self.assertEqual(self.names(), ["submit", "checkUser", "label", "log", "notify"])
        self.assertEqual(self.names("-f", "label", "-f", "OrderPresenter.log"), ["label", "log"])
        self.assertEqual(self.names("--line", "66"), ["submit"])

    def test_html(self):
        self.names()
        with open(self.html, encoding="utf-8") as f:
            html = f.read()
        self.assertNotIn(cr.DATA_MARKER, html)
        self.assertIsNone(re.search(r"""(?:src|href)=["']https?://|@import|url\((?!#)""", html))

    def test_list(self):
        code, out, _ = run([KT, "--list"])
        self.assertEqual(code, 0)
        self.assertIn("OrderPresenter.submit", out.splitlines()[1])

    def test_errors(self):
        for argv in (["none.kt"], [SAMPLE], [KT, "-f", "nothing"], [KT, "--line", "1"], [KT, "--line", "0"],
                     [KT, JAVA, "--line", "3"], [KT, "--project", "none"], [KT, "--project", TOOL_DIR + "/testdata/none"],
                     [os.path.join(SAMPLE, "settings.gradle")], []):
            code, _, err = run(argv + ["-o", self.html])
            self.assertEqual((code, err[:4]), (2, "エラー:"), argv)
            self.assertFalse(os.path.exists(self.html))

    def test_variant_label(self):
        files = cr.analyze([KT, OLD])["files"]
        self.assertEqual([(f["path"].rsplit("/", 1)[1], f["variants"]) for f in files],
                         [("OrderPresenter.kt", ""), ("Old.kt", "ビルド外")])
        sample = os.path.join(os.path.dirname(TOOL_DIR), "android-common", "testdata", "variant-sample")
        self.assertEqual(cr.find_root(os.path.join(sample, "app", "src", "x.kt")), os.path.abspath(sample))

    def test_crlf_and_bom(self):
        path = os.path.join(self.tmp.name, "C.kt")
        with open(path, "wb") as f:
            f.write(b"\xef\xbb\xbffun f(a: Boolean) {\r\n  if (a) return\r\n  g()\r\n}\r\n")
        f = cr.analyze([path])["functions"][0]
        self.assertEqual(conds(f, 3), ["`a` が false"])
        self.assertEqual(f["source"][1], "  if (a) return")

    def test_speed(self):
        """1,000 行の関数でも数秒以内。"""
        body = "".join("  if (a%d == null || b) {\n    x += %d\n    if (x > 3) return\n  }\n  y.let { foo(it, x) }\n" % (i, i)
                       for i in range(200))
        t = time.time()
        analyze_source("fun f(b: Boolean) {\n  var x = 0\n%s}\n" % body)
        self.assertLess(time.time() - t, 10)


if __name__ == "__main__":
    unittest.main()
