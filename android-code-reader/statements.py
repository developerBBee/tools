#!/usr/bin/env python3
"""
statements: 関数の本体を文の木に分け、各行に到達する条件を求める（android-code-reader の内部モジュール）。

- 字句の前処理と関数の検出は android-code-metrics の Parser を使う（複雑度などの値を同じにするため）
- 正規表現とかっこの対応による軽量な解析で、型は解決しない

文の木のノード（dict。a / b はソース上の範囲）:
    simple  ふつうの文（kids: 中にあるラムダ・分岐など）
    jump    return / throw / break / continue（kids あり。target: 行き先のノード id。None は関数の外）
    if      cond: 条件（下の「条件」）, then, els（文の並び。els は None もある）
    switch  subject, branches: [{label, a, b, body, else, fall}], old: Java の case A: 形式か
    loop    kw, head, cond（while / do-while の条件か None）, body
    try     body, catches: [{x, a, body}], final
    lambda  callee, recv, mode（once: その場で 1 回 / each: 要素ごと / later: 呼ばれたとき）, safe（?. の後か）, body
    block   かっこだけのブロック・synchronized

条件（リテラル）のタプル:
    ("c", a, b, 真偽)                    ソースの範囲 a〜b の式の真偽
    ("n", a, b, 真偽)                    ソースの範囲 a〜b の式が null か
    ("m", ノード, ラベルの並び, 真偽)       when / switch の対象がラベルのどれかに一致するか
    ("o", 起きたときの文, 起きなかったときの文, 位置, 真偽)   そのほか
"""
import os
import re
import sys

TOOL_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(TOOL_DIR, os.pardir, "android-code-metrics"))
try:
    import code_metrics as cm
except ImportError:  # pragma: no cover
    raise SystemExit("android-code-metrics/code_metrics.py が見つかりません。"
                     "android-code-reader と android-code-metrics を同じディレクトリに置いてください。")

IDENT_RE = re.compile(r"[A-Za-z_$\u0080-\uffff][\w$]*")
# 式の中で特別に扱う語
WORDS_KT = {"if", "when", "try", "for", "while", "do", "object", "fun", "return", "throw", "break", "continue",
            "else", "class", "interface"}
WORDS_JAVA = {"if", "switch", "try", "for", "while", "do", "return", "throw", "break", "continue", "else",
              "synchronized", "class", "interface", "enum", "new", "yield"}
JUMPS = {"return", "throw", "break", "continue"}
CONT_START_RE = re.compile(r"\?\.|\?:|\.(?!\.)|&&|\|\||as\b|=(?!=)")
CONT_WORD_RE = re.compile(r"[\w)\]}>\"']\s+(?:in|is|as|to|and|or|xor|until|downTo|step)$|\b(?:in|is|as)$")

# その場で 1 回だけ実行される、スコープ関数の仲間: 名前 → (this の中身, it の中身)。R は受け手、A は引数
SCOPE_FUNCS = {"let": (None, "R"), "also": (None, "R"), "apply": ("R", None), "run": ("R", None), "with": ("A", None),
               "use": (None, "R"), "takeIf": (None, "R"), "takeUnless": (None, "R"),
               "buildString": ("StringBuilder", None), "buildList": ("MutableList", None),
               "buildMap": ("MutableMap", None), "buildSet": ("MutableSet", None),
               "synchronized": (None, None), "withLock": (None, None), "runCatching": ("R", None),
               "measureTimeMillis": (None, None), "runBlocking": ("CoroutineScope", None)}
# 渡した処理が、例外を外に出さないもの（途中で抜けた条件を後ろに伝えない）
CATCHING_FUNCS = {"runCatching"}
EACH_FUNCS = {"forEach", "forEachIndexed", "onEach", "map", "mapNotNull", "mapIndexed", "flatMap", "filter", "filterNot",
              "filterIndexed", "any", "all", "none", "count", "first", "firstOrNull", "last", "lastOrNull", "single",
              "singleOrNull", "find", "findLast", "indexOfFirst", "indexOfLast", "sumOf", "sumBy", "sumByDouble",
              "maxBy", "minBy", "maxByOrNull", "minByOrNull", "sortedBy", "sortedByDescending", "sortBy",
              "sortByDescending", "groupBy", "associate", "associateBy", "associateWith", "partition", "distinctBy",
              "takeWhile", "dropWhile", "takeLastWhile", "dropLastWhile", "removeAll", "retainAll", "repeat", "fold",
              "reduce", "joinToString", "zip", "chunked", "windowed"}
# it が要素 1 つにならないもの（引数が 2 つ以上・添字など）
EACH_NOT_ELEMENT = {"forEachIndexed", "mapIndexed", "filterIndexed", "repeat", "fold", "reduce", "zip", "chunked",
                    "windowed"}
LAMBDA_HEAD_RE = re.compile(r"\s*(?!(?:val|var|fun|return)\b)((?:[\w,:<>?.()*@$]|\s)*?)->")


class FnParser(cm.Parser):
    """関数・クラスの位置も覚える Parser。"""

    def __init__(self, src, kotlin):
        cm.Parser.__init__(self, src, kotlin)
        self.fns = []
        self.class_ranges = []

    def add_function(self, name, stack, decl, body_kind, body_pos, end, params, composable=False):
        cm.Parser.add_function(self, name, stack, decl, body_kind, body_pos, end, params, composable)
        info = dict(self.functions[-1])
        info.update({"decl": decl, "kind": body_kind, "body": body_pos, "end": min(end, self.n), "stack": list(stack)})
        self.fns.append(info)

    def add_class(self, name, kind, stack, start, end):
        self.class_ranges.append({"path": list(stack) + [name], "kind": kind, "start": start, "end": min(end, self.n)})
        return cm.Parser.add_class(self, name, kind, stack, start, end)


class Node(dict):
    """文の木のノード。同じかどうかは中身ではなく実体で比べる。"""
    __hash__ = object.__hash__

    def __eq__(self, other):
        return self is other

    def __ne__(self, other):
        return self is not other


class BodyParser:
    """1 つの関数の本体を文の木にする。"""

    def __init__(self, p):
        self.p = p
        self.c = p.clean
        self.src = p.src
        self.kt = p.kotlin
        self.words = WORDS_KT if self.kt else WORDS_JAVA
        self.nid = 0
        self.decls = []      # (名前, 名前の位置, 見え始める位置, 見え終わる位置, 種類, 代入できるか, 型)
        self.jumpctx = []    # [(node, 種類 loop / switch / lambda / fun, ラベル)]
        self.scope_end = [0]

    # --- 小道具 ---
    def node(self, t, a, **kw):
        self.nid += 1
        d = Node({"t": t, "id": self.nid, "a": a, "b": a})
        d.update(kw)
        return d

    def word_at(self, i):
        m = IDENT_RE.match(self.c, i)
        return m.group() if m else ""

    def ws(self, i, b):
        return self.p.skip_ws(i, b)

    def declare(self, name, pos, start, end, kind, mutable, typ=""):
        if name and name != "_" and set(name) != {"_"}:
            self.decls.append((name, pos, start, end, kind, mutable, typ.strip()))

    def text(self, a, b, limit=100):
        return short_text(self.p, a, b, limit)

    # --- 文の並び ---
    def block(self, a, b):
        out = []
        self.scope_end.append(b)
        i = a
        while True:
            while i < b and (self.c[i] in " \t\r\n;," or self.c[i] in ")]}"):
                i += 1
            if i >= b:
                break
            s, e = self.stmt(i, b)
            if s:
                out.append(s)
            i = max(e, i + 1)
        self.scope_end.pop()
        return out

    def body(self, i, b):
        """if / for などの本体。(文の並び, 直後の位置)。"""
        i = self.ws(i, b)
        if i < b and self.c[i] == "{":
            e = min(self.p.close(i), b)
            return self.block(i + 1, e), min(e + 1, b)
        if i >= b:
            return [], b
        if self.c[i] == ";":
            return [], i + 1
        if self.kt and self.word_at(i) == "else":
            return [], i
        s, e = self.stmt(i, b)
        return ([s] if s else []), max(e, i)

    def stmt(self, i, b):
        c = self.c
        start = i
        # 注釈
        while c[i] == "@":
            m = re.compile(r"@(?:\w+:)?[\w.]+").match(c, i)
            if not m:
                break
            i = m.end()
            if i < b and c[i] == "(":
                i = self.p.close(i) + 1
            i = self.ws(i, b)
            if i >= b:
                return None, b
        # ラベル
        label = None
        m = (re.compile(r"(\w+)@\s*(?=for\b|while\b|do\b|\{)") if self.kt
             else re.compile(r"(\w+)\s*:\s*(?=for\b|while\b|do\b|switch\b|\{)")).match(c, i, b)
        if m and m.group(1) not in JUMPS and m.group(1) != "default":
            label = m.group(1)
            i = m.end()
        w = self.word_at(i)
        if w in ("if", "when", "switch", "for", "while", "do", "try", "synchronized"):
            mark = (len(self.decls), self.nid)
            n, e = self.control(w, i, b, label)
            if n:
                j = self.ws(e, b)
                if self.kt and CONT_START_RE.match(c, j) and j < b and c[j] != "=" and w not in ("for", "while", "do"):
                    del self.decls[mark[0]:]   # when { }.also { } のように式の一部だった: 文として読み直す
                else:
                    n["a"], n["kwAt"] = start, i
                    return n, e
        if not self.kt and c[i] == "{":
            e = min(self.p.close(i), b)
            n = self.node("block", i, x="", label=label)
            self.jumpctx.append((n, "block", label))
            n["body"] = self.block(i + 1, e)
            self.jumpctx.pop()
            n["b"] = min(e + 1, b)
            return n, n["b"]
        if w in JUMPS:
            n, e = self.jump(w, i, b, False)
            n["a"] = start
            return n, e
        mods = re.compile(r"(?:(?:private|inline|suspend|tailrec|operator|infix|data|sealed|abstract|open|final|static|inner)"
                          r"\s+)*(fun|class|object|interface|enum\s+class|enum|record)\b\s*(?=[\w<`(])").match(c, i, b)
        if mods and (mods.group(1) != "fun" or self.kt):
            r = self.local_decl(mods, i, b)
            if r:
                return r
        return self.simple(start, i, b)

    def simple(self, start, i, b):
        n = self.node("simple", start)
        decl_at = len(self.decls)
        self.local_vars(i, b)
        kids, e = self.expr(i, b, True)
        n["kids"] = kids
        n["b"] = self.rtrim(start, e)
        # Kotlin の変数は文の終わりから見える（val user = user ?: return の右辺は外側の user）
        for k in range(decl_at, len(self.decls)):
            d = self.decls[k]
            if d[2] == -1:
                self.decls[k] = d[:2] + (n["b"] if self.kt else d[1],) + d[3:]
        g = self.guard(i, n["b"])
        if g:
            n["kids"] = kids + [g]
        return n, max(e, i + 1)

    def rtrim(self, a, e):
        while e > a and self.c[e - 1] in " \t\r\n;":
            e -= 1
        return e

    def guard(self, i, e):
        """require / check / error のように、条件しだいで例外を投げる文。"""
        if not self.kt:
            return None
        m = re.compile(r"(?:\w*\s*(?:va[lr]\s+\w+[^=]*=\s*))?(require|check|requireNotNull|checkNotNull|error|TODO)\s*\(") \
            .match(self.c, i, e)
        if not m:
            return None
        o = m.end() - 1
        cl = min(self.p.close(o), e)
        kw = m.group(1)
        j = self.node("jump", m.start(1), kw="throw", target=None, kids=[], implicit=kw)
        j["b"] = cl
        if kw in ("error", "TODO"):
            return j
        a1, b1 = self.first_arg(o + 1, cl)
        if a1 >= b1:
            return None
        lit = ("n", a1, b1, True) if kw.endswith("NotNull") else ("c", a1, b1, False)
        g = self.node("if", m.start(1), cond=lit, then=[j], els=None, implicit=kw)
        g["b"] = cl
        return g

    def first_arg(self, a, b):
        i = a = self.ws(a, b)
        while i < b and self.c[i] != ",":
            i = self.p.close(i) + 1 if self.c[i] in "([{" else i + 1
        return a, self.rtrim(a, min(i, b))

    # --- ローカル変数 ---
    KT_VAR = re.compile(r"(?:(?:lateinit|const|private)\s+)*(val|var)\s+(?:(\w+)\s*(?::\s*([^=\n{]+?))?(?=\s*(?:=|\bby\b|\n|;|$|\{|\)))"
                        r"|\(([^)]*)\))")
    JAVA_VAR = re.compile(r"(?:final\s+)?((?:[A-Za-z_$][\w$.]*)(?:\s*<[\w$.,<>?\s\[\]&]*>)?(?:\s*\[\s*\])*)\s+"
                          r"([A-Za-z_$][\w$]*)\s*(?:\[\s*\]\s*)*(?=[=;,:)])")

    def local_vars(self, i, b, end=None, kind="local"):
        end = self.scope_end[-1] if end is None else end
        if self.kt:
            m = self.KT_VAR.match(self.c, i, b)
            if not m:
                return
            mut = m.group(1) == "var"
            if m.group(2):
                self.declare(m.group(2), m.start(2), -1, end, kind, mut, m.group(3) or "")
            else:
                self.names(m.group(4), m.start(4), -1, end, kind, mut)
            return
        m = self.JAVA_VAR.match(self.c, i, b)
        if not m or m.group(1).split()[0].split("<")[0] in cm.JAVA_NOT_TYPE_WORDS | {"package", "import", "break",
                                                                                     "continue"}:
            return
        final = self.c.startswith("final", i)
        typ = re.sub(r"^final\s+", "", m.group(1))
        self.declare(m.group(2), m.start(2), -1, end, kind, not final, typ)
        j = m.end()     # int a = 1, b = 2;
        angle = 0
        while j < b and self.c[j] != ";":
            ch = self.c[j]
            if ch in "([{":
                j = self.p.close(j) + 1
                continue
            if ch == "<":
                angle += 1
            elif ch == ">" and angle:
                angle -= 1
            elif ch == ":" and kind == "loop":
                break
            elif ch == ",":
                m2 = re.compile(r",\s*([A-Za-z_$][\w$]*)\s*(?=[=;,])").match(self.c, j, b)
                if m2:
                    self.declare(m2.group(1), m2.start(1), -1, end, kind, not final, typ)
            j += 1

    def names(self, text, pos, start, end, kind, mutable):
        """「a, (b: Int, c)」のような並びの名前を宣言する。型の中の名前は除く。"""
        depth, in_type = 0, False
        i = 0
        while i < len(text):
            ch = text[i]
            if ch == "<":
                depth += 1
            elif ch == ">" and depth:
                depth -= 1
            elif ch == ":" and depth == 0:
                in_type = True
            elif ch == "," and depth == 0:
                in_type = False
            m = IDENT_RE.match(text, i)
            if m:
                if not in_type and depth == 0:
                    self.declare(m.group(), pos + i, start, end, kind, mutable)
                i = m.end()
                continue
            i += 1

    def fix_decls(self, k, pos):
        """k 番目以降の、見え始める位置が決まっていない宣言を pos から見えるようにする。"""
        for x in range(k, len(self.decls)):
            d = self.decls[x]
            if d[2] == -1:
                self.decls[x] = d[:2] + (pos,) + d[3:]

    # --- 制御構文 ---
    def paren(self, i, b):
        """i 以降の ( の中身: (開始, 終わり, 直後)。なければ None。"""
        i = self.ws(i, b)
        if i >= b or self.c[i] != "(":
            return None
        e = min(self.p.close(i), b)
        return i + 1, e, min(e + 1, b)

    def control(self, w, i, b, label=None):
        c = self.c
        j = i + len(w)
        if w == "if":
            pr = self.paren(j, b)
            if not pr:
                return None, i
            n = self.node("if", i, cond=("c", pr[0], pr[1], True), els=None)
            pre = self.expr(pr[0], pr[1], False)[0]
            n["pre"] = pre
            n["then"], e = self.body(pr[2], b)
            k = self.ws(e, b)
            if k < b and c[k] == ";" and self.kt:
                k = self.ws(k + 1, b)
            if self.word_at(k) == "else" and k < b and not re.compile(r"else\s*->").match(c, k):
                n["elseAt"] = k
                n["els"], e = self.body(k + 4, b)
            n["b"] = e
            return n, e
        if w in ("when", "switch"):
            return self.switch(w, i, j, b, label)
        if w in ("for", "while"):
            pr = self.paren(j, b)
            if not pr:
                return None, i
            n = self.node("loop", i, kw=w, label=label, cond=None)
            n["pre"] = self.expr(pr[0], pr[1], False)[0] if w == "while" else []
            k = len(self.decls)
            if w == "while":
                n["cond"] = ("c", pr[0], pr[1], True)
                n["inf"] = c[pr[0]:pr[1]].strip() == "true"
            elif self.kt:
                m = re.compile(r"\s*(.*?)\s+in\b", re.S).match(c, pr[0], pr[1])
                if m:
                    self.names(m.group(1).replace("(", " ").replace(")", " "), m.start(1), -1, -1, "loop", False)
                n["inf"] = False
            else:
                self.local_vars(self.ws(pr[0], pr[1]), pr[1], -1, "loop")
                parts = c[pr[0]:pr[1]].split(";")
                n["inf"] = len(parts) == 3 and parts[1].strip() in ("", "true")
            self.jumpctx.append((n, "loop", label))
            n["body"], e = self.body(pr[2], b)
            self.jumpctx.pop()
            for x in range(k, len(self.decls)):
                d = self.decls[x]
                if d[3] == -1:
                    self.decls[x] = d[:3] + (e,) + d[4:]
            self.fix_decls(k, pr[0])
            n["head"] = (pr[0], pr[1])
            n["b"] = e
            return n, e
        if w == "do":
            k = self.ws(j, b)
            if not self.kt and c[k:k + 1] != "{" and not re.compile(r"\s").match(c, j):
                return None, i
            n = self.node("loop", i, kw="do", label=label, cond=None, head=None, inf=False, pre=[])
            self.jumpctx.append((n, "loop", label))
            n["body"], e = self.body(j, b)
            self.jumpctx.pop()
            m = re.compile(r"\s*while\s*(?=\()").match(c, e, b)
            if m:
                pr = self.paren(m.end(), b)
                n["cond"] = ("c", pr[0], pr[1], True)
                n["inf"] = c[pr[0]:pr[1]].strip() == "true"
                e = pr[2]
            n["b"] = e
            return n, e
        if w == "try":
            n = self.node("try", i, catches=[], final=None)
            pr = self.paren(j, b)
            k = len(self.decls)
            if pr:
                self.local_vars(self.ws(pr[0], pr[1]), pr[1], self.scope_end[-1])
                self.fix_decls(k, pr[0])
                j = pr[2]
            j = self.ws(j, b)
            if c[j:j + 1] != "{":
                return None, i
            n["body"], e = self.body(j, b)
            while True:
                m = re.compile(r"\s*(catch|finally)\b\s*").match(c, e, b)
                if not m:
                    break
                if m.group(1) == "finally":
                    n["final"], e = self.body(m.end(), b)
                    continue
                pr = self.paren(m.end(), b)
                if not pr:
                    break
                k = len(self.decls)
                head = c[pr[0]:pr[1]]
                cat = {"a": m.start(1), "line_a": pr[0]}
                if self.kt:
                    mm = re.match(r"\s*(\w+)\s*:\s*(.+?)\s*$", head, re.S)
                    name, typ, np = (mm.group(1), mm.group(2), pr[0] + mm.start(1)) if mm else ("", head.strip(), 0)
                else:
                    mm = re.match(r"\s*(?:final\s+)?(.+?)\s+(\w+)\s*$", head, re.S)
                    name, typ, np = (mm.group(2), mm.group(1), pr[0] + mm.start(2)) if mm else ("", head.strip(), 0)
                cat["x"] = re.sub(r"\s+", " ", typ)
                cat["body"], e = self.body(pr[2], b)
                cat["b"] = e
                self.declare(name, np, pr[0], e, "catch", not self.kt, typ)
                n["catches"].append(cat)
            n["b"] = e
            return n, e
        if w == "synchronized":
            pr = self.paren(j, b)
            if not pr:
                return None, i
            k = self.ws(pr[2], b)
            if self.kt or c[k:k + 1] != "{":
                return None, i
            n = self.node("block", i, x="synchronized", label=None)
            n["body"], e = self.body(k, b)
            n["b"] = e
            return n, e
        return None, i

    def switch(self, w, i, j, b, label):
        c = self.c
        pr = self.paren(j, b)
        k0 = len(self.decls)
        subject = None
        if pr:
            a = self.ws(pr[0], pr[1])
            m = re.compile(r"val\s+\w+[^=]*=\s*").match(c, a, pr[1])
            if m:
                self.local_vars(a, pr[1])
            subject = (a, self.rtrim(a, pr[1]))
            j = pr[2]
        j = self.ws(j, b)
        if j >= b or c[j] != "{" or (w == "switch" and not pr):
            return None, i
        end = min(self.p.close(j), b)
        n = self.node("switch", i, kw=w, subject=subject, branches=[], label=label, old=False)
        n["pre"] = self.expr(pr[0], pr[1], False)[0] if pr else []
        self.jumpctx.append((n, "switch" if w == "switch" else "when", label))
        if w == "when":
            k = j + 1
            while True:
                k = self.ws(k, end)
                while k < end and c[k] in ";,":
                    k = self.ws(k + 1, end)
                arrow = self.find(k, end, "->")
                if arrow < 0:
                    break
                br = {"a": k, "label": (k, self.rtrim(k, arrow)), "fall": False}
                br["else"] = c[k:arrow].strip() == "else"
                br["labels"] = [] if br["else"] else self.comma_parts(k, arrow) if subject else [br["label"]]
                br["body"], e = self.body(arrow + 2, end)
                br["b"] = e
                n["branches"].append(br)
                k = max(e, arrow + 2)
        else:
            self.java_cases(n, j + 1, end)
        self.jumpctx.pop()
        self.fix_decls(k0, i)
        n["b"] = min(end + 1, b)
        return n, n["b"]

    def comma_parts(self, a, b):
        out, i, s = [], a, a
        while i < b:
            if self.c[i] == ",":
                out.append((self.ws(s, i), self.rtrim(s, i)))
                s = i + 1
            i = self.p.close(i) + 1 if self.c[i] in "([{" else i + 1
        if self.c[s:b].strip():
            out.append((self.ws(s, b), self.rtrim(s, b)))
        return out

    def find(self, i, b, s):
        while i < b:
            if self.c.startswith(s, i):
                return i
            i = self.p.close(i) + 1 if self.c[i] in "([{" else i + 1
        return -1

    CASE_RE = re.compile(r"\b(case|default)\b")

    def java_cases(self, n, a, end):
        c = self.c
        marks = []      # (ラベルの開始, ラベルの終わり, 本体の開始, default か, -> か)
        i = a
        while i < end:
            if c[i] in "([{":
                i = self.p.close(i) + 1
                continue
            m = self.CASE_RE.match(c, i, end)
            if m and (i == 0 or not (c[i - 1].isalnum() or c[i - 1] in "_$.")):
                k = m.end()
                while k < end and c[k] != ":" and not c.startswith("->", k):
                    k = self.p.close(k) + 1 if c[k] in "([{" else k + 1
                arrow = c.startswith("->", k)
                marks.append((i, k, k + (2 if arrow else 1), m.group(1) == "default", arrow))
                i = k + (2 if arrow else 1)
                continue
            i += 1
        n["old"] = not any(m[4] for m in marks)
        pend = []
        for x, (la, lb, ba, dflt, arrow) in enumerate(marks):
            stop = marks[x + 1][0] if x + 1 < len(marks) else end
            lab = (la, lb) if dflt else (self.ws(la + 4, lb), self.rtrim(la + 4, lb))
            if not arrow and not c[ba:stop].strip():
                pend.append((la, lab, dflt))        # case A: case B: … は 1 つにまとめる
                if x + 1 < len(marks):
                    continue
            items = pend + ([] if pend and pend[-1][0] == la else [(la, lab, dflt)])
            pend = []
            br = {"a": items[0][0], "labels": [it[1] for it in items if not it[2]], "else": any(it[2] for it in items),
                  "label": (items[0][1][0], items[-1][1][1]), "fall": False}
            br["body"] = self.block(ba, stop) if not arrow else self.body(ba, stop)[0]
            br["b"] = self.rtrim(ba, stop)
            n["branches"].append(br)

    def jump(self, w, i, b, in_paren):
        c = self.c
        n = self.node("jump", i, kw=w, label=None)
        j = i + len(w)
        if c[j:j + 1] == "@" and self.kt:
            lm = IDENT_RE.match(c, j + 1)
            if lm:
                n["label"] = lm.group()
                j = lm.end()
        elif not self.kt and w in ("break", "continue"):
            lm = re.compile(r"[ \t]+([A-Za-z_$][\w$]*)").match(c, j, b)
            if lm:
                n["label"] = lm.group(1)
                j = lm.end()
        n["target"] = self.target(w, n["label"])
        n["kids"] = []
        k = j
        while k < b and c[k] in " \t":
            k += 1
        e = j
        if k < b and c[k] not in "\n;,)]}" and w in ("return", "throw") and self.word_at(k) != "else":
            n["kids"], e = self.expr(k, b, True)
        n["b"] = self.rtrim(i, e)
        return n, e

    def target(self, w, label):
        """行き先のノード id（関数の外なら None）。"""
        if w == "throw":
            return None
        for nd, kind, lab in reversed(self.jumpctx):
            if w == "return":
                if kind == "fun":
                    return nd["id"]
                if kind == "lambda" and ((label and lab == label) or not self.kt):
                    return nd["id"]
            elif label:
                if lab == label:
                    return nd["id"]
            elif kind == "loop" or (kind == "switch" and w == "break"):
                return nd["id"]
        return None

    def local_decl(self, m, i, b):
        """関数の中の関数・クラスの宣言。"""
        kw = m.group(1)
        if kw != "fun":
            brace = self.p.find_body(m.end(), b, False)
            if brace[0] != "block":
                return None
            e = min(self.p.close(brace[1]), b)
            n = self.node("simple", i)
            n["kids"] = self.members(brace[1] + 1, e)
            n["b"] = min(e + 1, b)
            return n, n["b"]
        f, e = self.fun_node(m.start(1), b)
        if not f:
            return None
        n = self.node("simple", i, kids=[f])
        n["b"] = e
        return n, e

    def fun_node(self, i, b):
        """i は fun の位置（ローカル関数・無名関数・無名オブジェクトのメンバー）。"""
        c = self.c
        o = c.find("(", i, b)
        if o < 0:
            return None, i
        name = re.sub(r"^fun\s*(<[^(]*>\s*)?", "", c[i:o]).strip()
        cl = self.p.close(o)
        kind, pos = self.p.find_body(cl + 1, b, True)
        if not kind:
            return None, i
        return self.fun_like(name or "無名の関数", i, (o + 1, cl), kind, pos, b, "later")

    def fun_like(self, name, i, params, kind, pos, b, mode):
        n = self.node("lambda", i, callee=name, recv=None, mode=mode, safe=False, member=True, this=None, it=None,
                      label=None, params=[])
        e = min(self.p.close(pos) + 1, b) if kind == "block" else self.p.expr_end(pos + 1, b)
        self.params(params[0], params[1], pos, e)
        self.jumpctx.append((n, "fun", None))
        self.scope_end.append(e)
        if kind == "block":
            n["body"] = self.block(pos + 1, e - 1)
        else:
            n["body"] = self.expr_body(pos + 1, e)
        self.scope_end.pop()
        self.jumpctx.pop()
        n["b"] = e
        return n, e

    def expr_body(self, a, b):
        a = self.ws(a, b)
        n = self.node("jump", a, kw="return", label=None, target=self.target("return", None), implicit="=")
        n["kids"] = self.expr(a, b, False)[0]
        n["b"] = self.rtrim(a, b)
        return [n]

    def params(self, a, b, start, end):
        c = self.c
        if self.kt:
            for m in re.compile(r"(?:^|,|\()\s*(?:@\w+(?:\([^)]*\))?\s+)*(?:(?:vararg|noinline|crossinline|private|val|var|"
                                r"override|internal|protected|public)\s+)*(\w+)\s*:\s*([^,=]+)").finditer(
                                    c[a:b] if a < b else ""):
                pos = a + m.start(1)
                # 関数型の中の名前（(id: Int) -> Unit）を除く
                if self.depth0(a, pos):
                    self.declare(m.group(1), pos, start, end, "param", False, c[a + m.start(2):self.type_end(a + m.start(2), b)])
            return
        for m in re.compile(r"(?:^|,)\s*((?:@\w+(?:\([^)]*\))?\s+)*(?:final\s+)?)([\w$.]+(?:\s*<[^()]*?>)?(?:\s*\[\s*\])*"
                            r"(?:\s*\.\.\.)?)\s+(\w+)\s*(?=,|$)").finditer(c[a:b] if a < b else ""):
            self.declare(m.group(3), a + m.start(3), start, end, "param", "final" not in m.group(1), m.group(2))

    def type_end(self, i, b):
        depth = 0
        while i < b:
            ch = self.c[i]
            if ch in "([{":
                i = self.p.close(i)
            elif ch == "<":
                depth += 1
            elif ch == ">" and self.c[i - 1] != "-":
                depth -= 1
            elif ch == "=" or (ch == "," and depth <= 0):
                return i
            i += 1
        return b

    def depth0(self, a, pos):
        i = a
        while i < pos:
            if self.c[i] in "([{":
                i = self.p.close(i)
                if i >= pos:
                    return False
            i += 1
        return True

    def members(self, a, b):
        """無名オブジェクト・ローカルクラスの本体にある関数。"""
        c, out, i = self.c, [], a
        while i < b:
            if c[i] in "([{":
                i = self.p.close(i) + 1
                continue
            m = IDENT_RE.match(c, i, b)
            if not m:
                i += 1
                continue
            f = None
            if self.kt and m.group() == "fun":
                f, e = self.fun_node(i, b)
            elif not self.kt:
                o = self.ws(m.end(), b)
                if o < b and c[o] == "(" and m.group() not in cm.JAVA_NON_METHOD:
                    cl = self.p.close(o)
                    t = re.compile(r"\s*(?:throws\s+[\w$.,\s]+?)?\s*(\{)").match(c, cl + 1, b)
                    prev = self.p.prev_nonws(i)
                    if t and (c[prev].isalnum() or c[prev] in "_>]"):
                        f, e = self.fun_like(m.group(), i, (o + 1, cl), "block", t.start(1), b, "later")
            if f:
                f["obj"] = True
                out.append(f)
                i = e
            else:
                i = m.end()
        return out

    # --- 式 ---
    def expr(self, i, b, nl, callee=None):
        """式の中のラムダ・分岐・抜け出しを探す。(ノードの並び, 直後の位置)。

        nl: 改行・; ・閉じかっこ・else で終わる（文としての式）。False なら b まで続ける（かっこの中）。
        callee: かっこの中を読んでいるときの、呼び出しの (名前, 受け手の範囲, ?. か)。"""
        c, kt = self.c, self.kt
        kids = top = []
        base = or_base = top        # ?: と && のノードを足す先
        and_a = or_a = i            # && / || の左辺の開始
        left = i                    # ?: の左辺の開始
        started = False
        arg_a = i                   # 今の引数の開始
        while i < b:
            ch = c[i]
            if ch == "\n":
                if nl and kt and started:
                    j = self.ws(i, b)
                    if j >= b:
                        return top, i
                    k = self.p.prev_nonws(i)
                    last = c[max(0, k - 11):k + 1]
                    cont = (c[k] in "=+-*/%.&|<:" and not last.endswith(("++", "--"))) or last.endswith("->") \
                        or CONT_WORD_RE.search(last)
                    if not cont and not CONT_START_RE.match(c, j):
                        return top, i
                    i = j
                    continue
                i += 1
                continue
            if ch in " \t\r":
                i += 1
                continue
            if ch in ")]}" or (ch == ";" and nl):
                return top, i
            if ch == ",":
                if nl and kt:
                    return top, i
                kids, i = top, i + 1
                base = or_base = top
                left = arg_a = and_a = or_a = i
                continue
            if ch == "(" or ch == "[":
                e = min(self.p.close(i), b)
                info = self.callee_before(i) if ch == "(" else None
                kids.extend(self.expr(i + 1, e, False, info)[0])
                i, started = min(e + 1, b), True
                continue
            if ch == "{":
                n, e = self.brace(i, b, callee, arg_a)
                kids.extend(n)
                i, started = max(e, i + 1), True
                continue
            if kt and c.startswith("?:", i):
                kids = base
                a1 = self.elvis_left(left, i)
                n = self.node("if", a1, cond=("n", a1, self.rtrim(a1, i), True), then=[], els=None, elvis=True)
                n["b"] = i
                n["rhs"] = self.ws(i + 2, b)
                kids.append(n)
                kids = n["then"]
                i += 2
                continue
            if c.startswith("&&", i) or c.startswith("||", i):   # 右辺は、左辺しだいで評価される
                is_and = ch == "&"
                a1 = self.ws(and_a if is_and else or_a, i)
                n = self.node("if", a1, cond=("c", a1, self.rtrim(a1, i), is_and), then=[], els=None, synth=True)
                n["b"] = i
                (or_base if is_and else top).append(n)
                kids = base = n["then"]
                if not is_and:
                    or_base = base
                    and_a = i + 2
                left = i + 2
                i += 2
                continue
            if not kt and c.startswith("->", i):    # Java のラムダ
                n, e = self.java_lambda(i, b, callee, arg_a)
                kids.append(n)
                i, started = max(e, i + 2), True
                continue
            if ch == "=" and c[i + 1:i + 2] not in ("=", ">") and c[i - 1] not in "=!<>+-*/%&|^":
                left = and_a = or_a = i + 1
                i += 1
                continue
            m = IDENT_RE.match(c, i, b)
            if not m:
                started = True
                i += 1
                continue
            w = m.group()
            k = self.p.prev_nonws(i)
            free = not (k >= 0 and (c[k] == "." and c[k - 1:k] != "." or c[max(0, k - 1):k + 1] == "::"))
            if w in self.words and free:
                if w == "else":
                    if nl:
                        return top, i
                elif w in JUMPS:
                    n, e = self.jump(w, i, b, not nl)
                    if n["kw"] == "return" or w == "throw" or kt:
                        kids.append(n)
                        i, started = max(e, m.end()), True
                        continue
                elif w == "object" and kt:
                    kind, pos = self.p.find_body(m.end(), b, False)
                    if kind == "block" and c[self.ws(m.end(), b):][:1] in (":", "{"):
                        e = min(self.p.close(pos), b)
                        kids.extend(self.members(pos + 1, e))
                        i, started = min(e + 1, b), True
                        continue
                elif w == "fun" and kt:
                    f, e = self.fun_node(i, b)
                    if f:
                        kids.append(f)
                        i, started = e, True
                        continue
                elif w in ("if", "when", "try", "for", "while", "do", "switch"):
                    n, e = self.control(w, i, b)
                    if n:
                        kids.append(n)
                        i, started = max(e, m.end()), True
                        continue
            started = True
            i = m.end()
        return top, b

    def elvis_left(self, a, i):
        """?: の左辺の開始（val x = や return、&& の後ろから）。"""
        c = self.c
        a = self.ws(a, i)
        m = re.compile(r"(?:return(?:@\w+)?|throw|in)\s+").match(c, a, i)
        if m:
            a = m.end()
        k = a
        while k < i:
            if c[k] in "([{":
                k = self.p.close(k) + 1
                continue
            two = c[k:k + 2]
            if two in ("&&", "||", "==", "!=", "->", "<=", ">="):
                a = self.ws(k + 2, i)
                k += 2
                continue
            k += 1
        return a

    def chain_start(self, k):
        """k（. の位置など）の前の、受け手の式の開始。"""
        c = self.c
        i = k
        while True:
            j = self.p.prev_nonws(i)
            while j >= 0 and c[j] in "!?" and c[j - 1:j + 1] in ("!!", "?.") or (j >= 0 and c[j] == "!"):
                j = self.p.prev_nonws(j)
            if j < 0:
                return i
            if c[j] in ")]}":
                o = self.p.match.get(j)
                if o is None:
                    return i
                i = o
                q = self.p.prev_nonws(i)
                if c[j] == "}" and q >= 0 and (c[q] == ")" or c[q].isalnum() or c[q] in "_"):
                    if self.c[q + 1:i].count("\n"):
                        return i
                    continue        # foo(x) { … } / foo { … }
                if c[j] == ")" and q >= 0 and c[q] == ">" and q == i - 1:
                    r = self.angle_back(q)
                    if r is not None:
                        i = r
                        continue
                if c[j] in ")]" and q == i - 1 and q >= 0 and (c[q].isalnum() or c[q] in "_)]"):
                    if IDENT_RE.match(self.word_back(q)) and self.word_back(q) in ("if", "when", "while", "for", "return"):
                        return i
                    continue
            elif c[j].isalnum() or c[j] in "_$\"'@":
                if c[j] in "\"'":
                    q = c.rfind(c[j], 0, j)
                    while c[j] == '"' and q > 0 and c[q - 1] == '"' and c[j - 1] == '"':
                        q -= 1
                    i = max(q, 0)
                else:
                    i = j + 1 - len(self.word_back(j))
                    if c[i - 1:i] == "@":       # this@Label
                        i -= 1
                        continue
                    if self.word_back(j) in ("return", "else", "in", "throw"):
                        return self.ws(j + 1, k)
            else:
                return i
            q = self.p.prev_nonws(i)
            if q >= 0 and c[q] == "." and c[q - 1:q] != ".":
                i = q - 1 if c[q - 1:q] == "?" else q
                continue
            if q >= 1 and c[q - 1:q + 1] == "::":
                i = q - 1
                continue
            return i

    def word_back(self, j):
        c, k = self.c, j
        while k >= 0 and (c[k].isalnum() or c[k] in "_$"):
            k -= 1
        return c[k + 1:j + 1]

    def angle_back(self, q):
        c, depth = self.c, 0
        while q >= 0:
            if c[q] == ">":
                depth += 1
            elif c[q] == "<":
                depth -= 1
                if depth == 0:
                    return q
            elif c[q] in "(){};\n":
                return None
            q -= 1
        return None

    def callee_before(self, o):
        """o（( か { ）の前の呼び出し: (名前, 受け手の範囲 か None, ?. か, 名前の位置) か None。"""
        c = self.c
        k = self.p.prev_nonws(o)
        if k >= 0 and c[k] == ">" and c[k - 1] != "-":
            r = self.angle_back(k)
            k = self.p.prev_nonws(r) if r is not None else -1
        if k < 0 or not (c[k].isalnum() or c[k] in "_$"):
            return None
        name = self.word_back(k)
        s = k + 1 - len(name)
        if name in cm.KT_MODIFIERS or name in self.words or name in ("in", "is", "as"):
            return None
        q = self.p.prev_nonws(s)
        if q >= 0 and c[q] == ".":
            safe = c[q - 1:q] == "?"
            dot = q - 1 if safe else q
            a = self.chain_start(dot)
            return name, (a, self.rtrim(a, dot)), safe, s
        return name, None, False, s

    def lambda_node(self, i, info, how=None):
        name, recv, safe, _ = info if info else (how or "", None, False, i)
        mode = "once" if name in SCOPE_FUNCS else "each" if name in EACH_FUNCS else "later"
        return self.node("lambda", i, callee=name, recv=recv, mode=mode, safe=bool(safe and recv), member=False,
                         stored=info is None, label=name, params=[], this=None, it=None, args=None)

    def brace(self, i, b, callee, arg_a):
        """式の中の { }。([ノード], 直後の位置)。"""
        c = self.c
        e = min(self.p.close(i), b)
        after = min(e + 1, b)
        if not self.kt:
            k = self.p.prev_nonws(i)
            if k >= 0 and c[k] == ")":         # new X() { … }
                o = self.p.match.get(k, 0)
                if re.search(r"\bnew\s+[\w$.]+(?:\s*<[^;{}()]*>)?\s*$", c[max(0, o - 300):o]):
                    return self.members(i + 1, e), after
            return self.expr(i + 1, e, False)[0], after   # 配列の初期化
        # Kotlin のラムダ
        k = self.p.prev_nonws(i)
        label = None
        q = i
        if k >= 0 and c[k] == "@":
            label = self.word_back(k - 1)
            q = k - len(label)
            k = self.p.prev_nonws(q)
        info, args = None, None
        if k >= 0 and c[k] == ")" and k in self.p.match:
            info = self.callee_before(self.p.match[k])
            args = (self.p.match[k] + 1, k)
        elif k >= 0 and (c[k].isalnum() or c[k] in "_>`"):
            info = self.callee_before(q)
        how = None
        if info is None and callee and (k < 0 or c[k] in "(,="):
            m = re.compile(r"\s*(\w+)\s*=(?!=)").match(c, arg_a, i)
            info = callee if not m else (callee[0] + "(" + m.group(1) + ")",) + tuple(callee[1:])
        elif info is None:
            m = re.search(r"(\w+)\s*(?::[^=\n]*)?=\s*$", c[max(0, i - 200):i])
            how = m.group(1) if m else None
        n = self.lambda_node(i, info, how)
        if label:
            n["label"] = label
        elif info:
            n["label"] = info[0].split("(")[0]
        n["args"] = args
        ba = i + 1
        dk = len(self.decls)
        m = LAMBDA_HEAD_RE.match(c, i + 1, e)
        if m:
            self.names(m.group(1).replace("(", " ").replace(")", " "), m.start(1), i, e, "lambda", False)
            n["params"] = [(d[0], d[1]) for d in self.decls[dk:]]
            n["explicit"] = True
            ba = m.end()
        self.jumpctx.append((n, "lambda", n["label"]))
        n["body"] = self.block(ba, e)
        self.jumpctx.pop()
        n["b"] = after
        return [n], after

    def java_lambda(self, i, b, callee, arg_a):
        c = self.c
        m = re.search(r"(\w+)\s*=\s*(?:\([^()]*\)|\w+)\s*$", c[max(0, i - 200):i])
        n = self.lambda_node(i, callee, m.group(1) if m and not callee else None)
        if n["mode"] == "once":
            n["mode"] = "later"
        k = self.p.prev_nonws(i)
        if c[k] == ")":
            pa, pb = self.p.match.get(k, k) + 1, k
        else:
            pa, pb = k + 1 - len(self.word_back(k)), k + 1
        j = self.ws(i + 2, b)
        if c[j:j + 1] == "{":
            e = min(self.p.close(j) + 1, b)
        else:
            e = j
            while e < b and c[e] not in ",;":
                e = self.p.close(e) + 1 if c[e] in "([{" else e + 1
            e = min(e, b)
        for seg in re.finditer(r"[^,]+", c[pa:pb]):
            names = list(IDENT_RE.finditer(seg.group()))
            if names:
                pos = pa + seg.start() + names[-1].start()
                self.declare(names[-1].group(), pos, pa, e, "lambda", True)
                n["params"].append((names[-1].group(), pos))
        n["explicit"] = True
        self.jumpctx.append((n, "lambda", None))
        n["body"] = self.block(j + 1, e - 1) if c[j:j + 1] == "{" else self.expr_body(j, e)
        self.jumpctx.pop()
        n["b"] = e
        return n, e


# ---------------------------------------------------------------------------
# 文字列の整形
# ---------------------------------------------------------------------------
def visible_text(p, a, b):
    """コメントを除いたソース。"""
    return "".join(ch if cl != " " or ch.isspace() else " " for ch, cl in zip(p.src[a:b], p.clean[a:b]))


def short_text(p, a, b, limit=100):
    """1 行に縮めたソース。長い { } の中身は … にする。"""
    out, i = [], a
    while i < b:
        if p.clean[i] == "{":
            e = min(p.close(i), b)
            if e - i > 24:
                out.append("{ … }")
                i = e + 1
                continue
        out.append(p.src[i] if p.clean[i] != " " or p.src[i].isspace() else " ")
        i += 1
    s = re.sub(r"\s+", " ", "".join(out)).strip()
    s = re.sub(r" (?=\??\.\w)", "", s)
    return s if len(s) <= limit else s[:limit - 1] + "…"


# ---------------------------------------------------------------------------
# 流れの解析: 抜け出し（return など）と、その後ろの行の条件
# ---------------------------------------------------------------------------
class Flow:
    def __init__(self, p, on_line):
        """on_line(a, b, 条件の並び, ラムダの重なり): 範囲 a〜b の行の条件が決まるごとに呼ぶ（外側から順に）。"""
        self.p = p
        self.on_line = on_line
        self._outs, self._falls, self._esc = {}, {}, {}

    # --- 部分ノード ---
    @staticmethod
    def parts(n):
        t = n["t"]
        if t in ("simple", "jump"):
            return [n["kids"]]
        if t == "if":
            return [n.get("pre") or [], n["then"], n["els"] or []]
        if t == "switch":
            return [n["pre"]] + [br["body"] for br in n["branches"]]
        if t == "loop":
            return [n["pre"], n["body"]]
        if t == "try":
            return [n["body"]] + [k["body"] for k in n["catches"]] + [n["final"] or []]
        return [n["body"]]

    def outs(self, n):
        """n から外へ抜け出す jump の並び。"""
        r = self._outs.get(n["id"])
        if r is not None:
            return r
        t = n["t"]
        if t == "lambda" and (n["member"] or n["mode"] == "later" and not self.p.kotlin):
            r = []
        elif t == "try" and n["catches"]:
            r = [j for j in self.outs_of(n["body"]) if j["kw"] != "throw"]
            for ps in self.parts(n)[1:]:
                r += self.outs_of(ps)
        else:
            r = [j for ps in self.parts(n) for j in self.outs_of(ps) if j["target"] != n["id"]]
            if t == "lambda" and n["callee"] in CATCHING_FUNCS:
                r = [j for j in r if j["kw"] != "throw"]
            if t == "jump":
                r = r + [n]
        self._outs[n["id"]] = r
        return r

    def outs_of(self, stmts):
        return [j for s in stmts for j in self.outs(s)]

    def own(self, n, kws=None):
        """n を行き先にする jump があるか。"""
        return [j for ps in self.parts(n) for j in self.outs_of(ps)
                if j["target"] == n["id"] and (kws is None or j["kw"] in kws)]

    def falls_of(self, stmts):
        return all(self.falls(s) for s in stmts)

    def falls(self, n):
        """n の後ろの文に進むことがあるか。"""
        r = self._falls.get(n["id"])
        if r is None:
            r = self._falls[n["id"]] = self._calc_falls(n)
        return r

    def _calc_falls(self, n):
        t = n["t"]
        if t == "jump":
            return False
        if t == "simple":
            return self.falls_of(n["kids"])
        if t == "if":
            return self.falls_of(n.get("pre") or []) and \
                (n["els"] is None or self.falls_of(n["then"]) or self.falls_of(n["els"]))
        if t == "loop":
            if n["inf"]:
                return bool(self.own(n, ("break",)))
            if n["kw"] == "do":
                return self.falls_of(n["body"]) or bool(self.own(n))
            return True
        if t == "switch":
            if self.own(n) or not any(br["else"] for br in n["branches"]):
                return True
            if n["old"] and n["branches"]:
                return self.falls_of(n["branches"][-1]["body"])
            return any(self.falls_of(br["body"]) for br in n["branches"])
        if t == "try":
            if n["final"] and not self.falls_of(n["final"]):
                return False
            return self.falls_of(n["body"]) or any(self.falls_of(k["body"]) for k in n["catches"])
        if t == "block":
            return self.falls_of(n["body"]) or bool(self.own(n))
        # lambda
        if n["mode"] != "once" or n["safe"] or n["callee"] in CATCHING_FUNCS or n["callee"] in ("takeIf", "takeUnless"):
            return True
        return self.falls_of(n["body"]) or bool(self.own(n))

    def fuzzy(self, n, what, outs):
        """中のどこかで抜けた可能性がある、という条件（どの条件で抜けるかまでは言わない）。"""
        l1, l2 = self.p.line(n["a"]), self.p.line(max(n["a"], n["b"] - 1))
        rng = "%d 行目" % l1 if l1 == l2 else "%d〜%d 行目" % (l1, l2)
        js = OrderedJumps(self.p, outs)
        s = "%sの%sの途中で、%s" % (rng, what, js)
        return (("o", s + "を通った", s + "を通っていない", n["b"], True),), None

    def escapes_of(self, stmts):
        if not self.falls_of(stmts):
            js = self.outs_of(stmts)
            return [((), js[0] if len(js) == 1 else None)]
        return [x for s in stmts for x in self.escapes(s)]

    def escapes(self, n):
        """n の途中で抜ける条件の並び: [(条件の並び, jump か None)]。"""
        r = self._esc.get(n["id"])
        if r is None:
            r = self._esc[n["id"]] = self._calc_escapes(n) if self.falls(n) else [((), None)]
        return r

    def _calc_escapes(self, n):
        t = n["t"]
        if t == "simple":
            return self.escapes_of(n["kids"])
        if t == "if":
            out = list(self.escapes_of(n.get("pre") or []))
            out += [((n["cond"],) + c, j) for c, j in self.escapes_of(n["then"])]
            out += [((flip(n["cond"]),) + c, j) for c, j in self.escapes_of(n["els"] or [])]
            return out
        if t == "loop":
            outs = self.outs(n)
            out = [self.fuzzy(n, "ループ", outs)] if outs else []
            if n["cond"] and not self.own(n, ("break",)):
                out.append(((n["cond"][:4] + (n["b"],),), "loop-end"))
            return out
        if t == "switch":
            out = list(self.escapes_of(n["pre"]))
            brs = branch_lits(n, self)
            if self.own(n):
                # break で抜ける枝を除き、必ず抜ける枝だけを使う
                rest = []
                for br, lits, exact in brs:
                    if not exact or any(j["target"] == n["id"] for j in self.outs_of(br["body"])) or self.falls_of(br["body"]):
                        rest += [j for j in self.outs_of(br["body"]) if j["target"] != n["id"]]
                    else:
                        out += [(tuple(lits), first_out(self.outs_of(br["body"])))]
                if rest:
                    out.append(self.fuzzy(n, n["kw"], rest))
                return out
            for br, lits, _ in brs:
                out += [(tuple(lits) + c, j) for c, j in self.escapes_of(br["body"])]
            return out
        if t == "try":
            out = []
            line = self.p.line(n["a"])
            head = "try（%d 行目）の中で" % line
            if n["catches"]:
                if not self.falls_of(n["body"]):
                    out.append(((("o", head + "例外が起きなかった", head + "例外が起きた", n["a"], True),), None))
                else:
                    js = [j for j in self.outs_of(n["body"]) if j["kw"] != "throw"]
                    if js:
                        out.append(self.fuzzy(n, "try", js))
            else:
                out += self.escapes_of(n["body"])
            for k in n["catches"]:
                js = self.outs_of(k["body"])
                if not self.falls_of(k["body"]):
                    out.append(((catch_lit(self.p, n, k),), first_out(js)))
                elif js:
                    out.append(self.fuzzy(n, "catch", js))
            return out + self.escapes_of(n["final"] or [])
        if t == "block":
            if self.own(n):
                js = self.outs(n)
                return [self.fuzzy(n, "ブロック", js)] if js else []
            return self.escapes_of(n["body"])
        # lambda
        outs = self.outs(n)
        if not outs:
            return []
        if n["mode"] == "once" and not self.own(n) and n["callee"] not in CATCHING_FUNCS:
            pre = (("n",) + n["recv"] + (False,),) if n["safe"] else ()
            return [(pre + c, j) for c, j in self.escapes_of(n["body"])]
        return [self.fuzzy(n, "%s に渡した処理" % (n["callee"] or "ラムダ"), outs)]

    # --- 行の条件 ---
    def walk(self, stmts, conds, ctx):
        for s in stmts:
            self.visit(s, conds, ctx)
            conds = conds + self.after(s)
        return conds

    def after(self, s):
        """s の後ろの文に加わる条件。"""
        if not self.falls(s):
            return [("dead", s)]
        out, seen = [], []
        for lits, j in sorted(self.escapes(s), key=lambda x: len(x[0])):
            if any(lits[:len(q)] == q for q in seen):
                continue
            seen.append(lits)
            out.append(("neg", lits, j, s))
        return out

    def visit(self, n, conds, ctx):
        t = n["t"]
        if not (n.get("elvis") or n.get("synth") or n.get("implicit") not in (None, "=")):
            self.on_line(n["a"], n["b"], conds, ctx, False)     # 式から作ったノードは、元の文の条件のままにする
        if t in ("simple", "jump"):
            self.walk(n["kids"], conds, ctx)
        elif t == "if":
            conds = self.walk(n.get("pre") or [], conds, ctx)
            if n.get("elvis"):
                self.on_line(n["rhs"], n["rhs"] + 1, conds + [n["cond"]], ctx, False)
            self.walk(n["then"], conds + [n["cond"]], ctx)
            self.walk(n["els"] or [], conds + [flip(n["cond"])], ctx)
        elif t == "switch":
            conds = self.walk(n["pre"], conds, ctx)
            for br, lits, _ in branch_lits(n, self):
                self.on_line(br["a"], br["b"], conds + lits, ctx, True)
                self.walk(br["body"], conds + lits, ctx)
        elif t == "loop":
            conds = self.walk(n["pre"], conds, ctx)
            if n["kw"] == "while":
                extra = [] if n["inf"] else [n["cond"][:4]]
                loop = ("o", "while（%d 行目）の繰り返しの中" % self.p.line(n.get("kwAt", n["a"])), "", n["a"], True)
            else:
                extra = []
                head = "for (%s)" % short_text(self.p, n["head"][0], n["head"][1], 80) if n["head"] else "do-while"
                loop = ("o", code(head) + "（%d 行目）の繰り返しの中" % self.p.line(n.get("kwAt", n["a"])), "", n["a"], True)
            self.walk(n["body"], conds + [loop] + extra, ctx)
        elif t == "try":
            self.walk(n["body"], conds, ctx)
            for k in n["catches"]:
                lits = conds + [catch_lit(self.p, n, k)]
                self.on_line(k["a"], k["b"], conds, ctx, False)
                self.walk(k["body"], lits, ctx)
            self.walk(n["final"] or [], conds, ctx)
        elif t == "block":
            self.walk(n["body"], conds, ctx)
        else:
            extra = lambda_lits(self.p, n)
            self.on_line(n["a"], n["b"], conds, ctx, False)
            self.walk(n["body"], conds + extra, ctx + [n])


def first_out(js):
    return js[0] if len(js) == 1 else None


class OrderedJumps:
    """「12 行目の return」「12・15 行目の return / break」のような説明。"""

    def __init__(self, p, js):
        kws, lines = [], []
        for j in js:
            if j["kw"] not in kws:
                kws.append(j["kw"])
            line = p.line(j["a"])
            if line not in lines:
                lines.append(line)
        shown = "・".join(str(x) for x in sorted(lines)[:5]) + (" ほか" if len(lines) > 5 else "")
        self.s = "%s 行目の %s " % (shown, " / ".join(kws))

    def __str__(self):
        return self.s


def flip(lit):
    if lit[0] == "o":
        return lit[:4] + (not lit[4],)
    if lit[0] == "m":
        return lit[:3] + (not lit[3],)
    return lit[:3] + (not lit[3],) + lit[4:]


def catch_lit(p, n, k):
    head = "try（%d 行目）の中で %s が" % (p.line(n["a"]), code(k["x"]))
    return ("o", head + "起きた", head + "起きなかった", n["a"], True)


def branch_lits(n, flow):
    """[(枝, 条件の並び, 条件が成り立てば必ずその枝に入るか)]。

    Java の case は、前の case から続けて入ること（fallthrough）があるので、続いてくるラベルも合わせる。"""
    out, prev = [], []
    chain, chain_default, exact = [], False, True      # 前の枝から続いてくるラベル・default・途中で break しないか
    all_labels = [lb for br in n["branches"] for lb in br["labels"]]
    for br in n["branches"]:
        labels = br["labels"]
        if n["subject"] is None:
            lits = [("c", lb[0], lb[1], False) for lb in prev]
            if labels:
                lits.append(("c", labels[0][0], labels[0][1], True))
        elif br["else"] or chain_default:
            others = [lb for lb in all_labels if lb not in labels and lb not in chain]
            lits = [("m", n, others, False)] if others else []
        else:
            lits = [("m", n, chain + labels, True)]
            if prev and any(re.match(r"\s*!?(?:in|is)\b", flow.p.clean[lb[0]:lb[1]]) for lb in prev + labels):
                lits.append(("m", n, list(prev), False))
        out.append((br, lits, exact))
        if n["old"] and flow.falls_of(br["body"]):
            br["fall"] = br is not n["branches"][-1]
            chain = chain + labels
            chain_default = chain_default or br["else"]
            exact = exact and not any(j["target"] == n["id"] for j in flow.outs_of(br["body"]))
        else:
            chain, chain_default, exact = [], False, True
        prev = prev + labels
    return out


def lambda_lits(p, n):
    """ラムダの中に入る条件。"""
    line = p.line(n["a"])
    out = []
    if n["safe"]:
        out.append(("n",) + n["recv"] + (False,))
    name = n["callee"]
    if n["mode"] == "once":
        return out
    if n["mode"] == "each":
        out.append(("o", "%s（%d 行目）が要素ごとに呼ぶ処理の中" % (code(name), line), "", n["a"], True))
    elif n["member"]:
        out.append(("o", "%s（%d 行目）が呼ばれたとき" % (code(name), line), "", n["a"], True))
    elif n["stored"]:
        out.append(("o", "%sに入れた処理（%d 行目）が呼ばれたとき"
                    % (code(name) + " " if name else "変数・引数", line), "", n["a"], True))
    else:
        out.append(("o", "%s（%d 行目）に渡した処理が呼ばれたとき" % (code(name), line), "", n["a"], True))
    return out


def code(s):
    return "`" + s.replace("`", "'") + "`"


# ---------------------------------------------------------------------------
# 条件 → 表示する項目
# ---------------------------------------------------------------------------
def split_cond(p, a, b, val):
    """式を && / || / ! で分ける: [(a, b, 真偽)]。val のときに成り立つことが確実なものだけに分ける。"""
    c = p.clean
    while a < b and c[a].isspace():
        a += 1
    while b > a and c[b - 1].isspace():
        b -= 1
    if a >= b:
        return []
    if c[a] == "(" and p.close(a) == b - 1:
        return split_cond(p, a + 1, b - 1, val)
    ands, ors, binary, i = [], [], False, a
    while i < b:
        if c[i] in "([{":
            i = p.close(i) + 1
            continue
        two = c[i:i + 2]
        if two == "&&":
            ands.append(i)
            i += 2
            continue
        if two == "||":
            ors.append(i)
            i += 2
            continue
        if two in ("==", "!=", "?:") or (c[i] in "<>+*/%?=" and two != "?.") or (c[i] == "-" and i > a) or \
                (c[i].isspace() and re.compile(r"\s+(?:in|is|as|instanceof|!in|!is|[a-z]\w*)\b").match(c, i)):
            binary = True
        i += 1
    if re.search(r"\?(?![.:])", c[a:b]) and not p.kotlin:   # a ? b : c は分けない
        ands = ors = []
        binary = True
    cuts = ors if ors else ands
    if cuts and val == (not ors):
        out, s = [], a
        for x in cuts + [b]:
            out += split_cond(p, s, x, val)
            s = x + 2
        return out
    if not cuts and c[a] == "!" and not binary and c[a + 1:a + 2] != "!":
        return split_cond(p, a + 1, b, not val)
    return [(a, b, val)]


def expand(p, lit):
    """条件 1 つを、表示する項目の並びにする。項目: {k, s: 文, v: 真偽, l: 行, x: 式, r: [(範囲)], at: 評価した位置}"""
    k = lit[0]
    if k == "c":
        at = lit[4] if len(lit) > 4 else None
        return [{"k": "c", "x": short_text(p, a, b), "v": v, "l": p.line(a), "r": [(a, b)], "at": at or b,
                 "s": "%s が %s" % (code(short_text(p, a, b)), "true" if v else "false")}
                for a, b, v in split_cond(p, lit[1], lit[2], lit[3])]
    if k == "n":
        x = short_text(p, lit[1], lit[2])
        return [{"k": "n", "x": x, "v": lit[3], "l": p.line(lit[1]), "r": [(lit[1], lit[2])], "at": lit[2],
                 "s": "%s が %s" % (code(x), "null" if lit[3] else "null でない")}]
    if k == "m":
        n, labels, v = lit[1], lit[2], lit[3]
        x = short_text(p, n["subject"][0], n["subject"][1]) if n["subject"] else ""
        x = re.sub(r"^val\s+(\w+)[^=]*=\s*.*$", r"\1", p.src[n["subject"][0]:n["subject"][1]], flags=re.S) \
            if n["subject"] and x.startswith("val ") else x
        ls = [short_text(p, a, b, 60) for a, b in labels]
        names = " / ".join(code(s) for s in ls[:8]) + (" ほか %d 個" % (len(ls) - 8) if len(ls) > 8 else "")
        many = len(ls) > 1
        return [{"k": "m", "x": x, "labels": ls, "v": v, "l": p.line(n["a"]), "r": [n["subject"]] if n["subject"] else [],
                 "at": n["subject"][1] if n["subject"] else n["a"],
                 "s": "%s が %s %s" % (code(x), names, ("の" + ("どれか" if v else "どれ") if many else "") +
                                      ("に一致" if v else ("にも一致しない" if many else "に一致しない")))}]
    s = lit[1] if lit[4] else lit[2]
    return [{"k": "o", "s": s, "v": lit[4], "l": p.line(max(0, min(lit[3], p.n) - 1)) if lit[3] else 0, "r": [],
             "at": lit[3]}]


def items_of(p, conds):
    """walk の条件の並び → 表示する項目の並び。"""
    out = []
    for cd in conds:
        if cd[0] == "dead":
            out.append({"k": "dead", "v": False, "l": p.line(cd[1]["a"]), "r": [], "at": cd[1]["b"],
                        "s": "到達しない（%d 行目から始まる文で必ず抜ける）" % p.line(cd[1]["a"])})
        elif cd[0] == "neg":
            lits, j = cd[1], cd[2]
            via = None
            if isinstance(j, dict):
                via = {"l": p.line(j["a"]), "kw": j.get("implicit") if j.get("implicit") not in (None, "=") else j["kw"]}
            elif j == "loop-end":
                via = {"l": p.line(cd[3]["a"]), "kw": "ループの終わり"}
            if len(lits) == 1:
                its = expand(p, flip(lits[0]))
            else:
                sub = [x for lit in lits for x in expand(p, lit)]
                its = [{"k": "not", "v": False, "l": sub[0]["l"], "items": sub, "at": max(x["at"] for x in sub),
                        "r": [r for x in sub for r in x["r"]],
                        "s": "次がすべて成り立つことはない: " + " かつ ".join(x["s"] for x in sub)}]
            for it in its:
                it["via"] = via
            out += its
        else:
            out += expand(p, cd)
    seen, uniq = set(), []
    for it in out:
        if it["s"] not in seen or it["k"] == "o":
            seen.add(it["s"])
            uniq.append(it)
    return uniq
