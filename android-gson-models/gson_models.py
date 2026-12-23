#!/usr/bin/env python3
"""
android-gson-models: Gson（GsonXml を含む）が読み書きする Kotlin / Java のクラスを、使っている箇所からたどって
検出し、危険な箇所（NonNull なのに null が入る・既定値が使われない・難読化で名前が変わるなど）とともに、
ローカルで開ける単一 HTML（と CSV / JSON）に一覧化する静的解析ツール。

- Python 3.8+ 標準ライブラリのみで動作（追加インストール不要・ネットワーク通信なし）
- 起点: fromJson / fromXml / toJson / getAdapter、TypeToken<…>、Retrofit の戻り値と @Body（GsonConverterFactory を
  使うとき）、registerTypeAdapter、@SerializedName などのアノテーション
- 独自ラッパー（Gson の呼び出しを包んだ関数・クラス）は自動で見つけ、呼び出し元の型をたどる。ソースにないものは
  --gson-call で指定する
- 区分
    confirmed … 確実（使っている箇所から、型をたどれた）
    review    … 要確認（実行時の型・受け手が Gson か・カスタムアダプターの中など、言い切れないもの）
    annotated … アノテーションのみ（@SerializedName などはあるが、使っている箇所が見つからない）
- 型は、宣言・import・パッケージで解決する軽量な解析。コンパイラほど正確ではない（README の「制限事項」を参照）

使い方:
    python3 gson_models.py <プロジェクトのルート> [-o 出力.html] [--csv 出力.csv] [--json 出力.json]
                           [--compare 前回.json] [--gson-call クラス名.関数名] [--include-tests]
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
from collections import Counter, OrderedDict, defaultdict, deque

TOOL_NAME = "android-gson-models"
TOOL_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(TOOL_DIR, os.pardir, "android-common"))
try:
    import android_reflection as ar
    import android_variants as av
except ImportError:  # pragma: no cover
    raise SystemExit("android-common/android_variants.py が見つかりません。"
                     "android-gson-models と android-common を同じディレクトリに置いてください。")
import gson_source as gs

TEMPLATE_PATH = os.path.join(TOOL_DIR, "template.html")
DATA_MARKER = "/*__GM_DATA__*/null"

STATUSES = ["confirmed", "review", "annotated"]
STATUS_LABELS = {"confirmed": "確実", "review": "要確認", "annotated": "アノテーションのみ"}
FLAGS = ["null", "default", "shape", "noname", "jsonnull"]
FLAG_LABELS = OrderedDict([
    ("null", "項目がないと null"), ("default", "既定値が使われない"), ("shape", "作れない・注意が要る型"),
    ("noname", "難読化で名前が変わる"), ("jsonnull", "JSON の null が入る")])
DIR_LABELS = {"r": "読み込み", "w": "書き出し"}
OUTSIDE_LABEL = "ビルド外"
SNIPPET_MAX = 200

ALWAYS_SKIP_DIRS = set(av.ALWAYS_SKIP_DIRS) | {"node_modules", ".svn", ".hg", "__pycache__"}
OUTSIDE_SRC_SKIP_DIRS = set(av.OUTSIDE_SRC_SKIP_DIRS) | {"intermediates"}
IGNORE_RE = re.compile(r"gson-models:ignore(-next-line)?")
GSON_PKGS = ("com.google.gson", "com.stanfy.gsonxml")
GSON_TYPES = {"Gson", "GsonXml"}
GSON_NEW_RE = re.compile(r"\b(?:Gson|GsonBuilder|GsonXmlBuilder)\s*\(")
GSON_ANNS = {"SerializedName", "Expose", "Since", "Until", "JsonAdapter"}
READ_CALLS = {"fromJson", "fromXml", "getAdapter", "getDelegateAdapter"}
WRITE_CALLS = {"toJson", "toJsonTree"}
CONTEXT_CALLS = {"deserialize": "r", "serialize": "w"}
HTTP_ANNS = {"GET", "POST", "PUT", "DELETE", "PATCH", "HEAD", "OPTIONS", "HTTP"}
BODY_ANNS = {"Body", "Part", "PartMap"}
OTHER_CONVERTER_RE = re.compile(r"\b(MoshiConverterFactory|JacksonConverterFactory|SimpleXmlConverterFactory|"
                                r"TikXmlConverterFactory|JaxbConverterFactory|ProtoConverterFactory|"
                                r"WireConverterFactory|asConverterFactory)\b")
CLASS_TYPES = {"Class", "KClass", "Type", "TypeToken", "ParameterizedType", "KType"}
KT_ARRAY_REF_RE = re.compile(r"<([^<>()]*)>\s*::\s*class\b")
MINIFY_RE = re.compile(r"\b(?:isMinifyEnabled|minifyEnabled)\s*(?:=|\(|\s)\s*true\b")
KEEP_RULE_RE = re.compile(r"-(keep\w*)((?:\s*,\s*\w+)*)\s+([^{]*?)(?:\{([^}]*)\}|(?=\s-[a-z])|\Z)", re.S)


# ---------------------------------------------------------------------------
# プロジェクトの走査
# ---------------------------------------------------------------------------
def walk(root, excludes):
    """[(絶対パス, 相対パス)]。"""
    for dirpath, dirnames, filenames in os.walk(root):
        rel_dir = os.path.relpath(dirpath, root)
        parts = [] if rel_dir == "." else rel_dir.split(os.sep)
        dirnames[:] = sorted(
            d for d in dirnames if d not in ALWAYS_SKIP_DIRS and ("src" in parts or d not in OUTSIDE_SRC_SKIP_DIRS) and
            not any(fnmatch.fnmatch("/".join(parts + [d]), g) for g in excludes))
        for f in sorted(filenames):
            rel = "/".join(parts + [f])
            if not any(fnmatch.fnmatch(rel, g) for g in excludes):
                yield os.path.join(dirpath, f), rel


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


def parse_ignores(raw):
    lines = set()
    for idx, line in enumerate(raw.split("\n"), 1):
        for m in IGNORE_RE.finditer(line):
            lines.add(idx + 1 if m.group(1) else idx)
    return lines


def last(name):
    return re.split(r"\s*\.\s*", name.strip())[-1]


class KeepRules:
    """ProGuard / R8 の設定のうち、フィールドの名前を残すルール。"""

    def __init__(self):
        self.rules = []         # (クラスの正規表現, 継承元, アノテーション)
        self.no_obfuscation = ""

    def add(self, rel, text):
        text = re.sub(r"#[^\n]*", "", text)
        if re.search(r"-dontobfuscate\b", text):
            self.no_obfuscation = rel
        for m in KEEP_RULE_RE.finditer(text):
            kind, opts, spec, body = m.group(1), m.group(2), m.group(3), m.group(4) or ""
            if "allowobfuscation" in opts or kind.startswith("keepattributes") or kind in ("keepdirectories",):
                continue
            body = re.sub(r"\([^()]*\)", "()", body)
            if not re.search(r"<fields>|(?:^|;)\s*(?:(?:public|private|protected|!?static|!?transient)\s+)*"
                             r"(?:\*|\*\*\*\s+\*)\s*(?:;|\Z)", body.strip()):
                continue        # フィールドの全体を残していない
            cm = re.search(r"(@[\w.*]+\s+)?(?:(?:public|final|abstract|!\w+)\s+)*(?:class|interface|enum)\s+(\S.*?)"
                           r"(?:\s+(?:extends|implements)\s+(@?[\w.*$]+))?\s*\Z", spec.strip(), re.S)
            if not cm:
                continue
            pats = [p.strip() for p in cm.group(2).split(",") if p.strip() and not p.strip().startswith("!")]
            if pats:
                rx = re.compile("|".join("(?:%s)" % (".*" if p == "*" else ar.keep_pattern(p)) for p in pats))
                self.rules.append((rx, last(cm.group(3) or ""), last((cm.group(1) or "").strip().lstrip("@"))))

    def keeps(self, c, index):
        fq = c.file.pkg + "." if c.file.pkg else ""
        fq += c.fq[len(fq):].replace(".", "$")
        for rx, sup, ann in self.rules:
            if not rx.fullmatch(fq):
                continue
            if ann and ann not in {last(a) for a, _ in c.anns}:
                continue
            if sup and sup not in {last(index.base_name(t)) for x in [c] + index.ancestors(c) for t, _p, _c in x.supers}:
                continue
            return True
        return False


# ---------------------------------------------------------------------------
# 使っている箇所の解析
# ---------------------------------------------------------------------------
class Seed:
    __slots__ = ("cls", "dir", "sure", "why", "file", "pos", "adapter")

    def __init__(self, cls, dir_, sure, why, file, pos, adapter=False):
        self.cls, self.dir, self.sure, self.why, self.file, self.pos = cls, dir_, sure, why, file, pos
        self.adapter = adapter


class Analyzer:
    """Gson の呼び出しから、対象のクラス（seeds）・ラッパー（marks）・型を追えない呼び出し（unresolved）を集める。

    marks: id(Fun) → {印}。印は ("T", 型引数の添字, 向き) / ("P", 引数の添字, 向き)（Class<T>・Type を受け取る引数）/
    ("V", 引数の添字, 向き)（書き出す値の引数）/ ("R", 0, 向き)（受け手を書き出す拡張関数）。"""

    def __init__(self, index, gson_calls=(), retrofit="none", others=()):
        self.x = index
        self.seeds, self.unresolved = [], OrderedDict()
        self.marks, self.wrappers = defaultdict(set), OrderedDict()
        self.queue = deque()
        self.ext = [(c.rsplit(".", 1) if "." in c else ["", c]) for c in gson_calls]
        self.ext_hits = Counter()
        self.retrofit, self.others = retrofit, others
        self.retrofit_apis = 0
        self.prop_types = defaultdict(set)
        for f in index.files:
            for name, vs in f.vars.items():
                for v in vs:
                    if v.role == "prop" and v.type is not None:
                        self.prop_types[name].add(last(index.base_name(v.type.text)))
        self.gson_funs = {f.name for fs in index.funs.values() for f in fs
                          if f.ret is not None and last(index.base_name(f.ret.text)) in GSON_TYPES}
        self._done = set()
        self.tokens, self.used_tokens = [], set()

    def run(self, include_tests):
        files = [f for f in self.x.files if include_tests or not f.test]
        self.use_files = {id(f) for f in files}
        for f in files:
            gson_import = any(p + "." in f.import_text for p in GSON_PKGS)
            for name, pos in f.calls:
                if name in READ_CALLS or name in WRITE_CALLS:
                    self.gson_call(f, name, pos, gson_import)
                elif name in CONTEXT_CALLS and gson_import:
                    self.context_call(f, name, pos)
                elif name in ("registerTypeAdapter", "registerTypeHierarchyAdapter"):
                    self.register(f, name, pos)
                elif name == "TypeToken":
                    self.type_token(f, pos)
                elif name in ("getParameterized", "getArray") and gson_import:
                    self.token_factory(f, name, pos)
                for owner, fn in self.ext:
                    if name == fn:
                        self.external_call(f, owner, fn, pos)
            if gson_import:
                for m in re.finditer(r"\bTypeToken\s*\.\s*get\s*\(", f.code):
                    self.token_factory(f, "get", m.end() - 4)
            self.retrofit_file(f)
        self.drain()
        for f, pos, t in self.tokens:       # どの呼び出しに渡しているか分からなかった TypeToken
            if (f.rel, pos) not in self.used_tokens:
                self.types_or_mark(t, "r", True, "TypeToken<…> に渡している", f, pos)
        self.drain()

    def drain(self):
        while self.queue:
            fn, mark = self.queue.popleft()
            self.wrapper_calls(fn, mark)

    # -- 記録 --------------------------------------------------------------
    def seed(self, types, dir_, sure, why, file, pos, adapter=False):
        n = 0
        for t in types or ():
            for c in self.x.classes_of(t):
                n += 1
                self.seeds.append(Seed(c, dir_, sure and bool(file.mask), why, file, pos, adapter))
        return n

    def lost(self, file, pos, name, why):
        self.unresolved.setdefault((file.rel, pos), {"file": file, "pos": pos, "name": name, "why": why})

    def mark(self, fn, kind, idx, dir_, file, pos):
        """fn（Fun か、クラスの型引数のときは Cls）をラッパーにする。"""
        if isinstance(fn, gs.Cls):
            key = (id(fn), kind, idx, dir_)
            if key in self._done:
                return
            self._done.add(key)
            self.wrappers.setdefault(id(fn), (fn, file, pos))
            self.class_wrapper(fn, idx, dir_)
            return
        m = (kind, idx, dir_)
        if m in self.marks[id(fn)]:
            return
        self.marks[id(fn)].add(m)
        self.wrappers.setdefault(id(fn), (fn, file, pos))
        self.queue.append((fn, m))
        if fn.owner is not None and not fn.is_ctor:     # interface の関数を実装しているとき
            for s in self.x.ancestors(fn.owner):
                for g in s.funs:
                    if g.name == fn.name and len(g.params) == len(fn.params):
                        self.mark(g, kind, idx, dir_, file, pos)

    # -- 型・値の引数 ----------------------------------------------------------
    def class_refs(self, file, a, b):
        """範囲の中の Foo::class / Foo.class の [(名前, 位置)]。"""
        rx = ar.JAVA_CLASS_REF_RE if file.java else ar.KT_CLASS_REF_RE
        out = [(m.group(1), m.start(1)) for m in rx.finditer(file.code, a, b)]
        if file.java:
            out += [(m.group(1), m.start(1) + a) for m in re.finditer(r"([\w.]+)\s*(?:\[\s*\]\s*)+\.\s*class\b", file.code[a:b])]
        else:
            out += [(m.group(1), m.start(1) + a) for m in KT_ARRAY_REF_RE.finditer(file.code[a:b])]
        return out

    def type_arg(self, file, a, b, dir_, sure, why, pos, depth=0):
        """Class<T>・Type の引数の式から対象を決める。決められたら True。"""
        code = file.code
        ok = False
        for m in re.finditer(r"\bTypeToken\s*<", code[a:b]):     # TypeToken<…> 自体は type_token が扱う
            i = a + m.end() - 1
            e = file.angle(i)
            if e:
                self.used_tokens.add((file.rel, a + m.start()))
                self.types_or_mark(gs.Type(code[i + 1:e - 1], file, a), dir_, sure, why, file, pos)
                ok = True
        if ok:
            return True
        refs = self.class_refs(file, a, b)
        for name, p in refs:
            self.types_or_mark(gs.Type(name, file, p), dir_, sure, why, file, pos)
            ok = True
        if ok or depth > 5:
            return ok
        m = re.compile(r"\s*(?:this\s*\.\s*)?(%s)\s*(?:!!)?\s*(?:\.\s*(?:java|javaObjectType|type|rawType|getType\s*\(\s*\)"
                       r"|getRawType\s*\(\s*\))\s*)*\Z" % gs.ID).match(code[a:b])
        if m:
            return self.type_var(file, m.group(1), a, dir_, sure, why, pos, depth)
        m = re.compile(r"\s*(%s)\s*(?:\.\s*javaClass|\.\s*getClass\s*\(\s*\)|::\s*class\s*\.\s*java)\s*\Z" % gs.ID).match(code[a:b])
        if m:
            t = self.x.infer(file, a, a + m.end(1))
            return bool(t) and self.value_types(t, dir_, sure, why, file, pos)
        return False

    def type_var(self, file, name, at, dir_, sure, why, pos, depth):
        v, vf = self.x.lookup(name, file, at)
        if not v:
            return False
        if v.init and not v.each:
            if self.type_arg(vf, v.init[0], v.init[1], dir_, sure, why, pos if vf is file else v.pos, depth + 1):
                return True
        fn = v.owner
        if isinstance(fn, gs.Fun) and v.type is not None and last(self.x.base_name(v.type.text)) in CLASS_TYPES:
            for i, p in enumerate(fn.params):
                if p.name == name:
                    self.mark(fn, "P", i, dir_, file, pos)
                    return True
        if vf.java and isinstance(fn, gs.Cls):      # this.clazz = clazz;
            for ct in fn.ctors:
                if not ct.body:
                    continue
                m = re.search(r"(?<!\w)%s\s*=\s*(%s)\s*;" % (re.escape(name), gs.ID), vf.code[ct.body[0]:ct.body[1]])
                for i, p in enumerate(ct.params):
                    if m and p.name == m.group(1):
                        self.mark(ct, "P", i, dir_, file, pos)
                        return True
        return False

    def types_or_mark(self, t, dir_, sure, why, file, pos):
        """型 t の中のクラスを対象にし、型引数があれば、その関数・クラスをラッパーにする。"""
        self.seed([t], dir_, sure, why, file, pos)
        for fn, i in self.x.tparams_of(t):
            self.mark(fn, "T", i, dir_, file, pos)

    def value_types(self, types, dir_, sure, why, file, pos):
        for t in types:
            self.types_or_mark(t, dir_, sure, why, file, pos)
        return True

    def value_arg(self, file, a, b, dir_, sure, why, pos):
        """書き出す値の式から対象を決める。決められたら True。"""
        a = file.ws(a)
        m = re.compile(r"(%s)\s*(?:!!)?\s*\Z" % gs.ID).match(file.code[a:file.back(b)])
        if m:
            v, vf = self.x.lookup(m.group(1), file, a)
            if v and v.role != "local" and isinstance(v.owner, gs.Fun) and v.type is not None:
                base = last(self.x.base_name(v.type.text))
                for i, p in enumerate(v.owner.params):
                    if p.name != v.name:
                        continue
                    if base in gs.ANY_TYPES and not self.x.resolve(base, vf, v.pos) or \
                            any(w in gs.ANY_TYPES or w == "*" for w in re.findall(r"\w+|\*", v.type.text)[1:]):
                        self.mark(v.owner, "V", i, dir_, file, pos)
                        return True
                    if any(isinstance(fn, gs.Fun) for fn, _i in self.x.tparams_of(v.type)):
                        self.seed([v.type], dir_, sure, why, file, pos)
                        self.mark(v.owner, "V", i, dir_, file, pos)
                        return True
            if m.group(1) == "this":
                f = file.fun_at(a)
                if f and f.receiver and (last(self.x.base_name(f.receiver.text)) in gs.ANY_TYPES or
                                         self.x.tparams_of(f.receiver)):
                    self.mark(f, "R", 0, dir_, file, pos)
                    return True
        t = self.x.infer(file, a, b)
        if t is None or any(last(self.x.base_name(y.text)) in ("Any", "Object") for y in t):
            return False
        return self.value_types(t, dir_, sure, why, file, pos)

    def expected(self, file, pos, end):
        """呼び出しの結果が入る場所の型（変数の型・戻り値の型・as）。分からなければ None。"""
        code = file.code
        k = file.ws(end)
        while code[k:k + 2] == "!!":
            k = file.ws(k + 2)
        m = re.compile(r"as\b\??\s*").match(code, k)
        if m and not file.java:
            return gs.Type(ar.take_type(code, m.end()), file, pos)
        if code[k:k + 1] == "." or code[k:k + 2] == "?.":
            return None
        r = file.receiver(pos)
        s = r[0] if r else pos
        p = file.back(s)
        if file.java and code[p - 1:p] == ")":
            o = file.match.get(p - 1)
            if o is not None and re.match(r"[\w.<>\[\], ?]+\Z", code[o + 1:p - 1]):
                return gs.Type(code[o + 1:p - 1], file, pos)
        for vs in file.vars.values():
            for v in vs:
                if v.init and not v.each and v.init[0] == s and v.type is not None:
                    return v.type
        f = file.fun_at(pos)
        if f and f.ret is not None and ((f.expr and f.body[0] == s) or re.search(r"\breturn\s*\Z", code[max(0, p - 12):p + 1])):
            return f.ret
        m = re.search(r"(?<![\w.])(?:this\s*\.\s*)?(%s)\s*=\s*\Z" % gs.ID, code[max(0, s - 200):s])
        if m:
            v, _vf = self.x.lookup(m.group(1), file, s)
            if v and v.type is not None:
                return v.type
        return None

    # -- 受け手が Gson か -------------------------------------------------------
    def receiver_kind(self, file, pos, gson_import):
        """"gson" / "other"（Gson でない）/ "unknown"。"""
        r = file.receiver(pos)
        if r is None:
            f = file.fun_at(pos)
            if f and f.receiver and last(self.x.base_name(f.receiver.text)) in GSON_TYPES:
                return "gson"
            return "unknown"
        text = file.code[r[0]:r[1]]
        if GSON_NEW_RE.search(text):
            return "gson"
        tail = re.search(r"(%s)\s*(\([^()]*\))?\s*(?:!!)?\s*\Z" % gs.ID, text)
        if not tail:
            return "unknown"
        name = tail.group(1)
        if name in ("getAdapter", "getDelegateAdapter", "adapter"):
            return "other"      # TypeAdapter.fromJson(json)・Moshi の adapter(…).fromJson(json)
        if tail.group(2):
            return "gson" if name in self.gson_funs or "gson" in name.lower() else "unknown"
        simple = text.strip() == name or re.match(r"this\s*\.\s*%s\s*(?:!!)?\Z" % re.escape(name), text)
        if simple:
            v, vf = self.x.lookup(name, file, pos)
            if v and v.type is not None:
                return "gson" if last(self.x.base_name(v.type.text)) in GSON_TYPES else "other"
            if v and v.init and GSON_NEW_RE.search(vf.code[v.init[0]:v.init[1]]):
                return "gson"
            if not v and self.x.resolve(name, file, pos):
                return "other"
        types = self.prop_types.get(name)
        if types and not simple:
            if types <= GSON_TYPES:
                return "gson"
            if not types & GSON_TYPES:
                return "other"
        if "gson" in name.lower():
            return "gson"
        return "unknown"

    def gson_call(self, file, name, pos, gson_import):
        if re.search(r"\bfun\s+(?:<[^>]*>\s*)?(?:[\w<>?.]+\.)?\Z", file.code[max(0, pos - 120):pos]):
            return
        if file.java and any(f.pos <= pos <= f.pos + 200 and f.name == name and
                             not (f.body and f.body[0] <= pos) for f in file.funs if f.name == name):
            return      # 関数の宣言
        parts = file.call_parts(pos, name)
        if not parts:
            return
        targs, args, end = parts
        if args and file.code[args[-1][0]:args[-1][0] + 1] == "{" and name != "getAdapter":
            return
        kind = self.receiver_kind(file, pos, gson_import)
        own = self.x.find_fun(name, file, pos, len(args)) if file.receiver(pos) is None else None
        if kind == "other" or own:
            return          # プロジェクトの中の関数（ラッパーなら wrapper_calls が扱う）
        if kind == "unknown":
            if not gson_import and name != "fromJson" and name != "fromXml":
                return
            if not gson_import and len(args) < 2 and not targs:
                return      # Moshi の JsonAdapter.fromJson(json) など
        sure = kind == "gson" or gson_import
        why = "%s に渡している" % name if sure else "%s に渡している（受け手が Gson か確かめられない）" % name
        dirs = "rw" if name in ("getAdapter", "getDelegateAdapter") else "w" if name in WRITE_CALLS else "r"
        if name in WRITE_CALLS:
            if not args:
                return
            ok = False
            if len(args) >= 2:
                ok = self.type_arg(file, args[1][0], args[1][1], "w", sure, why, pos)
            ok = ok or self.value_arg(file, args[0][0], args[0][1], "w", sure, why, pos)
            if not ok and sure:
                self.lost(file, pos, name, "書き出す値の型が分からない")
            return
        ok = False
        if targs:
            for d in dirs:
                self.types_or_mark(gs.Type(file.code[targs[0]:targs[1]], file, pos), d, sure, why, file, pos)
            ok = True
        targ = args[-1] if args and (len(args) >= 2 or name in ("getAdapter",)) else None
        if targ:
            for d in dirs:
                ok = self.type_arg(file, targ[0], targ[1], d, sure, why, pos) or ok
        if not ok:
            t = self.expected(file, pos, end)
            if t is not None and sure and (self.x.classes_of(t) or self.x.tparams_of(t)):
                self.types_or_mark(t, "r", len(args) < 2, why + "（結果が入る変数・戻り値の型から）", file, pos)
                ok = True
        if not ok and sure:
            self.lost(file, pos, name, "型の引数が分からない")

    def context_call(self, file, name, pos):
        r = file.receiver(pos)
        if not r or "context" not in file.code[r[0]:r[1]].lower():
            return
        parts = file.call_parts(pos, name)
        if not parts or not parts[1]:
            return
        d, why = CONTEXT_CALLS[name], "アダプターの中の context.%s に渡している" % name
        args = parts[1]
        if parts[0]:
            self.types_or_mark(gs.Type(file.code[parts[0][0]:parts[0][1]], file, pos), d, True, why, file, pos)
        if len(args) > 1 and self.type_arg(file, args[1][0], args[1][1], d, True, why, pos):
            return
        if d == "w" and self.value_arg(file, args[0][0], args[0][1], d, True, why, pos):
            return
        if not parts[0]:
            self.lost(file, pos, name, "型の引数が分からない" if d == "r" else "書き出す値の型が分からない")

    def register(self, file, name, pos):
        parts = file.call_parts(pos, name)
        if not parts or not parts[1]:
            return
        a, b = parts[1][0]
        refs = [gs.Type(n, file, p) for n, p in self.class_refs(file, a, b)]
        refs += [gs.Type(file.code[a + m.end():(file.angle(a + m.end() - 1) or b) - 1], file, pos)
                 for m in re.finditer(r"\bTypeToken\s*<", file.code[a:b])]
        for d in "rw":
            self.seed(refs, d, True, "%s でアダプターを登録している" % name, file, pos, adapter=True)

    def type_token(self, file, pos):
        if "com.google.common.reflect" in file.import_text and "com.google.gson.reflect" not in file.import_text:
            return      # Guava の TypeToken
        if not re.search(r"^com\.google\.gson\.reflect(?:\.TypeToken)?$", file.import_text, re.M) and \
                "com.google.gson.reflect" not in file.code[max(0, pos - 30):pos]:
            return
        i = file.ws(pos + len("TypeToken"))
        e = file.angle(i)
        if not e or re.search(r"[:.]\s*\Z|\bextends\s*\Z", file.code[max(0, pos - 12):pos]) and \
                file.code[file.ws(e):file.ws(e) + 1] != "(" and "object" not in file.code[max(0, pos - 12):pos]:
            return      # 型として書いているだけ
        if file.code[file.ws(e):file.ws(e) + 1] != "(":
            return
        self.tokens.append((file, pos, gs.Type(file.code[i + 1:e - 1], file, pos)))

    def token_factory(self, file, name, pos):
        if name != "get" and "TypeToken" not in file.code[max(0, pos - 14):pos]:
            return
        parts = file.call_parts(pos, name)
        for a, b in parts[1] if parts else ():
            self.type_arg(file, a, b, "r", True, "TypeToken.%s に渡している" % name, pos)

    # -- Retrofit ------------------------------------------------------------
    def retrofit_file(self, file):
        v1 = "retrofit.http." in file.import_text or re.search(r"^retrofit\.http$", file.import_text, re.M)
        if not v1 and "retrofit2" not in file.import_text:
            return
        for f in file.funs:
            http = [a for a, _ in f.anns if last(a) in HTTP_ANNS]
            if not http:
                continue
            self.retrofit_apis += 1
            how = "gson" if v1 and self.retrofit == "none" else self.retrofit
            if how == "none":
                continue
            sure = how == "gson"
            note = "" if sure else "（%s も使っている）" % "・".join(self.others)
            if f.ret is not None:
                self.seed([f.ret], "r", sure, "Retrofit の API の戻り値" + note, file, f.pos)
            for p in f.params:
                if any(last(a) in BODY_ANNS for a, _ in p.anns):
                    self.seed([p.type], "w", sure, "Retrofit の API の @Body など" + note, file, f.pos)
                elif re.match(r"(?:Callback|Continuation)\s*<", p.type.text):
                    self.seed([p.type], "r", sure, "Retrofit の API の " + p.type.text.split("<")[0] + note, file, f.pos)

    # -- ラッパーの呼び出し元 ----------------------------------------------------
    def label(self, fn):
        if isinstance(fn, gs.Cls):
            return fn.name + "<" + ", ".join(fn.tparams) + ">"
        if fn.is_ctor:
            return fn.name + "(…)"
        return (fn.owner.name + "." if fn.owner else "") + fn.name

    def call_match(self, fn, file, pos, nargs):
        """呼び出しが fn を指すか。"yes" / "maybe" / "no"。"""
        if fn.file is not file and not self.x.coexist(fn.file, file):
            return "no"
        if fn.is_ctor:
            if fn.name == "Companion":
                return "no"
            r = file.receiver(pos)
            name = fn.name if not r else file.code[r[0]:r[1]] + "." + fn.name
            return "yes" if any(c is fn.owner for c in self.x.resolve(name, file, pos)) else "no"
        need = sum(1 for p in fn.params if not p.default)
        if nargs > len(fn.params) or (nargs < need and file.java == fn.file.java):
            return "no"
        r = file.receiver(pos)
        imp = file.imports.get(fn.name, "")
        if fn.owner is None:
            pkg = fn.file.pkg
            full = (pkg + "." if pkg else "") + fn.name
            facade = os.path.basename(fn.file.rel)[:-3] + "Kt"
            if file.java:
                return "yes" if r and last(file.code[r[0]:r[1]]) == facade else "no"
            if not (fn.file is file or pkg == file.pkg or pkg in file.stars or imp == full):
                return "no"
            return "yes" if bool(r) == bool(fn.receiver) or r else "no"
        o = fn.owner
        if "companion" in o.mods and o.outer:
            outs = [o, o.outer]
        else:
            outs = [o]
        if r is None:
            if imp and imp.rsplit(".", 1)[0] in {x.fq for x in outs}:
                return "yes"
            c = file.class_at(pos)
            while c:
                if any(x is y for x in outs for y in [c] + self.x.ancestors(c)):
                    return "yes"
                c = c.outer
            return "maybe" if fn.receiver and not file.java else "no"
        if fn.receiver:         # クラスの中の拡張関数
            return "maybe"
        text = file.code[r[0]:r[1]]
        text = re.sub(r"\s*\.\s*(?:INSTANCE|Companion)\s*\Z|\s*\.\s*(?:getInstance|instance)\s*(?:\([^()]*\))?\s*\Z", "", text)
        if re.match(r"[\w.\s]+\Z", text):
            got = self.x.resolve(text, file, pos)
            v = self.x.lookup(text.strip(), file, pos)[0] if re.match(r"\s*\w+\s*\Z", text) else None
            if got and not v:
                return "yes" if any(c is x or x in self.x.ancestors(c) for c in got for x in outs) else "no"
            if not v and re.match(r"\s*(?:[a-z]\w*\.)*[A-Z]\w*\s*\Z", text):
                return "no"     # プロジェクトの外のクラス
        t = self.x.infer(file, r[0], r[1])
        if t:
            cs = [c for y in t[:1] for c in self.x.resolve(self.x.base_name(y.text), y.file, y.pos)]
            if cs:
                return "yes" if any(c is x or x in self.x.ancestors(c) or c in self.x.ancestors(x)
                                    for c in cs for x in outs) else "no"
            return "no"
        same = [f for f in self.x.funs.get(fn.name, ()) if f.owner is not fn.owner and
                id(f) not in self.marks]
        return "no" if same else "maybe"

    def wrapper_calls(self, fn, mark):
        for file, pos in self.x.calls.get(fn.name, ()):
            if id(file) not in self.use_files:
                continue
            before = file.code[max(0, pos - 200):pos]
            if re.search(r"\b(?:fun|class|interface|object)\s+(?:<[^{};]*>\s*)?(?:[\w<>?., ]+\.)?\Z", before):
                continue
            if any(f.pos == pos or (file.java and f.name == fn.name and f.pos <= pos and not
                   (f.body and f.body[0] <= pos) and pos - f.pos < 200) for f in file.funs if f.name == fn.name):
                continue        # 宣言
            parts = file.call_parts(pos, fn.name)
            if not parts:
                continue
            m = self.call_match(fn, file, pos, len(parts[1]))
            if m != "no":
                self.apply_mark(fn, mark, file, pos, parts, m == "yes")
        if fn.is_ctor:          # class Foo : Base<User>(User::class.java)
            for f in self.x.files:
                if id(f) not in self.use_files:
                    continue
                for c in f.classes:
                    if fn.owner not in self.x.super_classes(c):
                        continue
                    for text, spos, call in c.supers:
                        if fn.owner not in self.x.resolve(self.x.base_name(text), f, c.pos) or call is None:
                            continue
                        if call == -1:      # Java の super(…)
                            for ct in c.ctors:
                                s = re.compile(r"\s*super\s*(?=\()").match(f.code, ct.body[0]) if ct.body else None
                                if s:
                                    a = s.end()
                                    self.apply_mark(fn, mark, f, a, (None, f.split_args(a + 1, f.close(a)), a), True)
                        else:
                            self.apply_mark(fn, mark, f, spos, (None, f.split_args(call + 1, f.close(call)), call), True)

    def pick(self, fn, file, args, idx):
        """関数の引数 idx に渡された式の範囲（なければ None）。"""
        p, i = fn.params[idx], 0
        for a, b in args:
            m = None if file.java else re.compile(r"\s*(%s)\s*=(?!=)" % gs.ID).match(file.code, a, b)
            if m and any(q.name == m.group(1) for q in fn.params):
                if m.group(1) == p.name:
                    return m.end(), b
                continue
            if i == idx:
                return a, b
            i += 1
        if fn.params[idx].default:
            return None
        return None

    def apply_mark(self, fn, mark, file, pos, parts, sure):
        kind, idx, d = mark
        targs, args, end = parts
        label = self.label(fn)
        why = "ラッパー %s に渡している%s" % (label, "" if sure else "（呼び出し先を確かめられない）")
        if kind == "T":
            if targs:
                ts = file.split_args(targs[0], targs[1])
                if idx < len(ts):
                    self.types_or_mark(gs.Type(file.code[ts[idx][0]:ts[idx][1]], file, pos), d, sure, why, file, pos)
                    return
            name = fn.tparams[idx]
            for i, p in enumerate(fn.params):   # Class<T> や T の引数から決まるとき
                if re.search(r"\b%s\b" % re.escape(name), p.type.text):
                    s = self.pick(fn, file, args, i)
                    if not s:
                        continue
                    if last(self.x.base_name(p.type.text)) in CLASS_TYPES:
                        if ("P", i, d) in self.marks[id(fn)] or self.type_arg(file, s[0], s[1], d, sure, why, pos):
                            return
                    elif ("V", i, d) in self.marks[id(fn)] or self.value_arg(file, s[0], s[1], d, sure, why, pos):
                        return
            if fn.receiver and re.search(r"\b%s\b" % re.escape(name), fn.receiver.text):
                r = file.receiver(pos)
                if r and self.value_arg(file, r[0], r[1], d, sure, why, pos):
                    return
            t = self.expected(file, pos, end)
            if t is not None:
                self.types_or_mark(t, d, sure, why + "（結果が入る変数・戻り値の型から）", file, pos)
                return
            self.lost(file, pos, label, "ラッパーに渡している型が分からない")
        elif kind == "R":
            r = file.receiver(pos)
            if not r or not self.value_arg(file, r[0], r[1], d, sure, why, pos):
                self.lost(file, pos, label, "書き出す値の型が分からない")
        else:
            s = self.pick(fn, file, args, idx)
            if not s:
                return
            f = self.type_arg if kind == "P" else self.value_arg
            if not f(file, s[0], s[1], d, sure, why, pos):
                self.lost(file, pos, label, "ラッパーに渡している型が分からない" if kind == "P" else "書き出す値の型が分からない")

    def class_wrapper(self, cls, idx, d):
        """class Base<T> の T が対象のとき、: Base<User>()・Base<User>()・Base<User> 型の変数の User を対象にする。"""
        label = self.label(cls)
        why = "ラッパー %s の型引数に渡している" % label
        rx = re.compile(r"(?<![\w.])(?:%s\s*\.\s*)*%s\s*<" % (gs.ID, re.escape(cls.name)))
        for f in self.x.files:
            if id(f) not in self.use_files or cls.name not in f.code or not self.x.coexist(f, cls.file):
                continue
            for m in rx.finditer(f.code):
                if re.search(r"\b(?:class|interface)\s+\Z", f.code[max(0, m.start() - 20):m.start()]):
                    continue
                e = f.angle(m.end() - 1)
                if not e or cls not in self.x.resolve(m.group(0)[:-1], f, m.start()):
                    continue
                ts = f.split_args(m.end(), e - 1)
                if idx < len(ts):
                    self.types_or_mark(gs.Type(f.code[ts[idx][0]:ts[idx][1]], f, m.start()), d, True, why, f, m.start())

    def external_call(self, file, owner, name, pos):
        """--gson-call で指定された関数。"""
        if re.search(r"\b(?:fun)\s+(?:<[^>]*>\s*)?(?:[\w<>?.]+\.)?\Z", file.code[max(0, pos - 120):pos]):
            return
        if file.java and any(f.pos <= pos < (f.body[0] if f.body else f.pos + 200) for f in file.funs if f.name == name):
            return
        parts = file.call_parts(pos, name)
        if not parts:
            return
        if owner:
            r = file.receiver(pos)
            o = last(owner)
            ok = False
            if r is None:
                ok = file.imports.get(name, "").endswith(o + "." + name) or any(s.endswith(o) for s in file.stars)
            else:
                text = re.sub(r"\s*\.\s*(?:INSTANCE|Companion|getInstance\s*\(\s*\))\s*\Z", "", file.code[r[0]:r[1]])
                ok = last(text) == o or re.match(r"(?:new\s+)?(?:[\w.]+\.)?%s\s*\(" % re.escape(o), text)
                if not ok:
                    t = self.x.infer(file, r[0], r[1])
                    ok = bool(t) and last(self.x.base_name(t[0].text)) == o
            if not ok:
                return
        self.ext_hits[(owner + "." if owner else "") + name] += 1
        targs, args, end = parts
        why = "%s（--gson-call）に渡している" % ((owner + "." if owner else "") + name)
        hit = False
        if targs:
            self.types_or_mark(gs.Type(file.code[targs[0]:targs[1]], file, pos), "r", True, why, file, pos)
            hit = True
        for a, b in args:
            hit = self.type_arg(file, a, b, "r", True, why, pos) or hit
        if hit:
            return
        t = self.expected(file, pos, end)
        if t is not None and (self.x.classes_of(t) or self.x.tparams_of(t)):
            self.types_or_mark(t, "r", True, why + "（結果が入る変数・戻り値の型から）", file, pos)
            return
        for a, b in args:
            v = self.x.infer(file, a, b)
            if v and any(self.x.classes_of(y) for y in v):
                self.value_types(v, "w", True, why, file, pos)
                hit = True
        if not hit:
            self.lost(file, pos, name, "--gson-call の関数に渡している型が分からない")


# ---------------------------------------------------------------------------
# 対象のクラスをたどる
# ---------------------------------------------------------------------------
class Node:
    __slots__ = ("cls", "status", "dirs", "parent", "why", "file", "pos", "adapter", "direct", "heirs", "seen")

    def __init__(self, cls):
        self.cls, self.status = cls, None
        self.dirs = set()
        self.seen = {}          # 向き → たどったバリアントのマスク
        self.parent = None      # 最初にたどり着いた元の Node（起点なら None）
        self.why, self.file, self.pos = "", None, 0
        self.adapter = False
        self.direct = False     # 継承元としてだけでなく、そのクラス自体が作られる
        self.heirs = []         # このクラスを継承元としてたどった Node


def anns_of(x):
    return {last(a) for a, _ in x.anns}


def is_static(c, fd):
    return "static" in fd.mods or "const" in fd.mods or c.kind == "object"


def gson_fields(c):
    """Gson が読み書きするフィールド。"""
    if c.kind in ("enum", "interface", "annotation"):
        return []
    return [f for f in c.fields if not f.getter and not is_static(c, f) and "transient" not in f.mods and
            "Transient" not in anns_of(f)]


def gson_annotated(c):
    text = c.file.import_text
    if "com.google.gson.annotations" not in text and "com.google.gson.annotations" not in c.file.code:
        return False
    if GSON_ANNS & anns_of(c) or any(GSON_ANNS & anns_of(f) for f in c.fields):
        return True
    return c.kind == "enum" and (c.constants or bool(c.body) and not c.file.java and
                                 "@SerializedName" in c.file.code[c.body[0]:c.body[1]])


def build_nodes(index, an, include_tests):
    """[Node]。確実 → 要確認 → アノテーションのみ の順にたどり、先に着いた区分を残す。"""
    nodes = OrderedDict()
    level = {s: deque() for s in STATUSES}

    def reach(cls, status, dirs, mask, parent, why, file, pos, adapter=False, direct=True):
        """mask: 使っている側のバリアント（0 はビルド外のコード）。同じバリアントに入らないクラスはたどらない。"""
        if cls.kind == "annotation":
            return None
        eff = mask & cls.file.mask if mask and cls.file.mask else cls.file.mask
        if mask and cls.file.mask and not eff:
            return None
        n = nodes.get(id(cls))
        if n is None:
            n = nodes[id(cls)] = Node(cls)
        if direct:
            n.direct = True
        n.adapter = n.adapter or adapter
        if n.status is None:
            n.status, n.parent, n.why, n.file, n.pos = status, parent, why, file, pos
        if status == n.status:      # より弱い区分で着いた向きは、表示には足さず、先だけをたどる
            n.dirs |= set(dirs)
        new = [d for d in (dirs or "-") if d not in n.seen or eff & ~n.seen[d]]
        if new:
            for d in new:
                n.seen[d] = n.seen.get(d, 0) | eff
            level[status].append((n, status, "".join(d for d in new if d != "-"), eff))
        return n

    seeds = sorted(an.seeds, key=lambda s: (s.file.rel, s.pos))
    adapters = {id(s.cls) for s in seeds if s.adapter}
    for s in seeds:
        reach(s.cls, "confirmed" if s.sure else "review", s.dir, s.file.mask, None, s.why, s.file, s.pos, s.adapter)
    annotated = [c for f in index.files if include_tests or not f.test for c in f.classes if gson_annotated(c)]

    def expand(n, status, dirs, mask):
        c = n.cls
        custom = id(c) in adapters or "JsonAdapter" in anns_of(c)
        n.adapter = n.adapter or custom
        sub = "review" if custom and status == "confirmed" else status
        for f in gson_fields(c):
            types = [f.type] if f.type is not None else (index.infer(c.file, *f.init) if f.init and not f.delegate else None)
            st = "review" if "JsonAdapter" in anns_of(f) and sub == "confirmed" else sub
            why = "%s.%s の型" % (c.name, f.name)
            if custom or st != sub:
                why += "（カスタムアダプターで処理される）"
            for t in types or ():
                if "->" in t.text:
                    continue
                for x in index.classes_of(t):
                    reach(x, st, dirs, mask, n, why, c.file, f.pos)
        for s in index.super_classes(c, interfaces=False):
            m = reach(s, sub, dirs, mask, n, "%s の継承元" % c.name, c.file, c.pos, direct=False)
            if m and n not in m.heirs:
                m.heirs.append(n)
        # 値の実際のクラスで読み書きされうるもの（書き出し、または作れない型）
        if c.kind == "interface" or c.abstract or ("w" in dirs and ("open" in c.mods or c.file.java)):
            if status != "annotated":
                for x in index.children[id(c)]:
                    if x.file is c.file or index.coexist(x.file, c.file):
                        reach(x, "review", dirs, mask, n, "%s を継承・実装している（実行時の型として使われうる）" % c.name,
                              x.file, x.pos)
    for s in STATUSES:
        if s == "annotated":
            for c in annotated:
                if id(c) not in nodes:
                    reach(c, s, "", c.file.mask, None, "Gson のアノテーションが付いている", c.file, c.pos)
        while level[s]:
            expand(*level[s].popleft())
    return list(nodes.values())


def noarg(n, seen=()):
    """このクラスのインスタンスが、引数なしのコンストラクタを通して作られるか（継承元は、継承したクラスで決まる）。"""
    if n in seen:
        return True
    ok = not n.direct or n.cls.has_noarg()
    return ok and all(noarg(h, tuple(seen) + (n,)) for h in n.heirs)


def kotlin_ref(index, c, f):
    """フィールドの型が、Kotlin の NonNull の参照型か。True / False（Nullable・分からない）/ "prim"。"""
    if f.type is not None:
        text = f.type.text.strip()
        base = last(index.base_name(text))
        if text.endswith("?") or not base and not text.startswith("("):
            return False
        if base in gs.KT_PRIMITIVES and re.match(r"[\w.]+\Z", text):
            return "prim"
        if any(True for _ in index.tparams_of(gs.Type(base, f.type.file, f.type.pos))) or index.alias(base, c.file):
            return False
        return True
    if f.init:
        s = c.file.code[f.init[0]:f.init[1]].strip()
        if re.match(r"-?\d|(?:true|false)\b|'", s):
            return "prim"
        if re.match(r"\"", s) or re.match(r"(?:mutable|array|linked|hash)?[lL]istOf|empty\w+|(?:mutable|hash|linked)?[mM]apOf|"
                                         r"(?:mutable|hash)?[sS]etOf|[A-Z]\w*\s*(?:<[^<>]*>)?\(", s):
            return True
    return False


def risks_of(n, index, keep, minify):
    """[{flag, field, line, text}]。"""
    c = n.cls
    out = []

    def add(flag, f, text):
        out.append({"flag": flag, "field": f.name if f else "", "line": c.file.line_of(f.pos if f else c.pos), "text": text})
    if c.kind == "enum" or n.status == "annotated" and c.kind == "interface":
        return out
    read, custom = "r" in n.dirs or not n.dirs, n.adapter
    fields = gson_fields(c)
    if not custom:
        if c.kind == "interface" or c.abstract:
            if read and n.direct:
                add("shape", None, "%sは Gson で作れない（読み込むと例外になる）。アダプターを登録するか、具体的なクラスにする"
                    % ("interface " if c.kind == "interface" else "抽象クラス・sealed class "))
        elif c.kind == "object":
            if read:
                add("shape", None, "object を読み込むと、別のインスタンスが作られる（== で比べられなくなる）")
        elif c.local:
            add("shape", None, "関数の中のクラスは、Gson のバージョンによって null として扱われる。トップレベルか入れ子のクラスにする")
        elif "inner" in c.mods or c.file.java and c.outer and c.outer.kind not in ("interface",) and \
                "static" not in c.mods and c.kind == "class":
            add("shape", None, "内部クラス（外側のインスタンスへの参照を持つ）。読み込むと外側への参照が入らない。"
                + ("static を付ける" if c.file.java else "inner を外す"))
        for f in fields:
            if f.delegate:
                add("shape", f, "委譲プロパティは、%s$delegate というフィールドとして読み書きされる。@delegate:Transient を付ける" % f.name)
            elif f.type is not None and "->" in f.type.text and "<" not in f.type.text.split("->")[0]:
                add("shape", f, "関数型のプロパティ。読み込めない（JSON に項目があると例外になる）。@Transient を付ける")
        if read and c.kind != "object" and c.kind != "interface":
            plain = noarg(n)
            defaults = []
            for f in fields:
                if f.delegate:
                    continue
                if f.init and not plain:
                    defaults.append(f)
                if c.file.java:
                    continue
                ref = kotlin_ref(index, c, f)
                if ref is not True:
                    continue
                if not plain:
                    add("null", f, "NonNull の型だが、JSON に項目がない・値が null のとき null が入る")
                elif "lateinit" in f.mods or not f.init:
                    add("null", f, "JSON に項目がないと、初期化されないまま残る")
                else:
                    add("jsonnull", f, "JSON の値が null のとき、NonNull の型でも null が入る（項目がなければ既定値になる）")
            for f in defaults:
                add("default", f, "引数なしのコンストラクタがないため、既定値・初期値が使われない（項目がないと null・0・false になる）")
    if minify and not custom and fields and "Keep" not in anns_of(c) and not keep.keeps(c, index):
        for f in fields:
            if not (anns_of(f) & {"SerializedName", "Keep"}) and not f.delegate:
                add("noname", f, "@SerializedName がなく、名前を残す -keep ルールも見つからない。難読化すると JSON の名前が変わる")
    order = {fl: i for i, fl in enumerate(FLAGS)}
    out.sort(key=lambda r: (order[r["flag"]], r["line"]))
    return out


def route_of(n):
    """起点からこのクラスまでの経路 [{t: 説明, p: 場所}]。"""
    out, seen = [], set()
    while n and id(n) not in seen:
        seen.add(id(n))
        out.append({"c": n.cls.name, "t": n.why, "p": n.file.where(n.pos)})
        n = n.parent
    return out[::-1]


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


def kind_label(c):
    base = {"enum": "enum class", "record": "record"}.get(c.kind, c.kind)
    if c.kind == "class":
        for m in ("data", "sealed", "abstract"):
            if m in c.mods:
                base = m + " class"
                break
    return ("Java: " if c.file.java else "") + base


def run_scan(root, include_tests=False, excludes=(), verbose=True, variant=None, gson_calls=(), retrofit_gson=False,
             assume_minify=False):
    t0 = time.time()
    excludes = list(excludes)
    av_modules = av.find_modules(root, excludes)
    locator = av.SourceSetIndex(root, av_modules)
    if variant:
        av.variant_plans(av_modules, variant)   # 見つからないバリアント名なら VariantError
    warnings = []
    files, locs_of = [], {}
    keep, minify, gradle_text = KeepRules(), "", ""
    counts = Counter()
    for path, rel in walk(root, excludes):
        low = rel.lower()
        if low.endswith((".kt", ".java")):
            java = low.endswith(".java")
            sf = gs.SourceFile(rel, read_text(path), java)
            files.append(sf)
            locs_of[rel] = locator.classify_all(rel)
            counts["java" if java else "kotlin"] += 1
            if verbose and len(files) % 500 == 0:
                print("  %d ファイル..." % len(files), file=sys.stderr)
        elif low.endswith((".gradle", ".gradle.kts", ".versions.toml")):
            text = read_text(path)
            if low.endswith(".toml"):
                text = re.sub(r"(?m)^\s*#.*$", "", text)
            else:
                text = av.strip_comments(text)
            gradle_text += text + "\n"
            if MINIFY_RE.search(text) and not minify:
                minify = rel
        elif low.endswith(".pro") or (("proguard" in low or "consumer-rules" in low) and
                                      low.endswith((".txt", ".cfg", ".conf", ".rules"))):
            keep.add(rel, read_text(path))
    ctxs = sorted({ctx_of(loc) for locs in locs_of.values() for loc in locs}, key=lambda c: (c[0] or "", c[1]))
    variants, ctx_mask = plan_masks(av_modules, ctxs, warnings)
    nv = len(variants)
    all_mask = (1 << nv) - 1
    for sf in files:
        for loc in locs_of[sf.rel]:
            sf.mask |= ctx_mask[ctx_of(loc)]
        sf.test = any(loc.is_test for loc in locs_of[sf.rel])

    index = gs.Index(files)
    prod = [f for f in files if include_tests or not f.test]
    others = sorted({m.group(1) for f in prod for m in OTHER_CONVERTER_RE.finditer(f.code)})
    has_gson = retrofit_gson or any("GsonConverterFactory" in f.code for f in prod) or \
        re.search(r"converter-gson", gradle_text)
    retrofit = "none" if not has_gson else "mixed" if others and not retrofit_gson else "gson"
    an = Analyzer(index, gson_calls, retrofit, others)
    an.run(include_tests)
    if an.retrofit_apis and retrofit == "none" and not any("retrofit.http" in f.import_text for f in prod):
        warnings.append("Retrofit の API が %d 個ありますが、GsonConverterFactory が見つからないため、対象にしていません"
                        "（Gson を使っているなら --retrofit-gson を付けてください）" % an.retrofit_apis)
    for c in gson_calls:
        if not an.ext_hits[c]:
            warnings.append("--gson-call %s に当たる呼び出しが見つかりません" % c)
    if keep.no_obfuscation:
        minified = False
        note = "難読化しない設定です（-dontobfuscate: %s）" % keep.no_obfuscation
    else:
        minified = bool(minify) or assume_minify
        note = "" if minified else "minifyEnabled true が見つからないため、「%s」は調べていません（規約プラグインなどで有効にして" \
                                   "いるなら --assume-minify を付けてください）" % FLAG_LABELS["noname"]
    if note:
        warnings.append(note)
    if any("excludeFieldsWithoutExposeAnnotation" in f.code for f in prod):
        warnings.append("excludeFieldsWithoutExposeAnnotation() を使っています。@Expose のないフィールドは、その Gson では"
                        "読み書きされません（このツールは区別しません）")
    nodes = build_nodes(index, an, include_tests)

    sel = [v[0] for v in variants].index(variant) if variant else None
    modules = sorted({module_name(av_modules, locs_of[f.rel][0].module, root) for f in files})
    module_index = {mm: i for i, mm in enumerate(modules)}
    file_rows, row_of = [], {}

    def row(sf):
        if sf.rel not in row_of:
            row_of[sf.rel] = len(file_rows)
            loc = locs_of[sf.rel][0]
            file_rows.append({"p": sf.rel, "m": module_index[module_name(av_modules, loc.module, root)], "s": loc.label,
                              # --variant のときは、そのバリアントに入るファイルだけが残る（すべて = null）
                              "v": None if sel is not None else mask_list(sf.mask, all_mask, nv),
                              "vl": "" if sel is not None else mask_label(sf.mask, all_mask, variants)})
        return row_of[sf.rel]

    def shown(sf):
        return (include_tests or not sf.test) and (sel is None or sf.mask >> sel & 1)

    findings, suppressed = [], 0
    raw_lines = {}
    outside_places = set()
    for n in sorted(nodes, key=lambda n: (n.cls.file.rel, n.cls.pos)):
        c = n.cls
        if not shown(c.file):
            continue
        if c.file.rel not in raw_lines:
            raw_lines[c.file.rel] = (c.file.raw.split("\n"), parse_ignores(c.file.raw))
        lines, ignores = raw_lines[c.file.rel]
        if c.line in ignores:
            suppressed += 1
            continue
        if not c.file.mask:
            loc = locs_of[c.file.rel][0]
            outside_places.add("%s/%s" % (module_name(av_modules, loc.module, root), loc.label))
        risks = risks_of(n, index, keep, minified)
        code, col = make_snippet(lines[c.line - 1], c.pos - c.file.lines[c.line - 1])
        flags = [fl for fl in FLAGS if any(r["flag"] == fl for r in risks)]
        findings.append({
            "f": row(c.file), "line": c.line, "col": col, "name": c.name, "container": c.outer.name if c.outer else "",
            "fqn": c.fq, "kind": kind_label(c), "status": n.status, "dirs": [d for d in "rw" if d in n.dirs],
            "adapter": n.adapter, "flags": flags, "fields": [f.name for f in gson_fields(c)],
            "risks": risks, "route": route_of(n), "code": code,
        })
    unresolved = []
    for u in an.unresolved.values():
        sf = u["file"]
        if shown(sf):
            ln = sf.line_of(u["pos"])
            code, col = make_snippet(sf.raw.split("\n")[ln - 1], u["pos"] - sf.lines[ln - 1])
            unresolved.append({"f": row(sf), "line": ln, "name": u["name"], "why": u["why"], "code": code})
    unresolved.sort(key=lambda u: (file_rows[u["f"]]["p"], u["line"]))
    wrappers = []
    for fn, _file, _pos in an.wrappers.values():
        if shown(fn.file):
            wrappers.append({"f": row(fn.file), "line": fn.file.line_of(fn.pos), "name": an.label(fn)})
    wrappers = [dict(w) for w in OrderedDict((tuple(sorted(w.items())), w) for w in wrappers).values()]
    wrappers.sort(key=lambda w: (file_rows[w["f"]]["p"], w["line"]))
    if sel is not None:
        variants = [variants[sel]]
    if outside_places:
        warnings.append("どのバリアントにも入らない場所のファイルは「%s」として分けました: %s"
                        % (OUTSIDE_LABEL, ", ".join(sorted(outside_places))))
    outside = {i for i, f in enumerate(file_rows) if f["v"] == []}
    inside = [f for f in findings if f["f"] not in outside]
    by_status = Counter(f["status"] for f in inside)
    by_flag = Counter(fl for f in inside for fl in f["flags"])
    data = {
        "meta": {
            "tool": TOOL_NAME,
            "title": os.path.basename(os.path.abspath(root).rstrip(os.sep)) or root,
            "generated": datetime.datetime.now().strftime("%Y-%m-%d %H:%M"),
            "kotlinFiles": counts["kotlin"], "javaFiles": counts["java"],
            "classes": sum(len(f.classes) for f in files if shown(f)),
            "outsideFindings": len(findings) - len(inside),
            "includeTests": include_tests, "excludes": excludes, "gsonCalls": sorted(gson_calls),
            "retrofit": retrofit, "minify": minified,
            "elapsed": round(time.time() - t0, 2),
            "suppressed": suppressed, "warnings": warnings,
            "variants": [v[0] for v in variants], "variant": variant,
            "counts": {s: by_status[s] for s in STATUSES},
            "flagCounts": {fl: by_flag[fl] for fl in FLAGS},
            "unresolvedCount": sum(1 for u in unresolved if u["f"] not in outside),
        },
        "statuses": [{"id": s, "label": STATUS_LABELS[s]} for s in STATUSES],
        "flags": [{"id": fl, "label": FLAG_LABELS[fl]} for fl in FLAGS],
        "modules": modules,
        "files": file_rows,   # v: 入るバリアントの添字（null = すべて、[] = ビルド外）、vl: その説明
        "findings": findings, "unresolved": unresolved, "wrappers": wrappers,
        "baseline": None,
    }
    if verbose:
        print("検出: %d クラス / %d ファイル (%.1f 秒)" % (len(findings), len(files), time.time() - t0), file=sys.stderr)
    return data


# ---------------------------------------------------------------------------
# 前回結果との比較
# ---------------------------------------------------------------------------
def load_baseline(path):
    with open(path, "r", encoding="utf-8") as fp:
        prev = json.load(fp)
    meta = prev.get("meta", {})
    if meta.get("tool") != TOOL_NAME:
        raise ValueError("--compare には、このツールの --json で出力したファイルを指定してください: %s" % path)
    keys = [f["file"] + "|" + f["fqn"] for f in prev.get("findings", []) if f.get("variants") != OUTSIDE_LABEL]
    return {"generated": meta.get("generated", ""), "path": os.path.basename(path),
            "counts": meta.get("counts", {}), "flagCounts": meta.get("flagCounts", {}), "keys": keys,
            "variant": meta.get("variant"), "includeTests": meta.get("includeTests"),
            "gsonCalls": meta.get("gsonCalls")}


def compare(data):
    """{なくなった件数, 新しい件数, 注意}。"""
    base = data.get("baseline")
    if not base:
        return None
    files, meta = data["files"], data["meta"]
    cur = {files[f["f"]]["p"] + "|" + f["fqn"] for f in data["findings"] if files[f["f"]]["v"] != []}
    prev = set(base["keys"])
    notes = []
    if base["variant"] != meta["variant"]:
        notes.append("前回と解析したバリアントが異なります（前回: %s / 今回: %s）"
                     % (base["variant"] or "すべて", meta["variant"] or "すべて"))
    if base["includeTests"] != meta["includeTests"]:
        notes.append("前回とテストの扱いが異なります（--include-tests）")
    if base["gsonCalls"] != meta["gsonCalls"]:
        notes.append("前回とラッパーの指定が異なります（--gson-call）")
    return {"resolved": len(prev - cur), "added": len(cur - prev), "notes": notes}


# ---------------------------------------------------------------------------
# 出力
# ---------------------------------------------------------------------------
def route_text(route):
    return " → ".join("%s（%s）%s" % (r["t"], r["p"], r["c"]) for r in route)


def readable_findings(data):
    files, names = data["files"], data["meta"]["variants"]
    for f in data["findings"]:
        fl = files[f["f"]]
        yield OrderedDict([
            ("status", f["status"]), ("name", f["name"]), ("fqn", f["fqn"]), ("kind", f["kind"]),
            ("module", data["modules"][fl["m"]]), ("sourceSet", fl["s"]), ("file", fl["p"]), ("line", f["line"]),
            ("directions", f["dirs"]), ("customAdapter", f["adapter"]), ("flags", f["flags"]),
            ("fields", ", ".join(f["fields"])), ("risks", f["risks"]), ("route", route_text(f["route"])),
            ("code", f["code"]), ("variants", fl["vl"]),
            ("in", None if fl["v"] is None else [names[i] for i in fl["v"]]),
        ])


CSV_COLUMNS = ["status", "name", "fqn", "kind", "module", "sourceSet", "file", "line", "directions", "customAdapter",
               "flags", "fields", "risks", "route", "code", "variants"]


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
        for r in readable_findings(data):
            r.pop("in")
            r["status"] = STATUS_LABELS[r["status"]]
            r["directions"] = " / ".join(DIR_LABELS[d] for d in r["directions"])
            r["customAdapter"] = "あり" if r["customAdapter"] else ""
            r["flags"] = " / ".join(FLAG_LABELS[x] for x in r["flags"])
            r["risks"] = " / ".join("%s%s" % (x["field"] + ": " if x["field"] else "", FLAG_LABELS[x["flag"]])
                                    for x in r["risks"])
            w.writerow(list(r.values()))


def write_json(data, out_path):
    def calls(items):
        return [OrderedDict([("name", u["name"]), ("file", data["files"][u["f"]]["p"]), ("line", u["line"])] +
                            ([("why", u["why"]), ("code", u["code"])] if "why" in u else []) +
                            [("variants", data["files"][u["f"]]["vl"])]) for u in items]
    out = OrderedDict([("meta", data["meta"]), ("findings", list(readable_findings(data))),
                       ("unresolved", calls(data["unresolved"])), ("wrappers", calls(data["wrappers"]))])
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)


def print_summary(data, out=None):
    out = out or sys.stderr
    meta, base = data["meta"], data.get("baseline")
    print("", file=out)
    for w in meta["warnings"]:
        print("注意: " + w, file=out)
    if meta["variant"]:
        print("バリアント: %s（このバリアントに入るファイルだけを表示。使っている箇所はすべてのバリアントで探す）" % meta["variant"], file=out)

    def delta(cur, key, name):
        if not base:
            return ""
        d = cur - base[key].get(name, 0)
        return " (%+d)" % d if d else " (±0)"
    print("判定別: " + " / ".join("%s %d%s" % (STATUS_LABELS[s], meta["counts"][s], delta(meta["counts"][s], "counts", s))
                               for s in STATUSES), file=out)
    print("注意が要るクラス: " + " / ".join("%s %d%s" % (FLAG_LABELS[x], meta["flagCounts"][x],
                                               delta(meta["flagCounts"][x], "flagCounts", x)) for x in FLAGS), file=out)
    print("ラッパー: %d 個 / 型を追えない呼び出し: %d 件" % (len(data["wrappers"]), meta["unresolvedCount"]), file=out)
    if meta["outsideFindings"]:
        print("%s: %d 件（どのバリアントにも入らない場所。上の件数には含めていません）"
              % (OUTSIDE_LABEL, meta["outsideFindings"]), file=out)
    if meta["suppressed"]:
        print("gson-models:ignore で除外: %d 件" % meta["suppressed"], file=out)
    cmp_ = compare(data)
    if cmp_:
        for n in cmp_["notes"]:
            print("注意: " + n, file=out)
        print("前回 (%s) との差: なくなった %d 件 / 新規 %d 件" % (base["generated"], cmp_["resolved"], cmp_["added"]), file=out)


def fail(msg):
    print("エラー: %s" % msg, file=sys.stderr)
    return 2


def main(argv=None):
    ap = argparse.ArgumentParser(
        description="Gson が読み書きするクラスを、使っている箇所からたどって検出し、危険な箇所とともに HTML / CSV / JSON で出力します。")
    ap.add_argument("project", help="Android プロジェクトのルートディレクトリ")
    ap.add_argument("-o", "--output", default="gson-models.html", help="出力 HTML（既定: gson-models.html）")
    ap.add_argument("--csv", help="検出結果を CSV でも出力する場合のパス")
    ap.add_argument("--json", help="検出結果を JSON でも出力する場合のパス（--compare の入力に使えます）")
    ap.add_argument("--compare", metavar="JSON", help="前回の --json の出力と比べて、増減を表示する")
    ap.add_argument("--gson-call", action="append", default=[], metavar="[CLASS.]FUNCTION",
                    help="Gson の独自ラッパーの関数（例: XmlUtil.parse）。自動で見つからないもの（社内ライブラリなど）を"
                         "指定する。複数指定可")
    ap.add_argument("--retrofit-gson", action="store_true",
                    help="GsonConverterFactory が見つからなくても、Retrofit の API の型を対象にする")
    ap.add_argument("--assume-minify", action="store_true",
                    help="minifyEnabled true が見つからなくても、難読化で名前が変わるフィールドを調べる")
    ap.add_argument("--include-tests", action="store_true",
                    help="src/test, src/androidTest などテスト用のソースセットも対象にする（既定は対象にしない）")
    ap.add_argument("--exclude", action="append", default=[], metavar="GLOB",
                    help="除外するパス（ルートからの相対, glob）。複数指定可")
    ap.add_argument("--variant", metavar="NAME",
                    help="このビルドバリアント（例: freeDebug）に入るファイルのクラスだけを表示する")
    ap.add_argument("--list-variants", action="store_true", help="ビルドバリアントの一覧を表示して終了する")
    ap.add_argument("--title", help="HTML に表示するタイトル（既定: ルートディレクトリ名）")
    ap.add_argument("-q", "--quiet", action="store_true", help="進捗とサマリーの表示を抑制する")
    args = ap.parse_args(argv)

    if not os.path.isdir(args.project):
        return fail("ディレクトリが見つかりません: %s" % args.project)
    for name in args.gson_call:
        if not re.match(r"[^\W\d]\w*(?:\.[^\W\d]\w*)*\Z", name):
            return fail("--gson-call は「クラス名.関数名」か「関数名」で指定してください: %s" % name)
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
        data = run_scan(args.project, args.include_tests, args.exclude, verbose=not args.quiet, variant=args.variant,
                        gson_calls=args.gson_call, retrofit_gson=args.retrofit_gson, assume_minify=args.assume_minify)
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
