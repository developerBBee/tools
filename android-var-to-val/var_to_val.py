#!/usr/bin/env python3
"""
android-var-to-val: Kotlin の `var` のうち、再代入されていないもの（`val` にできるもの）を検出し、
ローカルで開ける単一 HTML（と CSV / JSON）に一覧化する静的解析ツール。

- Python 3.8+ 標準ライブラリのみで動作（追加インストール不要・ネットワーク通信なし）
- 対象: Kotlin（*.kt）の `var` 宣言（ローカル変数・プロパティ・コンストラクタのプロパティ・トップレベル）
- 再代入の探索: Kotlin の代入（=, +=, ++ など）、Java からの setter 呼び出し（setXxx(）、
  レイアウト XML の双方向データバインディング（@={...}）、プロパティ参照（::name）
- 判定の区分
    val      … val にできる（ローカル変数・private のプロパティで、再代入がない）
    public   … 公開・代入なし（private でないプロパティで、プロジェクト内に再代入がない）
    review   … 要確認（アノテーション・open・Realm / Room のモデル・分岐ごとの代入など）
- lateinit・委譲（by）・独自の setter / getter・override・abstract・interface のものは対象外
- 正規表現と括弧の対応による軽量な解析。型の解決はしない（README の「制限事項」を参照）

使い方:
    python3 var_to_val.py <プロジェクトのルート> [-o 出力.html] [--csv 出力.csv]
                          [--json 出力.json] [--compare 前回.json] [--include-tests]
                          [--variant NAME] [--exclude GLOB] ...
"""
import argparse
import bisect
import csv
import datetime
import fnmatch
import json
import os
import re
import sys
import time
from collections import Counter, OrderedDict, defaultdict

TOOL_NAME = "android-var-to-val"
TOOL_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(TOOL_DIR, os.pardir, "android-common"))
try:
    import android_reflection as ar
    import android_variants as av
except ImportError:  # pragma: no cover
    raise SystemExit("android-common/android_variants.py が見つかりません。"
                     "android-var-to-val と android-common を同じディレクトリに置いてください。")
TEMPLATE_PATH = os.path.join(TOOL_DIR, "template.html")
DATA_MARKER = "/*__VAL_DATA__*/null"

STATUSES = ["val", "public", "review"]
STATUS_LABELS = {"val": "val にできる", "public": "公開・代入なし", "review": "要確認"}
KINDS = ["local", "member", "ctor", "top"]
KIND_LABELS = {"local": "ローカル変数", "member": "プロパティ", "ctor": "コンストラクタのプロパティ",
               "top": "トップレベル"}
OUTSIDE_LABEL = "ビルド外"

ALWAYS_SKIP_DIRS = set(av.ALWAYS_SKIP_DIRS) | {"node_modules", ".svn", ".hg", "__pycache__"}
OUTSIDE_SRC_SKIP_DIRS = set(av.OUTSIDE_SRC_SKIP_DIRS) | {"intermediates"}
SET_KINDS = ("main", "test", "androidTest", "testFixtures")

MODIFIERS = {"private", "protected", "internal", "public", "override", "open", "abstract", "lateinit",
             "const", "final", "external", "expect", "actual", "inline", "sealed", "data", "inner",
             "enum", "annotation", "companion", "vararg", "noinline", "crossinline"}
VISIBILITIES = ("private", "protected", "internal", "public")
# 付いていても val にするのを妨げないアノテーション
HARMLESS_ANNOTATIONS = {"Suppress", "SuppressLint", "Deprecated", "VisibleForTesting"}
ASSIGN_OPS = {"=", "+=", "-=", "*=", "/=", "%="}
CONTINUE_PREV = {"=", ".", "?.", ",", "+", "-", "*", "/", "%", "&&", "||", "?:", "->", "(", "[", ":",
                 "+=", "-=", "*=", "/=", "%=", "==", "!=", "<", ">", "<=", ">=", "===", "!==", "!", "as",
                 "is", "in", "to", "and", "or", "xor", "shl", "shr", "ushr", "until", ".."}
CONTINUE_NEXT = {".", "?.", "?:", "&&", "||", "as", ")", "]", "->", ":"}
CTRL_OWNERS = {"if", "when", "catch"}
LOOP_OWNERS = {"for", "while"}
# ラムダの中でも this が変わらない（レシーバーがないか、対象のプロパティを持たない）と分かっている関数。
# これ以外のラムダは apply / with / DSL のようにレシーバーが変わるかもしれないので、代入先を決めつけない
PLAIN_LAMBDA_CALLEES = {
    "let", "also", "takeIf", "takeUnless", "repeat", "lazy", "synchronized", "use", "useLines", "forEachLine",
    "forEach", "forEachIndexed", "onEach", "map", "mapIndexed", "mapNotNull", "flatMap", "filter", "filterNot",
    "any", "all", "none", "count", "find", "first", "firstOrNull", "last", "lastOrNull", "fold", "reduce",
    "sumOf", "sortedBy", "sortBy", "groupBy", "associate", "associateBy", "associateWith", "getOrPut", "getOrElse",
    "launch", "async", "withContext", "runBlocking", "collect", "collectLatest", "observe", "subscribe",
    "post", "postDelayed", "runOnUiThread", "thread", "Thread", "Runnable", "setOnClickListener",
    "setOnLongClickListener"}

IGNORE_RE = re.compile(r"var-to-val:ignore(-next-line)?")
TWO_WAY_RE = re.compile(r"@=\{([^}]*)\}")
# カスタムビューの属性への片方向バインディング（自動 setter）。android: と tools: は除く
ONE_WAY_RE = re.compile(r"""\b(?!android:|tools:)\w+:([A-Za-z_]\w*)\s*=\s*["']@\{""")
JAVA_SETTER_RE = re.compile(r"\b(set[A-Z]\w*)\s*\(|::\s*(set[A-Z]\w*)")
IMPORT_ALIAS_RE = re.compile(r"^[ \t]*import[ \t]+[\w.`]*\.(`[^`\n]+`|\w+)[ \t]+as[ \t]+(`[^`\n]+`|\w+)", re.MULTILINE)
XML_COMMENT_RE = re.compile(r"<!--.*?-->", re.DOTALL)
SNIPPET_MAX = 200

TOKEN_RE = re.compile(
    r"`[^`\n]+`|[^\W\d]\w*|0[xXbB][0-9A-Fa-f_]+[uUlL]*|\d[\d_]*(?:\.\d[\d_]*)?(?:[eE][+-]?\d+)?[fFdDuUlL]*"
    r"|\?\.|\?:|::|\.\.<|\.\.|->|\+\+|--|===|!==|==|!=|<=|>=|\+=|-=|\*=|/=|%=|&&|\|\||\n|[^\s]")


# ---------------------------------------------------------------------------
# 前処理: コメントと文字列の中身を空白化する（改行と文字位置は保つ）
# ---------------------------------------------------------------------------
def clean_source(src):
    """// と /* */ を空白にし、文字列・文字のリテラルの中身を空白にする。
    文字列テンプレートの ${ ... } は、中のコードを残して ( ... ) に置き換える（"${n++}" も再代入として拾うため）。"""
    out = list(src)
    n = len(src)
    i = 0
    modes = [["code", 0]]   # ["code", テンプレート内の { の深さ] / ["str", 生文字列か]

    def blank(a, b):
        for k in range(a, min(b, n)):
            if out[k] != "\n":
                out[k] = " "

    while i < n:
        mode = modes[-1]
        c = src[i]
        if mode[0] == "code":
            nx = src[i + 1] if i + 1 < n else ""
            if c == "/" and nx == "/":
                j = src.find("\n", i)
                j = n if j < 0 else j
                blank(i, j)
                i = j
            elif c == "/" and nx == "*":
                depth, j = 1, i + 2
                while j < n and depth:
                    if src.startswith("/*", j):
                        depth += 1
                        j += 2
                    elif src.startswith("*/", j):
                        depth -= 1
                        j += 2
                    else:
                        j += 1
                blank(i, j)
                i = j
            elif c == '"':
                raw = src.startswith('"""', i)
                modes.append(["str", raw])
                i += 3 if raw else 1
            elif c == "'":
                j = i + 1
                while j < n and src[j] != "'" and src[j] != "\n":
                    j += 2 if src[j] == "\\" else 1
                blank(i + 1, j)
                i = min(j + 1, n)
            elif c == "{" and len(modes) > 1:
                mode[1] += 1
                i += 1
            elif c == "}" and len(modes) > 1:
                if mode[1] == 0:
                    out[i] = ")"
                    modes.pop()
                else:
                    mode[1] -= 1
                i += 1
            else:
                i += 1
        else:
            raw = mode[1]
            if raw and src.startswith('"""', i):
                j = i + 3
                while j < n and src[j] == '"':
                    j += 1
                blank(i, j - 3)
                modes.pop()
                i = j
            elif not raw and c == '"':
                modes.pop()
                i += 1
            elif not raw and c == "\\":
                blank(i, i + 2)
                i += 2
            elif not raw and c == "\n":
                modes.pop()   # 閉じ忘れ
                i += 1
            elif c == "$" and i + 1 < n and src[i + 1] == "{":
                out[i] = " "
                out[i + 1] = "("
                modes.append(["code", 0])
                i += 2
            else:
                if c != "\n":
                    out[i] = " "
                i += 1
    return "".join(out)


# ---------------------------------------------------------------------------
# Kotlin の構造（ブロック・宣言・代入）
# ---------------------------------------------------------------------------
class Block:
    __slots__ = ("start", "end", "parent", "kind", "sub", "name", "interface", "model", "depth",
                 "companion", "receiver", "in_loop", "handler")

    def __init__(self, start, parent, kind, sub, name=None):
        self.start, self.end, self.parent = start, None, parent
        self.kind = kind          # "class" / "code"
        self.sub = sub            # class / fun / init / accessor / ctrl / loop / lambda
        self.name = name
        self.interface = False
        self.model = None         # Realm / Room のモデルなら理由の文字列
        self.depth = 0
        self.companion = False    # companion object（private のメンバーに外側のクラスからも代入できる）
        self.receiver = False     # 中の this が外側と違うかもしれない（拡張関数・apply などのラムダ）
        self.in_loop = False      # 中括弧のないループの本体にある（for (...) if (...) { ここ }）
        self.handler = False      # catch / finally


class Pending:
    """class / fun のキーワードを見てから、本体の { が来るまでの状態。"""
    __slots__ = ("kind", "depth", "eq", "name", "pos", "block", "interface", "header_start", "companion",
                 "extension")

    def __init__(self, kind, depth, name, pos, interface=False):
        self.kind, self.depth, self.name, self.pos = kind, depth, name, pos
        self.eq = False
        self.block = None
        self.interface = interface
        self.header_start = pos
        self.companion = False
        self.extension = False    # 拡張関数


class Decl:
    __slots__ = ("names", "pos", "line", "col", "kind", "block", "owner", "pending", "mods", "annotations",
                 "has_init", "delegate", "extension", "accessor", "setter_vis", "setter_span", "scope_end", "decl_end",
                 "file", "skip", "reasons", "status", "container", "vis")

    def __init__(self):
        self.reasons = []
        self.skip = None
        self.status = None
        self.vis = ""
        self.setter_span = None


class Site:
    __slots__ = ("name", "pos", "op", "qual", "block", "file", "branch", "in_loop", "receiver")

    def __init__(self, name, pos, op, qual, block):
        self.name, self.pos, self.op, self.qual, self.block = name, pos, op, qual, block
        self.file = None
        self.branch = False   # 中括弧のない分岐の先頭（a -> x = 1、else x = 2、if (c) x = 1）
        self.in_loop = False  # 中括弧のないループの本体
        self.receiver = False   # 本体が式の拡張関数の中（this が外側と違うかもしれない）


def tokenize(text):
    return [(m.group(0), m.start()) for m in TOKEN_RE.finditer(text)]


def ident(t):
    return t[0].isalpha() or t[0] == "_" or t[0] == "`"


def toks_adjacent(a, b):
    """トークン a の直後に（空白なしで）b が続くか。"""
    return a[1] + len(a[0]) == b[1]


def bare(name):
    return name[1:-1] if name.startswith("`") else name


class KotlinFile:
    """1 つの Kotlin ファイルの解析結果。blocks・decls・sites・refs（::name）。"""

    def __init__(self, text):
        self.text = text
        self.toks = tokenize(text)
        self.blocks = []
        self.decls = []
        self.sites = []
        self.refs = []          # (名前, 位置) プロパティ参照 ::name
        self.match = {}
        self.brace_match = {}   # } のトークンの添字 → { の添字
        self.line_starts = [0] + [m.end() for m in re.finditer("\n", text)]
        self._parse()

    # -- 補助 ------------------------------------------------------------------
    def line_col(self, pos):
        li = bisect.bisect_right(self.line_starts, pos) - 1
        return li + 1, pos - self.line_starts[li]

    def sig_prev(self, i):
        i -= 1
        while i >= 0 and self.toks[i][0] == "\n":
            i -= 1
        return i

    def sig_next(self, i):
        i += 1
        while i < len(self.toks) and self.toks[i][0] == "\n":
            i += 1
        return i

    def tok(self, i):
        return self.toks[i][0] if 0 <= i < len(self.toks) else ""

    # -- 本体 ------------------------------------------------------------------
    def _parse(self):
        toks = self.toks
        n = len(toks)
        # frames: [ブロックの添字 or None(ファイル), 括弧のスタック [(文字, 直前のトークン, トークンの添字)],
        #          { のトークンの添字, } のあとに戻す pending]
        # pending を戻すのは、class A(val cb: () -> Unit = {}) { ... } のように、本体の前に { } があるため
        frames = [[None, [], None, None]]
        pending = None
        open_stack = []
        last_owner = None   # 直前に閉じた ( の前のトークン
        for i, (t, pos) in enumerate(toks):
            frame = frames[-1]
            parens = frame[1]
            if t == "\n":
                continue
            if t in ("(", "["):
                p = self.sig_prev(i)
                parens.append((t, self.tok(p), i))
                open_stack.append(i)
                continue
            if t in (")", "]"):
                if parens:
                    _, owner, oi = parens.pop()
                    self.match[i] = oi
                    self.match[oi] = i
                    last_owner = owner
                continue
            if t == "{":
                p = self.sig_prev(i)
                pt = self.tok(p)
                parent = frame[0]
                receiver = pending is not None and pending.kind == "fun" and pending.extension
                if pt == "init" and not parens:
                    b = Block(pos, parent, "code", "init", "init")
                elif pt == ")" and last_owner == "constructor" and not parens:
                    b = Block(pos, parent, "code", "fun", "constructor")
                elif pending is not None and pending.depth == len(parens) and \
                        (pending.kind == "class" or not pending.eq):
                    if pending.kind == "class":
                        b = Block(pos, parent, "class", "class", pending.name)
                        b.interface = pending.interface
                        b.companion = pending.companion
                        b.model = self._model_reason(pending.header_start, pos)
                        pending.block = len(self.blocks)
                    else:
                        b = Block(pos, parent, "code", "fun", pending.name)
                    pending = None
                elif not parens and self._enum_entry(p, parent):
                    b = Block(pos, parent, "class", "class", self._enum_entry(p, parent))
                elif parens:
                    b = Block(pos, parent, "code", "lambda")
                elif pt in ("else", "try", "finally", "->", "when"):
                    b = Block(pos, parent, "code", "ctrl")
                elif pt == "do":
                    b = Block(pos, parent, "code", "loop")
                elif pt == ")":
                    if last_owner in CTRL_OWNERS:
                        b = Block(pos, parent, "code", "ctrl")
                    elif last_owner in LOOP_OWNERS:
                        b = Block(pos, parent, "code", "loop")
                    elif last_owner in ("get", "set"):
                        b = Block(pos, parent, "code", "accessor", last_owner)
                    elif last_owner == "constructor":
                        b = Block(pos, parent, "code", "fun", "constructor")
                    else:
                        b = Block(pos, parent, "code", "lambda")
                else:
                    b = Block(pos, parent, "code", "lambda")
                if pending is not None and pending.depth == len(parens):
                    pending = None
                b.depth = len(frames)
                if b.sub == "lambda":
                    callee = last_owner if pt == ")" else pt
                    b.receiver = receiver or callee not in PLAIN_LAMBDA_CALLEES
                else:
                    b.receiver = receiver
                if b.sub == "ctrl":
                    b.in_loop = self._in_loop(i)
                    b.handler = pt == "finally" or (pt == ")" and last_owner == "catch")
                self.blocks.append(b)
                frames.append([len(self.blocks) - 1, [], i, pending])
                pending = None
                continue
            if t == "}":
                pending = None
                if len(frames) > 1:
                    bi, _, oi, pending = frames.pop()
                    self.blocks[bi].end = pos
                    self.brace_match[i] = oi
                continue
            if t == ";":
                if pending is not None and pending.depth == len(parens):
                    pending = None
                continue
            p = self.sig_prev(i)
            pt = self.tok(p)
            if t in ("class", "interface", "object") and pt not in ("::", "."):
                name = None
                j = self.sig_next(i)
                if t == "object" and pt == "companion":
                    name = "Companion"
                if j < n and ident(toks[j][0]) and toks[j][0] not in ("class", "interface", "object"):
                    name = bare(toks[j][0])
                if t == "object" and name is None:
                    name = "object"
                pending = Pending("class", len(parens), name, pos, interface=(t == "interface"))
                pending.header_start = self._header_start(i)
                pending.companion = t == "object" and pt == "companion"
                continue
            if t == "fun" and pt not in ("::", "."):
                if pending is not None and pending.kind == "class" and pending.depth == len(parens) and \
                        self.tok(self.sig_next(i)) == "interface":
                    continue   # fun interface
                j = self.sig_next(i)
                if self.tok(j) == "<":
                    j = self._skip_angle(j)
                name, extension = None, False
                # 名前（拡張関数 Foo.bar なら bar）
                k = j
                while k < n:
                    tk = toks[k][0]
                    if ident(tk):
                        name = bare(tk)
                        k += 1
                    elif tk in (".", "?", "?."):
                        extension = True
                        k += 1
                    elif tk == "<":
                        k = self._skip_angle(k)
                    else:
                        break
                pending = Pending("fun", len(parens), name, pos)
                pending.extension = extension
                continue
            if t == "=" and pending is not None and pending.kind == "fun" and pending.depth == len(parens):
                pending.eq = True
            if t in ("val", "var", "typealias", "import", "package") and pending is not None and \
                    pending.depth == len(parens) and pt not in (".", "::"):
                pending = None
            if t == "var" and pt not in (".", "::"):
                self._decl(i, frame, pending)
                continue
            if t == "::":
                j = self.sig_next(i)
                if j < n and ident(toks[j][0]):
                    self.refs.append((bare(toks[j][0]), toks[j][1]))
                continue
            if t in ("++", "--"):
                self._incdec(i, frame, pending is not None and pending.kind == "fun" and pending.extension)
                continue
            if ident(t):
                # 括弧の中（名前付き引数・既定値）は代入ではない
                nt = self.tok(self.sig_next(i))
                if nt in ASSIGN_OPS and not parens:
                    self._assign(i, frame, nt)
        for b in self.blocks:
            if b.end is None:
                b.end = len(self.text)

    def _enum_entry(self, p, parent):
        """クラスの本体の直下で、{ の前のトークン p が列挙子（A { / A(1) {）ならその名前。"""
        if parent is None or self.blocks[parent].kind != "class":
            return None
        if self.tok(p) == ")":
            p = self.sig_prev(self._open_of(p) or 0)
        if p >= 0 and ident(self.tok(p)) and self.tok(self.sig_prev(p)) in ("{", ","):
            return bare(self.tok(p))
        return None

    def _in_loop(self, i):
        """トークン i から始まる文・ブロックが、中括弧のないループの本体の中にあるか。
        for (a in b) if (c) { ここ } のように、if / when / try をさかのぼって調べる。"""
        while i > 0:
            p = self.sig_prev(i)
            pt = self.tok(p)
            if pt == "do":
                return True
            if pt in ("when", "try", "finally"):
                i = p
                if pt == "finally" and self.sig_prev(p) in self.brace_match:
                    i = self.brace_match[self.sig_prev(p)]
            elif pt == ")":
                o = self.sig_prev(self._open_of(p) or 0)
                owner = self.tok(o)
                if owner in LOOP_OWNERS:
                    return True
                if owner not in CTRL_OWNERS:
                    return False
                i = o
                if owner == "catch" and self.sig_prev(o) in self.brace_match:
                    i = self.brace_match[self.sig_prev(o)]
            elif pt == "else":
                q = self.sig_prev(p)
                if q in self.brace_match:
                    i = self.brace_match[q]
                else:
                    while q >= 0 and self.tok(q) not in ("if", "{", "}"):
                        q -= 1
                    if self.tok(q) != "if":
                        return False
                    i = q
            else:
                return False
        return False

    def _header_start(self, i):
        """class キーワードの宣言の始まり。その行と、すぐ上に続くアノテーションの行を含める。"""
        li = bisect.bisect_right(self.line_starts, self.toks[i][1]) - 1
        while li > 0:
            prev = self.text[self.line_starts[li - 1]:self.line_starts[li]].strip()
            if not prev.startswith("@"):
                break
            li -= 1
        return self.line_starts[li]

    def _model_reason(self, start, end):
        head = self.text[start:end]
        if re.search(r"\bRealm(Object|Model)\b|@RealmClass\b", head):
            return "Realm のモデル（Realm は var のプロパティに値を設定する）"
        if re.search(r"@Entity\b", head):
            return "Room の @Entity（コンストラクタにないプロパティは setter で設定する）"
        return None

    def _skip_angle(self, j):
        depth = 0
        n = len(self.toks)
        while j < n:
            t = self.toks[j][0]
            if t == "<":
                depth += 1
            elif t == ">":
                depth -= 1
                if depth == 0:
                    return j + 1
            elif t in ("{", "}", ";", "=", "\n") and depth <= 1 and t != "\n":
                return j
            j += 1
        return j

    # -- 代入 ------------------------------------------------------------------
    def _qual(self, i):
        """トークン i の名前の前の修飾: none / this / other。
        this@Outer.x と super.x は、いちばん内側のクラスのものとは限らないので other にする。"""
        p = self.sig_prev(i)
        pt = self.tok(p)
        if pt not in (".", "?."):
            return "none"
        q = self.sig_prev(p)
        qt = self.tok(q)
        return "this" if qt == "this" else "other"

    def _assign(self, i, frame, op):
        p = self.sig_prev(i)
        pt = self.tok(p)
        if pt == "@" and toks_adjacent(self.toks[p], self.toks[i]):
            return   # アノテーション。label@ x = 1 は代入
        if pt in ("val", "var", ":", "typealias", "fun", "class", "object", "interface", "import", "package"):
            return
        # 宣言の型の一部（val x: Foo.Bar = ...）を代入とみなさない
        if pt in (".", "?."):
            k = p
            while k >= 0 and self.tok(k) in (".", "?.") or (k >= 0 and ident(self.tok(k))):
                k -= 1
            if self.tok(k) == ":" and self._is_decl_type(k):
                return
        site = Site(bare(self.toks[i][0]), self.toks[i][1], op, self._qual(i), frame[0])
        site.branch = pt in ("->", "else") or (pt == ")" and self.tok(self.sig_prev(self._open_of(p) or 0)) == "if")
        site.in_loop = self._in_loop(i)
        self.sites.append(site)

    def _is_decl_type(self, k):
        """: の前が val / var の名前か（型の注釈）。"""
        p = self.sig_prev(k)
        q = self.sig_prev(p)
        return ident(self.tok(p)) and self.tok(q) in ("val", "var")

    def _incdec(self, i, frame, receiver):
        toks = self.toks
        p, j = i - 1, i + 1

        def add(k, qual):
            site = Site(bare(toks[k][0]), toks[k][1], toks[i][0], qual, frame[0])
            site.receiver = receiver
            self.sites.append(site)

        # 後置: x++ / a.x++ / x!!++ / (x)++（同じ行の直前が値）。a[i]++ は添字の代入（set の呼び出し）なので数えない
        if p >= 0 and toks[p][0] != "\n":
            pt = toks[p][0]
            operand = (ident(pt) and pt not in ("return", "in", "is", "as", "else", "throw", "if", "when", "do")) or \
                pt in (")", "]", "!") or pt[0].isdigit()
            # if (c) ++x・a and ++x のように、前と離れて後ろに続いていれば前置
            if operand and j < len(toks) and (ident(toks[j][0]) or toks[j][0] == "(") and \
                    toks_adjacent(toks[i], toks[j]) and not toks_adjacent(toks[p], toks[i]):
                operand = False
            if operand and pt == ")" and self.tok(self.sig_prev(self._open_of(p) or 0)) in CTRL_OWNERS | LOOP_OWNERS:
                operand = False   # if (c)++x
            if operand:
                while self.tok(p) in ("!", ")"):
                    if self.tok(p) == ")":
                        o = self._open_of(p)
                        if o is None or (o > 0 and ident(toks[o - 1][0]) and toks_adjacent(toks[o - 1], toks[o])):
                            return   # 関数の呼び出し
                    p -= 1
                if ident(self.tok(p)):
                    add(p, self._qual(p))
                return
        # 前置: ++x / ++this.x / ++this@A.x / ++a.b.x / ++a[0].x / ++f().x / ++(x)
        while self.tok(j) == "(":
            j += 1
        if not ident(self.tok(j)):
            return
        root, last, names = self.tok(j), j, 1
        labeled = False
        j += 1
        if root in ("this", "super") and self.tok(j) == "@":
            labeled = True
            j += 2
        while j < len(toks):
            t = self.tok(j)
            if t in ("(", "["):
                last = None      # 呼び出し・添字の結果。続けて .x があれば x が対象
                j = self._find_close(j) + 1
            elif t == "!":
                j += 1
            elif self.tok(self.sig_next(j - 1)) in (".", "?."):
                last = self.sig_next(self.sig_next(j - 1))
                names += 1
                if not ident(self.tok(last)):
                    return
                j = last + 1
            else:
                break
        if last is not None:
            add(last, "none" if names == 1 else "this" if root == "this" and names == 2 and not labeled else "other")

    # -- 宣言 ------------------------------------------------------------------
    def _decl(self, i, frame, pending):
        toks = self.toks
        n = len(toks)
        d = Decl()
        d.pos = toks[i][1]
        d.block = frame[0]
        parens = frame[1]
        d.mods, d.annotations = self._modifiers(i)
        block = self.blocks[d.block] if d.block is not None else None
        if parens:
            if pending is not None and pending.kind == "class" and pending.depth == len(parens) - 1 and \
                    parens[-1][0] == "(":
                d.kind = "ctor"
                d.pending = pending
            else:
                return   # 関数の引数などに var は書けない（解析の誤り）。数えない
        elif block is None:
            d.kind = "top"
        elif block.kind == "class":
            d.kind = "member"
        else:
            d.kind = "local"
        if d.kind != "ctor":
            d.pending = None
        j = self.sig_next(i)
        if self.tok(j) == "<":
            j = self._skip_angle(j)
            while j < n and toks[j][0] == "\n":
                j += 1
        d.extension = False
        if self.tok(j) == "(":
            close = self._find_close(j)
            d.names = [bare(toks[k][0]) for k in range(j + 1, close)
                       if ident(toks[k][0]) and self.tok(self.sig_prev(k)) in ("(", ",")]
            j = close + 1
        elif j < n and ident(toks[j][0]):
            name_i = j
            j += 1
            # 拡張プロパティ: var Foo.bar / var Foo<T>.bar
            if self.tok(j) == "<":
                k = self._skip_angle(j)
                if self.tok(k) in (".", "?."):
                    j = k
            while self.tok(j) in (".", "?.") or (self.tok(j) == "?" and self.tok(j + 1) == "."):
                d.extension = True
                j += 2 if self.tok(j) != "?" else 3
                if j - 1 < n and ident(self.tok(j - 1)):
                    name_i = j - 1
                if self.tok(j) == "<":
                    j = self._skip_angle(j)
            d.names = [bare(toks[name_i][0])]
        else:
            return
        d.line, d.col = self.line_col(d.pos)
        # 型
        if self.tok(j) == ":":
            j = self._skip_type(j + 1)
        if self.tok(j) == "\n" and self.tok(self.sig_next(j)) in ("=", "by"):
            j = self.sig_next(j)   # 次の行に = 初期値
        t = self.tok(j)
        d.has_init = t == "="
        d.delegate = t == "by"
        d.accessor, d.setter_vis, extra, d.setter_span = self._accessors(j, d.kind)
        d.annotations += extra
        d.decl_end = toks[j][1] if j < n else len(self.text)
        self.decls.append(d)

    def _find_close(self, j):
        if j in self.match:
            return self.match[j]
        depth = 0
        for k in range(j, len(self.toks)):
            t = self.toks[k][0]
            if t in ("(", "["):
                depth += 1
            elif t in (")", "]"):
                depth -= 1
                if depth == 0:
                    return k
        return len(self.toks) - 1

    def _skip_type(self, j):
        depth = 0
        n = len(self.toks)
        while j < n:
            t = self.toks[j][0]
            if t in ("(", "<", "["):
                depth += 1
            elif t in (")", ">", "]"):
                if depth == 0:
                    return j
                depth -= 1
            elif depth == 0 and t in ("=", "by", "\n", ";", ",", "{", "}", "get", "set"):
                return j
            j += 1
        return j

    def _modifiers(self, i):
        """var の前の修飾子とアノテーション。"""
        mods, anns = set(), []
        k = i - 1
        while k >= 0:
            t = self.toks[k][0]
            if t == "\n":
                # 前の行がアノテーションか、修飾子だけの行なら続ける
                p = self.sig_prev(k)
                pt = self.tok(p)
                if pt == ")" or (ident(pt) and self._annotation_at(p)) or \
                        (pt in MODIFIERS and self.tok(p - 1) in ("\n", "")):
                    k -= 1
                    continue
                break
            if t in MODIFIERS:
                mods.add(t)
                k -= 1
                continue
            if t == ")":
                o = self._open_of(k)
                if o is not None and ident(self.tok(o - 1)):
                    name_k = o - 1
                    if self._annotation_at(name_k):
                        anns.append(bare(self.tok(name_k)))
                        k = self._annotation_start(name_k) - 1
                        continue
                break
            if ident(t) and self._annotation_at(k):
                anns.append(bare(t))
                k = self._annotation_start(k) - 1
                continue
            break
        return mods, anns

    def _open_of(self, k):
        if k in self.match:
            return self.match[k]
        depth = 0
        while k >= 0:
            t = self.toks[k][0]
            if t in (")", "]"):
                depth += 1
            elif t in ("(", "["):
                depth -= 1
                if depth == 0:
                    return k
            k -= 1
        return None

    def _annotation_at(self, k):
        """名前のトークン k がアノテーション（@Foo / @field:Foo / @a.b.Foo）か。"""
        p = k - 1
        while p >= 1 and self.tok(p) == "." and ident(self.tok(p - 1)):
            p -= 2
        if self.tok(p) == "@":
            return True
        if self.tok(p) == ":" and ident(self.tok(p - 1)) and self.tok(p - 2) == "@":
            return True
        return False

    def _annotation_start(self, k):
        p = k - 1
        while p >= 1 and self.tok(p) == "." and ident(self.tok(p - 1)):
            p -= 2
        if self.tok(p) == "@":
            return p
        return p - 2

    def _accessors(self, j, kind):
        """宣言の後に続く get / set。
        (独自のアクセサがあるか, setter の可視性, setter のアノテーション, 本体のない setter の範囲)。
        範囲は (修飾子・アノテーションの先頭の位置, set の直後の位置)。"""
        if kind not in ("member", "top"):
            return False, None, [], None
        toks = self.toks
        n = len(toks)
        k = self._statement_end(j)
        if self.tok(k) == ";":
            k += 1   # var x = 0; private set
        custom, svis, anns, span = False, None, [], None
        for _ in range(2):
            m = self.sig_next(k - 1) if k < n and toks[k][0] == "\n" else k
            if m >= n:
                break
            start = m
            # 修飾子・アノテーションを飛ばす
            vis = None
            local_anns = []
            while m < n:
                t = toks[m][0]
                if t in VISIBILITIES or t in ("override", "open", "final", "inline", "external"):
                    if t in VISIBILITIES:
                        vis = t
                    m += 1
                    continue
                if t == "@":
                    m += 1
                    if self.tok(m + 1) == ":":
                        m += 2
                    if m < n:
                        local_anns.append(bare(toks[m][0]))
                    m += 1
                    if self.tok(m) == "(":
                        m = self._find_close(m) + 1
                    continue
                if t == "\n":
                    m += 1
                    continue
                break
            t = self.tok(m)
            if t not in ("get", "set"):
                break
            nt = self.tok(m + 1)
            if nt in ("(", "="):
                custom = True
            elif t == "set":
                svis = vis
                anns += local_anns
                span = (toks[start][1], toks[m][1] + len(t))
            else:
                anns += local_anns
            # 次の行へ
            k = m + 1
            if nt == "(":
                k = self._find_close(m + 1) + 1
            k = self._statement_end(k)
        return custom, svis, anns, span

    def _statement_end(self, j):
        """j から始まる式の終わり（文の区切りの改行のトークンの添字）。"""
        toks = self.toks
        n = len(toks)
        depth = 0
        k = j
        while k < n:
            t = toks[k][0]
            if t in ("(", "[", "{"):
                depth += 1
            elif t in (")", "]", "}"):
                depth -= 1
                if depth < 0:
                    return k
            elif t == ";" and depth == 0:
                return k
            elif t == "\n" and depth == 0:
                p = self.sig_prev(k)
                q = self.sig_next(k)
                if k == j or (self.tok(p) not in CONTINUE_PREV and self.tok(q) not in CONTINUE_NEXT):
                    return k
            k += 1
        return n

    # -- ブロックの問い合わせ ----------------------------------------------------
    def chain(self, bi):
        while bi is not None:
            yield bi
            bi = self.blocks[bi].parent

    def owner_class(self, bi):
        for b in self.chain(bi):
            if self.blocks[b].kind == "class":
                return b
        return None

    def container(self, bi):
        names = [self.blocks[b].name for b in self.chain(bi)
                 if self.blocks[b].sub in ("class", "fun", "init", "accessor") and self.blocks[b].name]
        return ".".join(reversed(names))


# ---------------------------------------------------------------------------
# プロジェクトの走査
# ---------------------------------------------------------------------------
def file_kind(rel):
    if rel.endswith(".kt"):
        return "kotlin"
    if rel.endswith(".java"):
        return "java"
    if rel.endswith(".xml") and re.search(r"(^|/)res/layout[^/]*/", rel):
        return "layout"
    return None


def find_files(root, excludes, index):
    """[(絶対パス, 相対パス, 種類, [SourceLocation, ...])]。テストのファイルも含める（代入の探索に使う）。"""
    files = []
    for dirpath, dirnames, filenames in os.walk(root):
        rel_dir = os.path.relpath(dirpath, root)
        parts = [] if rel_dir == "." else rel_dir.split(os.sep)
        in_src = "src" in parts
        keep = []
        for d in dirnames:
            if d in ALWAYS_SKIP_DIRS:
                continue
            if not in_src and d in OUTSIDE_SRC_SKIP_DIRS:
                continue
            rel_child = "/".join(parts + [d])
            if any(fnmatch.fnmatch(rel_child, pat) for pat in excludes):
                continue
            keep.append(d)
        dirnames[:] = sorted(keep)
        for f in sorted(filenames):
            rel = "/".join(parts + [f])
            kind = file_kind(rel)
            if not kind:
                continue
            if any(fnmatch.fnmatch(rel, pat) for pat in excludes):
                continue
            files.append((os.path.join(dirpath, f), rel, kind, index.classify_all(rel)))
    return files


def read_text(path):
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            src = f.read()
    except OSError as e:
        print("読み込めませんでした: %s (%s)" % (path, e), file=sys.stderr)
        return ""
    if src.startswith("\ufeff"):
        src = src[1:]
    return src.replace("\r\n", "\n").replace("\r", "\n")


def ctx_of(loc):
    return (loc.module, loc.source_set or "?" + (loc.dir_name or ""))


def plan_masks(modules, ctxs, warnings):
    """(バリアントの並び, コンテキスト → 含まれるバリアントのビットマスク)。
    Gradle を読めないときは、すべての場所を 1 つの仮のバリアントに含める。"""
    plans, notes = av.variant_plans(modules)
    for n in notes:
        warnings.append("バリアントの対応を決められません: " + n)
    variants = [(name, flavors, bt) for name, flavors, bt, _ in plans]
    fallback = plans[0][3] is None
    if fallback and ctxs:
        warnings.append("ビルドバリアントを読み取れなかったため、すべての場所のファイルを対象にしました")
    all_mask = (1 << len(plans)) - 1
    mask = {}
    for ctx in ctxs:
        mrel, name = ctx
        if fallback:
            mask[ctx] = all_mask
            continue
        m = 0
        for v, (_, _, _, sets) in enumerate(plans):
            if not name.startswith("?") and mrel in sets and any(name in sets[mrel][k] for k in SET_KINDS):
                m |= 1 << v
        mask[ctx] = m
    return variants, mask


def module_name(modules, rel, root):
    if rel == "" and not any(os.path.isfile(os.path.join(root, g)) for g in ("build.gradle", "build.gradle.kts")):
        return "(no-gradle)"
    return av.module_label(modules, rel)


def mask_list(m, all_mask, n):
    if m == all_mask:
        return None
    return [i for i in range(n) if m >> i & 1]


def mask_label(m, all_mask, variants):
    if m == all_mask:
        return ""
    if not m:
        return OUTSIDE_LABEL
    return av.describe_variant_set([i for i in range(len(variants)) if m >> i & 1], variants) + " のみ"


def coexist(a, b):
    """2 つのファイルが同じバリアントに入りうるか。どちらかがビルド外（不明）なら、安全側に「入りうる」とする。"""
    return not a or not b or bool(a & b)


def setter_names(name):
    """Kotlin のプロパティに対応する Java の setter 名。isOpen → setOpen。"""
    names = {"set" + name[:1].upper() + name[1:]}
    if re.match(r"is[A-Z]", name):
        names.add("set" + name[2:])
    return names


def parse_ignores(raw):
    """var-to-val:ignore のある行（1 始まり）の集合。"""
    lines = set()
    for idx, line in enumerate(raw.split("\n"), 1):
        if "var-to-val:ignore" not in line:
            continue
        for m in IGNORE_RE.finditer(line):
            lines.add(idx + 1 if m.group(1) else idx)
    return lines


# ---------------------------------------------------------------------------
# 判定
# ---------------------------------------------------------------------------
class Project:
    def __init__(self):
        self.reflection = None     # android_reflection.ReflectionIndex
        self.kfiles = []           # [(相対パス, KotlinFile, マスク)]
        self.sites_by_name = defaultdict(list)    # 名前 → [(ファイルの添字, Site)]
        self.refs_by_name = defaultdict(list)     # 名前 → [ファイルの添字]
        self.java_setters = defaultdict(list)     # setter 名 → [マスク]
        self.xml_twoway = defaultdict(list)       # 識別子 → [マスク]
        self.xml_setters = defaultdict(list)      # app:x="@{...}" が呼ぶ setter 名 → [マスク]
        self.local_scopes = defaultdict(list)     # (ファイルの添字, 名前) → [(開始, 終了, ブロック)]
        self.class_members = defaultdict(set)     # (ファイルの添字, クラスのブロック) → {名前}

    def add_kotlin(self, rel, kf, mask):
        fi = len(self.kfiles)
        self.kfiles.append((rel, kf, mask))
        for s in kf.sites:
            s.file = fi
            self.sites_by_name[s.name].append(s)
        for name, _pos in kf.refs:
            self.refs_by_name[name].append(fi)
        # import a.b.x as y の y への代入・参照は、x へのものとしても数える
        for m in IMPORT_ALIAS_RE.finditer(kf.text):
            name, alias = bare(m.group(1)), bare(m.group(2))
            for s in [s for s in kf.sites if s.name == alias and s.qual == "none"]:
                site = Site(name, s.pos, s.op, "other", s.block)
                site.file = fi
                self.sites_by_name[name].append(site)
            if any(n == alias for n, _pos in kf.refs):
                self.refs_by_name[name].append(fi)
        for d in kf.decls:
            d.file = fi
            blocks = kf.blocks
            if d.kind == "local":
                d.scope_end = blocks[d.block].end
                for name in d.names:
                    self.local_scopes[(fi, name)].append((d.decl_end, d.scope_end, d.block))
        return fi

    def finish_decls(self):
        """コンストラクタのプロパティの所属クラス、クラスのメンバーの名前の索引を作る。"""
        for fi, (_rel, kf, _m) in enumerate(self.kfiles):
            for d in kf.decls:
                if d.kind == "ctor":
                    d.owner = d.pending.block
                elif d.kind == "member":
                    d.owner = d.block
                else:
                    d.owner = kf.owner_class(d.block) if d.block is not None else None
                if d.kind in ("member", "ctor") and d.owner is not None:
                    for name in d.names:
                        self.class_members[(fi, d.owner)].add(name)

    def bound_to_local(self, s):
        """修飾なしの代入が、同じ名前のローカル変数のものか。間に object などのクラスがあれば、
        そのクラスのメンバー（継承したものを含む）かもしれないので、決めつけない。"""
        kf = self.kfiles[s.file][1]
        for a, b, block in self.local_scopes.get((s.file, s.name), ()):
            if a <= s.pos < b:
                for bi in kf.chain(s.block):
                    if bi == block:
                        return True
                    if kf.blocks[bi].kind == "class":
                        break
        return False

    def bound_to_inner_local(self, s, d):
        """ローカル変数 d の有効範囲の中で、同じ名前の内側の var に隠されているか。"""
        for a, b, _block in self.local_scopes.get((s.file, s.name), ()):
            if d.decl_end < a <= s.pos < b <= d.scope_end:
                return True
        return False

    def bound_to_other_class(self, s, d):
        """修飾なし・this. の代入が、宣言とは別のクラスのメンバー（同じ名前）に結び付くか。
        間に apply などのラムダ・拡張関数・別のクラス（継承したメンバーかもしれない）があれば、決めつけない。"""
        kf = self.kfiles[s.file][1]
        if s.receiver:
            return False
        for b in kf.chain(s.block):
            blk = kf.blocks[b]
            if blk.receiver:
                return False
            if blk.kind != "class":
                continue
            if s.name in self.class_members.get((s.file, b), ()):
                return not (s.file == d.file and b == d.owner)
            if not blk.companion:
                return False
        return False

    def in_class(self, s, d):
        kf = self.kfiles[s.file][1]
        if s.file != d.file or d.owner is None:
            return False
        chain = set(kf.chain(s.block))
        owner = kf.blocks[d.owner]
        # companion object のメンバーは、private でも外側のクラスから代入できる
        return d.owner in chain or (owner.companion and owner.parent in chain)

    def candidate_sites(self, d, name, private):
        """宣言 d（の名前 name）に結び付きうる代入。"""
        rel, kf, dmask = self.kfiles[d.file]
        out = []
        for s in self.sites_by_name.get(name, ()):
            if d.kind == "local":
                if s.file == d.file and s.qual == "none" and d.decl_end <= s.pos < d.scope_end and \
                        not self.bound_to_inner_local(s, d):
                    out.append(s)
                continue
            if private and s.file != d.file:
                continue
            smask = self.kfiles[s.file][2]
            if not coexist(dmask, smask):
                continue
            if s.qual == "other":
                out.append(s)
                continue
            if s.qual == "none" and self.bound_to_local(s):
                continue
            if d.kind in ("member", "ctor"):
                if self.in_class(s, d):
                    if not self.bound_to_other_class(s, d):
                        out.append(s)
                    continue
                if private:
                    continue   # private のメンバーはクラスの外から代入できない
                # 継承・スコープ関数（apply { x = 1 }）からの代入の可能性
                if not self.bound_to_other_class(s, d):
                    out.append(s)
            else:   # top
                if not self.bound_to_other_class(s, d):
                    out.append(s)
        return out

    def external_sites(self, d, name):
        """Java の setter・XML の双方向バインディングで、宣言と同じバリアントに入りうるもの。"""
        dmask = self.kfiles[d.file][2]
        reasons = []
        for sn in setter_names(name):
            if any(coexist(dmask, m) for m in self.java_setters.get(sn, ())):
                reasons.append("Java から %s( を呼んでいる" % sn)
            if any(coexist(dmask, m) for m in self.xml_setters.get(sn, ())):
                reasons.append("レイアウトのデータバインディング（属性=\"@{…}\"）が %s を呼ぶ" % sn)
        if any(coexist(dmask, m) for m in self.xml_twoway.get(name, ())):
            reasons.append("レイアウトの双方向データバインディング（@={…}）")
        return reasons


def deferred_ok(kf, d, sites):
    """宣言と代入を分けたローカル変数で、代入がループやラムダの中になく、続けて代入していないか。"""
    chains = []
    for s in sites:
        chain = []
        for b in kf.chain(s.block):
            chain.append(b)
            if b == d.block:
                break
        chains.append(chain)
    for i in range(len(sites)):
        for j in range(len(sites)):
            # 同じブロック・外側のブロックにも代入がある（続けて実行される）
            # 中括弧のない別々の分岐の代入どうしは、続けて実行されない
            if i != j and chains[i][0] in chains[j] and not sites[i].branch:
                return False
    for s in sites:
        if s.op != "=" or s.in_loop:
            return False
        for b in kf.chain(s.block):
            if b == d.block:
                break
            if kf.blocks[b].sub != "ctrl" or kf.blocks[b].in_loop:
                return False
            # try と catch / finally の両方で代入していると、val では二重の代入になる
            if kf.blocks[b].handler and len(sites) > 1:
                return False
        else:
            return False
    return True


def init_only(kf, d, sites):
    """初期化子のないメンバーで、代入が所属クラスの init の中の 1 か所だけか。"""
    if len(sites) != 1 or sites[0].op != "=" or sites[0].file != d.file:
        return False
    s = sites[0]
    for b in kf.chain(s.block):
        blk = kf.blocks[b]
        if blk.sub == "init":
            return blk.parent == d.owner
        if blk.sub != "ctrl":
            return False
    return False


def reflection_flags(reflection, owner, d):
    """リフレクションで値を設定される可能性。companion object は、フィールドが外側のクラスの static になり、
    モデルの値には使われないので、名前の一致だけを見る。"""
    flags = []
    cls = d.pending.name if d.kind == "ctor" else owner.name if owner is not None else None
    if cls and not (owner is not None and owner.companion):
        if not (owner is not None and owner.model):
            flags += reflection.annotation_reasons(cls)
        flags += reflection.class_reasons(cls)
    for name in d.names:
        flags += reflection.name_reasons(name, "prop")
    return flags


def judge(project, d):
    """宣言 d の判定。対象外なら d.skip に理由、対象なら d.status と d.reasons。"""
    rel, kf, _mask = project.kfiles[d.file]
    mods = d.mods
    owner = kf.blocks[d.owner] if d.owner is not None else None
    if d.extension:
        d.skip = "拡張プロパティ"
    elif "lateinit" in mods:
        d.skip = "lateinit"
    elif d.delegate:
        d.skip = "委譲（by）"
    elif d.accessor:
        d.skip = "独自の get / set"
    elif "override" in mods:
        d.skip = "override"
    elif mods & {"abstract", "expect", "actual", "external", "const"}:
        d.skip = "abstract / expect / actual / external"
    elif owner is not None and owner.interface and d.kind == "member":
        d.skip = "interface のプロパティ"
    if d.skip:
        return
    vis = next((v for v in VISIBILITIES if v in mods), "public")
    if d.setter_vis:
        vis = d.setter_vis if VISIBILITIES.index(d.setter_vis) < VISIBILITIES.index(vis) else vis
    private = d.kind == "local" or vis == "private"
    sites = []
    external = []
    for name in d.names:
        sites += project.candidate_sites(d, name, private)
        if not private:
            external += project.external_sites(d, name)
    reasons = []   # 補足
    flags = []     # 要確認の理由
    status = None
    if not d.has_init and d.kind == "local":
        if not sites:
            d.skip = "初期化も代入もない"
            return
        if not deferred_ok(kf, d, sites):
            d.skip = "再代入あり"
            return
        if len(sites) == 1:
            status = "val"
            reasons.append("宣言と代入を分けている（代入は 1 か所）")
        else:
            status = "review"
            flags.append("分岐ごとに代入している（%d か所）。どの経路でも 1 回だけなら val にできる" % len(sites))
    elif not d.has_init and d.kind in ("member", "top"):
        if sites and not external and init_only(kf, d, sites):
            status = "review"
            flags.append("init の中で 1 回だけ代入している（val にして同じ場所で代入できる）")
        else:
            d.skip = "初期化子がなく、代入あり" if sites else "初期化子がない"
            return
    else:
        if sites or external:
            d.skip = "再代入あり"
            return
        status = "val" if private else "public"
    # 要確認の理由
    if d.kind != "local":
        anns = [a for a in d.annotations if a not in HARMLESS_ANNOTATIONS]
        if anns:
            flags.append("アノテーション: " + ", ".join("@" + a for a in anns))
        if "open" in mods:
            flags.append("open（サブクラスの上書きを確かめる）")
        if owner is not None and owner.model:
            flags.append(owner.model)
        refs = [fi for name in d.names for fi in project.refs_by_name.get(name, ())
                if not private or fi == d.file]
        if refs:
            flags.append("プロパティ参照（::%s）がある" % d.names[0])
        flags += reflection_flags(project.reflection, owner, d)
    d.status = "review" if flags else status
    d.reasons = reasons + flags
    d.vis = "" if d.kind == "local" else vis


def container_of(kf, d):
    """宣言のある場所（Class.function）。"""
    if d.kind != "ctor":
        return kf.container(d.block)
    if d.owner is not None:
        return kf.container(d.owner)
    outer = kf.container(d.block)
    return ".".join(x for x in (outer, d.pending.name) if x)


def setter_range(kf, d):
    """本体のない setter（private set など）の範囲 [開始の行, 列, 終わりの行, 列]（列は 1 始まり、終わりは含まない）。"""
    if not d.setter_span:
        return None
    (l1, c1), (l2, c2) = kf.line_col(d.setter_span[0]), kf.line_col(d.setter_span[1])
    return [l1, c1 + 1, l2, c2 + 1]


def make_snippet(raw_line, col):
    line = raw_line.rstrip().replace("\t", " ")
    lead = len(line) - len(line.lstrip())
    line = line[lead:]
    col = max(0, col - lead)
    if len(line) > SNIPPET_MAX:
        start = max(0, min(col - 40, len(line) - SNIPPET_MAX))
        prefix = "…" if start > 0 else ""
        line = prefix + line[start:start + SNIPPET_MAX] + ("…" if start + SNIPPET_MAX < len(line) else "")
        col = col - start + len(prefix)
    return line, col


def run_scan(root, include_tests=False, excludes=(), verbose=True, variant=None, ignore_reflection=()):
    t0 = time.time()
    excludes = list(excludes)
    av_modules = av.find_modules(root, excludes)
    index = av.SourceSetIndex(root, av_modules)
    if variant:
        av.variant_plans(av_modules, variant)   # 見つからないバリアント名なら VariantError
    files = find_files(root, excludes, index)
    warnings = []
    ctxs = sorted({ctx_of(loc) for _, _, _, locs in files for loc in locs}, key=lambda c: (c[0] or "", c[1]))
    variants, ctx_mask = plan_masks(av_modules, ctxs, warnings)
    nv = len(variants)
    all_mask = (1 << nv) - 1

    def mask_of(locs):
        m = 0
        for loc in locs:
            m |= ctx_mask[ctx_of(loc)]
        return m

    project = Project()
    reflection = project.reflection = ar.ReflectionIndex(ignore_reflection)
    reflection.add_files(root, excludes)
    kinfo = []   # Kotlin のファイルごとの (相対パス, locs, 生のテキスト)
    counts = Counter()
    for n, (path, rel, kind, locs) in enumerate(files, 1):
        counts[kind] += 1
        raw = read_text(path)
        m = mask_of(locs)
        if kind != "layout":
            reflection.add_source(rel, raw, java=kind == "java", test=all(loc.is_test for loc in locs))
        if kind == "kotlin":
            kf = KotlinFile(clean_source(raw))
            project.add_kotlin(rel, kf, m)
            kinfo.append((rel, locs, raw))
        elif kind == "java":
            text = clean_source(raw)
            for mm in JAVA_SETTER_RE.finditer(text):
                project.java_setters[mm.group(1) or mm.group(2)].append(m)
        else:
            text = XML_COMMENT_RE.sub(" ", raw)
            for mm in TWO_WAY_RE.finditer(text):
                for name in set(re.findall(r"[A-Za-z_]\w*", mm.group(1))):
                    project.xml_twoway[name].append(m)
            for name in set(ONE_WAY_RE.findall(text)):
                project.xml_setters["set" + name[:1].upper() + name[1:]].append(m)
        if verbose and n % 500 == 0:
            print("  %d / %d ファイル..." % (n, len(files)), file=sys.stderr)
    project.finish_decls()
    reflection.finish()
    warnings += reflection.warnings

    sel = None
    if variant:
        sel = [v[0] for v in variants].index(variant)
    modules = sorted({module_name(av_modules, locs[0].module, root) for _, locs, _ in kinfo})
    module_index = {m: i for i, m in enumerate(modules)}
    file_rows, findings = [], []
    suppressed = 0
    skipped = Counter()
    outside_places = set()
    scanned = 0
    for fi, (rel, locs, raw) in enumerate(kinfo):
        _, kf, m = project.kfiles[fi]
        if not include_tests and any(loc.is_test for loc in locs):
            continue
        if sel is not None and not (m >> sel & 1):
            continue
        scanned += 1
        row_i = len(file_rows)
        file_rows.append({"p": rel, "m": module_index[module_name(av_modules, locs[0].module, root)],
                          "s": locs[0].label,
                          # --variant のときは、そのバリアントに入るファイルだけが残る（すべて = null）
                          "v": None if sel is not None else mask_list(m, all_mask, nv),
                          "vl": "" if sel is not None else mask_label(m, all_mask, variants)})
        if not m:
            outside_places.add("%s/%s" % (module_name(av_modules, locs[0].module, root), locs[0].label))
        ignores = parse_ignores(raw)
        raw_lines = raw.split("\n")
        for d in kf.decls:
            judge(project, d)
            if d.skip:
                skipped[d.skip] += 1
                continue
            if d.line in ignores:
                suppressed += 1
                continue
            code, col = make_snippet(raw_lines[d.line - 1], d.col)
            findings.append({
                "f": row_i, "line": d.line, "col": col, "name": ", ".join(d.names), "kind": d.kind,
                "vis": d.vis, "status": d.status, "reasons": d.reasons, "deferred": not d.has_init,
                "container": container_of(kf, d),
                "code": code, "column": d.col + 1, "setter": setter_range(kf, d),
            })
    if sel is not None:
        variants, nv, all_mask = [variants[sel]], 1, 1
    if outside_places:
        warnings.append("どのバリアントにも入らない場所のファイルは「%s」として分けました: %s"
                        % (OUTSIDE_LABEL, ", ".join(sorted(outside_places))))
    outside_files = {i for i, f in enumerate(file_rows) if f["v"] == []}
    by_status = Counter(f["status"] for f in findings if f["f"] not in outside_files)
    by_kind = Counter(f["kind"] for f in findings if f["f"] not in outside_files)
    data = {
        "meta": {
            "tool": TOOL_NAME,
            "title": os.path.basename(os.path.abspath(root).rstrip(os.sep)) or root,
            "generated": datetime.datetime.now().strftime("%Y-%m-%d %H:%M"),
            "scannedFiles": scanned,
            "kotlinFiles": counts["kotlin"], "javaFiles": counts["java"], "layoutFiles": counts["layout"],
            "outsideFiles": sum(1 for i in outside_files),
            "outsideFindings": sum(1 for f in findings if f["f"] in outside_files),
            "includeTests": include_tests,
            "excludes": excludes,
            "ignoreReflection": sorted(reflection.ignore),
            "elapsed": round(time.time() - t0, 2),
            "suppressed": suppressed,
            "warnings": warnings,
            "variants": [v[0] for v in variants],
            "variant": variant,
            "counts": {s: by_status[s] for s in STATUSES},
            "kindCounts": {k: by_kind[k] for k in KINDS},
            "skipped": dict(skipped),
        },
        "statuses": [{"id": s, "label": STATUS_LABELS[s]} for s in STATUSES],
        "kinds": [{"id": k, "label": KIND_LABELS[k]} for k in KINDS],
        "modules": modules,
        "files": file_rows,   # v: 入るバリアントの添字（null = すべて、[] = ビルド外）、vl: その説明
        "findings": findings,
        "baseline": None,
    }
    if verbose:
        print("検出: %d 件 / Kotlin %d ファイル (%.1f 秒)" % (len(findings), scanned, time.time() - t0),
              file=sys.stderr)
    return data


# ---------------------------------------------------------------------------
# 前回結果との比較
# ---------------------------------------------------------------------------
def finding_key(file_path, f):
    return "%s|%s|%s|%s" % (file_path, f.get("container") or "", f["name"], f["kind"])


def load_baseline(path):
    with open(path, "r", encoding="utf-8") as fp:
        prev = json.load(fp)
    meta = prev.get("meta", {})
    if meta.get("tool") != TOOL_NAME:
        raise ValueError("--compare には、このツールの --json で出力したファイルを指定してください: %s" % path)
    keys = [finding_key(f["file"], f) for f in prev.get("findings", []) if f.get("variants") != OUTSIDE_LABEL]
    return {"generated": meta.get("generated", ""), "path": os.path.basename(path),
            "counts": meta.get("counts", {}), "keys": keys, "variant": meta.get("variant"),
            "includeTests": meta.get("includeTests"), "ignoreReflection": meta.get("ignoreReflection")}


def compare(data):
    """(解消した件数, 新しい件数, 注意)。"""
    base = data.get("baseline")
    if not base:
        return None
    files = data["files"]
    cur = {finding_key(files[f["f"]]["p"], f) for f in data["findings"] if files[f["f"]]["v"] != []}
    prev = set(base["keys"])
    notes = []
    if base.get("variant") != data["meta"].get("variant"):
        notes.append("前回と解析したバリアントが異なります（前回: %s / 今回: %s）"
                     % (base.get("variant") or "すべて", data["meta"].get("variant") or "すべて"))
    if base.get("ignoreReflection") is None:
        notes.append("前回は、リフレクションの可能性を調べない以前の版の結果です（「要確認」が増えることがあります）")
    elif base["ignoreReflection"] != data["meta"].get("ignoreReflection"):
        notes.append("前回とリフレクションの手がかりの指定が異なります（--ignore-reflection）")
    if base.get("includeTests") != data["meta"].get("includeTests"):
        notes.append("前回とテストの扱いが異なります（--include-tests）")
    return {"resolved": len(prev - cur), "added": len(cur - prev), "notes": notes}


# ---------------------------------------------------------------------------
# 出力
# ---------------------------------------------------------------------------
def readable_findings(data):
    files, modules = data["files"], data["modules"]
    names = data["meta"]["variants"]
    for f in data["findings"]:
        fl = files[f["f"]]
        yield OrderedDict([
            ("status", f["status"]), ("kind", f["kind"]), ("name", f["name"]), ("visibility", f["vis"]),
            ("module", modules[fl["m"]]), ("sourceSet", fl["s"]), ("file", fl["p"]), ("line", f["line"]),
            ("container", f["container"]), ("code", f["code"]), ("reasons", " / ".join(f["reasons"])),
            ("variants", fl["vl"]),
            ("in", None if fl["v"] is None else [names[i] for i in fl["v"]]),
            ("column", f["column"]),
            ("setter", f["setter"]),
        ])


CSV_COLUMNS = ["status", "kind", "name", "visibility", "module", "sourceSet", "file", "line",
               "container", "code", "reasons", "variants"]


def write_html(data, out_path):
    with open(TEMPLATE_PATH, "r", encoding="utf-8") as f:
        tpl = f.read()
    payload = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
    payload = payload.replace("</", "<\\/").replace("<!--", "<\\!--")
    payload = payload.replace("\u2028", "\\u2028").replace("\u2029", "\\u2029")
    if DATA_MARKER not in tpl:
        raise RuntimeError("template.html にデータの埋め込み位置がありません")
    with open(out_path, "w", encoding="utf-8") as f:
        f.write(tpl.replace(DATA_MARKER, payload, 1))


def write_csv(data, out_path):
    with open(out_path, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(CSV_COLUMNS)
        for row in readable_findings(data):
            row.pop("in")
            row.pop("column")   # android-refactor 向け（JSON だけに出す）
            row.pop("setter")
            row["status"] = STATUS_LABELS[row["status"]]
            row["kind"] = KIND_LABELS[row["kind"]]
            w.writerow(list(row.values()))


def write_json(data, out_path):
    out = OrderedDict([("meta", data["meta"]), ("findings", list(readable_findings(data)))])
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)


def print_summary(data, out=None):
    out = out or sys.stderr
    meta = data["meta"]
    print("", file=out)
    for w in meta.get("warnings", []):
        print("注意: " + w, file=out)
    if meta.get("variant"):
        print("バリアント: %s（このバリアントに入るファイルだけを表示。判定はすべてのバリアントで行う）"
              % meta["variant"], file=out)
    c = meta["counts"]
    base = data.get("baseline")

    def delta(s):
        if not base:
            return ""
        d = c[s] - base["counts"].get(s, 0)
        return " (%+d)" % d if d else " (±0)"
    print("判定別: " + " / ".join("%s %d%s" % (STATUS_LABELS[s], c[s], delta(s)) for s in STATUSES), file=out)
    print("種類別: " + " / ".join("%s %d" % (KIND_LABELS[k], meta["kindCounts"][k]) for k in KINDS), file=out)
    if meta.get("outsideFindings"):
        print("%s: %d 件（どのバリアントにも入らない場所。上の件数には含めていません）"
              % (OUTSIDE_LABEL, meta["outsideFindings"]), file=out)
    if meta.get("suppressed"):
        print("var-to-val:ignore で除外: %d 件" % meta["suppressed"], file=out)
    cmp_ = compare(data)
    if cmp_:
        for n in cmp_["notes"]:
            print("注意: " + n, file=out)
        print("前回 (%s) との差: 解消 %d 件 / 新規 %d 件" % (base["generated"], cmp_["resolved"], cmp_["added"]),
              file=out)


def fail(msg):
    print("エラー: %s" % msg, file=sys.stderr)
    return 2


def main(argv=None):
    ap = argparse.ArgumentParser(
        description="Kotlin の var のうち再代入されていないもの（val にできるもの）を検出し、HTML / CSV / JSON で出力します。")
    ap.add_argument("project", help="Android プロジェクトのルートディレクトリ")
    ap.add_argument("-o", "--output", default="var-to-val.html", help="出力 HTML（既定: var-to-val.html）")
    ap.add_argument("--csv", help="検出結果を CSV でも出力する場合のパス")
    ap.add_argument("--json", help="検出結果を JSON でも出力する場合のパス（--compare の入力に使えます）")
    ap.add_argument("--compare", metavar="JSON", help="前回の --json の出力と比べて、増減を表示する")
    ap.add_argument("--include-tests", action="store_true",
                    help="src/test, src/androidTest などテスト用のソースセットの var も検出する"
                         "（既定は検出しない。テストからの代入は、指定しなくても再代入として数える）")
    ap.add_argument("--exclude", action="append", default=[], metavar="GLOB",
                    help="除外するパス（ルートからの相対, glob）。複数指定可。除外したファイルの代入は探さない")
    ap.add_argument("--ignore-reflection", action="append", default=[], choices=list(ar.KINDS) + ["all"], metavar="KIND",
                    help="リフレクションの可能性の手がかりのうち、使わないもの（string: 同じ名前の文字列 / class: ::class / "
                         "model: JSON などのモデル / keep: -keep ルール / all: すべて）。複数指定可")
    ap.add_argument("--variant", metavar="NAME",
                    help="このビルドバリアント（例: freeDebug）に入るファイルの検出だけを表示する"
                         "（判定は常にすべてのバリアントで行う）")
    ap.add_argument("--list-variants", action="store_true", help="ビルドバリアントの一覧を表示して終了する")
    ap.add_argument("--title", help="HTML に表示するタイトル（既定: ルートディレクトリ名）")
    ap.add_argument("-q", "--quiet", action="store_true", help="進捗とサマリーの表示を抑制する")
    args = ap.parse_args(argv)

    if not os.path.isdir(args.project):
        return fail("ディレクトリが見つかりません: %s" % args.project)
    if args.list_variants:
        lines = av.describe_variants(av.find_modules(args.project, args.exclude))
        print("\n".join(lines) if lines else "ビルドバリアントが見つかりません（Gradle の android { } を読み取れません）")
        return 0
    baseline = None
    if args.compare:
        try:
            baseline = load_baseline(args.compare)
        except (OSError, ValueError, KeyError) as e:
            return fail("--compare を読み込めません: %s" % e)
    try:
        data = run_scan(args.project, args.include_tests, args.exclude, verbose=not args.quiet,
                        variant=args.variant, ignore_reflection=args.ignore_reflection)
    except av.VariantError as e:
        return fail(str(e))
    data["baseline"] = baseline
    if baseline:
        data["compare"] = compare(data)
    if args.title:
        data["meta"]["title"] = args.title

    write_html(data, args.output)
    outputs = [("HTML", args.output)]
    if args.csv:
        write_csv(data, args.csv)
        outputs.append(("CSV", args.csv))
    if args.json:
        write_json(data, args.json)
        outputs.append(("JSON", args.json))
    if not args.quiet:
        print_summary(data)
        print("", file=sys.stderr)
        for label, path in outputs:
            print("%s を出力しました: %s" % (label, os.path.abspath(path)), file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
