#!/usr/bin/env python3
"""
gson_source: android-gson-models が使う、Kotlin / Java のソースの軽量な解析。

- クラス（フィールド・コンストラクタ・継承元）、関数（引数・型引数・戻り値）、変数の宣言を集める
- クラスの名前は、入れ子・import・同じパッケージの順に、パッケージまで含めて解決する（Index.resolve）
- 式の型を、宣言・初期値・関数の戻り値をたどって求める（Index.infer）。分からないときは None を返し、推測しない
"""
import bisect
import re
from collections import defaultdict

import android_reflection as ar

ID = r"[^\W\d]\w*"
MODS = {"private", "protected", "internal", "public", "override", "open", "abstract", "lateinit", "const", "final",
        "external", "expect", "actual", "inline", "sealed", "data", "inner", "enum", "annotation", "companion",
        "vararg", "noinline", "crossinline", "value", "tailrec", "operator", "infix", "suspend", "fun", "static",
        "transient", "volatile", "synchronized", "native", "default", "strictfp", "reified", "out", "in"}
KT_PRIMITIVES = {"Int", "Long", "Short", "Byte", "Double", "Float", "Boolean", "Char"}
JAVA_PRIMITIVES = {"int", "long", "short", "byte", "double", "float", "boolean", "char"}
ANY_TYPES = {"Any", "Object", "Serializable", "Parcelable", "Comparable"}
COLLECTION_FUNS = {"listOf", "mutableListOf", "arrayListOf", "listOfNotNull", "setOf", "mutableSetOf", "hashSetOf",
                   "arrayOf", "mapOf", "mutableMapOf", "hashMapOf", "linkedMapOf", "asList", "singletonList", "Pair",
                   "Triple", "sequenceOf", "to"}
# 受け手と同じ型（または、その要素の型）を返すとみなす関数・プロパティ
SAME_TYPE = {"apply", "also", "copy", "toList", "toMutableList", "filter", "filterNot", "filterNotNull", "sortedBy",
             "sortedByDescending", "sortedWith", "reversed", "distinct", "distinctBy", "take", "drop", "takeIf",
             "takeUnless", "orEmpty", "toTypedArray", "toSet", "first", "last", "firstOrNull", "lastOrNull", "get",
             "find", "single", "singleOrNull", "getOrNull", "values", "value", "getValue", "requireNotNull",
             "checkNotNull", "clone", "elementAt", "subList", "iterator", "next", "onEach", "toMap", "plus", "minus"}
LAMBDA_SELF = {"let", "also", "forEach", "map", "mapNotNull", "onEach", "forEachIndexed", "filter", "any", "all",
               "joinToString", "associateBy", "associate", "flatMap", "sumOf", "takeIf"}
LAMBDA_THIS = {"apply", "run"}
LAMBDA_RESULT = {"let", "run", "map", "mapNotNull", "flatMap", "with", "use"}    # ラムダの最後の式の型になる
MAX_DEPTH = 12

CLASS_RE = re.compile(r"(?<![\w.:$])(class|interface|object|enum|record)\b")
WORD_RE = re.compile(ID)
DOTTED_RE = re.compile(ar.DOTTED)
IMPORT_RE = re.compile(r"^[ \t]*import[ \t]+(static[ \t]+)?([\w.]+?)(\.\*)?(?:[ \t]+as[ \t]+(\w+))?[ \t]*;?[ \t]*$", re.M)
KT_VAR_RE = re.compile(r"(?<![\w.:])(val|var)\s+(?!\()(?:<[^<>\n]*>\s*)?(?:[\w<>?, ]+\.)?(`[^`\n]+`|%s)\s*" % ID)
KT_FUN_RE = re.compile(r"(?<![\w.:])fun\s+")
JAVA_LOCAL_RE = re.compile(r"(?<![\w.@])((?:final\s+)?)([^\W\da-z][\w.]*|var)(?=[\s<\[])")
CALL_RE = re.compile(r"(?<![\w@])(%s)\s*(?=[(<{])" % ID)
KEYWORDS = {"if", "for", "while", "when", "switch", "catch", "return", "throw", "else", "do", "try", "in", "is", "as",
            "new", "class", "interface", "object", "fun", "constructor", "init", "get", "set", "super", "this",
            "synchronized", "assert"}


class Type:
    """型の文字列と、それが書かれている場所（名前の解決に使う）。"""
    __slots__ = ("text", "file", "pos")

    def __init__(self, text, file, pos):
        self.text, self.file, self.pos = text.strip(), file, pos


class Param:
    __slots__ = ("name", "type", "binding", "anns", "mods", "default", "pos")

    def __init__(self, name, type_, pos):
        self.name, self.type, self.pos = name, type_, pos
        self.binding, self.anns, self.mods, self.default = "", [], set(), False


class Field:
    """Gson から見えるフィールド（プロパティ）。"""
    __slots__ = ("name", "type", "anns", "mods", "init", "pos", "delegate", "ctor", "getter")

    def __init__(self, name, type_, pos):
        self.name, self.type, self.pos = name, type_, pos
        self.anns, self.mods = [], set()
        self.init = None        # 初期値の式の範囲（コンストラクタの既定値を含む）
        self.delegate = self.ctor = self.getter = False


class Fun:
    __slots__ = ("name", "owner", "tparams", "params", "ret", "receiver", "body", "expr", "file", "pos", "is_ctor",
                 "anns", "static")

    def __init__(self, name, file, pos):
        self.name, self.file, self.pos = name, file, pos
        self.owner = None
        self.tparams, self.params = [], []
        self.ret = self.receiver = None
        self.body = None        # 本体の範囲（{ } の中、または = の後の式）
        self.expr = False       # 本体が式か
        self.is_ctor = self.static = False
        self.anns = []


class Cls:
    __slots__ = ("name", "fq", "kind", "mods", "anns", "tparams", "supers", "fields", "funs", "ctors", "body", "pos",
                 "end", "file", "outer", "local", "line", "constants")

    def __init__(self, name, kind, file, pos):
        self.name, self.kind, self.file, self.pos = name, kind, file, pos
        self.fq = name
        self.mods, self.anns, self.tparams = set(), [], []
        self.supers = []        # [(型の文字列, 位置, コンストラクタの引数の ( の位置か None)]
        self.fields, self.funs, self.ctors = [], [], []
        self.body = None
        self.end = pos
        self.outer = None
        self.local = False
        self.line = 0
        self.constants = False  # enum の定数に @SerializedName がある

    @property
    def abstract(self):
        return self.kind == "interface" or bool(self.mods & {"abstract", "sealed"})

    def has_noarg(self):
        """引数なしで呼べるコンストラクタがあるか。Kotlin は、引数すべてに既定値があれば引数なしのものが作られる。"""
        if not self.ctors:
            return True
        if self.file.java:
            return any(not c.params for c in self.ctors)
        return any(not c.params for c in self.ctors) or (
            not self.ctors[0].body and all(p.default for p in self.ctors[0].params))


class Var:
    __slots__ = ("name", "pos", "a", "b", "type", "init", "role", "owner", "each")

    def __init__(self, name, pos, a, b, type_, init, role, owner=None):
        self.name, self.pos, self.a, self.b = name, pos, a, b
        self.type, self.init, self.role, self.owner = type_, init, role, owner   # role: local / param / prop
        self.each = False       # for (x in xs) の x（init は xs）


class SourceFile:
    """1 つのファイル。code はコメントと文字列の中身を空白にした本文（位置は元のまま）。"""

    def __init__(self, rel, raw, java):
        self.rel, self.raw, self.java = rel, raw, java
        self.code, _lits = ar.split_literals(raw)
        self.lines = [0] + [m.end() for m in re.finditer("\n", raw)]
        self.mask, self.test = 0, False
        self.imports, self.stars = {}, []
        self.classes, self.funs, self.vars = [], [], defaultdict(list)
        self.aliases = {}
        self.match, self.opens, self.parent = {}, [], {}
        self._brackets()
        pm = ar.PACKAGE_RE.search(self.code)
        self.pkg = pm.group(1).replace("`", "") if pm else ""
        for m in IMPORT_RE.finditer(self.code):
            if m.group(3):
                self.stars.append(m.group(2))
            else:
                self.imports[m.group(4) or m.group(2).rsplit(".", 1)[-1]] = m.group(2)
        self.import_text = "\n".join(list(self.imports.values()) + self.stars) + "\n"
        self._parse_classes()
        if java:
            for c in self.classes:
                self._java_members(c)
            self._java_locals()
        else:
            self._kotlin_members()
        self.calls = [(m.group(1), m.start(1)) for m in CALL_RE.finditer(self.code) if m.group(1) not in KEYWORDS]

    # -- 位置 --------------------------------------------------------------
    def line_of(self, pos):
        return bisect.bisect_right(self.lines, pos)

    def where(self, pos):
        return "%s:%d" % (self.rel, self.line_of(pos))

    def _brackets(self):
        stack, pair = [], {")": "(", "]": "[", "}": "{"}
        for m in re.finditer(r"[(){}\[\]]", self.code):
            c, i = m.group(0), m.start()
            if c in "([{":
                self.parent[i] = stack[-1][1] if stack else -1
                stack.append((c, i))
                self.opens.append(i)
            else:
                while stack and stack[-1][0] != pair[c]:
                    if c != "}":
                        break
                    stack.pop()     # 閉じ忘れの ( [ は捨てる
                if stack and stack[-1][0] == pair[c]:
                    j = stack.pop()[1]
                    self.match[j], self.match[i] = i, j

    def close(self, i):
        return self.match.get(i, len(self.code))

    def enclosing(self, pos, ch="{"):
        """pos を囲む最も内側の括弧 ch の位置（なければ -1）。"""
        k = bisect.bisect_left(self.opens, pos) - 1
        i = self.opens[k] if k >= 0 else -1
        while i >= 0 and (self.code[i] != ch or self.close(i) <= pos):
            i = self.parent[i]
        return i

    def ws(self, i):
        while i < len(self.code) and self.code[i].isspace():
            i += 1
        return i

    def back(self, i):
        """i の前の、空白でない文字の次の位置。"""
        while i > 0 and self.code[i - 1].isspace():
            i -= 1
        return i

    def angle(self, i):
        """i が < なら、対応する > の次。対応がなければ None。"""
        e = ar.close_of(self.code, i, 2000) if self.code[i:i + 1] == "<" else None
        return e + 1 if e is not None else None

    def split_args(self, a, b):
        """( ) や < > の中を , で分けた範囲の並び。"""
        out, depth, start, k, angle = [], 0, a, a, self.code[a - 1:a] == "<"
        while k < b:
            c = self.code[k]
            if c in "([{" and k in self.match:
                k = self.match[k] + 1
                continue
            if c == "<":
                e = self.angle(k) if angle or re.match(r"<[\w\s,.?*<>\[\]:&]*>", self.code[k:k + 400]) else None
                if e and e <= b:
                    k = e
                    continue
            elif c == "," and depth == 0:
                out.append((start, k))
                start = k + 1
            k += 1
        if self.code[start:b].strip():
            out.append((start, b))
        return out

    def names_in_angle(self, i):
        """型引数の宣言 < … > の名前。"""
        e = self.angle(i)
        if e is None:
            return [], i
        out = []
        for a, b in self.split_args(i + 1, e - 1):
            words = [w for w in WORD_RE.findall(self.code[a:b].split(":")[0].split(" extends ")[0]) if w not in MODS]
            if words:
                out.append(words[-1])
        return out, e

    # -- 修飾子とアノテーション ----------------------------------------------
    def annotation(self, i):
        """i が @ なら (名前, 引数の文字列, 次の位置)。"""
        m = re.compile(r"@(?:%s\s*:\s*)?(%s)" % (ID, ar.DOTTED)).match(self.code, i)
        if not m or m.group(1) == "interface":
            return None
        e = m.end()
        if self.code[e:e + 1] == "<":
            e = self.angle(e) or e
        if self.code[e:e + 1] == "(" or (self.java and self.code[self.ws(e):self.ws(e) + 1] == "("):
            e = self.ws(e)
            c = self.close(e)
            return m.group(1), self.raw[e + 1:c], c + 1
        return m.group(1), "", e

    def before(self, i):
        """宣言のキーワードの前に続く (修飾子, アノテーション, 始まり)。"""
        mods, anns, start = set(), [], i
        while True:
            j = self.back(i)
            k, args = j, ""
            if self.code[j - 1:j] == ")" and (j - 1) in self.match:
                k = self.back(self.match[j - 1])
                args = self.raw[self.match[j - 1] + 1:j - 1]
            s = k
            while s > 0 and (self.code[s - 1].isalnum() or self.code[s - 1] in "_."):
                s -= 1
            word, at = self.code[s:k], s
            if at and self.code[at - 1] == ":":
                at = self.back(at - 1)
                while at > 0 and self.code[at - 1].isalpha():
                    at -= 1
            if word and at and self.code[at - 1] == "@":
                anns.append((word, args))
                start = i = at - 1
            elif word in MODS and k == j:
                mods.add(word)
                start = i = s
            else:
                return mods, anns[::-1], start

    # -- クラス --------------------------------------------------------------
    def _parse_classes(self):
        code = self.code
        for m in CLASS_RE.finditer(code):
            kind, i = m.group(1), m.start()
            if kind in ("enum", "record") and not self.java:
                continue
            if kind == "enum" and re.match(r"\s+class\b", code[m.end():m.end() + 20]):
                continue
            nm = re.compile(r"\s+(`[^`\n]+`|%s)" % ID).match(code, m.end())
            mods, anns, start = self.before(i)
            if kind == "object":
                if nm and nm.group(1) not in ("by",) and "companion" not in mods:
                    name = nm.group(1).strip("`")
                elif "companion" in mods:
                    name = nm.group(1).strip("`") if nm and "\n" not in nm.group(0) else "Companion"
                    if not (nm and "\n" not in nm.group(0)):
                        nm = None
                else:
                    continue    # object 式
            elif not nm:
                continue
            else:
                name = nm.group(1).strip("`")
            if kind == "enum" or "enum" in mods:
                kind = "enum"
            elif self.java and code[i - 1:i] == "@" or "annotation" in mods:
                kind = "annotation"
            c = Cls(name, kind, self, m.start())
            c.mods, c.anns, c.line = mods, anns, self.line_of(m.start())
            j = nm.end() if nm else m.end()
            k = self.ws(j)
            if code[k:k + 1] == "<":
                c.tparams, j = self.names_in_angle(k)
            (self._java_header if self.java else self._kotlin_header)(c, j)
            if kind == "object" and "companion" not in mods:
                c.mods.add("object")
            self.classes.append(c)
        for c in self.classes:     # 外側のクラス
            outer = None
            for o in self.classes:
                if o.body and o is not c and o.body[0] < c.pos < o.body[1] and \
                        (outer is None or o.body[0] > outer.body[0]):
                    outer = o
            c.outer = outer
            b = self.enclosing(c.pos)
            c.local = b >= 0 and not (outer and outer.body[0] == b)
        for c in self.classes:
            names, o = [c.name], c.outer
            while o:
                names.append(o.name)
                o = o.outer
            c.fq = (self.pkg + "." if self.pkg else "") + ".".join(reversed(names))

    def _kotlin_header(self, c, j):
        code = self.code
        k = self.ws(j)
        anns = []
        while True:     # [アノテーション] [修飾子] [constructor]
            a = self.annotation(k) if code[k:k + 1] == "@" else None
            if a and "\n" not in code[j:k]:
                anns.append(a[0])
                k = self.ws(a[2])
                continue
            w = re.compile(r"(private|protected|internal|public|constructor)\b").match(code, k)
            if not w or not re.match(r"[^\n{}=]*\bconstructor\b|\s*\(", code[k:k + 200]):
                break
            k = self.ws(w.end())
        if code[k:k + 1] == "(" and (k == self.ws(j) and "\n" not in code[j:k] or k != self.ws(j)):
            f = Fun(c.name, self, k)
            f.is_ctor, f.owner = True, c
            f.params = self._kotlin_params(k)
            c.ctors.append(f)
            j = self.close(k) + 1
            for p in f.params:
                if p.binding:
                    fd = Field(p.name, p.type, p.pos)
                    fd.anns, fd.mods, fd.ctor, fd.init = p.anns, p.mods, True, p.default or None
                    c.fields.append(fd)
        k = self.ws(j)
        if code[k:k + 1] == ":":
            k += 1
            while True:
                k = self.ws(k)
                a = self.annotation(k) if code[k:k + 1] == "@" else None
                if a:
                    k = a[2]
                    continue
                t = DOTTED_RE.match(code, k)
                if not t:
                    break
                e = t.end()
                if code[e:e + 1] == "<":
                    e = self.angle(e) or e
                call = None
                x = self.ws(e)
                if code[x:x + 1] == "(" and "\n" not in code[e:x]:
                    call = x
                c.supers.append((code[k:e], k, call))
                j = self.close(call) + 1 if call is not None else e
                k = self.ws(j)
                by = re.compile(r"by\b").match(code, k)
                if by:
                    j = by.end()
                    while j < len(code) and code[j] not in ",{\n;}":
                        j = self.close(j) + 1 if code[j] in "([" else j + 1
                    k = self.ws(j)
                if code[k:k + 1] != ",":
                    break
                k += 1
        k = self.ws(j)
        if re.compile(r"where\b").match(code, k):
            while k < len(code) and code[k] not in "{;}":
                k += 1
        if code[k:k + 1] == "{":
            c.body = (k, self.close(k))
        c.end = c.body[1] if c.body else j

    def _kotlin_params(self, i):
        out = []
        for a, b in self.split_args(i + 1, self.close(i)):
            k, anns, mods, binding = self.ws(a), [], set(), ""
            while k < b:
                an = self.annotation(k) if self.code[k] == "@" else None
                if an:
                    anns.append((an[0], an[1]))
                    k = self.ws(an[2])
                    continue
                w = re.compile(r"(`[^`\n]+`|%s)\s*" % ID).match(self.code, k)
                if not w:
                    break
                if self.code[w.end():w.end() + 1] == ":":
                    p = Param(w.group(1).strip("`"), None, k)
                    t = ar.take_type(self.code, w.end() + 1)
                    p.type = Type(t, self, k)
                    e = self.ws(w.end() + 1 + len(t))
                    if self.code[e:e + 1] == "=" and e < b:
                        p.default = (e + 1, b)
                    p.binding, p.anns, p.mods = binding, anns, mods
                    out.append(p)
                    break
                if w.group(1) in ("val", "var"):
                    binding = w.group(1)
                else:
                    mods.add(w.group(1))
                k = w.end()
        return out

    def _java_header(self, c, j):
        code = self.code
        k = self.ws(j)
        if c.kind == "record" and code[k:k + 1] == "(":
            j = self.close(k) + 1
        e = j
        while e < len(code) and code[e] not in "{;":
            e += 1
        for m in re.finditer(r"\b(extends|implements)\b(.*?)(?=\b(?:extends|implements|permits)\b|\Z)",
                             re.sub(r"@\w+", lambda x: " " * len(x.group(0)), code[j:e]), re.S):
            if c.kind == "interface" or m.group(1) == "implements":
                call = None
            else:
                call = -1       # スーパークラス（引数は super(…) にある）
            for a, b in self.split_args(j + m.start(2), j + m.end(2)):
                c.supers.append((code[a:b].strip(), a, call))
        if code[e:e + 1] == "{":
            c.body = (e, self.close(e))
        c.end = c.body[1] if c.body else e

    # -- Kotlin のメンバー・関数・変数 -----------------------------------------
    def _kotlin_members(self):
        code = self.code
        depth_class = {c.body[0]: c for c in self.classes if c.body}
        for c in self.classes:
            for f in c.ctors:
                self.funs.append(f)
                for p in f.params:
                    v = Var(p.name, p.pos, c.pos, c.end, p.type, None, "prop" if p.binding else "param", f)
                    self.vars[p.name].append(v)
        for m in KT_FUN_RE.finditer(code):
            self._kotlin_fun(m, depth_class)
        for m in re.finditer(r"(?<![\w.:])constructor\s*(?=\()", code):
            c = depth_class.get(self.enclosing(m.start()))
            if c and not (c.ctors and c.ctors[0].pos == m.end()):
                f = Fun(c.name, self, m.start())
                f.is_ctor, f.owner = True, c
                f.params = self._kotlin_params(m.end())
                f.body = (m.end(), m.end())
                c.ctors.append(f)
                self.funs.append(f)
        for m in KT_VAR_RE.finditer(code):
            name, e = m.group(2).strip("`"), m.end()
            b = self.enclosing(m.start())
            par = self.enclosing(m.start(), "(")
            if par > b:
                continue        # コンストラクタの引数・when (val x = …) など
            owner = depth_class.get(b)
            typ = init = None
            if code[e:e + 1] == ":":
                t = ar.take_type(code, e + 1)
                t = re.split(r"\b(?:by|get)\b", t)[0]
                e = e + 1 + len(t)
                typ = Type(t, self, m.start())
            k = self.ws(e)
            if code[k:k + 1] == "=" and code[k + 1:k + 2] != "=":
                init = (self.ws(k + 1), self.expr_end(k + 1))
            delegate = bool(re.match(r"by\b", code[k:k + 3]))
            v = Var(name, m.start(), b if b >= 0 else 0, self.close(b) if b >= 0 else len(code), typ, init,
                    "prop" if owner or b < 0 else "local", owner)
            self.vars[name].append(v)
            if owner:
                fd = Field(name, typ, m.start())
                fd.mods, fd.anns, _s = self.before(m.start())
                fd.init, fd.delegate = init, delegate
                end = init[1] if init else e
                g = self.ws(end)
                while code[g:g + 1] == "@":
                    a = self.annotation(g)
                    if not a:
                        break
                    g = self.ws(a[2])
                fd.getter = init is None and not delegate and bool(re.match(r"get\s*\(", code[g:g + 10]))
                if not re.search(r"\.\s*$", code[m.start(1):m.start(2)]):    # 拡張プロパティは除く
                    owner.fields.append(fd)
        for m in re.finditer(r"\bfor\s*\(\s*(%s)\s*(?::[^)]*?)?\s+in\s+" % ID, code):
            p = code.index("(", m.start())
            end = self.close(p)
            b = self.ws(end + 1)
            v = Var(m.group(1), m.start(), m.start(), self.close(b) if code[b:b + 1] == "{" else self.expr_end(b),
                    None, (m.end(), end), "local")
            v.each = True
            self.vars[m.group(1)].append(v)
        for m in re.finditer(r"^[ \t]*(?:\w+[ \t]+)?typealias\s+(\w+)(?:\s*<([^=]*)>)?\s*=\s*([^\n]+)", code, re.M):
            self.aliases[m.group(1)] = Type(m.group(3), self, m.start())

    def _kotlin_fun(self, m, depth_class):
        code, j = self.code, m.end()
        tparams = []
        if code[j:j + 1] == "<":
            tparams, j = self.names_in_angle(j)
            j = self.ws(j)
        k, dot = j, None
        while k < len(code) and code[k] != "(":     # [受け手.]名前(
            if code[k] == "<":
                e = self.angle(k)
                if e is None:
                    return
                k = e
                continue
            if code[k] == ".":
                dot = k
            elif code[k] in "{}=;":
                return
            k += 1
        name = code[(dot + 1 if dot else j):k].strip().strip("`")
        if not re.match(ID + r"\Z", name.replace(" ", "_")):
            return              # 無名関数・関数型
        f = Fun(name, self, m.start())
        f.tparams = tparams
        if dot:
            f.receiver = Type(code[j:dot], self, m.start())
        f.owner = depth_class.get(self.enclosing(m.start()))
        f.params = self._kotlin_params(k)
        _mods, f.anns, _s = self.before(m.start())
        e = self.close(k) + 1
        x = self.ws(e)
        if code[x:x + 1] == ":":
            t = ar.take_type(code, self.ws(x + 1))
            f.ret = Type(t.split(" where ")[0], self, m.start())
            x = self.ws(self.ws(x + 1) + len(t))
        end = x
        if code[x:x + 1] == "{":
            f.body, end = (x + 1, self.close(x)), self.close(x)
        elif code[x:x + 1] == "=":
            f.expr, f.body = True, (self.ws(x + 1), self.expr_end(x + 1))
            end = f.body[1]
        self.funs.append(f)
        if f.owner:
            f.owner.funs.append(f)
        for p in f.params:
            self.vars[p.name].append(Var(p.name, p.pos, m.start(), end, p.type, None, "param", f))

    def expr_end(self, i):
        """i から始まる式の終わり（次の行が . や ?: で続くときは続ける）。"""
        code, n, k = self.code, len(self.code), self.ws(i)
        while k < n:
            c = code[k]
            if c in "([{":
                k = self.close(k) + 1
            elif c in ")]};,":
                return k
            elif c == "\n":
                nx = self.ws(k)
                prev = code[self.back(k) - 2:self.back(k)]
                if re.match(r"\?\.|\.|\?:|as\b|&&|\|\||else\b", code[nx:nx + 5]) or \
                        re.search(r"(?:[=+\-*/(,.:&|<]|->)\Z", prev) and not prev.endswith(("++", "--")):
                    k = nx
                else:
                    return k
            else:
                k += 1
        return n

    # -- Java のメンバー・変数 -------------------------------------------------
    def java_type(self, i):
        """i から始まる型の終わり（読めなければ None）。"""
        m = DOTTED_RE.match(self.code, i)
        if not m or m.group(0) in KEYWORDS or m.group(0) in MODS:
            return None
        e = m.end()
        if self.code[self.ws(e):self.ws(e) + 1] == "<":
            e = self.angle(self.ws(e))
            if e is None:
                return None
        while re.compile(r"\s*(?:\[\s*\]|\.\.\.)").match(self.code, e):
            e = re.compile(r"\s*(?:\[\s*\]|\.\.\.)").match(self.code, e).end()
        return e

    def _java_members(self, c):
        if not c.body:
            return
        code, (k, end) = self.code, c.body
        k += 1
        if c.kind == "enum":
            seg = k
            while k < end and code[k] != ";":
                k = self.close(k) + 1 if code[k] in "({[" else k + 1
            c.constants = "@SerializedName" in code[seg:k]
            k += 1
        while k < end:
            k = self.ws(k)
            if k >= end:
                break
            if code[k] in ";})":
                k += 1
                continue
            anns, mods, tparams, start = [], set(), [], k
            while k < end:
                a = self.annotation(k) if code[k] == "@" else None
                if a:
                    anns.append((a[0], a[1]))
                    k = self.ws(a[2])
                    continue
                w = WORD_RE.match(code, k)
                if w and w.group(0) in MODS:
                    mods.add(w.group(0))
                    k = self.ws(w.end())
                    continue
                if code[k] == "<" and not tparams:
                    tparams, k = self.names_in_angle(k)
                    k = self.ws(k)
                    if not tparams:
                        break
                    continue
                break
            w = re.compile(r"@?(class|interface|enum|record)\b").match(code, k)
            if code[k:k + 1] == "{" or w:
                while k < end and code[k] != "{":
                    k += 1
                k = self.close(k) + 1
                continue
            e = self.java_type(k)
            if e is None:
                k += 1
                continue
            x = self.ws(e)
            nm = WORD_RE.match(code, x)
            if code[x:x + 1] == "(" and code[k:e] == c.name:
                f = Fun(c.name, self, k)
                f.is_ctor = True
            elif nm and code[self.ws(nm.end()):self.ws(nm.end()) + 1] == "(":
                f = Fun(nm.group(0), self, k)
                f.ret = Type(code[k:e], self, k)
                x = self.ws(nm.end())
            elif nm:            # フィールド
                t = Type(code[k:e], self, k)
                while nm:
                    fd = Field(nm.group(0), t, nm.start())
                    fd.anns, fd.mods = anns, mods
                    x = self.ws(nm.end())
                    if code[x:x + 1] == "=":
                        s = self.ws(x + 1)
                        x = s
                        while x < end and code[x] not in ",;":
                            if code[x] in "({[":
                                x = self.close(x) + 1
                            elif code[x] == "<" and self.angle(x):
                                x = self.angle(x)
                            else:
                                x += 1
                        fd.init = (s, x)
                    c.fields.append(fd)
                    self.vars[fd.name].append(Var(fd.name, fd.pos, c.body[0], c.body[1], t, fd.init, "prop", c))
                    nm = WORD_RE.match(code, self.ws(x + 1)) if code[x:x + 1] == "," else None
                k = x + 1
                continue
            else:
                k = max(e, k + 1)
                continue
            f.owner, f.tparams, f.anns, f.static = c, tparams, anns, "static" in mods
            close = self.close(x)
            for a, b in self.split_args(x + 1, close):
                pa, pk = [], self.ws(a)
                while pk < b:
                    an = self.annotation(pk) if code[pk] == "@" else None
                    if an:
                        pa.append((an[0], an[1]))
                        pk = self.ws(an[2])
                    elif re.compile(r"final\b").match(code, pk):
                        pk = self.ws(pk + 5)
                    else:
                        break
                te = self.java_type(pk)
                pn = WORD_RE.match(code, self.ws(te)) if te else None
                if pn:
                    p = Param(pn.group(0), Type(code[pk:te], self, pk), pn.start())
                    p.anns = pa
                    f.params.append(p)
            k = close + 1
            while k < end and code[k] not in "{;":
                k += 1
            fe = k
            if code[k:k + 1] == "{":
                fe = self.close(k)
                f.body = (k + 1, fe)
            (c.ctors if f.is_ctor else c.funs).append(f)
            self.funs.append(f)
            for p in f.params:
                self.vars[p.name].append(Var(p.name, p.pos, start, fe, p.type, None, "param", f))
            k = fe + 1

    def _java_locals(self):
        code = self.code
        for f in self.funs:
            if not f.body:
                continue
            a, b = f.body
            for m in JAVA_LOCAL_RE.finditer(code, a, b):
                e = self.java_type(m.start(2))
                nm = WORD_RE.match(code, self.ws(e)) if e else None
                if not nm or nm.group(0) in KEYWORDS or nm.group(0) in ("instanceof", "extends"):
                    continue
                x = self.ws(nm.end())
                if code[x:x + 1] not in "=;:" or code[x:x + 2] == "==" or code[x:x + 2] == "::":
                    continue
                s = self.enclosing(m.start())
                init = None
                if code[x] == "=":
                    k = self.ws(x + 1)
                    y = k
                    while y < b and code[y] not in ";":
                        y = self.close(y) + 1 if code[y] in "({[" else y + 1
                    init = (k, y)
                t = None if m.group(2) == "var" else Type(code[m.start(2):e], self, m.start())
                end = self.close(s)
                if code[x] == ":":      # for (T x : xs) { … }
                    p = self.enclosing(m.start(), "(")
                    q = self.ws(self.close(p) + 1)
                    end = self.close(q) if code[q:q + 1] == "{" else code.find(";", q)
                self.vars[nm.group(0)].append(Var(nm.group(0), m.start(), s, end, t, init, "local"))

    # -- 式の前後 --------------------------------------------------------------
    def chain_start(self, i):
        """i の直前で終わる式（a.b(c).d）の始まり。"""
        code, k = self.code, self.back(i)
        while True:
            k0 = k
            while code[k - 2:k] == "!!":
                k = self.back(k - 2)
            while k > 0 and code[k - 1] in ")]}" and (k - 1) in self.match:
                k = self.match[k - 1]
                k2 = self.back(k)
                if code[k2 - 1:k2] == ">":       # name<T>(…)
                    d, q = 0, k2
                    while q > 0:
                        q -= 1
                        d += {">": 1, "<": -1}.get(code[q], 0)
                        if d == 0 or code[q] in ";{}":
                            break
                    k2 = self.back(q) if d == 0 else k2
                if code[k2 - 1:k2].isalnum() or code[k2 - 1:k2] in ("_", ")"):
                    k = k2
            w = k
            while w > 0 and (code[w - 1].isalnum() or code[w - 1] in "_@`"):
                w -= 1
            if w == k and code[k - 1:k] == '"':
                w = max(code.rfind('"', 0, k - 1), 0)
            k = w
            p = self.back(k)
            if code[p - 2:p] in ("?.", "::"):
                k = self.back(p - 2)
            elif code[p - 1:p] == "." and code[p - 2:p] != "..":
                k = self.back(p - 1)
            else:
                nw = re.search(r"(?<!\w)new\s*\Z", code[max(0, p - 12):p])
                return p - len(nw.group(0)) if nw else k
            if k == k0:
                return k

    def receiver(self, name_pos):
        """関数名の前の受け手の範囲（なければ None）。"""
        p = self.back(name_pos)
        if self.code[p - 1:p] != ".":
            return None
        e = p - 2 if self.code[p - 2:p] == "?." else p - 1
        s = self.chain_start(e)
        return (s, self.back(e)) if s < e else None

    def call_parts(self, pos, name):
        """関数名の位置から (型引数の範囲, [引数の範囲], 呼び出しの終わり)。呼び出しでなければ None。"""
        k, targs = self.ws(pos + len(name)), None
        if self.code[k:k + 1] == "<":
            e = self.angle(k)
            if e is None:
                return None
            targs, k = (k + 1, e - 1), self.ws(e)
        args, end = [], k
        if self.code[k:k + 1] == "(":
            args, end = self.split_args(k + 1, self.close(k)), self.close(k) + 1
        elif self.code[k:k + 1] != "{":
            return None
        t = self.ws(end)
        if not self.java and self.code[t:t + 1] == "{" and "\n" not in self.code[end:t]:
            args = args + [(t, self.close(t) + 1)]
            end = self.close(t) + 1
        return targs, args, end

    def fun_at(self, pos):
        """pos を含む最も内側の関数。"""
        best = None
        for f in self.funs:
            if f.body and not f.is_ctor and f.pos <= pos < max(f.body[1], f.pos + 1) and (best is None or f.pos > best.pos):
                best = f
        return best

    def class_at(self, pos):
        best = None
        for c in self.classes:
            if c.pos <= pos <= c.end and (best is None or c.pos > best.pos):
                best = c
        return best

    def tparam(self, name, pos):
        """pos から見える型引数 name の (Fun, 添字)。クラスの型引数は、コンストラクタの Fun か Cls で返す。"""
        for f in sorted(self.funs, key=lambda f: -f.pos):
            end = f.body[1] if f.body else f.pos + 400
            if not f.is_ctor and name in f.tparams and f.pos <= pos <= end:
                return f, f.tparams.index(name)
        c = self.class_at(pos)
        while c:
            if name in c.tparams:
                return c, c.tparams.index(name)
            c = c.outer
        return None


class Index:
    """すべてのファイルのクラス・関数の索引。"""

    def __init__(self, files):
        self.files = files
        self.by_fq, self.by_name = defaultdict(list), defaultdict(list)
        self.funs, self.calls = defaultdict(list), defaultdict(list)
        self.aliases = {}
        self.pkgs = set()
        for f in files:
            self.pkgs.add(f.pkg)
            for c in f.classes:
                self.by_fq[c.fq].append(c)
                self.by_name[c.name].append(c)
            for fn in f.funs:
                self.funs[fn.name].append(fn)
            for name, pos in f.calls:
                self.calls[name].append((f, pos))
            for n, t in f.aliases.items():
                self.aliases[(f.pkg + "." if f.pkg else "") + n] = t
        self._active = set()
        self._supers = {}
        self.children = defaultdict(list)
        for f in files:
            for c in f.classes:
                for s in self.super_classes(c):
                    self.children[id(s)].append(c)

    @staticmethod
    def coexist(a, b):
        """同じバリアントに入りうるか（どちらかがビルド外なら、入りうるとみなす）。"""
        return not a.mask or not b.mask or bool(a.mask & b.mask)

    def _nested(self, c, parts, seen=None):
        """クラス c の中（継承元を含む）の入れ子のクラス。"""
        cur = [c]
        for p in parts:
            nx = []
            for x in cur:
                nx += self.by_fq.get(x.fq + "." + p, [])
            cur = nx
        return cur

    def resolve(self, name, file, pos):
        """クラスの名前（A.B も可）→ [Cls]。プロジェクトの中に見つからなければ []。"""
        parts = re.split(r"\s*\.\s*", name.strip())
        out = self._resolve(parts, file, pos)
        out = [c for c in out if c.file is file or self.coexist(c.file, file)]
        same = [c for c in out if c.file is file]
        return same or out

    def _resolve(self, parts, file, pos):
        head, rest = parts[0], parts[1:]
        here = file.class_at(pos)
        c = here
        while c:
            if c.name == head and c.fq in self.by_fq:
                return self._nested(c, rest) if rest else [c]
            cand = [x for x in file.classes if x.outer is c and x.name == head] if c.file is file else []
            if not cand:
                for s in self.ancestors(c):
                    cand = self.by_fq.get(s.fq + "." + head, [])
                    if cand:
                        break
            if cand:
                return [y for x in cand for y in (self._nested(x, rest) if rest else [x])]
            c = c.outer
        for x in file.classes:      # 関数の中のクラス
            if x.local and x.name == head and not rest:
                return [x]
        if head in file.imports:
            fq = ".".join([file.imports[head]] + rest)
            return self.by_fq.get(fq, [])
        pre = file.pkg + "." if file.pkg else ""
        got = self.by_fq.get(pre + ".".join(parts))
        if got:
            return got
        for s in file.stars:
            got = self.by_fq.get(s + "." + ".".join(parts))
            if got:
                return got
        return self.by_fq.get(".".join(parts), []) if rest else []

    def alias(self, name, file):
        for fq in ([file.imports[name]] if name in file.imports else []) + \
                [(file.pkg + "." if file.pkg else "") + name] + [s + "." + name for s in file.stars]:
            if fq in self.aliases:
                return self.aliases[fq]
        return None

    def classes_of(self, t, depth=0):
        """型の中に出てくるすべての (Cls, 名前)。型引数の中もたどる。"""
        out = []
        if t is None or depth > 5:
            return out
        for m in DOTTED_RE.finditer(re.sub(r"@[\w.]+(?:\([^()]*\))?", " ", t.text)):
            name = m.group(0)
            got = self.resolve(name, t.file, t.pos)
            if got:
                out += got
            elif "." not in name:
                al = self.alias(name, t.file)
                if al:
                    out += self.classes_of(al, depth + 1)
        return out

    def tparams_of(self, t):
        """型の中に出てくる型引数 [(Fun か Cls, 添字)]。"""
        out = []
        for w in set(WORD_RE.findall(t.text)) if t else ():
            if not self.resolve(w, t.file, t.pos):
                tp = t.file.tparam(w, t.pos)
                if tp:
                    out.append(tp)
        return out

    @staticmethod
    def base_name(text):
        m = DOTTED_RE.match(re.sub(r"^(?:\s*(?:out|in|final|vararg)\s+)+", "", text.strip()))
        return m.group(0) if m else ""

    def super_classes(self, c, interfaces=True):
        key = (id(c), interfaces)
        if key not in self._supers:
            self._supers[key] = []
            out = []
            for text, pos, call in c.supers:
                for s in self.resolve(self.base_name(text), c.file, c.pos):
                    if s is not c and (interfaces or s.kind != "interface"):
                        out.append(s)
            self._supers[key] = out
        return self._supers[key]

    def ancestors(self, c):
        out, stack, seen = [], list(self.super_classes(c)), {id(c)}
        while stack:
            s = stack.pop()
            if id(s) not in seen:
                seen.add(id(s))
                out.append(s)
                stack += self.super_classes(s)
        return out

    def descendants(self, c):
        out, stack, seen = [], list(self.children[id(c)]), {id(c)}
        while stack:
            s = stack.pop()
            if id(s) not in seen:
                seen.add(id(s))
                out.append(s)
                stack += self.children[id(s)]
        return out

    # -- 変数 --------------------------------------------------------------
    def lookup(self, name, file, pos):
        """pos から見える変数 name の宣言（最も内側のもの）。"""
        best = None
        for v in file.vars.get(name, ()):
            if v.role == "prop" and v.owner is None and v.a == 0:
                ok = True
            else:
                ok = v.a <= pos <= v.b and (v.role != "local" or v.pos < pos)
            if v.init and v.init[0] <= pos < v.init[1] and not v.each and v.role == "local":
                ok = False      # 自分の初期値の中
            if ok and (best is None or v.b - v.a < best.b - best.a or (v.b - v.a == best.b - best.a and v.pos > best.pos)):
                best = v
        if best:
            return best, file
        c = file.class_at(pos)
        while c:
            for s in self.ancestors(c):
                for v in s.file.vars.get(name, ()):
                    if v.role == "prop" and s.body and (v.owner is s or getattr(v.owner, "owner", None) is s):
                        return v, s.file
            c = c.outer
        return None, None

    def var_type(self, v, file):
        """変数の型 [Type]（分からなければ None）。"""
        if v.type is not None:
            return [v.type]
        if v.init:
            return self.infer(file, *v.init)
        return None

    # -- 式の型 --------------------------------------------------------------
    def infer(self, file, a, b):
        """式の型。[Type] を返す。クラスを含まないと分かれば []、分からなければ None。"""
        key = (id(file), a, b)
        if key in self._active or len(self._active) > MAX_DEPTH:
            return None
        self._active.add(key)
        try:
            return self._infer(file, a, b)
        finally:
            self._active.discard(key)

    def _infer(self, file, a, b):
        code = file.code
        a = file.ws(a)
        b = file.back(b)
        if a >= b:
            return None
        named = re.compile(r"%s\s*=(?!=)" % ID).match(code, a, b)
        if named and not file.java:
            a = file.ws(named.end())
        # 括弧の外の ?: と as、a to b
        k = a
        while k < b:
            c = code[k]
            if c in "([{" and k in file.match:
                k = file.match[k] + 1
                continue
            if c == "?" and code[k:k + 2] == "?:":
                left = self.infer(file, a, k)
                return left if left else self.infer(file, k + 2, b)
            if c == "a" and re.compile(r"(?<!\w)as\b\??").match(code, k):
                e = re.compile(r"(?<!\w)as\b\??").match(code, k).end()
                return [Type(code[e:b], file, a)]
            if c == "t" and re.compile(r"(?<!\w)to\s").match(code, k) and k > a:
                x, y = self.infer(file, a, k), self.infer(file, k + 2, b)
                return None if x is None or y is None else x + y
            k += 1
        if file.java and code[a] == "(":     # (Foo) x
            e = file.close(a)
            if e < b and re.match(r"\s*[\w(\"]", code[e + 1:b]) and re.match(r"[\w.<>\[\], ?]+\Z", code[a + 1:e]):
                return [Type(code[a + 1:e], file, a)]
        if re.match(r"[\"'\d-]|(?:true|false|null)\b", code[a:b]):
            return []
        return self._chain(file, a, b)

    def _chain(self, file, a, b):
        code = file.code
        if code[a] == "(":
            cur, k = self.infer(file, a + 1, file.close(a)), file.close(a) + 1
        else:
            nw = re.compile(r"new\s+").match(code, a)
            if nw:
                e = DOTTED_RE.match(code, nw.end())
                if not e:
                    return None
                e = e.end()
                if code[e:e + 1] == "<":
                    e = file.angle(e) or e
                text, k = code[nw.end():e], file.ws(e)
                while code[k:k + 1] in ("(", "[", "{") and code[k:k + 1]:
                    if code[k] == "{" and not re.search(r"\]\s*\Z", code[a:k]):
                        break
                    k = file.ws(file.close(k) + 1)
                if re.search(r"<\s*>", text):       # new ArrayList<>()
                    return None
                cur = [Type(text, file, a)]
            else:
                m = WORD_RE.match(code, a)
                if not m:
                    return None
                r = self._primary(file, m.group(0), a, b)
                if r is None:
                    return None
                cur, k = r
        while cur is not None:
            k = file.ws(k)
            if k >= b:
                return cur
            if code[k:k + 2] == "!!":
                k += 2
            elif code[k] == "[":
                k = file.close(k) + 1
            elif code[k] == "." or code[k:k + 2] == "?.":
                k = file.ws(k + (1 if code[k] == "." else 2))
                m = WORD_RE.match(code, k)
                if not m:
                    return None
                name = m.group(0)
                k = file.ws(m.end())
                targs, called, lam = None, False, None
                if code[k:k + 1] == "<" and file.angle(k) and code[file.angle(k):file.angle(k) + 1] == "(":
                    targs = code[k + 1:file.angle(k) - 1]
                    k = file.angle(k)
                if code[k:k + 1] == "(":
                    called, k = True, file.close(k) + 1
                    t = file.ws(k)
                    if not file.java and code[t:t + 1] == "{" and "\n" not in code[k:t] and t < b:
                        k = file.close(t) + 1
                elif code[k:k + 1] == "{" and not file.java and k < b:
                    called, lam, k = True, k, file.close(k) + 1
                if lam is not None and name in LAMBDA_RESULT:
                    cur = self._lambda_result(file, lam)
                    continue
                if targs is not None:
                    cur = [Type(targs, file, a)]
                elif called and name in ("fromJson", "fromXml"):
                    cur = self.class_arg(file, m.end(), k)
                else:
                    cur = self._own_type(self._member(cur, name, called), file, a, m.end(), k)
            else:
                return None         # 演算子など
        return cur

    def _primary(self, file, w, a, b):
        """式の先頭の名前の ([Type], 次の位置)。"""
        code = file.code
        k = a + len(w)
        if w in ("this", "super"):
            lab = re.compile(r"@(\w+)").match(code, k)
            f = file.fun_at(a)
            lam = self._lambda_receiver(file, a, LAMBDA_THIS) if not file.java and not lab else None
            if lam:
                return lam, k
            if f and f.receiver and not lab:
                return [f.receiver], k
            c = file.class_at(a)
            return ([Type(c.name, file, a)], lab.end() if lab else k) if c else None
        if w in KEYWORDS:
            return None
        n = file.ws(k)
        targs, e = None, None
        if code[n:n + 1] == "<":
            e = file.angle(n)
            if e and code[e:e + 1] == "(":
                targs, n = code[n + 1:e - 1], e
        if code[n:n + 1] == "(" and "\n" not in code[k:n]:
            args = file.split_args(n + 1, file.close(n))
            nx = file.close(n) + 1
            if w[:1].isupper():
                got = self.resolve(w, file, a)
                if got or w not in COLLECTION_FUNS:
                    return [Type(code[a:e] if targs else w, file, a)], nx
            if targs and (w in COLLECTION_FUNS or w.startswith("empty")):
                return [Type(targs, file, a)], nx
            if w in COLLECTION_FUNS:
                out = []
                for x, y in args:
                    t = self.infer(file, x, y)
                    if t is None:
                        return None
                    out += t
                return out, nx
            if w in ("requireNotNull", "checkNotNull") and args:
                t = self.infer(file, *args[0])
                return (t, nx) if t is not None else None
            fn = self.find_fun(w, file, a, len(args))
            t = self._own_type(self.fun_type(fn, targs, file, a), file, a, n, nx) if fn else None
            return (t, nx) if t is not None else None
        v, vf = self.lookup(w, file, a)
        if v:
            t = self.var_type(v, vf)
            return (t, k) if t is not None else None
        if not file.java:
            t = self._lambda_param(file, w, a)
            if t is not None:
                return t, k
        if w[:1].isupper():         # Foo.bar / Outer.Inner(…)
            m = DOTTED_RE.match(code, a)
            parts = re.split(r"\s*\.\s*", m.group(0))
            for i in range(len(parts), 0, -1):
                name = ".".join(parts[:i])
                if self.resolve(name, file, a):
                    end = a + re.compile(r"\s*\.\s*".join(parts[:i])).match(code[a:m.end()]).end()
                    if code[end:end + 1] == "(":
                        end = file.close(end) + 1
                    return [Type(name, file, a)], end
        return None

    def _lambda_param(self, file, w, a):
        """it・{ x -> … } の x。直前の let / forEach などの受け手の型。"""
        i = a
        while True:
            i = file.enclosing(i)
            if i < 0:
                return None
            head = re.compile(r"\{\s*(?:\(?\s*(%s)\s*(?::\s*([^,\->\n]+?))?\s*\)?\s*->)?" % ID).match(file.code, i)
            named = head.group(1)
            if named == w and head.group(2):
                return [Type(head.group(2), file, i)]
            if named == w or (w == "it" and not named and not any(
                    c.body and c.body[0] == i for c in file.classes)):
                t = self._lambda_receiver(file, a, LAMBDA_SELF, i)
                if t is not None or w == "it":
                    return t

    def _lambda_receiver(self, file, a, names, i=None):
        """a を囲む { が、names の関数のラムダなら、その受け手の型。"""
        i = file.enclosing(a) if i is None else i
        if i < 0:
            return None
        k = file.back(i)
        if file.code[k - 1:k] == ")" and (k - 1) in file.match:
            k = file.back(file.match[k - 1])
        s = k
        while s > 0 and (file.code[s - 1].isalnum() or file.code[s - 1] == "_"):
            s -= 1
        if file.code[s:k] not in names:
            return None
        r = file.receiver(s)
        return self.infer(file, *r) if r else None

    def class_arg(self, file, a, b):
        """fromJson(json, Foo::class.java) などの引数の Foo。1 つに決まらなければ None。"""
        rx = ar.JAVA_CLASS_REF_RE if file.java else ar.KT_CLASS_REF_RE
        names = {m.group(1) for m in rx.finditer(file.code, a, b)}
        token = re.compile(r"\bTypeToken\s*(?=<)").search(file.code, a, b)
        if token and file.angle(token.end()):
            return [Type(file.code[token.end() + 1:file.angle(token.end()) - 1], file, a)]
        return [Type(names.pop(), file, a)] if len(names) == 1 else None

    def _own_type(self, cur, file, pos, a, b):
        """関数の型引数 T を返す関数（fun <T> parse(json, clazz: Class<T>): T）の結果を、引数のクラスにする。"""
        if cur and len(cur) == 1:
            t = cur[0]
            tp = t.file.tparam(t.text.rstrip("?"), t.pos) if WORD_RE.match(t.text) else None
            if tp and isinstance(tp[0], Fun) and tp[0] is not file.fun_at(pos):
                return self.class_arg(file, a, b)
        return cur

    def _lambda_result(self, file, i):
        """ラムダ { … } の最後の式の型。"""
        end = file.back(file.close(i))
        m = re.compile(r"\{\s*(?:[\w\s,():?<>.]*?->)?").match(file.code, i)
        k = start = file.ws(m.end())
        while k < end:
            k = file.expr_end(k)
            nx = file.ws(k + 1 if file.code[k:k + 1] in ";," else k)
            if nx >= end or nx <= k and file.code[k:k + 1] in ")]}":
                break
            start = k = nx
        return self.infer(file, start, end)

    def find_fun(self, name, file, pos, nargs):
        """受け手のない呼び出しの関数（同じクラス・外側・継承元 → 同じファイル → import・同じパッケージ）。"""
        cands = [f for f in self.funs.get(name, ()) if not f.is_ctor and
                 (f.file is file or self.coexist(f.file, file)) and nargs <= len(f.params)]
        c = file.class_at(pos)
        while c:
            own = [c] + self.ancestors(c) + [x for x in file.classes if x.outer is c and "companion" in x.mods]
            for f in cands:
                if f.owner is not None and any(f.owner is o for o in own):
                    return f
            c = c.outer
        for f in cands:
            if f.owner is None and (f.file is file or f.file.pkg == file.pkg or f.file.pkg in file.stars or
                                    file.imports.get(name) == (f.file.pkg + "." if f.file.pkg else "") + name):
                return f
        imp = file.imports.get(name, "")
        for f in cands:
            if f.owner is not None and imp == f.owner.fq + "." + name:
                return f
        return None

    def fun_type(self, f, targs=None, file=None, pos=0):
        if f.ret is not None:
            if targs is not None and self.tparams_of(f.ret):
                return [Type(targs, file, pos)]
            if f.ret.text in ("void", "Unit"):
                return []
            return [f.ret]
        if f.expr and f.body:
            return self.infer(f.file, *f.body)
        return None

    def _member(self, cur, name, called):
        """型 cur のメンバー name の型。"""
        if len(cur) != 1:
            return cur if name in SAME_TYPE else None
        t = cur[0]
        base = self.base_name(t.text)
        classes = self.resolve(base, t.file, t.pos)
        if not classes and self.alias(base, t.file):
            return self._member([self.alias(base, t.file)], name, called)
        for c in classes:
            nested = self._nested(c, [name])
            if nested and name[:1].isupper():
                return [Type(nested[0].fq, nested[0].file, nested[0].pos)]
            for o in [c] + self.ancestors(c) + [x for x in c.file.classes if x.outer is c and "companion" in x.mods]:
                got = None
                if not called:
                    for v in o.file.vars.get(name, ()):
                        if v.role == "prop" and (v.owner is o or getattr(v.owner, "owner", None) is o):
                            got = self.var_type(v, o.file)
                            if got is None:
                                return None
                            break
                if got is None:
                    want = {name} if called else {"get" + name[:1].upper() + name[1:]}
                    for f in o.funs:
                        if f.name in want:
                            got = self.fun_type(f)
                            if got is None:
                                return None
                            break
                if got is None and called:      # Kotlin のプロパティを Java から getX() で読む
                    m = re.match(r"get([^\Wa-z]\w*)\Z", name)
                    if m:
                        return self._member(cur, m.group(1)[:1].lower() + m.group(1)[1:], False)
                if got is not None:
                    if o is c and c.tparams and len(got) == 1 and got[0].text.rstrip("?") in c.tparams:
                        lt = t.text.find("<")       # Resource<User>.data → User
                        if lt < 0:
                            return None
                        depth, parts, s = 0, [], lt + 1
                        for i in range(lt, len(t.text)):
                            ch = t.text[i]
                            depth += {"<": 1, ">": -1}.get(ch, 0)
                            if (ch == "," and depth == 1) or (ch == ">" and depth == 0):
                                parts.append(t.text[s:i])
                                s = i + 1
                        n = c.tparams.index(got[0].text.rstrip("?"))
                        return [Type(parts[n], t.file, t.pos)] if n < len(parts) else None
                    return got
        if name in SAME_TYPE:
            return cur
        if not classes and base in ("String", "Int", "Long", "Boolean"):
            return []
        return None
