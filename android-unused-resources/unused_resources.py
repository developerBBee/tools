#!/usr/bin/env python3
"""
android-unused-resources: Android プロジェクトの未使用リソースを検出し、
ローカルで開ける単一 HTML（と CSV / JSON）に一覧化する静的解析ツール。

- Python 3.8+ 標準ライブラリのみで動作（追加インストール不要・ネットワーク通信なし）
- コード（R.type.name・ViewBinding・Kotlin synthetics）、AndroidManifest、Gradle を起点に、
  リソース同士の参照（@type/name・style の親）をたどって、到達できないリソースを未使用とする
- 「未使用のリソースからのみ参照」「テストからのみ参照」「getIdentifier による動的参照の可能性」
  「tools:keep などの除外指定」を区別する
- ビルドバリアントごとに判定してから合わせる（android-common/android_variants.py を使う）
  - バリアントに含まれるソースセットだけを起点にし、フレーバーなどで上書きされた宣言の参照は数えない
  - どのバリアントでも使われないものだけを「未使用」とし、一部のバリアントで使われるものはそのバリアントを示す
  - どのバリアントにも含まれない場所（src/old など）からの参照だけで使われているものは別の区分にする

使い方:
    python3 unused_resources.py <プロジェクトのルート> [-o 出力.html] [--csv 出力.csv]
                                [--json 出力.json] [--keep 'string/com_facebook_*'] [--variant freeDebug] ...
    python3 unused_resources.py <プロジェクトのルート> --list-variants
"""
import argparse
import csv
import datetime
import fnmatch
import itertools
import json
import os
import re
import sys
import time
from collections import Counter, OrderedDict, defaultdict, deque
from xml.parsers import expat

TOOL_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(TOOL_DIR, os.pardir, "android-common"))
try:
    import android_variants as av  # noqa: E402
except ImportError:
    raise SystemExit("android-common/android_variants.py が見つかりません。"
                     "このツールは android-common と同じ階層に置いて実行してください。")
TEMPLATE_PATH = os.path.join(TOOL_DIR, "template.html")
DATA_MARKER = "/*__UNUSED_DATA__*/null"

ALWAYS_SKIP_DIRS = {".git", ".gradle", ".idea", ".kotlin", ".cxx", ".externalNativeBuild",
                    "node_modules", ".svn", ".hg", "__pycache__"}
OUTSIDE_SRC_SKIP_DIRS = {"build", "out", "generated", "intermediates"}

# res/ 直下のフォルダ名（修飾子を除いた部分）→ リソースの種類
FILE_RES_TYPES = {"anim", "animator", "color", "drawable", "font", "interpolator", "layout",
                  "menu", "mipmap", "navigation", "raw", "transition", "xml"}
# values/*.xml の要素名 → リソースの種類
VALUE_TAGS = {"string": "string", "string-array": "array", "integer-array": "array", "array": "array",
              "plurals": "plurals", "color": "color", "dimen": "dimen", "style": "style",
              "integer": "integer", "bool": "bool", "fraction": "fraction", "drawable": "drawable"}
# 追跡するリソースの種類（id・attr・styleable は対象外）
TRACKED_TYPES = FILE_RES_TYPES | set(VALUE_TAGS.values())

STATUSES = OrderedDict([
    ("unused", "未使用"),
    ("indirect", "使われない定義からのみ参照"),
    ("unknown", "ビルド外からのみ参照"),
    ("test", "テストからのみ参照"),
    ("dynamic", "動的参照の可能性"),
    ("other", "ほかのバリアントで使用"),
    ("kept", "除外指定"),
    ("used", "使用中"),
])
# 定義場所の注記
LOC_NOTES = OrderedDict([
    ("shadowed", "上書きされて使われない定義"),
    ("inactive", "どのバリアントにも含まれない場所の定義"),
])

XML_COMMENT_RE = re.compile(r"<!--.*?-->", re.DOTALL)
XML_REF_RE = re.compile(r"(?<![\w@?])@([a-z]+)/([A-Za-z0-9_.]+)")
R_REF_RE = re.compile(r"\bR\s*\.\s*([a-z]+)\s*\.\s*(\w+)")
R_ALIAS_IMPORT_RE = re.compile(r"^[ \t]*import[ \t]+[\w.]*\bR[ \t]+as[ \t]+(\w+)", re.MULTILINE)
BINDING_RE = re.compile(r"\b([A-Z]\w*Binding)\b")
SYNTHETIC_RE = re.compile(r"\bkotlinx\.android\.synthetic\.\w+\.(\w+)")
GET_IDENTIFIER_RE = re.compile(r"\bgetIdentifier\s*\(")
TOOLS_IGNORE_RE = re.compile(r"""tools:ignore\s*=\s*["']([^"']*)["']""")
TOOLS_KEEP_RE = re.compile(r"""tools:keep\s*=\s*["']([^"']*)["']""")
DATA_CLASS_RE = re.compile(r"""<data\b[^>]*\bclass\s*=\s*["']([\w.]+)["']""")
ROOT_TAG_RE = re.compile(r"<(?![?!])[^>]*>", re.DOTALL)


def norm(name):
    """style の Theme.App と R.style.Theme_App を同じものとして扱うためのキー。"""
    return name.replace(".", "_").replace(":", "_")


def key_of(rtype, name):
    return rtype + "/" + norm(name)


def ignores_unused(attr_value):
    ids = {s.strip() for s in attr_value.split(",")}
    return "UnusedResources" in ids or "all" in ids


# ---------------------------------------------------------------------------
# Kotlin / Java の前処理: コメントを空白化し、文字列リテラルの中身を空白化して取り出す
# ---------------------------------------------------------------------------
def _blank(s):
    return "".join("\n" if ch == "\n" else " " for ch in s)


def strip_code(src, kotlin):
    """(コメントと文字列を空白化した本文, 文字列リテラルの中身のリスト) を返す。位置は保持する。"""
    out, literals = [], []
    i, n = 0, len(src)
    while i < n:
        c = src[i]
        nx = src[i + 1] if i + 1 < n else ""
        if c == "/" and nx == "/":
            j = src.find("\n", i)
            j = n if j < 0 else j
            out.append(" " * (j - i))
            i = j
        elif c == "/" and nx == "*":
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
            out.append(_blank(src[i:j]))
            i = j
        elif c == '"':
            raw = src.startswith('"""', i)
            delim = '"""' if raw else '"'
            j = i + len(delim)
            while j < n:
                if src.startswith(delim, j):
                    break
                if src[j] == "\\" and (not raw or not kotlin):
                    j += 2
                    continue
                if src[j] == "\n" and not raw:
                    break
                j += 1
            literals.append(src[i + len(delim):min(j, n)])
            end = min(j + len(delim), n) if src.startswith(delim, j) else min(j, n)
            out.append(_blank(src[i:end]))
            i = end
        elif c == "'":
            j = i + 1
            while j < n and src[j] != "'" and src[j] != "\n":
                j += 2 if src[j] == "\\" else 1
            j = min(j + 1, n)
            out.append(_blank(src[i:j]))
            i = j
        else:
            out.append(c)
            i += 1
    return "".join(out), literals


def line_at(text, pos):
    return text.count("\n", 0, pos) + 1


def layout_binding_name(layout):
    """activity_main → ActivityMainBinding"""
    return "".join(p[:1].upper() + p[1:] for p in layout.split("_") if p) + "Binding"


# ---------------------------------------------------------------------------
# プロジェクト走査
# ---------------------------------------------------------------------------
BUILD_SET = "@build"     # build.gradle などモジュール単位のファイル（どのバリアントでも有効）


def classify(rel):
    """ファイルを (種類, 補足) に分類する。対象外なら None。"""
    parts = rel.split("/")
    name = parts[-1]
    if name.startswith("."):
        return None
    if len(parts) >= 3 and parts[-3] == "res":
        folder = parts[-2]
        base, _, qual = folder.partition("-")
        if base == "values":
            return ("values", qual) if name.endswith(".xml") else None
        if base in FILE_RES_TYPES:
            return ("resfile", (base, qual))
        return None
    if name.endswith(".kt"):
        return ("kotlin", None)
    if name.endswith(".java"):
        return ("java", None)
    if name == "AndroidManifest.xml":
        return ("manifest", None)
    if name.endswith(".gradle") or name.endswith(".gradle.kts"):
        return ("gradle", None)
    return None


def find_files(root, excludes):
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
            c = classify(rel)
            if not c or any(fnmatch.fnmatch(rel, pat) for pat in excludes):
                continue
            files.append((os.path.join(dirpath, f), rel, c[0], c[1]))
    return files


def read_text(path):
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            s = f.read()
    except OSError as e:
        print("読み込めませんでした: %s (%s)" % (path, e), file=sys.stderr)
        return ""
    if s.startswith("\ufeff"):
        s = s[1:]
    return s.replace("\r\n", "\n").replace("\r", "\n")


def xml_refs(text):
    """XML 本文（コメント除去済み）から (key, 行) を返す。"""
    for m in XML_REF_RE.finditer(text):
        rtype, name = m.group(1), m.group(2)
        if rtype in TRACKED_TYPES:
            yield key_of(rtype, name), line_at(text, m.start())


def root_tag(text):
    m = ROOT_TAG_RE.search(text)
    return m.group(0) if m else ""


# ---------------------------------------------------------------------------
# 解析
# ---------------------------------------------------------------------------
class Model:
    def __init__(self):
        self.res = OrderedDict()            # key → リソース情報
        self.decls = []                     # 宣言（定義場所）ごとの情報: {"k", "c", "q", "refs", "res"}
        self.files = []                     # 出力用のファイル表
        self.file_index = {}
        # ソースセットの単位（コンテキスト）: (モジュールの相対ディレクトリ, ソースセット名)
        # ソースセット名が "?<ディレクトリ名>" のものは、どのバリアントのソースセットにも属さない場所
        self.ctxs = []
        self.ctx_index = {}
        self.roots = {"main": defaultdict(list), "test": defaultdict(list), "dynamic": defaultdict(list)}
        self.root_ctx = {"main": defaultdict(set), "test": defaultdict(set)}  # key → コンテキスト（省略なし）
        self.warnings = []
        self.keep_patterns = []             # (glob, 出典)
        self.binding_names = set()          # コードに出てくる *Binding
        self.binding_refs = defaultdict(list)
        self.literals = set()
        self.dynamic_sites = []             # getIdentifier の呼び出し箇所

    def ctx_id(self, module, set_name):
        key = (module, set_name)
        if key not in self.ctx_index:
            self.ctx_index[key] = len(self.ctxs)
            self.ctxs.append(key)
        return self.ctx_index[key]

    def file_id(self, rel, info):
        if rel not in self.file_index:
            self.file_index[rel] = len(self.files)
            f = {"p": rel, "m": info["m"], "s": info["s"], "c": info["c"]}
            if info["u"]:
                f["u"] = 1
            self.files.append(f)
        return self.file_index[rel]

    def declare(self, rtype, name, fid, line, qual, size, extra=None):
        """宣言を登録して、宣言の情報（"res" にリソース情報）を返す。"""
        key = key_of(rtype, name)
        r = self.res.get(key)
        if r is None:
            r = {"key": key, "t": rtype, "n": name, "locs": [], "decls": [], "keep": None,
                 "parent": None, "explicitParent": False, "dataClass": None}
            self.res[key] = r
        r["locs"].append([fid, line, qual, size])
        d = {"k": key, "c": self.files[fid]["c"], "q": qual, "refs": set(), "res": r}
        r["decls"].append(len(self.decls))
        self.decls.append(d)
        if extra:
            for k, v in extra.items():
                if v is not None and r.get(k) in (None, False):
                    r[k] = v
        return d

    def add_root(self, kind, key, fid, line):
        if kind in self.root_ctx:
            self.root_ctx[kind][key].add(self.files[fid]["c"])
        lst = self.roots[kind][key]
        if len(lst) < 20:
            lst.append([fid, line])
        elif len(lst) == 20:
            lst.append(None)  # 21 件目以降は省略した印


def parse_values(model, text, fid, qual, test_set):
    """values/*.xml を expat で解析し、宣言と参照を登録する。"""
    stack = []        # 現在の宣言（depth 2 の要素）
    state = {"depth": 0, "file_ignore": False, "decl": None, "text": []}
    parser = expat.ParserCreate()

    def start(tag, attrs):
        state["depth"] += 1
        d = state["depth"]
        if d == 1:
            if ignores_unused(attrs.get("tools:ignore", "")):
                state["file_ignore"] = True
            return
        if d == 2:
            rtype = VALUE_TAGS.get(tag)
            if tag == "item":
                rtype = attrs.get("type")
            name = attrs.get("name")
            if rtype in TRACKED_TYPES and name and not test_set:
                ignore = state["file_ignore"] or ignores_unused(attrs.get("tools:ignore", ""))
                parent = attrs.get("parent")
                decl = model.declare(rtype, name, fid, parser.CurrentLineNumber, qual, 0)
                r = decl["res"]
                if ignore and not r["keep"]:
                    r["keep"] = "tools:ignore"
                if rtype == "style" and parent is not None:
                    r["explicitParent"] = True
                    p = parent.strip()
                    if p.startswith("@style/"):
                        p = p[len("@style/"):]
                    if p and not p.startswith("@android:") and not p.startswith("android:") and not p.startswith("@*android:"):
                        decl["refs"].add(key_of("style", p))
                state["decl"] = decl
            else:
                state["decl"] = None
            stack.append(state["decl"])
        # 属性値の中の参照
        for k, v in attrs.items():
            if k in ("name", "parent", "type", "tools:ignore"):
                continue
            for key, _ in xml_refs(v):
                target(key, parser.CurrentLineNumber)

    def target(key, line):
        decl = state["decl"] if state["depth"] >= 2 else None
        if test_set:
            model.add_root("test", key, fid, line)
        elif decl is not None:
            decl["refs"].add(key)
        else:
            model.add_root("main", key, fid, line)  # 宣言の外の参照（念のため起点扱い）

    def end(tag):
        if state["depth"] >= 2 and state["text"]:
            body = "".join(state["text"])
            for key, _ in xml_refs(body):
                target(key, parser.CurrentLineNumber)
            state["text"] = []
        if state["depth"] == 2:
            stack.pop()
            state["decl"] = None
        state["depth"] -= 1

    def chars(data):
        if state["depth"] >= 2:
            state["text"].append(data)

    parser.StartElementHandler = start
    parser.EndElementHandler = end
    parser.CharacterDataHandler = chars
    try:
        parser.Parse(text, True)
        return True
    except expat.ExpatError:
        return False


def file_info(rel, kind, index, modules, model, module_labels):
    """ファイルのモジュール・ソースセット・テストかどうか。"""
    loc = index.classify(rel)
    mod = loc.module
    label = av.module_label(modules, mod)
    if label not in module_labels:
        module_labels.append(label)
    if kind == "gradle":
        set_name, unknown = BUILD_SET, False
    elif loc.registered:
        set_name, unknown = loc.source_set, False
    else:
        set_name, unknown = "?" + (loc.dir_name or ""), True
    return {"m": module_labels.index(label), "s": loc.label if kind != "gradle" else "",
            "c": model.ctx_id(mod, set_name), "u": unknown,
            "test": kind != "gradle" and loc.is_test}


def scan_project(root, excludes, keep_globs, verbose=True, variant=None):
    t0 = time.time()
    modules = av.find_modules(root, excludes)
    index = av.SourceSetIndex(root, modules)
    files = find_files(root, excludes)
    module_labels = []
    model = Model()
    for mod in modules.values():
        model.warnings += mod.warnings
    for g in keep_globs:
        model.keep_patterns.append((g, "--keep"))
    code_files = []
    counts = Counter()

    for path, rel, kind, extra in files:
        info = file_info(rel, kind, index, modules, model, module_labels)
        test_set = info["test"]
        counts[kind] += 1

        if kind == "resfile":
            rtype, qual = extra
            fname = rel.rsplit("/", 1)[-1]
            name = fname.split(".", 1)[0]
            fid = model.file_id(rel, info)
            text = ""
            if fname.endswith(".xml"):
                text = XML_COMMENT_RE.sub(lambda m: _blank(m.group(0)), read_text(path))
            if test_set:
                for key, line in xml_refs(text):
                    model.add_root("test", key, fid, line)
                continue
            try:
                size = os.path.getsize(path)
            except OSError:
                size = 0
            decl = model.declare(rtype, name, fid, 1, qual, size)
            r = decl["res"]
            if text:
                root_el = root_tag(text)
                m = TOOLS_IGNORE_RE.search(root_el)
                if m and ignores_unused(m.group(1)) and not r["keep"]:
                    r["keep"] = "tools:ignore"
                km = TOOLS_KEEP_RE.search(text)
                if km:
                    for g in km.group(1).split(","):
                        g = g.strip()
                        if g.startswith("@"):
                            model.keep_patterns.append((g[1:], "tools:keep（%s）" % rel))
                    if rtype == "raw":
                        r["keep"] = r["keep"] or "keep ファイル"
                if rtype == "layout":
                    dm = DATA_CLASS_RE.search(text)
                    if dm:
                        r["dataClass"] = dm.group(1).rsplit(".", 1)[-1]
                for key, _ in xml_refs(text):
                    decl["refs"].add(key)

        elif kind == "values":
            fid = model.file_id(rel, info)
            text = read_text(path)
            if not parse_values(model, text, fid, extra, test_set):
                model.warnings.append("XML として読めないため、参照をすべて起点として扱いました: %s" % rel)
                cleaned = XML_COMMENT_RE.sub(lambda m: _blank(m.group(0)), text)
                for key, line in xml_refs(cleaned):
                    model.add_root("test" if test_set else "main", key, fid, line)

        elif kind in ("manifest", "gradle"):
            text = read_text(path)
            if kind == "manifest":
                text = XML_COMMENT_RE.sub(lambda m: _blank(m.group(0)), text)
            refs = list(xml_refs(text))
            if refs:
                fid = model.file_id(rel, info)
                for key, line in refs:
                    model.add_root("test" if test_set else "main", key, fid, line)

        else:  # kotlin / java
            code_files.append((path, rel, kind, info))

    # コード: R.type.name / ViewBinding / synthetics / getIdentifier
    for path, rel, kind, info in code_files:
        src = read_text(path)
        clean, literals = strip_code(src, kind == "kotlin")
        root_kind = "test" if info["test"] else "main"
        hits = []
        aliases = set(R_ALIAS_IMPORT_RE.findall(clean))
        for m in R_REF_RE.finditer(clean):
            if clean[max(0, m.start() - 8):m.start()] == "android.":
                continue
            hits.append((m.group(1), m.group(2), m.start()))
        if aliases:
            alias_re = re.compile(r"\b(?:%s)\s*\.\s*([a-z]+)\s*\.\s*(\w+)" % "|".join(map(re.escape, aliases)))
            for m in alias_re.finditer(clean):
                hits.append((m.group(1), m.group(2), m.start()))
        for m in SYNTHETIC_RE.finditer(clean):
            hits.append(("layout", m.group(1), m.start()))
        bindings = [(m.group(1), m.start()) for m in BINDING_RE.finditer(clean)]
        dyn = [m.start() for m in GET_IDENTIFIER_RE.finditer(clean)]
        if not (hits or bindings or dyn or literals):
            continue
        fid = None

        def fid_():
            return model.file_id(rel, info)

        for rtype, name, pos in hits:
            if rtype in TRACKED_TYPES:
                fid = fid if fid is not None else fid_()
                model.add_root(root_kind, key_of(rtype, name), fid, line_at(clean, pos))
        for name, pos in bindings:
            fid = fid if fid is not None else fid_()
            model.binding_names.add(name)
            refs = model.binding_refs[name]
            refs.append((root_kind, fid, line_at(clean, pos)))
        for pos in dyn:
            fid = fid if fid is not None else fid_()
            model.dynamic_sites.append([fid, line_at(clean, pos)])
        for lit in literals:
            if "\n" in lit or len(lit) > 100:
                continue
            model.literals.add(lit)

    # ViewBinding / DataBinding のクラス名 → レイアウト
    for r in model.res.values():
        if r["t"] != "layout":
            continue
        for bname in {layout_binding_name(r["n"]), r.get("dataClass")}:
            if bname and bname in model.binding_names:
                for root_kind, fid, line in model.binding_refs[bname]:
                    model.add_root(root_kind, r["key"], fid, line)

    # 動的参照: getIdentifier があるときだけ、コード中の文字列と名前が一致するリソースを候補にする
    if model.dynamic_sites:
        exact, prefixes = set(), set()
        for lit in model.literals:
            head = lit.split("$", 1)[0] if "$" in lit else lit
            if "$" in lit or lit.endswith("_"):
                if len(head) >= 3:
                    prefixes.add(head)
            elif re.fullmatch(r"[A-Za-z0-9_.]+", lit):
                exact.add(lit)
        for r in model.res.values():
            n = r["n"]
            if n in exact or norm(n) in exact or any(n.startswith(p) for p in prefixes):
                for site in model.dynamic_sites[:5]:
                    model.add_root("dynamic", r["key"], site[0], site[1])

    # 除外指定（tools:keep / --keep）
    for r in model.res.values():
        if r["keep"]:
            continue
        ident = r["t"] + "/" + r["n"]
        for pat, source in model.keep_patterns:
            if fnmatch.fnmatchcase(ident, pat) or fnmatch.fnmatchcase(r["key"], pat):
                r["keep"] = source
                break

    # style の暗黙の親（Theme.App.Dark → Theme.App）。同じ名前のすべての宣言に付ける
    for r in model.res.values():
        if r["t"] == "style" and not r["explicitParent"] and "." in r["n"]:
            parent = key_of("style", r["n"].rsplit(".", 1)[0])
            for di in r["decls"]:
                model.decls[di]["refs"].add(parent)

    variants = plan_variants(modules, model, variant)
    data = build_result(model, module_labels, counts, t0, root, variants, variant)
    if verbose:
        st = Counter(x["s"] for x in data["resources"])
        print("リソース: %d 件（%s）" % (len(data["resources"]), " / ".join(
            "%s %d" % (STATUSES[s], st[s]) for s in STATUSES if st[s])), file=sys.stderr)
    return data


# ---------------------------------------------------------------------------
# バリアントごとの判定
# ---------------------------------------------------------------------------
def plan_variants(modules, model, selected):
    """[(バリアント名, (フレーバー, ...), ビルドタイプ, 本番のコンテキスト → 優先度, テストのコンテキストの集合)]。

    バリアントを読み取れないときは、登録されているソースセットをすべて有効にした 1 つの仮のバリアントにする。"""
    names = av.project_variants(modules)
    if selected and selected not in names:
        raise av.VariantError("バリアント %s が見つかりません。--list-variants で一覧を確認してください。"
                              "\n見つかったバリアント: %s" % (selected, ", ".join(names) or "(なし)"))
    out = []
    notes = []
    for name, (_, flavors, bt) in names.items():
        plan = av.plan_variant(modules, name)
        for mv in plan.values():
            for n in mv.notes:
                if n not in notes:
                    notes.append(n)
        sets = av.active_source_sets(modules, plan)
        prod, test = {}, set()
        for cid, (mrel, set_name) in enumerate(model.ctxs):
            if set_name == BUILD_SET:
                prod[cid] = -1
            elif mrel in sets and set_name:
                if set_name in sets[mrel]["main"]:
                    prod[cid] = sets[mrel]["main"].index(set_name)
                elif any(set_name in sets[mrel][k] for k in ("test", "androidTest", "testFixtures")):
                    test.add(cid)
        out.append((name, flavors, bt, prod, test))
    for n in notes:
        model.warnings.append("バリアントの対応を決められません: " + n)
    if not out:
        prod, test = {}, set()
        for cid, (mrel, set_name) in enumerate(model.ctxs):
            if set_name and not set_name.startswith("?"):
                if av.is_test_source_set(set_name):
                    test.add(cid)
                else:
                    prod[cid] = 0
        out.append(("(すべて)", (), None, prod, test))
        if model.ctxs:
            model.warnings.append("ビルドバリアントを読み取れなかったため、すべてのソースセットをまとめて判定しました")
    return out


def reach(seeds, refs_of, extra=None):
    seen = set(seeds)
    q = deque(seen)
    while q:
        key = q.popleft()
        for src in (refs_of, extra):
            if src is None:
                continue
            for k in src.get(key, ()):
                if k not in seen:
                    seen.add(k)
                    q.append(k)
    return seen


def judge(model, variants):
    """バリアントごとに、使われているリソースを求める。

    戻り値: {
      "used": {key: [バリアントの添字]},  本番のコードなどから到達できるバリアント
      "test": set, テストを含めると到達できる（どれかのバリアントで）
      "unknown": set, どのバリアントにも入らない場所からの参照を含めると到達できる
      "dynamic": set, getIdentifier の候補を含めると到達できる
      "active": set（宣言の添字）, どれかのバリアントに含まれる宣言
      "winner": set（宣言の添字）, どれかのバリアントで上書きされずに使われる宣言
      "inactive_ctx": set, どのバリアントにも含まれないコンテキスト
    }"""
    decls = model.decls
    keep = {r["key"] for r in model.res.values() if r["keep"]}
    active_ctx = set()
    for _, _, _, prod, test in variants:
        active_ctx |= set(prod) | test
    inactive_ctx = {c for c in range(len(model.ctxs)) if c not in active_ctx}
    test_like = {c for c in inactive_ctx if av.looks_like_test_dir(model.ctxs[c][1].lstrip("?"))}
    inactive_refs = defaultdict(set)
    for d in decls:
        if d["c"] in inactive_ctx:
            inactive_refs[d["k"]] |= d["refs"]

    def roots_in(kind, ctxs):
        return {k for k, cs in model.root_ctx[kind].items() if not cs.isdisjoint(ctxs)}

    unknown_seeds = roots_in("main", inactive_ctx - test_like)
    global_test_seeds = roots_in("test", inactive_ctx) | roots_in("main", test_like)

    used = defaultdict(list)
    test_any, unknown_any = set(), set()
    active, winner = set(), set()
    union_refs = defaultdict(set)
    cache = {}
    for vi, (_, _, _, prod, test) in enumerate(variants):
        ck = (frozenset(prod.items()), frozenset(test))
        if ck not in cache:
            groups = defaultdict(list)
            for di, d in enumerate(decls):
                p = prod.get(d["c"])
                if p is not None:
                    groups[(d["k"], d["q"], model.ctxs[d["c"]][0])].append((p, di))
            win = set()
            for lst in groups.values():
                mx = max(p for p, _ in lst)
                win.update(di for p, di in lst if p == mx)
                active.update(di for _, di in lst)
            refs = defaultdict(set)
            for di in win:
                refs[decls[di]["k"]] |= decls[di]["refs"]
            winner |= win
            for k, v in refs.items():
                union_refs[k] |= v
            prod_seeds = roots_in("main", prod) | keep
            u = reach(prod_seeds, refs)
            t = reach(prod_seeds | roots_in("test", test) | roots_in("main", test) | global_test_seeds, refs)
            x = reach(prod_seeds | unknown_seeds, refs, inactive_refs)
            cache[ck] = (u, t, x)
        u, t, x = cache[ck]
        for k in u:
            used[k].append(vi)
        test_any |= t
        unknown_any |= x
    dyn_seeds = set(model.roots["dynamic"])
    dynamic = set()
    if dyn_seeds:
        all_seeds = set(used) | test_any | unknown_any | dyn_seeds
        dynamic = reach(all_seeds, union_refs, inactive_refs)
    return {"used": used, "test": test_any, "unknown": unknown_any, "dynamic": dynamic,
            "active": active, "winner": winner, "inactive_ctx": inactive_ctx}


def describe_variants(indices, variants):
    """バリアントの添字の集合を、「free × debug」のような短い説明にする（すべてなら ""）。"""
    idx = sorted(set(indices))
    if not idx or len(idx) == len(variants):
        return ""
    rows = [tuple(variants[i][1]) + ((variants[i][2],) if variants[i][2] else ()) for i in range(len(variants))]
    width = len(rows[0])
    if all(len(r) == width for r in rows) and width:
        chosen = {rows[i] for i in idx}
        per_pos = [sorted({r[p] for r in chosen}, key=lambda v: [x[p] for x in rows].index(v)) for p in range(width)]
        combos = set(itertools.product(*per_pos))
        all_rows = set(rows)
        if combos & all_rows == chosen:
            parts = []
            for p in range(width):
                every = {r[p] for r in rows}
                if set(per_pos[p]) != every:
                    parts.append("/".join(per_pos[p]))
            if parts:
                return " × ".join(parts)
    names = [variants[i][0] for i in idx]
    return ", ".join(names[:4]) + ("ほか %d 個" % (len(names) - 4) if len(names) > 4 else "")


def build_result(model, modules, counts, t0, root, variants, selected=None):
    j = judge(model, variants)
    sel = next((i for i, v in enumerate(variants) if v[0] == selected), None) if selected else None
    incoming = defaultdict(set)
    for d in model.decls:
        for k in d["refs"]:
            if k in model.res and k != d["k"]:
                incoming[k].add(d["k"])

    keys = list(model.res.keys())
    index = {k: i for i, k in enumerate(keys)}
    out = []
    shadowed = inactive = 0
    for key in keys:
        r = model.res[key]
        uv = j["used"].get(key, [])
        if r["keep"]:
            s0 = "kept"
        elif key in j["unknown"]:
            s0 = "unknown"
        elif key in j["test"]:
            s0 = "test"
        elif key in j["dynamic"]:
            s0 = "dynamic"
        elif incoming[key]:
            s0 = "indirect"
        else:
            s0 = "unused"
        if r["keep"]:
            status = "kept"
        elif uv and (sel is None or sel in uv):
            status = "used"
        elif uv:
            status = "other"
        else:
            status = s0
        locs = []
        for loc, di in zip(r["locs"], r["decls"]):
            d = model.decls[di]
            note = ""
            if di not in j["active"]:
                note = "inactive"
                inactive += 1
            elif di not in j["winner"]:
                note = "shadowed"
                shadowed += 1
            locs.append(loc + [note])
        refs = set()
        for di in r["decls"]:
            refs |= model.decls[di]["refs"]
        refs_from = {kind: model.roots[kind].get(key, []) for kind in ("main", "test", "dynamic")}
        out.append({
            "t": r["t"], "n": r["n"], "s": status, "s0": s0, "keep": r["keep"],
            "uv": uv, "pv": describe_variants(uv, variants) if uv else "",
            "locs": sorted(locs, key=lambda l: (l[2] != "", model.files[l[0]]["s"] != "main",
                                                 model.files[l[0]]["p"], l[1])),
            "refs": sorted(index[k] for k in refs if k in index and k != key),
            "inc": sorted(index[k] for k in incoming[key]),
            "code": {k: v for k, v in refs_from.items() if v},
        })
    unknown_dirs = OrderedDict()
    for f in model.files:
        if f.get("u") or f["c"] in j["inactive_ctx"]:
            mrel, set_name = model.ctxs[f["c"]]
            if set_name == BUILD_SET:
                continue
            if set_name.startswith("?"):
                head = "/".join(x for x in (mrel, "src/" + set_name[1:] if set_name[1:] else "") if x)
                head = head or os.path.dirname(f["p"]) or "."
            else:
                head = "%s のソースセット %s" % (modules[f["m"]], set_name)
            unknown_dirs[head] = unknown_dirs.get(head, 0) + 1
    if unknown_dirs:
        model.warnings.append(
            "どのバリアントにも含まれない場所: %s。ここからの参照だけで使われているリソースは"
            "「%s」に分けています" % ("、".join("%s（%d ファイル）" % kv for kv in unknown_dirs.items()),
                                  STATUSES["unknown"]))
    return {
        "meta": {
            "tool": "android-unused-resources",
            "title": os.path.basename(os.path.abspath(root).rstrip(os.sep)) or root,
            "generated": datetime.datetime.now().strftime("%Y-%m-%d %H:%M"),
            "scanned": dict(counts),
            "elapsed": round(time.time() - t0, 2),
            "dynamicSites": model.dynamic_sites[:50],
            "keepPatterns": [[p, s] for p, s in model.keep_patterns],
            "variants": [v[0] for v in variants],
            "variant": selected,
            "unknownDirs": [[k, v] for k, v in unknown_dirs.items()],
            "shadowed": shadowed,
            "inactive": inactive,
            "warnings": model.warnings,
        },
        "statuses": [{"id": k, "label": v} for k, v in STATUSES.items()],
        "locNotes": LOC_NOTES,
        "modules": modules,
        "files": model.files,
        "resources": out,
    }


# ---------------------------------------------------------------------------
# 出力
# ---------------------------------------------------------------------------
def total_size(r):
    return sum(l[3] for l in r["locs"])


def readable(data, statuses=None):
    files, modules = data["files"], data["modules"]
    for r in data["resources"]:
        if statuses and r["s"] not in statuses:
            continue
        for fid, line, qual, size, note in r["locs"]:
            f = files[fid]
            yield OrderedDict([
                ("status", STATUSES[r["s"]]), ("type", r["t"]), ("name", r["n"]),
                ("module", modules[f["m"]]), ("sourceSet", f["s"]), ("qualifier", qual),
                ("file", f["p"]), ("line", line), ("bytes", size), ("keep", r["keep"] or ""),
                ("usedIn", used_in_label(r)), ("note", LOC_NOTES.get(note, "")),
            ])


def used_in_label(r):
    """使われているバリアントの説明（すべてのバリアントなら「すべて」、使われていなければ空）。"""
    if not r["uv"]:
        return ""
    return (r["pv"] + " のみ") if r["pv"] else "すべて"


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


CSV_HEADER = ["status", "type", "name", "module", "sourceSet", "qualifier", "file", "line", "bytes", "keep",
              "usedIn", "note"]
CANDIDATES = ("unused", "indirect", "unknown", "test", "dynamic")


def write_csv(data, out_path, all_statuses):
    statuses = None if all_statuses else set(CANDIDATES)
    with open(out_path, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(CSV_HEADER)
        for row in readable(data, statuses):
            w.writerow(list(row.values()))


def write_json(data, out_path):
    res = data["resources"]
    out = OrderedDict([
        ("meta", data["meta"]),
        ("resources", [OrderedDict([
            ("type", r["t"]), ("name", r["n"]), ("status", r["s"]), ("keep", r["keep"]),
            ("bytes", total_size(r)),
            ("usedInVariants", [data["meta"]["variants"][i] for i in r["uv"]]),
            ("usedIn", used_in_label(r)),
            ("locations", [OrderedDict([("file", data["files"][l[0]]["p"]), ("line", l[1]), ("qualifier", l[2]),
                                        ("bytes", l[3]), ("sourceSet", data["files"][l[0]]["s"]),
                                        ("note", l[4])])
                           for l in r["locs"]]),
            ("references", ["%s/%s" % (res[i]["t"], res[i]["n"]) for i in r["refs"]]),
            ("referencedByResources", ["%s/%s" % (res[i]["t"], res[i]["n"]) for i in r["inc"]]),
        ]) for r in res]),
    ])
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)


def human_size(n):
    for unit in ("B", "KB", "MB"):
        if n < 1024 or unit == "MB":
            return ("%d %s" % (n, unit)) if unit == "B" else ("%.1f %s" % (n, unit))
        n /= 1024.0


def print_summary(data, out=None):
    out = out or sys.stderr
    res = data["resources"]
    by_status = Counter(r["s"] for r in res)
    print("", file=out)
    meta = data["meta"]
    nv = len(meta["variants"])
    if meta["variant"]:
        print("バリアント: %s を基準に判定（全 %d 個のバリアントで使われているかも調べています）"
              % (meta["variant"], nv), file=out)
    else:
        print("バリアント: %d 個をそれぞれ判定して合わせました（--variant で 1 つを基準にできます）" % nv, file=out)
    print("状態別: " + " / ".join("%s %d" % (STATUSES[s], by_status[s]) for s in STATUSES if by_status[s] or
                                  s not in ("other", "unknown")), file=out)
    partial = sum(1 for r in res if r["s"] == "used" and r["pv"])
    if partial:
        print("一部のバリアントでだけ使われているリソース: %d 件（HTML の「使用中」で確認できます）" % partial, file=out)
    if meta["shadowed"]:
        print("上書きされて使われない定義: %d 箇所" % meta["shadowed"], file=out)
    unused = [r for r in res if r["s"] in ("unused", "indirect")]
    if unused:
        print("未使用（未使用のリソースからのみ参照を含む）の種類別:", file=out)
        by_type = Counter(r["t"] for r in unused)
        size_by_type = Counter()
        for r in unused:
            size_by_type[r["t"]] += total_size(r)
        for t, n in by_type.most_common():
            extra = "（%s）" % human_size(size_by_type[t]) if size_by_type[t] else ""
            print("  %-12s %5d%s" % (t, n, extra), file=out)
        print("  削除できるファイルの合計: %s" % human_size(sum(size_by_type.values())), file=out)
    if data["meta"]["dynamicSites"]:
        print("getIdentifier による動的参照が %d 箇所あります（「動的参照の可能性」を確認してください）"
              % len(data["meta"]["dynamicSites"]), file=out)
    for w in data["meta"]["warnings"]:
        print("警告: " + w, file=out)


def main(argv=None):
    ap = argparse.ArgumentParser(
        description="Android プロジェクトの未使用リソースを検出し、HTML / CSV / JSON で出力します。")
    ap.add_argument("project", help="Android プロジェクトのルートディレクトリ")
    ap.add_argument("-o", "--output", default="unused-resources.html",
                    help="出力 HTML（既定: unused-resources.html）")
    ap.add_argument("--csv", help="未使用の候補を CSV でも出力する場合のパス（定義場所ごとに 1 行）")
    ap.add_argument("--csv-all", action="store_true", help="CSV に使用中・除外指定のリソースも含める")
    ap.add_argument("--json", help="全リソースの判定結果を JSON でも出力する場合のパス")
    ap.add_argument("--keep", action="append", default=[], metavar="GLOB",
                    help="未使用と判定しないリソース（種類/名前 の glob）。複数指定可。例: 'string/com_facebook_*'")
    ap.add_argument("--exclude", action="append", default=[], metavar="GLOB",
                    help="除外するパス（ルートからの相対, glob）。複数指定可。例: '*/legacy/*'")
    ap.add_argument("--variant", metavar="NAME",
                    help="このビルドバリアントで使われているかを基準に判定する（例: freeProdRelease）。"
                         "ほかのバリアントでだけ使われているものは「%s」になる。"
                         "省略時は、すべてのバリアントを判定して合わせる" % STATUSES["other"])
    ap.add_argument("--list-variants", action="store_true", help="見つかったバリアントを表示して終了する")
    ap.add_argument("--title", help="HTML に表示するタイトル（既定: ルートディレクトリ名）")
    ap.add_argument("-q", "--quiet", action="store_true", help="進捗とサマリーの表示を抑制する")
    args = ap.parse_args(argv)

    if not os.path.isdir(args.project):
        ap.error("ディレクトリが見つかりません: %s" % args.project)
    if args.list_variants:
        for line in av.describe_variants(av.find_modules(args.project, args.exclude)):
            print(line)
        return 0
    try:
        data = scan_project(args.project, args.exclude, args.keep, verbose=not args.quiet, variant=args.variant)
    except av.VariantError as e:
        print("エラー: %s" % e, file=sys.stderr)
        return 2
    if args.title:
        data["meta"]["title"] = args.title
    write_html(data, args.output)
    outputs = [("HTML", args.output)]
    if args.csv:
        write_csv(data, args.csv, args.csv_all)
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
