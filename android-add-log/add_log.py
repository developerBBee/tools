#!/usr/bin/env python3
"""
android-add-log: Kotlin / Java の関数の先頭に、呼ばれたことを示す Timber の verbose ログを足す

対象のプロジェクトの Kotlin / Java のソースから関数（メソッド）を探し、本体の先頭に次の 1 行を足す。

  Kotlin: Timber.v("MainActivity.onCreate") // android-add-log
  Java  : Timber.v("MainActivity.onCreate"); // android-add-log

- メッセージは「クラス名.関数名」（入れ子のクラスは「外側.内側.関数名」、トップレベルの関数はファイル名）
- 行末の目印（// android-add-log）で、足したログを --remove で消せる。もう一度実行しても二重に足さない
- import timber.log.Timber がなければ足す（目印付き。--remove で、ほかに Timber を使っていなければ消す）
- 本体が式の Kotlin の関数（fun f(): Int = x）は、戻り値の型が書いてあればブロックに直して足す
  （{ Timber.v(...); return x }）。型が書いていないものは書き換えず「要確認」にする
- 既定の対象外（オプションで含められる）: コンストラクタ・init、@Composable の関数、
  toString / equals / hashCode。private の関数は既定で含める（--exclude-private で外せる）
- 本体のない関数（abstract・interface）、ローカル関数、無名関数・ラムダは扱わない
- テスト（test / androidTest / testFixtures）と、どのバリアントにも入らない場所（ビルド外）のファイルは
  既定で書き換えない（--include-tests でテストを含める。--variant で 1 つのバリアントに絞る）

既定では書き込まない（dry-run）。差分（unified diff。対象のルートで `git apply` できる）と、
単一 HTML のプレビューを出す。--apply を指定したときだけ、対象のファイルに書き込む。

使い方:
    python3 add_log.py ~/src/MyApp                         # 差分とプレビューを作る（書き込まない）
    python3 add_log.py ~/src/MyApp --apply                 # 書き込む（確認あり。-y で省略）
    python3 add_log.py ~/src/MyApp --include 'app/src/main/*/com/example/login/*'
    python3 add_log.py ~/src/MyApp --select add-log-selection.json --apply
    python3 add_log.py ~/src/MyApp --remove --apply        # 足したログを消す

ネットワーク通信はしない。Python 3.8 以上の標準ライブラリだけで動く。
"""

import argparse
import bisect
import csv
import difflib
import fnmatch
import json
import os
import re
import sys
import time
from collections import Counter, OrderedDict

TOOL_NAME = "android-add-log"
TOOL_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(TOOL_DIR, os.pardir, "android-common"))
try:
    import android_variants as av
except ImportError:  # pragma: no cover
    raise SystemExit("android-common/android_variants.py が見つかりません。"
                     "android-add-log と android-common を同じディレクトリに置いてください。")
TEMPLATE_PATH = os.path.join(TOOL_DIR, "template.html")
DATA_MARKER = "/*__ADD_LOG_DATA__*/null"

MARKER = "// android-add-log"
DEFAULT_PREFIX = "[add-log] "   # Logcat でこのツールのログだけを絞り込むための、メッセージの接頭辞
TIMBER_IMPORT = "timber.log.Timber"
OUTSIDE_LABEL = "ビルド外"
ALWAYS_SKIP_DIRS = set(av.ALWAYS_SKIP_DIRS) | {"node_modules", ".svn", ".hg", "__pycache__"}
OUTSIDE_SRC_SKIP_DIRS = set(av.OUTSIDE_SRC_SKIP_DIRS) | {"intermediates"}
SET_KINDS = ("main", "test", "androidTest", "testFixtures")

LANGS = ["kotlin", "java"]
LANG_LABELS = {"kotlin": "Kotlin", "java": "Java"}
STATES = ["add", "convert", "update", "remove", "exists", "review", "excluded"]
STATE_LABELS = {"add": "追加する", "convert": "式をブロックにして追加する", "update": "行番号などを直す", "remove": "消す",
                "exists": "すでにある", "review": "要確認（書き換えない）", "excluded": "対象外"}
APPLICABLE = ("add", "convert", "update", "remove")
TOKEN_RE = re.compile("\x00(\\d+)\x00")   # 行番号の仮の印（書き換えた後の行が決まってから置き換える）
CATEGORIES = ["function", "constructor", "composable", "objectMethod"]
CATEGORY_LABELS = {"function": "関数", "constructor": "コンストラクタ・init", "composable": "@Composable",
                   "objectMethod": "toString / equals / hashCode"}

KOTLIN_MODIFIERS = {
    "public", "protected", "internal", "private", "expect", "actual", "final", "open", "abstract", "sealed",
    "const", "external", "override", "lateinit", "tailrec", "vararg", "suspend", "inner", "enum", "annotation",
    "companion", "inline", "value", "infix", "operator", "data", "noinline", "crossinline", "reified", "fun",
}
JAVA_MODIFIERS = {"public", "protected", "private", "static", "final", "abstract", "synchronized", "native",
                  "default", "strictfp", "transient", "volatile", "sealed", "non"}
JAVA_NOT_METHOD = {"if", "for", "while", "switch", "catch", "synchronized", "return", "new", "throw", "else",
                   "try", "do", "assert", "super", "this"}
# 式の行末がこれで終わるときは、次の行に続く（Kotlin の文法で改行の後ろに置ける演算子・キーワード）
CONT_END_RE = re.compile(r"(?:[+\-*/%,.(\[]|&&|\|\||->|\?:|[=!<>]=|=|\b(?:else|try|in|is|as|throw|return|to|"
                         r"and|or|if|when)|::)$")
CONT_START_RE = re.compile(r"(?:\.|\?\.|\?:|&&|\|\||as\b|as\?|else\b|catch\b|finally\b)")


class InputError(Exception):
    """引数・入力の誤り（終了コード 2）。"""


# ---------------------------------------------------------------------------
# ファイル
# ---------------------------------------------------------------------------
class SourceFile:
    """対象のファイル。改行（LF / CRLF）・BOM はそのまま残す。"""

    def __init__(self, path):
        self.path = path
        with open(path, "rb") as f:
            self.raw = f.read()
        text = self.raw.decode("utf-8")   # UnicodeDecodeError は呼び出し側で扱う
        self.bom = text.startswith("\ufeff")
        self.text = text[1:] if self.bom else text
        self.starts = [0]
        for m in re.finditer("\n", self.text):
            self.starts.append(m.end())
        if self.starts[-1] == len(self.text) and len(self.starts) > 1:
            self.starts.pop()   # 最後の改行の後ろは行ではない
        self.crlf = "\r\n" in self.text and self.text.count("\r\n") * 2 >= self.text.count("\n")
        self.nl = "\r\n" if self.crlf else "\n"

    def line_no(self, pos):
        """位置 pos を含む行（1 始まり）。"""
        return bisect.bisect_right(self.starts, pos)

    def line_start(self, pos):
        return self.starts[self.line_no(pos) - 1]

    def line_end(self, line):
        """n 行目の改行の直後の位置（最後の行は末尾）。"""
        e = self.text.find("\n", self.starts[line - 1])
        return len(self.text) if e < 0 else e + 1

    def line(self, n):
        s = self.starts[n - 1]
        e = self.text.find("\n", s)
        e = len(self.text) if e < 0 else e
        return self.text[s:e].rstrip("\r")

    def indent_of(self, pos):
        s = self.line_start(pos)
        m = re.match(r"[ \t]*", self.text[s:])
        return m.group(0)

    def encoded(self, text):
        return (("\ufeff" if self.bom else "") + text).encode("utf-8")


def file_lang(rel):
    if rel.endswith(".kt"):
        return "kotlin"
    if rel.endswith(".java"):
        return "java"
    return None


def find_files(root, includes, excludes, index):
    """[(絶対パス, 相対パス, 言語, [SourceLocation, ...])]。"""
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
            lang = file_lang(rel)
            if not lang or not path_selected(rel, includes, excludes):
                continue
            files.append((os.path.join(dirpath, f), rel, lang, index.classify_all(rel)))
    return files


def path_selected(path, includes, excludes):
    if includes and not any(fnmatch.fnmatch(path, p) for p in includes):
        return False
    return not any(fnmatch.fnmatch(path, p) for p in excludes)


def ctx_of(loc):
    return (loc.module, loc.source_set or "?" + (loc.dir_name or ""))


def plan_masks(modules, ctxs, warnings):
    """(バリアントの並び, コンテキスト → 含まれるバリアントのビットマスク, variant_plans の結果)。var-to-val と同じ。"""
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
    return variants, mask, plans


def mask_label(m, all_mask, variants):
    if m == all_mask:
        return ""
    if not m:
        return OUTSIDE_LABEL
    return av.describe_variant_set([i for i in range(len(variants)) if m >> i & 1], variants) + " のみ"


# ---------------------------------------------------------------------------
# 字句の補助（c はコメント・文字列を空白にした本文。位置は元の本文と同じ）
# ---------------------------------------------------------------------------
def skip_comment(src, i, kotlin):
    """src[i:] が "//" か "/*" で始まるコメントなら、その終わり（改行の手前・"*/" の次）。"""
    n = len(src)
    if src.startswith("//", i):
        j = src.find("\n", i)
        return n if j < 0 else j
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
    return j


def skip_literal(src, i, kotlin):
    """src[i] の " / ' / 3 つの " で始まるリテラルの終わり（閉じる記号の次。閉じなければ行末か本文の終わり）。

    Kotlin の文字列テンプレート ${...} の中は、入れ子の文字列・文字・コメントも飛ばす
    （"${m["{"]}" の "{" を、テンプレートの括弧として数えないため）。"""
    n = len(src)
    ch = src[i]
    raw = src.startswith('"""', i)
    delim = '"""' if raw else ch
    j = i + len(delim)
    while j < n:
        if src.startswith(delim, j):
            j += len(delim)
            if raw:
                while j < n and src[j] == '"':   # 閉じる 3 つの " の後ろに続く " は文字列の中身
                    j += 1
            return j
        c2 = src[j]
        if c2 == "\\" and not raw:
            j += 2
            continue
        if c2 == "\n" and not raw:
            return j
        if kotlin and ch == '"' and src.startswith("${", j):
            j = skip_template(src, j + 2, kotlin)
            continue
        j += 1
    return n


def skip_template(src, j, kotlin):
    """文字列テンプレート ${ の中身（位置 j から）を飛ばし、閉じる "}" の次の位置を返す。"""
    n = len(src)
    depth = 1
    while j < n:
        c2 = src[j]
        if c2 in "\"'":
            j = skip_literal(src, j, kotlin)
            continue
        if c2 == "/" and src[j + 1:j + 2] in ("/", "*"):
            j = skip_comment(src, j, kotlin)
            continue
        if c2 == "{":
            depth += 1
        elif c2 == "}":
            depth -= 1
            if depth == 0:
                return j + 1
        j += 1
    return n


def clean_source(src, kotlin=True):
    """コメントを空白に、文字列・文字のリテラルを "_" に置き換える（位置は元の本文と同じ）。

    android_variants.strip_code と違い、リテラルを空白にしない（式の終わりを探すときに、
    文字列だけの式を見失わないため）。リテラルの中の改行も "_" にする（式の途中の改行として扱わない）。
    Java でも、3 つの " で始まるテキストブロックを 1 つのリテラルとして扱う。
    """
    out = []
    i, n = 0, len(src)
    while i < n:
        ch = src[i]
        nx = src[i + 1] if i + 1 < n else ""
        if ch == "/" and nx == "/":
            j = skip_comment(src, i, kotlin)
            out.append(re.sub(r"[^\r]", " ", src[i:j]))
            i = j
        elif ch == "/" and nx == "*":
            j = skip_comment(src, i, kotlin)
            out.append(re.sub(r"[^\r\n]", " ", src[i:j]))
            i = j
        elif ch == '"' or ch == "'":
            j = skip_literal(src, i, kotlin)
            out.append(ch + "_" * max(0, j - i - 2) + (ch if j - i >= 2 else ""))
            i = j
        elif ch == "`" and kotlin:
            j = src.find("`", i + 1)
            if j < 0 or "\n" in src[i:j]:
                out.append(" ")
                i += 1
                continue
            out.append("_" * (j + 1 - i))
            i = j + 1
        else:
            out.append(ch)
            i += 1
    return "".join(out)


def skip_ws(c, i):
    n = len(c)
    while i < n and c[i] in " \t\r\n\f":
        i += 1
    return i


def match_paren(c, i):
    """c[i] == "(" に対応する ")" の位置（なければ len）。"""
    return av.match_paren(c, i)


def match_brace(c, i):
    """c[i] == "{" に対応する "}" の位置（なければ len）。"""
    return av.match_paren(c, i, "{", "}")


def match_angle(c, i):
    """c[i] == "<" に対応する ">" の位置。括弧の中は飛ばし、"->" の ">" は数えない。"""
    depth, n = 0, len(c)
    while i < n:
        ch = c[i]
        if ch == "(":
            i = match_paren(c, i)
        elif ch == "<":
            depth += 1
        elif ch == ">" and c[i - 1] != "-":
            depth -= 1
            if depth == 0:
                return i
        elif ch in "{};=":
            return -1
        i += 1
    return -1


def match_paren_back(c, i):
    """c[i] == ")" に対応する "(" の位置（なければ -1）。"""
    depth = 0
    while i >= 0:
        if c[i] == ")":
            depth += 1
        elif c[i] == "(":
            depth -= 1
            if depth == 0:
                return i
        i -= 1
    return -1


def leading_mods(c, i, modifiers):
    """位置 i の宣言の前にある修飾子とアノテーション (修飾子の集合, アノテーション名のリスト, 範囲の開始)。"""
    mods, anns = set(), []
    j = i
    while True:
        k = j
        while k > 0 and c[k - 1] in " \t\r\n\f":
            k -= 1
        if k == 0:
            break
        if c[k - 1] == ")":
            o = match_paren_back(c, k - 1)
            m = re.search(r"@([\w.:]+)\s*$", c[:o]) if o >= 0 else None
            if m:
                anns.append(m.group(1).split(":")[-1].split(".")[-1])
                j = m.start()
                continue
            break
        m = re.search(r"(@[\w.:]+|\b[a-z]+)$", c[:k])
        if not m:
            break
        w = m.group(1)
        if w.startswith("@"):
            anns.append(w[1:].split(":")[-1].split(".")[-1])
        elif w in modifiers:
            mods.add(w)
        elif w == "sealed" or (w == "non" and c[k:k + 1] == "-"):
            mods.add(w)
        else:
            break
        j = m.start()
    return mods, anns, j


def count_params(params):
    """引数の数（トップレベルの "," で数える。() と <> の中は飛ばす）。"""
    if not params.strip():
        return 0
    depth, n = 0, 1
    for i, ch in enumerate(params):
        if ch in "(<[":
            depth += 1
        elif ch in ")]" or (ch == ">" and params[i - 1:i] != "-"):
            depth -= 1
        elif ch == "," and depth == 0:
            n += 1
    if params.rstrip().endswith(","):
        n -= 1   # Kotlin の末尾のカンマ
    return n


def object_method(name, params):
    n = count_params(params)
    return (name in ("toString", "hashCode") and n == 0) or (name == "equals" and n == 1)


# ---------------------------------------------------------------------------
# 関数（ログを足す場所）
# ---------------------------------------------------------------------------
class Func:
    """ログを足す候補の関数。"""

    def __init__(self, lang, name, pos, body, kind="block"):
        self.lang = lang
        self.name = name          # 関数名（コンストラクタ・init は "<init>"）
        self.pos = pos            # 宣言のキーワード（Kotlin の fun など）・名前の位置
        self.body = body          # ブロックの "{" の位置（式本体は "=" の位置）
        self.kind = kind          # block / expr / init
        self.owner = []           # 外側のクラス名（外側から）
        self.category = "function"
        self.private = False
        self.ret_type = False     # 戻り値の型が書いてあるか（Kotlin の式本体）
        self.java_ctor = False
        self.message = ""


class Scope:
    __slots__ = ("kind", "name", "enum", "consts")

    def __init__(self, kind, name=None, enum=False):
        self.kind = kind          # file / class / func / block
        self.name = name          # クラス名（無名なら None）
        self.enum = enum
        self.consts = enum        # Java の enum の定数の並び（最初の ";" まで）


def header_end(c, i):
    """宣言の頭（引数の後ろ・クラス名の後ろ）から、本体の始まりを探す。(位置, "{" / "=" / None)。

    改行で続くのは、行末が ":" "," "." などで終わるときか、次の行が "{" "=" "." ":" "where" などで
    始まるとき。それ以外の改行で宣言が終わる（本体なし）。
    """
    n = len(c)
    start = i
    while i < n:
        ch = c[i]
        if ch == "(":
            i = match_paren(c, i) + 1
            continue
        if ch == "<":
            j = match_angle(c, i)
            if j < 0:
                return i, None
            i = j + 1
            continue
        if ch == "{":
            return i, "{"
        if ch == "=" and c[i + 1:i + 2] != "=":
            return i, "="
        if ch in ";})":
            return i, None
        if ch == "\n":
            prev = c[start:i].rstrip()
            j = skip_ws(c, i)
            if j >= n:
                return i, None
            rest = c[j:j + 6]
            if (prev and (prev[-1] in ":,.(<|&" or prev.endswith("->") or re.search(r"\bwhere$", prev))) or \
                    rest[:1] in ("{", "=", ".", "?", ":", ",") or rest.startswith("->") or \
                    re.match(r"(?:where|by)\b", rest):
                i = j
                continue
            return i, None
        i += 1
    return n, None


def parse_kotlin(c, file_base):
    """Kotlin の関数・コンストラクタ・init を探す。[Func]。"""
    n = len(c)
    braces = {}      # "{" の位置 → Scope
    events = []      # (位置, Func)
    class_spans = []
    for m in re.finditer(r"(?<![\w.$])(fun|class|interface|object|constructor|init)(?![\w$])", c):
        kw, i = m.group(1), m.start()
        if kw in ("class", "interface", "object"):
            if c[max(0, i - 2):i] == "::":
                continue
            j = skip_ws(c, m.end())
            nm = re.match(r"\w+", c[j:])
            name = nm.group(0) if nm else None
            if name:
                j += len(name)
            mods, _, _ = leading_mods(c, i, KOTLIN_MODIFIERS)
            pos, kind = header_end(c, j)
            if kind == "{":
                braces[pos] = Scope("class", None if "companion" in mods else name, enum="enum" in mods)
                class_spans.append((i, pos))
            continue
        if kw == "fun":
            j = skip_ws(c, m.end())
            if re.match(r"interface\b", c[j:]):
                continue
            if c[j:j + 1] == "<":
                k = match_angle(c, j)
                if k < 0:
                    continue
                j = skip_ws(c, k + 1)
            if c[j:j + 1] == "(":
                continue   # 無名関数・括弧の付いたレシーバー
            k = j
            while k < n and c[k] != "(":
                if c[k] == "<":
                    e = match_angle(c, k)
                    if e < 0:
                        break
                    k = e + 1
                    continue
                if c[k] in "{}=;\n":
                    break
                k += 1
            if k >= n or c[k] != "(":
                continue
            nm = re.search(r"(\w+)\s*$", c[j:k])
            if not nm:
                continue
            name_pos = j + nm.start(1)
            close = match_paren(c, k)
            params = c[k + 1:close]
            after = close + 1
            pos, kind = header_end(c, after)
            if kind is None:
                continue
            f = Func("kotlin", None, i, pos, "block" if kind == "{" else "expr")
            f.name_pos = name_pos
            f.name_len = len(nm.group(1))
            f.params = params
            f.ret_type = c[skip_ws(c, after):skip_ws(c, after) + 1] == ":"
            mods, anns, _ = leading_mods(c, i, KOTLIN_MODIFIERS)
            f.private = "private" in mods
            if "Composable" in anns:
                f.category = "composable"
            elif "override" in mods and object_method(c[name_pos:name_pos + len(nm.group(1))], params):
                f.category = "objectMethod"
            if kind == "{":
                braces[pos] = Scope("func")
            events.append((i, f))
            continue
        if kw == "init":
            j = skip_ws(c, m.end())
            if c[j:j + 1] != "{":
                continue
            f = Func("kotlin", "<init>", i, j, "init")
            f.category = "constructor"
            braces[j] = Scope("func")
            events.append((i, f))
            continue
        if kw == "constructor":
            if any(s <= i < e for s, e in class_spans):
                continue   # プライマリコンストラクタ
            j = skip_ws(c, m.end())
            if c[j:j + 1] != "(":
                continue
            close = match_paren(c, j)
            pos, kind = header_end(c, close + 1)
            if kind != "{":
                continue
            f = Func("kotlin", "<init>", i, pos, "block")
            f.category = "constructor"
            mods, _, _ = leading_mods(c, i, KOTLIN_MODIFIERS)
            f.private = "private" in mods
            braces[pos] = Scope("func")
            events.append((i, f))
    return walk_scopes(c, braces, events, file_base)


def walk_scopes(c, braces, events, file_base):
    """"{" "}" をたどり、各関数の外側のスコープを決める。直接クラス（またはファイル）の中にある関数だけを返す。"""
    events.sort(key=lambda e: e[0])
    stack = [Scope("file", file_base)]
    out = []
    ei = 0
    positions = sorted(set([m.start() for m in re.finditer(r"[{}]", c)]))
    for p in positions + [len(c)]:
        while ei < len(events) and events[ei][0] < p:
            f = events[ei][1]
            ei += 1
            parent = stack[-1]
            if parent.kind not in ("file", "class"):
                continue   # ローカル関数・ラムダの中
            if f.category == "constructor" and parent.kind != "class":
                continue
            names = [s.name for s in stack if s.kind == "class" and s.name]
            if not names:
                names = [file_base]
            f.owner = names
            out.append(f)
        if p >= len(c):
            break
        if c[p] == "{":
            sc = braces.get(p)
            if sc is None:
                top = stack[-1]
                if top.kind == "class" and top.enum:
                    sc = Scope("class", None)   # enum の定数の本体
                else:
                    sc = Scope("block")
            stack.append(sc)
        elif len(stack) > 1:
            stack.pop()
    return out


def parse_java(c, file_base):
    """Java のメソッド・コンストラクタを探す。[Func]。"""
    braces = {}
    for m in re.finditer(r"(?<![\w.$])(class|interface|enum|record)\s+([A-Za-z_$][\w$]*)", c):
        i = m.end()
        n = len(c)
        while i < n and c[i] not in "{;":
            if c[i] == "(":
                i = match_paren(c, i)
            i += 1
        if i < n and c[i] == "{":
            braces[i] = Scope("class", m.group(2), enum=m.group(1) == "enum")
    for m in re.finditer(r"\bnew\s+[\w$.]+\s*(?:<[^;{}()]*>)?\s*\(", c):
        close = match_paren(c, m.end() - 1)
        j = skip_ws(c, close + 1)
        if c[j:j + 1] == "{":
            braces[j] = Scope("class", None)
    # クラスの本体の直下で、メンバーの頭（直前の ; { } の後ろから "{" まで）を見てメソッドを探す
    stack = [Scope("file", file_base)]
    member_start = 0
    out = []
    n = len(c)
    i = 0
    while i < n:
        ch = c[i]
        if ch == "{":
            top = stack[-1]
            sc = braces.get(i)
            if sc is None and top.kind == "class":
                if top.enum and top.consts:
                    sc = Scope("class", None)
                else:
                    f = java_member(c, member_start, i, top, stack)
                    if f is not None:
                        out.append(f)
                        sc = Scope("func")
                    else:
                        sc = Scope("block")
            elif sc is None:
                sc = Scope("block")
            stack.append(sc)
            member_start = i + 1
        elif ch == "}":
            if len(stack) > 1:
                stack.pop()
            member_start = i + 1
        elif ch == ";":
            top = stack[-1]
            if top.kind == "class" and top.consts:
                top.consts = False
            member_start = i + 1
        i += 1
    return out


def java_member(c, s, b, cls, stack):
    """クラスの本体の直下の c[s:b]（"{" の前）がメソッド・コンストラクタの頭なら Func。"""
    head = c[s:b]
    # アノテーションを空白にする（引数の括弧を含む）
    h = list(head)
    for m in re.finditer(r"@[\w$.]+", head):
        e = m.end()
        k = e
        while k < len(head) and head[k] in " \t\r\n":
            k += 1
        if k < len(head) and head[k] == "(" and not re.match(r"@interface\b", head[m.start():]):
            e = match_paren(head, k) + 1
        for x in range(m.start(), min(e, len(head))):
            if h[x] != "\n":
                h[x] = " "
    head2 = "".join(h)
    if "=" in head2 or "->" in head2:
        return None
    mm = re.search(r"([A-Za-z_$][\w$]*)\s*\(([^()]*)\)\s*(?:throws\s+[\w$.,\s<>?]+)?\s*$", head2)
    if not mm:
        return None
    name = mm.group(1)
    if name in JAVA_NOT_METHOD:
        return None
    before = head2[:mm.start(1)].strip()
    mods_words = re.findall(r"[A-Za-z_$][\w$]*", re.sub(r"<[^<>]*(?:<[^<>]*>[^<>]*)*>", " ", before))
    ctor = name == cls.name and all(w in JAVA_MODIFIERS for w in mods_words)
    if not ctor and not [w for w in mods_words if w not in JAVA_MODIFIERS]:
        return None   # 戻り値の型がない（コンストラクタでもない）
    f = Func("java", "<init>" if ctor else name, s + mm.start(1), b, "block")
    f.name_pos = s + mm.start(1)
    f.params = mm.group(2)
    f.java_ctor = ctor
    f.private = "private" in mods_words
    if ctor:
        f.category = "constructor"
    elif object_method(name, mm.group(2)):
        f.category = "objectMethod"
    f.owner = [x.name for x in stack if x.kind == "class" and x.name] or [stack[0].name]
    return f


# ---------------------------------------------------------------------------
# 書き換えの位置
# ---------------------------------------------------------------------------
CALLER_SEP = " <- "        # メッセージと呼び出し元の間
JAVA_STACK_VAR = "addLogStack"   # Java で呼び出し元を取るときのローカル変数


def log_literal(lang, message):
    """メッセージの文字列リテラル（"..."）。"""
    msg = message.replace("\\", "\\\\").replace('"', '\\"')
    if lang == "kotlin":
        msg = msg.replace("$", "\\$")
    return '"%s"' % msg


def log_stmt(lang, message, caller=None):
    """足すログの文（行末の目印を含む）。

    caller: None（呼び出し元を出さない）/ "prop"（Kotlin で Timber.treeCount、Timber 5）/ "fun"（Timber.treeCount()、
    Timber 4 の Kotlin と Java）。呼び出し元は、その関数のスタックトレースの 1 つ上のフレーム。Tree を植えていない
    ときは取らない。書式（%s）を使うので、メッセージの % は %% にする。"""
    if caller is None:
        lit = log_literal(lang, message)
        return ("Timber.v(%s) %s" if lang == "kotlin" else "Timber.v(%s); %s") % (lit, MARKER)
    lit = log_literal(lang, message.replace("%", "%%") + CALLER_SEP + "%s")
    if lang == "kotlin":
        count = "Timber.treeCount()" if caller == "fun" else "Timber.treeCount"
        return "if (%s > 0) Timber.v(%s, Throwable().stackTrace.getOrNull(1)) %s" % (count, lit, MARKER)
    v = JAVA_STACK_VAR
    return ("if (Timber.treeCount() > 0) { StackTraceElement[] %s = new Throwable().getStackTrace(); "
            "Timber.v(%s, %s.length > 1 ? %s[1] : null); } %s" % (v, lit, v, v, MARKER))


def indent_unit(sf):
    tabs = len(re.findall(r"^\t", sf.text, re.M))
    spaces = len(re.findall(r"^ ", sf.text, re.M))
    return "\t" if tabs > spaces else "    "


def body_indent(sf, c, open_pos, decl_indent, unit):
    """本体の 1 行目の字下げ（本体に行がなければ宣言の字下げ + 1 段）。"""
    k = sf.line_no(open_pos) + 1
    while k <= len(sf.starts):
        s = sf.starts[k - 1]
        text = c[s:sf.line_end(k)]
        if text.strip():
            ind = re.match(r"[ \t]*", sf.text[s:]).group(0)
            if not text.lstrip().startswith("}") and len(ind) > len(decl_indent):
                return ind
            break
        k += 1
    return decl_indent + unit


LOG_START_RE = re.compile(r"Timber\.v\(|if \(Timber\.treeCount\b")   # このツールが足す文の始まり


def already_logged(sf, c, pos):
    """位置 pos（本体の "{" の直後など）の後ろの最初の文が、このツールのログか（コメントは飛ばす）。

    ログなら、その文の (開始, 目印の終わり)。ログでなければ False。"""
    j = skip_ws(c, pos)
    e = sf.text.find("\n", j)
    line = sf.text[j:len(sf.text) if e < 0 else e]
    if not (LOG_START_RE.match(line) and MARKER in line):
        return False
    return (j, j + line.index(MARKER) + len(MARKER))


def plan_block(sf, c, f, stmt, unit):
    """ブロックの本体の先頭に足す編集 [(開始, 終わり, 置き換え)]。(edits, state, reason)。"""
    b = f.body
    insert_after = b + 1
    if f.java_ctor:
        j = skip_ws(c, b + 1)
        if re.match(r"(?:super|this)\s*\(", c[j:]):
            p = match_paren(c, c.index("(", j))
            k = skip_ws(c, p + 1)
            if c[k:k + 1] == ";":
                insert_after = k + 1
    if f.lang == "kotlin" and f.kind == "block":
        j = skip_ws(c, b + 1)
        if re.match(r"contract\s*[({]", c[j:]):
            return None, "review", "最初の文が contract のため、前に文を置けません"
    lit = already_logged(sf, c, insert_after)
    if lit is not False:
        return lit, "exists", ""
    decl_indent = sf.indent_of(f.pos)
    ind = body_indent(sf, c, insert_after - 1, decl_indent, unit)
    nl = sf.nl
    line = sf.line_no(insert_after - 1)
    eol = sf.line_end(line)
    rest = c[insert_after:eol]
    if not rest.strip():
        # "{" の後ろが空（コメントだけを含む）: 次の行に足す
        if eol == len(sf.text) and not sf.text.endswith("\n"):
            return [(eol, eol, nl + ind + stmt)], "add", ""
        return [(eol, eol, ind + stmt + nl)], "add", ""
    j = insert_after
    while j < eol and c[j] in " \t":
        j += 1
    if c[j] == "}":
        # 空の本体 {} / { }
        return [(insert_after, j, nl + ind + stmt + nl + sf.indent_of(j))], "add", ""
    # "{" と同じ行に文がある: 改行して足す。本体の "}" も同じ行にあれば、次の行に送る
    edits = [(insert_after, j, nl + ind + stmt + nl + ind)]
    close = match_brace(c, b)
    if close < len(c) and close < eol:
        k = close
        while k > j and c[k - 1] in " \t":
            k -= 1
        if k > j:
            edits.append((k, close, nl + sf.indent_of(f.pos)))
    return edits, "add", ""


def expr_end(c, s):
    """式本体の式の終わり（最後の文字の次の位置）。終わりが分からなければ -1。"""
    n = len(c)
    i, depth = s, 0
    last = -1
    while i < n:
        ch = c[i]
        if ch in "([{":
            depth += 1
        elif ch in ")]}":
            if depth == 0:
                break
            depth -= 1
        elif ch == ";" and depth == 0:
            break
        elif ch == "\n" and depth == 0:
            prev = c[s:i].rstrip()
            j = skip_ws(c, i)
            if j >= n:
                break
            if CONT_END_RE.search(prev) and not prev.endswith("!!") and not re.search(r"(?:\+\+|--)$", prev):
                i = j
                continue
            if prev.endswith(")"):
                o = match_paren_back(c, s + len(prev) - 1)
                if o >= 0 and re.search(r"\b(?:if|while|for|catch)\s*$", c[:o]):
                    i = j
                    continue
            if CONT_START_RE.match(c[j:j + 8]):
                i = j
                continue
            break
        if not ch.isspace():
            last = i
        i += 1
    if depth != 0 or last < s:
        return -1
    return last + 1


def plan_expr(sf, c, f, stmt, unit):
    """式本体（fun f(): T = x）をブロックにして足す。"""
    if not f.ret_type:
        return None, "review", "式本体で、戻り値の型が書かれていません（型を書くか、ブロックの本体にすると追加できます）"
    eq = f.body
    s = skip_ws(c, eq + 1)
    e = expr_end(c, s)
    if e < 0:
        return None, "review", "式本体の終わりを決められません"
    a = eq
    while a > 0 and c[a - 1] in " \t":
        a -= 1
    decl_indent = sf.indent_of(f.pos)
    ind = decl_indent + unit
    nl = sf.nl
    expr = sf.text[s:e]
    rep = " {" + nl + ind + stmt + nl + ind + "return " + expr + nl + decl_indent + "}"
    return [(a, e, rep)], "convert", ""


def import_edit(sf, c, lang):
    """import timber.log.Timber を足す編集。(edits, 衝突の理由)。足さなくてよければ ([], "")。"""
    imports = list(re.finditer(r"^[ \t]*import[ \t]+(static[ \t]+)?(\w+(?:\.\w+)*(?:\.\*)?)(?:[ \t]+as[ \t]+(\w+))?",
                               c, re.M))
    for m in imports:
        path = m.group(2)
        if m.group(1):
            continue
        if path in (TIMBER_IMPORT, "timber.log.*"):
            return [], ""
        alias = m.group(3)
        if (alias or path.split(".")[-1]) == "Timber":
            return None, "別の Timber を import しています（%s）" % path
    pm = re.search(r"^[ \t]*package[ \t]+([\w.]+)", c, re.M)
    if pm and pm.group(1) == "timber.log":
        return [], ""
    semi = ";" if lang == "java" else ""
    line_text = "import %s%s %s" % (TIMBER_IMPORT, semi, MARKER)
    nl = sf.nl
    normal = [m for m in imports if not m.group(1)]
    if normal:
        after = [m for m in normal if m.group(2) > TIMBER_IMPORT]
        if after:
            p = sf.line_start(after[0].start())
            return [(p, p, line_text + nl)], ""
        last = normal[-1]
        e = sf.line_end(sf.line_no(last.start()))
        if e == len(sf.text) and not sf.text.endswith("\n"):
            return [(e, e, nl + line_text)], ""
        return [(e, e, line_text + nl)], ""
    if imports:
        p = sf.line_start(imports[0].start())
        return [(p, p, line_text + nl)], ""
    if pm:
        e = sf.line_end(sf.line_no(pm.start()))
        line = sf.line_no(pm.start())
        end_of_text = sf.starts[line - 1] + len(sf.line(line))
        return [(end_of_text, end_of_text, nl + nl + line_text)], ""
    fa = list(re.finditer(r"^[ \t]*@file:", c, re.M))
    if fa:
        line = sf.line_no(fa[-1].start())
        end_of_text = sf.starts[line - 1] + len(sf.line(line))
        return [(end_of_text, end_of_text, nl + nl + line_text)], ""
    return [(0, 0, line_text + nl + nl)], ""


# ---------------------------------------------------------------------------
# 計画
# ---------------------------------------------------------------------------
def apply_edits(text, edits):
    for s, e, rep in sorted(edits, key=lambda x: (x[0], x[1]), reverse=True):
        text = text[:s] + rep + text[e:]
    return text


def preview(sf, edits):
    """変更の前後 [{"t": "ctx" / "del" / "add", "line", "text"}]。"""
    lo = min(s for s, _, _ in edits)
    hi = max(e for _, e, _ in edits)
    first = max(1, sf.line_no(lo) - 1)
    last = sf.line_no(max(lo, hi - 1)) if hi > lo else sf.line_no(lo)
    last = min(len(sf.starts), last + 1)
    seg_s, seg_e = sf.starts[first - 1], sf.line_end(last)
    seg = sf.text[seg_s:seg_e]
    new = apply_edits(seg, [(s - seg_s, e - seg_s, r) for s, e, r in edits])
    a = [x.rstrip("\r") for x in seg.split("\n")]
    b = [x.rstrip("\r") for x in new.split("\n")]
    if seg.endswith("\n"):
        a.pop()
        if b and b[-1] == "":
            b.pop()
    rows = []
    for op, i1, i2, j1, j2 in difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
        if op == "equal":
            rows += [{"t": "ctx", "line": first + i, "text": a[i]} for i in range(i1, i2)]
            continue
        rows += [{"t": "del", "line": first + i, "text": a[i]} for i in range(i1, i2)]
        rows += [{"t": "add", "line": None, "text": b[j]} for j in range(j1, j2)]
    return rows


def change_id(rel, line, name):
    return "%s:%s:%s" % (rel, line, name)


def message_of(f):
    return ".".join(f.owner + [f.name])


def excluded_reason(f, opts):
    if f.category == "constructor" and not opts.get("constructors"):
        return "コンストラクタ・init は既定で対象外です（--include-constructors で含めます）"
    if f.category == "composable" and not opts.get("composable"):
        return "@Composable の関数は既定で対象外です（--include-composable で含めます）"
    if f.category == "objectMethod" and not opts.get("object_methods"):
        return "toString / equals / hashCode は既定で対象外です（--include-object-methods で含めます）"
    if f.private and opts.get("exclude_private"):
        return "private の関数です（--exclude-private を指定しています）"
    return ""


def scan_files(root, includes, excludes, variant, include_tests, langs, remove, opts=None):
    """対象のファイル [(絶対パス, 相対パス, 言語, バリアントの説明)] と、対象外にした数・警告・Timber のあるモジュール・
    対象外にしたファイル [(相対パス, 言語, 理由の種類, 補足)]。"""
    excludes = list(excludes)
    modules = av.find_modules(root, excludes)
    index = av.SourceSetIndex(root, modules)
    if variant:
        av.variant_plans(modules, variant)   # 見つからないバリアント名なら VariantError
    files = find_files(root, includes, excludes, index)
    warnings = []
    ctxs = sorted({ctx_of(loc) for _, _, _, locs in files for loc in locs}, key=lambda x: (x[0] or "", x[1]))
    variants, ctx_mask, plans = plan_masks(modules, ctxs, warnings)
    all_mask = (1 << len(variants)) - 1
    sel = [v[0] for v in variants].index(variant) if variant else None
    timber = None if remove else TimberDeps(root, modules, excludes)
    no_timber = Counter()   # Timber のないモジュール → ファイルの数
    unknown_version = Counter()   # Timber のバージョンを読めないモジュール → Kotlin のファイルの数
    opts = opts or {}
    out = []
    skipped = Counter()
    skipped_files = []

    def skip(kind, detail=""):
        skipped[kind] += 1
        if not remove:
            skipped_files.append((rel, lang, kind, detail))

    for path, rel, lang, locs in files:
        if lang not in langs:
            skip("lang")
            continue
        m = 0
        for loc in locs:
            m |= ctx_mask[ctx_of(loc)]
        label = mask_label(m, all_mask, variants)
        if not remove:
            if not include_tests and any(loc.is_test for loc in locs):
                skip("test")
                continue
            if not m:
                skip("outside")
                continue
            if sel is not None and not (m >> sel & 1):
                skip("variant", label)
                continue
            tm = 0
            for loc in locs:
                tm |= timber.mask(loc, plans)
            tm &= m
            if not tm or (sel is not None and not (tm >> sel & 1)):
                no_timber[locs[0].module] += 1
                skip("noTimber", timber.names([locs[0].module]))
                continue
            note = ""
            if tm != m:
                have = [i for i in range(len(variants)) if tm >> i & 1]
                lack = [i for i in range(len(variants)) if (m & ~tm) >> i & 1]
                note = ("Timber の依存は %s のバリアントだけにあります（%s ではコンパイルできません）"
                        % (av.describe_variant_set(have, variants) or ", ".join(variants[i][0] for i in have),
                           av.describe_variant_set(lack, variants) or ", ".join(variants[i][0] for i in lack)))
            caller = None
            if not opts.get("no_caller"):
                caller = "fun" if lang == "java" else timber.kotlin_style(locs[0].module)
                if lang == "kotlin" and timber.version_unknown(locs[0].module):
                    unknown_version[locs[0].module] += 1
            label = (label, note, caller)
        out.append((path, rel, lang, label))
    if timber is not None:
        if no_timber:
            warnings.append("Timber の依存（implementation / api）がないモジュールのファイルは書き換えません: %s（%d ファイル）"
                            % (timber.names(no_timber), sum(no_timber.values())))
        for rel in sorted(no_timber, key=lambda r: r or ""):
            src = timber.via_api(rel)
            if src:
                warnings.append("%s は %s の api から Timber を使えますが、%s の build.gradle に Timber の宣言がないため"
                                "対象にしていません" % (timber.names([rel]), timber.names(src), timber.names([rel])))
        if unknown_version:
            warnings.append("Timber のバージョンを build.gradle・バージョンカタログから読めないモジュールがあります: %s。"
                            "Kotlin の呼び出し元の判定は Timber 5 の書き方（Timber.treeCount）にしました。Timber 4 なら"
                            "コンパイルできないので、--no-caller を付けるか、書き込んだ後に Timber.treeCount() に直してください"
                            % timber.names(unknown_version))
        if not any(timber.sets.values()):
            warnings.append("Timber（com.jakewharton.timber:timber）を implementation / api で宣言しているモジュールが"
                            "見つかりません。依存に追加し、Application で Timber.plant(Timber.DebugTree()) を呼んでください")
    return (out, skipped, warnings, sorted(timber.names([r]) for r, v in timber.sets.items() if v) if timber else [],
            skipped_files)


TIMBER_GROUP, TIMBER_ARTIFACT = "com.jakewharton.timber", "timber"
# Timber を使えるとみなす設定（コンパイルのクラスパスに入るもの）。compileOnly は実行時に無いおそれ、runtimeOnly はコンパイルに入らない
TIMBER_KINDS = ("implementation", "api", "compile")


class TimberDeps(object):
    """モジュールごとに、Timber を宣言しているソースセット（implementation → main、debugImplementation → debug）。

    そのモジュールの build.gradle(.kts) に書いたものだけを数える（依存先のモジュールの api から届くものは数えない）。"""

    def __init__(self, root, modules, excludes=()):
        self.modules = modules
        catalogs = av.find_catalogs(root, excludes)
        self.sets = {}       # モジュールの相対ディレクトリ → {ソースセット名}
        self.api = set()     # Timber を api（compile）で公開しているモジュール
        self.texts = {}
        self.majors = {}     # モジュールの相対ディレクトリ → {Timber のメジャーバージョン}
        catalog_majors = set()
        for cat in catalogs.values():
            for key, coord in cat.libs.items():
                if re.match(r"%s:%s(?::|$)" % (re.escape(TIMBER_GROUP), TIMBER_ARTIFACT), coord):
                    vm = re.match(r"\s*(\d+)", cat.lib_versions.get(key, ""))
                    if vm:
                        catalog_majors.add(int(vm.group(1)))
        for rel in modules:
            path = av.build_file(root, rel)
            text = av.read_text(path)[0] if path else ""
            self.texts[rel] = text
            decl = av.declared_library(text, catalogs, TIMBER_GROUP, TIMBER_ARTIFACT)
            self.sets[rel] = {ss for ss, kind in decl if kind in TIMBER_KINDS}
            if any(kind in ("api", "compile") for _, kind in decl):
                self.api.add(rel)
            if decl:
                # 直接書いた座標・マップの書き方の版を読む。直接書いていなければ（カタログの参照）、カタログの版
                body = av.strip_comments(text)
                direct = re.findall(r"com\.jakewharton\.timber:timber\b(?::(\d*))?", body)
                direct += re.findall(
                    r"group\s*[:=]\s*[\"']com\.jakewharton\.timber[\"']\s*,\s*name\s*[:=]\s*[\"']timber[\"']"
                    r"(?:\s*,\s*version\s*[:=]\s*[\"']?(\d*))?", body)
                if direct:
                    self.majors[rel] = {int(x) for x in direct if x}
                else:
                    self.majors[rel] = set(catalog_majors)

    def version_unknown(self, rel):
        return not self.majors.get(rel)

    def kotlin_style(self, rel):
        """Kotlin から Tree の数を読む書き方。Timber 4 だけなら "fun"（treeCount()）、それ以外は "prop"（treeCount）。"""
        majors = self.majors.get(rel) or set()
        return "fun" if majors and max(majors) < 5 else "prop"

    def names(self, rels):
        return ", ".join(sorted(av.module_label(self.modules, r) for r in rels))

    def mask(self, loc, plans):
        """ファイルの場所 loc で Timber が使えるバリアントのビットマスク。"""
        decl = self.sets.get(loc.module) or set()
        if not decl:
            return 0
        kind = loc.test_kind
        m = 0
        for v, (_, _, _, sets) in enumerate(plans):
            if sets is None:
                m |= 1 << v   # バリアントを読み取れない: 宣言があれば使えるとみなす
                continue
            ms = sets.get(loc.module) or {}
            names = set(ms.get("main", []))
            if kind:
                names |= set(ms.get(kind, []))
            if decl & names:
                m |= 1 << v
        return m

    def via_api(self, rel):
        """自分では宣言せず、依存先のモジュールの api から Timber が届くモジュールなら、その依存先 [相対ディレクトリ]。"""
        def key(name):   # :feature-login と projects.featureLogin を同じにする
            return re.sub(r"[-_]", "", name.lstrip(":~").lower())
        by_name = {mod.name: r for r, mod in self.modules.items()}
        by_key = {key(mod.name): r for r, mod in self.modules.items()}
        out = []
        for target, kind in av.project_dependencies(self.texts.get(rel, "")):
            r = by_key.get(key(target)) if target.startswith("~") else by_name.get(target)
            if r is not None and r in self.api and kind in TIMBER_KINDS and r not in out:
                out.append(r)
        return out


def plan_file_add(sf, rel, lang, label, opts, prefix=DEFAULT_PREFIX):
    label, note, caller = label if isinstance(label, tuple) else (label, "", None)
    c = clean_source(sf.text, kotlin=lang == "kotlin")
    sf.unbalanced = c.count("{") != c.count("}")
    base = os.path.splitext(os.path.basename(rel))[0]
    funcs = parse_kotlin(c, base) if lang == "kotlin" else parse_java(c, base)
    unit = indent_unit(sf)
    imp, conflict = import_edit(sf, c, lang)
    changes = []
    for f in funcs:
        if f.name is None:
            f.name = sf.text[f.name_pos:f.name_pos + f.name_len].strip("`")
        f.message = message_of(f)
        line = sf.line_no(getattr(f, "name_pos", f.pos))
        ch = OrderedDict([
            ("id", change_id(rel, line, f.message)), ("state", "excluded"), ("lang", lang), ("file", rel),
            ("line", line), ("name", f.message), ("category", f.category), ("private", f.private),
            ("variants", label), ("reason", ""), ("lines", []), ("selected", False),
            ("message", prefix + f.message),
        ])
        changes.append(ch)
        why = excluded_reason(f, opts)
        if why:
            ch["reason"] = why
            continue
        if conflict:
            ch["state"], ch["reason"] = "review", conflict
            continue
        token = "\x00%d\x00" % len(changes)
        text = "%s%s (%s:%s)" % (prefix, f.message, os.path.basename(rel), token)
        stmt = log_stmt(lang, text, caller)
        if f.kind == "expr":
            edits, state, why = plan_expr(sf, c, f, stmt, unit)
        else:
            edits, state, why = plan_block(sf, c, f, stmt, unit)
        if state == "exists":
            if edits:
                # すでにあるログ: 行番号・関数名・接頭辞が今のものと違えば直す（同じなら、行が決まってから「すでにある」に戻す）
                a, b = edits
                ch["_old"] = sf.text[a:b]
                edits = [(a, b, stmt)]
                state = "update"
            ch["reason"] = ""
        ch["state"], ch["reason"] = state, why or (note if state in ("add", "convert") else "")
        ch["message"] = text + (CALLER_SEP + "<呼び出し元>" if caller else "")
        if edits:
            ch["_tmpl"] = edits
    return changes, (imp or [])


# 書き換えないファイルの理由（HTML の「書き換えないファイル・注意」のタブと JSON の skippedFiles）
SKIP_REASONS = OrderedDict([
    ("test", "テストのソースセットのファイルです（--include-tests で含めます）"),
    ("outside", "どのビルドバリアントにも入らない場所のファイルです"),
    ("variant", "--variant で指定したバリアントに入らないファイルです"),
    ("noTimber", "Timber（implementation / api）を宣言していないモジュールのファイルです"),
    ("lang", "--lang で対象外にした言語のファイルです"),
    ("unreadable", "UTF-8 として読めないファイルです"),
    ("noFunctions", "ログを足す候補の関数が見つかりませんでした（関数がない・本体のない宣言だけ・ローカル関数だけなど）"),
    ("unbalanced", "{ と } の数が合わないため、関数を見落としている可能性があります（ログが足りなければ手で確認してください）"),
])


# 足したログの行（呼び出し元を付けた形を含む）。最初の文字列リテラルがメッセージ
REMOVE_LINE_RE = re.compile(r"^[ \t]*(?:Timber\.v\(|if \(Timber\.treeCount\b)[^\"\n]*(\"(?:[^\"\\\n]|\\.)*\")[^\n]*"
                            + re.escape(MARKER) + r"[ \t]*\r?$")
REMOVE_IMPORT_RE = re.compile(r"^[ \t]*import[ \t]+timber\.log\.Timber;?[ \t]*" + re.escape(MARKER) + r"[ \t]*\r?$")


def plan_file_remove(sf, rel, lang, label):
    changes = []
    import_edits = []
    for k in range(1, len(sf.starts) + 1):
        text = sf.line(k)
        if MARKER not in text:
            continue
        s, e = sf.starts[k - 1], sf.line_end(k)
        if e == len(sf.text) and not sf.text.endswith("\n") and k > 1:
            s = sf.line_end(k - 1) - (2 if sf.text[s - 2:s] == "\r\n" else 1)   # 前の行の改行ごと消す
        if REMOVE_IMPORT_RE.match(text):
            # 足したときの空行（前後が空行）も 1 行消す
            total = len(sf.starts)
            prev_blank = k > 1 and not sf.line(k - 1).strip()
            next_blank = k < total and not sf.line(k + 1).strip()
            if prev_blank and (next_blank or k == total):
                s = sf.starts[k - 2]
            elif k == 1 and next_blank:
                e = sf.line_end(k + 1)
            import_edits.append((s, e, ""))
            continue
        m = REMOVE_LINE_RE.match(text)
        if not m:
            continue
        try:
            msg = json.loads(m.group(1).replace("\\$", "$"))
        except ValueError:
            msg = m.group(1)
        if "treeCount" in text and msg.endswith(CALLER_SEP + "%s"):
            msg = msg[:-len(CALLER_SEP + "%s")].replace("%%", "%")
        ch = OrderedDict([
            ("id", change_id(rel, k, msg)), ("state", "remove"), ("lang", lang), ("file", rel), ("line", k),
            ("name", msg), ("category", ""), ("private", False), ("variants", label), ("reason", ""),
            ("lines", []), ("selected", False), ("message", msg),
        ])
        ch["edits"] = [(s, e, "")]
        ch["lines"] = preview(sf, ch["edits"])
        changes.append(ch)
    return changes, import_edits


def final_lines(sf, edits):
    """編集 edits を当てた後の行番号を求める関数 f(位置, 置き換えの中の位置) を返す。"""
    edits = sorted(edits, key=lambda x: (x[0], x[1]))
    starts = [e[0] for e in edits]
    acc = [0]
    for s, e, r in edits:
        acc.append(acc[-1] + r.count("\n") - sf.text.count("\n", s, e))

    def line_of(pos, rep_text=None, k=0):
        i = bisect.bisect_left(starts, pos) if rep_text is not None else bisect.bisect_right(starts, pos)
        # pos より前で終わる編集の改行の増減（同じ位置の編集は、置き換えの中の位置なら含めない）
        delta = acc[i]
        return sf.line_no(pos) + delta + (rep_text[:k].count("\n") if rep_text is not None else 0)
    return line_of


def resolve_lines(changes, sfs, imports):
    """ログのメッセージの行番号（仮の印）を、書き換えた後のファイルの行番号にする。

    選んだ変更は、同じファイルの選んだ変更（と import）をすべて当てた後の行。選んでいない変更は、
    適用できる変更をすべて当てた後の行（プレビュー用）。すでにあるログ（update）は、直した後のリテラルが今と
    同じなら「すでにある」に戻す。"""
    by_file = OrderedDict()
    for ch in changes:
        if "_tmpl" in ch:
            by_file.setdefault(ch["file"], []).append(ch)
    for rel, chs in by_file.items():
        sf = sfs[rel]
        imp = imports.get(rel) or []
        for group in ([c for c in chs if c["selected"]], [c for c in chs if not c["selected"]]):
            if not group:
                continue
            base = [c for c in chs if c["selected"]] if group[0]["selected"] else \
                [c for c in chs if c["state"] in APPLICABLE]
            edits = [e for c in base for e in c["_tmpl"]] + (imp if base else [])
            line_of = final_lines(sf, edits)
            for ch in group:
                out = []
                for s, e, r in ch["_tmpl"]:
                    def sub(m, s=s, r=r):
                        return str(line_of(s, r, m.start()))
                    out.append((s, e, TOKEN_RE.sub(sub, r)))
                line = None
                for s, e, r in ch["_tmpl"]:
                    m = TOKEN_RE.search(r)
                    if m:
                        line = line_of(s, r, m.start())
                ch["message"] = TOKEN_RE.sub(str(line), ch["message"]) if line else ch["message"]
                if ch["state"] == "update" and out[0][2] == ch["_old"]:
                    ch["state"], ch["selected"] = "exists", False
                    continue
                ch["edits"] = out
                ch["lines"] = preview(sf, out)
    for ch in changes:
        ch.pop("_tmpl", None)
        ch.pop("_old", None)
        if ch["state"] not in APPLICABLE:
            ch.pop("edits", None)


def build_plan(project, langs=LANGS, includes=(), excludes=(), variant=None, include_tests=False,
               opts=None, select=None, remove=False, prefix=DEFAULT_PREFIX):
    """書き換えの計画を作る（ファイルには書き込まない）。"""
    t0 = time.time()
    opts = opts or {}
    files, skipped, warnings, timber_modules, skipped_files = scan_files(project, includes, excludes, variant,
                                                                         include_tests, langs, remove, opts)
    changes = []
    sfs = {}
    imports = {}
    unreadable = 0
    unbalanced = []
    for path, rel, lang, label in files:
        try:
            sf = SourceFile(path)
        except (OSError, UnicodeDecodeError):
            unreadable += 1
            if not remove:
                skipped_files.append((rel, lang, "unreadable", ""))
            continue
        if remove:
            if MARKER not in sf.text:
                continue
            chs, imp = plan_file_remove(sf, rel, lang, label)
        else:
            chs, imp = plan_file_add(sf, rel, lang, label, opts, prefix)
            if sf.unbalanced:
                unbalanced.append(rel)
                skipped_files.append((rel, lang, "unbalanced", "%d 件の関数を見つけました" % len(chs) if chs else ""))
            elif not chs:
                skipped_files.append((rel, lang, "noFunctions", ""))
        if chs or imp:
            sfs[rel] = sf
            imports[rel] = imp
            changes += chs
    # 同じ位置を 2 つの変更が書き換えるもの（通常は起きない）は、後のほうを外す
    taken = {}
    for ch in changes:
        if ch["state"] not in APPLICABLE:
            continue
        key = "_tmpl" if "_tmpl" in ch else "edits"
        spans = [(a, b) for a, b, _ in ch[key]]
        prev = taken.setdefault(ch["file"], [])
        if any(a < te and ts < b or (a == b == ts == te) for a, b in spans for ts, te in prev):
            ch["state"], ch["reason"], ch["lines"] = "review", "ほかの変更と同じ位置を書き換えます", []
            del ch[key]
            continue
        prev += spans
    if unbalanced:
        warnings.append("{ と } の数が合わず、関数を正しく見つけられていない可能性があるファイルがあります"
                        "（ログが足りない場合は、手で確認してください）: %s%s"
                        % (", ".join(unbalanced[:5]), " ほか %d ファイル" % (len(unbalanced) - 5)
                           if len(unbalanced) > 5 else ""))
    if unreadable:
        warnings.append("UTF-8 として読めない %d 個のファイルは対象外にしました" % unreadable)
    select_ids = None
    if select is not None:
        select_ids = set(select)
        missing = sorted(select_ids - {ch["id"] for ch in changes})
        if missing:
            warnings.append("--select の %d 件は、今回の対象に見つかりませんでした（例: %s）" % (len(missing), missing[0]))
    for ch in changes:
        ch["selected"] = ch["state"] in APPLICABLE and (select_ids is None or ch["id"] in select_ids)
    if not remove:
        resolve_lines(changes, sfs, imports)
    changes.sort(key=lambda x: (x["file"], x["line"], x["name"]))
    meta = OrderedDict([
        ("tool", TOOL_NAME), ("mode", "remove" if remove else "add"),
        ("project", os.path.abspath(project)),
        ("title", os.path.basename(os.path.abspath(project).rstrip(os.sep)) or project),
        ("generated", time.strftime("%Y-%m-%d %H:%M")),
        ("langs", [x for x in LANGS if x in langs]),
        ("includes", list(includes)), ("excludes", list(excludes)), ("variant", variant or ""),
        ("options", OrderedDict((k, bool(v)) for k, v in sorted(opts.items()))),
        ("prefix", "" if remove else prefix),
        ("includeTests", bool(include_tests)), ("select", select is not None),
        ("files", len(files)),
        ("skipped", OrderedDict((k, skipped[k]) for k in ("test", "outside", "variant", "lang", "noTimber")
                                if skipped[k])),
        ("timberModules", timber_modules),
        ("states", OrderedDict((s, sum(1 for x in changes if x["state"] == s)) for s in STATES)),
        ("selectedChanges", sum(1 for x in changes if x["selected"])),
        ("selectedFiles", len({x["file"] for x in changes if x["selected"]})),
        ("importFiles", 0),
        ("warnings", warnings),
        ("elapsed", 0),
    ])
    plan = {"meta": meta, "changes": changes, "_files": sfs, "_imports": imports,
            "skippedFiles": [OrderedDict([("file", rel), ("lang", lang), ("kind", kind), ("reason", SKIP_REASONS[kind]),
                                          ("detail", detail)])
                             for rel, lang, kind, detail in sorted(skipped_files)]}
    meta["importFiles"] = sum(1 for rel in new_texts(plan, imports_only=True))
    meta["elapsed"] = round(time.time() - t0, 2)
    return plan


def file_import_edits(plan, rel, selected):
    """ファイル rel の import の編集（足す・消す）。選んだ変更があるときだけ。"""
    imp = plan["_imports"].get(rel) or []
    if not imp or not selected:
        return []
    if plan["meta"]["mode"] == "add":
        return imp
    # 消すとき: 目印付きのログをすべて消し、ほかに Timber を使っていなければ import も消す
    sf = plan["_files"][rel]
    edits = [e for ch in selected for e in ch["edits"]]
    text = apply_edits(sf.text, edits + imp)
    c = clean_source(text, kotlin=rel.endswith(".kt"))
    return [] if re.search(r"\bTimber\b", c) else imp


def new_texts(plan, imports_only=False):
    """選んだ変更を当てた後のファイルの内容 {相対パス: (SourceFile, 新しい本文)}。"""
    by_file = OrderedDict()
    for ch in plan["changes"]:
        if ch["selected"]:
            by_file.setdefault(ch["file"], []).append(ch)
    out = OrderedDict()
    for rel in sorted(by_file):
        sf = plan["_files"][rel]
        imp = file_import_edits(plan, rel, by_file[rel])
        if imports_only:
            if imp:
                out[rel] = None
            continue
        edits = [e for ch in by_file[rel] for e in ch["edits"]] + imp
        out[rel] = (sf, apply_edits(sf.text, edits))
    return out


def split_lines(text):
    return re.findall(r"[^\n]*\n|[^\n]+$", text)


def make_patch(plan):
    """unified diff（対象のルートで git apply / patch -p1 できる）。"""
    out = []
    for rel, (sf, text) in new_texts(plan).items():
        bom = "\ufeff" if sf.bom else ""
        a = split_lines(bom + sf.text)
        b = split_lines(bom + text)
        for line in difflib.unified_diff(a, b, "a/" + rel, "b/" + rel, n=3):
            if line.startswith(("---", "+++")):
                out.append(line.rstrip("\n") + "\n")
            elif line.endswith("\n"):
                out.append(line)
            else:
                out.append(line + "\n\\ No newline at end of file\n")
    return "".join(out)


# ---------------------------------------------------------------------------
# 出力
# ---------------------------------------------------------------------------
def public_plan(plan):
    changes = [OrderedDict((k, v) for k, v in ch.items() if k != "edits") for ch in plan["changes"]]
    imports = sorted(rel for rel, imp in plan["_imports"].items() if imp)
    return OrderedDict([("meta", plan["meta"]), ("changes", changes), ("importFiles", imports),
                        ("skippedFiles", plan["skippedFiles"])])


def write_html(plan, out_path, patch):
    with open(TEMPLATE_PATH, "r", encoding="utf-8") as f:
        tpl = f.read()
    data = public_plan(plan)
    data["patchLines"] = patch.count("\n")
    data["labels"] = {"langs": LANG_LABELS, "states": STATE_LABELS, "categories": CATEGORY_LABELS}
    payload = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
    payload = payload.replace("</", "<\\/").replace("<!--", "<\\!--")
    payload = payload.replace("\u2028", "\\u2028").replace("\u2029", "\\u2029")
    if DATA_MARKER not in tpl:
        raise RuntimeError("template.html にデータの埋め込み位置がありません")
    with open(out_path, "w", encoding="utf-8") as f:
        f.write(tpl.replace(DATA_MARKER, payload, 1))


CSV_COLUMNS = ["id", "state", "selected", "lang", "file", "line", "name", "category", "private", "variants",
               "before", "after", "reason", "message"]


def write_csv(plan, out_path):
    with open(out_path, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(CSV_COLUMNS)
        for ch in plan["changes"]:
            before = "\n".join(r["text"] for r in ch["lines"] if r["t"] != "add")
            after = "\n".join(r["text"] for r in ch["lines"] if r["t"] != "del")
            w.writerow([ch["id"], STATE_LABELS[ch["state"]], "1" if ch["selected"] else "", LANG_LABELS[ch["lang"]],
                        ch["file"], ch["line"], ch["name"], CATEGORY_LABELS.get(ch["category"], ""),
                        "1" if ch["private"] else "", ch["variants"], before, after, ch["reason"],
                        ch.get("message", "")])


def write_json(plan, out_path):
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(public_plan(plan), f, ensure_ascii=False, indent=1)


def load_select(path):
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError) as e:
        raise InputError("--select を読み込めません: %s" % e)
    if not isinstance(data, dict) or data.get("tool") != TOOL_NAME or not isinstance(data.get("ids"), list):
        raise InputError("--select は、add-log の HTML で保存した選択の JSON を指定してください: %s" % path)
    return [str(x) for x in data["ids"]]


def print_summary(plan, out=None):
    out = out or sys.stderr
    meta = plan["meta"]
    print("対象: %s（%d ファイル）" % (meta["project"], meta["files"]), file=out)
    st = meta["states"]
    if meta["mode"] == "remove":
        print("  消すログ: %d 件" % st["remove"], file=out)
    else:
        print("  追加する: %d 件（うち式をブロックにする %d 件）／ 行番号などを直す %d ／ すでにある %d ／ 要確認 %d ／ 対象外 %d"
              % (st["add"] + st["convert"], st["convert"], st["update"], st["exists"], st["review"], st["excluded"]),
              file=out)
    sk = meta["skipped"]
    notes = []
    if sk.get("test"):
        notes.append("テスト %d" % sk["test"])
    if sk.get("outside"):
        notes.append("ビルド外 %d" % sk["outside"])
    if sk.get("variant"):
        notes.append("ほかのバリアント %d" % sk["variant"])
    if sk.get("noTimber"):
        notes.append("Timber のないモジュール %d" % sk["noTimber"])
    if notes:
        print("  書き換えないファイル: %s" % "、".join(notes), file=out)
    print("選んだ変更: %d 件（%d ファイル。import を変えるファイル %d）"
          % (meta["selectedChanges"], meta["selectedFiles"], meta["importFiles"]), file=out)
    for w in meta["warnings"]:
        print("注意: %s" % w, file=out)


def apply_plan(plan):
    """選んだ変更をファイルに書き込む。書き込んだファイルの数を返す。"""
    targets = new_texts(plan)
    for rel, (sf, _) in targets.items():
        with open(sf.path, "rb") as f:
            if f.read() != sf.raw:
                raise InputError("計画を作った後に変更されたため、書き込みをやめました: %s" % rel)
    for rel, (sf, text) in targets.items():
        with open(sf.path, "wb") as f:
            f.write(sf.encoded(text))
    return len(targets)


def fail(msg):
    print("エラー: %s" % msg, file=sys.stderr)
    return 2


def main(argv=None):
    ap = argparse.ArgumentParser(
        description="Kotlin / Java の関数の先頭に、呼ばれたことを示す Timber の verbose ログ"
                    "（Timber.v(\"クラス名.関数名\")）を足します。既定では書き込まず、差分（.patch）と"
                    " HTML のプレビューを出力します。")
    ap.add_argument("project", help="対象の Android プロジェクトのルート")
    ap.add_argument("--remove", action="store_true", help="このツールで足したログ（目印 %s の行）を消す" % MARKER)
    ap.add_argument("--lang", action="append", choices=LANGS, help="対象の言語（kotlin / java）。複数指定可。既定は両方")
    ap.add_argument("--include", action="append", default=[], metavar="GLOB",
                    help="このパス（ルートからの相対, glob）のファイルだけを対象にする。複数指定可")
    ap.add_argument("--exclude", action="append", default=[], metavar="GLOB",
                    help="対象から外すパス（ルートからの相対, glob）。複数指定可")
    ap.add_argument("--variant", help="このビルドバリアントに入るファイルだけを対象にする（例: freeDebug）")
    ap.add_argument("--list-variants", action="store_true", help="ビルドバリアントの一覧を表示して終了する")
    ap.add_argument("--include-tests", action="store_true",
                    help="テスト（test / androidTest / testFixtures）のファイルも対象にする")
    ap.add_argument("--include-constructors", action="store_true",
                    help="コンストラクタ（Kotlin の init・セカンダリコンストラクタを含む）にも足す")
    ap.add_argument("--include-composable", action="store_true", help="@Composable の関数にも足す")
    ap.add_argument("--include-object-methods", action="store_true", help="toString / equals / hashCode にも足す")
    ap.add_argument("--exclude-private", action="store_true", help="private の関数には足さない")
    ap.add_argument("--no-caller", action="store_true",
                    help="呼び出し元（スタックトレースの 1 つ上のフレーム）をメッセージに付けない")
    ap.add_argument("--prefix", default=DEFAULT_PREFIX,
                    help="メッセージの先頭に付ける文字列。Logcat でこのツールのログだけを絞り込むのに使う"
                         "（既定: \"%s\"。\"\" で付けない）" % DEFAULT_PREFIX)
    ap.add_argument("--select", metavar="JSON", help="HTML の「選択を保存」で保存した JSON。選んだ変更だけを当てる")
    ap.add_argument("-o", "--output", default="add-log.html", help="出力 HTML（既定: add-log.html）")
    ap.add_argument("--patch", default="add-log.patch", help="出力する差分（既定: add-log.patch）")
    ap.add_argument("--csv", help="変更の一覧を CSV でも出力する場合のパス")
    ap.add_argument("--json", help="変更の一覧を JSON でも出力する場合のパス")
    ap.add_argument("--apply", action="store_true", help="選んだ変更を対象のファイルに書き込む（既定は書き込まない）")
    ap.add_argument("-y", "--yes", action="store_true", help="--apply の確認を省略する")
    ap.add_argument("-q", "--quiet", action="store_true", help="サマリーの表示を抑制する")
    args = ap.parse_args(argv)

    if not os.path.isdir(args.project):
        return fail("ディレクトリが見つかりません: %s" % args.project)
    if args.list_variants:
        lines = av.describe_variants(av.find_modules(args.project, args.exclude))
        print("\n".join(lines) if lines else "ビルドバリアントが見つかりません（Gradle の android { } を読み取れません）")
        return 0
    if re.search(r"[\x00-\x1f\x7f\u2028\u2029]", args.prefix):
        return fail("--prefix に改行・制御文字は使えません")
    opts = {"constructors": args.include_constructors, "composable": args.include_composable,
            "object_methods": args.include_object_methods, "exclude_private": args.exclude_private,
            "no_caller": args.no_caller}
    try:
        select = load_select(args.select) if args.select else None
        plan = build_plan(args.project, args.lang or LANGS, args.include, args.exclude, args.variant,
                          args.include_tests, opts, select, args.remove, args.prefix)
    except InputError as e:
        return fail(str(e))
    except av.VariantError as e:
        return fail(str(e))
    patch = make_patch(plan)
    with open(args.patch, "w", encoding="utf-8", newline="") as f:
        f.write(patch)
    write_html(plan, args.output, patch)
    outputs = [("HTML", args.output), ("差分", args.patch)]
    if args.csv:
        write_csv(plan, args.csv)
        outputs.append(("CSV", args.csv))
    if args.json:
        write_json(plan, args.json)
        outputs.append(("JSON", args.json))
    if not args.quiet:
        print_summary(plan)
        for label, path in outputs:
            print("%s: %s" % (label, os.path.abspath(path)), file=sys.stderr)

    n = plan["meta"]["selectedChanges"]
    if not args.apply:
        if not args.quiet and n:
            print("ファイルは書き換えていません。書き込むには --apply を指定してください"
                  "（差分は対象のルートで git apply でも当てられます）", file=sys.stderr)
        return 0
    if not n:
        print("書き込む変更はありません", file=sys.stderr)
        return 0
    if not args.yes:
        if not sys.stdin.isatty():
            return fail("確認できないため書き込みません。-y を指定してください")
        ans = input("%d 件の変更を %d 個のファイルに書き込みます。よろしいですか？ [y/N] "
                    % (n, plan["meta"]["selectedFiles"]))
        if ans.strip().lower() not in ("y", "yes"):
            print("書き込みをやめました", file=sys.stderr)
            return 0
    try:
        written = apply_plan(plan)
    except InputError as e:
        return fail(str(e))
    except OSError as e:
        return fail("書き込めません: %s" % e)
    if not args.quiet:
        print("%d 個のファイルに書き込みました。ビルドして確かめてください" % written, file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
