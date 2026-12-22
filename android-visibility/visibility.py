#!/usr/bin/env python3
"""
android-visibility: Kotlin の宣言のうち、アクセス修飾子（可視性）を狭められるもの（private にできるもの）を検出し、
ローカルで開ける単一 HTML（と CSV / JSON）に一覧化する静的解析ツール。

- Python 3.8+ 標準ライブラリのみで動作（追加インストール不要・ネットワーク通信なし）
- 対象: Kotlin（*.kt）の private でない宣言（トップレベルのクラス・入れ子のクラス・関数・プロパティ・
  const・typealias）。Java・レイアウトなどの XML・AndroidManifest.xml は参照元としてだけ数える
- 判定の区分
    private   … private にできる（宣言したクラス／ファイルの中だけで参照されている。protected も含む）
    test      … テストからのみ参照（クラス／ファイルの外からの参照がテストだけ）
    unused    … 参照が見つからない（どこからも参照されていない。未使用の可能性）
    internal  … internal にできる（--suggest-internal を指定し、モジュールが 2 つ以上あるときだけ）
    review    … 要確認（アノテーション・open・data class・Android のフレームワークが作るクラス・
                公開の宣言のシグネチャや public の inline 関数から使われているもの など）
- 型を解決しないため、名前・場所・パッケージと import で結び付ける。迷うときは「参照あり」に倒し、
  private にすると壊れるものを出さないようにする（README の「制限事項」を参照）

使い方:
    python3 visibility.py <プロジェクトのルート> [-o 出力.html] [--csv 出力.csv]
                          [--json 出力.json] [--compare 前回.json] [--include-tests]
                          [--suggest-internal] [--variant NAME] [--exclude GLOB] ...
"""
import argparse
import bisect
import csv
import datetime
import fnmatch
import itertools
import json
import os
import re
import sys
import time
from collections import Counter, OrderedDict, defaultdict

TOOL_NAME = "android-visibility"
TOOL_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(TOOL_DIR, os.pardir, "android-common"))
try:
    import android_reflection as ar
    import android_variants as av
except ImportError:  # pragma: no cover
    raise SystemExit("android-common/android_variants.py が見つかりません。"
                     "android-visibility と android-common を同じディレクトリに置いてください。")
TEMPLATE_PATH = os.path.join(TOOL_DIR, "template.html")
DATA_MARKER = "/*__VIS_DATA__*/null"

STATUSES = ["private", "test", "unused", "internal", "review"]
STATUS_LABELS = {"private": "private にできる", "test": "テストからのみ参照", "unused": "参照が見つからない",
                 "internal": "internal にできる", "review": "要確認"}
KINDS = ["class", "nested", "fun", "prop", "const", "typealias"]
KIND_LABELS = {"class": "クラス", "nested": "入れ子のクラス", "fun": "関数", "prop": "プロパティ",
               "const": "定数（const）", "typealias": "typealias"}
OUTSIDE_LABEL = "ビルド外"

ALWAYS_SKIP_DIRS = set(av.ALWAYS_SKIP_DIRS) | {"node_modules", ".svn", ".hg", "__pycache__"}
OUTSIDE_SRC_SKIP_DIRS = set(av.OUTSIDE_SRC_SKIP_DIRS) | {"intermediates"}
SET_KINDS = ("main", "test", "androidTest", "testFixtures")

MODIFIERS = {"private", "protected", "internal", "public", "override", "open", "abstract", "lateinit",
             "const", "final", "external", "expect", "actual", "inline", "sealed", "data", "inner",
             "enum", "annotation", "companion", "vararg", "noinline", "crossinline", "operator", "infix",
             "tailrec", "suspend"}
VISIBILITIES = ("private", "protected", "internal", "public")
# 付いていても可視性を狭めるのを妨げないアノテーション（それ以外は「要確認」にする）
HARMLESS_ANNOTATIONS = {
    "Suppress", "SuppressLint", "Deprecated", "Composable", "Preview", "OptIn", "RequiresApi", "TargetApi",
    "RequiresPermission", "MainThread", "UiThread", "WorkerThread", "AnyThread", "BinderThread", "CheckResult",
    "Throws", "JvmOverloads", "Synchronized", "Nullable", "NonNull", "ReadOnlyComposable", "Stable",
    "Immutable", "SinceKotlin", "StringRes", "DrawableRes", "ColorRes", "ColorInt", "LayoutRes", "IdRes",
    "DimenRes", "Px", "Dimension", "IntRange", "FloatRange", "Size", "WorkerThread", "VisibleForTesting",
}
# テストランナーが使うアノテーション（付いた関数と、それを持つクラスは対象外）
TEST_ANNOTATIONS = {"Test", "Before", "After", "BeforeClass", "AfterClass", "BeforeEach", "AfterEach", "BeforeAll",
                    "AfterAll", "ParameterizedTest", "RepeatedTest", "TestFactory", "Rule", "ClassRule"}
CONTINUE_PREV = {"=", ".", "?.", ",", "+", "-", "*", "/", "%", "&&", "||", "?:", "->", "(", "[", ":",
                 "+=", "-=", "*=", "/=", "%=", "==", "!=", "<", ">", "<=", ">=", "===", "!==", "!", "as",
                 "is", "in", "to", "and", "or", "xor", "shl", "shr", "ushr", "until", ".."}
CONTINUE_NEXT = {".", "?.", "?:", "&&", "||", "as", ")", "]", "->", ":"}
CTRL_OWNERS = {"if", "when", "catch"}
LOOP_OWNERS = {"for", "while"}

IGNORE_RE = re.compile(r"visibility:ignore(-next-line)?")
XML_COMMENT_RE = re.compile(r"<!--.*?-->", re.DOTALL)
XML_TAG_RE = re.compile(r"<\s*([A-Za-z_][\w.:-]*)([^<>]*?)/?>", re.DOTALL)
XML_ATTR_RE = re.compile(r"([\w.:-]+)\s*=\s*(\"[^\"]*\"|'[^']*')")
PACKAGE_RE = re.compile(r"^[ \t]*package[ \t]+([\w.`]+)", re.M)
IMPORT_RE = re.compile(r"^[ \t]*import[ \t]+(?:static[ \t]+)?([\w.`*]+)", re.M)
WORD_RE = re.compile(r"[^\W\d]\w*")
SNIPPET_MAX = 200
SKIP_INTERNAL = "モジュールの中だけで参照（--suggest-internal で internal の提案を表示）"
SAMPLE_REFS = 8

TOKEN_RE = re.compile(
    r"`[^`\n]+`|[^\W\d]\w*|0[xXbB][0-9A-Fa-f_]+[uUlL]*|\d[\d_]*(?:\.\d[\d_]*)?(?:[eE][+-]?\d+)?[fFdDuUlL]*"
    r"|\?\.|\?:|::|\.\.<|\.\.|->|\+\+|--|===|!==|==|!=|<=|>=|\+=|-=|\*=|/=|%=|&&|\|\||\n|[^\s]")


# ---------------------------------------------------------------------------
# 前処理: コメントと文字列の中身を空白化する（改行と文字位置は保つ）
# ---------------------------------------------------------------------------
def clean_source(src):
    """// と /* */ を空白にし、文字列・文字のリテラルの中身を空白にする。
    文字列テンプレートは参照として残す: ${ ... } は中のコードを残して ( ... ) に、$name は name にする。"""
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
            elif c == "$" and i + 1 < n and (src[i + 1].isalpha() or src[i + 1] == "_"):
                # 単純な文字列テンプレート $name: 名前を参照として残す
                out[i] = " "
                j = i + 1
                while j < n and (src[j].isalnum() or src[j] == "_"):
                    j += 1
                i = j
            else:
                if c != "\n":
                    out[i] = " "
                i += 1
    return "".join(out)


def tokenize(text):
    return [(m.group(0), m.start()) for m in TOKEN_RE.finditer(text)]


def ident(t):
    return bool(t) and (t[0].isalpha() or t[0] == "_" or t[0] == "`")


def bare(name):
    return name[1:-1] if name.startswith("`") else name


# ---------------------------------------------------------------------------
# Kotlin の構造（ブロック・クラス・宣言）
# ---------------------------------------------------------------------------
class Block:
    __slots__ = ("start", "end", "parent", "kind", "sub", "name", "cls")

    def __init__(self, start, parent, kind, sub, name=None):
        self.start, self.end, self.parent = start, None, parent
        self.kind = kind          # "class" / "code"
        self.sub = sub            # class / fun / init / accessor / ctrl / loop / lambda
        self.name = name
        self.cls = None           # クラスのブロックなら ClassInfo


class ClassInfo:
    """class / interface / object の宣言。名前がないもの（object 式）も含む。"""
    __slots__ = ("name", "header_start", "kw_pos", "body_start", "block", "stmt_end", "members", "params",
                 "companion", "interface", "data", "enum", "mods", "annotations", "supers", "decl", "local")

    def __init__(self):
        self.members = set()      # プロパティ・関数・入れ子のクラス・コンストラクタのプロパティ
        self.params = set()       # コンストラクタの引数（プロパティでないもの）
        self.block = None
        self.body_start = None
        self.decl = None
        self.supers = []


class Pending:
    """class / fun のキーワードを見てから、本体の { が来るまでの状態。"""
    __slots__ = ("kind", "depth", "eq", "name", "pos", "info", "decl", "param_names", "param_pos")

    def __init__(self, kind, depth, name, pos):
        self.kind, self.depth, self.name, self.pos = kind, depth, name, pos
        self.eq = False
        self.info = None
        self.decl = None
        self.param_names = []
        self.param_pos = None


class Decl:
    __slots__ = ("name", "kind", "pos", "line", "col", "mods", "annotations", "vis", "top", "block", "info",
                 "ctor_of", "scope", "own", "sig", "file", "skip", "status", "reasons", "container", "local",
                 "eff", "stmt_end", "inline_body", "refs", "suggest")

    def __init__(self, name, kind, pos):
        self.name, self.kind, self.pos = name, kind, pos
        self.info = None
        self.ctor_of = None
        self.skip = None
        self.status = None
        self.reasons = []
        self.local = False
        self.sig = None
        self.inline_body = None
        self.eff = None
        self.refs = None
        self.suggest = ""


class KotlinFile:
    """1 つの Kotlin ファイルの解析結果（1 回目の走査）。参照（名前の出現）は 2 回目の走査で集める。"""

    def __init__(self, text):
        self.text = text
        self.toks = tokenize(text)
        self.blocks = []
        self.classes = []
        self.decls = []
        self.locals = defaultdict(list)   # 名前 → [(開始, 終了)] ローカル変数・引数（参照の結び付けに使う）
        self.decl_pos = set()             # 宣言の名前のトークンの位置（参照として数えない）
        self.overrides = []               # (名前, 位置, ブロック) override の宣言
        self.match = {}
        self.line_starts = [0] + [m.end() for m in re.finditer("\n", text)]
        m = PACKAGE_RE.search(text)
        self.pkg = m.group(1).replace("`", "") if m else ""
        self.package_span = (m.start(), m.end()) if m else (-1, -1)
        self.imports = []
        self.import_spans = []
        for m in IMPORT_RE.finditer(text):
            self.imports.append(m.group(1).replace("`", ""))
            self.import_spans.append((m.start(), m.end()))
        self._parse()
        self.toks = None   # 2 回目の走査で作り直す（メモリを抑える）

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

    def pos_of(self, i):
        return self.toks[i][1] if i < len(self.toks) else len(self.text)

    # -- 本体 ------------------------------------------------------------------
    def _parse(self):
        toks = self.toks
        # [ブロックの添字 or None(ファイル), 括弧のスタック [(文字, 直前のトークン, 添字)], } のあとに戻す pending]
        # pending を戻すのは、class A(val cb: () -> Unit = {}) { ... } のように、本体の前に { } があるため
        frames = [[None, [], None]]
        pending = None
        last_owner = None
        for i, (t, pos) in enumerate(toks):
            frame = frames[-1]
            parens = frame[1]
            if t == "\n":
                continue
            if t in ("(", "["):
                parens.append((t, self.tok(self.sig_prev(i)), i))
                continue
            if t in (")", "]"):
                if parens:
                    _, owner, oi = parens.pop()
                    self.match[i] = oi
                    self.match[oi] = i
                    last_owner = owner
                continue
            if t == "{":
                pt = self.tok(self.sig_prev(i))
                parent = frame[0]
                if pt == "init" and not parens:
                    b = Block(pos, parent, "code", "init", "init")
                elif pt == ")" and last_owner == "constructor" and not parens:
                    b = Block(pos, parent, "code", "fun", "constructor")
                elif pending is not None and pending.depth == len(parens) and \
                        (pending.kind == "class" or not pending.eq):
                    if pending.kind == "class":
                        b = Block(pos, parent, "class", "class", pending.name)
                        info = pending.info
                        b.cls = info
                        info.block = len(self.blocks)
                        info.body_start = pos
                    else:
                        b = Block(pos, parent, "code", "fun", pending.name)
                    pending = None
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
                    else:
                        b = Block(pos, parent, "code", "lambda")
                else:
                    b = Block(pos, parent, "code", "lambda")
                if pending is not None and pending.depth == len(parens):
                    pending = None
                self.blocks.append(b)
                bi = len(self.blocks) - 1
                if b.sub == "lambda":
                    self._lambda_params(i, bi)
                frames.append([bi, [], pending])
                pending = None
                continue
            if t == "}":
                pending = None
                if len(frames) > 1:
                    bi, _, pending = frames.pop()
                    self.blocks[bi].end = pos
                continue
            if t == ";":
                if pending is not None and pending.depth == len(parens):
                    pending = None
                continue
            p = self.sig_prev(i)
            pt = self.tok(p)
            if pt in ("::", "."):
                continue
            if t in ("class", "interface", "object"):
                pending = self._class(i, frame, t)
                continue
            if t == "fun":
                if self.tok(self.sig_next(i)) == "interface":
                    continue   # fun interface
                pending = self._fun(i, frame)
                continue
            if t == "=" and pending is not None and pending.kind == "fun" and pending.depth == len(parens):
                pending.eq = True
            if t in ("val", "var", "typealias", "import", "package") and pending is not None and \
                    pending.depth == len(parens) and not (pending.kind == "class" and parens):
                pending = None
            if t in ("val", "var"):
                self._prop(i, frame, pending)
                continue
            if t == "typealias":
                self._typealias(i, frame)
                continue
            if t == "constructor" and self.tok(self.sig_next(i)) == "(":
                j = self.sig_next(i)
                self._params(j, self._stmt_range(i)[1])
                continue
            if t == "for" and self.tok(self.sig_next(i)) == "(":
                self._for_vars(i)
                continue
            if t == "catch" and self.tok(self.sig_next(i)) == "(":
                self._params(self.sig_next(i), self._stmt_range(i)[1])
                continue
        for b in self.blocks:
            if b.end is None:
                b.end = len(self.text)

    # -- 宣言の種類ごと ----------------------------------------------------------
    def _context(self, frame):
        """("top" | "member" | "local", クラスのブロックの添字)。"""
        bi = frame[0]
        if bi is None:
            return "top", None
        b = self.blocks[bi]
        if b.kind == "class":
            return "member", bi
        return "local", None

    def _in_local(self, bi):
        """ブロック bi（クラス）が関数などの中（ローカル・匿名のクラス）か。"""
        while bi is not None:
            b = self.blocks[bi]
            if b.kind == "code" or (b.cls is not None and b.cls.local):
                return True
            bi = self.blocks[bi].parent
        return False

    def _class(self, i, frame, t):
        toks = self.toks
        n = len(toks)
        parens = frame[1]
        info = ClassInfo()
        info.kw_pos = toks[i][1]
        info.header_start = self._header_start(i)
        info.mods, info.annotations = self._modifiers(i)
        info.companion = t == "object" and "companion" in info.mods
        info.interface = t == "interface"
        info.data = "data" in info.mods
        info.enum = "enum" in info.mods
        j = self.sig_next(i)
        name = None
        name_i = None
        if j < n and ident(toks[j][0]) and toks[j][0] not in ("class", "interface", "object"):
            name = bare(toks[j][0])
            name_i = j
        if info.companion and name is None:
            name = "Companion"
        info.name = name
        info.stmt_end = self._stmt_range(i)[1]
        info.local = bool(parens) or self._context(frame)[0] == "local" or \
            (frame[0] is not None and self._in_local(frame[0])) or name is None
        self.classes.append(info)
        pend = Pending("class", len(parens), name or "object", toks[i][1])
        pend.info = info
        # 継承するクラス・インターフェースの名前（ヘッダの : の後）
        k = name_i + 1 if name_i is not None else j
        if self.tok(k) == "<":
            k = self._skip_angle(k)
        while k < n:
            tk = self.tok(k)
            if tk == "@":
                k += 2
                if self.tok(k) == "(":
                    k = self._find_close(k) + 1
                continue
            if tk == "\n" or tk in VISIBILITIES or tk == "constructor":
                k += 1
                continue
            break
        if self.tok(k) == "(":
            ctor_close = self._find_close(k)
            self._ctor_params(k, ctor_close, info)
            k = ctor_close + 1
        k2 = k
        while k2 < n and toks[k2][0] == "\n":
            k2 += 1
        if self.tok(k2) == ":":
            depth = 0
            m = k2 + 1
            while m < n:
                tk = toks[m][0]
                if tk in ("(", "<", "["):
                    depth += 1
                elif tk in (")", ">", "]"):
                    depth -= 1
                elif depth == 0 and tk in ("{", ";", "where"):
                    break
                elif depth == 0 and tk == "\n":
                    if self.tok(self.sig_prev(m)) not in (",", ":") and self.tok(self.sig_next(m)) != ",":
                        break
                elif depth == 0 and ident(tk) and self.tok(m + 1) != "." and self.tok(m - 1) != "by":
                    info.supers.append(bare(tk))
                m += 1
        if name is None or info.local:
            return pend
        ctx, cbi = self._context(frame)
        kind = "class" if ctx == "top" else "nested"
        d = Decl(name, kind, toks[name_i][1] if name_i is not None else toks[i][1])
        d.mods, d.annotations = info.mods, info.annotations
        d.info = info
        d.top = ctx == "top"
        d.block = cbi
        d.stmt_end = info.stmt_end
        info.decl = d
        if name_i is not None:
            self.decl_pos.add(toks[name_i][1])
        if cbi is not None and not info.companion:
            self.blocks[cbi].cls.members.add(name)
        if not info.companion:
            self.decls.append(d)
        return pend

    def _ctor_params(self, open_i, close_i, info):
        toks = self.toks
        depth = 0
        k = open_i + 1
        while k < close_i:
            tk = toks[k][0]
            if tk in ("(", "[", "<", "{"):
                depth += 1
            elif tk in (")", "]", ">", "}"):
                depth -= 1
            elif depth == 0 and ident(tk) and self.tok(self.sig_next(k)) == ":" and \
                    self.tok(self.sig_prev(k)) not in ("val", "var"):
                prev = self.tok(self.sig_prev(k))
                if prev in ("(", ",") or prev in MODIFIERS or prev == ")" or ident(prev):
                    info.params.add(bare(tk))
                    self.decl_pos.add(toks[k][1])
            k += 1

    def _fun(self, i, frame):
        toks = self.toks
        n = len(toks)
        parens = frame[1]
        j = self.sig_next(i)
        if self.tok(j) == "<":
            j = self._skip_angle(j)
        name, name_i = None, None
        k = j
        while k < n:
            tk = toks[k][0]
            if ident(tk):
                name, name_i = bare(tk), k
                k += 1
            elif tk in (".", "?"):
                k += 1
            elif tk == "<":
                k = self._skip_angle(k)
            elif tk == "(" and name is None:
                k = self._find_close(k) + 1   # 関数型の受け取り手 (A) -> B.foo
            else:
                break
        pend = Pending("fun", len(parens), name, toks[i][1])
        if name is None:
            return pend
        self.decl_pos.add(toks[name_i][1])
        start, end = self._stmt_range(i)
        params_open = k if self.tok(k) == "(" else None
        if params_open is not None:
            self._params(params_open, end)
        ctx, cbi = self._context(frame)
        if parens:
            ctx = "local"
        mods, anns = self._modifiers(i)
        if "override" in mods:
            self.overrides.append((name, toks[name_i][1], frame[0]))
        if ctx == "local":
            b = self.blocks[frame[0]] if frame[0] is not None else None
            self.locals[name].append((toks[i][1], b.end if b is not None and b.end else len(self.text)))
            # ブロックの終わりはまだ分からない: 後で直す
            self._fix_local_end(name, frame[0])
            return pend
        d = Decl(name, "fun", toks[name_i][1])
        d.mods, d.annotations = mods, anns
        d.top = ctx == "top"
        d.block = cbi
        d.stmt_end = end
        if cbi is not None:
            self.blocks[cbi].cls.members.add(name)
            if self._in_local(cbi):
                d.local = True
        # シグネチャ: fun から本体（{ / =）の手前まで
        body = self._body_start(params_open, end) if params_open is not None else end
        d.sig = (toks[i][1], body)
        if "inline" in mods:
            d.inline_body = (body, end)
        self.decls.append(d)
        pend.decl = d
        return pend

    def _fix_local_end(self, name, bi):
        """直前に足したローカルの有効範囲を、ブロックの終わりが分かってから直せるよう、ブロックを覚える。"""
        lst = self.locals[name]
        s, _e = lst[-1]
        lst[-1] = (s, ("block", bi))

    def _body_start(self, open_i, end):
        """引数の ) の後、本体の { か = の位置（なければ文の終わり）。"""
        k = self._find_close(open_i) + 1
        depth = 0
        n = len(self.toks)
        while k < n and self.toks[k][1] < end:
            tk = self.toks[k][0]
            if tk in ("(", "<", "["):
                depth += 1
            elif tk in (")", ">", "]"):
                depth -= 1
            elif depth <= 0 and tk in ("{", "="):
                return self.toks[k][1]
            k += 1
        return end

    def _params(self, open_i, scope_end):
        """関数・コンストラクタ・catch の引数をローカルとして登録する。"""
        toks = self.toks
        close = self._find_close(open_i)
        depth = 0
        for k in range(open_i + 1, close):
            tk = toks[k][0]
            if tk in ("(", "[", "<", "{"):
                depth += 1
            elif tk in (")", "]", ">", "}"):
                depth -= 1
            elif depth == 0 and ident(tk) and self.tok(self.sig_next(k)) == ":" and \
                    self.tok(self.sig_prev(k)) not in ("val", "var"):
                self.locals[bare(tk)].append((toks[open_i][1], scope_end))
                self.decl_pos.add(toks[k][1])

    def _for_vars(self, i):
        toks = self.toks
        o = self.sig_next(i)
        close = self._find_close(o)
        _s, end = self._stmt_range(i)
        for k in range(o + 1, close):
            tk = toks[k][0]
            if tk == "in" and self.tok(k - 1) != "!":
                break
            if ident(tk) and self.tok(self.sig_next(k)) in (",", ")", "in", ":"):
                self.locals[bare(tk)].append((toks[i][1], end))
                self.decl_pos.add(toks[k][1])

    def _lambda_params(self, i, bi):
        """{ a, b -> の引数。"""
        toks = self.toks
        n = len(toks)
        names = []
        k = i + 1
        depth = 0
        while k < n and k < i + 60:
            tk = toks[k][0]
            if tk == "->" and depth == 0:
                for nm, npos in names:
                    self.locals[nm].append((toks[i][1], ("block", bi)))
                    self.decl_pos.add(npos)
                return
            if tk in ("(", "<"):
                depth += 1
            elif tk in (")", ">"):
                depth -= 1
            elif tk in ("{", "}", "=", ";") or (tk == "\n" and depth == 0 and not names):
                if tk == "\n":
                    k += 1
                    continue
                return
            elif ident(tk):
                prev = self.tok(self.sig_prev(k))
                if prev in ("{", ",", "(") and self.tok(self.sig_next(k)) in (",", "->", ":", ")"):
                    names.append((bare(tk), toks[k][1]))
            elif tk not in (",", ":", "?", ".", "*", "\n"):
                return
            k += 1

    def _prop(self, i, frame, pending):
        toks = self.toks
        n = len(toks)
        parens = frame[1]
        mods, anns = self._modifiers(i)
        ctor_info = None
        if parens:
            if pending is not None and pending.kind == "class" and pending.depth == len(parens) - 1 and \
                    parens[-1][0] == "(":
                ctor_info = pending.info
                ctx, cbi = "ctor", None
            else:
                ctx, cbi = "local", None
        else:
            ctx, cbi = self._context(frame)
        j = self.sig_next(i)
        if self.tok(j) == "<":
            j = self._skip_angle(j)
        names = []
        if self.tok(j) == "(":
            close = self._find_close(j)
            names = [(bare(toks[k][0]), k) for k in range(j + 1, close)
                     if ident(toks[k][0]) and self.tok(self.sig_prev(k)) in ("(", ",")]
            j = close + 1
        elif j < n and ident(toks[j][0]):
            name_i = j
            j += 1
            if self.tok(j) == "<":
                k = self._skip_angle(j)
                if self.tok(k) in (".", "?."):
                    j = k
            while self.tok(j) in (".", "?."):
                j += 1
                if ident(self.tok(j)):
                    name_i = j
                    j += 1
                if self.tok(j) == "<":
                    j = self._skip_angle(j)
            names = [(bare(toks[name_i][0]), name_i)]
        if not names:
            return
        for _nm, k in names:
            self.decl_pos.add(toks[k][1])
        start, end = self._stmt_range(i)
        if ctx == "local":
            bi = frame[0]
            for nm, k in names:
                self.locals[nm].append((toks[k][1], ("block", bi) if bi is not None else len(self.text)))
            return
        if "override" in mods:
            for nm, k in names:
                self.overrides.append((nm, toks[k][1], cbi if ctx != "ctor" else ctor_info))
        name, name_i = names[0]
        kind = "const" if "const" in mods else "prop"
        d = Decl(name, kind, toks[name_i][1])
        d.mods, d.annotations = mods, anns
        d.top = ctx == "top"
        d.block = cbi
        d.ctor_of = ctor_info
        d.stmt_end = end
        if ctor_info is not None:
            ctor_info.members.add(name)
            d.local = ctor_info.local
        elif cbi is not None:
            self.blocks[cbi].cls.members.add(name)
            if self._in_local(cbi):
                d.local = True
        # シグネチャ（型の注釈）: 名前から = / by / 文の終わりまで
        k = name_i + 1
        if self.tok(k) == ":":
            k = self._skip_type(k + 1)
        d.sig = (toks[name_i][1], self.pos_of(k))
        self.decls.append(d)

    def _typealias(self, i, frame):
        toks = self.toks
        j = self.sig_next(i)
        if not ident(self.tok(j)):
            return
        name = bare(toks[j][0])
        self.decl_pos.add(toks[j][1])
        ctx, cbi = self._context(frame)
        if ctx != "top":
            return
        d = Decl(name, "typealias", toks[j][1])
        d.mods, d.annotations = self._modifiers(i)
        d.top = True
        d.block = None
        start, end = self._stmt_range(i)
        d.stmt_end = end
        d.sig = (toks[i][1], end)
        self.decls.append(d)

    # -- 字句の補助 ----------------------------------------------------------------
    def _header_start(self, i):
        """キーワードの宣言の始まり。その行と、すぐ上に続くアノテーションの行を含める。"""
        li = bisect.bisect_right(self.line_starts, self.toks[i][1]) - 1
        while li > 0:
            prev = self.text[self.line_starts[li - 1]:self.line_starts[li]].strip()
            if not prev.startswith("@"):
                break
            li -= 1
        return self.line_starts[li]

    def _stmt_range(self, i):
        """トークン i から始まる宣言の (開始位置, 終了位置)。本体の { } を含む。"""
        k = self._statement_end(i)
        return self.toks[i][1], self.pos_of(k)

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
            elif t in ("{", "}", ";", "=") and depth <= 1:
                return j
            j += 1
        return j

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
        """キーワードの前の修飾子とアノテーション。"""
        mods, anns = set(), []
        k = i - 1
        while k >= 0:
            t = self.toks[k][0]
            if t == "\n":
                p = self.sig_prev(k)
                pt = self.tok(p)
                if (pt == ")" and self._annotation_paren(p)) or (ident(pt) and self._annotation_at(p)) or \
                        (pt in MODIFIERS and self._only_modifiers_line(p)):
                    k -= 1
                    continue
                break
            if t in MODIFIERS:
                mods.add(t)
                k -= 1
                continue
            if t == ")":
                o = self._open_of(k)
                if o is not None and ident(self.tok(o - 1)) and self._annotation_at(o - 1):
                    anns.append(bare(self.tok(o - 1)))
                    k = self._annotation_start(o - 1) - 1
                    continue
                break
            if ident(t) and self._annotation_at(k):
                anns.append(bare(t))
                k = self._annotation_start(k) - 1
                continue
            break
        return mods, anns

    def _only_modifiers_line(self, p):
        """トークン p の行が、修飾子だけでできているか。"""
        while p >= 0 and self.toks[p][0] != "\n":
            if self.toks[p][0] not in MODIFIERS:
                return False
            p -= 1
        return True

    def _annotation_paren(self, k):
        o = self._open_of(k)
        return o is not None and ident(self.tok(o - 1)) and self._annotation_at(o - 1)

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

    def _statement_end(self, j):
        """j から始まる文の終わり（文の区切りの改行のトークンの添字）。"""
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
                if depth == 0 and t == "}":
                    q = self.sig_next(k)
                    if self.tok(q) not in CONTINUE_NEXT and self.tok(q) not in ("else", "catch", "finally"):
                        return min(k + 1, n)
            elif t == ";" and depth == 0:
                return k
            elif t == "\n" and depth == 0:
                p = self.sig_prev(k)
                q = self.sig_next(k)
                if k == j or (self.tok(p) not in CONTINUE_PREV and self.tok(q) not in CONTINUE_NEXT
                              and self.tok(q) != "{"):
                    return k
            k += 1
        return n

    # -- 後処理 ------------------------------------------------------------------
    def finish(self):
        """ブロックの終わりが分かってから、ローカルの有効範囲と宣言の範囲を決める。"""
        for name, lst in self.locals.items():
            fixed = []
            for s, e in lst:
                if isinstance(e, tuple):
                    bi = e[1]
                    e = self.blocks[bi].end if bi is not None else len(self.text)
                fixed.append((s, e))
            self.locals[name] = fixed
        for info in self.classes:
            info.stmt_end = self.blocks[info.block].end + 1 if info.block is not None else info.stmt_end
        for d in self.decls:
            if d.kind in ("class", "nested"):
                info = d.info
                d.own = (info.header_start, info.stmt_end)
                d.sig = (d.pos, info.body_start if info.body_start is not None else info.stmt_end)
            else:
                d.own = (d.pos, d.stmt_end)
            d.scope = self.scope_of(d)
            d.line, d.col = self.line_col(d.pos)

    def class_range(self, info):
        return info.header_start, info.stmt_end

    def scope_of(self, d):
        """private にしたときに見える範囲（クラスの中か、ファイルの中）。"""
        if d.top:
            return 0, len(self.text)
        if d.ctor_of is not None:
            return self.class_range(d.ctor_of)
        info = self.blocks[d.block].cls
        if info.companion:
            # コンパニオンオブジェクトの private のメンバーは、外側のクラスから使える
            parent = self.blocks[d.block].parent
            if parent is not None and self.blocks[parent].kind == "class":
                return self.class_range(self.blocks[parent].cls)
        return self.class_range(info)

    def chain(self, bi):
        while bi is not None:
            yield bi
            bi = self.blocks[bi].parent

    def container(self, d):
        if d.ctor_of is not None:
            outer = self.container_block(self.blocks[d.ctor_of.block].parent) if d.ctor_of.block is not None \
                else ""
            return ".".join(x for x in (outer, d.ctor_of.name) if x)
        return self.container_block(d.block)

    def container_block(self, bi):
        names = [self.blocks[b].name for b in self.chain(bi)
                 if self.blocks[b].sub in ("class", "fun", "init", "accessor") and self.blocks[b].name]
        return ".".join(reversed(names))

    def enclosing_classes(self, d):
        """宣言を囲むクラスの ClassInfo（内側から）。"""
        out = []
        if d.ctor_of is not None:
            out.append(d.ctor_of)
            bi = self.blocks[d.ctor_of.block].parent if d.ctor_of.block is not None else None
        else:
            bi = d.block
        for b in self.chain(bi):
            if self.blocks[b].kind == "class" and self.blocks[b].cls is not None:
                out.append(self.blocks[b].cls)
        return out


# ---------------------------------------------------------------------------
# 参照（名前の出現）を集める: 2 回目の走査
# ---------------------------------------------------------------------------
class Occ:
    __slots__ = ("pos", "qual", "q", "chain", "block", "imp", "local", "bound")

    def __init__(self, pos, qual, q, chain, block, imp):
        self.pos, self.qual, self.q, self.chain, self.block, self.imp = pos, qual, q, chain, block, imp
        self.local = False   # ローカル変数・引数に結び付く（Project.bind_occurrences で決める）
        self.bound = None    # 結び付くメンバーを持つ、いちばん内側のクラスのブロック


def collect_occurrences(kf, names):
    """名前の集合 names に入る識別子の出現を集める。{名前: [Occ]}。"""
    toks = tokenize(kf.text)
    out = defaultdict(list)
    stack = []          # ("{", ブロックの添字) / ("(", None) / ("[", None)
    block_count = 0
    n = len(toks)

    def sig_prev(i):
        i -= 1
        while i >= 0 and toks[i][0] == "\n":
            i -= 1
        return i

    def sig_next(i):
        i += 1
        while i < n and toks[i][0] == "\n":
            i += 1
        return i

    def tk(i):
        return toks[i][0] if 0 <= i < n else ""

    def cur_block():
        for c, b in reversed(stack):
            if c == "{":
                return b
        return None

    pk_s, pk_e = kf.package_span
    spans = kf.import_spans
    for i, (t, pos) in enumerate(toks):
        if t == "{":
            stack.append(("{", block_count))
            block_count += 1
            continue
        if t == "}":
            while stack:
                c, _b = stack.pop()
                if c == "{":
                    break
            continue
        if t in ("(", "["):
            stack.append((t, None))
            continue
        if t in (")", "]"):
            if stack and stack[-1][0] == ("(" if t == ")" else "["):
                stack.pop()
            continue
        if not ident(t):
            continue
        name = bare(t)
        if name not in names or pos in kf.decl_pos:
            continue
        if pk_s <= pos < pk_e:
            continue
        nx = tk(sig_next(i))
        if nx == ":":
            continue   # 引数・プロパティの宣言（name: Type）
        p = sig_prev(i)
        pt = tk(p)
        if nx == "=" and stack and stack[-1][0] == "(" and pt in ("(", ","):
            continue   # 名前付き引数 f(name = 1)
        imp = any(a <= pos < b for a, b in spans) if spans and pos < spans[-1][1] else False
        qual, q, chain = "none", None, None
        if pt in (".", "?.", "::"):
            qp = sig_prev(p)
            qt = tk(qp)
            if qt in ("this", "super"):
                qual = "this"
            elif ident(qt) and tk(qp - 1) == "@" and tk(qp - 2) in ("this", "super"):
                qual = "this"
            elif ident(qt):
                qual = "other"
                q = bare(qt)
                parts = [q]
                k = qp
                while tk(k - 1) == "." and ident(tk(k - 2)):
                    k -= 2
                    parts.append(bare(tk(k)))
                chain = ".".join(reversed(parts))
            elif pt == "::":
                qual = "none"   # ::name（呼び出し可能参照）
            else:
                qual = "other"
        out[name].append(Occ(pos, qual, q, chain, cur_block(), imp))
    return out


# ---------------------------------------------------------------------------
# プロジェクトの走査
# ---------------------------------------------------------------------------
def file_kind(rel):
    if rel.endswith(".kt"):
        return "kotlin"
    if rel.endswith(".java"):
        return "java"
    if rel.endswith(".xml") and (re.search(r"(^|/)res/[^/]+/", rel) or rel.endswith("AndroidManifest.xml")):
        return "xml"
    return None


def find_files(root, excludes, index):
    """[(絶対パス, 相対パス, 種類, [SourceLocation, ...])]。テストのファイルも含める（参照の探索に使う）。"""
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


def xml_names(raw):
    """XML の中の、Kotlin の宣言を指しうる名前。要素名（独自のビュー）、属性の値（クラス名・onClick・
    データバインディングの式）、データバインディングの式を持つ独自の属性の名前（setter を呼ぶ）。
    リソースの参照（@string/... など）は除く。"""
    text = XML_COMMENT_RE.sub(" ", raw)
    names = set()
    for m in XML_TAG_RE.finditer(text):
        tag = m.group(1)
        if "." in tag:
            names.update(WORD_RE.findall(tag))
        for am in XML_ATTR_RE.finditer(m.group(2)):
            attr, val = am.group(1), am.group(2)[1:-1].strip()
            binding = val.startswith("@{") or val.startswith("@={")
            if binding:
                names.update(WORD_RE.findall(val[2:]))
                prefix, _, local = attr.rpartition(":")
                if prefix not in ("android", "tools", "xmlns") and local:
                    names.add(local)
                continue
            if attr.startswith("xmlns") or val.startswith("@") or val.startswith("?"):
                continue
            if re.match(r"^[\w.$]+$", val):
                names.update(WORD_RE.findall(val))
    return names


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


def java_names(d):
    """Java から見たときの名前。プロパティは getter / setter（isOpen → isOpen / setOpen）。"""
    name = d.name
    if d.kind != "prop":
        return [name]
    cap = name[:1].upper() + name[1:]
    out = [name, "get" + cap, "set" + cap]
    if re.match(r"is[A-Z]", name):
        out.append("set" + name[2:])
    return out


def parse_ignores(raw):
    lines = set()
    for idx, line in enumerate(raw.split("\n"), 1):
        if "visibility:ignore" not in line:
            continue
        for m in IGNORE_RE.finditer(line):
            lines.add(idx + 1 if m.group(1) else idx)
    return lines


def eff_vis(vis_list):
    """囲むものを含めた実際の可視性（いちばん狭いもの）。"""
    if "private" in vis_list:
        return "private"
    if "internal" in vis_list:
        return "internal"
    if "protected" in vis_list:
        return "protected"
    return "public"


def vis_of(mods):
    return next((v for v in VISIBILITIES if v in mods), "public")


# ---------------------------------------------------------------------------
# 判定
# ---------------------------------------------------------------------------
class SrcFile:
    __slots__ = ("rel", "kind", "mask", "test", "module", "pkg", "imports", "kf", "names", "raw")

    def __init__(self, rel, kind, mask, test, module):
        self.rel, self.kind, self.mask, self.test, self.module = rel, kind, mask, test, module
        self.pkg = ""
        self.imports = []
        self.kf = None
        self.names = None
        self.raw = None


class Project:
    def __init__(self):
        self.reflection = None                       # android_reflection.ReflectionIndex
        self.files = []                              # [SrcFile]
        self.occ = defaultdict(list)                 # 名前 → [(ファイルの添字, Occ)]
        self.occ_in_file = {}                        # (名前, ファイルの添字) → [Occ]
        self.occ_free = {}                           # 名前 → [(ファイルの添字, Occ)] ほかのファイルから数えうるもの
        self.other_names = defaultdict(list)         # 名前 → [ファイルの添字]（Java・XML）
        self.overrides = defaultdict(list)           # 名前 → [(ファイルの添字, 位置)]
        self.class_members = defaultdict(set)        # クラス名 → そのクラス（とコンパニオン）のメンバー名
        self.bind = {}                               # (ファイル, ブロック) → 結び付けに使うメンバー名

    def prepare(self):
        """クラスのメンバー名の索引（コンパニオンのメンバーは外側のクラスのものとしても扱う）。"""
        for fi, f in enumerate(self.files):
            kf = f.kf
            if kf is None:
                continue
            for bi, b in enumerate(kf.blocks):
                if b.kind != "class" or b.cls is None:
                    continue
                names = set(b.cls.members) | b.cls.params
                self.bind[(fi, bi)] = names
            for bi, b in enumerate(kf.blocks):
                if b.kind == "class" and b.cls is not None and b.cls.companion and b.parent is not None and \
                        (fi, b.parent) in self.bind:
                    self.bind[(fi, b.parent)] |= b.cls.members
            for bi, b in enumerate(kf.blocks):
                if b.kind == "class" and b.cls is not None and b.cls.name:
                    self.class_members[b.cls.name] |= self.bind[(fi, bi)]

    def bind_occurrences(self):
        """出現ごとに、ローカル変数・引数に結び付くか、どのクラスのメンバーに結び付くかを 1 回だけ求める。
        同じ名前の宣言が多くても、宣言ごとに求め直さないようにする。"""
        for name, occs in self.occ.items():
            for gi, o in occs:
                kf = self.files[gi].kf
                if o.qual == "none":
                    o.local = any(a <= o.pos < b for a, b in kf.locals.get(name, ()))
                if o.qual in ("none", "this"):
                    for b in kf.chain(o.block):
                        if kf.blocks[b].kind == "class" and name in self.bind.get((gi, b), ()):
                            o.bound = b
                            break
                self.occ_in_file.setdefault((name, gi), []).append(o)
            # ほかのファイルの宣言から見て、ローカル・そのファイルのクラスのメンバーに結び付く出現は数えない
            self.occ_free[name] = [(gi, o) for gi, o in occs if not o.local and o.bound is None]


def owner_names(kf, d):
    """修飾の名前がこれならこの宣言を指す（クラス名・コンパニオンの外側のクラス名）。"""
    names = set()
    if d.ctor_of is not None:
        names.add(d.ctor_of.name)
        return names
    if d.block is None:
        return names
    info = kf.blocks[d.block].cls
    names.add(info.name)
    if info.companion:
        names.add("Companion")
        parent = kf.blocks[d.block].parent
        if parent is not None and kf.blocks[parent].cls is not None:
            names.add(kf.blocks[parent].cls.name)
    return names


def owner_block(kf, d):
    if d.ctor_of is not None:
        return d.ctor_of.block
    return d.block


def top_visible(d_pkg, d_name, f, o=None):
    """トップレベルの宣言（パッケージ d_pkg）が、ファイル f から名前で見えるか（同じパッケージか import）。"""
    if not d_pkg or f.pkg == d_pkg:
        return True
    if o is not None and (o.imp or o.chain == d_pkg):
        return o.chain == d_pkg
    if f.kind == "java":
        return any(imp == d_pkg + ".*" or imp.startswith(d_pkg + ".") for imp in f.imports)
    return (d_pkg + "." + d_name) in f.imports or (d_pkg + ".*") in f.imports


def find_refs(project, fi, d, stop=None):
    """宣言 d への参照。(クラス／ファイルの中の位置のリスト, 外の参照 [(ファイルの添字, 位置, テストか)])。
    stop(外の参照) が真を返したら、そこで探すのをやめる（出さない宣言の件数は数えない）。"""
    f = project.files[fi]
    kf = f.kf
    obi = -1 if d.top else owner_block(kf, d)
    onames = owner_names(kf, d)
    inside = []
    outside = []

    def add(entry):
        outside.append(entry)
        return stop is not None and stop(entry)

    same = [(fi, o) for o in project.occ_in_file.get((d.name, fi), ())]
    n_same = len(same)
    for k, (gi, o) in enumerate(itertools.chain(same, project.occ_free.get(d.name, ()))):
        if k >= n_same and gi == fi:
            continue   # 同じファイルの出現は same で見た
        if o.local:
            continue   # ローカル変数・引数
        g = project.files[gi]
        if not coexist(f.mask, g.mask):
            continue
        if gi == fi:
            if d.kind in ("class", "nested", "fun") and d.own[0] <= o.pos < d.own[1]:
                continue   # 自分の中（再帰・自分のクラス名）
            if d.scope[0] <= o.pos < d.scope[1]:
                inside.append(o.pos)
                continue
        if d.top and not top_visible(f.pkg, d.name, g, o):
            continue
        if o.qual == "other" and o.q and o.q not in onames and o.q[:1].isupper() and \
                d.name in project.class_members.get(o.q, ()):
            continue   # Other.name: 同じ名前のメンバーを持つ別のクラス
        if o.bound is not None and not (gi == fi and o.bound == obi):
            continue   # 同じ名前のメンバーを持つ別のクラスの中
        if add((gi, o.pos, g.test)):
            return inside, outside
    if "open" in d.mods:
        for gi, pos in project.overrides.get(d.name, ()):
            g = project.files[gi]
            if (gi, pos) == (fi, d.pos) or not coexist(f.mask, g.mask):
                continue
            if gi == fi and d.scope[0] <= pos < d.scope[1]:
                continue
            if add((gi, pos, g.test)):
                return inside, outside
    for jn in java_names(d):
        for gi in project.other_names.get(jn, ()):
            g = project.files[gi]
            if not coexist(f.mask, g.mask):
                continue
            if g.kind == "java" and d.top and not top_visible(f.pkg, d.name, g):
                continue
            if g.kind == "xml" and jn != d.name:
                continue
            if add((gi, None, g.test)):
                return inside, outside
    return inside, outside


def effective(kf, d):
    """囲むクラスを含めた実際の可視性（キャッシュする）。"""
    if d.eff is None:
        d.eff = eff_vis([vis_of(d.mods)] + [vis_of(c.mods) for c in kf.enclosing_classes(d)])
    return d.eff


def usage_flags(project, fi, d, inside, outside, suggest):
    """狭めると壊れる使われ方: 広い宣言のシグネチャ（型・引数・戻り値・継承）や公開の inline 関数の本体。"""
    wider = ("internal", "protected", "public") if suggest == "private" else ("protected", "public")
    groups = defaultdict(list)
    groups[fi].extend(inside)
    if suggest == "internal":
        for gi, pos, _t in outside:
            if pos is not None and project.files[gi].kf is not None:
                groups[gi].append(pos)
    exposed, inline_used = set(), set()
    typeish = d.kind in ("class", "nested", "typealias")
    for gi, poss in groups.items():
        kf = project.files[gi].kf
        for od in kf.decls:
            if od is d or od.local or effective(kf, od) not in wider:
                continue
            if gi == fi and d.own[0] <= od.pos < d.own[1]:
                continue   # 自分のメンバー（一緒に狭まる）
            for pos in poss:
                if typeish and od.sig and od.sig[0] <= pos < od.sig[1]:
                    exposed.add(od.name)
                    break
                if od.inline_body and od.inline_body[0] <= pos < od.inline_body[1]:
                    inline_used.add(od.name)
                    break
    flags = []
    if exposed:
        flags.append("%s より広い宣言のシグネチャ（型・引数・戻り値・継承）で使われている: %s"
                     % (suggest, ", ".join(sorted(exposed))))
    if inline_used:
        flags.append("公開の inline 関数の本体で使われている: %s" % ", ".join(sorted(inline_used)))
    return flags


def reflection_flags(reflection, owner, d):
    """リフレクションで使われる可能性。const は値が埋め込まれ、typealias は実行時にないので調べない。"""
    if d.kind in ("const", "typealias"):
        return []
    if d.kind in ("class", "nested"):
        return reflection.class_reasons(d.name) + reflection.name_reasons(d.name, "class")
    flags = []
    if owner is not None and not owner.companion:
        flags += reflection.class_reasons(owner.name, function=d.kind == "fun")
    return flags + reflection.name_reasons(d.name, d.kind)


def judge(project, fi, d, opts):
    """宣言 d の判定。対象外なら d.skip に理由、対象なら d.status・d.suggest・d.reasons。"""
    f = project.files[fi]
    kf = f.kf
    mods = d.mods
    enclosing = kf.enclosing_classes(d)
    owner = enclosing[0] if enclosing else None
    vis = vis_of(mods)
    eff = effective(kf, d)
    if vis == "private":
        d.skip = "すでに private"
    elif d.local:
        d.skip = "ローカル・匿名のクラスのメンバー"
    elif "override" in mods:
        d.skip = "override"
    elif mods & {"abstract", "expect", "actual", "external"}:
        d.skip = "abstract / expect / actual / external"
    elif owner is not None and owner.interface and d.kind != "nested":
        d.skip = "interface のメンバー"
    elif d.kind == "fun" and "operator" in mods:
        d.skip = "operator（記号で呼ばれるため参照を探せない）"
    elif d.kind == "fun" and d.top and d.name == "main":
        d.skip = "main 関数"
    elif eff == "private":
        d.skip = "private のクラスの中"
    elif set(d.annotations) & TEST_ANNOTATIONS:
        d.skip = "テストランナーが使う（@Test など）"
    elif d.kind in ("class", "nested") and d.info.block is not None and any(
            set(od.annotations) & TEST_ANNOTATIONS and owner_block(kf, od) == d.info.block for od in kf.decls):
        d.skip = "テストランナーが使う（@Test など）"
    if d.skip:
        return
    internal_possible = vis == "public" and eff == "public" and opts.get("multi_module")

    def stop(entry):
        # 本番のコードからの外の参照が見つかれば、private にはできない（internal の候補なら、別のモジュールのとき）
        return not entry[2] and (not internal_possible or project.files[entry[0]].module != f.module)
    inside, outside = find_refs(project, fi, d, stop)
    out_main = [r for r in outside if not r[2]]
    d.refs = (inside, outside)
    if not inside and not outside:
        status, suggest = "unused", "private"
    elif not outside:
        status, suggest = "private", "private"
    elif not out_main:
        if "VisibleForTesting" in d.annotations:
            d.skip = "@VisibleForTesting（テストのために公開）"
            return
        status, suggest = "test", "private"
    elif internal_possible and all(project.files[gi].module == f.module for gi, _p, _t in outside):
        if not opts.get("suggest_internal"):
            d.skip = SKIP_INTERNAL
            return
        status, suggest = "internal", "internal"
    else:
        d.skip = "クラス・ファイルの外から参照あり"
        return
    flags = []
    anns = [a for a in d.annotations if a not in HARMLESS_ANNOTATIONS]
    if anns:
        flags.append("アノテーション: " + ", ".join("@" + a for a in anns))
    if "open" in mods and d.kind not in ("class", "nested"):
        flags.append("open（サブクラスでの上書き・ほかのプロジェクトからの利用を確かめる）")
    if d.ctor_of is not None and d.ctor_of.data:
        flags.append("data class のコンストラクタのプロパティ（分解宣言 val (a, b) = … や copy から使われることがある）")
    if owner is not None and d.kind != "nested":
        cls_anns = sorted(set(owner.annotations) & ar.CLASS_ANNOTATIONS)
        if cls_anns:
            flags.append("クラスのアノテーション: %s（ライブラリがリフレクションで使うことがある）"
                         % ", ".join("@" + a for a in cls_anns))
        if any(s in ("RealmObject", "RealmModel") for s in owner.supers):
            flags.append("Realm のモデル（Realm はプロパティをリフレクションで使う）")
    if d.kind in ("class", "nested") and suggest == "private":
        supers = [s for s in d.info.supers if s.endswith(ar.FRAMEWORK_SUFFIXES) or project.reflection.is_framework(s)]
        if supers:
            flags.append("Android のフレームワークがインスタンスを作るクラス（%s を継承）。"
                         "フレームワークから使えるよう public（または internal）のままにする" % ", ".join(supers))
    hints = reflection_flags(project.reflection, owner, d)
    if status not in ("unused", "test"):
        flags += hints
        hints = []   # 「参照が見つからない」「テストからのみ参照」は、区分を変えずに理由だけを付ける
    flags += usage_flags(project, fi, d, inside, outside, suggest)
    d.status = "review" if flags else status
    d.suggest = suggest
    d.reasons = flags + hints
    d.container = kf.container(d)
    d.vis = vis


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


def run_scan(root, include_tests=False, excludes=(), verbose=True, variant=None, suggest_internal=False,
             ignore_reflection=()):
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
    counts = Counter()
    locs_of = []
    for n, (path, rel, kind, locs) in enumerate(files, 1):
        counts[kind] += 1
        raw = read_text(path)
        sf = SrcFile(rel, kind, mask_of(locs), any(loc.is_test for loc in locs),
                     module_name(av_modules, locs[0].module, root))
        fi = len(project.files)
        project.files.append(sf)
        locs_of.append(locs)
        if kind != "xml":
            reflection.add_source(rel, raw, java=kind == "java", test=all(loc.is_test for loc in locs))
        if kind == "kotlin":
            kf = KotlinFile(clean_source(raw))
            kf.finish()
            sf.kf, sf.pkg, sf.imports, sf.raw = kf, kf.pkg, kf.imports, raw
            for name, pos, _b in kf.overrides:
                project.overrides[name].append((fi, pos))
        elif kind == "java":
            text = clean_source(raw)
            m = PACKAGE_RE.search(text)
            sf.pkg = m.group(1) if m else ""
            sf.imports = [mm.group(1) for mm in IMPORT_RE.finditer(text)]
            for name in set(WORD_RE.findall(text)):
                project.other_names[name].append(fi)
        else:
            for name in xml_names(raw):
                project.other_names[name].append(fi)
        if verbose and n % 500 == 0:
            print("  %d / %d ファイル..." % (n, len(files)), file=sys.stderr)
    reflection.finish()
    warnings += reflection.warnings
    # 2 回目の走査: 宣言の名前の出現を集める
    decl_names = set()
    for sf in project.files:
        if sf.kf is not None:
            decl_names.update(d.name for d in sf.kf.decls)
    for fi, sf in enumerate(project.files):
        if sf.kf is None:
            continue
        for name, occs in collect_occurrences(sf.kf, decl_names).items():
            project.occ[name].extend((fi, o) for o in occs)
    project.prepare()
    project.bind_occurrences()
    src_modules = {sf.module for sf in project.files if sf.kind in ("kotlin", "java")}
    multi = len(src_modules) >= 2
    if suggest_internal and not multi:
        warnings.append("モジュールが 1 つのため、internal の提案はしません（--suggest-internal は"
                        "モジュールが 2 つ以上のときだけ使います）")
    opts = {"multi_module": multi, "suggest_internal": suggest_internal and multi}

    sel = None
    if variant:
        sel = [v[0] for v in variants].index(variant)
    modules = sorted({sf.module for sf in project.files if sf.kind == "kotlin"})
    module_index = {m: i for i, m in enumerate(modules)}
    file_rows, findings = [], []
    suppressed = 0
    skipped = Counter()
    outside_places = set()
    scanned = 0
    row_of = {}
    for fi, sf in enumerate(project.files):
        if sf.kf is None:
            continue
        if not include_tests and sf.test:
            continue
        if sel is not None and not (sf.mask >> sel & 1):
            continue
        scanned += 1
        locs = locs_of[fi]
        row_i = len(file_rows)
        row_of[fi] = row_i
        file_rows.append({"p": sf.rel, "m": module_index[sf.module], "s": locs[0].label,
                          "v": None if sel is not None else mask_list(sf.mask, all_mask, nv),
                          "vl": "" if sel is not None else mask_label(sf.mask, all_mask, variants)})
        if not sf.mask:
            outside_places.add("%s/%s" % (sf.module, locs[0].label))
        ignores = parse_ignores(sf.raw)
        raw_lines = sf.raw.split("\n")
        kf = sf.kf
        for d in kf.decls:
            judge(project, fi, d, opts)
            if d.skip:
                skipped[d.skip] += 1
                continue
            if d.line in ignores:
                suppressed += 1
                continue
            code, col = make_snippet(raw_lines[d.line - 1], d.col)
            inside, outside = d.refs
            samples = []
            for gi, pos, test in outside[:SAMPLE_REFS]:
                g = project.files[gi]
                line = g.kf.line_col(pos)[0] if pos is not None and g.kf is not None else None
                samples.append(g.rel + (":%d" % line if line else ""))
            findings.append({
                "f": row_i, "line": d.line, "col": col, "name": d.name, "kind": d.kind, "vis": d.vis,
                "status": d.status, "suggest": d.suggest, "reasons": d.reasons,
                "container": d.container, "code": code,
                "nin": len(inside), "ntest": sum(1 for r in outside if r[2]),
                "nout": sum(1 for r in outside if not r[2]), "where": samples, "column": d.col + 1,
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
            "kotlinFiles": counts["kotlin"], "javaFiles": counts["java"], "xmlFiles": counts["xml"],
            "outsideFiles": len(outside_files),
            "outsideFindings": sum(1 for f in findings if f["f"] in outside_files),
            "includeTests": include_tests,
            "suggestInternal": bool(opts["suggest_internal"]),
            "multiModule": multi,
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
        "files": file_rows,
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
            "includeTests": meta.get("includeTests"), "suggestInternal": meta.get("suggestInternal"),
            "ignoreReflection": meta.get("ignoreReflection")}


def compare(data):
    """(解消した件数, 新しい件数, 注意)。"""
    base = data.get("baseline")
    if not base:
        return None
    files = data["files"]
    cur = {finding_key(files[f["f"]]["p"], f) for f in data["findings"] if files[f["f"]]["v"] != []}
    prev = set(base["keys"])
    notes = []
    meta = data["meta"]
    if base.get("variant") != meta.get("variant"):
        notes.append("前回と解析したバリアントが異なります（前回: %s / 今回: %s）"
                     % (base.get("variant") or "すべて", meta.get("variant") or "すべて"))
    if base.get("ignoreReflection") is None:
        notes.append("前回は、リフレクションの可能性を調べない以前の版の結果です（「要確認」が増えることがあります）")
    elif base["ignoreReflection"] != meta.get("ignoreReflection"):
        notes.append("前回とリフレクションの手がかりの指定が異なります（--ignore-reflection）")
    if base.get("includeTests") != meta.get("includeTests"):
        notes.append("前回とテストの扱いが異なります（--include-tests）")
    if bool(base.get("suggestInternal")) != bool(meta.get("suggestInternal")):
        notes.append("前回と internal の提案の有無が異なります（--suggest-internal）")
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
            ("suggest", f["suggest"]), ("module", modules[fl["m"]]), ("sourceSet", fl["s"]), ("file", fl["p"]),
            ("line", f["line"]), ("container", f["container"]), ("code", f["code"]),
            ("reasons", " / ".join(f["reasons"])), ("insideRefs", f["nin"]), ("testRefs", f["ntest"]),
            ("outsideRefs", f["nout"]), ("refSamples", " ".join(f["where"])), ("variants", fl["vl"]),
            ("in", None if fl["v"] is None else [names[i] for i in fl["v"]]),
            ("column", f["column"]),
        ])


CSV_COLUMNS = ["status", "kind", "name", "visibility", "suggest", "module", "sourceSet", "file", "line",
               "container", "code", "reasons", "insideRefs", "testRefs", "outsideRefs", "refSamples", "variants"]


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
        print("バリアント: %s（このバリアントに入るファイルだけを表示。参照はすべてのバリアントで探す）"
              % meta["variant"], file=out)
    c = meta["counts"]
    base = data.get("baseline")
    shown = [s for s in STATUSES if s != "internal" or meta.get("suggestInternal")]

    def delta(s):
        if not base:
            return ""
        d = c[s] - base["counts"].get(s, 0)
        return " (%+d)" % d if d else " (±0)"
    print("判定別: " + " / ".join("%s %d%s" % (STATUS_LABELS[s], c[s], delta(s)) for s in shown), file=out)
    print("種類別: " + " / ".join("%s %d" % (KIND_LABELS[k], meta["kindCounts"][k]) for k in KINDS), file=out)
    if meta.get("outsideFindings"):
        print("%s: %d 件（どのバリアントにも入らない場所。上の件数には含めていません）"
              % (OUTSIDE_LABEL, meta["outsideFindings"]), file=out)
    if meta.get("suppressed"):
        print("visibility:ignore で除外: %d 件" % meta["suppressed"], file=out)
    n_internal = meta["skipped"].get(SKIP_INTERNAL)
    if n_internal:
        print("モジュールの中だけで参照されている宣言: %d 件（--suggest-internal で internal の提案を表示）"
              % n_internal, file=out)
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
        description="Kotlin の宣言のうち、可視性を狭められるもの（private にできるもの）を検出し、"
                    "HTML / CSV / JSON で出力します。")
    ap.add_argument("project", help="Android プロジェクトのルートディレクトリ")
    ap.add_argument("-o", "--output", default="visibility.html", help="出力 HTML（既定: visibility.html）")
    ap.add_argument("--csv", help="検出結果を CSV でも出力する場合のパス")
    ap.add_argument("--json", help="検出結果を JSON でも出力する場合のパス（--compare の入力に使えます）")
    ap.add_argument("--compare", metavar="JSON", help="前回の --json の出力と比べて、増減を表示する")
    ap.add_argument("--include-tests", action="store_true",
                    help="src/test, src/androidTest などテスト用のソースセットの宣言も検出する"
                         "（既定は検出しない。テストからの参照は、指定しなくても数える）")
    ap.add_argument("--suggest-internal", action="store_true",
                    help="モジュールの中だけで参照されている public の宣言に「internal にできる」を出す"
                         "（モジュールが 2 つ以上あるときだけ）")
    ap.add_argument("--exclude", action="append", default=[], metavar="GLOB",
                    help="除外するパス（ルートからの相対, glob）。複数指定可。除外したファイルの参照は探さない")
    ap.add_argument("--ignore-reflection", action="append", default=[], choices=list(ar.KINDS) + ["all"], metavar="KIND",
                    help="リフレクションの可能性の手がかりのうち、使わないもの（string: 同じ名前の文字列 / class: ::class / "
                         "model: JSON などのモデル / keep: -keep ルール / all: すべて）。複数指定可")
    ap.add_argument("--variant", metavar="NAME",
                    help="このビルドバリアント（例: freeDebug）に入るファイルの検出だけを表示する"
                         "（参照は常にすべてのバリアントで探す）")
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
                        variant=args.variant, suggest_internal=args.suggest_internal,
                        ignore_reflection=args.ignore_reflection)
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
