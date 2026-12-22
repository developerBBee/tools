#!/usr/bin/env python3
"""
android-hardcoded: コードに直接書かれた文字列（ハードコードされた文字列）と数値（マジックナンバー）を検出し、
ローカルで開ける単一 HTML（と CSV / JSON）に一覧化する静的解析ツール。

- Python 3.8+ 標準ライブラリのみで動作（追加インストール不要・ネットワーク通信なし）
- 対象: Kotlin / Java の文字列・数値のリテラルと、XML（レイアウト・メニュー・設定画面・ナビゲーション・
  AndroidManifest.xml）の画面に出る属性（android:text など）に直接書いた文字列
- 判定の区分
    ui     … 画面に出る文字列（setText・Toast・Compose の Text などに直接渡すもの、XML の属性）
    text   … 要確認の文字列（日本語を含み、画面に出るかをツールだけでは言い切れないもの）
    string … その他の文字列（引数・ログ・例外・キーなど。用途を付ける）
    magic  … マジックナンバー（条件・計算・位置引数などの数値）
    named  … 参考の数値（名前付き引数・変数の初期値・16.dp など、名前や単位で意味が分かるもの）
- 変数・定数に入れた文字列（val x = "…"、const val、引数の既定値、x = "…"）は検出しない。引数に直接書いた文字列は
  検出する。view.text = "…" のように画面に出るプロパティへの代入は「画面に出る文字列」にする
- 0・1・-1、const / static final の宣言、アノテーションの引数の数値は検出しない
- 正規表現と括弧の対応による軽量な解析。型の解決はしない（README の「制限事項」を参照）

使い方:
    python3 hardcoded.py <プロジェクトのルート> [-o 出力.html] [--csv 出力.csv] [--json 出力.json]
                         [--compare 前回.json] [--only strings|numbers] [--include-tests]
                         [--ui-call NAME[:N]] [--ignore-number N] [--variant NAME] [--exclude GLOB] ...
"""
import argparse
import csv
import datetime
import fnmatch
import html
import json
import os
import re
import sys
import time
from collections import Counter, OrderedDict

TOOL_NAME = "android-hardcoded"
TOOL_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(TOOL_DIR, os.pardir, "android-common"))
try:
    import android_variants as av
except ImportError:  # pragma: no cover
    raise SystemExit("android-common/android_variants.py が見つかりません。"
                     "android-hardcoded と android-common を同じディレクトリに置いてください。")
TEMPLATE_PATH = os.path.join(TOOL_DIR, "template.html")
DATA_MARKER = "/*__HARDCODED_DATA__*/null"

STATUSES = ["ui", "text", "string", "magic", "named"]
STATUS_LABELS = {"ui": "画面に出る文字列", "text": "要確認の文字列", "string": "その他の文字列",
                 "magic": "マジックナンバー", "named": "参考の数値"}
USES = OrderedDict([
    ("ui", "画面"), ("log", "ログ"), ("exception", "例外・検査"), ("annotation", "アノテーション"),
    ("key", "キー"), ("compare", "条件・比較"), ("calc", "計算"), ("index", "添字"),
    ("arg", "引数"), ("value", "変数・プロパティの値"), ("enum", "enum の定数"), ("unit", "単位つき"),
    ("other", "その他"),
])
OUTSIDE_LABEL = "ビルド外"

ALWAYS_SKIP_DIRS = set(av.ALWAYS_SKIP_DIRS) | {"node_modules", ".svn", ".hg", "__pycache__"}
OUTSIDE_SRC_SKIP_DIRS = set(av.OUTSIDE_SRC_SKIP_DIRS) | {"intermediates"}
SET_KINDS = ("main", "test", "androidTest", "testFixtures")
SNIPPET_MAX = 200
VALUE_MAX = 300

IGNORE_RE = re.compile(r"hardcoded:ignore(-next-line)?")

# ---------------------------------------------------------------- 画面に出る文字列

# 関数名 -> 文字列を受け取る引数の位置（0 始まり）
UI_CALLS = {name: (0,) for name in (
    "setText", "setHint", "setTitle", "setSubtitle", "setMessage", "setContentTitle", "setContentText",
    "setSubText", "setTicker", "setContentInfo", "setBigContentTitle", "setSummaryText", "bigText",
    "setContentDescription", "setPositiveButton", "setNegativeButton", "setNeutralButton", "setError",
    "setQueryHint", "setPrompt", "setSummary", "setDialogTitle", "setDialogMessage", "setHelperText",
    "setPlaceholderText", "setPrefixText", "setSuffixText", "setTooltipText", "setTextOn", "setTextOff",
    "setPositiveButtonText", "setNegativeButtonText",
    "Text", "BasicText", "AnnotatedString")}
UI_CALLS.update({"makeText": (1,), "NotificationChannel": (1,), "createChooser": (1,), "setTextViewText": (1,),
                 "Icon": (1,), "Image": (1,)})
# 受け手の名前まで合うときだけ数えるもの: (受け手, 関数) -> 位置
UI_QUALIFIED = {("Snackbar", "make"): (1,), ("ProgressDialog", "show"): (1, 2)}
# 引数が 2 つ以上のときだけ数えるもの（Snackbar.setAction("元に戻す") { }。Intent.setAction("…") と区別する）
UI_WITH_LISTENER = {"setAction"}
# 画面に出る関数で、名前付き引数として受け取る名前
UI_NAMES = {"text", "title", "hint", "message", "label", "placeholder", "contentDescription", "name", "subtitle"}
# 値を入れると画面に出るプロパティ（view.text = "…"）
UI_PROPS = {"text", "hint", "title", "subtitle", "contentDescription", "error", "summary", "queryHint",
            "helperText", "prompt", "placeholderText", "prefixText", "suffixText", "tooltipText",
            "dialogTitle", "dialogMessage", "textOn", "textOff"}
# XML の属性（名前空間の接頭辞を除いた名前）
XML_ATTRS = {"text", "hint", "title", "titleCondensed", "subtitle", "contentDescription", "label", "summary",
             "summaryOn", "summaryOff", "dialogTitle", "dialogMessage", "positiveButtonText",
             "negativeButtonText", "tooltipText", "textOn", "textOff", "prompt", "queryHint", "helperText",
             "placeholderText", "prefixText", "suffixText"}
XML_DIR_RE = re.compile(r"(^|/)res/(layout|menu|xml|navigation)[^/]*/[^/]+\.xml$")
XML_ATTR_RE = re.compile(r"""(?<![\w:.-])(?:([A-Za-z_][\w.-]*):)?([A-Za-z_][\w.-]*)\s*=\s*("[^"]*"|'[^']*')""")
XML_SKIP_RE = re.compile(r"<!--.*?-->|<\?.*?\?>|<!\[CDATA\[.*?\]\]>", re.DOTALL)
XML_BIND_LITERAL_RE = re.compile(r"""`([^`]*)`|"([^"]*)"|&quot;(.*?)&quot;""", re.DOTALL)

# 中の文字列をそのまま返すとみなす関数（setText(String.format("…", x)) の "…" も画面に出る）
PASS_THROUGH = {"format", "fromHtml", "valueOf", "SpannableString", "SpannableStringBuilder"}

LOG_METHODS = {"v", "d", "i", "w", "e", "wtf", "log", "verbose", "debug", "info", "warn", "warning", "error",
               "trace", "println", "tag", "isLoggable"}
LOG_RECEIVER_RE = re.compile(r"^(?:Log|Timber|logger|LOGGER|log|LOG|logcat|\w*Logger)$")
PRINT_CALLS = {"println", "print", "logcat"}
CHECK_CALLS = {"error", "require", "requireNotNull", "check", "checkNotNull", "TODO", "assert", "fail"}
KEY_CALL_RE = re.compile(
    r"^(?:(?:put|get|opt|remove|contains|has|set)(?:$|String|Int|Long|Float|Double|Boolean|Bundle|Parcelable|"
    r"Serializable|Char|Byte|Short|JSON|Key|Extra|All|Stringset|Property|Column)\w*|containsKey|getOrDefault|"
    r"Intent|IntentFilter|addAction|addCategory|getSharedPreferences|\w+PreferencesKey|get\w+Extra|setAction)$")

# ---------------------------------------------------------------- 数値

UNITS = {"dp", "sp", "em", "px", "dip", "nanoseconds", "microseconds", "milliseconds", "seconds", "minutes",
         "hours", "days"}
UNIT_CALL_RE = re.compile(r"^(?:of|to|from|plus|minus)(?:Nanos|Micros|Millis|Seconds|Minutes|Hours|Days|Weeks|Months|Years)$"
                          r"|^(?:Dp|TextUnit)$")
PURE_IDS = {"toInt", "toLong", "toFloat", "toDouble", "toShort", "toByte", "int", "long", "float", "double",
            "short", "byte"} | UNITS
ARITH = {"+", "-", "*", "/", "%", "+=", "-=", "*=", "/=", "%=", "shl", "shr", "ushr", "and", "or", "xor", "<<",
         ">>", ">>>", "&", "|", "^"}
COMPARE = {"==", "!=", "===", "!==", "<", ">", "<=", ">=", "in", "case", "..", "..<", "until", "downTo"}

# ---------------------------------------------------------------- 字句

TOKEN_RE = re.compile(
    r"(?P<ws>[^\S\n]+)|(?P<nl>\n)|(?P<cm>//|/\*)|(?P<q>[\"'])|(?P<id>`[^`\n]+`|[^\W\d][\w$]*|\$[\w$]*)"
    r"|(?P<num>0[xX][0-9A-Fa-f_]+[uUlL]*|0[bB][01_]+[uUlL]*"
    r"|(?:\d[\d_]*(?:\.\d[\d_]*)?|\.\d[\d_]*)(?:[eE][+-]?\d+)?[fFdDuUlL]*)"
    r"|(?P<op>\?\.|\?:|::|\.\.\.|\.\.<|\.\.|->|\+\+|--|===|!==|==|!=|<=|>=|\+=|-=|\*=|/=|%=|&&|\|\||!!|<<|[^\s])")
CONTINUE_PREV = {"=", ".", "?.", ",", "+", "-", "*", "/", "%", "&&", "||", "?:", "->", ":", "+=", "-=", "*=", "/=",
                 "%=", "==", "!=", "<", "<=", ">=", "===", "!==", "!", "as", "is", "in", "to", "and", "or", "xor",
                 "shl", "shr", "ushr", "until", "downTo", "..", "..<", "else", "throw"}   # return の後の改行は文の終わり
CONTINUE_NEXT = {".", "?.", "?:", "&&", "||", "as", "->", ":", "else"}
CTRL = {"if", "when", "while", "for", "catch", "switch", "synchronized"}
NOT_CALLEE = {"return", "in", "is", "as", "else", "throw", "case", "and", "or", "to", "do", "by", "where", "until",
              "step", "downTo", "shl", "shr", "ushr", "xor", "try", "finally", "assert"} - {"assert"}
JAPANESE_RE = re.compile(r"[\u3005\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uff66-\uff9f]")
LETTER_RE = re.compile(r"[^\W\d_]")
FORMAT_SPEC_RE = re.compile(r"%(?:\d+\$)?[-#+ 0,(]*\d*(?:\.\d+)?[a-zA-Z%]")
KOTLIN_DECL_RE = re.compile(r"\b(?:val|var)\s+(?:<[^>\n]*>\s*)?`?([^\W\d]\w*)")
SKIPPED_VARIABLE = "変数・定数に入れた文字列"
SIMPLE_TEMPLATE_RE = re.compile(r"\$(?:[^\W\d]\w*|`[^`\n]+`)")
ESCAPE_RE = re.compile(r"\\(?:u([0-9A-Fa-f]{4})|(.))", re.DOTALL)
ESCAPES = {"n": "\n", "t": "\t", "r": "\r", "b": "\b", "f": "\f", "s": " "}


class Tok:
    __slots__ = ("t", "s", "a", "b")

    def __init__(self, t, s, a, b):
        self.t, self.s, self.a, self.b = t, s, a, b   # 種類（id / num / str / op / nl）、文字、開始、終わり


def lex(src, a, b, kotlin):
    toks = []
    i = a
    match = TOKEN_RE.match
    while i < b:
        m = match(src, i, b)
        if not m:   # pragma: no cover（どの文字も op に当たる）
            i += 1
            continue
        g = m.lastgroup
        if g == "ws":
            i = m.end()
        elif g == "cm":
            i = min(av.skip_comment(src, i, kotlin), b)
        elif g == "q":
            j = min(av.literal_end(src, i, kotlin), b)
            if src[i] == '"':
                toks.append(Tok("str", "", i, j))
            else:
                toks.append(Tok("char", "", i, j))
            i = j
        else:
            # 1.toLong() や 1..5 は「1」だけを数値にする（正規表現が小数点の後ろに数字を求めるため）
            toks.append(Tok(g, m.group(), i, m.end()))
            i = m.end()
    return toks


def number_value(text):
    s = text.replace("_", "")
    try:
        if s[:2] in ("0x", "0X"):
            return int(s.rstrip("uUlL"), 16)
        if s[:2] in ("0b", "0B"):
            return int(s.rstrip("uUlL"), 2)
        v = float(s.rstrip("fFdDuUlL"))
        return int(v) if v == int(v) and abs(v) < 1e15 else v
    except (ValueError, OverflowError):
        return None


def unescape(s):
    def rep(m):
        if m.group(1):
            return chr(int(m.group(1), 16))
        return ESCAPES.get(m.group(2), m.group(2))
    return ESCAPE_RE.sub(rep, s)


def has_words(text):
    """記号・数字・書式（%d など）だけでなく、文字を含むか。"""
    return bool(LETTER_RE.search(FORMAT_SPEC_RE.sub(" ", text)))


class Frame:
    __slots__ = ("t", "kind", "name", "callee", "recv", "root", "arg", "named", "assign", "colon", "const",
                 "static", "final", "pending", "decl", "arrow", "semi", "open")

    def __init__(self, t, kind, name=None, callee=None, recv=None, root=None, pos=0):
        self.t = t             # "(" / "[" / "{"
        # ( … call / decl / annotation / ctrl / group、[ … index / array、{ … class / enum / fun / lambda / when / expr / array
        self.kind = kind
        self.name = name       # クラス・関数の名前（表示用）
        self.callee, self.recv, self.root = callee, recv, root
        self.open = pos        # 開く括弧のトークンの位置
        self.arg = 0
        self.semi = False      # enum の本体で、定数の並びが終わった
        self.reset()

    def reset(self):
        """文（{ の中）・引数（( の中）の始まり。"""
        self.named = None      # 名前付き引数・既定値のある引数の (名前, (トークン列, "=" の位置))
        # 代入・初期値の (名前, 種類, 演算子, (トークン列, 位置))。種類は var（変数）/ fun（式の本体）/ prop（プロパティ）
        self.assign = None
        self.colon = None      # 引数の宣言「名前: 型」の名前
        self.const = self.static = self.final = False
        self.pending = None    # 本体の { を待っている宣言 (種類, 名前)
        self.decl = None       # val / var の名前
        self.arrow = False     # when の分岐で -> を過ぎた


class Scanner:
    """1 つのファイルの文字列・数値のリテラルを、置かれた場所の用途と一緒に集める。"""

    def __init__(self, src, kotlin, options):
        self.src, self.kotlin, self.opt = src, kotlin, options
        self.hits = []          # (開始, 種類, 区分, 用途, 値, 補足, 場所, 長さ)
        self.skipped = Counter()
        self.frames = [Frame("{", "file")]
        self.pure_cache = {}
        self.variables = set(KOTLIN_DECL_RE.findall(src)) if kotlin else set()

    def scan(self):
        self.run(lex(self.src, 0, len(self.src), self.kotlin))
        self.hits.sort(key=lambda h: h[0])
        return self.hits

    # ---- トークンの走査 ----
    def run(self, toks):
        frames = self.frames
        base = len(frames)
        last_closed = None      # 直前に閉じた ( のフレーム（後ろの { がその関数のラムダ・本体かを見る）
        for i, tk in enumerate(toks):
            t, s = tk.t, tk.s
            fr = frames[-1]
            if t == "nl":
                if self.kotlin and fr.t == "{" and self.ends_statement(toks, i, fr):
                    fr.reset()
                continue
            if t == "str":
                self.string(toks, i)
                frames.append(Frame("(", "group"))      # "${ … }" の中のコード
                for a, b in self.templates(tk):
                    self.run(lex(self.src, a, b, self.kotlin))
                del frames[len(frames) - 1:]
            elif t == "num":
                self.number(toks, i)
            elif t == "id":
                self.word(toks, i, fr)
            elif t == "op":
                if s == "(":
                    frames.append(self.open_paren(toks, i, fr))
                elif s == "[":
                    p = toks[i - 1] if i else None
                    index = p is not None and (p.t in ("id", "str") and p.s not in NOT_CALLEE or p.s in (")", "]", "!!"))
                    frames.append(Frame("[", "index" if index else "array", pos=i))
                elif s == "{":
                    frames.append(self.open_brace(toks, i, fr, last_closed))
                elif s in ")]}":
                    want = {")": "(", "]": "[", "}": "{"}[s]
                    # 対応しない括弧は、近い同じ種類の括弧まで戻す（なければ無視する）
                    for k in range(len(frames) - 1, base - 1, -1):
                        if frames[k].t == want:
                            last_closed = frames[k] if s == ")" else None
                            del frames[k:]
                            break
                    if s == "}" and frames[-1].t == "{" and not self.kotlin and frames[-1].assign is None:
                        frames[-1].reset()
                    continue
                elif s == ",":
                    if fr.t == "(":
                        fr.arg += 1
                        fr.reset()
                elif s == ";":
                    if fr.t == "{":
                        fr.reset()
                        fr.semi = True
                    elif fr.kind == "ctrl":     # for (int i = 0; i < 10; i++)
                        fr.reset()
                elif s == ":":
                    if fr.t == "(" and fr.kind == "decl" and fr.colon is None and i and toks[i - 1].t == "id":
                        fr.colon = toks[i - 1].s
                elif s == "->":
                    fr.arrow = True
                elif s in ("=", "+="):
                    self.assignment(toks, i, fr, s)
            if s != ")":
                last_closed = None
        del frames[base:]

    def ends_statement(self, toks, i, fr):
        p = toks[i - 1] if i else None
        if p is not None and p.t != "nl" and p.s in CONTINUE_PREV:
            return False
        j = i + 1
        while j < len(toks) and toks[j].t == "nl":
            j += 1
        if j < len(toks):
            if toks[j].s in CONTINUE_NEXT:
                return False
            if toks[j].s in ("{", "=") and fr.pending:
                return False
        return True

    def word(self, toks, i, fr):
        s = toks[i].s
        prev = toks[i - 1].s if i else ""
        if s == "const":
            fr.const = True
        elif s == "static":
            fr.static = True
        elif s == "final":
            fr.final = True
        elif prev in (".", "?.", "::"):
            return
        elif s in ("val", "var") and self.kotlin and fr.t == "{":
            fr.decl = self.next_id(toks, i) or ("( )" if i + 1 < len(toks) and toks[i + 1].s == "(" else None)
        elif s in ("class", "interface", "object", "enum", "record"):
            if s == "enum":
                if not self.kotlin:
                    fr.pending = ("enum", self.next_id(toks, i))
                elif fr.t == "{":
                    fr.pending = ("enum", None)
                return
            if s == "object" and prev == "companion":
                n = self.next_id(toks, i)
                fr.pending = ("class", n or "Companion")
            elif s == "record" and self.kotlin:
                return
            elif s == "object" and not self.next_id(toks, i):
                fr.pending = ("class", None) if fr.t == "{" and not fr.assign else fr.pending
            else:
                kind = "enum" if fr.pending and fr.pending[0] == "enum" else "class"
                n = self.next_id(toks, i)
                if n:
                    fr.pending = (kind, n)
        elif s == "fun" and self.kotlin and fr.t == "{":
            fr.pending = ("fun", self.fun_name(toks, i))

    @staticmethod
    def next_id(toks, i):
        j = i + 1
        while j < len(toks) and toks[j].t == "nl":
            j += 1
        return toks[j].s.strip("`") if j < len(toks) and toks[j].t == "id" else None

    @staticmethod
    def fun_name(toks, i):
        """fun <T> List<T>.name( の name。"""
        depth = 0
        for j in range(i + 1, min(i + 80, len(toks))):
            s = toks[j].s
            if s == "<":
                depth += 1
            elif s == ">":
                depth -= 1
            elif s == "(" and depth <= 0:
                return toks[j - 1].s.strip("`") if toks[j - 1].t == "id" and toks[j - 1].s != "fun" else None
            elif s in ("{", "=", ";"):
                break
        return None

    @staticmethod
    def back_generic(toks, j):
        """toks[j] が > のとき、対応する < の前の位置。型引数でなければ None。"""
        depth = 0
        for k in range(j, max(-1, j - 60), -1):
            s = toks[k].s
            if s == ">":
                depth += 1
            elif s == "<":
                depth -= 1
                if depth == 0:
                    return k - 1
            elif toks[k].t != "id" and s not in (",", ".", "?", "*", "[", "]"):
                return None
        return None

    @staticmethod
    def back_paren(toks, j):
        """toks[j] が ) か ] のとき、対応する開く括弧の位置。"""
        depth = 0
        for k in range(j, -1, -1):
            if toks[k].s in (")", "]", "}") and toks[k].t == "op":
                depth += 1
            elif toks[k].s in ("(", "[", "{") and toks[k].t == "op":
                depth -= 1
                if depth == 0:
                    return k
        return None

    def receiver(self, toks, j):
        """関数名の位置 j の (すぐ前の受け手, いちばん前の受け手)。Timber.tag("x").d( → (tag, Timber)。"""
        first = root = None
        for _ in range(30):
            k = j - 1
            while k >= 0 and toks[k].t == "nl":
                k -= 1
            if k < 0 or toks[k].s not in (".", "?."):
                break
            k -= 1
            while k >= 0 and (toks[k].t == "nl" or toks[k].s == "!!"):
                k -= 1
            if k >= 0 and toks[k].s in (")", "]"):
                k = self.back_paren(toks, k)
                k = -1 if k is None else k - 1
            if k < 0 or toks[k].t != "id":
                break
            root = toks[k].s
            first = first or root
            j = k
        return first, root

    def is_annotation(self, toks, j):
        """toks[j] の名前が @Name / @field:Name / @a.b.Name か。"""
        while j >= 2 and toks[j - 1].s in (".", ":") and toks[j - 2].t == "id":
            j -= 2
        if j < 1 or toks[j - 1].s != "@":
            return False
        a = toks[j - 1].a
        return not (a and (self.src[a - 1].isalnum() or self.src[a - 1] == "_"))   # return@label は除く

    def open_paren(self, toks, i, fr):
        j = i - 1
        if j < 0:
            return Frame("(", "group", pos=i)
        if toks[j].s == ">" and toks[j].t == "op":
            k = self.back_generic(toks, j)
            if k is None or k < 0:
                return Frame("(", "group", pos=i)
            j = k
        p = toks[j]
        if p.t != "id" or p.s in NOT_CALLEE:
            return Frame("(", "group", pos=i)
        name = p.s.strip("`")
        if name in CTRL:
            return Frame("(", "ctrl", callee=name, pos=i)
        if self.is_annotation(toks, j):
            return Frame("(", "annotation", callee=name, pos=i)
        before = toks[j - 1].s if j else ""
        if fr.t == "{" and fr.pending and before not in ("::",) and fr.assign is None and fr.pending[1] == name \
                and before not in (":", ","):
            return Frame("(", "decl", callee=name, pos=i)
        if name == "constructor" or (self.kotlin and name in ("fun", "get", "set") and before != "." and fr.t == "{"
                                     and fr.kind in ("class", "enum", "file") and not fr.assign):
            return Frame("(", "decl", callee=name, pos=i)
        if not self.kotlin and fr.kind in ("class", "enum") and fr.assign is None and before not in (".", "new") \
                and not (fr.kind == "enum" and not fr.semi):
            fr.pending = ("fun", name)      # Java のメソッド・コンストラクタの宣言
            return Frame("(", "decl", callee=name, pos=i)
        if fr.kind == "enum" and not fr.semi and fr.assign is None and before not in (".", "fun"):
            return Frame("(", "enum", callee=name, pos=i)
        recv, root = self.receiver(toks, j)
        return Frame("(", "call", callee=name, recv=recv, root=root, pos=i)

    def open_brace(self, toks, i, fr, closed):
        j = i - 1
        while j >= 0 and toks[j].t == "nl":
            j -= 1
        p = toks[j].s if j >= 0 else ""
        if fr.t == "{" and fr.pending and fr.assign is None:
            kind, name = fr.pending
            fr.pending = None
            return Frame("{", kind, name=name, pos=i)
        if closed is not None and closed.kind == "ctrl":
            return Frame("{", "when" if closed.callee in ("when", "switch") else "expr", pos=i)
        if p == "when":
            return Frame("{", "when", pos=i)
        if p in ("else", "try", "finally", "do"):
            return Frame("{", "expr", pos=i)
        if not self.kotlin:
            if closed is not None and closed.callee and closed.callee[:1].isupper():
                return Frame("{", "class", pos=i)       # 無名クラス
            if p in ("=", "(", ",", "]", "{") and (p != "{" or fr.kind == "array"):
                return Frame("{", "array", pos=i)
            return Frame("{", "expr" if p != "->" else "lambda", pos=i)
        if fr.t == "{" and fr.pending and fr.pending[0] == "class" and fr.pending[1] is None:
            fr.pending = None
            return Frame("{", "class", pos=i)
        f = Frame("{", "lambda", pos=i)
        if closed is not None and closed.kind == "call":
            f.callee, f.recv, f.root = closed.callee, closed.recv, closed.root
        elif j >= 0 and toks[j].t == "id":
            f.callee = p
            f.recv, f.root = self.receiver(toks, j)
        return f

    def assignment(self, toks, i, fr, op):
        p = toks[i - 1] if i else None
        at = (toks, i)
        if fr.t == "(":
            if fr.named is None and op == "=" and fr.kind != "group":
                name = fr.colon or (p.s if p is not None and p.t == "id" else None)
                if name:
                    fr.named = (name.strip("`"), at)
            return
        if fr.t != "{" or fr.assign is not None:
            return
        if fr.pending and fr.pending[0] == "fun":
            fr.assign = (fr.pending[1] or "", "fun", op, at)
            return
        if p is not None and p.s == ")" and self.kotlin:            # get() = …
            k = self.back_paren(toks, i - 1)
            if k and toks[k - 1].s == "get":
                fr.assign = (fr.decl or "get", "fun", op, at)
                return
        if fr.decl:
            fr.assign = (fr.decl, "var", op, at)
        elif p is not None and p.t == "id":
            name = p.s.strip("`")
            q = toks[i - 2].s if i > 1 else ""
            # title = "…" は、このファイルで宣言した変数なら変数への代入。view.title = "…" はプロパティ
            own = name in self.variables and (q not in (".", "?.") or i > 2 and toks[i - 3].s == "this")
            fr.assign = (name, "prop" if self.kotlin and not own else "var", op, at)
        elif p is not None and p.s == "]":                          # int x[] = { … }、map["k"] = …
            fr.assign = ("", "var", op, at)

    # ---- 場所 ----
    def container(self):
        names = [f.name for f in self.frames if f.t == "{" and f.name]
        fr = next((f for f in reversed(self.frames) if f.t == "{"), None)
        if fr is not None and fr.pending and fr.pending[1]:
            names.append(fr.pending[1])     # 式の本体・引数の既定値
        return ".".join(names)

    def in_annotation(self):
        for f in reversed(self.frames):
            if f.kind == "annotation":
                return True
            if f.t == "{" and f.kind != "array":
                return False
        return False

    @staticmethod
    def around(toks, i):
        """前後のトークンの文字（改行は飛ばす）。"""
        a = i - 1
        while a >= 0 and toks[a].t == "nl":
            a -= 1
        b = i + 1
        while b < len(toks) and toks[b].t == "nl":
            b += 1
        return (toks[a] if a >= 0 else None), (toks[b] if b < len(toks) else None)

    # ---- 文字列 ----
    def body(self, tk):
        src = self.src[tk.a:tk.b]
        if src.startswith('"""'):
            return (src[3:-3] if src.endswith('"""') and len(src) >= 6 else src[3:]), True
        return (src[1:-1] if src.endswith('"') and len(src) >= 2 else src[1:]), False

    def templates(self, tk):
        """文字列の中の ${ … } の中身の範囲。"""
        if not self.kotlin:
            return []
        out = []
        raw = self.src.startswith('"""', tk.a)
        i = tk.a + (3 if raw else 1)
        while i < tk.b:
            c = self.src[i]
            if c == "\\" and not raw:
                i += 2
            elif self.src.startswith("${", i):
                j = av.template_end(self.src, i + 2, True)
                out.append((i + 2, min(j, tk.b) - 1))
                i = max(j, i + 2)
            else:
                i += 1
        return out

    def literal_text(self, tk):
        """テンプレート（$x・${ … }）を除き、エスケープを戻した文字列。"""
        text, raw = self.body(tk)
        if self.kotlin:
            start = tk.a + (3 if raw else 1)
            parts, pos = [], 0
            for a, b in self.templates(tk):
                parts.append(text[pos:a - 2 - start])
                pos = b + 1 - start
            parts.append(text[pos:])
            text = "\0".join(parts)
            if not raw:
                text = text.replace("\\$", "\0\\\0")
            text = SIMPLE_TEMPLATE_RE.sub("\0", text).replace("\0\\\0", "$").replace("\0", " ")
        if not raw or not self.kotlin:
            text = unescape(text)
        return text

    def string(self, toks, i):
        if not self.opt.strings:
            return
        tk = toks[i]
        literal = self.literal_text(tk)
        if not literal.strip():
            self.skipped["空の文字列・変数だけの文字列"] += 1
            return
        r = self.string_use(toks, i)
        if r is None:
            self.skipped[SKIPPED_VARIABLE] += 1
            return
        use, note = r
        words = has_words(literal)
        if use == "ui" and words:
            status = "ui"
        elif JAPANESE_RE.search(literal) and use not in ("log", "exception", "annotation"):
            status = "text"
        else:
            status = "string"
            if use == "ui":
                note += "（記号・数字だけ）"
        self.hits.append((tk.a, "string", status, use, self.body(tk)[0], note, self.container(), tk.b - tk.a))

    def string_use(self, toks, i):
        """(用途, 補足)。変数・定数に入れるものなら None。"""
        p, n = self.around(toks, i)
        if (p is not None and p.s in ("==", "!=", "===", "!==", "case", "in")) or \
                (n is not None and n.s in ("==", "!=", "===", "!==")):
            return "compare", ""
        for k in range(len(self.frames) - 1, -1, -1):
            f = self.frames[k]
            if f.t == "(":
                if f.kind == "group":
                    continue
                if f.kind == "annotation":
                    return "annotation", "@" + f.callee
                if f.kind == "ctrl":
                    return "compare", f.callee
                if f.kind == "decl":
                    return None                         # 引数の既定値
                if f.kind == "enum":
                    return "enum", f.callee
                r = self.call_use(f, toks if f.open < len(toks) and toks[f.open].s == "(" else None)
                if r is None:
                    continue
                return r
            if f.t == "[":
                if f.kind == "index":
                    return "key", "[ ]"
                continue
            if f.assign is not None:
                name, how, _, _ = f.assign
                if how == "prop" and name in UI_PROPS:
                    return "ui", name + " への代入"
                if how == "fun":
                    return "other", name + " の戻り値"
                return None
            if f.kind == "when" and not f.arrow and self.kotlin:
                return "compare", "when"
            if f.kind in ("when", "expr", "array"):
                continue
            if f.kind == "lambda" and f.callee:
                r = self.message_use(f)
                if r:
                    return r
            return "other", ""
        return "other", ""

    @staticmethod
    def message_use(f):
        """ログ・例外のメッセージなら (用途, 補足)。"""
        c = f.callee
        label = "%s.%s()" % (f.recv, c) if f.recv else c + "()"
        if c in PRINT_CALLS and (f.recv in (None, "out", "err")) or (c in LOG_METHODS and (
                (f.recv and LOG_RECEIVER_RE.match(f.recv)) or f.root == "Timber")):
            return "log", label
        if f.recv is None and c in CHECK_CALLS or re.match(r"[A-Z]\w*(?:Exception|Error)$", c):
            return "exception", c + "()"
        return None

    def call_use(self, f, toks):
        """関数の引数に渡した文字列の (用途, 補足)。そのまま返す関数なら None（外側を見る）。"""
        c, label = f.callee, f.callee + "()"
        r = self.message_use(f)
        if r:
            return r
        pos = self.opt.ui_calls.get(c)
        if pos is None:
            pos = UI_QUALIFIED.get((f.recv, c))
        if pos is None and c in UI_WITH_LISTENER and toks is not None and self.has_listener(toks, f.open):
            pos = (0,)
        named = f.named[0] if f.named else None
        if pos is not None and (named in UI_NAMES if named else f.arg in pos):
            return "ui", label
        if named == "contentDescription":
            return "ui", "%s の contentDescription" % label
        if c in PASS_THROUGH:
            return None
        if named is None and f.arg == 0 and KEY_CALL_RE.match(c):
            return "key", label
        return "arg", "%s の %s" % (label, named if named else "%d 番目" % (f.arg + 1))

    @staticmethod
    def has_listener(toks, i):
        depth = 0
        for j in range(i, len(toks)):
            s = toks[j].s
            if toks[j].t != "op":
                continue
            if s in "([{":
                depth += 1
            elif s in ")]}":
                depth -= 1
                if depth == 0:
                    return j + 1 < len(toks) and toks[j + 1].s == "{"
            elif s == "," and depth == 1:
                return True
        return False

    # ---- 数値 ----
    def number(self, toks, i):
        if not self.opt.numbers:
            return
        tk = toks[i]
        p, n = self.around(toks, i)
        value = number_value(tk.s)
        start, text = tk.a, tk.s
        if p is not None and p.s == "-":
            k = i - 1
            while toks[k].t == "nl":
                k -= 1
            q = self.around(toks, k)[0]
            if q is None or not (q.t in ("num", "str", "char") or q.s in (")", "]", "}")
                                 or q.t == "id" and q.s not in NOT_CALLEE):
                start, text = p.a, "-" + tk.s       # 負の数（引き算の - ではない）
                value = None if value is None else -value
                p = q
        if value in self.opt.trivial or (value in (0, 1, -1)):
            self.skipped["0・1・-1（と --ignore-number）"] += 1
            return
        if self.in_annotation():
            self.skipped["アノテーションの引数の数値"] += 1
            return
        fun = next((f.pending[1] if f.pending else f.name for f in reversed(self.frames)
                    if f.t == "{" and (f.kind == "fun" or f.pending and f.pending[0] == "fun")), None)
        if fun == "hashCode":
            self.skipped["hashCode の中の数値"] += 1
            return
        r = self.number_use(toks, i, p, n)
        if r is None:
            self.skipped["定数の宣言（const・static final）の数値"] += 1
            return
        status, use, note = r
        self.hits.append((start, "number", status, use, text, note, self.container(), tk.b - start))

    def is_const(self):
        for f in reversed(self.frames):
            if f.t == "{":
                if f.assign is not None and (f.const or (f.static and f.final)):
                    return True
                if f.kind != "array":
                    return False
            elif f.kind not in ("group", "array"):
                return False
        return False

    def number_use(self, toks, i, p, n):
        """(区分, 用途, 補足)。定数の宣言なら None。"""
        if self.is_const():
            return None
        if n is not None and n.s == ".":
            u = self.next_id(toks, toks.index(n, i))
            if u in UNITS:
                return "named", "unit", "." + u
        for f in reversed(self.frames):
            if f.t == "(":
                if f.kind == "group":
                    continue
                if f.kind == "enum":
                    return "named", "enum", f.callee
                if f.callee and UNIT_CALL_RE.match(f.callee) and f.kind == "call":
                    return "named", "unit", f.callee + "()"
                if f.named and self.is_pure(f.named[1]):
                    return "named", "arg" if f.kind == "call" else "value", (
                        "%s の %s" % (f.callee + "()", f.named[0]) if f.kind == "call"
                        else "引数 %s の既定値" % f.named[0])
            elif f.t == "{" and f.assign is not None:
                name, _, op, at = f.assign
                if op == "=" and name and self.is_pure(at):
                    return "named", "value", name
            break
        for x in (p, n):
            if x is not None and x.s in COMPARE:
                return "magic", "compare", ""
        for x in (p, n):
            if x is not None and x.s in ARITH:
                return "magic", "calc", ""
        f = next((x for x in reversed(self.frames) if x.kind not in ("group", "array")), self.frames[0])
        if f.t == "[" and f.kind == "index":
            return "magic", "index", ""
        if f.kind == "ctrl" or f.kind == "when" and not f.arrow and self.kotlin:
            return "magic", "compare", f.callee or "when"
        if f.kind == "call":
            return "magic", "arg", "%s の %s" % (
                f.callee + "()", f.named[0] if f.named else "%d 番目" % (f.arg + 1))
        if f.t == "{" and f.assign is not None:
            return "magic", "value", f.assign[0]
        return "magic", "other", ""

    def is_pure(self, at):
        """"=" の後ろが、数値と演算・単位だけでできているか（60 * 1000 は意味が分かるが、width * 3 + 7 は分からない）。"""
        toks, i = at
        key = (id(toks), i)
        if key in self.pure_cache:
            return self.pure_cache[key][0]
        depth, ok = 0, True
        for j in range(i + 1, len(toks)):
            tk = toks[j]
            s = tk.s
            if tk.t == "nl":
                if depth == 0 and self.kotlin:
                    q, m = self.around(toks, j)
                    if q is not None and q.s not in CONTINUE_PREV and (m is None or m.s not in CONTINUE_NEXT):
                        break
                continue
            if tk.t == "num" or tk.t == "id" and (s in PURE_IDS or s in ARITH):
                continue
            if tk.t == "op":
                if s in "([{" and s == "(":
                    depth += 1
                    continue
                if s in (")", "]", "}"):
                    depth -= 1
                    if depth < 0:
                        break
                    continue
                if s in (",", ";") and depth == 0:
                    break
                if s in ARITH or s == ".":
                    continue
            ok = False
            break
        self.pure_cache[key] = (ok, toks)      # toks を持ち続けて、id の使い回しを防ぐ
        return ok


# ---------------------------------------------------------------------------
# XML
# ---------------------------------------------------------------------------
def scan_xml(src):
    """画面に出る属性に直接書いた文字列。Scanner.hits と同じ形で返す。"""
    text = XML_SKIP_RE.sub(lambda m: av._blank(m.group()), src)
    hits = []
    for m in XML_ATTR_RE.finditer(text):
        ns, name, quoted = m.groups()
        if name not in XML_ATTRS or ns in ("tools", "xmlns"):
            continue
        value, at = quoted[1:-1], m.start(3) + 1
        tag = text.rfind("<", 0, m.start())
        tag = re.match(r"</?([\w.\-]*)", text[tag:]).group(1) if tag >= 0 else ""
        attr = (ns + ":" if ns else "") + name
        if value.startswith(("@{", "@={")):
            found = [(at + b.start(), b.group(1) or b.group(2) or b.group(3) or "", b.end() - b.start())
                     for b in XML_BIND_LITERAL_RE.finditer(value) if value[:b.start()].rstrip()[-1:] != "["]
        elif value.startswith(("@", "?")):
            continue
        else:
            found = [(at, value, len(value))]
        for pos, v, length in found:
            shown = html.unescape(v)
            plain = unescape(shown)
            if not plain.strip():
                continue
            words = has_words(plain)
            hits.append((pos, "string", "ui" if words else "string", "ui", shown,
                         attr if words else attr + "（記号・数字だけ）", tag, length))
    return hits


# ---------------------------------------------------------------------------
# ファイル
# ---------------------------------------------------------------------------
def file_kind(rel):
    if rel.endswith(".kt"):
        return "kotlin"
    if rel.endswith(".java"):
        return "java"
    if XML_DIR_RE.search(rel) or rel.rsplit("/", 1)[-1] == "AndroidManifest.xml":
        return "xml"
    return None


def find_files(root, excludes, index):
    """[(絶対パス, 相対パス, 種類, [SourceLocation, ...])]。"""
    files = []
    for dirpath, dirnames, filenames in os.walk(root):
        rel_dir = os.path.relpath(dirpath, root)
        parts = [] if rel_dir == "." else rel_dir.split(os.sep)
        in_src = "src" in parts
        keep = []
        for d in dirnames:
            if d in ALWAYS_SKIP_DIRS or (not in_src and d in OUTSIDE_SRC_SKIP_DIRS):
                continue
            rel_child = "/".join(parts + [d])
            if any(fnmatch.fnmatch(rel_child, pat) for pat in excludes):
                continue
            keep.append(d)
        dirnames[:] = sorted(keep)
        for f in sorted(filenames):
            rel = "/".join(parts + [f])
            kind = file_kind(rel)
            if not kind or any(fnmatch.fnmatch(rel, pat) for pat in excludes):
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


def parse_ignores(raw):
    """hardcoded:ignore のある行（1 始まり）の集合。"""
    lines = set()
    if "hardcoded:ignore" not in raw:
        return lines
    for idx, line in enumerate(raw.split("\n"), 1):
        for m in IGNORE_RE.finditer(line):
            lines.add(idx + 1 if m.group(1) else idx)
    return lines


def make_snippet(raw_line, col, length):
    """(前後を詰めた行, 強調する範囲の開始, 終わり)。"""
    line = raw_line.rstrip().replace("\t", " ")
    lead = len(line) - len(line.lstrip())
    line = line[lead:]
    col = max(0, col - lead)
    end = min(len(line), col + length)
    if len(line) > SNIPPET_MAX:
        start = max(0, min(col - 40, len(line) - SNIPPET_MAX))
        prefix = "…" if start > 0 else ""
        cut = line[start:start + SNIPPET_MAX]
        tail = "…" if start + SNIPPET_MAX < len(line) else ""
        line = prefix + cut + tail
        col = col - start + len(prefix)
        end = min(end - start + len(prefix), len(prefix) + len(cut))
    return line, col, end


class Options:
    def __init__(self, only=None, ui_calls=(), ignore_numbers=()):
        self.strings = only != "numbers"
        self.numbers = only != "strings"
        self.only = only
        self.ui_calls = dict(UI_CALLS)
        self.ui_calls.update(ui_calls)
        self.trivial = set(ignore_numbers)


def parse_ui_call(value):
    """showToast → (showToast, (0,))、showDialog:0,1 → (showDialog, (0, 1))。"""
    m = re.match(r"^([^\W\d]\w*)(?::(\d+(?:,\d+)*))?$", value)
    if not m:
        raise ValueError("--ui-call は NAME か NAME:N の形で指定してください（N は 0 から数えた引数の位置）: %s" % value)
    return m.group(1), tuple(int(x) for x in m.group(2).split(",")) if m.group(2) else (0,)


def parse_ignore_number(value):
    m = re.match(r"^(-?)(.+)$", value.strip())
    v = number_value(m.group(2)) if m and m.group(2)[:1] in "0123456789." else None
    if v is None:
        raise ValueError("--ignore-number は数値で指定してください: %s" % value)
    return -v if m.group(1) else v


# ---------------------------------------------------------------------------
# 解析
# ---------------------------------------------------------------------------
def run_scan(root, include_tests=False, excludes=(), verbose=True, variant=None, options=None):
    t0 = time.time()
    options = options or Options()
    excludes = list(excludes)
    av_modules = av.find_modules(root, excludes)
    index = av.SourceSetIndex(root, av_modules)
    if variant:
        av.variant_plans(av_modules, variant)   # 見つからないバリアント名なら VariantError
    files = find_files(root, excludes, index)
    if not options.strings:
        files = [f for f in files if f[2] != "xml"]
    warnings = []
    ctxs = sorted({ctx_of(loc) for _, _, _, locs in files for loc in locs}, key=lambda c: (c[0] or "", c[1]))
    variants, ctx_mask = plan_masks(av_modules, ctxs, warnings)
    nv = len(variants)
    all_mask = (1 << nv) - 1
    sel = [v[0] for v in variants].index(variant) if variant else None

    targets = []
    for path, rel, kind, locs in files:
        if not include_tests and any(loc.is_test for loc in locs):
            continue
        m = 0
        for loc in locs:
            m |= ctx_mask[ctx_of(loc)]
        if sel is not None and not (m >> sel & 1):
            continue
        targets.append((path, rel, kind, locs, m))
    modules = sorted({module_name(av_modules, t[3][0].module, root) for t in targets})
    module_index = {m: i for i, m in enumerate(modules)}
    counts, skipped = Counter(), Counter()
    file_rows, findings = [], []
    suppressed = 0
    outside_places = set()
    for n, (path, rel, kind, locs, m) in enumerate(targets, 1):
        counts[kind] += 1
        raw = read_text(path)
        if kind == "xml":
            hits = scan_xml(raw)
        else:
            sc = Scanner(raw, kind == "kotlin", options)
            hits = sc.scan()
            skipped.update(sc.skipped)
        row_i = len(file_rows)
        mname = module_name(av_modules, locs[0].module, root)
        file_rows.append({"p": rel, "m": module_index[mname], "s": locs[0].label,
                          # --variant のときは、そのバリアントに入るファイルだけが残る（すべて = null）
                          "v": None if sel is not None else mask_list(m, all_mask, nv),
                          "vl": "" if sel is not None else mask_label(m, all_mask, variants)})
        if not m:
            outside_places.add("%s/%s" % (mname, locs[0].label))
        if verbose and n % 500 == 0:
            print("  %d / %d ファイル..." % (n, len(targets)), file=sys.stderr)
        if not hits:
            continue
        ignores = parse_ignores(raw)
        raw_lines = raw.split("\n")
        line, line_start = 1, 0
        for pos, lit, status, use, value, note, container, length in sorted(hits, key=lambda h: h[0]):
            # hits は位置の順なので、行は前から数え足す
            while line < len(raw_lines) and line_start + len(raw_lines[line - 1]) < pos:
                line_start += len(raw_lines[line - 1]) + 1
                line += 1
            if line in ignores:
                suppressed += 1
                continue
            col = pos - line_start
            code, a, b = make_snippet(raw_lines[line - 1], col, length)
            if len(value) > VALUE_MAX:
                value = value[:VALUE_MAX] + "…"
            findings.append({"f": row_i, "line": line, "column": col + 1, "a": a, "b": b, "kind": lit,
                             "status": status, "use": use, "value": value, "note": note,
                             "container": container, "code": code})
    if sel is not None:
        variants = [variants[sel]]
    if outside_places:
        warnings.append("どのバリアントにも入らない場所のファイルは「%s」として分けました: %s"
                        % (OUTSIDE_LABEL, ", ".join(sorted(outside_places))))
    outside_files = {i for i, f in enumerate(file_rows) if f["v"] == []}
    by_status = Counter(f["status"] for f in findings if f["f"] not in outside_files)
    data = {
        "meta": {
            "tool": TOOL_NAME,
            "title": os.path.basename(os.path.abspath(root).rstrip(os.sep)) or root,
            "generated": datetime.datetime.now().strftime("%Y-%m-%d %H:%M"),
            "scannedFiles": len(targets),
            "kotlinFiles": counts["kotlin"], "javaFiles": counts["java"], "xmlFiles": counts["xml"],
            "outsideFiles": len(outside_files),
            "outsideFindings": sum(1 for f in findings if f["f"] in outside_files),
            "includeTests": include_tests,
            "only": options.only,
            "uiCalls": sorted(set(options.ui_calls) - set(UI_CALLS)),
            "ignoreNumbers": sorted(options.trivial),
            "excludes": excludes,
            "elapsed": round(time.time() - t0, 2),
            "suppressed": suppressed,
            "warnings": warnings,
            "variants": [v[0] for v in variants],
            "variant": variant,
            "counts": {s: by_status[s] for s in STATUSES},
            "skipped": dict(skipped),
        },
        "statuses": [{"id": s, "label": STATUS_LABELS[s]} for s in STATUSES],
        "uses": [{"id": k, "label": v} for k, v in USES.items()],
        "modules": modules,
        "files": file_rows,   # v: 入るバリアントの添字（null = すべて、[] = ビルド外）、vl: その説明
        "findings": findings,
        "baseline": None,
    }
    if verbose:
        print("検出: %d 件 / %d ファイル (%.1f 秒)" % (len(findings), len(targets), time.time() - t0), file=sys.stderr)
    return data


# ---------------------------------------------------------------------------
# 前回結果との比較
# ---------------------------------------------------------------------------
def finding_key(path, f):
    """行がずれても同じ検出とみなすためのキー。同じ値が複数あるので、件数（Counter）で比べる。"""
    return "%s|%s|%s|%s" % (path, f.get("container") or "", f["status"], f["value"])


def load_baseline(path):
    with open(path, "r", encoding="utf-8") as fp:
        prev = json.load(fp)
    meta = prev.get("meta", {}) if isinstance(prev, dict) else {}
    if meta.get("tool") != TOOL_NAME:
        raise ValueError("--compare には、このツールの --json で出力したファイルを指定してください: %s" % path)
    keys = Counter(finding_key(f["file"], f) for f in prev.get("findings", []) if f.get("variants") != OUTSIDE_LABEL)
    return {"generated": meta.get("generated", ""), "path": os.path.basename(path),
            "counts": meta.get("counts", {}), "keys": keys, "variant": meta.get("variant"),
            "includeTests": meta.get("includeTests"), "only": meta.get("only"),
            "uiCalls": meta.get("uiCalls"), "ignoreNumbers": meta.get("ignoreNumbers")}


def compare(data):
    """解消した件数・新しい件数・注意。"""
    base = data.get("baseline")
    if not base:
        return None
    files, meta = data["files"], data["meta"]
    cur = Counter(finding_key(files[f["f"]]["p"], f) for f in data["findings"] if files[f["f"]]["v"] != [])
    prev = base["keys"]
    notes = []
    if base.get("variant") != meta["variant"]:
        notes.append("前回と解析したバリアントが異なります（前回: %s / 今回: %s）"
                     % (base.get("variant") or "すべて", meta["variant"] or "すべて"))
    if base.get("includeTests") != meta["includeTests"]:
        notes.append("前回とテストの扱いが異なります（--include-tests）")
    for key, opt in (("only", "--only"), ("uiCalls", "--ui-call"), ("ignoreNumbers", "--ignore-number")):
        if base.get(key) != meta[key]:
            notes.append("前回と %s の指定が異なります" % opt)
    return {"resolved": sum((prev - cur).values()), "added": sum((cur - prev).values()), "notes": notes}


# ---------------------------------------------------------------------------
# 出力
# ---------------------------------------------------------------------------
CSV_COLUMNS = ["status", "use", "value", "module", "sourceSet", "file", "line", "container", "code", "note",
               "variants"]


def readable_findings(data):
    files, modules = data["files"], data["modules"]
    names = data["meta"]["variants"]
    for f in data["findings"]:
        fl = files[f["f"]]
        yield OrderedDict([
            ("status", f["status"]), ("use", f["use"]), ("value", f["value"]), ("module", modules[fl["m"]]),
            ("sourceSet", fl["s"]), ("file", fl["p"]), ("line", f["line"]), ("container", f["container"]),
            ("code", f["code"]), ("note", f["note"]), ("variants", fl["vl"]),
            # ここから下は JSON だけに出す
            ("in", None if fl["v"] is None else [names[i] for i in fl["v"]]),
            ("column", f["column"]), ("kind", f["kind"]),
        ])


def write_html(data, out_path):
    with open(TEMPLATE_PATH, "r", encoding="utf-8") as f:
        tpl = f.read()
    if data.get("baseline"):
        data = dict(data, baseline={k: v for k, v in data["baseline"].items() if k != "keys"})
    payload = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
    payload = payload.replace("</", "<\\/").replace("<!--", "<\\!--")
    payload = payload.replace("\u2028", "\\u2028").replace("\u2029", "\\u2029")
    if DATA_MARKER not in tpl:
        raise RuntimeError("template.html にデータの埋め込み位置がありません")
    with open(out_path, "w", encoding="utf-8", errors="replace") as f:
        f.write(tpl.replace(DATA_MARKER, payload, 1))


def write_csv(data, out_path):
    with open(out_path, "w", encoding="utf-8-sig", newline="", errors="replace") as f:
        w = csv.writer(f)
        w.writerow(CSV_COLUMNS)
        for row in readable_findings(data):
            row["status"] = STATUS_LABELS[row["status"]]
            row["use"] = USES[row["use"]]
            w.writerow([row[c] for c in CSV_COLUMNS])


def write_json(data, out_path):
    out = OrderedDict([("meta", data["meta"]), ("findings", list(readable_findings(data)))])
    with open(out_path, "w", encoding="utf-8", errors="replace") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)


def print_summary(data, out=None):
    out = out or sys.stderr
    meta = data["meta"]
    print("", file=out)
    for w in meta["warnings"]:
        print("注意: " + w, file=out)
    if meta["variant"]:
        print("バリアント: %s（このバリアントに入るファイルだけ）" % meta["variant"], file=out)
    c, base = meta["counts"], data.get("baseline")

    def delta(s):
        if not base:
            return ""
        d = c[s] - base["counts"].get(s, 0)
        return " (%+d)" % d if d else " (±0)"
    print("判定別: " + " / ".join("%s %d%s" % (STATUS_LABELS[s], c[s], delta(s)) for s in STATUSES), file=out)
    if meta["outsideFindings"]:
        print("%s: %d 件（どのバリアントにも入らない場所。上の件数には含めていません）"
              % (OUTSIDE_LABEL, meta["outsideFindings"]), file=out)
    if meta["skipped"]:
        print("検出しなかったもの: " + " / ".join("%s %d" % kv for kv in sorted(meta["skipped"].items())), file=out)
    if meta["suppressed"]:
        print("hardcoded:ignore で除外: %d 件" % meta["suppressed"], file=out)
    cmp_ = data.get("compare")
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
        description="ハードコードされた文字列とマジックナンバーを検出し、HTML / CSV / JSON で出力します。")
    ap.add_argument("project", help="Android プロジェクトのルートディレクトリ")
    ap.add_argument("-o", "--output", default="hardcoded.html", help="出力 HTML（既定: hardcoded.html）")
    ap.add_argument("--csv", help="検出結果を CSV でも出力する場合のパス")
    ap.add_argument("--json", help="検出結果を JSON でも出力する場合のパス（--compare の入力に使えます）")
    ap.add_argument("--compare", metavar="JSON", help="前回の --json の出力と比べて、増減を表示する")
    ap.add_argument("--only", choices=["strings", "numbers"], help="文字列だけ・数値だけを検出する（既定: 両方）")
    ap.add_argument("--ui-call", action="append", default=[], metavar="NAME[:N]",
                    help="渡した文字列が画面に出る独自の関数（例: showToast、showMessage:1）。N は 0 から数えた引数の位置"
                         "（既定 0。0,1 のように複数も可）。複数指定可")
    ap.add_argument("--ignore-number", action="append", default=[], metavar="N",
                    help="0・1・-1 のほかに検出しない数値（例: 2、100）。負の数は --ignore-number=-2 と書く。複数指定可")
    ap.add_argument("--include-tests", action="store_true",
                    help="src/test, src/androidTest などテスト用のソースセットも対象にする（既定は対象外）")
    ap.add_argument("--exclude", action="append", default=[], metavar="GLOB",
                    help="除外するパス（ルートからの相対, glob）。複数指定可")
    ap.add_argument("--variant", metavar="NAME",
                    help="このビルドバリアント（例: freeDebug）に入るファイルだけを対象にする")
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
    try:
        options = Options(args.only, [parse_ui_call(v) for v in args.ui_call],
                          [parse_ignore_number(v) for v in args.ignore_number])
    except ValueError as e:
        return fail(str(e))
    baseline = None
    if args.compare:
        try:
            baseline = load_baseline(args.compare)
        except (OSError, ValueError, KeyError) as e:
            return fail("--compare を読み込めません: %s" % e)
    try:
        data = run_scan(args.project, args.include_tests, args.exclude, verbose=not args.quiet,
                        variant=args.variant, options=options)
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
