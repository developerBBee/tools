#!/usr/bin/env python3
"""
android-nonnull: Kotlin の Nullable な型（`String?` など）のうち、NonNull に変えられるものを検出し、
ローカルで開ける単一 HTML（と CSV / JSON）に一覧化する静的解析ツール。

- Python 3.8+ 標準ライブラリのみで動作（追加インストール不要・ネットワーク通信なし）
- 対象: Kotlin（*.kt）で型を書いた、変数・プロパティ・コンストラクタの引数・関数の引数・関数の戻り値
- 入る値（初期値・すべての代入・すべての呼び出しの引数・すべての return）が NonNull と確かめられたものだけを出す。
  初期値や代入に null があるもの、値の型を追えないもの（ライブラリの関数の戻り値など）は出さない
- 判定の区分
    nonnull  … NonNull にできる
    review   … 要確認（Gson などのデシリアライズで null が入りうるもの、open、アノテーションなど）
- 構文と名前による軽量な解析。型の解決は、このプロジェクトの宣言と標準ライブラリの一部だけ（README の「制限事項」を参照）

使い方:
    python3 nonnull.py <プロジェクトのルート> [-o 出力.html] [--csv 出力.csv]
                       [--json 出力.json] [--compare 前回.json] [--include-tests]
                       [--variant NAME] [--exclude GLOB] ...
"""
import argparse
import csv
import datetime
import fnmatch
import json
import os
import re
import sys
import time
from collections import Counter, OrderedDict, defaultdict

TOOL_NAME = "android-nonnull"
TOOL_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, TOOL_DIR)
sys.path.insert(0, os.path.join(TOOL_DIR, os.pardir, "android-common"))
try:
    import android_reflection as ar
    import android_variants as av
except ImportError:  # pragma: no cover
    raise SystemExit("android-common/android_variants.py が見つかりません。"
                     "android-nonnull と android-common を同じディレクトリに置いてください。")
import kotlin_source as ks
from kotlin_source import Ty, bare, ident

TEMPLATE_PATH = os.path.join(TOOL_DIR, "template.html")
DATA_MARKER = "/*__NONNULL_DATA__*/null"

STATUSES = ["nonnull", "review"]
STATUS_LABELS = {"nonnull": "NonNull にできる", "review": "要確認"}
KINDS = ["local", "member", "ctor", "top", "param", "return"]
KIND_LABELS = {"local": "ローカル変数", "member": "プロパティ", "ctor": "コンストラクタの引数",
               "top": "トップレベル", "param": "関数の引数", "return": "関数の戻り値"}
OUTSIDE_LABEL = "ビルド外"

ALWAYS_SKIP_DIRS = set(av.ALWAYS_SKIP_DIRS) | {"node_modules", ".svn", ".hg", "__pycache__"}
OUTSIDE_SRC_SKIP_DIRS = set(av.OUTSIDE_SRC_SKIP_DIRS) | {"intermediates"}
SET_KINDS = ("main", "test", "androidTest", "testFixtures")
VISIBILITIES = ("private", "protected", "internal", "public")

# 付いていても NonNull にするのを妨げないアノテーション（名前が Res で終わるものも）
HARMLESS_ANNOTATIONS = {
    "Suppress", "SuppressLint", "Deprecated", "VisibleForTesting", "JvmStatic", "JvmOverloads", "JvmName", "Throws",
    "MainThread", "WorkerThread", "UiThread", "AnyThread", "BinderThread", "CheckResult", "RequiresApi", "TargetApi",
    "RequiresPermission", "Synchronized", "ColorInt", "Px", "Dimension", "IntRange", "FloatRange", "Size", "OptIn",
    "Composable", "Volatile", "Transient"}
PRIMITIVES = {"Int", "Long", "Short", "Byte", "Float", "Double", "Boolean", "Char"}
NUMBERS = {"Int", "Long", "Short", "Byte", "Float", "Double"}
LISTS = {"List", "MutableList", "ArrayList", "Array", "Collection", "Iterable", "Set", "MutableSet", "HashSet",
         "LinkedHashSet", "MutableCollection"}
MAPS = {"Map", "MutableMap", "HashMap", "LinkedHashMap"}

# ---- 標準ライブラリの戻り値（NonNull のものだけ。値は型の名前、"@" はレシーバーと同じ型、"*" は要素の型）------
STD_FUNS = {
    "listOf": "List", "mutableListOf": "MutableList", "emptyList": "List", "arrayListOf": "ArrayList",
    "listOfNotNull": "List", "setOf": "Set", "mutableSetOf": "MutableSet", "emptySet": "Set",
    "hashSetOf": "HashSet", "linkedSetOf": "LinkedHashSet", "mapOf": "Map", "mutableMapOf": "MutableMap",
    "emptyMap": "Map", "hashMapOf": "HashMap", "linkedMapOf": "LinkedHashMap", "arrayOf": "Array",
    "emptyArray": "Array", "arrayOfNulls": "Array", "intArrayOf": "IntArray", "longArrayOf": "LongArray",
    "floatArrayOf": "FloatArray", "doubleArrayOf": "DoubleArray", "booleanArrayOf": "BooleanArray",
    "byteArrayOf": "ByteArray", "charArrayOf": "CharArray", "sequenceOf": "Sequence", "emptySequence": "Sequence",
    "buildString": "String", "buildList": "List", "buildMap": "Map", "buildSet": "Set", "lazyOf": "Lazy",
    "maxOf": None, "minOf": None, "requireNotNull": None, "checkNotNull": None,
    "error": "Nothing", "TODO": "Nothing",
    # androidx.fragment.app.Fragment（@NonNull）
    "requireContext": "Context", "requireActivity": "FragmentActivity", "requireView": "View",
    "requireArguments": "Bundle",
}
UNIVERSAL = {"toString": "String", "hashCode": "Int", "equals": "Boolean", "isNullOrEmpty": "Boolean",
             "isNullOrBlank": "Boolean", "orEmpty": "@"}
NUM_CONV = {"toInt": "Int", "toLong": "Long", "toFloat": "Float", "toDouble": "Double", "toShort": "Short",
            "toByte": "Byte", "toChar": "Char"}


def _table(typ, names):
    return dict((n, typ) for n in names.split())


STRING_MEMBERS = dict(NUM_CONV, **_table(
    "String", "trim trimStart trimEnd substring substringBefore substringAfter substringBeforeLast substringAfterLast "
    "replace replaceFirst uppercase lowercase toUpperCase toLowerCase capitalize decapitalize padStart padEnd plus "
    "format reversed take takeLast drop dropLast removePrefix removeSuffix removeSurrounding trimIndent trimMargin "
    "repeat prependIndent filter"))
STRING_MEMBERS.update(_table("Int", "length indexOf lastIndexOf compareTo count"))
STRING_MEMBERS.update(_table("Boolean", "isEmpty isNotEmpty isBlank isNotBlank contains startsWith endsWith matches "
                             "toBoolean contentEquals"))
STRING_MEMBERS.update(_table("List", "split lines toList chunked"))
STRING_MEMBERS.update({"toCharArray": "CharArray", "toByteArray": "ByteArray", "get": "Char", "first": "Char",
                       "last": "Char", "toRegex": "Regex"})
LIST_MEMBERS = _table("List", "toList filter filterNot sorted sortedDescending sortedBy sortedByDescending sortedWith "
                      "map mapIndexed flatMap mapNotNull filterNotNull distinct distinctBy reversed take takeLast drop "
                      "dropLast plus minus shuffled chunked zip subList flatten filterIsInstance")
LIST_MEMBERS.update(_table("Int", "size count indexOf lastIndexOf indexOfFirst indexOfLast sumOf sumBy lastIndex"))
LIST_MEMBERS.update(_table("Boolean", "isEmpty isNotEmpty contains containsAll any all none"))
LIST_MEMBERS.update({"toMutableList": "MutableList", "toSet": "Set", "toMutableSet": "MutableSet",
                     "joinToString": "String", "get": "*", "first": "*", "last": "*", "single": "*", "random": "*",
                     "elementAt": "*", "groupBy": "Map", "associate": "Map", "associateBy": "Map",
                     "associateWith": "Map", "asSequence": "Sequence", "toTypedArray": "Array"})
MAP_MEMBERS = {"keys": "Set", "values": "Collection", "entries": "Set", "size": "Int", "isEmpty": "Boolean",
               "isNotEmpty": "Boolean", "containsKey": "Boolean", "containsValue": "Boolean", "toMap": "Map",
               "toMutableMap": "MutableMap", "toList": "List", "map": "List", "filter": "Map", "getValue": "*",
               "count": "Int"}
NUM_MEMBERS = dict(NUM_CONV, coerceAtLeast="@", coerceAtMost="@", coerceIn="@", compareTo="Int")
NULL_MEMBERS = {"firstOrNull", "lastOrNull", "getOrNull", "find", "findLast", "singleOrNull", "toIntOrNull",
                "toLongOrNull", "toDoubleOrNull", "toFloatOrNull", "maxOrNull", "minOrNull", "maxByOrNull",
                "minByOrNull", "elementAtOrNull", "randomOrNull", "takeIf", "takeUnless"}
INFIX_TYPES = {"to": "Pair", "until": "IntRange", "downTo": "IntProgression", "step": "IntProgression",
               "and": "@", "or": "@", "xor": "@", "shl": "@", "shr": "@", "ushr": "@"}

IGNORE_RE = re.compile(r"(?<![\w-])nonnull:ignore(-next-line)?")
BINDING_RE = re.compile(r"@(=?)\{([^}]*)\}")
ONE_WAY_RE = re.compile(r"""\b(?!android:|tools:)\w+:([A-Za-z_]\w*)\s*=\s*["']@\{""")
ON_CLICK_RE = re.compile(r"""android:onClick\s*=\s*["'](\w+)["']""")
XML_COMMENT_RE = re.compile(r"<!--.*?-->", re.DOTALL)
SNIPPET_MAX = 200
MAX_DEPTH = 24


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
    """[(絶対パス, 相対パス, 種類, [SourceLocation, ...])]。テストのファイルも含める（値の探索に使う）。"""
    files = []
    for dirpath, dirnames, filenames in os.walk(root):
        rel_dir = os.path.relpath(dirpath, root)
        parts = [] if rel_dir == "." else rel_dir.split(os.sep)
        in_src = "src" in parts
        keep = []
        for d in dirnames:
            if d in ALWAYS_SKIP_DIRS or (not in_src and d in OUTSIDE_SRC_SKIP_DIRS):
                continue
            if any(fnmatch.fnmatch("/".join(parts + [d]), pat) for pat in excludes):
                continue
            keep.append(d)
        dirnames[:] = sorted(keep)
        for f in sorted(filenames):
            rel = "/".join(parts + [f])
            kind = file_kind(rel)
            if kind and not any(fnmatch.fnmatch(rel, pat) for pat in excludes):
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


def parse_ignores(raw):
    """nonnull:ignore のある行（1 始まり）の集合。"""
    lines = set()
    for idx, line in enumerate(raw.split("\n"), 1):
        for m in IGNORE_RE.finditer(line):
            lines.add(idx + 1 if m.group(1) else idx)
    return lines


# ---------------------------------------------------------------------------
# 値の判定
# ---------------------------------------------------------------------------
class Val:
    """式の値。s: "n" = NonNull / "q" = null がありうる / "u" = 分からない / "c" = クラスの名前（値ではない）。
    ty は分かれば型、taints は「静的には NonNull だが、実行時に null が入りうる」理由。"""
    __slots__ = ("s", "ty", "taints", "classes", "lib")

    def __init__(self, s, ty=None, taints=(), classes=(), lib=None):
        self.s, self.ty, self.taints, self.classes, self.lib = s, ty, tuple(taints), classes, lib


UNKNOWN = Val("u")
NULL = Val("q")


def nn(name=None, taints=()):
    return Val("n", Ty(name) if name else None, taints)


def is_nothing(v):
    return v.s == "n" and v.ty is not None and v.ty.name == "Nothing"


def merge_taints(vals):
    out = []
    for v in vals:
        out += [t for t in v.taints if t not in out]
    return tuple(out)


def combine(vals):
    """分岐の値を合わせる。"""
    vals = list(vals)
    if not vals:
        return UNKNOWN
    real = [v for v in vals if not is_nothing(v)]
    if not real:
        return vals[0]
    ty = real[0].ty
    if ty is None or any(v.ty is None or v.ty.name != ty.name for v in real):
        ty = None
    taints = merge_taints(real)
    if any(v.s in ("u", "c") for v in real):
        return Val("u", ty, taints)
    return Val("q" if any(v.s == "q" for v in real) else "n", ty, taints)


def map_args(args, lam, params):
    """呼び出しの引数を、引数の並び params に対応させる。
    {引数の添字: (lo, hi) / "lambda" / None（省略）}。数や名前が合わなければ None、* で渡していれば "unknown"。"""
    if args is None:
        return "unknown"
    names = {p.name: i for i, p in enumerate(params)}
    out, pos = {}, 0
    for name, lo, hi in args:
        if name is not None:
            if name not in names or names[name] in out:
                return None
            out[names[name]] = (lo, hi)
            pos = names[name] + 1
            continue
        if pos >= len(params):
            return None
        out[pos] = (lo, hi)
        if "vararg" not in params[pos].mods:
            pos += 1
    if lam is not None:
        if not params or len(params) - 1 in out:
            return None
        out[len(params) - 1] = "lambda"
    for i, p in enumerate(params):
        if i not in out:
            if p.init is None and "vararg" not in p.mods:
                return None
            out[i] = None
    return out


class Project:
    def __init__(self, reflection):
        self.reflection = reflection
        self.kfiles = []
        self.classes = defaultdict(list)       # 単純名 → [ClassInfo]
        self.by_fq = defaultdict(list)         # 完全修飾名 → [ClassInfo]
        self.top_funs = defaultdict(list)      # 名前 → [Fun]
        self.top_props = defaultdict(list)
        self.funs_by_name = defaultdict(list)
        self.calls = defaultdict(list)         # 名前 → [Call]
        self.refs = defaultdict(list)          # ::name → [KtFile]
        self.overrides = Counter()             # override の名前
        self.aliases = set()
        self.java_calls = defaultdict(list)    # 名前 → [(JavaFile, 引数 or None, "new" / "call")]
        self.java_supers = defaultdict(list)   # 継承元の単純名 → [マスク]
        self.java_classes = defaultdict(list)
        self.xml_calls = defaultdict(list)     # データバインディングが呼ぶ・値を入れる名前 → [マスク]
        self.loose_assigns = defaultdict(list)  # 名前 → 結び付ける先を決められない代入
        self.feeds = defaultdict(list)         # 名前 → それを初期値にして型を省いた var で、NonNull でない代入があるもの
        self.unbalanced = []
        self._memo, self._active, self._calls_memo = {}, set(), {}
        self._by_target = {}

    # -- 索引 ------------------------------------------------------------------
    def add_kotlin(self, kf):
        self.kfiles.append(kf)
        self.aliases |= kf.aliases
        for c in kf.classes:
            if c.name:
                self.classes[c.name].append(c)
                self.by_fq[c.fq].append(c)
        for name, fs in kf.top_funs.items():
            self.top_funs[name] += fs
        for name, ds in kf.top_props.items():
            self.top_props[name] += ds
        for f in kf.funs:
            self.funs_by_name[f.name].append(f)
            if "override" in f.mods:
                self.overrides[f.name] += 1
        for d in kf.decls:
            if "override" in d.mods:
                self.overrides[d.name] += 1
        for call in kf.calls:
            self.calls[call.name].append(call)
            fq = kf.imports.get(call.name)
            if fq and fq.rsplit(".", 1)[-1] != call.name:      # import a.Foo as Bar
                self.calls[fq.rsplit(".", 1)[-1]].append(call)
        for name in kf.refs:
            for n in {name, kf.imports.get(name, name).rsplit(".", 1)[-1]}:
                self.refs[n].append(kf)

    def finish(self):
        for kf in self.kfiles:
            for a in kf.assigns:
                targets = self.assign_targets(a)
                if targets is None:
                    self.loose_assigns[a.name].append(a)
                else:
                    for d in targets:
                        d.assigns.append(a)
        for kf in self.kfiles:
            for d in kf.decls:
                if d.is_var and d.ty is None and d.init and d.assigns:
                    name = self._tail_name(kf, *d.init)
                    if name and any(self.assign_value(a).s != "n" for a in d.assigns):
                        self.feeds[name].append(d)

    @staticmethod
    def _tail_name(kf, lo, hi):
        """式が a.b.name か a.name(...) の形なら、その名前。"""
        i = kf.prev(hi)
        if kf.tok(i) == ")":
            i = kf.match.get(i, 0) - 1
        return bare(kf.tok(i)) if i >= lo and ident(kf.tok(i)) and kf.tok(i) not in ks.KEYWORDS else None

    # -- クラスの解決 ------------------------------------------------------------
    def resolve_class(self, kf, scope, name):
        """名前の指すクラス。([ClassInfo], 決まったか)。プロジェクトにないと分かれば ([], True)。"""
        head, _, rest = name.partition(".")
        found, certain = self._resolve_head(kf, scope, head)
        for part in rest.split(".") if rest else ():
            found = [n for c in found for n in c.nested.get(part, ())]
        return found, certain

    def _resolve_head(self, kf, scope, name):
        cands = [c for c in self.classes.get(name, ()) if coexist(c.file.mask, kf.mask)]
        if not cands:
            return [], True
        s = scope
        while s is not None:
            if s.kind == "class":
                for c in self.family(s.cls)[0]:
                    if c.name == name:
                        return [c], True
                    if name in c.nested:
                        return [n for n in c.nested[name]], True
            s = s.parent
        fq = kf.imports.get(name)
        if fq:
            return [c for c in cands if c.fq == fq], True
        same = [c for c in cands if c.outer is None and c.file.package == kf.package]
        if same:
            return same, True
        star = [c for c in cands if c.fq.rpartition(".")[0] in kf.stars]
        if star:
            return star, True
        local = [c for c in cands if c.file is kf]
        return local, bool(local) or all(c.outer is None for c in cands)

    def family(self, cls):
        """(cls とそのスーパークラスのうちプロジェクトにあるもの, すべてたどれたか)。"""
        key = ("c", id(cls))
        if key not in self._memo:
            self._memo[key] = [cls], False      # 求めている途中に、もう一度尋ねられたときの答え
            self._memo[key] = self._family(cls)
        return self._memo[key]

    def _family(self, cls):
        out, stack, closed = [], [cls], True
        while stack:
            c = stack.pop(0)
            if c in out:
                continue
            out.append(c)
            for ty in c.supers:
                found, _ = self.resolve_class(c.file, c.scope.parent if c.scope else None, ty.name)
                if not found and ty.name not in ("Any",):
                    closed = False
                stack += found
        return out, closed

    def type_classes(self, ty):
        if ty is None or ty.file is None:
            return []
        return self.resolve_class(ty.file, ty.scope, ty.name)[0]

    def members(self, cls, name, attr):
        """cls（継承元を含む）のメンバー。いちばん近いクラスのもの。(一覧, すべてたどれたか)。"""
        fam, closed = self.family(cls)
        for c in fam:
            got = getattr(c, attr).get(name)
            if got:
                return got, closed
        return [], closed

    # -- 型・宣言の値 ------------------------------------------------------------
    def type_val(self, ty):
        """書いてある型の値。"""
        if ty is None:
            return UNKNOWN
        if ty.nullable:
            return Val("q", ty)
        if ty.name in self.aliases:
            return UNKNOWN           # typealias の先が Nullable かもしれない
        s = ty.scope
        while s is not None:
            if ty.name in s.tparams:
                return UNKNOWN       # T は Nullable の型かもしれない
            s = s.parent
        if ty.name == "*":
            return UNKNOWN
        return Val("n", ty)

    def model_taint(self, d):
        """Gson などで作られるモデルのプロパティなら、読んだ値に付ける理由。"""
        c = d.owner
        if c is None or not c.name or d.kind not in ("member", "ctor") or not d.prop or "companion" in c.mods:
            return ()
        if d.ty is not None and d.ty.name in PRIMITIVES:
            return ()
        if "model" in self.reflection.ignore or c.name not in self.reflection.models:
            return ()
        return ("値の元の %s.%s は JSON などのモデルのプロパティ。Gson などでは、JSON の項目がない・null のとき、"
                "NonNull の型でも null が入る" % (c.name, d.name),)

    def decl_val(self, d):
        key = ("d", id(d))
        if key in self._memo:
            return self._memo[key]
        if key in self._active or len(self._active) > MAX_DEPTH:
            return UNKNOWN
        self._active.add(key)
        try:
            if d.ty is not None:
                v = self.type_val(d.ty)
                if v.s == "n" and d.init and not d.is_var:
                    iv = self.ev(d.file, *d.init)
                    if iv.taints:
                        v = Val("n", d.ty, iv.taints)
            elif d.getter is not None:
                v = self.fun_val(d.getter)
            elif d.init and not d.delegate:
                v = self.ev(d.file, *d.init)
                if v.s == "c":
                    v = Val("n", v.ty)
            else:
                v = UNKNOWN
            t = self.model_taint(d)
            if t and v.s == "n":
                v = Val("n", v.ty, merge_taints([v, Val("n", None, t)]))
        finally:
            self._active.discard(key)
        self._memo[key] = v
        return v

    def fun_val(self, f):
        """関数の戻り値。"""
        if f.ret is not None:
            return self.type_val(f.ret)
        if f.expr and f.body:
            key = ("f", id(f))
            if key in self._active or len(self._active) > MAX_DEPTH:
                return UNKNOWN
            self._active.add(key)
            try:
                return self.ev(f.file, *f.body)
            finally:
                self._active.discard(key)
        return nn("Unit")

    # -- 名前の解決 --------------------------------------------------------------
    def lookup(self, kf, i, name, assign=False):
        """修飾のない名前の指す宣言。([Decl], None) / ([], Val) / None（決められない）。"""
        s = kf.scope_at[i] if i < len(kf.scope_at) else None
        unsure = in_fun = False
        while s is not None:
            hit = [d for d in s.names.get(name, ()) if d.valid[0] <= i < d.valid[1]]
            if hit and not (assign and hit[-1].kind == "param"):
                return [hit[-1]], None
            if s.kind == "fun":
                in_fun = True
            if s.receiver:
                unsure = True
            if s.kind == "class":
                cls = s.cls
                if not in_fun and not assign:
                    plain = [d for d in cls.ctor if d.name == name]
                    if plain:
                        return plain, None
                got, closed = self.members(cls, name, "props")
                if not got and cls.companion is not None:
                    got, _ = self.members(cls.companion, name, "props")
                if got:
                    return None if unsure else (got, None)
                if name in cls.entries:
                    return [], Val("n", Ty(cls.name, False, (), kf, s))
                if not closed and not name.isupper():
                    unsure = True       # ライブラリのクラスから継承したメンバーかもしれない
            s = s.parent
        fq = kf.imports.get(name)
        cands = [d for d in self.top_props.get(fq.rsplit(".", 1)[-1] if fq else name, ())
                 if coexist(d.file.mask, kf.mask) and not d.extension]
        if fq:
            top = [d for d in cands if d.file.package + "." + d.name == fq]
            if not top:                 # import a.Obj.NAME
                top = [d for c in self.by_fq.get(fq.rpartition(".")[0], ())
                       for d in c.props.get(fq.rpartition(".")[2], ())]
        else:
            top = [d for d in cands if d.file.package == kf.package] or \
                [d for d in cands if d.file.package in kf.stars]
        if top:
            return None if unsure else (top, None)
        return None

    # -- スマートキャスト ----------------------------------------------------------
    def null_checks(self, kf):
        """ファイルの if (…) と、x ?: return の一覧。
        [(名前を調べる条件の範囲, 条件が真の範囲, 偽の範囲, if の添字)]。"""
        key = ("i", id(kf))
        if key not in self._memo:
            out = []
            for i, t in enumerate(kf.T):
                if t == "if" and kf.tok(i + 1) == "(":
                    e = kf.close(i + 1)
                    b = kf.skip_nl(e + 1)
                    end = kf.close(b) + 1 if kf.tok(b) == "{" else max(kf.stmt_end(b, len(kf.T)), b + 1)
                    q = kf.skip_nl(end)
                    other = None
                    if kf.tok(q) == "else" and kf.tok(kf.skip_nl(q + 1)) != "->":
                        q = kf.skip_nl(q + 1)
                        other = (q, kf.close(q) + 1 if kf.tok(q) == "{" else max(kf.stmt_end(q, len(kf.T)), q + 1))
                    out.append((i, (i + 2, e), (b, end), other))
                elif t == "?:" and kf.tok(i + 1) in ("return", "throw", "continue", "break") and ident(kf.tok(i - 1)):
                    out.append((i - 1, None, None, None))
            self._memo[key] = out
        return self._memo[key]

    def not_null_here(self, kf, j, d):
        """値の変わらないローカルの名前 d が、添字 j では null でないと確かめ済みか。"""
        if d.is_var or d.kind not in ("local", "param", "opaque") or d.file is not kf:
            return False
        for i, cond, then, other in self.null_checks(kf):
            if i < d.idx:
                continue
            if i >= j:
                break
            if cond is None:            # x ?: return のあと
                if bare(kf.T[i]) == d.name and self.same_name(kf, i, d) and self.dominates(kf, i, j):
                    return True
                continue
            if cond[1] >= j:
                continue
            if then[0] <= j < then[1]:
                if self.null_test(kf, cond, d, "!=", "&&"):
                    return True
            elif other and other[0] <= j < other[1]:
                if self.null_test(kf, cond, d, "==", "||"):
                    return True
            elif other is None and j >= then[1] and self.jumps(kf, then) and self.dominates(kf, i, j) and \
                    self.null_test(kf, cond, d, "==", "||"):
                return True
        return False

    def same_name(self, kf, i, d):
        r = self.lookup(kf, i, d.name)
        return r is not None and r[0] == [d]

    def null_test(self, kf, cond, d, op, joint):
        """条件が、x <op> null を joint（&& か ||）でつないだものを含むか。"""
        lo, hi = cond
        terms, start, k = [], lo, lo
        while k < hi:
            t = kf.T[k]
            if t in ks.OPEN:
                k = kf.close(k, hi) + 1
                continue
            if t in ("&&", "||"):
                if t != joint:
                    return False
                terms.append((start, k))
                start = k + 1
            k += 1
        terms.append((start, hi))
        for a, b in terms:
            ix = [k for k in range(a, b) if kf.T[k] != "\n"]
            if len(ix) == 3 and kf.T[ix[1]] in (op, op + "="):
                for x, y in ((ix[0], ix[2]), (ix[2], ix[0])):
                    if kf.T[y] == "null" and ident(kf.T[x]) and bare(kf.T[x]) == d.name and self.same_name(kf, x, d):
                        return True
        return False

    @staticmethod
    def jumps(kf, then):
        """分岐が return・throw などで終わるか。"""
        lo, hi = then
        if kf.T[lo] == "{":
            lo, hi = lo + 1, hi - 1
        last = None
        while lo < hi:
            if kf.T[lo] in ("\n", ";"):
                lo += 1
                continue
            last = lo
            lo = max(kf.stmt_end(lo, hi), lo + 1)
        return last is not None and kf.T[last] in ("return", "throw", "continue", "break")

    @staticmethod
    def dominates(kf, i, j):
        """添字 i から始まる文が、j の前に必ず実行されるか（同じブロックか、外側のブロックの文）。"""
        s = kf.scope_at[i]
        if s.kind == "when" or not s.start <= j < s.end:
            return False
        p = kf.prev(i)
        t = kf.tok(p)
        if t == "->":
            return s.kind == "lambda"
        if t == ")":
            return kf.tok(kf.prev(kf.match.get(p, 0))) not in ("if", "while", "for") and kf.tok(i - 1) == "\n"
        return t in ("{", ";", "}") or kf.tok(i - 1) == "\n" and t not in ks.CONTINUE_PREV

    def assign_targets(self, a):
        """代入先の宣言の一覧。決められなければ None。"""
        kf, i = a.file, a.idx
        p = kf.prev(i)
        if kf.tok(p) not in (".", "?."):
            r = self.lookup(kf, i, a.name, True)
            return r[0] if r else None
        q = kf.prev(p)
        if kf.tok(q) == "this":
            s = kf.scope_at[i]
            while s is not None and s.kind != "class":
                if s.receiver:
                    return None
                s = s.parent
            got = self.members(s.cls, a.name, "props")[0] if s is not None else None
            return got or None
        return self.receiver_props(kf, p, a.name)

    def receiver_props(self, kf, p, name):
        """p の . の前の式の型から、プロパティ name を探す。決められなければ None。"""
        v = self.ev(kf, self.chain_start(kf, p), p)
        if v.s == "c":
            out = [d for c in v.classes for h in ([c] + ([c.companion] if c.companion else []))
                   for d in self.members(h, name, "props")[0]]
            return out or (None if v.classes else [])
        if v.ty is None:
            return None
        classes = self.type_classes(v.ty)
        if not classes:
            return [] if v.ty.file is None or v.ty.name not in self.aliases else None
        out = [d for c in classes for d in self.members(c, name, "props")[0]]
        return out or None

    @staticmethod
    def chain_start(kf, p):
        """添字 p の . より前の、後置式（a.b(c).d など）の始まり。"""
        i = kf.prev(p)
        while i >= 0:
            t = kf.tok(i)
            if t == "!!":
                i = kf.prev(i)
                continue
            if t in ks.CLOSE and i in kf.match:
                o = kf.match[i]
                b = o - 1
                if t in (")", "]", "}") and b >= 0 and (ident(kf.tok(b)) and kf.tok(b) not in ks.KEYWORDS or
                                                        kf.tok(b) in (")", "]", ">", "!!", "this", "super")):
                    if kf.tok(b) == ">":
                        k = b
                        while k > 0 and kf.angle(k) != o:
                            k -= 1
                        if k == 0:
                            return o
                        b = k - 1
                    i = b
                    continue
                i = o
            elif not (ident(t) or t == "'" or t[:1].isdigit()):
                return i + 1
            elif kf.tok(i - 1) == "@" and kf.tok(i - 2) in ("this", "super"):
                i -= 2
            q = kf.prev(i)
            if kf.tok(q) in (".", "?.", "::"):
                i = kf.prev(q)
                continue
            return i
        return 0

    # -- 呼び出しの解決 ----------------------------------------------------------
    def fits(self, kf, fs, args, lam):
        return [f for f in fs if map_args(args, lam, f.params) is not None]

    def ctor_fits(self, c, args, lam):
        if c.kind in ("object", "interface"):
            return False
        lists = ([c.ctor] if c.ctor or not c.secondary else []) + c.secondary
        return any(map_args(args, lam, ps) is not None for ps in lists)

    def resolve_name_call(self, kf, i, name, args, lam):
        """修飾のない呼び出し name(...) の呼び先。([Fun / ClassInfo], 決まったか)。"""
        s = kf.scope_at[i]
        unsure = False
        while s is not None:
            got = self.fits(kf, s.funs.get(name, ()), args, lam)
            if got:
                return got, True
            if s.receiver:
                unsure = True
            if s.kind == "class":
                got = self.fits(kf, self.all_member_funs(s.cls, name), args, lam)
                if got:
                    return got, not unsure
            s = s.parent
        classes, _ = self.resolve_class(kf, kf.scope_at[i], name)
        classes = [c for c in classes if self.ctor_fits(c, args, lam)]
        if classes:
            return classes, not unsure
        fq = kf.imports.get(name)
        cands = [f for f in self.top_funs.get(fq.rsplit(".", 1)[-1] if fq else name, ())
                 if coexist(f.file.mask, kf.mask)]
        if fq:
            top = [f for f in cands if f.file.package + "." + f.name == fq]
            if not top:                 # import a.Obj.name
                top = [f for c in self.by_fq.get(fq.rpartition(".")[0], ())
                       for f in c.funs.get(fq.rpartition(".")[2], ())]
        else:
            top = [f for f in cands if f.file.package == kf.package] or \
                [f for f in cands if f.file.package in kf.stars]
        got = self.fits(kf, top, args, lam)
        return got, bool(got) and not unsure

    def all_member_funs(self, cls, name):
        """cls・継承元・companion の、名前が name の関数（オーバーロードを含む）。"""
        out = []
        for c in self.family(cls)[0]:
            out += c.funs.get(name, [])
            if c.companion is not None:
                out += c.companion.funs.get(name, [])
        return out

    def visible_extensions(self, kf, name, names):
        """型の名前が names のどれかの拡張関数で、kf から見えるもの。"""
        return [f for f in self.funs_by_name.get(name, ())
                if f.recv in names and coexist(f.file.mask, kf.mask) and
                (f.file.package == kf.package or f.file.package in kf.stars or f.owner is not None or
                 kf.imports.get(name) == f.file.package + "." + name)]

    def resolve_member_call(self, kf, v, name, args, lam):
        """v.name(...) の呼び先。"""
        if v.s == "c":
            out = []
            for c in v.classes:
                out += self.all_member_funs(c, name)
                out += [n for n in c.nested.get(name, ()) if self.ctor_fits(n, args, lam)]
            out = [x for x in out if not isinstance(x, ks.Fun) or self.fits(kf, [x], args, lam)]
            return out, bool(out) or not v.classes
        if v.ty is None:
            return [], False
        classes = self.type_classes(v.ty)
        out, names = [], {v.ty.name.rsplit(".", 1)[-1]}
        for c in classes:
            names |= {x.name for x in self.family(c)[0]}
            out += self.fits(kf, self.all_member_funs(c, name), args, lam)
        if not out:
            out = self.fits(kf, self.visible_extensions(kf, name, names), args, lam)
        return out, bool(out) or (not classes and v.ty.name not in self.aliases)

    def resolve_call(self, call):
        """プロジェクトの中の呼び出しの呼び先。"""
        key = id(call)
        if key not in self._calls_memo:
            kf, i = call.file, call.idx
            args = kf.args(*call.args) if call.args else []
            p = kf.prev(i)
            if call.how == "call" and kf.tok(p) in (".", "?."):
                q = kf.prev(p)
                if kf.tok(q) == "super":
                    r = [], False
                else:
                    v = self.ev(kf, self.chain_start(kf, p), p)
                    r = self.resolve_member_call(kf, v, call.name, args, call.lam)
            elif call.how == "call":
                r = self.resolve_name_call(kf, i, call.name, args, call.lam)
            elif call.how in ("this", "entry"):
                r = [call.cls], True
            else:
                found, certain = self.resolve_class(kf, call.scope, call.name)
                r = found, certain
            self._calls_memo[key] = r
        return self._calls_memo[key]

    def calls_to(self, name, target, only=None):
        """target（名前は name）を呼んでいるかもしれない呼び出し [(Call, 引数, 呼び先, 決まったか)]。
        only は、呼び出しを探すファイル（private のとき）。

        宣言ごとに同じ名前のすべての呼び出しをたどると遅いので、呼び先ごとに分けて覚える。呼び先を決められない
        呼び出しは、NonNull と言えない値を渡すものだけが判定に関わる。渡し方が同じものは 1 つにまとめる。"""
        if name not in self._by_target:
            by, loose, shapes = defaultdict(list), defaultdict(list), {}
            for call in self.calls.get(name, ()):
                found, certain = self.resolve_call(call)
                kf = call.file
                args = kf.args(*call.args) if call.args else []
                row = (call, args, found, certain)
                if certain:
                    for x in found:
                        by[id(x)].append(row)
                    continue
                states = None if args is None else tuple((n, self.ev(kf, lo, hi).s) for n, lo, hi in args)
                if states is None or any(st != "n" for _n, st in states):
                    loose[id(kf)].append(row)
                    shapes.setdefault((states, call.lam is None, call.how, kf.mask), row)
            self._by_target[name] = by, loose, list(shapes.values())
        by, loose, shapes = self._by_target[name]
        rows = by.get(id(target), [])
        if only is not None:
            return [r for r in rows if r[0].file is only] + loose.get(id(only), [])
        return rows + shapes

    # -- 式 --------------------------------------------------------------------
    def ev(self, kf, lo, hi):
        """式（トークンの範囲）の値。"""
        key = (id(kf), lo, hi)
        if key in self._memo:
            return self._memo[key]
        if key in self._active or len(self._active) > MAX_DEPTH:
            return UNKNOWN
        self._active.add(key)
        try:
            v = Expr(self, kf, hi).whole(lo)
        finally:
            self._active.discard(key)
        self._memo[key] = v
        return v

    def assign_value(self, a):
        v = self.ev(a.file, *a.value)
        if a.op == "=":
            return v
        return nn() if a.op == "+=" and v.s == "n" and v.ty is not None and v.ty.name in NUMBERS | {"String"} else UNKNOWN

    def result_of(self, targets):
        """呼び先（関数・クラス）の戻り値を合わせる。"""
        vals = []
        for t in targets:
            if isinstance(t, ks.ClassInfo):
                vals.append(Val("n", Ty(t.name, False, (), t.file, t.scope)))
            else:
                vals.append(self.fun_val(t))
        return combine(vals)


class Expr:
    """トークンの範囲を、Kotlin の演算子の優先順位でたどって値を求める。"""

    def __init__(self, project, kf, hi):
        self.p, self.kf, self.hi = project, kf, hi

    def whole(self, lo):
        v, j = self.binary(lo, 0)
        return v if self.nl(j) >= self.hi else UNKNOWN

    def nl(self, j):
        while j < self.hi and self.kf.T[j] == "\n":
            j += 1
        return j

    def tok(self, j):
        return self.kf.T[j] if 0 <= j < self.hi else ""

    LEVELS = {"||": 1, "&&": 2, "==": 3, "!=": 3, "===": 3, "!==": 3, "<": 4, ">": 4, "<=": 4, ">=": 4,
              "in": 5, "is": 5, "?:": 6, "..": 8, "..<": 8, "+": 9, "-": 9, "*": 10, "/": 10, "%": 10, "as": 11}

    def operator(self, j):
        """(演算子, 優先順位, 次の添字)。演算子でなければ None。"""
        k = self.nl(j)
        t = self.tok(k)
        if k != j and t not in ks.CONTINUE_NEXT and self.tok(self.kf.prev(j)) not in ks.CONTINUE_PREV:
            return None
        if t == "!" and self.tok(k + 1) in ("in", "is"):
            return self.tok(k + 1), 5, k + 2
        if t in self.LEVELS:
            return t, self.LEVELS[t], k + 1
        if ident(t) and t not in ks.KEYWORDS and k == j and self.tok(k + 1) not in ("", ")", ",", ".", "?."):
            return t, 7, k + 1
        return None

    def binary(self, j, minp):
        left, j = self.prefix(self.nl(j))
        while j < self.hi:
            op = self.operator(j)
            if op is None or op[1] < minp:
                break
            t, prec, j = op
            j = self.nl(j)
            if t == "is":
                ty, j = self.kf.parse_type(j, self.kf.scope_at[min(j, len(self.kf.T) - 1)])
                left = nn("Boolean")
                continue
            if t == "as":
                safe = self.tok(j) == "?"
                j = self.nl(j + 1) if safe else j
                ty, k = self.kf.parse_type(j, self.kf.scope_at[min(j, len(self.kf.T) - 1)])
                if ty is None:
                    return UNKNOWN, j
                j = k
                left = Val("q", ty) if safe else self.p.type_val(ty)
                continue
            right, j = self.binary(j, prec + 1)
            if prec <= 5:
                left = nn("Boolean")
            elif t == "?:":
                ty = left.ty if is_nothing(right) or left.ty and right.ty and left.ty.name == right.ty.name else None
                if left.s == "n":
                    left = Val("n", ty, right.taints)
                else:
                    left = Val(right.s if right.s != "c" else "u", ty or right.ty, right.taints)
            elif prec == 7:
                kind = INFIX_TYPES.get(t)
                if kind is None or t in self.p.funs_by_name:
                    left = UNKNOWN
                elif kind != "@":
                    left = nn(kind)
                elif left.s != "n" or left.ty is None or left.ty.name not in ("Int", "Long", "Boolean"):
                    left = UNKNOWN
            elif prec == 8:
                left = nn("ClosedRange") if self.basic(left) else UNKNOWN
            elif self.basic(left) or t == "+" and left.ty is not None and left.ty.name == "String":
                name = left.ty.name
                if name in NUMBERS and right.ty is not None and right.ty.name in ("Double", "Float", "Long"):
                    name = right.ty.name
                left = nn(name)
            elif t in "+-" and left.s == "n" and left.ty is not None and left.ty.name in LISTS | MAPS:
                left = nn("Map" if left.ty.name in MAPS else "Set" if "Set" in left.ty.name else "List")
            else:
                left = UNKNOWN
        return left, j

    def basic(self, v):
        """標準の演算が NonNull を返すと分かっている型か。"""
        return v.s == "n" and v.ty is not None and v.ty.name in NUMBERS | {"String", "Char"} and \
            not self.p.type_classes(v.ty)

    def prefix(self, j):
        t = self.tok(j)
        if t in ("!", "!!"):
            _v, j = self.prefix(self.nl(j + 1))
            return nn("Boolean"), j
        if t in ("-", "+", "++", "--"):
            v, j = self.prefix(self.nl(j + 1))
            return (Val("n", v.ty) if self.basic(v) else UNKNOWN), j
        if t == "@":
            return self.prefix(self.nl(self.kf._annotation(j, [])))
        if ident(t) and self.tok(j + 1) == "@" and self.kf.adjacent(j, j + 1) and \
                t not in ("return", "this", "super", "break", "continue"):
            return self.prefix(self.nl(j + 2))
        return self.postfix(j)

    # -- 分岐 ------------------------------------------------------------------
    def branch(self, j):
        """if などの分岐の値。(Val, 次の添字)。"""
        j = self.nl(j)
        if self.tok(j) == "{":
            e = self.kf.close(j, self.hi)
            return self.block(j + 1, e), e + 1
        return self.binary(j, 0)

    def block(self, lo, hi, lam=False):
        """ブロックの最後の式の値。"""
        kf, last, j = self.kf, None, lo
        if lam:
            if any(kf.T[k] == "return" and kf.tok(k + 1) == "@" for k in range(lo, hi)):
                return UNKNOWN
            k = lo
            while k < hi and kf.T[k] != "->":
                if kf.T[k] in ("{", "if", "when", "=", "«", ";", "return"):
                    k = hi
                    break
                k = kf.close(k, hi) + 1 if kf.T[k] in ks.OPEN else k + 1
            j = k + 1 if k < hi else lo
        while j < hi:
            if kf.T[j] in ("\n", ";"):
                j += 1
                continue
            e = max(kf.stmt_end(j, hi), j + 1)
            last = (j, e)
            j = e
        if last is None or kf.T[last[0]] in ("val", "var", "fun", "class", "for", "while", "do", "@"):
            return UNKNOWN
        return self.p.ev(kf, *last)

    def if_expr(self, j):
        kf = self.kf
        o = self.nl(j + 1)
        if self.tok(o) != "(":
            return UNKNOWN, self.hi
        a, k = self.branch(kf.close(o, self.hi) + 1)
        e = k
        while self.tok(e) in ("\n", ";"):
            e += 1
        if self.tok(e) != "else":
            return UNKNOWN, k
        b, k = self.branch(e + 1)
        return combine([a, b]), k

    def when_expr(self, j):
        kf = self.kf
        k = self.nl(j + 1)
        if self.tok(k) == "(":
            k = self.nl(kf.close(k, self.hi) + 1)
        if self.tok(k) != "{":
            return UNKNOWN, self.hi
        end = kf.close(k, self.hi)
        vals, i = [], k + 1
        while i < end:
            if kf.T[i] in ("\n", ";"):
                i += 1
                continue
            while i < end and kf.T[i] != "->":
                i = kf.close(i, end) + 1 if kf.T[i] in ks.OPEN else i + 1
            if i >= end:
                break
            i = kf.skip_nl(i + 1)
            if kf.tok(i) == "{":
                e = kf.close(i, end)
                vals.append(self.block(i + 1, e))
                i = e + 1
            else:
                e = max(kf.stmt_end(i, end), i + 1)
                vals.append(self.p.ev(kf, i, e))
                i = e
        return combine(vals), end + 1

    def try_expr(self, j):
        kf, vals = self.kf, []
        k = self.nl(j + 1)
        while True:
            if self.tok(k) != "{":
                return UNKNOWN, self.hi
            e = kf.close(k, self.hi)
            vals.append(self.block(k + 1, e))
            k = self.nl(e + 1)
            if self.tok(k) == "catch":
                k = self.nl(kf.close(self.nl(k + 1), self.hi) + 1)
                continue
            if self.tok(k) == "finally":
                return combine(vals), kf.close(self.nl(k + 1), self.hi) + 1
            return combine(vals), e + 1

    # -- 値と、その後ろに続く .x(...) など ------------------------------------------
    def postfix(self, j):
        kf, t = self.kf, self.tok(j)
        if t == "if":
            return self.if_expr(j)
        if t == "when":
            return self.when_expr(j)
        if t == "try":
            return self.try_expr(j)
        if t in ("return", "throw", "break", "continue"):
            return nn("Nothing"), max(kf.stmt_end(j, self.hi), j + 1)
        v, j = self.primary(j)
        while j < self.hi:
            t = self.tok(j)
            if t == "!!":
                v = Val("n", v.ty)
                j += 1
                continue
            if t == "[":
                v = self.index(v)
                j = kf.close(j, self.hi) + 1
                continue
            if t == "(":
                v = UNKNOWN
                j = kf.close(j, self.hi) + 1
                continue
            if t in ("++", "--"):
                j += 1
                continue
            if t == "::":
                return self.callable_ref(j)
            k = self.nl(j)
            op = self.tok(k)
            if op not in (".", "?."):
                break
            i = self.nl(k + 1)
            if not ident(self.tok(i)):
                return UNKNOWN, self.hi
            v, j = self.member(v, op, i)
        return v, j

    def callable_ref(self, j):
        """X::class、X::class.java、::name。"""
        if self.tok(j + 1) != "class":
            return Val("n"), j + 2
        j += 2
        if self.tok(j) == "." and self.tok(j + 1) in ("java", "javaObjectType"):
            j += 2
        if self.tok(j) in (".", "?."):
            return UNKNOWN, self.hi     # simpleName など
        return nn("Class"), j

    def index(self, v):
        if v.ty is None or v.s != "n":
            return UNKNOWN
        if v.ty.name == "String":
            return nn("Char")
        if v.ty.name in LISTS:
            return self.element(v.ty)
        return NULL if v.ty.name in MAPS else UNKNOWN

    def element(self, ty):
        return self.p.type_val(ty.args[-1]) if ty.args else UNKNOWN

    def call_at(self, i):
        """名前のトークン i の呼び出し。(引数, ラムダの { の添字, 次の添字)。呼び出しでなければ None。"""
        kf = self.kf
        j = kf.generic_call(i + 1) or i + 1
        if self.tok(j) == "(":
            e = kf.close(j, self.hi)
            args = kf.args(j + 1, e)
            if self.tok(e + 1) == "{":
                return args, e + 1, kf.close(e + 1, self.hi) + 1
            return args, None, e + 1
        if self.tok(j) == "{":
            return [], j, kf.close(j, self.hi) + 1
        return None

    def primary(self, j):
        kf, t = self.kf, self.tok(j)
        if t == "«":
            return nn("String"), kf.close(j, self.hi) + 1
        if t == "'":
            return nn("Char"), j + 1
        if t[:1].isdigit():
            low = t.lower()
            hexa = low.startswith("0x")
            name = "Long" if low.endswith("l") else "Float" if low.endswith("f") and not hexa else \
                "Double" if not hexa and ("." in t or "e" in low) else "Int"
            return nn(name), j + 1
        if t == "(":
            e = kf.close(j, self.hi)
            return self.p.ev(kf, j + 1, e), e + 1
        if t == "{":
            return nn("()"), kf.close(j, self.hi) + 1
        if t == "::":
            return self.callable_ref(j)
        if t in ("true", "false"):
            return nn("Boolean"), j + 1
        if t == "null":
            return NULL, j + 1
        if t == "object" and j in kf.object_at:
            c = kf.object_at[j]
            return Val("n", c.supers[0] if len(c.supers) == 1 else None), c.end
        if t == "fun" and j in kf.fun_at:
            return nn("()"), kf.fun_at[j].end
        if t == "this":
            if self.tok(j + 1) == "@" and kf.adjacent(j, j + 1):
                return Val("n"), j + 3
            s = kf.scope_at[j]
            while s is not None and s.kind != "class":
                if s.receiver:
                    return (Val("u") if s.kind == "fun" else Val("n")), j + 1
                s = s.parent
            c = s.cls if s is not None else None
            if c is None:
                return UNKNOWN, j + 1
            return Val("n", Ty(c.name, False, (), kf, s) if c.name else None), j + 1
        if not ident(t) or t in ks.KEYWORDS:
            return UNKNOWN, self.hi
        name = bare(t)
        call = self.call_at(j)
        if call:
            return self.name_call(j, name, *call)
        r = self.p.lookup(kf, j, name)
        if r is not None:
            v = combine([self.p.decl_val(d) for d in r[0]]) if r[0] else r[1]
            if v.s == "q" and len(r[0]) == 1 and self.p.not_null_here(kf, j, r[0][0]):
                v = Val("n", v.ty)
            return v, j + 1
        nxt = self.tok(self.nl(j + 1))
        classes, _ = self.p.resolve_class(kf, kf.scope_at[j], name)
        if classes:
            if nxt not in (".", "::") and all(c.kind == "object" or c.companion is not None for c in classes):
                return Val("n", Ty(name, False, (), kf, kf.scope_at[j])), j + 1
            return Val("c", None, (), classes), j + 1
        if nxt in (".", "::") and (name[:1].isupper() or name == "android"):
            return Val("c", None, (), (), name), j + 1
        return UNKNOWN, j + 1

    def name_call(self, i, name, args, lam, end):
        """修飾のない name(...)。"""
        p, kf = self.p, self.kf
        found, certain = p.resolve_name_call(kf, i, name, args, lam)
        if found:
            if any(isinstance(f, ks.ClassInfo) and self.has_invoke(f) for f in found):
                return UNKNOWN, end
            return (p.result_of(found) if certain else UNKNOWN), end
        if p.lookup(kf, i, name) is not None:
            return UNKNOWN, end         # 関数型の変数の呼び出し
        if any(f.recv is None for f in p.funs_by_name.get(name, ())) and name not in kf.imports:
            return UNKNOWN, end         # 引数の数が合わない・継承先のメンバーなど
        if name == "getString" and self.res_arg(args):
            return nn("String"), end
        if name in ("with", "run") and lam is not None:
            return self.block(lam + 1, kf.close(lam, self.hi), True), end
        if name in STD_FUNS:
            if name in ("maxOf", "minOf"):
                v = combine([p.ev(kf, lo, hi) for _n, lo, hi in args or ()])
                return (nn(v.ty.name) if self.basic(v) else UNKNOWN), end
            if name in ("requireNotNull", "checkNotNull"):
                v = p.ev(kf, *args[0][1:]) if args else UNKNOWN
                return Val("n", v.ty), end
            return nn(STD_FUNS[name]), end
        if name[:1].isupper() and any(ch.islower() for ch in name):
            # ライブラリのクラスのコンストラクタ（同じ書き方の関数も、慣例でその名前の型を返す）
            return Val("n", Ty(name, False, (), kf, kf.scope_at[i])), end
        return UNKNOWN, end

    @staticmethod
    def has_invoke(c):
        return c.companion is not None and "invoke" in c.companion.funs

    def res_arg(self, args):
        """最初の引数が R.string.x か（Context.getString は @NonNull。Bundle.getString などと区別する）。"""
        if not args:
            return False
        lo = self.kf.skip_nl(args[0][1])
        return [self.kf.tok(lo + k) for k in range(4)] == ["R", ".", "string", "."]

    def member(self, v, op, i):
        """v.name / v.name(...)。i は名前のトークン。(Val, 次の添字)。"""
        name = bare(self.tok(i))
        call = self.call_at(i)
        end = call[2] if call else i + 1
        r = self.class_member(v, name, call, i) if v.s == "c" else self.value_member(v, name, call)
        if op == "?." and v.s != "n" and v.s != "c" and r.s == "n":
            r = Val("q", r.ty)
        return r, end

    def class_member(self, v, name, call, i):
        p, kf = self.p, self.kf
        if v.classes:
            if call:
                found, _ = p.resolve_member_call(kf, v, name, call[0], call[1])
                if not found:
                    return UNKNOWN
                if any(isinstance(f, ks.ClassInfo) and self.has_invoke(f) for f in found):
                    return UNKNOWN
                return p.result_of(found)
            vals = []
            for c in v.classes:
                if name in c.entries:
                    vals.append(Val("n", Ty(c.name, False, (), c.file, c.scope)))
                    continue
                props = p.members(c, name, "props")[0] or \
                    (p.members(c.companion, name, "props")[0] if c.companion is not None else [])
                if props:
                    vals.append(combine([p.decl_val(d) for d in props]))
                elif name in c.nested:
                    nested = c.nested[name]
                    if all(n.kind == "object" for n in nested) and self.tok(self.nl(i + 1)) not in (".", "::"):
                        vals += [Val("n", Ty(n.name, False, (), n.file, n.scope)) for n in nested]
                    else:
                        return Val("c", None, (), nested)
                else:
                    return UNKNOWN
            return combine(vals)
        lib = v.lib or ""
        if re.match(r"(android\.)?R\.\w+\Z", lib):
            return nn("Int")
        if lib in NUMBERS and name in ("MAX_VALUE", "MIN_VALUE", "NaN"):
            return nn(lib)
        if call:
            if lib == "String" and name == "format":
                return nn("String")
            if name[:1].isupper() and any(ch.islower() for ch in name):
                return Val("n", Ty(name, False, (), kf, kf.scope_at[i]))    # AlertDialog.Builder(...)
            return UNKNOWN
        if name[:1].isupper() and any(ch.islower() for ch in name) or lib.split(".")[-1] == "R" or lib == "android":
            return Val("c", None, (), (), lib + "." + name)
        return UNKNOWN

    def value_member(self, v, name, call):
        p, kf = self.p, self.kf
        # スコープ関数
        if call and call[1] is not None and name in ("apply", "also", "let", "run") and name not in p.funs_by_name:
            if name in ("apply", "also"):
                return Val(v.s, v.ty, v.taints)
            return self.block(call[1] + 1, kf.close(call[1], self.hi), True)
        classes = p.type_classes(v.ty)
        if call:
            found, _ = p.resolve_member_call(kf, v, name, call[0], call[1])
            if found:
                return p.result_of(found)
            if classes and name == "copy" and all("data" in c.mods for c in classes):
                return Val("n", v.ty)
            if name == "getString" and self.res_arg(call[0]):
                return nn("String")
        else:
            props = [d for c in classes for d in p.members(c, name, "props")[0]]
            if props:
                return combine([p.decl_val(d) for d in props])
            if classes and all(c.kind == "enum" for c in classes) and name in ("name", "ordinal"):
                return nn("String" if name == "name" else "Int")
        if name in UNIVERSAL and call and name not in p.funs_by_name:
            kind = UNIVERSAL[name]
            if kind == "@":
                return Val("n", Ty(v.ty.name, False, v.ty.args, v.ty.file, v.ty.scope) if v.ty is not None else None)
            return nn(kind)
        if v.ty is None or classes or name in NULL_MEMBERS:
            return UNKNOWN
        table = STRING_MEMBERS if v.ty.name in ("String", "CharSequence") else LIST_MEMBERS if v.ty.name in LISTS else \
            MAP_MEMBERS if v.ty.name in MAPS else NUM_MEMBERS if v.ty.name in NUMBERS else {}
        kind = table.get(name)
        if kind is None:
            return UNKNOWN
        if kind == "*":
            return self.element(v.ty)
        if kind == "@":
            return nn(v.ty.name)
        same = kind == "List" and name in ("toList", "filter", "sorted", "sortedBy", "sortedByDescending", "distinct",
                                           "reversed", "take", "drop", "takeLast", "dropLast", "sortedDescending",
                                           "filterNot", "sortedWith", "distinctBy", "shuffled", "subList")
        return Val("n", Ty(kind, False, v.ty.args if same and v.ty.name in LISTS else (), v.ty.file, v.ty.scope)
                   if same else Ty(kind))


# ---------------------------------------------------------------------------
# Java（呼び出し元としてだけ調べる）
# ---------------------------------------------------------------------------
JAVA_NOT_TYPE = {"return", "new", "else", "throw", "case", "assert", "do", "in"}


def java_args(toks, match, lo, hi):
    out, start, k = [], lo, lo
    while k < hi:
        t = toks[k][0]
        if t in ks.OPEN:
            k = match.get(k, hi) + 1
            continue
        if t == ",":
            out.append((start, k))
            start = k + 1
        k += 1
    if any(toks[k][0] != "\n" for k in range(start, hi)):
        out.append((start, hi))
    return out


def java_nonnull(toks, match, lo, hi):
    """Java の引数の式が、明らかに null でないか（リテラル・new・this・文字列の連結・X.class）。"""
    ts = [toks[k][0] for k in range(lo, hi) if toks[k][0] != "\n"]
    if not ts:
        return False
    if ts[0] == "-":
        ts = ts[1:]
    if len(ts) == 1:
        return ts[0] in ("true", "false", "this", "'") or ts[0][:1].isdigit()
    if ts[0] == "«":
        depth = 0
        for t in ts:
            depth += (t in ks.OPEN) - (t in ks.CLOSE)
            if depth == 0 and t in (".", "?"):
                return False
        return True
    if ts[0] == "new":
        k = next((k for k in range(lo, hi) if toks[k][0] in ("(", "[", "{")), None)
        while k is not None and match.get(k, hi) + 1 < hi:
            k = match[k] + 1
            while k < hi and toks[k][0] == "\n":
                k += 1
            if k < hi and toks[k][0] not in ("{", "["):
                return False
        return k is not None
    return ts[-2:] == [".", "class"]


def add_java(project, raw, mask):
    toks = ks.tokenize(raw, False)
    match, _bad = ks.match_brackets(toks)
    n = len(toks)

    def at(i):
        return toks[i][0] if 0 <= i < n else ""

    for i in range(n):
        t = at(i)
        if not ident(t):
            continue
        if t in ("extends", "implements"):
            k = i + 1
            while k < n and at(k) not in ("{", ";"):
                if ident(at(k)):
                    project.java_supers[at(k)].append(mask)
                k += 1
        elif t in ("class", "interface", "enum") and ident(at(i + 1)):
            project.java_classes[at(i + 1)].append(mask)
        elif at(i + 1) == "(" and t not in JAVA_NOT_TYPE | {"if", "for", "while", "switch", "catch", "super", "this"}:
            p = i - 1
            while at(p) == "\n":
                p -= 1
            pt = at(p)
            if ident(pt) and pt not in JAVA_NOT_TYPE or pt in (">", "]"):
                continue        # メソッドの宣言
            q = p
            while at(q) == "." and ident(at(q - 1)):
                q -= 2
            hi = match.get(i + 1, n)
            args = [java_nonnull(toks, match, lo, e) for lo, e in java_args(toks, match, i + 2, hi)]
            project.java_calls[t].append((mask, args, "new" if at(q) == "new" else "call"))
        elif at(i - 1) == "::":
            project.java_calls[t].append((mask, None, "call"))


def add_layout(project, raw, mask):
    text = XML_COMMENT_RE.sub(" ", raw)
    for m in BINDING_RE.finditer(text):
        body = m.group(2)
        names = set(re.findall(r"([A-Za-z_]\w*)\s*\(", body)) | set(re.findall(r"::\s*(\w+)", body))
        if m.group(1):
            names |= set(re.findall(r"[A-Za-z_]\w*", body))
        for name in names:
            project.xml_calls[name].append(mask)
    for name in set(ONE_WAY_RE.findall(text)):
        project.xml_calls[name].append(mask)
        project.xml_calls["set" + name[:1].upper() + name[1:]].append(mask)
    for name in ON_CLICK_RE.findall(text):
        project.xml_calls[name].append(mask)


# ---------------------------------------------------------------------------
# 判定
# ---------------------------------------------------------------------------
class Finding:
    __slots__ = ("kind", "name", "idx", "ty", "file", "scope", "mods", "status", "reasons")

    def __init__(self, kind, name, idx, ty, file, scope, mods):
        self.kind, self.name, self.idx, self.ty = kind, name, idx, ty
        self.file, self.scope, self.mods = file, scope, mods
        self.status, self.reasons = None, []


class Judge:
    def __init__(self, project):
        self.p = project
        self.skipped = Counter()

    def skip(self, why):
        self.skipped[why] += 1
        return None

    def candidate_type(self, ty):
        if ty is None or not ty.nullable or ty.name in ("Nothing", "Unit"):
            return False
        s = ty.scope
        while s is not None:
            if ty.name in s.tparams:
                return False
            s = s.parent
        return True

    # -- 値の集まり --------------------------------------------------------------
    def check(self, vals):
        """すべての値が NonNull なら taints、そうでなければ理由の文字列。"""
        states = {v.s for v in vals}
        if "q" in states:
            return "null が入りうる"
        if states - {"n"}:
            return "値の型を追えない"
        return merge_taints(vals)

    def private(self, mods):
        return "private" in mods

    def assigned(self, d):
        """宣言 d への代入の値。"""
        p = self.p
        out = [p.assign_value(a) for a in d.assigns]
        if d.kind != "local" and d.is_var:
            for a in p.loose_assigns.get(d.name, ()):
                if self.private(d.mods) and a.file is not d.file:
                    continue
                if not coexist(a.file.mask, d.file.mask):
                    continue
                v = p.assign_value(a)
                if v.s != "n":
                    out.append(v)
        return out

    def java_setters(self, d):
        """Java・データバインディングからの代入のうち、NonNull と言えないものがあるか。"""
        if d.kind == "local" or not d.is_var or self.private(d.mods):
            return False
        names = {"set" + d.name[:1].upper() + d.name[1:]}
        if re.match(r"is[A-Z]", d.name):
            names.add("set" + d.name[2:])
        mask = d.file.mask
        for n in names:
            for m, args, _how in self.p.java_calls.get(n, ()):
                if coexist(m, mask) and (args is None or len(args) == 1 and not args[0]):
                    return True
        return any(coexist(m, mask) for m in self.p.xml_calls.get(d.name, ()))

    def arguments(self, params, d, calls, target, java, java_how):
        """引数 d に渡している値。(値の一覧, 確かな呼び出しの数)。追えない呼び出しがあれば理由の文字列。"""
        p, vals, sure = self.p, [], 0
        test = d.file.is_test
        for call, args, found, certain in calls:
            if not coexist(call.file.mask, d.file.mask):
                continue
            got = map_args(args, call.lam, params)
            if got is None:
                continue
            # 同じバリアントに入らない同名のもの（free と paid のクラスなど）は、あいまいさに数えない
            hit = target in found and certain and all(
                x is target or not coexist(x.file.mask, target.file.mask) for x in found)
            if got == "unknown":
                return "値の型を追えない"
            a = got[d.index]
            if a is None:           # 省略 = 既定値（判定済み）
                sure += hit and (test or not call.file.is_test)
                continue
            v = nn("()") if a == "lambda" else p.ev(call.file, *a)
            if v.s != "n":
                return self.check([v])
            if hit:
                vals.append(v)
                sure += test or not call.file.is_test
        for m, args, how in java:
            if how != java_how or not coexist(m, d.file.mask):
                continue
            if args is None:
                return "値の型を追えない"
            if len(args) != len(params):
                continue
            if not args[d.index]:
                return "Java からの呼び出しの値を追えない"
            if how == "new":
                sure += 1
        return vals, sure

    # -- 宣言ごと ----------------------------------------------------------------
    def variable(self, d):
        """変数・プロパティ。"""
        if not self.candidate_type(d.ty):
            return None
        if d.delegate:
            return self.skip("委譲（by）")
        if d.setter:
            return self.skip("独自の set")
        if "override" in d.mods:
            return self.skip("override")
        if d.mods & {"abstract", "expect", "actual", "external"} or d.owner is not None and d.owner.kind == "interface":
            return self.skip("abstract / interface / expect / actual / external")
        f = Finding(d.kind, d.name, d.idx, d.ty, d.file, d.scope, d.mods)
        p, notes = self.p, []
        if d.getter is not None:
            vals = self.returned(d.getter)
        else:
            vals = [p.ev(d.file, *d.init)] if d.init else []
            assigned = self.assigned(d)
            vals += assigned
            if d.assigns:
                notes.append("代入 %d か所もすべて NonNull" % len(d.assigns) if d.init else
                             "代入 %d か所がすべて NonNull" % len(d.assigns))
        if not vals:
            return self.skip("値が見つからない")
        r = self.check(vals)
        if isinstance(r, str):
            return self.skip(r)
        if self.java_setters(d):
            return self.skip("Java・レイアウトからの代入の値を追えない")
        self.finish(f, notes, r, d.anns, d.owner, "prop" if d.kind != "local" else None, None, d.is_var)
        return f

    def ctor_param(self, d):
        if not self.candidate_type(d.ty):
            return None
        c = d.owner
        if "override" in d.mods:
            return self.skip("override")
        if "vararg" in d.mods or c.kind == "annotation" or c.mods & {"annotation", "expect", "actual"}:
            return self.skip("vararg / annotation / expect / actual")
        if d.ty.name == "AttributeSet":
            return self.skip("レイアウトから作られる View の引数")
        vals = [self.p.ev(d.file, *d.init)] if d.init else []
        r = self.check(vals) if vals else ()
        if isinstance(r, str):
            return self.skip(r)
        p = self.p
        got = self.arguments(c.ctor, d, p.calls_to(c.name, c), c, p.java_calls.get(c.name, ()), "new")
        if isinstance(got, str):
            return self.skip(got)
        copies = self.copies(c, d) if "data" in c.mods and d.prop else []
        vals += got[0] + copies + (self.assigned(d) if d.prop else [])
        r = self.check(vals)
        if isinstance(r, str):
            return self.skip(r)
        if any(coexist(m, d.file.mask) for m in p.java_supers.get(c.name, ())) or d.prop and self.java_setters(d):
            return self.skip("Java・レイアウトからの代入の値を追えない")
        if not got[1]:
            return self.skip("呼び出しが見つからない")
        f = Finding("ctor", d.name, d.idx, d.ty, d.file, d.scope, d.mods)
        self.finish(f, ["%s の生成 %d か所の値がすべて NonNull" % (c.name, got[1])], r, d.anns + c.anns, c,
                    "prop" if d.prop else "class", None, d.is_var)
        return f

    def copies(self, c, d):
        """data class の copy(...) で渡している値。"""
        p, out = self.p, []
        for call in p.calls.get("copy", ()):
            kf = call.file
            dot = kf.prev(call.idx)
            if kf.tok(dot) not in (".", "?.") or not coexist(kf.mask, d.file.mask):
                if kf.tok(dot) in (".", "?."):
                    continue
            else:
                v = p.ev(kf, p.chain_start(kf, dot), dot)
                if v.ty is not None and c not in p.type_classes(v.ty):
                    continue
            args = kf.args(*call.args) if call.args else []
            if args is None:
                return [UNKNOWN]
            for i, (name, lo, hi) in enumerate(args):
                if name == d.name or name is None and i == d.index:
                    out.append(p.ev(kf, lo, hi))
        return out

    def fun_common(self, fn):
        """関数の引数・戻り値を対象にしない理由。"""
        if "override" in fn.mods:
            return "override"
        if fn.mods & {"abstract", "expect", "actual", "external"} or fn.body is None or \
                fn.owner is not None and fn.owner.kind == "interface":
            return "abstract / interface / expect / actual / external"
        return None

    def param(self, d):
        if not self.candidate_type(d.ty):
            return None
        fn, p = d.fun, self.p
        why = self.fun_common(fn)
        if why:
            return self.skip(why)
        if fn.mods & {"operator", "infix"} or "vararg" in d.mods:
            return self.skip("operator / infix / vararg")
        vals = [p.ev(d.file, *d.init)] if d.init else []
        r = self.check(vals)
        if isinstance(r, str):
            return self.skip(r)
        private = self.private(fn.mods) or fn.local
        calls = [r for r in p.calls_to(fn.name, fn, fn.file if private else None) if r[0].how == "call"]
        names = [fn.name] if not private else []
        java = [j for n in names for j in p.java_calls.get(n, ())]
        got = self.arguments(fn.params, d, calls, fn, java, "call")
        if isinstance(got, str):
            return self.skip(got)
        if not private and any(coexist(m, d.file.mask) for m in p.xml_calls.get(fn.name, ())):
            return self.skip("Java・レイアウトからの代入の値を追えない")
        if not got[1]:
            return self.skip("呼び出しが見つからない")
        f = Finding("param", d.name, d.idx, d.ty, d.file, d.scope, fn.mods)
        self.finish(f, ["%s の呼び出し %d か所の値がすべて NonNull" % (fn.name, got[1])],
                    merge_taints(vals + got[0]), d.anns + fn.anns, fn.owner, "fun", fn.name)
        return f

    def returned(self, fn):
        if fn.body is None:
            return []
        if fn.expr:
            return [self.p.ev(fn.file, *fn.body)]
        return [self.p.ev(fn.file, *r) if r else NULL for r in fn.returns]

    def function(self, fn):
        if not self.candidate_type(fn.ret):
            return None
        why = self.fun_common(fn)
        if why:
            return self.skip(why)
        vals = self.returned(fn)
        if not vals or all(is_nothing(v) for v in vals):
            return self.skip("値が見つからない")
        r = self.check(vals)
        if isinstance(r, str):
            return self.skip(r)
        f = Finding("return", fn.name, fn.idx, fn.ret, fn.file, fn.scope, fn.mods)
        notes = [] if fn.expr else ["return %d か所の値がすべて NonNull" % len(vals)]
        self.finish(f, notes, r, fn.anns, fn.owner, "return", fn.name)
        return f

    # -- 要確認の理由 -------------------------------------------------------------
    def finish(self, f, notes, taints, anns, owner, use, fun_name=None, is_var=False):
        p, flags = self.p, list(taints)
        anns = [a for a in OrderedDict.fromkeys(anns) if a not in HARMLESS_ANNOTATIONS and not a.endswith("Res")]
        cls = owner if owner is not None and owner.name and "companion" not in owner.mods else None
        if use in ("prop", "class") and cls is not None:
            reasons = p.reflection.class_reasons(cls.name)
            store = self.storage(cls)
            if store:
                flags.append(store)
                anns = [a for a in anns if a not in ("Entity", "RealmClass")]
            for r in reasons:
                if r.startswith("JSON"):
                    r += "。Gson などでは、JSON の項目がない・null のとき、NonNull の型でも null（数値・真偽値は 0・false）になる"
                flags.append(r)
            if f.kind != "ctor":
                more = p.reflection.annotation_reasons(cls.name)
                flags += [] if store else more
        if anns:
            flags.append("アノテーション: " + ", ".join("@" + a for a in anns))
        private = self.private(f.mods)
        if "open" in f.mods:
            n = p.overrides.get(fun_name or f.name, 0)
            flags.append("open（サブクラスの上書きも合わせて直す%s）" % ("。同じ名前の override が %d か所" % n if n else ""))
        ref = fun_name if use in ("fun", "return") else f.name if use == "prop" else None
        if use in ("fun", "prop") and ref:
            if any(not private or kf is f.file for kf in p.refs.get(ref, ())):
                flags.append("関数・プロパティの参照（::%s）がある" % ref)
            if use == "fun" or is_var:      # val をリフレクションで書き換えることは、まずない
                flags += p.reflection.name_reasons(ref, "fun" if use == "fun" else "prop")
        if use == "fun" and cls is not None:
            flags += p.reflection.class_reasons(cls.name, True)
        if f.kind == "ctor" and p.refs.get(owner.name):
            flags.append("コンストラクタの参照（::%s）がある" % owner.name)
        if use is not None and f.kind not in ("param",):
            getter = fun_name or "get" + f.name[:1].upper() + f.name[1:]
            if f.ty.name in PRIMITIVES and not private and use != "class" and \
                    any(coexist(m, f.file.mask) for m, _a, _h in p.java_calls.get(getter, ())):
                flags.append("Java から %s() を使っている（Java から見た型が、ラッパークラスからプリミティブ型に変わる）" % getter)
        feed = [d for d in p.feeds.get(fun_name if use == "return" else f.name, ()) if use != "return" or fun_name]
        if feed:
            d = feed[0]
            flags.append("型を省いた var %s（%s:%d）の初期値に使い、あとで null などを代入している（変数の型を書き足す必要がある）"
                         % (d.name, d.file.rel, d.file.line_col(d.file.P[d.idx])[0]))
        f.status = "review" if flags else "nonnull"
        f.reasons = notes + list(OrderedDict.fromkeys(flags))

    def storage(self, cls):
        """列の NOT NULL などが変わるデータベースのモデルか。"""
        supers = {t.name.rsplit(".", 1)[-1] for t in cls.supers}
        if supers & {"RealmObject", "RealmModel"} or "RealmClass" in cls.anns:
            return "Realm のモデル（必須の項目になり、スキーマの移行が必要）"
        if "Entity" in cls.anns:
            return "Room の @Entity（列が NOT NULL になり、マイグレーションが必要）"
        return None

    def file(self, kf):
        out = []
        for d in kf.decls:
            if not d.extension or d.getter is not None:
                out.append(self.variable(d))
        for c in kf.classes + list(kf.object_at.values()):
            out += [self.ctor_param(d) for d in c.ctor]
        for fn in kf.funs:
            out += [self.param(d) for d in fn.params]
            out.append(self.function(fn))
        return sorted((f for f in out if f is not None), key=lambda f: (f.idx, KINDS.index(f.kind)))


def container_of(f):
    """宣言のある場所（Class.function）。引数・コンストラクタの引数は、その関数・クラスを含める。"""
    names, s = [], f.scope
    if f.kind == "return":
        s = s.parent
    while s is not None:
        if s.kind == "class" and s.cls.name:
            names.append(s.cls.name)
        elif s.kind == "fun" and s.fun is not None and s.fun.name:
            names.append(s.fun.name)
        s = s.parent
    return ".".join(reversed(names))


def make_snippet(raw_line, mark):
    """(コード片, 印を付ける範囲 [開始, 長さ] or None)。mark は行の中の範囲。"""
    line = raw_line.rstrip().replace("\t", " ")
    lead = len(line) - len(line.lstrip())
    line = line[lead:]
    a, n = (mark[0] - lead, mark[1]) if mark else (0, 0)
    if len(line) > SNIPPET_MAX:
        start = max(0, min(a - 40, len(line) - SNIPPET_MAX))
        prefix = "…" if start > 0 else ""
        cut = line[start:start + SNIPPET_MAX]
        line, a = prefix + cut + ("…" if start + SNIPPET_MAX < len(line) else ""), a - start + len(prefix)
    return line, ([a, n] if mark and 0 <= a and a + n <= len(line) else None)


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

    reflection = ar.ReflectionIndex(ignore_reflection)
    reflection.add_files(root, excludes)
    project = Project(reflection)
    kinfo = []   # Kotlin のファイルごとの (相対パス, locs, 生のテキスト, KtFile)
    counts = Counter()
    unbalanced = []
    for n, (path, rel, kind, locs) in enumerate(files, 1):
        counts[kind] += 1
        raw = read_text(path)
        m = 0
        for loc in locs:
            m |= ctx_mask[ctx_of(loc)]
        test = all(loc.is_test for loc in locs)
        if kind != "layout":
            reflection.add_source(rel, raw, java=kind == "java", test=test)
        if kind == "kotlin":
            kf = ks.KtFile(rel, raw, m)
            kf.is_test = test
            if kf.unbalanced:
                unbalanced.append(rel)
            project.add_kotlin(kf)
            kinfo.append((rel, locs, raw, kf))
        elif kind == "java":
            add_java(project, raw, m)
        else:
            add_layout(project, raw, m)
        if verbose and n % 500 == 0:
            print("  %d / %d ファイル..." % (n, len(files)), file=sys.stderr)
    reflection.finish()
    warnings += reflection.warnings
    if unbalanced:
        warnings.append("括弧の対応が合わないファイルがあり、結果が正しくないことがあります: %s%s"
                        % (", ".join(unbalanced[:5]), " ほか %d 件" % (len(unbalanced) - 5) if len(unbalanced) > 5 else ""))
    project.finish()

    sel = None
    if variant:
        sel = [v[0] for v in variants].index(variant)
    modules = sorted({module_name(av_modules, locs[0].module, root) for _, locs, _, _ in kinfo})
    module_index = {m: i for i, m in enumerate(modules)}
    judge = Judge(project)
    file_rows, findings = [], []
    suppressed = scanned = 0
    outside_places = set()
    for rel, locs, raw, kf in kinfo:
        m = kf.mask
        if not include_tests and any(loc.is_test for loc in locs):
            continue
        if sel is not None and not (m >> sel & 1):
            continue
        scanned += 1
        row_i = len(file_rows)
        mod = module_name(av_modules, locs[0].module, root)
        file_rows.append({"p": rel, "m": module_index[mod], "s": locs[0].label,
                          # --variant のときは、そのバリアントに入るファイルだけが残る（すべて = null）
                          "v": None if sel is not None else mask_list(m, all_mask, nv),
                          "vl": "" if sel is not None else mask_label(m, all_mask, variants)})
        if not m:
            outside_places.add("%s/%s" % (mod, locs[0].label))
        ignores = parse_ignores(raw)
        raw_lines = raw.split("\n")
        for f in judge.file(kf):
            line, _col = kf.line_col(kf.P[f.idx])
            if line in ignores:
                suppressed += 1
                continue
            a, q = kf.P[f.ty.lo], kf.P[f.ty.hi - 1]     # 型の始まりと、最後の ?
            tline, tcol = kf.line_col(a)
            qline, qcol = kf.line_col(q)
            code, mark = make_snippet(raw_lines[line - 1], [tcol, q - a + 1] if tline == qline == line else None)
            findings.append({
                "f": row_i, "line": line, "name": f.name, "kind": f.kind, "status": f.status, "reasons": f.reasons,
                "vis": "" if f.kind == "local" else next((v for v in VISIBILITIES if v in f.mods), "public"),
                "container": container_of(f), "code": code, "mark": mark,
                "type": re.sub(r"\s+", " ", raw[a:q + 1]), "nullableAt": [qline, qcol + 1],
            })
    if sel is not None:
        variants, nv, all_mask = [variants[sel]], 1, 1
    if outside_places:
        warnings.append("どのバリアントにも入らない場所のファイルは「%s」として分けました: %s"
                        % (OUTSIDE_LABEL, ", ".join(sorted(outside_places))))
    outside_files = {i for i, f in enumerate(file_rows) if f["v"] == []}
    counted = [f for f in findings if f["f"] not in outside_files]
    by_status = Counter(f["status"] for f in counted)
    by_kind = Counter(f["kind"] for f in counted)
    data = {
        "meta": {
            "tool": TOOL_NAME,
            "title": os.path.basename(os.path.abspath(root).rstrip(os.sep)) or root,
            "generated": datetime.datetime.now().strftime("%Y-%m-%d %H:%M"),
            "scannedFiles": scanned,
            "kotlinFiles": counts["kotlin"], "javaFiles": counts["java"], "layoutFiles": counts["layout"],
            "outsideFiles": len(outside_files),
            "outsideFindings": len(findings) - len(counted),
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
            "skipped": dict(judge.skipped),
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
    if base.get("ignoreReflection") != data["meta"].get("ignoreReflection"):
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
            ("type", f["type"]),
            ("nullableAt", f["nullableAt"]),
        ])


CSV_COLUMNS = ["status", "kind", "name", "visibility", "module", "sourceSet", "file", "line",
               "container", "code", "reasons", "variants", "type"]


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
            row.pop("nullableAt")   # JSON だけに出す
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
        print("nonnull:ignore で除外: %d 件" % meta["suppressed"], file=out)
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
        description="Kotlin の Nullable な型のうち、NonNull に変えられるものを検出し、HTML / CSV / JSON で出力します。")
    ap.add_argument("project", help="Android プロジェクトのルートディレクトリ")
    ap.add_argument("-o", "--output", default="nonnull.html", help="出力 HTML（既定: nonnull.html）")
    ap.add_argument("--csv", help="検出結果を CSV でも出力する場合のパス")
    ap.add_argument("--json", help="検出結果を JSON でも出力する場合のパス（--compare の入力に使えます）")
    ap.add_argument("--compare", metavar="JSON", help="前回の --json の出力と比べて、増減を表示する")
    ap.add_argument("--include-tests", action="store_true",
                    help="src/test, src/androidTest などテスト用のソースセットの宣言も検出する"
                         "（既定は検出しない。テストが null を渡す・代入するものは、指定しなくても検出から外す）")
    ap.add_argument("--exclude", action="append", default=[], metavar="GLOB",
                    help="除外するパス（ルートからの相対, glob）。複数指定可。除外したファイルの代入・呼び出しは探さない")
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
