#!/usr/bin/env python3
"""android_reflection のテスト（標準ライブラリの unittest のみ）。

    python3 -m unittest -v test_android_reflection.py

判定の期待結果は testdata/reflection-sample の行末の印（val: / vis:）にあり、各ツールのテストが比べる。
"""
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
