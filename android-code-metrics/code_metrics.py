#!/usr/bin/env python3
"""
android-code-metrics: Android プロジェクトの Kotlin / Java コードの規模と複雑さを計測し、
ローカルで開ける単一 HTML（と CSV / JSON）で可視化する静的解析ツール。

- Python 3.8+ 標準ライブラリのみで動作（追加インストール不要・ネットワーク通信なし）
- ファイルごと: 行数（コード・コメント・空行）
- 関数ごと: コード行数・循環的複雑度（McCabe の簡易版）・ネストの深さ・引数の数
- クラスごと: コード行数・関数の数・複雑度の合計
- 閾値の既定値は detekt の既定値に合わせている（--max-* で変更可）
- @Composable 関数のネストと引数の数は、緩めた Compose 用の閾値で判定する
- --compare で前回の --json と比べ、改善の進み具合を表示する
- ビルドバリアント（フレーバー × ビルドタイプ）を考慮する（android-common を使う）
  - 各ファイルに、ソースセットと、含まれるバリアントを付ける
  - どのバリアントにも入らない場所（登録されていない src/old など）は「ビルド外」として、合計に含めない
  - フレーバーごとの同じ名前のファイルは、それぞれ保守するコードとして合計に含め、
    一部のバリアントだけのコード行と、バリアントごとのコード行を別に示す
  - --variant で、そのバリアントに入るファイルだけを計測する

使い方:
    python3 code_metrics.py <プロジェクトのルート> [-o 出力.html] [--json 出力.json]
                            [--compare 前回.json] [--csv 関数.csv] [--csv-files ファイル.csv]
                            [--variant NAME] [--list-variants] ...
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
import unicodedata
from collections import Counter, OrderedDict

TOOL_NAME = "android-code-metrics"
TOOL_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(TOOL_DIR, os.pardir, "android-common"))
try:
    import android_variants as av
except ImportError:  # pragma: no cover
    raise SystemExit("android-common/android_variants.py が見つかりません。"
                     "android-code-metrics と android-common を同じディレクトリに置いてください。")
TEMPLATE_PATH = os.path.join(TOOL_DIR, "template.html")
DATA_MARKER = "/*__METRICS_DATA__*/null"

# 閾値（この値を超えたら「要注意」）。既定値は detekt の allowed* の既定値
DEFAULT_LIMITS = OrderedDict([
    ("complexity", 14),     # CyclomaticComplexMethod.allowedComplexity
    ("functionLines", 60),  # LongMethod.allowedLines
    ("nesting", 4),         # NestedBlockDepth.allowedDepth
    ("params", 5),          # LongParameterList.allowedFunctionParameters
    ("classLines", 600),    # LargeClass.allowedLines
    # @Composable 関数のネストと引数の数の閾値。レイアウトのラムダ（Column { Row { ... } }）で
    # ネストが深くなりやすく、引数も多くなりやすい（detekt も Compose では LongParameterList の
    # 閾値を上げることを推奨している）ため、通常の関数より緩める
    ("composeNesting", 6),
    ("composeParams", 8),
])
LIMIT_LABELS = OrderedDict([
    ("complexity", "複雑度"), ("functionLines", "関数の行数"), ("nesting", "ネストの深さ"),
    ("params", "引数の数"), ("classLines", "クラスの行数"),
    ("composeNesting", "ネストの深さ（Compose）"), ("composeParams", "引数の数（Compose）"),
])
# 関数ごとの閾値の判定に使うキー（@Composable 関数では Compose 用の閾値に置き換える）
COMPOSE_LIMIT_KEYS = {"nesting": "composeNesting", "params": "composeParams"}

ALWAYS_SKIP_DIRS = av.ALWAYS_SKIP_DIRS
OUTSIDE_SRC_SKIP_DIRS = set(av.OUTSIDE_SRC_SKIP_DIRS) | {"intermediates"}


# ---------------------------------------------------------------------------
# 字句の前処理: コメントは空白に、文字列・文字リテラル・`名前` の中身は "_" に置き換える。
# 改行と文字位置は保持する（行番号・行の種類の判定に使う）
# ---------------------------------------------------------------------------
def _char_end(src, i):
    n = len(src)
    j = i + 1
    while j < n and src[j] != "'" and src[j] != "\n":
        j += 2 if src[j] == "\\" else 1
    return min(j + 1, n)


def _string_end(src, i, delim, kotlin):
    """i は開きの区切りの直後。閉じの区切りの直後の位置を返す。"""
    n = len(src)
    raw = kotlin and len(delim) == 3
    while i < n:
        if src.startswith(delim, i):
            if raw:
                while src.startswith('"', i + 3):  # """a"""" のように閉じの前に " が続く場合
                    i += 1
            return i + len(delim)
        c = src[i]
        if c == "\\" and not raw:
            i += 2
            continue
        if c == "\n" and len(delim) == 1:  # 閉じ忘れ
            return i
        if kotlin and c == "$" and src.startswith("{", i + 1):
            i = _template_end(src, i + 2, kotlin)
            continue
        i += 1
    return n


def _template_end(src, i, kotlin):
    """Kotlin の文字列テンプレート ${...} の閉じ括弧の直後の位置を返す（中の文字列も考慮）。"""
    n = len(src)
    depth = 1
    while i < n:
        c = src[i]
        if c == '"':
            d = '"""' if src.startswith('"""', i) else '"'
            i = _string_end(src, i + len(d), d, kotlin)
            continue
        if c == "'":
            i = _char_end(src, i)
            continue
        if c == "{":
            depth += 1
        elif c == "}":
            depth -= 1
            if depth == 0:
                return i + 1
        i += 1
    return n


def lex(src, kotlin):
    out = list(src)
    n = len(src)

    def fill(a, b, ch):
        for k in range(a, b):
            if out[k] != "\n":
                out[k] = ch

    i = 0
    while i < n:
        c = src[i]
        if c == "/" and src.startswith("/", i + 1):
            j = src.find("\n", i)
            j = n if j < 0 else j
            fill(i, j, " ")
            i = j
        elif c == "/" and src.startswith("*", i + 1):
            depth, j = 1, i + 2
            while j < n and depth:
                if kotlin and src.startswith("/*", j):
                    depth += 1
                    j += 2
                elif src.startswith("*/", j):
                    depth -= 1
                    j += 2
                else:
                    j += 1
            fill(i, j, " ")
            i = j
        elif c == '"':
            d = '"""' if src.startswith('"""', i) else '"'
            j = _string_end(src, i + len(d), d, kotlin)
            end_d = len(d) if j - i >= 2 * len(d) and src.startswith(d, j - len(d)) else 0
            fill(i + len(d), j - end_d, "_")
            i = j
        elif c == "'":
            j = _char_end(src, i)
            fill(i + 1, max(i + 1, j - 1), "_")
            i = j
        elif c == "`" and kotlin:
            j = src.find("`", i + 1)
            nl = src.find("\n", i + 1)
            if j < 0 or 0 <= nl < j:
                i += 1
                continue
            fill(i + 1, j, "_")
            i = j + 1
        else:
            i += 1
    return "".join(out)


BRACKET_RE = re.compile(r"[()\[\]{}]")
BRACE_RE = re.compile(r"[{}]")
PAIRS = {")": "(", "]": "[", "}": "{"}


def match_brackets(clean):
    match, stack = {}, []
    for m in BRACKET_RE.finditer(clean):
        i, c = m.start(), m.group()
        if c in "([{":
            stack.append(i)
            continue
        k = len(stack) - 1
        while k >= 0 and clean[stack[k]] != PAIRS[c]:
            k -= 1
        if k < 0:
            continue  # 対応する開き括弧がない
        o = stack[k]
        del stack[k:]
        match[o] = i
        match[i] = o
    return match


def line_kinds(src, clean):
    """各行の種類（1: コード, 2: コメントだけ, 0: 空行）のリスト。"""
    kinds = []
    for o, c in zip(src.split("\n"), clean.split("\n")):
        if c.strip():
            kinds.append(1)
        elif o.strip():
            kinds.append(2)
        else:
            kinds.append(0)
    if src.endswith("\n"):
        kinds.pop()  # 最後の改行のあとは行として数えない
    return kinds


# ---------------------------------------------------------------------------
# 宣言の検出と計測
# ---------------------------------------------------------------------------
KT_TOKEN_RE = re.compile(
    r"(?<![\w.$:])(?:(?P<fun>fun)\b|(?P<cls>class|interface|object)\b|(?P<init>init)\s*\{"
    r"|(?P<ctor>constructor)\s*\(|(?P<acc>get|set)\s*\()|(?P<open>\{)|(?P<close>\})")
JAVA_TOKEN_RE = re.compile(
    r"(?<![\w.$@])(?:(?P<cls>class|interface|enum|record)\b|(?P<static>static)\s*\{"
    r"|(?P<meth>[A-Za-z_$][\w$]*)\s*\()|(?P<open>\{)|(?P<close>\})")

KT_CC_RE = re.compile(r"\b(?:if|for|while|catch)\b|&&|\|\||\?:")
JAVA_CC_RE = re.compile(r"\b(?:if|for|while|catch|case)\b|&&|\|\||\?(?!\s*(?:[>,)]|extends\b|super\b))")
WHEN_RE = re.compile(r"\bwhen\b")
PACKAGE_RE = re.compile(r"^\s*package\s+([\w.`]+)", re.M)
ACCESSOR_PREFIX_RE = re.compile(
    r"^\s*(?:(?:private|protected|public|internal|inline|override|external|open|final)\s+"
    r"|@[\w.]+(?:\([^)]*\))?\s*)*$")
PROPERTY_RE = re.compile(r"\b(?:val|var)\s+(?:<[^>]*>\s*)?(?:[\w<>?,. ]+\.)?(\w+)")
NAME_RE = re.compile(r"`[^`\n]*`|[A-Za-z_$][\w$]*")

# 行末・次の行の先頭がこれなら、Kotlin の宣言の続き（本体の前）とみなす
DECL_CONT_START_RE = re.compile(r"\{|=(?!=)|:|\.|,|\)|->|where\b|by\b")
DECL_CONT_END = ":,<(=.&|"
# 式本体（fun f() = ...）の続きとみなす行末・次の行の先頭
EXPR_CONT_START_RE = re.compile(
    r"\?\.|\?:|\.|&&|\|\||[+*/%]|-(?!>)|:|->|\)|]|==|!=|<=|>=|(?:else|as|is|in|to|and|or|until)\b")

KT_MODIFIERS = {"private", "protected", "public", "internal", "inline", "override", "open", "final",
                "abstract", "suspend", "tailrec", "operator", "infix", "external", "actual", "expect"}
COMPOSABLE_ANNOTATIONS = {"Composable"}

JAVA_NON_METHOD = {"if", "for", "while", "switch", "catch", "synchronized", "return", "new", "throw",
                   "else", "try", "do", "case", "assert", "super", "this", "yield", "default"}
JAVA_NOT_TYPE_WORDS = {"new", "return", "throw", "else", "case", "yield", "assert", "instanceof"}
JAVA_MODIFIERS = {"public", "private", "protected", "static", "final", "abstract", "synchronized",
                  "native", "strictfp", "default"}


class Parser:
    def __init__(self, src, kotlin):
        self.src = src
        self.kotlin = kotlin
        self.clean = lex(src, kotlin)
        self.n = len(self.clean)
        self.match = match_brackets(self.clean)
        self.line_starts = [0] + [m.end() for m in re.finditer("\n", src)]
        self.kinds = line_kinds(src, self.clean)
        acc = [0]
        for k in self.kinds:
            acc.append(acc[-1] + (k == 1))
        self.code_acc = acc
        self.functions = []  # dict
        self.classes = []    # dict

    # --- 位置のユーティリティ ---
    def line(self, pos):
        return bisect.bisect_right(self.line_starts, pos)

    def code_lines(self, l1, l2):
        """l1〜l2 行目（1 始まり・両端含む）のコード行の数。"""
        return self.code_acc[min(l2, len(self.kinds))] - self.code_acc[max(l1 - 1, 0)]

    def close(self, i):
        return self.match.get(i, self.n)

    def skip_ws(self, i, b):
        c = self.clean
        while i < b and c[i] in " \t\r\n":
            i += 1
        return i

    def prev_nonws(self, i):
        c = self.clean
        k = i - 1
        while k >= 0 and c[k] in " \t\r\n":
            k -= 1
        return k

    def skip_angle(self, i, b):
        depth, c = 0, self.clean
        while i < b:
            if c[i] == "<":
                depth += 1
            elif c[i] == ">" and c[i - 1] != "-":
                depth -= 1
                if depth == 0:
                    return i + 1
            elif c[i] in "{};=":
                return i
            i += 1
        return b

    # --- 本体の範囲 ---
    def find_body(self, i, b, allow_expr):
        """宣言の本体の開始を探す。('block', '{' の位置) / ('expr', '=' の位置) / (None, 打ち切った位置)。"""
        c = self.clean
        while i < b:
            ch = c[i]
            if ch == "{":
                return "block", i
            if ch == "=" and allow_expr and c[i + 1:i + 2] != "=" and c[i - 1:i] not in ("!", "<", ">", "="):
                return "expr", i
            if ch in "([":
                i = self.close(i) + 1
                continue
            if ch in ";})]":
                return None, i
            if ch == "\n" and self.kotlin:
                k = self.prev_nonws(i)
                j = self.skip_ws(i, b)
                if j >= b:
                    return None, j
                if (k >= 0 and c[k] in DECL_CONT_END) or c[k - 1:k + 1] == "->" or DECL_CONT_START_RE.match(c, j):
                    i = j
                    continue
                return None, i
            i += 1
        return None, b

    def expr_end(self, i, b):
        """式本体の終わり（直後の位置）。"""
        c = self.clean
        started = False
        while i < b:
            ch = c[i]
            if ch in "([{":
                i = self.close(i) + 1
                started = True
                continue
            if ch in ")]};":
                return i
            if ch == "\n":
                if not started:
                    i += 1
                    continue
                k = self.prev_nonws(i)
                j = self.skip_ws(i, b)
                if j >= b:
                    return i
                last2 = c[k - 1:k + 1]
                cont_end = (c[k] in "=+-*/%.,(:&|" and last2 not in ("++", "--")) or last2 in ("?:", "->")
                if cont_end or EXPR_CONT_START_RE.match(c, j):
                    i = j
                    continue
                return i
            if not ch.isspace():
                started = True
            i += 1
        return b

    def kt_annotated(self, pos, names):
        """pos の宣言の前にある注釈と修飾子をさかのぼり、names のどれかの注釈が付いているか。"""
        c, i = self.clean, pos
        for _ in range(50):
            k = self.prev_nonws(i)
            if k < 0:
                return False
            end = k + 1
            if c[k] == ")":  # @Preview(...) のような引数付きの注釈
                if k not in self.match:
                    return False
                end = self.prev_nonws(self.match[k]) + 1
            j = end
            while j > 0 and (c[j - 1].isalnum() or c[j - 1] in "_.$"):
                j -= 1
            word = c[j:end]
            if not word:
                return False
            if j > 0 and c[j - 1] == "@":
                if word.rsplit(".", 1)[-1] in names:
                    return True
                i = j - 1
            elif c[k] != ")" and word in KT_MODIFIERS:
                i = j
            else:
                return False
        return False

    # --- 計測 ---
    def count_params(self, a, b):
        c = self.clean
        segs, depth, cur = 0, 0, False
        i = a
        while i < b:
            ch = c[i]
            if ch in "([{":
                i = self.close(i) + 1
                cur = True
                continue
            if ch == "<":
                depth += 1
            elif ch == ">" and depth and c[i - 1] != "-":
                depth -= 1
            elif ch == "," and depth == 0:
                segs += cur
                cur = False
            elif not ch.isspace():
                cur = True
            i += 1
        return segs + cur

    def kt_when_entries(self, a, b):
        c = self.clean
        total = 0
        for m in WHEN_RE.finditer(c, a, b):
            j = self.skip_ws(m.end(), b)
            if j < b and c[j] == "(":
                j = self.skip_ws(self.close(j) + 1, b)
            if j >= b or c[j] != "{":
                continue
            e = min(self.close(j), b)
            k = j + 1
            while k < e:
                ch = c[k]
                if ch in "([{":
                    k = self.close(k) + 1
                    continue
                if c.startswith("->", k):
                    if not re.search(r"\belse\s*$", c[max(j + 1, k - 16):k]):
                        total += 1
                    k += 2
                    continue
                k += 1
        return total

    def complexity(self, a, b):
        c = self.clean
        if self.kotlin:
            return 1 + sum(1 for _ in KT_CC_RE.finditer(c, a, b)) + self.kt_when_entries(a, b)
        return 1 + sum(1 for _ in JAVA_CC_RE.finditer(c, a, b))

    def max_depth(self, a, b):
        d = mx = 0
        for m in BRACE_RE.finditer(self.clean, a, b):
            if m.group() == "{":
                d += 1
                mx = max(mx, d)
            else:
                d = max(0, d - 1)
        return mx

    def add_function(self, name, stack, decl, body_kind, body_pos, end, params, composable=False):
        """decl: 宣言の開始位置、body_pos: '{' か '=' の位置、end: 本体の直後の位置。"""
        if body_kind == "block":
            a, b = body_pos + 1, max(body_pos + 1, end - 1)
        else:
            a, b = body_pos + 1, end
        l1, l2 = self.line(decl), self.line(max(decl, end - 1))
        self.functions.append({
            "class": ".".join(stack), "name": name, "line": l1, "endLine": l2,
            "lines": self.code_lines(l1, l2), "complexity": self.complexity(a, b),
            "nesting": self.max_depth(a, b), "params": params, "composable": composable,
        })

    def add_class(self, name, kind, stack, start, end):
        l1, l2 = self.line(start), self.line(max(start, end - 1))
        cls = {"name": ".".join(stack + [name]), "kind": kind, "line": l1, "endLine": l2,
               "lines": self.code_lines(l1, l2)}
        self.classes.append(cls)
        return cls

    # --- 走査 ---
    def parse(self):
        self.walk(0, self.n, [])
        return self

    def walk(self, a, b, stack):
        """クラス本体（またはファイルの最上位）の範囲を走査する。関数の本体の中には入らない。"""
        token_re = KT_TOKEN_RE if self.kotlin else JAVA_TOKEN_RE
        handler = self.kt_decl if self.kotlin else self.java_decl
        i = a
        while i < b:
            m = token_re.search(self.clean, i, b)
            if not m:
                return
            if m.group("open"):
                e = self.close(m.start())
                self.walk(m.start() + 1, min(e, b), stack)  # 宣言でない { }（enum の定数の本体など）
                i = e + 1
                continue
            if m.group("close"):
                i = m.end()
                continue
            nxt = handler(m, b, stack)
            i = max(nxt, m.end())

    def name_at(self, i, b):
        m = NAME_RE.match(self.clean, i, b)
        if not m:
            return None, i
        return self.src[m.start():m.end()].strip("`"), m.end()

    def class_decl(self, m, b, stack, kind, name_pos):
        name, i = self.name_at(name_pos, b)
        if not name:
            return None
        body_kind, pos = self.find_body(i, b, allow_expr=False)
        if body_kind != "block":
            self.add_class(name, kind, stack, m.start(), pos)
            return pos
        e = self.close(pos)
        self.add_class(name, kind, stack, m.start(), e + 1)
        self.walk(pos + 1, min(e, b), stack + [name])
        return e + 1

    def kt_decl(self, m, b, stack):
        c = self.clean
        if m.group("cls"):
            kw = m.group("cls")
            prefix = c[max(0, m.start() - 40):m.start()]
            i = self.skip_ws(m.end(), b)
            if kw == "object" and (i >= b or c[i] in ":{"):
                if re.search(r"\bcompanion\s+$", prefix):
                    body_kind, pos = self.find_body(i, b, allow_expr=False)
                    if body_kind != "block":
                        self.add_class("Companion", "object", stack, m.start(), pos)
                        return pos
                    e = self.close(pos)
                    self.add_class("Companion", "object", stack, m.start(), e + 1)
                    self.walk(pos + 1, min(e, b), stack + ["Companion"])
                    return e + 1
                return m.end()  # 無名オブジェクト: 本体は外側のクラスの一部として扱う
            if kw == "class" and re.search(r"\benum\s+$", prefix):
                kw = "enum"
            r = self.class_decl(m, b, stack, kw, i)
            return m.end() if r is None else r

        if m.group("fun"):
            i = self.skip_ws(m.end(), b)
            if c.startswith("interface", i):
                return i  # fun interface
            if i < b and c[i] == "<":
                i = self.skip_ws(self.skip_angle(i, b), b)
            j, depth = i, 0
            while j < b:
                ch = c[j]
                if ch == "<":
                    depth += 1
                elif ch == ">" and depth:
                    depth -= 1
                elif ch == "(" and depth == 0:
                    break
                elif ch in "{}=;":
                    return j
                j += 1
            else:
                return b
            raw = self.src[i:j].strip()
            bt = re.search(r"`([^`]*)`$", raw)
            if bt:
                name = bt.group(1)
            else:
                sig, prev = re.sub(r"\s+", "", raw), None
                while prev != sig:
                    prev, sig = sig, re.sub(r"<[^<>]*>", "", sig)
                name = sig.rsplit(".", 1)[-1] or "(無名)"
            close = self.close(j)
            params = self.count_params(j + 1, close)
            composable = self.kt_annotated(m.start(), COMPOSABLE_ANNOTATIONS)
            return self.fun_body(name, stack, m.start(), close + 1, b, params, True, composable)

        if m.group("init"):
            brace = m.end() - 1
            e = self.close(brace)
            self.add_function("init", stack, m.start(), "block", brace, e + 1, 0)
            return e + 1

        if m.group("ctor"):
            paren = m.end() - 1
            close = self.close(paren)
            return self.fun_body("constructor", stack, m.start(), close + 1, b,
                                 self.count_params(paren + 1, close), False)

        if m.group("acc"):
            ls = c.rfind("\n", 0, m.start()) + 1
            if not ACCESSOR_PREFIX_RE.match(c[ls:m.start()]):
                return m.end()
            paren = m.end() - 1
            close = self.close(paren)
            props = list(PROPERTY_RE.finditer(c, max(0, m.start() - 2000), m.start()))
            prop = props[-1].group(1) if props else "?"
            return self.fun_body("%s.%s" % (prop, m.group("acc")), stack, m.start(), close + 1, b,
                                 self.count_params(paren + 1, close), True)
        return m.end()

    def fun_body(self, name, stack, decl, i, b, params, allow_expr, composable=False):
        body_kind, pos = self.find_body(i, b, allow_expr)
        if body_kind is None:
            return pos  # 本体のない宣言（abstract・interface のメンバー）
        end = self.close(pos) + 1 if body_kind == "block" else self.expr_end(pos + 1, b)
        self.add_function(name, stack, decl, body_kind, pos, end, params, composable)
        return end

    def java_decl(self, m, b, stack):
        c = self.clean
        if m.group("cls"):
            kw = m.group("cls")
            i = self.skip_ws(m.end(), b)
            r = self.class_decl(m, b, stack, "class" if kw == "record" else kw, i) \
                if NAME_RE.match(c, i, b) else None
            if r is not None:
                return r
            if kw != "record":
                return m.end()
            # record( … ) はメソッド名として扱う
            name, paren = "record", c.find("(", m.end())
            start = m.start()
        elif m.group("static"):
            brace = m.end() - 1
            e = self.close(brace)
            self.add_function("static {}", stack, m.start(), "block", brace, e + 1, 0)
            return e + 1
        else:
            name, paren, start = m.group("meth"), m.end() - 1, m.start()
        if name in JAVA_NON_METHOD:
            return m.end()
        k = self.prev_nonws(start)
        prev = c[k] if k >= 0 else ""
        if prev.isalnum() or prev in "_$":
            word = re.search(r"[\w$]+$", c[max(0, k - 60):k + 1]).group()
            if word in JAVA_NOT_TYPE_WORDS:
                return m.end()
            constructor = word in JAVA_MODIFIERS
        elif prev in ">]":
            constructor = False
        elif prev in ("", "{", "}", ";", ")"):
            constructor = True
        else:
            return m.end()
        if constructor and (not stack or name != stack[-1]):
            return m.end()
        close = self.close(paren)
        tail = re.compile(r"\s*(?:throws\s+[\w$.<>?,\s]+?)?\s*([{;])").match(c, close + 1, b)
        if not tail or tail.group(1) != "{":
            return close + 1
        brace = tail.start(1)
        e = self.close(brace)
        self.add_function(name, stack, start, "block", brace, e + 1, self.count_params(paren + 1, close))
        return e + 1


def analyze_source(src, kotlin):
    """ソースコードの文字列を解析し、(行の種類の集計, 関数, クラス, パッケージ) を返す。"""
    p = Parser(src.replace("\r\n", "\n").replace("\r", "\n"), kotlin).parse()
    cnt = Counter(p.kinds)
    # クラスに属する関数の数と複雑度を集計
    by_class = {}
    for f in p.functions:
        by_class.setdefault(f["class"], []).append(f)
    for cls in p.classes:
        fs = by_class.get(cls["name"], [])
        cls["functions"] = len(fs)
        cls["complexity"] = sum(f["complexity"] for f in fs)
        cls["maxComplexity"] = max([f["complexity"] for f in fs] or [0])
    pm = PACKAGE_RE.search(p.clean)
    pkg = pm.group(1).replace("`", "") if pm else ""
    lines = {"lines": len(p.kinds), "code": cnt[1], "comment": cnt[2], "blank": cnt[0]}
    return lines, p.functions, p.classes, pkg


# ---------------------------------------------------------------------------
# プロジェクト走査
# ---------------------------------------------------------------------------
def find_files(root, include_tests, excludes, index):
    """[(絶対パス, 相対パス, 言語, [SourceLocation, ...])]。テスト用のソースセットは include_tests のときだけ。"""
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
            if f.endswith(".kt"):
                lang = "kotlin"
            elif f.endswith(".java"):
                lang = "java"
            else:
                continue
            rel = "/".join(parts + [f])
            if any(fnmatch.fnmatch(rel, pat) for pat in excludes):
                continue
            locs = index.classify_all(rel)
            if not include_tests and any(loc.is_test for loc in locs):
                continue
            files.append((os.path.join(dirpath, f), rel, lang, locs))
    return files


SET_KINDS = ("main", "test", "androidTest", "testFixtures")


def ctx_of(loc):
    """(モジュールの相対ディレクトリ, ソースセット名)。どのソースセットにも属さなければ "?<名前>"。"""
    return (loc.module, loc.source_set or "?" + (loc.dir_name or ""))


def plan_masks(modules, ctxs, warnings):
    """(バリアントの並び [(名前, フレーバー, ビルドタイプ)], コンテキスト → 含まれるバリアントのビットマスク)。
    Gradle を読めないときは、すべての場所を 1 つの仮のバリアントに含める（従来どおりすべてを数える）。"""
    plans, notes = av.variant_plans(modules)
    for n in notes:
        warnings.append("バリアントの対応を決められません: " + n)
    variants = [(name, flavors, bt) for name, flavors, bt, _ in plans]
    fallback = plans[0][3] is None
    if fallback and ctxs:
        warnings.append("ビルドバリアントを読み取れなかったため、すべての場所のファイルを数えました")
    mask = {}
    for ctx in ctxs:
        mrel, name = ctx
        m = 0
        for v, (_, _, _, sets) in enumerate(plans):
            if fallback or (not name.startswith("?") and mrel in sets and any(name in sets[mrel][k] for k in SET_KINDS)):
                m |= 1 << v
        mask[ctx] = m
    return variants, mask


def module_name(modules, rel, root):
    if rel == "" and not any(os.path.isfile(os.path.join(root, g)) for g in ("build.gradle", "build.gradle.kts")):
        return "(no-gradle)"   # Gradle のない構成（従来と同じ表示）
    return av.module_label(modules, rel)


def mask_list(m, all_mask, n):
    """ビットマスク → バリアントの添字のリスト（すべてなら None）。"""
    if m == all_mask:
        return None
    return [i for i in range(n) if m >> i & 1]


def mask_label(m, all_mask, variants):
    """「free × dev のみ」のような説明（すべてなら ""、どれにも入らなければ「ビルド外」）。"""
    if m == all_mask:
        return ""
    if not m:
        return OUTSIDE_LABEL
    return av.describe_variant_set([i for i in range(len(variants)) if m >> i & 1], variants) + " のみ"


OUTSIDE_LABEL = "ビルド外"


def read_text(path):
    with open(path, "rb") as f:
        raw = f.read()
    for enc in ("utf-8-sig", "cp932", "latin-1"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", "replace")


def fn_limit(fn, limits, key):
    """関数に適用する閾値。@Composable 関数のネストと引数の数は Compose 用の閾値を使う。"""
    if fn.get("composable") and key in COMPOSE_LIMIT_KEYS:
        return limits[COMPOSE_LIMIT_KEYS[key]]
    return limits[key]


def over_flags(fn, limits):
    """関数が超えている閾値の名前のリスト。"""
    return [key for key, field in (("complexity", "complexity"), ("functionLines", "lines"),
                                   ("nesting", "nesting"), ("params", "params"))
            if fn[field] > fn_limit(fn, limits, key)]


def compute_totals(files, functions, classes, limits):
    """files / functions / classes は readable な dict のリスト（テスト以外だけを渡す）。"""
    t = OrderedDict()
    t["files"] = len(files)
    t["kotlinFiles"] = sum(1 for f in files if f["language"] == "kotlin")
    t["javaFiles"] = sum(1 for f in files if f["language"] == "java")
    t["lines"] = sum(f["lines"] for f in files)
    t["codeLines"] = sum(f["code"] for f in files)
    t["kotlinCodeLines"] = sum(f["code"] for f in files if f["language"] == "kotlin")
    t["javaCodeLines"] = sum(f["code"] for f in files if f["language"] == "java")
    t["commentLines"] = sum(f["comment"] for f in files)
    t["functions"] = len(functions)
    t["composableFunctions"] = sum(1 for f in functions if f.get("composable"))
    t["avgComplexity"] = round(sum(f["complexity"] for f in functions) / len(functions), 2) if functions else 0
    flags = Counter(k for f in functions for k in over_flags(f, limits))
    t["overComplexity"] = flags["complexity"]
    t["overFunctionLines"] = flags["functionLines"]
    t["overNesting"] = flags["nesting"]
    t["overParams"] = flags["params"]
    t["classes"] = len(classes)
    t["overClassLines"] = sum(1 for c in classes if c["lines"] > limits["classLines"])
    return t


def run_scan(root, include_tests, excludes, limits, verbose=True, variant=None):
    t0 = time.time()
    av_modules = av.find_modules(root, excludes)
    index = av.SourceSetIndex(root, av_modules)
    if variant:
        av.variant_plans(av_modules, variant)   # 見つからないバリアント名なら VariantError
    found = find_files(root, include_tests, excludes, index)
    warnings = []
    ctxs = sorted({ctx_of(loc) for _, _, _, locs in found for loc in locs}, key=lambda c: (c[0] or "", c[1]))
    variants, ctx_mask = plan_masks(av_modules, ctxs, warnings)
    nv = len(variants)
    all_mask = (1 << nv) - 1
    masks = []
    for _, _, _, locs in found:
        m = 0
        for loc in locs:
            m |= ctx_mask[ctx_of(loc)]
        masks.append(m)
    sel = None
    if variant:
        # 「ビルド外」かどうかはすべてのバリアントで決めてから、選んだバリアントに入るファイルだけにする
        sel = [v[0] for v in variants].index(variant)
        keep = [i for i, m in enumerate(masks) if m >> sel & 1]
        found = [found[i] for i in keep]
        masks = [1] * len(keep)
        variants, nv, all_mask = [variants[sel]], 1, 1
    if verbose:
        langs = Counter(l for _, _, l, _ in found)
        print("対象ファイル: %d 件 (Kotlin %d, Java %d)" % (len(found), langs["kotlin"], langs["java"]),
              file=sys.stderr)
    modules = sorted({module_name(av_modules, locs[0].module, root) for _, _, _, locs in found})
    module_index = {m: i for i, m in enumerate(modules)}
    files, functions, classes = [], [], []
    for n, ((path, rel, lang, locs), m) in enumerate(zip(found, masks), 1):
        if verbose and n % 500 == 0:
            print("  %d / %d ファイル..." % (n, len(found)), file=sys.stderr)
        try:
            src = read_text(path)
            lines, fns, clss, pkg = analyze_source(src, lang == "kotlin")
        except (OSError, RecursionError) as e:
            warnings.append("%s を解析できませんでした（%s）" % (rel, e.__class__.__name__))
            continue
        fi = len(files)
        files.append(OrderedDict([("path", rel), ("module", module_index[module_name(av_modules, locs[0].module, root)]),
                                  ("sourceSet", locs[0].label), ("test", any(loc.is_test for loc in locs)),
                                  ("language", lang), ("package", pkg)] + list(lines.items()) +
                                 [("in", mask_list(m, all_mask, nv)), ("inLabel", mask_label(m, all_mask, variants)),
                                  ("outside", not m)]))
        for f in fns:
            f["file"] = fi
            functions.append(f)
        for c in clss:
            c["file"] = fi
            classes.append(c)

    def counted(f):
        """合計に数えるファイル（テスト以外で、ビルドに入るもの）。"""
        return not f["test"] and not f["outside"]

    def prod(items):
        return [x for x in items if counted(files[x["file"]])]

    prod_files = [f for f in files if counted(f)]
    totals = compute_totals(prod_files, prod(functions), prod(classes), limits)
    totals["testCodeLines"] = sum(f["code"] for f in files if f["test"] and not f["outside"])
    totals["outsideFiles"] = sum(1 for f in files if f["outside"])
    totals["outsideCodeLines"] = sum(f["code"] for f in files if f["outside"])
    totals["variantSpecificCodeLines"] = sum(f["code"] for f in prod_files if f["in"] is not None)
    by_module = []
    for mi, name in enumerate(modules):
        mf = [f for f in prod_files if f["module"] == mi]
        fidx = {i for i, f in enumerate(files) if f["module"] == mi and counted(f)}
        mt = compute_totals(mf, [f for f in functions if f["file"] in fidx],
                            [c for c in classes if c["file"] in fidx], limits)
        by_module.append(OrderedDict([("name", name)] + list(mt.items())))

    data = {
        "meta": {
            "tool": TOOL_NAME,
            "title": os.path.basename(os.path.abspath(root).rstrip(os.sep)) or root,
            "generated": datetime.datetime.now().strftime("%Y-%m-%d %H:%M"),
            "includeTests": include_tests,
            "excludes": excludes,
            "elapsed": round(time.time() - t0, 2),
            "warnings": warnings,
            "variants": [v[0] for v in variants],
            "variant": variant,
        },
        "limits": dict(limits),
        "totals": totals,
        "variantTotals": variant_totals(files, masks_of(files, variants), variants),
        "modules": modules,
        "moduleTotals": by_module,
        "files": files,
        "functions": functions,
        "classes": classes,
        "baseline": None,
    }
    if verbose:
        print("関数: %d 件 / クラス: %d 件 (%.1f 秒)" % (len(functions), len(classes), time.time() - t0),
              file=sys.stderr)
    return data


def masks_of(files, variants):
    """files の in（添字のリスト / None）をビットマスクに戻す。"""
    all_mask = (1 << len(variants)) - 1
    out = []
    for f in files:
        if f["in"] is None:
            out.append(all_mask)
        else:
            m = 0
            for i in f["in"]:
                m |= 1 << i
            out.append(m)
    return out


def variant_totals(files, masks, variants):
    """バリアントごとの、テスト以外のファイル数とコード行（同じ組み合わせのファイルはまとめて足す）。"""
    by_mask = {}
    for f, m in zip(files, masks):
        if f["test"] or not m:
            continue
        s = by_mask.setdefault(m, [0, 0])
        s[0] += 1
        s[1] += f["code"]
    out = []
    for v, (name, _, _) in enumerate(variants):
        nf = nc = 0
        for m, (a, b) in by_mask.items():
            if m >> v & 1:
                nf += a
                nc += b
        out.append(OrderedDict([("name", name), ("files", nf), ("codeLines", nc)]))
    return out


# ---------------------------------------------------------------------------
# 前回結果との比較
# ---------------------------------------------------------------------------
def load_baseline(path):
    with open(path, "r", encoding="utf-8") as f:
        prev = json.load(f)
    if prev.get("meta", {}).get("tool") != TOOL_NAME:
        raise ValueError("--compare には、このツールの --json で出力したファイルを指定してください: %s" % path)
    return {
        "generated": prev["meta"].get("generated", ""),
        "path": os.path.basename(path),
        "limits": prev.get("limits", {}),
        "totals": prev["totals"],
        "modules": {m["name"]: m for m in prev.get("modules", [])},
        # 前回の版がビルドバリアントを考慮していたか（していなければ、ビルド外のファイルも合計に含まれている）
        "variantAware": "variants" in prev.get("meta", {}),
        "variant": prev.get("meta", {}).get("variant"),
    }


# ---------------------------------------------------------------------------
# 出力
# ---------------------------------------------------------------------------
def html_data(data):
    """HTML に埋め込む、キーを短くしたデータ。"""
    files = [{"p": f["path"], "m": f["module"], "s": f["sourceSet"], "t": f["test"],
              "k": "kt" if f["language"] == "kotlin" else "java", "pkg": f["package"],
              "n": f["lines"], "c": f["code"], "cm": f["comment"], "b": f["blank"],
              "v": f["in"], "vl": f["inLabel"]} for f in data["files"]]
    fns = [[f["file"], f["class"], f["name"], f["line"], f["endLine"], f["lines"], f["complexity"],
            f["nesting"], f["params"], int(f["composable"])] for f in data["functions"]]
    clss = [[c["file"], c["name"], c["kind"], c["line"], c["endLine"], c["lines"], c["functions"],
             c["complexity"], c["maxComplexity"]] for c in data["classes"]]
    return {"meta": data["meta"], "limits": data["limits"], "modules": data["modules"],
            "totals": data["totals"], "variantTotals": data["variantTotals"], "files": files,
            "functions": fns, "classes": clss, "baseline": data["baseline"]}


def write_html(data, out_path):
    with open(TEMPLATE_PATH, "r", encoding="utf-8") as f:
        tpl = f.read()
    payload = json.dumps(html_data(data), ensure_ascii=False, separators=(",", ":"))
    payload = payload.replace("</", "<\\/").replace("<!--", "<\\!--")
    payload = payload.replace("\u2028", "\\u2028").replace("\u2029", "\\u2029")
    if DATA_MARKER not in tpl:
        raise RuntimeError("template.html にデータの埋め込み位置がありません")
    with open(out_path, "w", encoding="utf-8") as f:
        f.write(tpl.replace(DATA_MARKER, payload, 1))


def readable_functions(data):
    files, modules = data["files"], data["modules"]
    for fn in data["functions"]:
        f = files[fn["file"]]
        yield OrderedDict([
            ("module", modules[f["module"]]), ("sourceSet", f["sourceSet"]), ("language", f["language"]),
            ("file", f["path"]), ("class", fn["class"]), ("function", fn["name"]), ("line", fn["line"]),
            ("endLine", fn["endLine"]), ("lines", fn["lines"]), ("complexity", fn["complexity"]),
            ("nesting", fn["nesting"]), ("params", fn["params"]), ("composable", int(fn["composable"])),
            ("over", " ".join(LIMIT_LABELS[k] for k in over_flags(fn, data["limits"]))),
            ("variants", f["inLabel"]),
        ])


def readable_classes(data):
    files, modules = data["files"], data["modules"]
    for c in data["classes"]:
        f = files[c["file"]]
        yield OrderedDict([
            ("module", modules[f["module"]]), ("sourceSet", f["sourceSet"]), ("file", f["path"]),
            ("class", c["name"]), ("kind", c["kind"]), ("line", c["line"]), ("endLine", c["endLine"]),
            ("lines", c["lines"]), ("functions", c["functions"]), ("complexity", c["complexity"]),
            ("maxComplexity", c["maxComplexity"]), ("variants", f["inLabel"]),
        ])


def readable_files(data):
    fstats = {}
    for fn in data["functions"]:
        s = fstats.setdefault(fn["file"], [0, 0, 0, 0])
        s[0] += 1
        s[1] = max(s[1], fn["complexity"])
        s[2] += fn["complexity"]
        s[3] += bool(over_flags(fn, data["limits"]))
    for i, f in enumerate(data["files"]):
        s = fstats.get(i, [0, 0, 0, 0])
        yield OrderedDict([
            ("module", data["modules"][f["module"]]), ("sourceSet", f["sourceSet"]),
            ("language", f["language"]), ("file", f["path"]), ("package", f["package"]),
            ("lines", f["lines"]), ("code", f["code"]), ("comment", f["comment"]), ("blank", f["blank"]),
            ("functions", s[0]), ("maxComplexity", s[1]), ("sumComplexity", s[2]), ("overFunctions", s[3]),
            ("variants", f["inLabel"]),
            ("in", None if f["in"] is None else [data["meta"]["variants"][i] for i in f["in"]]),
        ])


def write_csv(rows, out_path):
    rows = [OrderedDict((k, v) for k, v in r.items() if k != "in") for r in rows]
    with open(out_path, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        if rows:
            w.writerow(list(rows[0].keys()))
        for r in rows:
            w.writerow(list(r.values()))


def write_json(data, out_path):
    out = OrderedDict([
        ("meta", data["meta"]),
        ("limits", data["limits"]),
        ("totals", data["totals"]),
        ("modules", data["moduleTotals"]),
        ("variantTotals", data["variantTotals"]),
        ("files", list(readable_files(data))),
        ("classes", list(readable_classes(data))),
        ("functions", list(readable_functions(data))),
    ])
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)


def _fmt_delta(cur, prev, digits=0):
    if prev is None:
        return ""
    d = round(cur - prev, digits) if digits else cur - prev
    if not d:
        return " (±0)"
    return " (%+.*f)" % (digits, d) if digits else " (%+d)" % d


def _pad(text, width):
    """全角文字を 2 桁として、表示幅 width になるまで空白を足す。"""
    w = sum(2 if unicodedata.east_asian_width(ch) in "WF" else 1 for ch in text)
    return text + " " * max(0, width - w)


def same_limits(prev, cur):
    """前回と閾値が同じか。前回の JSON にない閾値（古い版で出力したもの）は比べない。"""
    if not prev:
        return True
    return all(prev[k] == cur[k] for k in prev if k in cur)


def print_summary(data, out=None):
    out = out or sys.stderr
    t, lim = data["totals"], data["limits"]
    base = data.get("baseline") or {}
    bt = base.get("totals", {})
    code = t["codeLines"] or 1

    def row(label, value, extra=""):
        print("  %s%8s%s" % (_pad(label, 28), value, extra), file=out)

    print("", file=out)
    print("== 規模（テストコードとビルド外のファイルを除く） ==", file=out)
    row("ファイル", t["files"], "%s (Kotlin %d / Java %d)" % (
        _fmt_delta(t["files"], bt.get("files")), t["kotlinFiles"], t["javaFiles"]))
    row("コード行", t["codeLines"], "%s (Kotlin %d%% / Java %d%%)" % (
        _fmt_delta(t["codeLines"], bt.get("codeLines")),
        round(100.0 * t["kotlinCodeLines"] / code), round(100.0 * t["javaCodeLines"] / code)))
    row("  うち Java", t["javaCodeLines"], _fmt_delta(t["javaCodeLines"], bt.get("javaCodeLines")))
    row("テストのコード行", t["testCodeLines"])
    vt = data.get("variantTotals") or []
    if data["meta"].get("variant"):
        row("バリアント", data["meta"]["variant"], "（このバリアントに入るファイルだけ）")
    elif len(vt) > 1:
        row("  うち一部のバリアントだけ", t["variantSpecificCodeLines"],
            "（フレーバー・ビルドタイプのソースセット）")
        lo = min(vt, key=lambda x: x["codeLines"])
        hi = max(vt, key=lambda x: x["codeLines"])
        row("バリアントごとのコード行", "%d〜%d" % (lo["codeLines"], hi["codeLines"]),
            " (%s 〜 %s / %d バリアント)" % (lo["name"], hi["name"], len(vt)))
    if t["outsideFiles"]:
        row("ビルド外（合計に含めない）", t["outsideCodeLines"], " (%d ファイル)" % t["outsideFiles"])
    row("関数", t["functions"], _fmt_delta(t["functions"], bt.get("functions")))
    if t["composableFunctions"]:
        row("  うち @Composable", t["composableFunctions"],
            _fmt_delta(t["composableFunctions"], bt.get("composableFunctions")))
    row("平均の複雑度", "%.2f" % t["avgComplexity"], _fmt_delta(t["avgComplexity"], bt.get("avgComplexity"), 2))
    print("== 閾値を超えるもの ==", file=out)
    for key, label, lk in (("overComplexity", "複雑度", "complexity"),
                           ("overFunctionLines", "関数の行数", "functionLines"),
                           ("overNesting", "ネストの深さ", "nesting"), ("overParams", "引数の数", "params"),
                           ("overClassLines", "クラスの行数", "classLines")):
        label = "%s > %d" % (label, lim[lk])
        if t["composableFunctions"] and lk in COMPOSE_LIMIT_KEYS:
            label += " (Compose %d)" % lim[COMPOSE_LIMIT_KEYS[lk]]
        row(label, t[key], _fmt_delta(t[key], bt.get(key)))
    if base and not same_limits(base.get("limits"), lim):
        print("  ※ 前回と閾値が異なるため、閾値を超える数の増減は単純に比べられません", file=out)
    for note in compare_notes(data):
        print("  ※ " + note, file=out)

    prod = [f for f in data["functions"] if not data["files"][f["file"]]["test"]
            and not data["files"][f["file"]]["outside"]]
    top = sorted(prod, key=lambda f: (-f["complexity"], -f["lines"]))[:10]
    if top:
        print("== 複雑度の高い関数（複雑度・コード行数） ==", file=out)
        for f in top:
            name = (f["class"] + "." if f["class"] else "") + f["name"]
            print("  %4d %5d  %s  %s:%d" % (f["complexity"], f["lines"], name,
                                         data["files"][f["file"]]["path"], f["line"]), file=out)
    for w in data["meta"]["warnings"]:
        print("警告: " + w, file=out)


def compare_notes(data):
    """前回と数え方が違うときの注意。"""
    base = data.get("baseline")
    if not base:
        return []
    notes = []
    if not base.get("variantAware") and data["totals"]["outsideFiles"]:
        notes.append("前回の結果はビルド外のファイル（%d ファイル）も合計に含めていたため、増減にその分が含まれます"
                     % data["totals"]["outsideFiles"])
    if base.get("variantAware") and base.get("variant") != data["meta"].get("variant"):
        notes.append("前回と解析したバリアントが異なります（前回: %s / 今回: %s）"
                     % (base.get("variant") or "すべて", data["meta"].get("variant") or "すべて"))
    return notes


def positive_int(s):
    v = int(s)
    if v < 0:
        raise argparse.ArgumentTypeError("0 以上の整数を指定してください")
    return v


def main(argv=None):
    ap = argparse.ArgumentParser(
        description="Android プロジェクトの Kotlin / Java コードの規模と複雑さを計測し、HTML / CSV / JSON で出力します。")
    ap.add_argument("project", help="Android プロジェクトのルートディレクトリ")
    ap.add_argument("-o", "--output", default="code-metrics.html", help="出力 HTML（既定: code-metrics.html）")
    ap.add_argument("--json", help="計測結果を JSON でも出力する場合のパス（--compare の入力に使えます）")
    ap.add_argument("--compare", metavar="JSON", help="前回の --json の出力と比べて、増減を表示する")
    ap.add_argument("--csv", metavar="PATH", help="関数ごとの計測結果を CSV でも出力する場合のパス")
    ap.add_argument("--csv-files", metavar="PATH", help="ファイルごとの計測結果を CSV でも出力する場合のパス")
    ap.add_argument("--exclude-tests", action="store_true",
                    help="src/test, src/androidTest などテスト用のソースセットを除外する")
    ap.add_argument("--variant", metavar="NAME",
                    help="このビルドバリアント（例: freeDebug）に入るファイルだけを計測する。"
                         "既定はすべてのバリアントのファイルを数え、どのバリアントに入るかを付ける")
    ap.add_argument("--list-variants", action="store_true", help="ビルドバリアントの一覧を表示して終了する")
    ap.add_argument("--exclude", action="append", default=[], metavar="GLOB",
                    help="除外するパス（ルートからの相対, glob）。複数指定可。例: '*/legacy/*'")
    for key, opt, help_ in (
            ("complexity", "--max-complexity", "複雑度"), ("functionLines", "--max-function-lines", "関数のコード行数"),
            ("nesting", "--max-nesting", "ネストの深さ"), ("params", "--max-params", "引数の数"),
            ("classLines", "--max-class-lines", "クラスのコード行数"),
            ("composeNesting", "--max-compose-nesting", "@Composable 関数のネストの深さ"),
            ("composeParams", "--max-compose-params", "@Composable 関数の引数の数")):
        ap.add_argument(opt, dest=key, type=positive_int, default=DEFAULT_LIMITS[key], metavar="N",
                        help="%sの閾値。これを超えると要注意として数える（既定: %d）" % (help_, DEFAULT_LIMITS[key]))
    ap.add_argument("--title", help="HTML に表示するタイトル（既定: ルートディレクトリ名）")
    ap.add_argument("-q", "--quiet", action="store_true", help="進捗とサマリーの表示を抑制する")
    args = ap.parse_args(argv)

    if not os.path.isdir(args.project):
        ap.error("ディレクトリが見つかりません: %s" % args.project)
    limits = OrderedDict((k, getattr(args, k)) for k in DEFAULT_LIMITS)
    if args.list_variants:
        lines = av.describe_variants(av.find_modules(args.project, args.exclude))
        print("\n".join(lines) if lines else "ビルドバリアントが見つかりません（Gradle の android { } を読み取れません）")
        return 0

    baseline = None
    if args.compare:
        try:
            baseline = load_baseline(args.compare)
        except (OSError, ValueError, KeyError) as e:
            ap.error("--compare を読み込めません: %s" % e)

    try:
        data = run_scan(args.project, not args.exclude_tests, args.exclude, limits, verbose=not args.quiet,
                        variant=args.variant)
    except av.VariantError as e:
        print("エラー: %s" % e, file=sys.stderr)
        return 2
    data["baseline"] = baseline
    if args.title:
        data["meta"]["title"] = args.title

    write_html(data, args.output)
    outputs = [("HTML", args.output)]
    if args.json:
        write_json(data, args.json)
        outputs.append(("JSON", args.json))
    if args.csv:
        write_csv(readable_functions(data), args.csv)
        outputs.append(("CSV（関数）", args.csv))
    if args.csv_files:
        write_csv(readable_files(data), args.csv_files)
        outputs.append(("CSV（ファイル）", args.csv_files))
    if not args.quiet:
        print_summary(data)
        print("", file=sys.stderr)
        for label, path in outputs:
            print("%s を出力しました: %s" % (label, os.path.abspath(path)), file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
