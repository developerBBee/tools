#!/usr/bin/env python3
"""android_reflection のテスト（標準ライブラリの unittest のみ）。

    python3 -m unittest -v test_android_reflection.py

判定の期待結果は testdata/reflection-sample の行末の印（val: / vis:）にあり、各ツールのテストが比べる。
"""
import time
import unittest

import android_reflection as ar


def index(*sources, **kw):
    i = ar.ReflectionIndex(kw.get("ignore", ()))
    for n, src in enumerate(sources):
        i.add_source("F%d.kt" % n, src, java=kw.get("java", False))
    if "keep" in kw:
        i.add_keep_rules("p.pro", kw["keep"])
    i.finish()
    return i


class LiteralTest(unittest.TestCase):
    def test_split_literals(self):
        src = 'f("a${g("b")}c", "d\\"e", """r"x\ny""", \'"\', "z") // "no"\n/* "n" */ "$q w"'
        code, lits = ar.split_literals(src)
        self.assertEqual(len(code), len(src))
        self.assertEqual([p for p, c in enumerate(code) if c == "\n"], [p for p, c in enumerate(src) if c == "\n"])
        self.assertEqual([v for _p, v in lits], ["b", 'd\\"e', 'r"x\ny', "z", "$q w"])
        self.assertIn("g(", code)
        self.assertNotIn("no", code)


class ClassTest(unittest.TestCase):
    def test_declarations(self):
        i = index("package a.b\n@Keep\n@Foo(x = [1])\ndata class A(\n  val cb: () -> B = {},\n  val m: Map<C, D>\n)\n"
                  "  : Base<E>(1), I by x {\n  val f = F()\n  fun g() { val local: Z? = null }\n  class N : A\n}\nclass P\nclass 日本 : P()")
        a = i.classes["A"]
        self.assertEqual(a.fqs, {"a.b.A"})
        self.assertEqual(i.classes["N"].fqs, {"a.b.A$N"})
        self.assertEqual(a.annotations, {"Keep", "Foo"})
        self.assertEqual(a.supers, {"Base", "E", "I"})
        self.assertEqual(a.types, {"B", "Map", "C", "D", "F"})
        self.assertEqual((i.classes["P"].supers, i.classes["日本"].supers), (set(), {"P"}))

    def test_java_fields(self):
        i = index("package a;\npublic class M extends Base implements I {\n  @SerializedName(\"x\") private List<Item> items;\n"
                  "  void f(Other o) { Local l; }\n}", java=True)
        self.assertEqual(i.classes["M"].supers, {"Base", "I"})
        self.assertIn("Item", i.classes["M"].types)
        self.assertFalse({"Other", "Local"} & i.classes["M"].types)
        self.assertIn("M", i.models)

    def test_from_xml(self):
        i = index("class X(val c: Y?)\nclass Y\nclass Z\nval x = gsonXml.fromXml(s, X::class.java)")
        self.assertEqual(set(i.models), {"X", "Y"})

    def test_ignore(self):
        src = 'class A { var xx = 0 }\nval t = object : TypeToken<A>() {}\nval k = B::class.java\nclass B\nval n = "xx"'
        keep = "-keep class A"
        i = index(src, keep=keep)
        self.assertEqual((len(i.class_reasons("A")), len(i.class_reasons("B")), len(i.name_reasons("xx", "prop"))), (2, 1, 1))
        for kind, want in (("model", (1, 1, 1)), ("keep", (1, 1, 1)), ("class", (2, 0, 1)), ("string", (2, 1, 0)),
                           ("all", (0, 0, 0))):
            i = index(src, keep=keep, ignore=[kind])
            self.assertEqual((len(i.class_reasons("A")), len(i.class_reasons("B")), len(i.name_reasons("xx", "prop"))),
                             want, kind)

    def test_property_names(self):
        for lit, name, kind, hit in (("open", "isOpen", "prop", True), ("setAge", "age", "prop", True),
                                     ("age", "setAge", "fun", True), ("tings", "settings", "fun", False),
                                     ("up", "setup", "fun", False), ("age", "Age", "class", False)):
            self.assertEqual(bool(index('val a = "%s"' % lit).name_reasons(name, kind)), hit, (lit, name))


class WrapperTest(unittest.TestCase):
    """fromJson などを包んだ関数・クラスの呼び出し元。"""

    def models(self, *sources, **kw):
        return set(index(*sources, **kw).models)

    CONV = ("class A(val b: B)\nclass B\nclass C\n"
            "class Conv(val xml: GsonXml) { fun <T> parse(s: String, c: Class<T>): T = xml.fromXml(s, c) }\n")

    def test_function(self):
        i = index(self.CONV + "fun f(conv: Conv) { conv.parse(s, A::class.java) }")
        self.assertEqual(set(i.models), {"A", "B"})
        self.assertIn("ラッパー Conv.parse に渡している（F0.kt:5）", i.models["A"])

    def test_forms(self):
        a, use = "class A\n", "\nfun f() { %s }"
        for decl, call in (
                ("fun <T : Any> p(s: String, c: KClass<T>): T? {\n  return try { g.fromJson(s, c.java) } catch (e: E) { null }\n}",
                 "p(s, A::class)"),
                ("fun <T> p(s: String, t: Type): T {\n  val x = 1\n  return g.fromJson(s, t)\n}", "p<A>(s, t)"),
                ("fun <T> p(s: String, c: Class<T>, d: T? = null): T =\n  g\n    .fromJson(s, c)", "p(s, A::class.java)"),
                ("fun <T> p(s: String, c: Class<T>): List<T> = g.fromJson(s, TypeToken.getParameterized(L, c).type)",
                 "p(s, c = A::class.java)"),
                ("inline fun <reified T> Gson.fromJson(s: String): T = fromJson(s, T::class.java)", "val a: A = g.fromJson(s)"),
                ("inline fun <reified T> p(s: String): T = g.fromJson(s, object : TypeToken<T>() {}.type)", "p<List<A>>(s)"),
                ("fun <T> q(s: String, c: Class<T>): T = g.fromJson(s, c)\nfun <T> p(s: String, c: Class<T>): T = q(s, c)",
                 "p(s, A::class.java)"),
                ("fun <T> p(s: String, c: Class<T>): T = g.fromJson(s, c)", "p(s, Array<A>::class.java)"),
                ("class P<T>(val c: Class<T>) { fun r() = g.fromJson(s, c) }", "P(A::class.java)"),
                ("open class P<T>(val c: Class<T>) { fun r() = g.fromJson(s, c) }\nopen class Q<T>(c: Class<T>) : P<T>(c)",
                 "Q(A::class.java)"),
                ("abstract class P<T> { abstract val c: Class<T>\n fun r() = g.fromJson(s, c) }", "object : P<A>() {}")):
            self.assertIn("A", self.models(a + decl + use % call), decl)

    def test_expected_type(self):
        w = "class A\ninline fun <reified T> p(s: String): T = g.fromJson(s, T::class.java)\n"
        for use in ("val a: A? = p(s)", "fun f(): A = p(s)", "fun f(): List<A> {\n  return p(s)\n}",
                    "class X { private var a: A? = null\n fun f() { a = p(s) } }"):
            self.assertIn("A", self.models(w + use), use)

    def test_interface_and_receiver(self):
        src = self.CONV + ("interface I { fun <T> read(s: String, c: Class<T>): T }\n"
                           "class J : I { override fun <T> read(s: String, c: Class<T>): T = g.fromJson(s, c) }\n"
                           "class N : I { override fun <T> read(s: String, c: Class<T>): T = c.newInstance() }\n")
        for use, want in (("fun f(i: I) = i.read(s, C::class.java)", True), ("fun f(n: N) = n.read(s, C::class.java)", False),
                          ("fun f(l: Lazy<Conv>) = l.value.parse(s, C::class.java)", True),
                          ("val conv = Conv(x)\nval a = conv.parse(s, C::class.java)", True),
                          ("val a = Conv(x).parse(s, C::class.java)", True), ("val a = Other(x).parse(s, C::class.java)", False),
                          ("fun f(o: Other) = o.parse(s, C::class.java)", False), ("val a = Other.parse(s, C::class.java)", False),
                          ("fun f(c: Conv) = c.parse(C::class.java)", False)):
            self.assertEqual("C" in self.models(src + use), want, use)

    def test_not_wrappers(self):
        # エラーの本文だけを読む共通関数・ViewModel を受け取る同じ名前の関数
        src = ("class R\nclass Err\nclass Vm : ViewModel()\nclass P { fun <T> get(c: Class<T>): T = g.fromJson(s, c) }\n"
               "suspend fun <T> safe(b: suspend () -> T): T = try { b() } catch (e: E) { g.fromJson(e.s, Err::class.java); throw e }\n"
               "val r: R = safe { api.x() }\nval v = provider.get(Vm::class.java)")
        self.assertEqual(self.models(src), {"Err"})

    def test_java(self):
        src = ("class A { }\nclass D { }\nclass W {\n  static W get() { return w; }\n"
               "  <T> T read(String s, final Class<T> c) throws IOException { if (s == null) { return null; } return g.fromJson(s, c); }\n"
               "}\nclass U { void m(W w, Other o) { A a = w.read(s, A.class); D d = o.read(s, D.class); } }")
        self.assertEqual(self.models(src, java=True), {"A"})

    def test_ignore_model(self):
        i = index(self.CONV + "fun f(conv: Conv) { conv.parse(s, A::class.java) }", ignore=["model"])
        self.assertEqual(i.class_reasons("B"), [])

    def test_many_calls_are_fast(self):
        lines = ["class M%d" % n for n in range(3000)]
        body = "\n".join("    a.b(x).c(y); conv.parse(s, M%d::class.java)" % n for n in range(3000))
        t = time.time()
        got = self.models(self.CONV + "\n".join(lines) + "\nfun f(conv: Conv) {\n" + body + "\n}")
        self.assertLess(time.time() - t, 10)
        self.assertEqual(len(got), 3000)


class KeepTest(unittest.TestCase):
    def test_patterns(self):
        for pat, fq, hit in (("a.b.C", "a.b.C", True), ("a.b.C", "a.b.C$D", False), ("a.*", "a.b.C", False),
                             ("a.**", "a.b.C", True), ("a.b.C$*", "a.b.C$D", True), ("a.b.?", "a.b.C", True)):
            self.assertEqual(bool(__import__("re").fullmatch(ar.keep_pattern(pat), fq)), hit, (pat, fq))

    def test_rules(self):
        i = index("package a\nclass A\nclass B\nclass C\nclass D\nclass E",
                  keep="-keep class a.A\n-keepnames class a.B, a.C\n# -keep class a.D\n-dontwarn a.D\n"
                       "-keep class * extends a.E { *; }\n-keep !interface a.E")
        self.assertEqual(set(i.kept), {"A", "B", "C"})

    def test_broad_rule_is_warned(self):
        i = index("package a\n" + "\n".join("class C%d" % n for n in range(12)), keep="-keep class a.** { *; }")
        self.assertEqual(len(i.warnings), 1)


if __name__ == "__main__":
    unittest.main()
