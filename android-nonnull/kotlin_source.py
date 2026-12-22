"""
kotlin_source: android-nonnull が使う、Kotlin のソースの軽量な構文解析（標準ライブラリのみ）。

- トークンに分け、クラス・関数・宣言・代入・呼び出し・return と、名前の見える範囲（スコープ）を集める
- 型は解決しない（解決と判定は nonnull.py）
- 文字列は « » の 1 組のトークンにし、テンプレート ${ ... } の中の式だけを ( ) で囲んで残す
"""
import bisect
import os
import re
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), os.pardir, "android-common"))
import android_variants as av  # noqa: E402

TOKEN_RE = re.compile(
    r"`[^`\n]+`|[^\W\d]\w*|0[xXbB][0-9A-Fa-f_]+[uUlL]*|\d[\d_]*(?:\.\d[\d_]*)?(?:[eE][+-]?\d+)?[fFdDuUlL]*"
    r"|!!|\?\.|\?:|::|\.\.<|\.\.|->|\+\+|--|===|!==|==|!=|<=|>=|\+=|-=|\*=|/=|%=|&&|\|\||\n|[^\s]")

MODIFIERS = {"private", "protected", "internal", "public", "override", "open", "abstract", "lateinit",
             "const", "final", "external", "expect", "actual", "inline", "sealed", "data", "inner",
             "enum", "annotation", "companion", "vararg", "noinline", "crossinline", "suspend", "operator",
             "infix", "tailrec", "value", "reified"}
KEYWORDS = {"if", "else", "when", "while", "for", "do", "try", "return", "throw", "break", "continue", "in", "is",
            "as", "class", "interface", "object", "fun", "val", "var", "typealias", "null", "true", "false",
            "this", "super", "package", "import"}
ASSIGN_OPS = {"=", "+=", "-=", "*=", "/=", "%="}
CONTINUE_PREV = {"=", ".", "?.", ",", "+", "-", "*", "/", "%", "&&", "||", "?:", "->", "(", "[", ":",
                 "+=", "-=", "*=", "/=", "%=", "==", "!=", "<", ">", "<=", ">=", "===", "!==", "!", "as",
                 "is", "in", "to", "and", "or", "xor", "shl", "shr", "ushr", "until", "..", "else"}
CONTINUE_NEXT = {".", "?.", "?:", "&&", "||", "as", ")", "]", "->", ":", "else", "catch", "finally"}
OPEN = {"(": ")", "[": "]", "{": "}", "«": "»"}
CLOSE = {")", "]", "}", "»"}
# ラムダの中でも this が変わらないと分かっている関数。これ以外のラムダの中では、
# 修飾のない名前がレシーバーのメンバーかもしれないので、決めつけない
PLAIN_LAMBDA_CALLEES = {
    "let", "also", "takeIf", "takeUnless", "repeat", "lazy", "synchronized", "use", "useLines", "forEachLine",
    "forEach", "forEachIndexed", "onEach", "map", "mapIndexed", "mapNotNull", "flatMap", "filter", "filterNot",
    "any", "all", "none", "count", "find", "first", "firstOrNull", "last", "lastOrNull", "fold", "reduce",
    "sumOf", "sortedBy", "sortBy", "groupBy", "associate", "associateBy", "associateWith", "getOrPut", "getOrElse",
    "launch", "async", "withContext", "runBlocking", "collect", "collectLatest", "observe", "subscribe",
    "post", "postDelayed", "runOnUiThread", "thread", "Thread", "Runnable", "setOnClickListener",
    "setOnLongClickListener", "require", "check", "requireNotNull", "checkNotNull", "ifEmpty", "ifBlank"}
TYPE_TOKENS = {".", ",", "?", "*", "<", ">", "(", ")", "->", "\n", "@"}


def ident(t):
    return bool(t) and (t[0].isalpha() or t[0] in "_`")


def bare(name):
    return name[1:-1] if name.startswith("`") else name


def tokenize(src, kotlin=True, base=0, out=None):
    """[(トークン, 位置)]。コメントは捨てる。文字列は « と » にし、${ ... } の中の式を ( ) で囲んで残す。"""
    out = [] if out is None else out
    i, n = 0, len(src)
    match = TOKEN_RE.search
    while i < n:
        m = match(src, i)
        if not m:
            break
        t, i = m.group(0), m.start()
        if t == "/" and src[i + 1:i + 2] in ("/", "*"):
            i = av.skip_comment(src, i, kotlin)
            continue
        if t == '"':
            end = av.literal_end(src, i, kotlin)
            out.append(("«", base + i))
            if kotlin:
                raw = src.startswith('"""', i)
                j = i + (3 if raw else 1)
                while j < end:
                    if src[j] == "\\" and not raw:
                        j += 2
                    elif src.startswith("${", j):
                        e = av.template_end(src, j + 2, kotlin)
                        out.append(("(", base + j + 1))
                        tokenize(src[j + 2:e - 1], kotlin, base + j + 2, out)
                        out.append((")", base + e - 1))
                        j = e
                    else:
                        j += 1
            out.append(("»", base + end - 1))
            i = end
            continue
        if t == "'":
            end = av.literal_end(src, i, kotlin)
            out.append(("'", base + i))
            i = end
            continue
        out.append((t, base + i))
        i = m.end()
    return out


def match_brackets(toks):
    """開く括弧 ↔ 閉じる括弧のトークンの添字。対応が合わない括弧は捨てる。"""
    match, stack, bad = {}, [], 0
    for i, (t, _p) in enumerate(toks):
        if t in OPEN:
            stack.append(i)
        elif t in CLOSE:
            k = len(stack) - 1
            while k >= 0 and OPEN[toks[stack[k]][0]] != t:
                k -= 1
            if k < 0:
                bad += 1
                continue
            bad += len(stack) - 1 - k
            match[stack[k]] = i
            match[i] = stack[k]
            del stack[k:]
    return match, bad + len(stack)


class Ty:
    """型。name は型引数を除いた名前（関数型は "()"、型の分からないものは None を使う）。"""
    __slots__ = ("name", "nullable", "args", "file", "scope", "lo", "hi")

    def __init__(self, name, nullable=False, args=(), file=None, scope=None, lo=0, hi=0):
        self.name, self.nullable, self.args = name, nullable, list(args)
        self.file, self.scope, self.lo, self.hi = file, scope, lo, hi


class Scope:
    __slots__ = ("parent", "kind", "start", "end", "names", "funs", "cls", "fun", "receiver", "tparams")

    def __init__(self, parent, kind, start, end):
        self.parent, self.kind, self.start, self.end = parent, kind, start, end
        self.names = {}         # 名前 → [Decl]（ローカル変数・引数）
        self.funs = {}          # 名前 → [Fun]（ローカル関数）
        self.cls = None         # kind == "class" のとき
        self.fun = None         # kind == "fun" のとき
        self.receiver = False   # 中の this が外側と違うかもしれない（apply などのラムダ・拡張関数）
        self.tparams = set()


class Decl:
    __slots__ = ("name", "kind", "idx", "mods", "anns", "ty", "init", "owner", "fun", "file", "scope", "is_var",
                 "prop", "delegate", "extension", "getter", "setter", "valid", "index", "assigns")

    def __init__(self, name, kind, idx, file, scope):
        self.name, self.kind, self.idx, self.file, self.scope = name, kind, idx, file, scope
        self.mods, self.anns = set(), []
        self.ty = None          # 書いてある型
        self.init = None        # 初期値・既定値の範囲 (lo, hi)
        self.owner = None       # ClassInfo
        self.fun = None         # 引数なら Fun
        self.is_var = False
        self.prop = True        # コンストラクタの引数のうち val / var のないものは False
        self.delegate = self.extension = self.setter = False
        self.getter = None      # 独自の get の Fun
        self.valid = (0, 0)
        self.index = 0          # 引数の順番
        self.assigns = []


class Fun:
    __slots__ = ("name", "idx", "mods", "anns", "recv", "params", "ret", "body", "expr", "returns", "owner",
                 "scope", "file", "end", "local")

    def __init__(self, name, idx, file):
        self.name, self.idx, self.file = name, idx, file
        self.mods, self.anns = set(), []
        self.recv = None        # 拡張関数のレシーバーの型の名前
        self.params = []
        self.ret = None
        self.body = None        # 本体の範囲 (lo, hi)
        self.expr = False       # 本体が式
        self.returns = []       # return の値の範囲。値がなければ None
        self.owner = None
        self.scope = None
        self.end = idx
        self.local = False


class ClassInfo:
    __slots__ = ("name", "kind", "idx", "mods", "anns", "supers", "ctor", "has_ctor", "secondary", "props", "funs",
                 "nested", "companion", "entries", "outer", "file", "scope", "fq", "end")

    def __init__(self, name, kind, idx, file):
        self.name, self.kind, self.idx, self.file = name, kind, idx, file
        self.mods, self.anns = set(), []
        self.supers = []        # [Ty]
        self.ctor = []          # プライマリコンストラクタの引数 [Decl]
        self.secondary = []     # [[Decl]]
        self.props, self.funs, self.nested = {}, {}, {}
        self.companion = None
        self.entries = set()
        self.outer = None
        self.scope = None
        self.fq = name
        self.end = idx


class Call:
    __slots__ = ("name", "idx", "args", "lam", "scope", "file", "how", "cls")

    def __init__(self, name, idx, args, lam, scope, file, how="call", cls=None):
        self.name, self.idx, self.args, self.lam, self.scope, self.file = name, idx, args, lam, scope, file
        self.how = how          # call / super（継承・super(...)）/ this（this(...)）/ entry（列挙子）
        self.cls = cls


class Assign:
    __slots__ = ("name", "idx", "op", "value", "scope", "file")

    def __init__(self, name, idx, op, value, scope, file):
        self.name, self.idx, self.op, self.value, self.scope, self.file = name, idx, op, value, scope, file


class KtFile:
    """1 つの Kotlin ファイルの解析結果。"""

    def __init__(self, rel, src, mask=0):
        self.rel, self.mask = rel, mask
        self.is_test = False
        self.toks = tokenize(src)
        self.T = [t for t, _p in self.toks]
        self.P = [p for _t, p in self.toks]
        self.match, self.unbalanced = match_brackets(self.toks)
        self.line_starts = [0] + [m.end() for m in re.finditer("\n", src)]
        self.package = ""
        self.imports, self.stars = {}, []
        self.scopes, self.classes, self.funs, self.decls = [], [], [], []
        self.calls, self.assigns, self.aliases = [], [], set()
        self.refs = []          # ::name の名前
        self.top_props, self.top_funs = {}, {}
        self.object_at, self.fun_at = {}, {}
        n = len(self.T)
        root = self._scope(None, "file", 0, n)
        self.scope_at = [root] * n
        self._region(0, n, root, False)
        for s in self.scopes[1:]:       # 外側から順に作られるので、内側で上書きする
            self.scope_at[s.start:s.end] = [s] * (min(s.end, n) - s.start)

    # -- 補助 ------------------------------------------------------------------
    def tok(self, i):
        return self.T[i] if 0 <= i < len(self.T) else ""

    def line_col(self, pos):
        li = bisect.bisect_right(self.line_starts, pos) - 1
        return li + 1, pos - self.line_starts[li]

    def prev(self, i):
        i -= 1
        while i >= 0 and self.T[i] == "\n":
            i -= 1
        return i

    def skip_nl(self, i):
        while i < len(self.T) and self.T[i] == "\n":
            i += 1
        return i

    def close(self, i, hi=None):
        """開く括弧 i の対応する閉じ括弧（なければ範囲の終わり）。"""
        return self.match.get(i, (len(self.T) if hi is None else hi) - 1)

    def adjacent(self, i, j):
        return 0 <= i and j < len(self.T) and self.P[i] + len(self.T[i]) == self.P[j]

    def _scope(self, parent, kind, start, end):
        s = Scope(parent, kind, start, end)
        self.scopes.append(s)
        return s

    def angle(self, i):
        """型引数の < から、対応する > の次の添字。型引数に見えなければ None。"""
        depth, j, n = 0, i, len(self.T)
        while j < n and j < i + 200:
            t = self.T[j]
            if t == "<":
                depth += 1
            elif t == ">":
                depth -= 1
                if depth == 0:
                    return j + 1
            elif not (t in TYPE_TOKENS or ident(t) or t == ":"):
                return None
            j += 1
        return None

    def generic_call(self, i):
        """名前の次の < が呼び出しの型引数なら、その次の添字。違えば None。"""
        if self.tok(i) != "<":
            return None
        j = self.angle(i)
        return j if j is not None and self.tok(j) in ("(", "{", "::", ".", "?.") else None

    def stmt_end(self, i, hi):
        """i から始まる文・式の終わり（文の区切りの添字）。"""
        T, k, ifs = self.T, i, 0
        while k < hi:
            t = T[k]
            if t in OPEN:
                k = self.close(k, hi) + 1
                continue
            if t in CLOSE or t in (";", ","):
                return k
            if t == "if":
                ifs += 1
            elif t == "else":
                if self.tok(self.skip_nl(k + 1)) == "->" or ifs == 0:
                    return k
                ifs -= 1
            elif t == "\n":
                p, q = self.prev(k), self.skip_nl(k)
                pt, qt = self.tok(p), self.tok(q)
                cont = k > i and (pt in CONTINUE_PREV or qt in CONTINUE_NEXT)
                if qt == "else" and (ifs == 0 or self.tok(self.skip_nl(q + 1)) == "->"):
                    cont = False
                if qt == "->":
                    cont = pt in CONTINUE_PREV
                if pt == ")" and self.tok(self.prev(self.match.get(p, 0))) in ("if", "while", "for"):
                    cont = True
                if k == i:
                    k = q
                    continue
                if not cont or q >= hi:
                    return k
                k = q
                continue
            k += 1
        return hi

    def comma(self, i, hi):
        """i から始まる式の終わり（括弧の外の , か hi）。型引数の中の , は飛ばす。"""
        k = i
        while k < hi:
            t = self.T[k]
            if t in OPEN:
                k = self.close(k, hi) + 1
                continue
            if t == ",":
                return k
            if t == "<" and ident(self.tok(k - 1)):
                j = self.generic_call(k)
                if j is not None:
                    k = j
                    continue
            k += 1
        return hi

    def args(self, lo, hi):
        """呼び出しの引数 [(名前 or None, lo, hi)]。* を付けて渡していれば None。"""
        out, k = [], self.skip_nl(lo)
        while k < hi:
            e = self.comma(k, hi)
            a = self.skip_nl(k)
            if a < e:
                if self.T[a] == "*":
                    return None
                eq = self.skip_nl(a + 1)
                if ident(self.T[a]) and self.tok(eq) == "=" and eq < e:
                    out.append((bare(self.T[a]), eq + 1, e))
                else:
                    out.append((None, a, e))
            k = e + 1
        return out

    # -- 型 --------------------------------------------------------------------
    def parse_type(self, i, scope):
        """i から始まる型。(Ty, 次の添字)。型に見えなければ (None, i)。"""
        T = self.tok
        lo = i = self.skip_nl(i)
        while T(i) in ("@", "suspend"):
            if T(i) == "@":
                i += 2
                while T(i) == "." and ident(T(i + 1)):
                    i += 2
                if T(i) == "(" and self.adjacent(i - 1, i):
                    i = self.close(i) + 1
            else:
                i += 1
        args, name = [], None
        if T(i) == "(":
            inner, i = i, self.close(i) + 1
            j = self.skip_nl(i)
            if T(j) == "->":
                _r, i = self.parse_type(j + 1, scope)
                return Ty("()", False, (), self, scope, lo, i), i
            t, _e = self.parse_type(inner + 1, scope)
            if t is None:
                return None, lo
            name, args = t.name, t.args
            nullable = t.nullable
        else:
            nullable = False
            parts = []
            while ident(T(i)):
                parts.append(bare(T(i)))
                i += 1
                if T(i) == "<":
                    e = self.angle(i)
                    if e is None:
                        return None, lo
                    args = self._type_args(i + 1, e - 1, scope)
                    i = e
                if T(i) == "." and ident(T(i + 1)):
                    i += 1
                    continue
                break
            if not parts:
                return None, lo
            name = ".".join(parts)
            if T(i) in (".", "?.") and T(i + 1) == "(":       # レシーバー付きの関数型
                j = self.skip_nl(self.close(i + 1) + 1)
                if T(j) == "->":
                    _r, i = self.parse_type(j + 1, scope)
                    return Ty("()", False, (), self, scope, lo, i), i
        while T(i) == "?":
            nullable = True
            i += 1
        return Ty(name, nullable, args, self, scope, lo, i), i

    def _type_args(self, lo, hi, scope):
        out, i = [], lo
        while i < hi:
            i = self.skip_nl(i)
            if self.tok(i) in ("in", "out"):
                i += 1
            if self.tok(i) == "*":
                out.append(Ty("*", True))
                i += 1
            else:
                t, e = self.parse_type(i, scope)
                if t is None:
                    return []
                out.append(t)
                i = e
            i = self.skip_nl(i)
            if self.tok(i) != ",":
                break
            i += 1
        return out

    def _type_params(self, i, scope):
        """i の < … > の型パラメーターの名前を scope に入れ、次の添字を返す。"""
        e = self.angle(i)
        if e is None:
            return i + 1
        depth, want = 0, True
        for k in range(i, e):
            t = self.T[k]
            if t == "<":
                depth += 1
            elif t == ">":
                depth -= 1
            elif t == "," and depth == 1:
                want = True
            elif want and depth == 1 and ident(t) and t not in ("in", "out", "reified"):
                scope.tparams.add(bare(t))
                want = False
        return e

    # -- 本体 ------------------------------------------------------------------
    def _region(self, lo, hi, scope, paren):
        """lo から hi までのトークンをたどる。paren は丸括弧・角括弧の中（代入の文がない）。"""
        T, tok = self.T, self.tok
        i = lo
        mods, anns = set(), []

        def reset():
            nonlocal mods, anns
            mods, anns = set(), []

        while i < hi:
            t = T[i]
            if t == "\n":
                i += 1
                continue
            if t == "@":
                i = self._annotation(i, anns)
                continue
            if t in "([«":
                e = self.close(i, hi)
                self._region(i + 1, e, scope, True)
                i = e + 1
                reset()
                continue
            if t == "{":
                i = self._brace(i, hi, scope)
                reset()
                continue
            if t == "::":
                if ident(tok(i + 1)) and tok(i + 1) != "class":
                    self.refs.append(bare(tok(i + 1)))
                i += 2
                reset()
                continue
            if not ident(t):
                i += 1
                reset()
                continue
            nt = tok(i + 1)
            pt = tok(self.prev(i))
            member = pt in (".", "?.")
            if nt == "@" and self.adjacent(i, i + 1) and t not in ("return", "this", "super", "break", "continue"):
                i += 2      # ラベル
                continue
            if not member and t in MODIFIERS and (ident(nt) and nt not in ("in", "is", "as") or nt == "@" or
                                                  nt == "\n" and t in ("private", "internal", "public", "protected",
                                                                       "override", "suspend", "inline")):
                mods.add(t)
                i += 1
                continue
            if not member:
                if t in ("package", "import") and scope.kind == "file":
                    i = self._package_import(i)
                    reset()
                    continue
                if t == "typealias" and ident(nt):
                    self.aliases.add(bare(nt))
                    i = self.stmt_end(i, hi)
                    reset()
                    continue
                if t == "fun" and nt == "interface":
                    i += 1
                    continue
                if t == "fun":
                    i = self._fun(i, hi, scope, mods, anns)
                    reset()
                    continue
                if t in ("class", "interface") and ident(nt) or t == "object":
                    i = self._class(i, hi, scope, mods, anns)
                    reset()
                    continue
                if t in ("val", "var"):
                    i = self._var(i, hi, scope, mods, anns, paren)
                    reset()
                    continue
                if scope.kind == "class" and t == "init" and tok(self.skip_nl(i + 1)) == "{":
                    b = self.skip_nl(i + 1)
                    e = self.close(b, hi)
                    s = self._scope(scope, "init", b, e + 1)
                    self._region(b + 1, e, s, False)
                    i = e + 1
                    reset()
                    continue
                if scope.kind == "class" and t == "constructor" and nt == "(":
                    i = self._secondary(i, hi, scope)
                    reset()
                    continue
                if t == "for" and nt == "(":
                    i = self._for(i, hi, scope)
                    continue
                if t == "catch" and nt == "(":
                    e = self.close(i + 1, hi)
                    b = self.skip_nl(e + 1)
                    if ident(tok(i + 2)) and tok(i + 3) == ":":
                        d = self._local(bare(tok(i + 2)), i + 2, scope, (e, self.close(b, hi)))
                        d.ty = self.parse_type(i + 4, scope)[0]
                    i = e + 1
                    continue
                if t == "return":
                    i = self._return(i, hi, scope)
                    continue
            reset()
            if t in KEYWORDS:
                i += 3 if nt == "@" and self.adjacent(i, i + 1) else 1
                continue
            j = self.generic_call(i + 1) or i + 1
            if tok(j) in ("(", "{"):
                self._call(i, j, hi, scope)
            nx = self.skip_nl(i + 1)
            if not paren and tok(nx) in ASSIGN_OPS and nx < hi:
                e = self.stmt_end(nx + 1, hi)
                self.assigns.append(Assign(bare(t), i, tok(nx), (nx + 1, e), scope, self))
            i = j

    def _annotation(self, i, anns):
        tok = self.tok
        i += 1
        if tok(i) == "[":
            for k in range(i + 1, self.close(i)):
                if ident(self.T[k]):
                    anns.append(bare(self.T[k]))
            return self.close(i) + 1
        if tok(i + 1) == ":" and ident(tok(i)):
            i += 2
        name = None
        while ident(tok(i)):
            name = bare(tok(i))
            i += 1
            if tok(i) == "." and ident(tok(i + 1)):
                i += 1
                continue
            break
        if name:
            anns.append(name)
        if tok(i) == "<":
            i = self.angle(i) or i
        if tok(i) == "(" and self.adjacent(i - 1, i):
            i = self.close(i) + 1
        return i

    def _package_import(self, i):
        kw, parts, star, alias = self.T[i], [], False, None
        i += 1
        while i < len(self.T) and self.T[i] not in ("\n", ";"):
            t = self.T[i]
            if t == "*":
                star = True
            elif t == "as":
                alias = bare(self.tok(i + 1))
                i += 1
            elif ident(t):
                parts.append(bare(t))
            i += 1
        if kw == "package":
            self.package = ".".join(parts)
        elif star:
            self.stars.append(".".join(parts))
        elif parts:
            self.imports[alias or parts[-1]] = ".".join(parts)
        return i

    def _brace(self, i, hi, scope):
        """{ から始まるブロックかラムダ。"""
        tok = self.tok
        e = self.close(i, hi)
        p = self.prev(i)
        pt = tok(p)
        kind, callee = "lambda", None
        if pt == ")":
            o = self.match.get(p, 0) - 1
            if tok(o) == ">":
                while o > 0 and self.angle(o) != self.match.get(p, 0):
                    o -= 1
                o -= 1
            owner = tok(o)
            if owner in ("if", "while", "for", "catch"):
                kind = "block"
            elif owner == "when":
                kind = "when"
            else:
                callee = bare(owner) if ident(owner) else None
        elif pt in ("else", "do", "try", "finally") or pt == "->" and scope.kind == "when":
            kind = "block"
        elif pt == "when":
            kind = "when"
        elif ident(pt) and pt not in KEYWORDS:
            callee = bare(pt)
        s = self._scope(scope, kind, i, e + 1)
        b = i + 1
        if kind == "lambda":
            s.receiver = callee not in PLAIN_LAMBDA_CALLEES
            b = self._lambda_params(b, e, s)
        self._region(b, e, s, False)
        return e + 1

    def _lambda_params(self, lo, hi, scope):
        """ラムダの引数を scope に入れ、-> の次の添字を返す（引数がなければ it を入れる）。"""
        tok, found, i = self.tok, [], lo
        while True:
            i = self.skip_nl(i)
            if tok(i) == "(":
                for k in range(i + 1, self.close(i)):
                    if ident(self.T[k]) and tok(self.prev(k)) in ("(", ","):
                        found.append((k, None))
                i = self.close(i) + 1
            elif ident(tok(i)) and tok(i) not in KEYWORDS:
                k, ty = i, None
                i += 1
                if tok(i) == ":":
                    ty, i = self.parse_type(i + 1, scope)
                found.append((k, ty))
            elif tok(i) != "->":
                break
            i = self.skip_nl(i)
            if tok(i) == ",":
                i += 1
                continue
            if tok(i) == "->" and i < hi:
                for k, ty in found:
                    self._local(bare(self.T[k]), k, scope, (lo, hi)).ty = ty
                return i + 1
            break
        self._local("it", lo, scope, (lo, hi))
        return lo

    def _local(self, name, idx, scope, valid):
        d = Decl(name, "opaque", idx, self, scope)
        d.valid = valid
        scope.names.setdefault(name, []).append(d)
        return d

    def _for(self, i, hi, scope):
        tok = self.tok
        e = self.close(i + 1, hi)
        b = self.skip_nl(e + 1)
        end = self.close(b, hi) if tok(b) == "{" else self.stmt_end(b, hi)
        k = i + 2
        while k < e and tok(k) != "in":
            if ident(tok(k)) and tok(self.prev(k)) in ("(", ","):
                d = self._local(bare(tok(k)), k, scope, (e, end))
                if tok(k + 1) == ":":
                    d.ty, k = self.parse_type(k + 2, scope)
                    continue
            k += 1
        self._region(k + 1, e, scope, True)
        return e + 1

    def _return(self, i, hi, scope):
        tok = self.tok
        j, label = i + 1, None
        if tok(j) == "@" and self.adjacent(i, j):
            label = bare(tok(j + 1))
            j += 2
        s = scope
        while s is not None and s.kind != "fun":
            s = s.parent
        fun = s.fun if s is not None else None
        if fun is not None and (label is None or label == fun.name):
            e = self.stmt_end(j, hi) if tok(j) not in ("\n", "") else j
            fun.returns.append((j, e) if e > j else None)
        return j

    def _call(self, i, j, hi, scope):
        """名前のトークン i の呼び出し。j は ( か {。"""
        args, lam = None, None
        if self.T[j] == "(":
            e = self.close(j, hi)
            args = (j + 1, e)
            if self.tok(e + 1) == "{":
                lam = e + 1
        else:
            lam = j
        self.calls.append(Call(bare(self.T[i]), i, args, lam, scope, self))

    # -- 宣言 ------------------------------------------------------------------
    def _params(self, lo, hi, scope, kind):
        """( ) の中の引数。型・既定値も読む。"""
        tok, out, i = self.tok, [], lo
        while i < hi:
            i = self.skip_nl(i)
            mods, anns = set(), []
            while i < hi:
                if tok(i) == "@":
                    i = self.skip_nl(self._annotation(i, anns))
                elif tok(i) in ("val", "var") or tok(i) in MODIFIERS and ident(tok(self.skip_nl(i + 1))):
                    mods.add(tok(i))
                    i = self.skip_nl(i + 1)
                else:
                    break
            if i >= hi or not ident(tok(i)):
                i = self.comma(i, hi) + 1
                continue
            d = Decl(bare(tok(i)), kind, i, self, scope)
            d.prop = bool(mods & {"val", "var"})
            d.is_var = "var" in mods
            d.mods, d.anns, d.index = mods - {"val", "var"}, anns, len(out)
            i = self.skip_nl(i + 1)
            if tok(i) == ":":
                d.ty, i = self.parse_type(i + 1, scope)
                i = self.skip_nl(i)
            e = self.comma(i, hi)
            if tok(i) == "=" and i < hi:
                d.init = (i + 1, e)
                self._region(i + 1, e, scope, True)
            out.append(d)
            i = e + 1
        return out

    def _name(self, i):
        """宣言の名前。(名前のトークン, レシーバーの型の名前 or None, 次の添字)。"""
        tok, names, ext = self.tok, [], False
        while True:
            if ident(tok(i)):
                names.append(i)
                i += 1
            elif tok(i) == "<":
                i = self.angle(i) or i + 1
            elif tok(i) == "?" and tok(i + 1) == ".":
                i += 1
            elif tok(i) in (".", "?.") and names:
                ext = True
                i += 1
                continue
            else:
                break
            if names and tok(i) not in (".", "?.", "<", "?"):
                break
        if not names:
            return None, None, i
        return names[-1], (bare(tok(names[-2])) if ext and len(names) > 1 else None), i

    def _fun(self, i, hi, scope, mods, anns):
        tok = self.tok
        s = self._scope(scope, "fun", i, i + 1)
        j = self.skip_nl(i + 1)
        if tok(j) == "<":
            j = self.skip_nl(self._type_params(j, s))
        name_i, recv, j = self._name(j)
        f = Fun(bare(tok(name_i)) if name_i is not None else None, name_i if name_i is not None else i, self)
        f.mods, f.anns, f.recv, f.scope = mods, anns, recv, s
        s.fun = f
        s.receiver = recv is not None
        j = self.skip_nl(j)
        if tok(j) != "(":
            s.end = max(j, i + 1)
            return s.end
        e = self.close(j, hi)
        f.params = self._params(j + 1, e, s, "param")
        for d in f.params:
            d.fun = f
        j = self.skip_nl(e + 1)
        end = e + 1
        if tok(j) == ":":
            f.ret, end = self.parse_type(j + 1, s)
            j = self.skip_nl(end)
        if tok(j) == "where":
            while j < hi and tok(j) not in ("{", "="):
                j += 1
        if tok(j) == "{" and j < hi:
            e = self.close(j, hi)
            f.body, end = (j + 1, e), e + 1
        elif tok(j) == "=" and j < hi:
            f.expr = True
            end = self.stmt_end(j + 1, hi)
            f.body = (j + 1, end)
        s.end = end
        for d in f.params:
            d.valid = (i, end)
            s.names.setdefault(d.name, []).append(d)
        if f.name is not None:
            self.funs.append(f)
            if scope.kind == "class":
                f.owner = scope.cls
                scope.cls.funs.setdefault(f.name, []).append(f)
            elif scope.kind == "file":
                self.top_funs.setdefault(f.name, []).append(f)
            else:
                f.local = True
                scope.funs.setdefault(f.name, []).append(f)
        f.end = end
        self.fun_at[i] = f
        if f.body:
            self._region(f.body[0], f.body[1], s, False)
        return end

    def _class(self, i, hi, scope, mods, anns):
        tok = self.tok
        kw = self.T[i]
        j = i + 1
        name = None
        if ident(tok(j)):
            name = bare(tok(j))
            j += 1
        kind = "enum" if "enum" in mods else kw
        companion = "companion" in mods
        c = ClassInfo(name or ("Companion" if companion else None), kind, i, self)
        c.mods, c.anns = mods, anns
        s = self._scope(scope, "class", i, i + 1)
        s.cls, c.scope = c, s
        o = scope
        while o is not None and o.kind != "class":
            o = o.parent
        c.outer = o.cls if o is not None else None
        if tok(j) == "<":
            j = self._type_params(j, s)
        end = j
        k = self.skip_nl(j)
        while tok(k) == "@" or tok(k) in MODIFIERS and tok(self.skip_nl(k + 1)) == "constructor" or \
                tok(k) == "constructor":
            k = self.skip_nl(self._annotation(k, c.anns) if tok(k) == "@" else k + 1)
            if tok(k) == "(":
                j = k
                break
        if tok(j) == "(":
            e = self.close(j, hi)
            c.ctor = self._params(j + 1, e, s, "ctor")
            j = end = e + 1
        k = self.skip_nl(j)
        if tok(k) == ":":
            j = k + 1
            while True:
                ty, j = self.parse_type(j, s)
                if ty is None:
                    break
                c.supers.append(ty)
                end = j
                if tok(j) == "(":
                    e = self.close(j, hi)
                    self.calls.append(Call(ty.name.rsplit(".", 1)[-1], j - 1, (j + 1, e), None, scope, self, "super", c))
                    self._region(j + 1, e, s, True)
                    j = end = e + 1
                if tok(self.skip_nl(j)) == "by":
                    j = self.skip_nl(j) + 1
                    while j < hi and tok(j) not in (",", "{", "\n"):
                        j = self.close(j, hi) + 1 if tok(j) in OPEN else j + 1
                    end = j
                k = self.skip_nl(j)
                if tok(k) != ",":
                    break
                j = k + 1
        for d in c.ctor:
            d.owner = c
            if d.prop:
                c.props.setdefault(d.name, []).append(d)
        if name is None and not companion:
            self.object_at[i] = c
        else:
            self.classes.append(c)
            if c.outer is not None and scope.kind == "class":
                c.outer.nested.setdefault(c.name, []).append(c)
                if companion:
                    c.outer.companion = c
        c.fq = ".".join(x for x in (c.outer.fq if c.outer is not None else self.package, c.name) if x)
        k = self.skip_nl(j)
        if tok(k) == "where":
            while k < hi and tok(k) != "{":
                k += 1
        if tok(k) == "{" and k < hi:
            e = self.close(k, hi)
            s.end = end = e + 1
            b = self._entries(k + 1, e, c, s) if kind == "enum" else k + 1
            self._region(b, e, s, False)
        s.end = c.end = end
        return end

    def _entries(self, i, hi, c, scope):
        """enum class の列挙子。続くメンバーの始まりの添字を返す。"""
        tok = self.tok
        while i < hi:
            i = self.skip_nl(i)
            if tok(i) == "@":
                i = self._annotation(i, [])
                continue
            if tok(i) == ";":
                return i + 1
            if tok(i) == ",":
                i += 1
                continue
            if not ident(tok(i)) or i >= hi:
                return i
            c.entries.add(bare(tok(i)))
            args = (i + 1, i + 1)
            i += 1
            if tok(i) == "(":
                e = self.close(i, hi)
                args = (i + 1, e)
                self._region(i + 1, e, scope, True)
                i = e + 1
            self.calls.append(Call(c.name, i - 1, args, None, scope, self, "entry", c))
            if tok(self.skip_nl(i)) == "{":
                b = self.skip_nl(i)
                e = self.close(b, hi)
                sub = ClassInfo(None, "object", b, self)
                sub.supers, sub.outer = [Ty(c.name, False, (), self, scope)], c
                s = self._scope(scope, "class", b, e + 1)
                s.cls, sub.scope = sub, s
                self._region(b + 1, e, s, False)
                i = e + 1
        return i

    def _secondary(self, i, hi, scope):
        tok = self.tok
        s = self._scope(scope, "fun", i, i + 1)
        f = Fun(None, i, self)
        s.fun, f.scope = f, s
        e = self.close(i + 1, hi)
        f.params = self._params(i + 2, e, s, "param")
        scope.cls.secondary.append(f.params)
        j = end = e + 1
        k = self.skip_nl(j)
        if tok(k) == ":" and tok(self.skip_nl(k + 1)) in ("this", "super"):
            k = self.skip_nl(k + 1)
            if tok(k + 1) == "(":
                e = self.close(k + 1, hi)
                names = [scope.cls.name] if tok(k) == "this" else [t.name.rsplit(".", 1)[-1] for t in scope.cls.supers]
                for name in names:
                    if name:
                        self.calls.append(Call(name, k, (k + 2, e), None, s, self, tok(k), scope.cls))
                self._region(k + 2, e, s, True)
                j = end = e + 1
        elif not scope.cls.ctor and tok(k) != ":":
            for ty in scope.cls.supers:     # super() の呼び出しを省いている
                self.calls.append(Call(ty.name.rsplit(".", 1)[-1], i, (i, i), None, s, self, "super", scope.cls))
        k = self.skip_nl(j)
        if tok(k) == "{" and k < hi:
            e = self.close(k, hi)
            end = e + 1
            f.body = (k + 1, e)
        s.end = end
        for d in f.params:
            d.valid, d.kind = (i, end), "opaque"
            s.names.setdefault(d.name, []).append(d)
        if f.body:
            self._region(f.body[0], f.body[1], s, False)
        return end

    def _var(self, i, hi, scope, mods, anns, paren):
        tok = self.tok
        j = self.skip_nl(i + 1)
        if tok(j) == "<":
            j = self.skip_nl(self.angle(j) or j + 1)
        if tok(j) == "(":       # 分割宣言
            e = self.close(j, hi)
            end = self.stmt_end(e + 1, hi)
            for k in range(j + 1, e):
                if ident(tok(k)) and tok(self.prev(k)) in ("(", ","):
                    self._local(bare(tok(k)), k, scope, (end, scope.end))
            self._region(e + 1, end, scope, True)
            return end
        name_i, recv, j = self._name(j)
        if name_i is None:
            return i + 1
        kind = {"file": "top", "class": "member"}.get(scope.kind, "local")
        d = Decl(bare(tok(name_i)), kind, name_i, self, scope)
        d.mods, d.anns, d.is_var, d.extension = mods, anns, self.T[i] == "var", recv is not None
        if tok(self.skip_nl(j)) == ":":
            d.ty, j = self.parse_type(self.skip_nl(j) + 1, scope)
        k = self.skip_nl(j)
        if tok(k) in ("=", "by") and k < hi:
            d.delegate = tok(k) == "by"
            j = self.stmt_end(k + 1, hi)
            if not d.delegate:
                d.init = (k + 1, j)
            self._region(k + 1, j, scope, True)
        self.decls.append(d)
        if kind == "local":
            end = scope.end
            if paren:           # when (val x = …) { }
                b = self.skip_nl(hi + 1)
                end = self.close(b) if tok(b) == "{" else end
            d.valid = (j, end)
            scope.names.setdefault(d.name, []).append(d)
            return j
        if kind == "member":
            d.owner = scope.cls
            scope.cls.props.setdefault(d.name, []).append(d)
        else:
            self.top_props.setdefault(d.name, []).append(d)
        return self._accessors(d, j, hi, scope)

    def _accessors(self, d, j, hi, scope):
        tok = self.tok
        for _ in range(2):
            k = j
            while tok(k) in ("\n", ";"):
                k += 1
            mods, anns = set(), []
            while tok(k) == "@" or tok(k) in MODIFIERS or tok(k) == "\n":
                if tok(k) == "@":
                    k = self._annotation(k, anns)
                else:
                    mods.add(tok(k))
                    k += 1
            if tok(k) not in ("get", "set") or k >= hi:
                return j
            which = tok(k)
            if tok(k + 1) != "(":
                d.anns += anns
                j = k + 1
                continue
            s = self._scope(scope, "fun", k, k + 1)
            s.receiver = d.extension
            f = Fun(None, k, self)
            f.scope, s.fun = s, f
            e = self.close(k + 1, hi)
            if which == "set":
                d.setter = True
            else:
                d.getter = f
            j = e + 1
            if tok(j) == ":":
                f.ret, j = self.parse_type(j + 1, s)
            b = self.skip_nl(j)
            if tok(b) == "{":
                f.body = (b + 1, self.close(b, hi))
                j = f.body[1] + 1
            elif tok(b) == "=":
                f.expr = True
                j = self.stmt_end(b + 1, hi)
                f.body = (b + 1, j)
            s.end = j
            for name in [bare(tok(x)) for x in range(k + 2, e) if ident(tok(x))][:1] + ["field"]:
                self._local(name, k, s, (k, j))
            if f.body:
                self._region(f.body[0], f.body[1], s, False)
        return j
