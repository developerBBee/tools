#!/usr/bin/env python3
"""
android-data-class: 通常の Kotlin の `class` のうち、`data class` に移行したほうがよいもの（値を持つことが
主な役割のクラス）を検出し、ローカルで開ける単一 HTML（と CSV / JSON）に一覧化する静的解析ツール。

- Python 3.8+ 標準ライブラリのみで動作（追加インストール不要・ネットワーク通信なし）
- 対象: Kotlin（*.kt）の通常の class。Java のクラスは検出しない（スーパークラスをたどるときだけ読む）
- 判定の区分
    ready    … data class にできる（プライマリコンストラクタの引数がすべて val で、関数を持たない）
    move     … コンストラクタへの移動が必要（プロパティがクラスの本体にだけある・引数が val でない）
    review   … 要確認（関数を持つ・private constructor・スーパークラスを継承・配列や関数型のプロパティなど）
- 印: equals / hashCode / toString を手書きしているもの、ライブラリ（Gson・Moshi・@Parcelize・Room など）の注意
- 候補にしないもの: data / value / enum / sealed / abstract / open / inner などのクラス、var のプロパティを
  持つクラス、Realm のモデル、Activity / Fragment / View / ViewModel などを継承するクラス、DI のクラス
- 正規表現と括弧の対応による軽量な解析。型の解決はしない（README の「制限事項」を参照）

使い方:
    python3 data_class.py <プロジェクトのルート> [-o 出力.html] [--csv 出力.csv]
                          [--json 出力.json] [--compare 前回.json] [--include-tests]
                          [--variant NAME] [--exclude GLOB] [--exclude-annotation NAME]
                          [--exclude-super NAME] ...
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

TOOL_NAME = "android-data-class"
TOOL_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(TOOL_DIR, os.pardir, "android-common"))
try:
    import android_variants as av
except ImportError:  # pragma: no cover
    raise SystemExit("android-common/android_variants.py が見つかりません。"
                     "android-data-class と android-common を同じディレクトリに置いてください。")
TEMPLATE_PATH = os.path.join(TOOL_DIR, "template.html")
DATA_MARKER = "/*__DC_DATA__*/null"

STATUSES = ["ready", "move", "review"]
STATUS_LABELS = {"ready": "data class にできる", "move": "コンストラクタへの移動が必要", "review": "要確認"}
FLAGS = ["manual", "lib"]
FLAG_LABELS = {"manual": "equals などを手書き", "lib": "ライブラリの注意"}
OUTSIDE_LABEL = "ビルド外"

# 候補にしない理由（meta.skipped のキー → 説明）
SKIP_LABELS = OrderedDict([
    ("data", "すでに data class"),
    ("value", "value / inline class"),
    ("enum", "enum class"),
    ("annotation", "annotation class"),
    ("sealed", "sealed class"),
    ("abstract", "abstract class"),
    ("open", "open class（継承されうる）"),
    ("inner", "inner class"),
    ("expect", "expect / external class"),
    ("var", "var のプロパティがある"),
    ("noprops", "プロパティがない"),
    ("realm", "Realm のモデル"),
    ("framework", "Android のクラス・例外などを継承"),
    ("di", "DI のクラス（@Inject constructor など）"),
    ("option", "--exclude-annotation / --exclude-super で除外"),
])
SKIP_MODS = {"data": "data", "value": "value", "inline": "value", "enum": "enum", "annotation": "annotation",
             "sealed": "sealed", "abstract": "abstract", "open": "open", "inner": "inner", "expect": "expect",
             "external": "expect"}

ALWAYS_SKIP_DIRS = set(av.ALWAYS_SKIP_DIRS) | {"node_modules", ".svn", ".hg", "__pycache__"}
OUTSIDE_SRC_SKIP_DIRS = set(av.OUTSIDE_SRC_SKIP_DIRS) | {"intermediates"}

MODIFIERS = {"private", "protected", "internal", "public", "override", "open", "abstract", "lateinit",
             "const", "final", "external", "expect", "actual", "inline", "sealed", "data", "inner",
             "enum", "annotation", "companion", "vararg", "noinline", "crossinline", "value", "tailrec",
             "operator", "infix", "suspend", "fun"}
CLASS_MODIFIERS = MODIFIERS - {"fun", "vararg", "noinline", "crossinline", "lateinit", "const", "override",
                               "tailrec", "operator", "infix", "suspend", "companion"}

# スーパークラス（またはその先祖）がこの名前なら、Android のクラス・例外として候補にしない（最後の . の後で比べる）
FRAMEWORK_SUFFIXES = ("Activity", "Fragment", "FragmentCompat", "View", "ViewGroup", "Layout", "Service",
                      "Receiver", "Provider", "Application", "ViewModel", "Adapter", "ViewHolder", "Exception",
                      "Error", "Throwable", "Dialog", "Worker", "Thread", "Handler", "AsyncTask", "LiveData",
                      "Drawable", "Preference", "ItemDecoration", "Binder", "Callback", "Behavior")
FRAMEWORK_NAMES = {"Any", "Object"}   # これは継承していても問題ない（除外しない）
REALM_TYPES = {"RealmObject", "RealmModel", "EmbeddedRealmObject", "TypedRealmObject", "RealmClass"}
DI_CLASS_ANNOTATIONS = {"Singleton", "HiltViewModel", "Module", "AndroidEntryPoint", "HiltAndroidApp",
                        "Component", "Subcomponent", "Reusable", "ActivityScoped", "FragmentScoped",
                        "ViewModelScoped", "ServiceScoped", "ActivityRetainedScoped"}
# ライブラリの注意（アノテーション → 説明）
LIB_ANNOTATIONS = OrderedDict([
    ("Parcelize", "@Parcelize（data class でも使える。Parcel に書く内容は変わらない）"),
    ("Entity", "Room の @Entity（data class でも使える。主キー以外も equals に入る）"),
    ("Serializable", "kotlinx.serialization の @Serializable（data class でも使える）"),
    ("JsonClass", "Moshi の @JsonClass（data class でも使える）"),
    ("SerializedName", "Gson の @SerializedName（Gson は既定値・null 安全を無視して作るので、移行後も同じ注意が要る）"),
    ("Expose", "Gson の @Expose（Gson は既定値・null 安全を無視して作るので、移行後も同じ注意が要る）"),
    ("Json", "Moshi の @Json（data class でも使える）"),
    ("ColumnInfo", "Room の @ColumnInfo（data class でも使える）"),
    ("PrimaryKey", "Room の @PrimaryKey（data class でも使える。主キー以外も equals に入る）"),
])
LIB_SUPERS = {"Parcelable": "Parcelable を手で実装している（移行しても writeToParcel などは残す）"}
GENERATED = {"equals", "hashCode", "toString"}
ARRAY_TYPE_RE = re.compile(r"\bArray\s*<|\b(?:Int|Long|Short|Byte|Char|Float|Double|Boolean|UInt|ULong|UShort|UByte)Array\b")

IGNORE_RE = re.compile(r"data-class:ignore(-next-line)?")
SNIPPET_MAX = 200

TOKEN_RE = re.compile(
    r"`[^`\n]+`|[A-Za-z_][A-Za-z0-9_]*|0[xXbB][0-9A-Fa-f_]+[uUlL]*|\d[\d_]*(?:\.\d[\d_]*)?(?:[eE][+-]?\d+)?[fFdDuUlL]*"
    r"|\?\.|\?:|::|\.\.<|\.\.|->|\+\+|--|===|!==|==|!=|<=|>=|\+=|-=|\*=|/=|%=|&&|\|\||\n|[^\s]")


# ---------------------------------------------------------------------------
# 前処理: コメントと文字列の中身を空白化する（改行と文字位置は保つ）
# ---------------------------------------------------------------------------
def clean_source(src):
    """// と /* */ を空白にし、文字列・文字のリテラルの中身を空白にする。
    文字列テンプレートの ${ ... } は、中のコードを残して ( ... ) に置き換える（中括弧の対応を崩さないため）。"""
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


def ident(t):
    return t[:1].isalpha() or t[:1] == "_" or t[:1] == "`"


def bare(name):
    return name[1:-1] if name.startswith("`") else name


def last_seg(name):
    return bare(name.rsplit(".", 1)[-1])


# ---------------------------------------------------------------------------
# Kotlin のクラスの解析
# ---------------------------------------------------------------------------
class Param:
    __slots__ = ("name", "binding", "vis", "annotations", "type", "vararg", "default")

    def __init__(self):
        self.name = ""
        self.binding = None    # "val" / "var" / None（ただの引数）
        self.vis = ""
        self.annotations = []
        self.type = ""
        self.vararg = False
        self.default = False


class Member:
    __slots__ = ("kind", "name", "binding", "mods", "annotations", "state", "type")

    def __init__(self, kind, name):
        self.kind, self.name = kind, name    # kind: "prop" / "fun"
        self.binding = None
        self.mods = set()
        self.annotations = []
        self.state = False      # プロパティが値を持つ（初期化子あり・init で代入）か。getter・委譲は False
        self.type = ""


class KClass:
    __slots__ = ("name", "pos", "pos_tok", "line", "col", "mods", "annotations", "ctor_vis", "ctor_annotations",
                 "params", "has_ctor", "supers", "members", "container", "body", "secondary")

    def __init__(self, name, pos):
        self.name, self.pos = name, pos
        self.pos_tok = 0
        self.line = self.col = 0
        self.mods = set()
        self.annotations = []
        self.ctor_vis = ""
        self.ctor_annotations = []
        self.params = []
        self.has_ctor = False
        self.supers = []        # [(名前, スーパークラスの呼び出しの括弧があるか)]
        self.members = []
        self.container = ""
        self.body = None        # (開き括弧のトークン位置, 閉じ括弧のトークン位置)
        self.secondary = 0


class KotlinFile:
    """1 つの Kotlin ファイルのクラス（class / object の本体の範囲と、class の中身）。"""

    def __init__(self, text):
        self.text = text
        self.toks = [(m.group(0), m.start()) for m in TOKEN_RE.finditer(text)]
        self.line_starts = [0] + [m.end() for m in re.finditer("\n", text)]
        self.match = {}
        self.parent = {}        # { の位置 → それを囲む { の位置（なければ None）}
        self._match_brackets()
        self.scopes = {}        # { の位置 → (class / object の名前, class か)
        self.classes = []
        self._parse()

    def tok(self, i):
        return self.toks[i][0] if 0 <= i < len(self.toks) else ""

    def line_col(self, pos):
        ln = bisect.bisect_right(self.line_starts, pos) - 1
        return ln + 1, pos - self.line_starts[ln]

    def _match_brackets(self):
        stacks = {"{": [], "(": [], "[": []}
        close = {"}": "{", ")": "(", "]": "["}
        for i, (t, _p) in enumerate(self.toks):
            if t in stacks:
                if t == "{":
                    self.parent[i] = stacks["{"][-1] if stacks["{"] else None
                stacks[t].append(i)
            elif t in close and stacks[close[t]]:
                j = stacks[close[t]].pop()
                self.match[j] = i
                self.match[i] = j

    def skip_nl(self, i):
        while self.tok(i) == "\n":
            i += 1
        return i

    def skip_angle(self, i):
        """i が < なら、対応する > の次の位置を返す。"""
        if self.tok(i) != "<":
            return i
        depth = 0
        n = len(self.toks)
        while i < n:
            t = self.tok(i)
            if t == "<":
                depth += 1
            elif t == ">":
                depth -= 1
                if depth == 0:
                    return i + 1
            elif t in ("{", "}", ";", "=") or (t == "(" and depth == 0):
                return i
            elif t == "(":
                i = self.match.get(i, i)
            i += 1
        return i

    def annotation_at(self, i):
        """i が @ なら (名前, 次の位置)。@get:Name(...)、@a.b.Name にも対応。"""
        if self.tok(i) != "@" or not ident(self.tok(i + 1)):
            return None
        j = i + 1
        if self.tok(j + 1) == ":" and ident(self.tok(j + 2)):   # 使用場所の指定（@get:Name）
            j += 2
        name = self.tok(j)
        while self.tok(j + 1) == "." and ident(self.tok(j + 2)):
            j += 2
            name = self.tok(j)
        j += 1
        if self.tok(j) == "<":
            j = self.skip_angle(j)
        if self.tok(j) == "(" and j in self.match:
            j = self.match[j] + 1
        return bare(name), j

    def mods_before(self, i):
        """トークン i の前にある修飾子とアノテーション（後ろ向きに読む）。"""
        mods, annotations = set(), []
        j = i - 1
        while j >= 0:
            t = self.tok(j)
            if t == "\n":
                j -= 1
                continue
            if t in MODIFIERS and t != "fun":
                mods.add(t)
                j -= 1
                continue
            k = j
            if t == ")" and j in self.match:
                k = self.match[j] - 1
                if self.tok(k) == ">":   # @Ann<T>(...) は扱わない
                    break
            if not ident(self.tok(k)):
                break
            name = self.tok(k)
            while self.tok(k - 1) == "." and ident(self.tok(k - 2)):
                k -= 2
            if self.tok(k - 1) == ":" and ident(self.tok(k - 2)) and self.tok(k - 3) == "@":
                k -= 2
            if self.tok(k - 1) != "@":
                break
            annotations.append(bare(name))
            j = k - 2
        annotations.reverse()
        return mods, annotations

    # ---- 全体 --------------------------------------------------------------
    def _parse(self):
        n = len(self.toks)
        for i in range(n):
            t = self.tok(i)
            if t not in ("class", "object", "interface"):
                continue
            prev = self.tok(i - 1)
            if prev in ("::", "."):
                continue
            if t == "object":
                self._register_object(i)
                continue
            if t == "interface":
                self._register_scope(i, self.tok(i + 1) if ident(self.tok(i + 1)) else "?", False)
                continue
            if prev == "companion" or not ident(self.tok(i + 1)):
                continue
            k = self._parse_class(i)
            if k is not None:
                self.classes.append(k)
        for k in self.classes:
            k.container = self.container_of(k.pos_tok)

    def _register_object(self, i):
        name = self.tok(i + 1) if ident(self.tok(i + 1)) else ("Companion" if self.tok(i - 1) == "companion" else "")
        if not name:
            return   # object 式
        self._register_scope(i, name, False)

    def _register_scope(self, i, name, is_class):
        """class / object / interface の本体の { を探して、名前を登録する。"""
        n = len(self.toks)
        j = i + 1
        while j < n:
            t = self.tok(j)
            if t == "{":
                self.scopes[j] = (bare(name), is_class)
                return j
            if t in ("(", "["):
                j = self.match.get(j, j)
            elif t in ("}", ";", ")", "]") or t in ("class", "object", "interface", "fun", "val", "var"):
                return None
            elif t == "\n":
                nx = self.skip_nl(j)
                if self.tok(nx) not in (":", "{", ",", "where") and self.tok(j - 1) not in (":", ",", "("):
                    return None
            j += 1
        return None

    def container_of(self, ti):
        """トークン ti を囲む class / object の名前（Outer.Inner）。関数の中のクラスは関数の囲みで止めない。"""
        names = []
        # ti を含む { を内側から外側へ
        b = None
        for i in range(ti - 1, -1, -1):
            if self.tok(i) == "{" and self.match.get(i, len(self.toks)) > ti:
                b = i
                break
        while b is not None:
            if b in self.scopes:
                names.append(self.scopes[b][0])
            b = self.parent.get(b)
        return ".".join(reversed(names))

    def _parse_class(self, i):
        k = KClass(bare(self.tok(i + 1)), self.toks[i][1])
        k.pos_tok = i
        k.line, k.col = self.line_col(self.toks[i][1])
        k.mods, k.annotations = self.mods_before(i)
        j = i + 2
        j = self.skip_angle(j)
        # プライマリコンストラクタ: [アノテーション] [修飾子] [constructor] ( ... )
        h = j
        anns, vis, saw_ctor = [], "", False
        while True:
            t = self.tok(h)
            a = self.annotation_at(h)
            if a:
                anns.append(a[0])
                h = a[1]
            elif t in ("private", "protected", "internal", "public"):
                vis = t
                h += 1
            elif t == "constructor":
                saw_ctor = True
                h += 1
            else:
                break
        if self.tok(h) == "(" and h in self.match:
            k.has_ctor = True
            k.ctor_vis, k.ctor_annotations = vis, anns
            k.params = self._parse_params(h, self.match[h])
            j = self.match[h] + 1
        elif saw_ctor:
            j = h
        # スーパータイプ
        nx = self.skip_nl(j)
        if self.tok(nx) == ":":
            j = self._parse_supers(k, nx + 1)
        nx = self.skip_nl(j)
        if self.tok(nx) == "where":
            while nx < len(self.toks) and self.tok(nx) not in ("{", "\n", ";", "}"):
                nx += 1
            nx = self.skip_nl(nx)
        if self.tok(nx) == "{" and nx in self.match:
            k.body = (nx, self.match[nx])
            self.scopes[nx] = (k.name, True)
            self._parse_body(k)
        return k

    def _parse_supers(self, k, j):
        n = len(self.toks)
        while j < n:
            j = self.skip_nl(j)
            while self.annotation_at(j):
                j = self.annotation_at(j)[1]
            if not ident(self.tok(j)):
                break
            name = self.tok(j)
            while self.tok(j + 1) == "." and ident(self.tok(j + 2)):
                j += 2
                name += "." + self.tok(j)
            j += 1
            j = self.skip_angle(j)
            if self.tok(j) == "?":
                j += 1
            call = False
            if self.tok(j) == "(" and j in self.match:
                call = True
                j = self.match[j] + 1
            k.supers.append((name, call))
            if self.tok(j) == "by":   # 委譲: 次の , / { / 行末まで読み飛ばす
                j += 1
                while j < n and self.tok(j) not in (",", "{", "\n", ";", "}"):
                    if self.tok(j) in ("(", "["):
                        j = self.match.get(j, j)
                    j += 1
            nx = self.skip_nl(j)
            if self.tok(nx) == ",":
                j = nx + 1
                continue
            break
        return j

    def _parse_params(self, a, b):
        """( の位置 a から ) の位置 b までの引数。"""
        params, cur, angle, after_eq = [], [], 0, False
        i = a + 1
        while i < b:
            t = self.tok(i)
            if t in ("(", "[", "{") and i in self.match:
                cur.append(i)
                i = self.match[i] + 1
                continue
            if not after_eq:
                if t == "<":
                    angle += 1
                elif t == ">" and angle:
                    angle -= 1
                elif t == "=" and not angle:
                    after_eq = True
            if t == "," and (after_eq or not angle):
                params.append(cur)
                cur, angle, after_eq = [], 0, False
            elif t != "\n":
                cur.append(i)
            i += 1
        if cur:
            params.append(cur)
        out = []
        for idxs in params:
            p = self._param_of(idxs)
            if p:
                out.append(p)
        return out

    def _param_of(self, idxs):
        p = Param()
        pos = 0
        while pos < len(idxs):
            i = idxs[pos]
            t = self.tok(i)
            if t == "@":
                a = self.annotation_at(i)
                if not a:
                    pos += 1
                    continue
                p.annotations.append(a[0])
                while pos < len(idxs) and idxs[pos] < a[1]:
                    pos += 1
                continue
            if t in ("val", "var"):
                p.binding = t
            elif t == "vararg":
                p.vararg = True
            elif t in ("private", "protected", "internal", "public"):
                p.vis = t
            elif t in MODIFIERS and not (pos + 1 < len(idxs) and self.tok(idxs[pos + 1]) == ":"):
                pass   # value・data なども引数の名前に使えるので、: が続くときは名前とみなす
            elif ident(t):
                p.name = bare(t)
                rest = idxs[pos + 1:]
                if rest and self.tok(rest[0]) == ":":
                    ty = []
                    for r in rest[1:]:
                        if self.tok(r) == "=":
                            p.default = True
                            break
                        ty.append(r)
                    if ty:
                        s, e = self.toks[ty[0]][1], ty[-1]
                        end = self.match[e] if self.tok(e) in ("(", "[", "{") and e in self.match else e
                        p.type = " ".join(self.text[s:self.toks[end][1] + len(self.tok(end))].split())
                break
            pos += 1
        return p if p.name else None

    def _parse_body(self, k):
        a, b = k.body
        i = a + 1
        while i < b:
            t = self.tok(i)
            if t in ("{", "(", "[") and i in self.match:
                i = self.match[i] + 1
                continue
            if t in ("val", "var") and self.tok(i - 1) not in ("::", "."):
                i = self._body_prop(k, i, b)
                continue
            if t == "fun" and self.tok(i - 1) not in ("::", "."):
                self._body_fun(k, i)
            elif t == "constructor" and self.tok(i + 1) == "(":
                k.secondary += 1
            i += 1

    def _body_prop(self, k, i, b):
        mods, anns = self.mods_before(i)
        j = i + 1
        j = self.skip_angle(j)
        if not ident(self.tok(j)):
            return i + 1
        name = self.tok(j)
        ext = False
        while self.tok(j + 1) == "." and ident(self.tok(j + 2)):   # 拡張プロパティ
            j += 2
            name = self.tok(j)
            ext = True
        m = Member("prop", bare(name))
        m.binding, m.mods, m.annotations = self.tok(i), mods, anns
        j += 1
        ty_start = None
        if self.tok(j) == ":":
            ty_start = j + 1
        angle = 0
        state = None
        ty_end = None
        while j < b:
            t = self.tok(j)
            if t in ("(", "[", "{") and j in self.match:
                j = self.match[j] + 1
                continue
            if t == "<":
                angle += 1
            elif t == ">" and angle:
                angle -= 1
            elif angle == 0 and t == "=":
                state, ty_end = True, j
                break
            elif angle == 0 and t == "by":
                state, ty_end = False, j
                break
            elif angle == 0 and t in ("get", "set") and self.tok(j - 1) not in (".", "?.", ":"):
                state, ty_end = False, j
                break
            elif t in ("\n", ";", "}"):
                ty_end = j
                nx = self.skip_nl(j)
                while self.annotation_at(nx):
                    nx = self.skip_nl(self.annotation_at(nx)[1])
                while self.tok(nx) in ("private", "protected", "internal", "public"):
                    nx += 1
                state = self.tok(nx) not in ("get", "set")
                break
            j += 1
        if ty_start is not None and ty_end is not None and ty_end > ty_start:
            s = self.toks[ty_start][1]
            e = self.toks[ty_end - 1][1] + len(self.tok(ty_end - 1))
            m.type = " ".join(self.text[s:e].split())
        m.state = bool(state) and not ext and "abstract" not in mods
        k.members.append(m)
        return j if j > i else i + 1

    def _body_fun(self, k, i):
        j = self.skip_angle(i + 1)
        if not ident(self.tok(j)):
            return
        name = self.tok(j)
        while self.tok(j + 1) == "." and ident(self.tok(j + 2)):
            j += 2
            name = self.tok(j)
        j += 1
        if self.tok(j) == "<":   # 拡張関数の受け手の型引数（Foo<T>.bar）
            e = self.skip_angle(j)
            if self.tok(e) == "." and ident(self.tok(e + 1)):
                name = self.tok(e + 1)
        mods, anns = self.mods_before(i)
        m = Member("fun", bare(name))
        m.mods, m.annotations = mods, anns
        k.members.append(m)


# ---------------------------------------------------------------------------
# Java（スーパークラスをたどるためだけに読む）
# ---------------------------------------------------------------------------
JAVA_CLASS_RE = re.compile(
    r"\b(?:class|interface)\s+([A-Za-z_]\w*)\s*(?:<[^{]*?>)?\s*(?:extends\s+([\w.<>,\s?]+?))?\s*"
    r"(?:implements\s+([\w.<>,\s?]+?))?\s*\{")


def java_classes(text):
    out = []
    for m in JAVA_CLASS_RE.finditer(text):
        supers = []
        for g in (m.group(2), m.group(3)):
            if g:
                g = re.sub(r"<[^<>]*>", "", re.sub(r"<[^<>]*>", "", g))
                supers += [s.strip() for s in g.split(",") if s.strip()]
        out.append((m.group(1), supers))
    return out


# ---------------------------------------------------------------------------
# プロジェクトの走査
# ---------------------------------------------------------------------------
def file_kind(rel):
    if rel.endswith(".kt"):
        return "kotlin"
    if rel.endswith(".java"):
        return "java"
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
            if not name.startswith("?") and mrel in sets and \
                    any(name in sets[mrel][kk] for kk in ("main", "test", "androidTest", "testFixtures")):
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
    """2 つのファイルが同じバリアントに入りうるか。どちらかがビルド外なら、安全側に「入りうる」とする。"""
    return not a or not b or bool(a & b)


def parse_ignores(raw):
    """data-class:ignore のある行（1 始まり）の集合。"""
    lines = set()
    for idx, line in enumerate(raw.split("\n"), 1):
        if "data-class:ignore" not in line:
            continue
        for m in IGNORE_RE.finditer(line):
            lines.add(idx + 1 if m.group(1) else idx)
    return lines


def is_framework(name):
    s = last_seg(name)
    if s in FRAMEWORK_NAMES:
        return False
    return any(s.endswith(suf) for suf in FRAMEWORK_SUFFIXES)


class TypeIndex:
    """単純名 → [(マスク, スーパータイプの名前の並び)]。Kotlin と Java のクラス・interface。"""

    def __init__(self):
        self.by_name = defaultdict(list)

    def add(self, name, mask, supers):
        self.by_name[name].append((mask, supers))

    def ancestors(self, supers, mask, excl_super):
        """スーパータイプを（プロジェクトの中の定義をたどって）調べ、見つかった区分の集合を返す。
        realm / framework / option。同じバリアントに入りうる定義はすべてたどる（どれかで当たれば当たり）。"""
        found = {}
        seen = set()
        stack = [(s, 0) for s in supers]
        while stack:
            name, depth = stack.pop()
            s = last_seg(name)
            if s in seen or depth > 20:
                continue
            seen.add(s)
            if s in REALM_TYPES:
                found.setdefault("realm", s)
            if s in excl_super:
                found.setdefault("option", s)
            if is_framework(s):
                found.setdefault("framework", s)
            for m, sup in self.by_name.get(s, ()):
                if coexist(mask, m):
                    stack.extend((x, depth + 1) for x in sup)
        return found


def judge(k, mask, types, excl_ann, excl_super):
    """(skip のキー, 区分, 理由, 印, プロパティの名前)。skip のときは区分以降は None。"""
    for mod in sorted(k.mods):
        if mod in SKIP_MODS:
            return SKIP_MODS[mod], None, None, None, None
    anns = set(k.annotations)
    if anns & excl_ann:
        return "option", None, None, None, None
    sup = types.ancestors([s for s, _ in k.supers], mask, excl_super)
    if "realm" in sup or "RealmClass" in anns:
        return "realm", None, None, None, None
    if "option" in sup:
        return "option", None, None, None, None
    if "framework" in sup:
        return "framework", None, None, None, None
    if "Inject" in k.ctor_annotations or anns & DI_CLASS_ANNOTATIONS:
        return "di", None, None, None, None
    props = [m for m in k.members if m.kind == "prop"]
    if any(p.binding == "var" for p in k.params) or any(m.binding == "var" for m in props):
        return "var", None, None, None, None
    ctor_props = [p for p in k.params if p.binding]
    plain = [p for p in k.params if not p.binding]
    body_state = [m for m in props if m.state]
    if not ctor_props and not plain and not body_state:
        return "noprops", None, None, None, None

    reasons, review, move = [], [], []
    flags = []
    funs = [m for m in k.members if m.kind == "fun"]
    manual = sorted({m.name for m in funs if m.name in GENERATED and "override" in m.mods},
                    key=["equals", "hashCode", "toString"].index)
    other_funs = [m.name for m in funs if not (m.name in GENERATED and "override" in m.mods)]
    same = [p.name for p in plain if any(m.name == p.name for m in body_state)]
    if same:
        move.append("コンストラクタの引数 %s を val にして、本体の同じ名前のプロパティを消す" % ", ".join(same))
    rest_plain = [p.name for p in plain if p.name not in same]
    if rest_plain:
        move.append("コンストラクタの引数 %s を val にする（data class の引数はすべてプロパティにする）"
                    % ", ".join(rest_plain))
    body_state = [m for m in body_state if m.name not in same]
    if body_state and not ctor_props:
        move.append("本体のプロパティ %s をコンストラクタに移す" % ", ".join(m.name for m in body_state))
    elif body_state:
        review.append("本体のプロパティ %s は equals・copy に含まれない（コンストラクタの値から求めるものか確認）"
                      % ", ".join(m.name for m in body_state))
    bad = [n for n in other_funs if n == "copy" or re.match(r"component\d+$", n)]
    if bad:
        review.append("%s を自分で定義している（data class では定義できない）" % ", ".join(sorted(set(bad))))
    rest = [n for n in other_funs if n not in bad]
    if rest:
        names = sorted(set(rest))
        shown = ", ".join(names[:6]) + (" ほか %d 個" % (len(names) - 6) if len(names) > 6 else "")
        review.append("関数を持つ（%s）。処理を持つクラスなら data class にしない" % shown)
    if k.ctor_vis == "private":
        review.append("コンストラクタが private（data class の copy() からインスタンスを作れるかは Kotlin のバージョンで異なる。作り方を制限している意図を確認）")
    calls = [s for s, call in k.supers if call]
    if calls:
        review.append("スーパークラス %s を継承している（スーパークラスの equals などとの関係を確認）"
                      % ", ".join(last_seg(s) for s in calls))
    for p in ctor_props:
        if ARRAY_TYPE_RE.search(p.type):
            review.append("配列のプロパティ %s（data class の equals は配列の中身を比べない）" % p.name)
        elif "->" in p.type:
            review.append("関数型のプロパティ %s（equals はインスタンスが同じかで比べる）" % p.name)
    if any(p.vararg for p in k.params):
        review.append("vararg の引数がある（配列になり、equals は中身を比べない）")
    if manual:
        flags.append("manual")
        reasons.append("%s を手書きしている（移行すると消せる。手書きのものを残すとそちらが使われる。"
                       "消す前に、今の比べ方が全プロパティでの比較と同じか確認）" % " / ".join(manual))
    lib = []
    all_anns = list(k.annotations) + [a for p in k.params for a in p.annotations] + \
        [a for m in props for a in m.annotations]
    for a in LIB_ANNOTATIONS:
        if a in all_anns:
            lib.append(LIB_ANNOTATIONS[a])
    for s, _call in k.supers:
        if last_seg(s) in LIB_SUPERS and "Parcelize" not in k.annotations:
            lib.append(LIB_SUPERS[last_seg(s)])
    if lib:
        flags.append("lib")
        reasons.extend(lib)
    status = "review" if review else "move" if move else "ready"
    names = [p.name for p in ctor_props] + [p.name for p in plain] + \
        [m.name for m in body_state if not ctor_props]
    return None, status, review + move + reasons, flags, list(OrderedDict.fromkeys(names))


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


def run_scan(root, include_tests=False, excludes=(), verbose=True, variant=None,
             exclude_annotations=(), exclude_supers=(), collect_skipped=False):
    """collect_skipped: 候補にしなかったクラスを data["skippedClasses"] に [(パス, 行, 理由のキー)] で残す（テスト用）。"""
    t0 = time.time()
    excludes = list(excludes)
    excl_ann = {a.lstrip("@") for a in exclude_annotations}
    excl_super = {last_seg(s) for s in exclude_supers}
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

    types = TypeIndex()
    kinfo = []   # Kotlin のファイルごとの (相対パス, locs, 生のテキスト, KotlinFile, マスク)
    counts = Counter()
    for n, (path, rel, kind, locs) in enumerate(files, 1):
        counts[kind] += 1
        raw = read_text(path)
        m = mask_of(locs)
        if kind == "kotlin":
            kf = KotlinFile(clean_source(raw))
            for k in kf.classes:
                types.add(k.name, m, [s for s, _ in k.supers])
            kinfo.append((rel, locs, raw, kf, m))
        else:
            for name, supers in java_classes(clean_source(raw)):
                types.add(name, m, supers)
        if verbose and n % 500 == 0:
            print("  %d / %d ファイル..." % (n, len(files)), file=sys.stderr)

    sel = None
    if variant:
        sel = [v[0] for v in variants].index(variant)
    modules = sorted({module_name(av_modules, locs[0].module, root) for _, locs, _, _, _ in kinfo})
    module_index = {mm: i for i, mm in enumerate(modules)}
    file_rows, findings = [], []
    suppressed = 0
    skipped = Counter()
    skipped_list = []
    outside_places = set()
    scanned = 0
    classes = 0
    for rel, locs, raw, kf, m in kinfo:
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
        for k in kf.classes:
            classes += 1
            skip, status, reasons, flags, props = judge(k, m, types, excl_ann, excl_super)
            if skip:
                skipped[skip] += 1
                skipped_list.append((rel, k.line, skip))
                continue
            if k.line in ignores:
                suppressed += 1
                continue
            code, col = make_snippet(raw_lines[k.line - 1], k.col)
            findings.append({
                "f": row_i, "line": k.line, "col": col, "name": k.name, "container": k.container,
                "status": status, "reasons": reasons, "flags": flags, "props": props,
                "code": code,
            })
    if sel is not None:
        variants, nv, all_mask = [variants[sel]], 1, 1
    if outside_places:
        warnings.append("どのバリアントにも入らない場所のファイルは「%s」として分けました: %s"
                        % (OUTSIDE_LABEL, ", ".join(sorted(outside_places))))
    outside_files = {i for i, f in enumerate(file_rows) if f["v"] == []}
    inside = [f for f in findings if f["f"] not in outside_files]
    by_status = Counter(f["status"] for f in inside)
    by_flag = Counter(fl for f in inside for fl in f["flags"])
    data = {
        "meta": {
            "tool": TOOL_NAME,
            "title": os.path.basename(os.path.abspath(root).rstrip(os.sep)) or root,
            "generated": datetime.datetime.now().strftime("%Y-%m-%d %H:%M"),
            "scannedFiles": scanned,
            "kotlinFiles": counts["kotlin"], "javaFiles": counts["java"],
            "classes": classes,
            "outsideFiles": len(outside_files),
            "outsideFindings": len(findings) - len(inside),
            "includeTests": include_tests,
            "excludes": excludes,
            "excludeAnnotations": sorted(excl_ann),
            "excludeSupers": sorted(excl_super),
            "elapsed": round(time.time() - t0, 2),
            "suppressed": suppressed,
            "warnings": warnings,
            "variants": [v[0] for v in variants],
            "variant": variant,
            "counts": {s: by_status[s] for s in STATUSES},
            "flagCounts": {fl: by_flag[fl] for fl in FLAGS},
            "skipped": OrderedDict((key, skipped[key]) for key in SKIP_LABELS if skipped[key]),
        },
        "statuses": [{"id": s, "label": STATUS_LABELS[s]} for s in STATUSES],
        "flags": [{"id": fl, "label": FLAG_LABELS[fl]} for fl in FLAGS],
        "skipLabels": SKIP_LABELS,
        "modules": modules,
        "files": file_rows,   # v: 入るバリアントの添字（null = すべて、[] = ビルド外）、vl: その説明
        "findings": findings,
        "baseline": None,
    }
    if collect_skipped:
        data["skippedClasses"] = skipped_list
    if verbose:
        print("検出: %d 件 / Kotlin %d ファイル・%d クラス (%.1f 秒)"
              % (len(findings), scanned, classes, time.time() - t0), file=sys.stderr)
    return data


# ---------------------------------------------------------------------------
# 前回結果との比較
# ---------------------------------------------------------------------------
def finding_key(file_path, f):
    return "%s|%s|%s" % (file_path, f.get("container") or "", f["name"])


def load_baseline(path):
    with open(path, "r", encoding="utf-8") as fp:
        prev = json.load(fp)
    meta = prev.get("meta", {})
    if meta.get("tool") != TOOL_NAME:
        raise ValueError("--compare には、このツールの --json で出力したファイルを指定してください: %s" % path)
    keys = [finding_key(f["file"], f) for f in prev.get("findings", []) if f.get("variants") != OUTSIDE_LABEL]
    return {"generated": meta.get("generated", ""), "path": os.path.basename(path),
            "counts": meta.get("counts", {}), "keys": keys, "variant": meta.get("variant"),
            "includeTests": meta.get("includeTests")}


def compare(data):
    """{解消した件数, 新しい件数, 注意}。"""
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
            ("status", f["status"]), ("name", f["name"]), ("container", f["container"]),
            ("module", modules[fl["m"]]), ("sourceSet", fl["s"]), ("file", fl["p"]), ("line", f["line"]),
            ("properties", ", ".join(f["props"])), ("flags", f["flags"]), ("code", f["code"]),
            ("reasons", " / ".join(f["reasons"])), ("variants", fl["vl"]),
            ("in", None if fl["v"] is None else [names[i] for i in fl["v"]]),
        ])


CSV_COLUMNS = ["status", "name", "container", "module", "sourceSet", "file", "line", "properties", "flags",
               "code", "reasons", "variants"]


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
            row["status"] = STATUS_LABELS[row["status"]]
            row["flags"] = " / ".join(FLAG_LABELS[x] for x in row["flags"])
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
        print("バリアント: %s（このバリアントに入るファイルだけを表示。スーパークラスはすべてのバリアントでたどる）"
              % meta["variant"], file=out)
    c = meta["counts"]
    base = data.get("baseline")

    def delta(s):
        if not base:
            return ""
        d = c[s] - base["counts"].get(s, 0)
        return " (%+d)" % d if d else " (±0)"
    print("判定別: " + " / ".join("%s %d%s" % (STATUS_LABELS[s], c[s], delta(s)) for s in STATUSES), file=out)
    print("印: " + " / ".join("%s %d" % (FLAG_LABELS[x], meta["flagCounts"][x]) for x in FLAGS), file=out)
    if meta.get("skipped"):
        print("候補にしなかったクラス: " + " / ".join("%s %d" % (SKIP_LABELS[k], v)
                                                   for k, v in meta["skipped"].items()), file=out)
    if meta.get("outsideFindings"):
        print("%s: %d 件（どのバリアントにも入らない場所。上の件数には含めていません）"
              % (OUTSIDE_LABEL, meta["outsideFindings"]), file=out)
    if meta.get("suppressed"):
        print("data-class:ignore で除外: %d 件" % meta["suppressed"], file=out)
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
        description="通常の Kotlin の class のうち、data class に移行したほうがよいものを検出し、HTML / CSV / JSON で出力します。")
    ap.add_argument("project", help="Android プロジェクトのルートディレクトリ")
    ap.add_argument("-o", "--output", default="data-class.html", help="出力 HTML（既定: data-class.html）")
    ap.add_argument("--csv", help="検出結果を CSV でも出力する場合のパス")
    ap.add_argument("--json", help="検出結果を JSON でも出力する場合のパス（--compare の入力に使えます）")
    ap.add_argument("--compare", metavar="JSON", help="前回の --json の出力と比べて、増減を表示する")
    ap.add_argument("--include-tests", action="store_true",
                    help="src/test, src/androidTest などテスト用のソースセットのクラスも検出する（既定は検出しない）")
    ap.add_argument("--exclude", action="append", default=[], metavar="GLOB",
                    help="除外するパス（ルートからの相対, glob）。複数指定可")
    ap.add_argument("--exclude-annotation", action="append", default=[], metavar="NAME",
                    help="このアノテーション（例: JsonAdapter）が付いたクラスを候補にしない。複数指定可")
    ap.add_argument("--exclude-super", action="append", default=[], metavar="NAME",
                    help="このクラス・interface（例: BaseModel）を継承・実装するクラスを候補にしない"
                         "（プロジェクトの中の継承もたどる）。複数指定可")
    ap.add_argument("--variant", metavar="NAME",
                    help="このビルドバリアント（例: freeDebug）に入るファイルの検出だけを表示する")
    ap.add_argument("--list-variants", action="store_true", help="ビルドバリアントの一覧を表示して終了する")
    ap.add_argument("--title", help="HTML に表示するタイトル（既定: ルートディレクトリ名）")
    ap.add_argument("-q", "--quiet", action="store_true", help="進捗とサマリーの表示を抑制する")
    args = ap.parse_args(argv)

    if not os.path.isdir(args.project):
        return fail("ディレクトリが見つかりません: %s" % args.project)
    for name in args.exclude_annotation + args.exclude_super:
        if not re.match(r"^@?[A-Za-z_][\w.]*$", name):
            return fail("クラス・アノテーションの名前ではありません: %s" % name)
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
                        variant=args.variant, exclude_annotations=args.exclude_annotation,
                        exclude_supers=args.exclude_super)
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
