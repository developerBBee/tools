#!/usr/bin/env python3
"""
android-mermaid: Android プロジェクト (Kotlin / Java) のソースから、Mermaid の設計図
（クラス図・画面遷移図・ER 図）と、Retrofit の API ドキュメント（OpenAPI 3.0 の YAML）を作る静的解析ツール。

- Python 3.8+ 標準ライブラリのみで動作（追加インストール不要）
- ネットワーク通信をしない。対象プロジェクトのファイルは読むだけ
- 正規表現ベースの軽量解析（コンパイルは不要）
- ビルドバリアントを 1 つ選び、そのバリアントに含まれるソースセットだけを解析する
- 出力は Markdown（```mermaid のブロック）と .mmd。--html で mermaid.js を埋め込んだ単一 HTML も出力する

使い方:
    python3 mermaid_diagrams.py <プロジェクトのルート> [-o 出力ディレクトリ] [--variant freeDebug]
                                [--only class,screen,er,api] [--focus クラス名 --depth 2] [--html]
    python3 mermaid_diagrams.py <プロジェクトのルート> --list-variants
"""
import argparse
import datetime
import fnmatch
import itertools
import json
import os
import re
import sys
import xml.etree.ElementTree as ET
from collections import OrderedDict, defaultdict

TOOL_DIR = os.path.dirname(os.path.abspath(__file__))
TEMPLATE_PATH = os.path.join(TOOL_DIR, "template.html")
MERMAID_JS_PATH = os.path.join(TOOL_DIR, "vendor", "mermaid.min.js")

ALWAYS_SKIP_DIRS = {".git", ".gradle", ".idea", ".kotlin", ".cxx", ".externalNativeBuild",
                    "node_modules", ".svn", ".hg", "__pycache__"}
OUTSIDE_SRC_SKIP_DIRS = {"build", "out", "generated", "intermediates"}

ALL_KINDS = ("class", "screen", "er", "api")
REPORT_FILES = ("README.md", "classes.md", "screens.md", "er.md", "api.md", "openapi.yaml", "diagrams.html")
# GitHub などの既定の Mermaid の上限（https://mermaid.js.org/config/schema-docs/config.html）
MERMAID_MAX_TEXT = 50000
MERMAID_MAX_EDGES = 500

KOTLIN_MODIFIERS = {
    "public", "private", "protected", "internal", "open", "abstract", "final", "sealed",
    "data", "inner", "enum", "annotation", "value", "inline", "override", "expect",
    "actual", "external", "lateinit", "static", "strictfp", "fun", "non-sealed", "const",
    "transient", "volatile", "synchronized", "native", "default", "suspend", "operator",
    "infix", "tailrec", "vararg", "noinline", "crossinline", "reified", "companion",
}
VISIBILITY = {"public": "+", "private": "-", "protected": "#", "internal": "~"}

DECL_RE_KT = re.compile(
    r"(?<![\w.:$@])(enum\s+class|annotation\s+class|class|interface|object)\s+([A-Za-z_]\w*)")
DECL_RE_JAVA = re.compile(
    r"(?<![\w.:$@])(@interface|enum|class|interface|record)\s+([A-Za-z_]\w*)")
COMPANION_RE = re.compile(r"(?<![\w.])companion\s+object\b(?:\s+([A-Za-z_]\w*))?")
ANNOTATION_RE = re.compile(r"@(?:\w+:)?[A-Za-z_][\w.]*(?:\s*\((?:[^()]|\([^()]*\))*\))?")
PACKAGE_RE = re.compile(r"^\s*package\s+([\w.`]+)\s*;?", re.M)
IMPORT_RE = re.compile(r"^\s*import\s+(static\s+)?([\w.`]+?)(\.\*)?(?:\s+as\s+(\w+))?\s*;?\s*$", re.M)
CHAIN_RE = re.compile(r"(?<![\w.$])[A-Za-z_]\w*(?:\s*\.\s*[A-Za-z_]\w*)*")
KT_PROP_RE = re.compile(
    r"(?<![\w.])(val|var)\s+(?:<[^>{}()]*>\s*)?(?:[\w.<>?, *]+?\.)?([A-Za-z_]\w*)")
KT_FUN_RE = re.compile(
    r"(?<![\w.])fun\s+(?!interface\b)(?:<[^>{}()]*>\s*)?(?:([\w.<>?, *]+?)\.)?([A-Za-z_]\w*)\s*\(")

JAVA_MODIFIERS = {"public", "private", "protected", "static", "final", "abstract", "synchronized",
                  "native", "transient", "volatile", "default", "strictfp", "sealed", "non-sealed"}
JAVA_STMT_WORDS = {"return", "new", "else", "throw", "case", "if", "for", "while", "do", "try",
                   "catch", "finally", "switch", "assert", "break", "continue", "package", "import"}
KEYWORDS = {
    "as", "break", "class", "continue", "do", "else", "false", "for", "fun", "if", "in",
    "interface", "is", "null", "object", "package", "return", "super", "this", "throw",
    "true", "try", "typealias", "val", "var", "when", "while", "by", "catch",
    "constructor", "field", "finally", "get", "import", "init", "set", "where", "it",
    "abstract", "assert", "boolean", "byte", "case", "char", "const", "default", "double",
    "enum", "extends", "final", "float", "implements", "instanceof", "int", "long",
    "native", "new", "private", "protected", "public", "short", "static", "switch",
    "synchronized", "throws", "transient", "void", "volatile", "record",
}


def log(msg, quiet=False):
    if not quiet:
        print(msg, file=sys.stderr)


# ---------------------------------------------------------------------------
# ファイルの読み込み（UTF-8 → CP932 → latin-1 の順に試す）
# ---------------------------------------------------------------------------
def read_text(path):
    """(テキスト, 使った文字コード) を返す。"""
    with open(path, "rb") as f:
        raw = f.read()
    for enc in ("utf-8-sig", "cp932"):
        try:
            return raw.decode(enc), ("utf-8" if enc == "utf-8-sig" else enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", "replace"), "utf-8(置換)"


# ---------------------------------------------------------------------------
# 前処理: コメント・文字列リテラルを空白化（改行と文字位置は保持）
# ---------------------------------------------------------------------------
def _blank(s):
    return "".join("\n" if ch == "\n" else " " for ch in s)


def strip_code(src, kotlin=True):
    out = []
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
            out.append(" " * len(delim))
            j = i + len(delim)
            while j < n:
                if src.startswith(delim, j):
                    out.append(" " * len(delim))
                    j += len(delim)
                    break
                ch = src[j]
                if ch == "\\" and (not raw or not kotlin):
                    out.append(_blank(src[j:j + 2]))
                    j += 2
                    continue
                if ch == "\n" and not raw:
                    break
                if kotlin and ch == "$" and src.startswith("${", j):
                    depth, k = 1, j + 2
                    while k < n and depth:
                        if src[k] == "{":
                            depth += 1
                        elif src[k] == "}":
                            depth -= 1
                        k += 1
                    inner = src[j + 2:k - 1] if depth == 0 else src[j + 2:k]
                    inner = inner.replace("{", " ").replace("}", " ").replace('"', " ")
                    out.append("  " + inner + (" " if depth == 0 else ""))
                    j = k
                    continue
                out.append("\n" if ch == "\n" else " ")
                j += 1
            i = j
        elif c == "'":
            j = i + 1
            while j < n and src[j] != "'" and src[j] != "\n":
                j += 2 if src[j] == "\\" else 1
            j = min(j + 1, n)
            out.append(_blank(src[i:j]))
            i = j
        elif c == "`" and kotlin:
            j = src.find("`", i + 1)
            if j < 0 or "\n" in src[i:j]:
                out.append(" ")
                i += 1
                continue
            out.append("_" * (j + 1 - i))
            i = j + 1
        else:
            out.append(c)
            i += 1
    return "".join(out)


def brace_match(text):
    """{ の位置 → 対応する } の位置。"""
    match, stack = {}, []
    for i, c in enumerate(text):
        if c == "{":
            stack.append(i)
        elif c == "}" and stack:
            match[stack.pop()] = i
    return match


def match_paren(text, i, open_ch="(", close_ch=")"):
    """text[i] == open_ch のとき、対応する close_ch の位置（なければ len）。"""
    depth = 0
    for j in range(i, len(text)):
        c = text[j]
        if c == open_ch:
            depth += 1
        elif c == close_ch:
            depth -= 1
            if depth == 0:
                return j
    return len(text)


def split_top(s, sep=","):
    """括弧・山括弧の外側にある sep で分割する。"""
    out, depth, cur = [], 0, []
    i = 0
    while i < len(s):
        c = s[i]
        if c in "([{<":
            depth += 1
        elif c in ")]}>":
            if not (c == ">" and i > 0 and s[i - 1] == "-"):
                depth = max(0, depth - 1)
        if c == sep and depth == 0:
            out.append("".join(cur))
            cur = []
        else:
            cur.append(c)
        i += 1
    if "".join(cur).strip():
        out.append("".join(cur))
    return out


def line_starts_of(text):
    starts = [0]
    for i, c in enumerate(text):
        if c == "\n":
            starts.append(i + 1)
    return starts


def line_at(starts, pos):
    lo, hi = 0, len(starts) - 1
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if starts[mid] <= pos:
            lo = mid
        else:
            hi = mid - 1
    return lo + 1


def string_literals(s):
    """s に含まれる文字列リテラル（"..." と '...'）の中身。"""
    out = []
    for m in re.finditer(r'"((?:[^"\\\n]|\\.)*)"|\'((?:[^\'\\\n]|\\.)*)\'', s):
        out.append(m.group(1) if m.group(1) is not None else m.group(2))
    return out


def unescape(s):
    return re.sub(r'\\(.)', lambda m: {"n": "\n", "t": "\t"}.get(m.group(1), m.group(1)), s)


# ---------------------------------------------------------------------------
# Gradle の解析（ビルドバリアントとソースセット）
# ---------------------------------------------------------------------------
GRADLE_CHILD_RE = re.compile(
    r"(?:(?:create|register|maybeCreate|getByName|named)\s*\(\s*[\"'](\w+)[\"']\s*\)|"
    r"[\"']?([A-Za-z_]\w*)[\"']?)\s*\{")


def gradle_block(text, name, start=0, end=None):
    """`name {` のブロック本体の範囲 (開始, 終了) を返す（最初の 1 つ）。"""
    end = len(text) if end is None else end
    m = re.compile(r"(?<![\w.])%s\s*\{" % re.escape(name)).search(text, start, end)
    if not m:
        return None
    ob = m.end() - 1
    cb = match_paren(text, ob, "{", "}")
    return ob + 1, min(cb, end)


def gradle_children(raw, text, start, end):
    """ブロック本体の直下にある子ブロック [(名前, 開始, 終了)]。

    KTS の create("x") の名前は text では空白になっているので raw で探し、
    コメントや文字列の中（text で空白になっている位置）は飛ばす。"""
    out = []
    i = start
    while i < end:
        m = GRADLE_CHILD_RE.search(raw, i, end)
        if not m:
            break
        if text[m.start()] != raw[m.start()] or text[m.end() - 1] != "{":
            i = m.start() + 1
            continue
        ob = m.end() - 1
        cb = match_paren(text, ob, "{", "}")
        # 直下かどうか（start から m.start() までの { } が釣り合っている）
        seg = text[start:m.start()]
        if seg.count("{") == seg.count("}"):
            name = m.group(1) or m.group(2)
            if name not in ("java", "kotlin", "res", "manifest", "assets", "if", "else"):
                out.append((name, ob + 1, cb))
            i = cb + 1
        else:
            i = m.end()
    return out


def read_statement(raw, i):
    """i から文の終わり（括弧の外の改行 or ;）までを返す。"""
    depth = 0
    j = i
    while j < len(raw):
        c = raw[j]
        if c in "([":
            depth += 1
        elif c in ")]":
            depth -= 1
            if depth < 0:
                break
        elif (c == "\n" and depth <= 0) or c == ";":
            break
        j += 1
    return raw[i:j]


def build_config_fields(raw, text, start, end):
    out = {}
    for m in re.finditer(r"buildConfigField\b", text[start:end]):
        stmt = read_statement(raw, start + m.end())
        lits = string_literals(stmt)
        if len(lits) >= 3:
            val = unescape(lits[2]).strip()
            if len(val) >= 2 and val[0] == val[-1] == '"':
                val = val[1:-1]
            out[lits[1]] = val
    return out


def clean_gradle_path(p):
    p = p.strip()
    p = re.sub(r"^\$\{?projectDir\}?/?", "", p)
    p = re.sub(r"^\$\{?project\.projectDir\}?/?", "", p)
    return p


class Module:
    def __init__(self, rel_dir):
        self.rel_dir = rel_dir                 # ルートからの相対パス（ルートは ""）
        self.name = ":" + rel_dir.replace("/", ":") if rel_dir else ":"
        self.dimensions = []
        self.flavors = OrderedDict()          # name -> {"dimension":, "fields":}
        self.build_types = OrderedDict([("debug", {}), ("release", {})])
        self.default_fields = {}
        self.namespace = None
        self.application_id = None
        # source set name -> {"java": (replace?, [dirs]), "res": ..., "manifest": path}
        self.source_sets = defaultdict(dict)
        self.warnings = []
        self.has_android = False

    def variants(self):
        dims = self.dimensions or []
        groups = []
        if self.flavors:
            if not dims:
                dims = sorted({f["dimension"] or "" for f in self.flavors.values()})
            for d in dims:
                g = [n for n, f in self.flavors.items() if (f["dimension"] or "") == d or
                     (len(dims) == 1 and not f["dimension"])]
                if g:
                    groups.append(g)
        out = []
        for combo in itertools.product(*groups) if groups else [()]:
            for bt in self.build_types:
                name = "".join([combo[0]] + [c[:1].upper() + c[1:] for c in combo[1:]]) if combo else ""
                vname = (name + bt[:1].upper() + bt[1:]) if name else bt
                out.append((vname, tuple(combo), bt))
        return out

    def source_set_names(self, flavors, build_type):
        """バリアントに含まれるソースセット（優先度の低い順）。"""
        cap = lambda x: x[:1].upper() + x[1:]
        combined = (flavors[0] + "".join(cap(f) for f in flavors[1:])) if flavors else ""
        # 1 つ目の次元のフレーバーほど優先度が高い（後ろに置く）
        names = ["main"] + list(reversed(flavors))
        if len(flavors) > 1:
            names.append(combined)
        if build_type:
            names.append(build_type)
            if combined:
                names.append(combined + cap(build_type))
        out = []
        for n in names:
            if n not in out:
                out.append(n)
        return out

    def dirs_for(self, set_name, kind):
        """ソースセットの java/kotlin, res のディレクトリ（モジュールからの相対パス）。"""
        conf = self.source_sets.get(set_name, {})
        if kind == "java":
            dirs = []
            for k in ("java", "kotlin"):
                own = ["src/%s/%s" % (set_name, k)]
                if k in conf:
                    replace, vals = conf[k]
                    own = list(vals) if replace else own + list(vals)
                dirs += [d for d in own if d not in dirs]
            return dirs
        if kind == "res":
            dirs = ["src/%s/res" % set_name]
            if "res" in conf:
                replace, vals = conf["res"]
                dirs = (vals if replace else dirs + vals)
            return dirs
        if kind == "manifest":
            return [conf.get("manifest") or "src/%s/AndroidManifest.xml" % set_name]
        return []

    def fields_for(self, flavors, build_type):
        """buildConfigField の値（build type > 1 番目の flavor > … > defaultConfig）。"""
        out = dict(self.default_fields)
        for f in reversed(flavors):
            out.update(self.flavors.get(f, {}).get("fields", {}))
        out.update(self.build_types.get(build_type, {}) or {})
        return out


def parse_gradle(module, path):
    raw, _ = read_text(path)
    text = strip_code(raw, kotlin=True)
    blk = gradle_block(text, "android")
    if not blk:
        return
    module.has_android = True
    a0, a1 = blk
    m = re.search(r"namespace\s*=?\s*[\"']([\w.]+)[\"']", raw[a0:a1])
    if m:
        module.namespace = m.group(1)
    m = re.search(r"applicationId\s*=?\s*[\"']([\w.]+)[\"']", raw[a0:a1])
    if m:
        module.application_id = m.group(1)
    for m in re.finditer(r"flavorDimensions", text[a0:a1]):
        stmt = read_statement(raw, a0 + m.end())
        for d in string_literals(stmt):
            if d not in module.dimensions:
                module.dimensions.append(d)
    dc = gradle_block(text, "defaultConfig", a0, a1)
    if dc:
        module.default_fields = build_config_fields(raw, text, *dc)
    pf = gradle_block(text, "productFlavors", a0, a1)
    if pf:
        for name, s, e in gradle_children(raw, text, *pf):
            dm = re.search(r"dimension\s*=?\s*\(?\s*[\"'](\w+)[\"']", raw[s:e])
            module.flavors[name] = {"dimension": dm.group(1) if dm else None,
                                    "fields": build_config_fields(raw, text, s, e)}
    bt = gradle_block(text, "buildTypes", a0, a1)
    if bt:
        for name, s, e in gradle_children(raw, text, *bt):
            module.build_types[name] = build_config_fields(raw, text, s, e)
    if len(module.flavors) and not module.dimensions:
        dims = {f["dimension"] for f in module.flavors.values() if f["dimension"]}
        module.dimensions = sorted(dims)
    # sourceSets
    ss = gradle_block(text, "sourceSets", a0, a1)

    def apply(set_name, kind, op, stmt):
        vals = [clean_gradle_path(v) for v in string_literals(stmt)]
        if "$" in stmt.replace("$projectDir", "").replace("${projectDir}", "") or \
                (not vals and stmt.strip()):
            module.warnings.append("%s の sourceSets.%s.%s を読み取れませんでした: %s"
                                   % (module.name, set_name, kind, stmt.strip()[:80]))
        if kind == "manifest":
            if vals:
                module.source_sets[set_name]["manifest"] = vals[0]
            return
        key = kind
        replace = op in ("=", "setSrcDirs")
        prev = module.source_sets[set_name].get(key, (False, []))
        if replace:
            module.source_sets[set_name][key] = (True, vals)
        else:
            module.source_sets[set_name][key] = (prev[0], prev[1] + vals)

    prop_re = r"(srcDirs|srcDir|srcFile|setSrcDirs)\s*(\+=|=|\(|(?=[\"'\[]))"
    # 平らな書き方: main.java.srcDirs = [...] / sourceSets.main.java.srcDir "x"
    flat = re.compile(r"(?:getByName\(\s*[\"'](\w+)[\"']\s*\)|(?<![\w.])(?:sourceSets\s*\.\s*)?(\w+))"
                      r"\s*\.\s*(java|kotlin|res|manifest)\s*\.\s*" + prop_re)
    for m in flat.finditer(raw, a0, a1):
        if text[m.start()] == " ":
            continue
        name = m.group(1) or m.group(2)
        if name == "sourceSets":
            continue
        op = "=" if m.group(5) == "=" or m.group(4) == "setSrcDirs" else "+"
        apply(name, m.group(3), op, read_statement(raw, m.end()))
    if ss:
        for name, s, e in gradle_children(raw, text, *ss):
            body_raw = raw[s:e]
            for m in re.finditer(r"(?<![\w.])(java|kotlin|res|manifest)\s*\.\s*" + prop_re, body_raw):
                if text[s + m.start()] == " ":
                    continue
                op = "=" if m.group(3) == "=" or m.group(2) == "setSrcDirs" else "+"
                apply(name, m.group(1), op, read_statement(raw, s + m.end()))
            for kind in ("java", "kotlin", "res", "manifest"):
                kb = gradle_block(text, kind, s, e)
                if not kb:
                    continue
                for m in re.finditer(r"(?<![\w.])" + prop_re, raw[kb[0]:kb[1]]):
                    if text[kb[0] + m.start()] == " ":
                        continue
                    op = "=" if m.group(2) == "=" or m.group(1) == "setSrcDirs" else "+"
                    apply(name, kind, op, read_statement(raw, kb[0] + m.end()))


def find_modules(root, excludes):
    modules = {}
    for dirpath, dirnames, filenames in os.walk(root):
        rel = os.path.relpath(dirpath, root).replace(os.sep, "/")
        rel = "" if rel == "." else rel
        dirnames[:] = sorted(d for d in dirnames if d not in ALWAYS_SKIP_DIRS and
                             d not in OUTSIDE_SRC_SKIP_DIRS and d != "src" and
                             not any(fnmatch.fnmatch((rel + "/" + d).lstrip("/"), p) for p in excludes))
        for f in ("build.gradle.kts", "build.gradle"):
            if f in filenames:
                mod = Module(rel)
                parse_gradle(mod, os.path.join(dirpath, f))
                modules[rel] = mod
                break
    if not modules:
        # Gradle のない Eclipse ADT 構成
        mod = Module("")
        mod.source_sets["main"] = {"java": (True, ["src"]), "res": (True, ["res"]),
                                   "manifest": "AndroidManifest.xml"}
        mod.has_android = True
        modules[""] = mod
    return modules


def choose_variant(modules, requested, quiet):
    """モジュールごとに (flavors, buildType) を決める。"""
    all_variants = OrderedDict()
    for mod in modules.values():
        if not mod.has_android:
            continue
        for vname, flavors, bt in mod.variants():
            all_variants.setdefault(vname, (flavors, bt))
    if requested:
        if requested not in all_variants:
            raise SystemExit("バリアント %s が見つかりません。--list-variants で一覧を確認してください。"
                             "\n見つかったバリアント: %s" % (requested, ", ".join(all_variants) or "(なし)"))
        chosen = requested
    else:
        flavored = [v for v, (f, bt) in all_variants.items() if f]
        if flavored:
            debug = [v for v in flavored if all_variants[v][1] == "debug"]
            chosen = (debug or flavored)[0]
            log("注意: --variant の指定がないため、%s を解析します（--list-variants で一覧を表示できます）"
                % chosen, quiet)
        else:
            chosen = "debug"
    req_flavors, req_bt = all_variants.get(chosen, ((), "debug"))
    per_module = {}
    for rel, mod in modules.items():
        if not mod.has_android:
            per_module[rel] = ((), None)
            continue
        # 要求されたバリアントの flavor のうち、このモジュールにあるものだけを使う
        fl = tuple(f for f in req_flavors if f in mod.flavors)
        bt = req_bt if req_bt in mod.build_types else None
        per_module[rel] = (fl, bt)
    return chosen, all_variants, per_module


def is_excluded(root, path, excludes):
    """--exclude の glob（ルートからの相対パス）に一致するか。"""
    rel = os.path.relpath(path, root).replace(os.sep, "/")
    return any(fnmatch.fnmatch(rel, p) for p in excludes)


def collect_sources(root, modules, per_module, extra_dirs, excludes):
    """[(絶対パス, 相対パス, モジュール, ソースセット)]、マニフェスト、res ディレクトリ。"""
    sources, manifests, res_dirs = [], [], []
    seen = set()

    def walk(abs_dir, mod, set_name):
        for dirpath, dirnames, filenames in os.walk(abs_dir):
            dirnames[:] = sorted(d for d in dirnames if d not in ALWAYS_SKIP_DIRS)
            for f in sorted(filenames):
                if not f.endswith((".kt", ".java")):
                    continue
                p = os.path.join(dirpath, f)
                rel = os.path.relpath(p, root).replace(os.sep, "/")
                if rel in seen or any(fnmatch.fnmatch(rel, pat) for pat in excludes):
                    continue
                seen.add(rel)
                sources.append((p, rel, mod, set_name))

    for rel_dir, mod in sorted(modules.items()):
        flavors, bt = per_module.get(rel_dir, ((), None))
        base = os.path.join(root, rel_dir) if rel_dir else root
        for set_name in mod.source_set_names(flavors, bt):
            for d in mod.dirs_for(set_name, "java"):
                p = os.path.normpath(os.path.join(base, d))
                if os.path.isdir(p):
                    walk(p, mod, set_name)
            for d in mod.dirs_for(set_name, "res"):
                p = os.path.normpath(os.path.join(base, d))
                if os.path.isdir(p) and not is_excluded(root, p, excludes):
                    res_dirs.append((p, mod, set_name))
            for d in mod.dirs_for(set_name, "manifest"):
                p = os.path.normpath(os.path.join(base, d))
                if os.path.isfile(p) and not is_excluded(root, p, excludes):
                    manifests.append((p, mod, set_name))
    for d in extra_dirs:
        p = os.path.normpath(os.path.join(root, d))
        if not os.path.isdir(p):
            log("警告: --src-dir %s が見つかりません" % d)
            continue
        walk(p, None, "(--src-dir)")
    return sources, manifests, res_dirs


# ---------------------------------------------------------------------------
# Kotlin / Java の解析
# ---------------------------------------------------------------------------
class Param:
    __slots__ = ("name", "type", "annotations", "prop", "default")

    def __init__(self, name, type_, annotations, prop=None, default=False):
        self.name = name
        self.type = type_
        self.annotations = annotations
        self.prop = prop          # Kotlin の主コンストラクタの val / var
        self.default = default


class Member:
    """プロパティ（フィールド）と関数の共通の入れ物。"""

    def __init__(self, kind, name):
        self.kind = kind          # "prop" | "fun" | "ctor"
        self.name = name
        self.type = None          # プロパティの型 / 関数の戻り値の型
        self.params = []
        self.vis = "+"
        self.modifiers = set()
        self.annotations = []     # [(名前, 引数の生テキスト)]
        self.line = 0
        self.static = False
        self.init = False         # 初期値がある
        self.getter = False       # get() だけでバッキングフィールドがない
        self.delegate = None      # by ... の中身
        self.ctor = False         # 主コンストラクタの val / var
        self.start = 0
        self.body = None          # (開始, 終了)

    def ann(self, name):
        for n, args in self.annotations:
            if n == name:
                return args if args is not None else ""
        return None


class Decl:
    def __init__(self):
        self.parent = None
        self.children = {}
        self.supers = []          # [(型名, コンストラクタ呼び出しか)]
        self.super_args = {}      # 型名 -> 型引数の文字列のリスト（Envelope<ProductDto> の ProductDto）
        self.super_args_fq = {}   # 親の fqn -> 型引数の文字列のリスト
        self.super_fqns = []
        self.ext_supers = []      # プロジェクト外の親（単純名）
        self.members = []
        self.ctor_params = None
        self.type_params = []
        self.enum_constants = []  # [(名前, アノテーション)]
        self.annotations = []
        self.modifiers = set()
        self.inject_ctor = False
        self.is_companion = False
        self.refs = {}            # 参照先 fqn -> 行

    @property
    def owner(self):
        """コンパニオンオブジェクトは外側のクラスとして扱う。"""
        return self.parent if self.is_companion and self.parent else self

    def ann(self, name):
        for n, args in self.annotations:
            if n == name:
                return args if args is not None else ""
        return None


class SourceFile:
    def __init__(self, path, rel, module, set_name):
        self.path = path
        self.rel = rel
        self.module = module
        self.set_name = set_name
        self.kotlin = path.endswith(".kt")
        self.raw = ""
        self.text = ""
        self.encoding = "utf-8"
        self.pkg = ""
        self.imports = {}         # 単純名 -> fqn
        self.star_imports = []
        self.decls = []
        self.owner_of = None      # 位置 -> decls の添字
        self.starts = []
        self.funs = []            # [(開始, 終了, decl, member)]

    def line(self, pos):
        return line_at(self.starts, pos)

    def decl_at(self, pos):
        i = self.owner_of[pos] if 0 <= pos < len(self.owner_of) else -1
        return self.decls[i] if i >= 0 else None

    def fun_at(self, pos):
        best = None
        for s, e, d, f in self.funs:
            if s <= pos <= e and (best is None or s >= best[0]):
                best = (s, e, d, f)
        return best


def find_header_end(text, i):
    """宣言名の直後 i から走査し、(本体の '{' 位置 or None, ヘッダ終端) を返す。"""
    n = len(text)
    pd = ad = 0
    last_sig = ""
    j = i
    while j < n:
        c = text[j]
        if c in "([":
            pd += 1
        elif c in ")]":
            pd = max(0, pd - 1)
        elif pd == 0:
            if c == "<":
                ad += 1
            elif c == ">" and ad > 0 and text[j - 1] != "-":
                ad -= 1
            elif c == "{":
                return j, j
            elif c in ";}":
                return None, j
            elif c == "=" and ad == 0:
                return None, j
            elif c == "\n" and ad == 0:
                k = j + 1
                while k < n and text[k] in " \t\r\n":
                    k += 1
                if k >= n:
                    return None, j
                nxt = text[k]
                word = re.match(r"\w+", text[k:k + 20])
                word = word.group(0) if word else ""
                if last_sig in ":,(<" or nxt in ":,{(." or word in (
                        "where", "constructor", "extends", "implements", "permits"):
                    j = k
                    continue
                return None, j
        if not c.isspace():
            last_sig = c
        j += 1
    return None, n


def extended_start(text, kw_start, ann_by_end):
    """宣言キーワードの前にある修飾子・アノテーションを含めた開始位置。"""
    p = kw_start
    while True:
        q = p
        while q > 0 and text[q - 1] in " \t\r\n":
            q -= 1
        if q in ann_by_end:
            p = ann_by_end[q]
            continue
        m = re.search(r"([\w-]+)$", text[max(0, q - 30):q])
        if m and m.group(1) in KOTLIN_MODIFIERS:
            p = q - len(m.group(1))
            continue
        return p


def annotations_in(sf, s, e):
    """[(名前, 引数の生テキスト or None)]。名前は use-site target を除いた最後の部分。"""
    out = []
    for m in ANNOTATION_RE.finditer(sf.text, s, e):
        full = sf.raw[m.start():m.end()]
        mm = re.match(r"@(?:\w+:)?([A-Za-z_][\w.]*)\s*(?:\((.*)\))?\s*$", full, re.S)
        if mm:
            out.append((mm.group(1).split(".")[-1], mm.group(2)))
    return out


def ann_string(args):
    """アノテーションの引数から最初の文字列（name = "x" / value = "x" / "x"）。"""
    if args is None:
        return None
    m = re.search(r'(?:\b(?:value|name|path)\s*=\s*)?"((?:[^"\\]|\\.)*)"', args)
    return unescape(m.group(1)) if m else None


def modifiers_in(text):
    t = ANNOTATION_RE.sub(" ", text)
    return {w for w in re.findall(r"[\w-]+", t) if w in KOTLIN_MODIFIERS or w in JAVA_MODIFIERS}


def read_type(s, i, stops="=;{\n,)"):
    """s[i:] から型を読む。(型, 終了位置)。"""
    n = len(s)
    while i < n and s[i] in " \t":
        i += 1
    depth = 0
    j = i
    while j < n:
        c = s[j]
        if c in "<([":
            depth += 1
        elif c in ">)]":
            if c == ">" and j > 0 and s[j - 1] == "-":
                pass  # 関数型の -> は山括弧の閉じではない
            elif depth == 0:
                break
            else:
                depth -= 1
        elif depth == 0 and c in stops:
            break
        j += 1
    t = s[i:j]
    t = re.split(r"\s+(?:by|get|set|where)\b", t)[0]
    return " ".join(t.split()), j


def ranges_top(text, s, e):
    """text[s:e] を、括弧の外のカンマで分けた範囲 [(a, b)]。"""
    out, depth, a = [], 0, s
    for i in range(s, e):
        c = text[i]
        if c in "([{<":
            depth += 1
        elif c in ")]}>":
            if not (c == ">" and text[i - 1] == "-"):
                depth = max(0, depth - 1)
        elif c == "," and depth == 0:
            out.append((a, i))
            a = i + 1
    if text[a:e].strip():
        out.append((a, e))
    return out


def parse_params(sf, s, e, kotlin):
    params = []
    for a, b in ranges_top(sf.text, s, e):
        anns = annotations_in(sf, a, b)
        t = ANNOTATION_RE.sub(lambda m: " " * len(m.group(0)), sf.text[a:b])
        default = False
        if kotlin:
            t2 = t
            if "=" in t:
                t2, default = t.split("=", 1)[0], True
            mm = re.match(r"\s*((?:[\w-]+\s+)*?)(?:(val|var)\s+)?([A-Za-z_]\w*)\s*:\s*(.+)$", t2, re.S)
            if not mm:
                continue
            mods = set(mm.group(1).split())
            p = Param(mm.group(3), " ".join(mm.group(4).split()), anns, mm.group(2), default)
            params.append((p, mods, a))
        else:
            words = t.split()
            words = [w for w in words if w not in ("final",)]
            if len(words) < 2:
                continue
            name = words[-1]
            typ = " ".join(words[:-1]).replace("...", "[]")
            params.append((Param(name, typ, anns), set(), a))
    return params


def parse_file(sf):
    sf.raw, sf.encoding = read_text(sf.path)
    sf.raw = sf.raw.replace("\r\n", "\n").replace("\r", "\n")
    sf.text = strip_code(sf.raw, sf.kotlin)
    text = sf.text
    sf.starts = line_starts_of(text)
    m = PACKAGE_RE.search(text)
    sf.pkg = m.group(1).replace("`", "") if m else ""
    for m in IMPORT_RE.finditer(text):
        fq = m.group(2).replace("`", "")
        if m.group(3):
            sf.star_imports.append(fq)
        else:
            sf.imports[m.group(4) or fq.split(".")[-1]] = fq
    bm = brace_match(text)
    ann_by_end = {}
    for m in ANNOTATION_RE.finditer(text):
        ann_by_end[m.end()] = m.start()

    decl_re = DECL_RE_KT if sf.kotlin else DECL_RE_JAVA
    found = []
    for m in decl_re.finditer(text):
        before = text[max(0, m.start() - 12):m.start()]
        companion = sf.kotlin and m.group(1) == "object" and re.search(r"companion\s+$", before)
        found.append((m.start(), m.group(1), m.group(2), m.end(), bool(companion)))
    if sf.kotlin:
        for m in COMPANION_RE.finditer(text):
            if not m.group(1):
                found.append((m.start(), "object", "Companion", m.end(), True))
    found.sort()
    for kw_start, kw, name, name_end, companion in found:
        d = Decl()
        d.file = sf
        d.name = name
        kw = " ".join(kw.split())
        d.kind = {"enum class": "enum", "annotation class": "annotation", "@interface": "annotation"}.get(kw, kw)
        d.kotlin = sf.kotlin
        d.is_companion = companion
        hb, he = find_header_end(text, name_end)
        d.kw_start = kw_start
        d.name_end = name_end
        d.body_start = hb
        d.end = bm.get(hb, he) if hb is not None else he
        d.header_end = hb if hb is not None else he
        d.start = extended_start(text, kw_start, ann_by_end)
        d.line = sf.line(kw_start)
        prefix = text[d.start:kw_start]
        d.annotations = annotations_in(sf, d.start, kw_start)
        d.modifiers = modifiers_in(prefix)
        sf.decls.append(d)
    # 親子関係
    stack = []
    for d in sf.decls:
        while stack and not (stack[-1].body_start is not None and stack[-1].body_start < d.kw_start < stack[-1].end):
            stack.pop()
        if stack:
            d.parent = stack[-1]
            d.parent.children[d.name] = d
        stack.append(d)
    for d in sf.decls:
        chain, p = [d.name], d.parent
        while p:
            chain.append(p.name)
            p = p.parent
        d.simple = ".".join(reversed(chain))
        d.fqn = (sf.pkg + "." if sf.pkg else "") + d.simple
        d.pkg = sf.pkg
    # 位置 -> 宣言
    owner = [-1] * (len(text) + 1)
    for idx, d in enumerate(sf.decls):
        for i in range(d.kw_start, min(d.end + 1, len(text) + 1)):
            owner[i] = idx
    sf.owner_of = owner
    for d in sf.decls:
        parse_header(sf, d)
        parse_members(sf, d, bm, ann_by_end)
    sf.funs.sort(key=lambda x: x[0])


def parse_header(sf, d):
    text = sf.text
    h0, h1 = d.name_end, d.header_end
    i = h0
    while i < h1 and text[i] in " \t\n":
        i += 1
    if i < h1 and text[i] == "<":
        j = match_paren(text, i, "<", ">")
        d.type_params = []
        for p in split_top(text[i + 1:j]):
            p = re.sub(r"^(?:@\S+\s+)*(?:(?:in|out|reified)\s+)*", "", p.strip())
            if p:
                d.type_params.append(re.split(r"[\s:]", p)[0])
        i = j + 1
    if sf.kotlin:
        m = re.compile(r"\s*((?:@[\w.]+(?:\s*\([^)]*\))?\s*|(?:private|protected|internal|public)\s+)*)"
                       r"(constructor\s*)?\(").match(text, i, h1)
        if m:
            if "@" in text[m.start(1):m.end(1)]:
                d.inject_ctor = any(n == "Inject" for n, _ in annotations_in(sf, m.start(1), m.end(1)))
            po = m.end() - 1
            pe = match_paren(text, po)
            d.ctor_params = []
            for p, mods, pos in parse_params(sf, po + 1, pe, True):
                d.ctor_params.append(p)
                if p.prop:
                    mem = Member("prop", p.name)
                    mem.type = p.type
                    mem.annotations = p.annotations
                    mem.modifiers = mods
                    mem.vis = next((VISIBILITY[w] for w in mods if w in VISIBILITY), "+")
                    mem.ctor = True
                    mem.init = p.default
                    mem.line = sf.line(pos)
                    mem.start = pos
                    d.members.append(mem)
            i = pe + 1
        rest = text[i:h1]
        idx = rest.find(":")
        if idx >= 0:
            part = re.split(r"\bwhere\b", rest[idx + 1:])[0]
            for item in split_top(part):
                called = "(" in item
                t = ANNOTATION_RE.sub(" ", item)
                t = re.split(r"\bby\b", t)[0]
                t = re.sub(r"\(.*", "", t, flags=re.S).strip()
                ga = re.match(r"^([\w.]+)\s*<(.*)>$", t, re.S)
                t = re.sub(r"<.*", "", t, flags=re.S).strip()
                if re.match(r"^[A-Za-z_][\w.]*$", t):
                    d.supers.append((t, called))
                    if ga:
                        d.super_args[t] = [a.strip() for a in split_top(ga.group(2))]
    else:
        rest = text[i:h1]
        rest_na = re.sub(r"<[^<>]*(?:<[^<>]*>[^<>]*)*>", "", rest)
        if d.kind == "record":
            m = re.match(r"\s*\(", rest)
            if m:
                po = i + m.end() - 1
                pe = match_paren(text, po)
                d.ctor_params = [p for p, _, _ in parse_params(sf, po + 1, pe, False)]
                rest_na = re.sub(r"<[^<>]*(?:<[^<>]*>[^<>]*)*>", "", text[pe + 1:h1])
        for kw in ("extends", "implements"):
            m = re.search(r"\b%s\b(.*?)(?=\bextends\b|\bimplements\b|\bpermits\b|$)" % kw, rest_na, re.S)
            if m:
                for item in m.group(1).split(","):
                    t = ANNOTATION_RE.sub(" ", item).strip()
                    if re.match(r"^[A-Za-z_][\w.]*$", t):
                        d.supers.append((t, kw == "extends" and d.kind != "interface"))
            # 型引数（rest_na では取り除いているので、元のテキストから読む）
            mg = re.search(r"\b%s\b(.*?)(?=\bextends\b|\bimplements\b|\bpermits\b|$)" % kw, rest, re.S)
            if mg:
                for item in split_top(mg.group(1)):
                    ga = re.match(r"^\s*([\w.]+)\s*<(.*)>\s*$", ANNOTATION_RE.sub(" ", item), re.S)
                    if ga:
                        d.super_args[ga.group(1)] = [a.strip() for a in split_top(ga.group(2))]


def flatten_body(sf, d, bm):
    """クラス本体の直下だけを残し、入れ子の { } の中身と子宣言のヘッダを空白にした文字列。"""
    text = sf.text
    s, e = d.body_start + 1, d.end
    out = list(text[s:e])
    i = s
    while i < e:
        c = text[i]
        if c == "{" and i in bm:
            j = min(bm[i], e)
            for k in range(i + 1, j):
                if out[k - s] != "\n":
                    out[k - s] = " "
            i = j + 1
            continue
        i += 1
    for c in d.children.values():
        for k in range(max(c.start, s), min(c.header_end, e)):
            if out[k - s] != "\n":
                out[k - s] = " "
    return "".join(out), s


def parse_members(sf, d, bm, ann_by_end):
    if d.body_start is None:
        return
    flat, base = flatten_body(sf, d, bm)
    region_start = 0
    if d.kind == "enum":
        # 列挙定数（最初の ; まで）
        depth, semi = 0, None
        for i, c in enumerate(flat):
            if c == "(":
                depth += 1
            elif c == ")":
                depth -= 1
            elif c == ";" and depth == 0:
                semi = i
                break
        cend = semi if semi is not None else len(flat)
        for a, b in ranges_top(sf.text, base, base + cend):
            anns = annotations_in(sf, a, b)
            t = ANNOTATION_RE.sub(lambda m: " " * len(m.group(0)), sf.text[a:b])
            mm = re.match(r"\s*([A-Za-z_]\w*)", t)
            if mm and mm.group(1) not in KEYWORDS:
                d.enum_constants.append((mm.group(1), anns))
        region_start = cend if semi is not None else len(flat)
    static = d.is_companion
    if sf.kotlin:
        parse_kotlin_members(sf, d, flat, base, region_start, bm, ann_by_end, static)
    else:
        parse_java_members(sf, d, flat, base, region_start, bm)


def parse_kotlin_members(sf, d, flat, base, region_start, bm, ann_by_end, static):
    text = sf.text
    hits = []
    for m in KT_PROP_RE.finditer(flat, region_start):
        hits.append((m.start(), "prop", m))
    for m in KT_FUN_RE.finditer(flat, region_start):
        hits.append((m.start(), "fun", m))
    for m in re.finditer(r"(?<![\w.])constructor\s*\(", flat[region_start:]):
        hits.append((m.start() + region_start, "ctor", m))
    hits.sort(key=lambda x: x[0])
    for idx, (pos, kind, m) in enumerate(hits):
        nxt = hits[idx + 1][0] if idx + 1 < len(hits) else len(flat)
        abs_pos = base + pos
        ext = extended_start(text, abs_pos, ann_by_end)
        prefix = text[ext:abs_pos]
        if kind == "prop":
            mem = Member("prop", m.group(2))
            j = m.end()
            while j < len(flat) and flat[j] in " \t":
                j += 1
            if j < len(flat) and flat[j] == ":":
                mem.type, j = read_type(flat, j + 1)
                bm2 = re.compile(r"[^=\n{]*?(?<![\w.])by\s").match(flat, m.end(), nxt)
                if bm2 and "=" not in flat[m.end():bm2.start()]:
                    j = bm2.end() - 3
            rest = flat[j:nxt]
            st = rest.lstrip()
            if st.startswith("="):
                mem.init = True
            elif re.match(r"by\b", st):
                k0 = base + j + (len(rest) - len(st))
                mem.delegate = " ".join(sf.raw[k0 + 2:base + nxt].split())
                mem.init = True
            if re.search(r"(?<![\w.])get\s*\(\s*\)", rest) and "field" not in sf.text[base + j:base + nxt]:
                mem.getter = True
        elif kind == "fun":
            mem = Member("fun", m.group(2))
            po = base + m.end() - 1
            pe = match_paren(text, po)
            mem.params = [p for p, _, _ in parse_params(sf, po + 1, pe, True)]
            j = pe + 1 - base
            k = j
            while k < len(flat) and flat[k] in " \t":
                k += 1
            if k < len(flat) and flat[k] == ":":
                mem.type, k = read_type(flat, k + 1, stops="={;\n")
            while k < len(flat) and flat[k] in " \t\n":
                k += 1
            if k < len(flat) and flat[k] == "{" and base + k in bm:
                mem.body = (base + k, bm[base + k])
            elif k < len(flat) and flat[k] == "=":
                mem.body = (base + k, base + nxt - 1)
        else:
            mem = Member("ctor", "constructor")
            po = base + m.end() - 1
            pe = match_paren(text, po)
            mem.params = [p for p, _, _ in parse_params(sf, po + 1, pe, True)]
            k = pe + 1 - base
            mm = re.compile(r"[^{\n]*\{").match(flat, k)
            if mm and base + mm.end() - 1 in bm:
                mem.body = (base + mm.end() - 1, bm[base + mm.end() - 1])
        mem.annotations = annotations_in(sf, ext, abs_pos)
        mem.modifiers = modifiers_in(prefix)
        mem.vis = next((VISIBILITY[w] for w in ("private", "protected", "internal", "public")
                        if w in mem.modifiers), "+")
        mem.static = static
        mem.line = sf.line(abs_pos)
        mem.start = ext
        if kind == "ctor" and mem.ann("Inject") is not None:
            d.inject_ctor = True
        d.members.append(mem)
        if mem.body:
            sf.funs.append((ext, mem.body[1], d, mem))


def parse_java_members(sf, d, flat, base, region_start, bm):
    text = sf.text
    pieces = []
    i, ps = region_start, region_start
    while i < len(flat):
        c = flat[i]
        if c == ";":
            pieces.append((ps, i, None))
            ps = i + 1
        elif c == "{" and base + i in bm:
            j = bm[base + i] - base
            pieces.append((ps, i, (base + i, base + j)))
            i = j
            ps = j + 1
        i += 1
    iface = d.kind in ("interface", "annotation")
    for a, b, body in pieces:
        seg = text[base + a:base + b]
        if not seg.strip():
            continue
        lead = len(seg) - len(seg.lstrip())
        start = base + a + lead
        anns = annotations_in(sf, base + a, base + b)
        t = ANNOTATION_RE.sub(lambda m: " " * len(m.group(0)), seg).strip()
        mods = set()
        while True:
            mm = re.match(r"([\w-]+)\s+", t)
            if mm and mm.group(1) in JAVA_MODIFIERS:
                mods.add(mm.group(1))
                t = t[mm.end():]
            else:
                break
        if t.startswith("<"):
            t = t[match_paren(t, 0, "<", ">") + 1:].strip()
        if not t:
            continue
        # 括弧 / = の位置（山括弧の外）
        depth, paren, eq = 0, None, None
        for k, c in enumerate(t):
            if c == "<":
                depth += 1
            elif c == ">":
                depth -= 1
            elif depth == 0 and c == "(" and paren is None:
                paren = k
            elif depth == 0 and c == "=" and eq is None:
                eq = k
        if paren is not None and (eq is None or paren < eq):
            head = t[:paren].split()
            if not head:
                continue
            name = head[-1]
            typ = " ".join(head[:-1])
            if name in JAVA_STMT_WORDS or (typ and typ.split()[0] in JAVA_STMT_WORDS):
                continue
            if not re.match(r"^[A-Za-z_]\w*$", name):
                continue
            # 引数の範囲（元の text 上）
            m_open = None
            for mm in re.finditer(r"\b%s\s*\(" % re.escape(name), seg):
                m_open = mm
                break
            if not m_open:
                continue
            po = base + a + m_open.end() - 1
            pe = match_paren(text, po)
            if not typ:
                if name != d.name:
                    continue
                mem = Member("ctor", name)
            else:
                mem = Member("fun", name)
                mem.type = " ".join(typ.split())
            mem.params = [p for p, _, _ in parse_params(sf, po + 1, pe, False)]
            mem.body = body
            if mem.kind == "ctor" and any(n == "Inject" for n, _ in anns):
                d.inject_ctor = True
        else:
            decl_part = t[:eq] if eq is not None else t
            decl_part = split_top(decl_part)[0] if decl_part.strip() else decl_part
            ws = decl_part.split()
            if len(ws) < 2:
                continue
            name = ws[-1].rstrip("[]")
            typ = " ".join(ws[:-1])
            if not re.match(r"^[A-Za-z_]\w*$", name) or typ.split()[0] in JAVA_STMT_WORDS:
                continue
            if not re.match(r"^[\w.$<>\[\]?, ]+$", typ):
                continue
            mem = Member("prop", name)
            mem.type = " ".join(typ.split())
            mem.init = eq is not None
        mem.annotations = anns
        mem.modifiers = mods
        if iface:
            mem.vis = "+"
            if mem.kind == "prop":
                mem.static = True
        else:
            mem.vis = next((VISIBILITY[w] for w in ("private", "protected", "public") if w in mods), "~")
        mem.static = mem.static or "static" in mods
        mem.line = sf.line(start)
        mem.start = start
        d.members.append(mem)
        if mem.body:
            sf.funs.append((start, mem.body[1], d, mem))


# ---------------------------------------------------------------------------
# プロジェクト全体の索引と名前解決
# ---------------------------------------------------------------------------
class Project:
    def __init__(self):
        self.files = []
        self.classes = {}         # fqn -> Decl（コンパニオンを除く）
        self.by_pkg = defaultdict(dict)
        self.by_simple = defaultdict(list)
        self.string_consts = defaultdict(list)   # 名前 -> [(値, Decl or None, SourceFile)]
        self.build_fields = {}    # すべてのモジュールの buildConfigField（最初に見つけた値）
        self.module_fields = {}   # Module -> そのモジュールの buildConfigField
        self.ns_fields = {}       # BuildConfig の完全修飾名 -> buildConfigField
        self.warnings = []
        self.root = ""
        self.excludes = []

    def add(self, sf):
        self.files.append(sf)
        for d in sf.decls:
            if d.is_companion:
                continue
            self.classes[d.fqn] = d
            self.by_simple[d.name].append(d.fqn)
            if d.parent is None:
                self.by_pkg[d.pkg][d.name] = d.fqn

    def resolve(self, sf, ctx, name):
        """単純名 name を、ctx（Decl or None）の位置から見た fqn に解決する。"""
        p = ctx
        while p is not None:
            if name in p.children and not p.children[name].is_companion:
                return p.children[name].fqn
            if p.name == name and not p.is_companion:
                return p.fqn
            for sfq in p.super_fqns:
                sd = self.classes.get(sfq)
                if sd and name in sd.children:
                    return sd.children[name].fqn
            p = p.parent
        fq = sf.imports.get(name)
        if fq:
            if fq in self.classes:
                return fq
            return None
        fq = self.by_pkg.get(sf.pkg, {}).get(name)
        if fq:
            return fq
        for sp in sf.star_imports:
            fq = self.by_pkg.get(sp, {}).get(name) or (sp + "." + name if sp + "." + name in self.classes else None)
            if fq:
                return fq
        return None

    def resolve_chain(self, sf, ctx, segs):
        """['a', 'b', 'Foo', 'Bar'] のような連なりの先頭部分を fqn に解決する。(fqn, 使った長さ)"""
        fq = self.resolve(sf, ctx, segs[0])
        used = 1
        if not fq:
            for k in range(len(segs), 1, -1):
                cand = ".".join(segs[:k])
                if cand in self.classes:
                    fq, used = cand, k
                    break
        if not fq:
            return None, 0
        while used < len(segs) and fq + "." + segs[used] in self.classes:
            fq = fq + "." + segs[used]
            used += 1
        return fq, used

    def type_refs(self, sf, ctx, type_str):
        """型の文字列に含まれるプロジェクト内のクラス fqn（重複なし、出現順）。"""
        out = []
        if not type_str:
            return out
        for m in re.finditer(r"[A-Za-z_][\w]*(?:\.[A-Za-z_]\w*)*", type_str):
            segs = m.group(0).split(".")
            fq, _ = self.resolve_chain(sf, ctx, segs)
            if fq and fq not in out:
                out.append(fq)
        return out

    def resolve_supers(self):
        for d in self.classes.values():
            sf = d.file
            for name, _ in d.supers:
                fq, _ = self.resolve_chain(sf, d.parent, name.split("."))
                if fq and fq != d.fqn:
                    d.super_fqns.append(fq)
                    if name in d.super_args:
                        d.super_args_fq[fq] = d.super_args[name]
                else:
                    d.ext_supers.append(name.split(".")[-1])
        for sf in self.files:
            for d in sf.decls:
                if d.is_companion:
                    d.super_fqns, d.ext_supers = [], [n.split(".")[-1] for n, _ in d.supers]

    def ancestors(self, d, seen=None):
        """(プロジェクト内の祖先 Decl のリスト, プロジェクト外の祖先の単純名の集合)"""
        seen = seen or set()
        anc, ext = [], set(d.ext_supers)
        for fq in d.super_fqns:
            sd = self.classes.get(fq)
            if sd and fq not in seen:
                seen.add(fq)
                anc.append(sd)
                a2, e2 = self.ancestors(sd, seen)
                anc += a2
                ext |= e2
        return anc, ext

    def collect_refs(self):
        """宣言ごとの参照先（型・呼び出し）を集める。"""
        for sf in self.files:
            text = sf.text
            masked = re.sub(r"(?m)^\s*(?:package|import)\s.*$", lambda m: " " * len(m.group(0)), text)
            for m in CHAIN_RE.finditer(masked):
                d = sf.decl_at(m.start())
                if d is None:
                    continue
                segs = [x.strip() for x in m.group(0).split(".")]
                if segs[0] in KEYWORDS:
                    continue
                fq, _ = self.resolve_chain(sf, d, segs)
                own = d.owner
                if fq and fq != own.fqn and not fq.startswith(own.fqn + "."):
                    own.refs.setdefault(fq, sf.line(m.start()))

    def collect_string_consts(self):
        """const val / static final String の値（SQL や URL の組み立てに使う）。"""
        for sf in self.files:
            if sf.kotlin:
                pat = re.compile(r'(?<![\w.])(?:const\s+)?val\s+([A-Za-z_]\w*)\s*(?::\s*String\s*)?=')
            else:
                pat = re.compile(r'(?<![\w.])(?:static\s+final|final\s+static)\s+String\s+([A-Za-z_]\w*)\s*=')
            for m in pat.finditer(sf.text):
                d = sf.decl_at(m.start())
                if d is not None and sf.text[m.start()] == " ":
                    continue
                expr = read_expression(sf, m.end())
                self.string_consts[m.group(1)].append((expr, d.owner if d else None, sf))

    def build_config_value(self, name, sf, qual):
        """BuildConfig.NAME の値。参照元の import とモジュールから、どの BuildConfig かを決める。"""
        fq = None
        if qual and "." in qual:
            fq = qual
        elif sf is not None and "BuildConfig" in sf.imports:
            fq = sf.imports["BuildConfig"]
        elif sf is not None and sf.pkg:
            fq = sf.pkg + ".BuildConfig"
        if fq in self.ns_fields:
            return self.ns_fields[fq].get(name)
        if sf is not None and sf.module in self.module_fields:
            return self.module_fields[sf.module].get(name)
        return self.build_fields.get(name)

    def const_value(self, name, sf=None, depth=0, qual=None):
        """定数の値（文字列）。qual は Foo.NAME の Foo。解決できなければ None。"""
        if qual and qual.split(".")[-1] == "BuildConfig":
            return self.build_config_value(name, sf, qual)
        cands = self.string_consts.get(name)
        if not cands:
            return self.build_config_value(name, sf, None) if not qual else None
        if depth > 8:
            return None
        if qual:
            # 宣言したクラスで絞り込む（Users.TABLE_NAME と Orders.TABLE_NAME を区別する）
            fq, used = self.resolve_chain(sf, None, qual.split(".")) if sf is not None else (None, 0)
            if fq and used == len(qual.split(".")):
                hit = [c for c in cands if c[1] is not None and c[1].fqn == fq]
            else:
                last = qual.split(".")[-1]
                hit = [c for c in cands if c[1] is not None and c[1].name == last]
            if not hit:
                return None
            cands = hit
        elif len(cands) > 1 and sf is not None:
            imported = sf.imports.get(name, "")
            cands = ([c for c in cands if c[2] is sf] or
                     [c for c in cands if c[1] is not None and imported == c[1].fqn + "." + name] or
                     [c for c in cands if c[2].pkg == sf.pkg] or cands)
        expr, _, csf = cands[0]
        val, ok = eval_string_expr(self, expr, csf, depth + 1)
        return val if ok else None


# ---------------------------------------------------------------------------
# 文字列の式（"a" + CONST + "b"、Kotlin の "$CONST"）の評価
# ---------------------------------------------------------------------------
def read_expression(sf, i):
    """i から、文字列の連結式の終わり（括弧の外の ; ・ , ・ ) か、+ で続かない改行）までの生テキスト。"""
    raw, text = sf.raw, sf.text
    n = len(raw)
    depth = 0
    j = i
    while j < n:
        c = text[j]
        if c in "([{":
            depth += 1
        elif c in ")]}":
            if depth == 0:
                break
            depth -= 1
        elif depth == 0 and c in ";,":
            break
        elif depth == 0 and c == "\n":
            if raw[i:j].count('"""') % 2 == 1:
                j += 1            # 三重引用符のリテラルの中の改行は、式の終わりではない
                continue
            # 文字列リテラルは text では空白なので、空かどうかは raw で判定する
            before = text[i:j].rstrip()
            k = j + 1
            while k < n and text[k] in " \t\n":
                k += 1
            if not raw[i:j].strip() or before.endswith("+") or before.endswith("(") or text[k:k + 1] in ("+", "."):
                j = k
                continue
            break
        j += 1
    return raw[i:j]


def strip_expr_comments(expr):
    """式から // と /* */ のコメントを取り除く（文字列リテラルの中は残す。Kotlin の入れ子のコメントにも対応）。"""
    out, i, n = [], 0, len(expr)
    while i < n:
        if expr.startswith('"""', i):
            e = expr.find('"""', i + 3)
            e = n if e < 0 else e + 3
            out.append(expr[i:e])
            i = e
        elif expr[i] in "\"'":
            q, j = expr[i], i + 1
            while j < n and expr[j] != q and expr[j] != "\n":
                j += 2 if expr[j] == "\\" else 1
            out.append(expr[i:j + 1])
            i = j + 1
        elif expr.startswith("//", i):
            e = expr.find("\n", i)
            i = n if e < 0 else e
        elif expr.startswith("/*", i):
            depth, j = 1, i + 2
            while j < n and depth:
                if expr.startswith("/*", j):
                    depth, j = depth + 1, j + 2
                elif expr.startswith("*/", j):
                    depth, j = depth - 1, j + 2
                else:
                    j += 1
            out.append(" ")
            i = j
        else:
            out.append(expr[i])
            i += 1
    return "".join(out)


STR_TOKEN_RE = re.compile(r'"""(.*?)"""|"((?:[^"\\\n]|\\.)*)"|([A-Za-z_][\w.]*)(\s*\([^()]*\))?|(\+)|(\S)', re.S)


def eval_string_expr(project, expr, sf, depth=0):
    """(値, 完全に解決できたか)。解決できない部分は {名前} として残す。"""
    out = []
    ok = True
    expr = strip_expr_comments(expr)
    for m in STR_TOKEN_RE.finditer(expr):
        if m.group(1) is not None or m.group(2) is not None:
            lit = m.group(1) if m.group(1) is not None else unescape(m.group(2))
            if sf is not None and sf.kotlin:
                def sub(mm):
                    segs = (mm.group(1) or mm.group(2)).split(".")
                    nm = segs[-1]
                    v = project.const_value(nm, sf, depth, ".".join(segs[:-1]) or None)
                    return v if v is not None else "{" + nm + "}"
                lit2 = re.sub(r"\$\{\s*([\w.]+)\s*\}|\$([A-Za-z_]\w*)", sub, lit)
                if "{" in lit2 and lit2 != lit:
                    ok = ok and not re.search(r"\{[A-Za-z_]\w*\}", lit2.replace(lit, ""))
                lit = lit2
            out.append(lit)
        elif m.group(3):
            name = m.group(3)
            last = name.split(".")[-1]
            if m.group(4) is not None:
                # trimIndent() / trimMargin() / toString() などは無視する
                if last in ("trimIndent", "trimMargin", "trim", "toString", "intern"):
                    continue
                ok = False
                out.append("{" + last + "()}")
                continue
            if last in ("trimIndent", "trimMargin", "trim"):
                continue
            v = project.const_value(last, sf, depth, ".".join(name.split(".")[:-1]) or None)
            if v is None:
                ok = False
                out.append("{" + last + "}")
            else:
                out.append(v)
        elif m.group(5):
            continue
        else:
            # 想定外の記号（三項演算子など）
            ok = False
    val = "".join(out)
    if '"""' in expr and ".trimIndent()" in expr:
        val = _trim_indent(val)
    return val, ok


def _trim_indent(s):
    lines = s.split("\n")
    while lines and not lines[0].strip():
        lines.pop(0)
    while lines and not lines[-1].strip():
        lines.pop()
    ind = min((len(l) - len(l.lstrip()) for l in lines if l.strip()), default=0)
    return "\n".join(l[ind:] for l in lines)


# ---------------------------------------------------------------------------
# Mermaid の出力用の小物
# ---------------------------------------------------------------------------
class Diagram:
    def __init__(self, category, key, title, code, notes=None, table=None):
        self.category = category      # "class" | "screen" | "er" | "api"
        self.key = key                # ファイル名に使う
        self.title = title
        self.code = code              # Mermaid のコード（API の表だけのときは None）
        self.notes = notes or []
        self.table = table            # {"headers": [...], "rows": [[...]]}


class IdMaker:
    def __init__(self):
        self.ids = {}
        self.used = set()

    def get(self, key, hint):
        if key in self.ids:
            return self.ids[key]
        base = re.sub(r"\W", "_", hint) or "n"
        if base[0].isdigit():
            base = "n_" + base
        cand, k = base, 2
        while cand in self.used or cand.lower() in ("end", "graph", "class", "subgraph", "style",
                                                     "classdef", "click", "default", "flowchart",
                                                     "direction", "namespace", "note", "link"):
            cand = "%s_%d" % (base, k)
            k += 1
        self.used.add(cand)
        self.ids[key] = cand
        return cand


def q(s):
    """flowchart / ER 図のラベル用（"..." の中身）。"""
    return str(s).replace('"', "#quot;").replace("\n", " ")


def class_text(s):
    """classDiagram のメンバー・ラベル用。"""
    s = str(s).replace("<", "~").replace(">", "~").replace("{", "(").replace("}", ")")
    return s.replace('"', "'").replace("\n", " ")


COLLECTION_RE = re.compile(r"\b(?:List|MutableList|ArrayList|LinkedList|Set|MutableSet|HashSet|"
                           r"Collection|Iterable|Sequence|Array|Map|MutableMap|HashMap|"
                           r"RealmList|RealmSet|RealmResults|RealmDictionary|SparseArray|Flow|"
                           r"LiveData|Observable|Flowable)\s*<|\[\]")


# ---------------------------------------------------------------------------
# クラス図
# ---------------------------------------------------------------------------
EDGE_PRIORITY = {"extends": 5, "implements": 4, "di": 3, "assoc": 2, "dep": 1}


def screen_role(project, d):
    """('activity' | 'fragment' | 'dialog' | None)"""
    _, ext = project.ancestors(d)
    names = set(ext)
    if any(n.endswith("DialogFragment") or n == "AppCompatDialogFragment" for n in names):
        return "dialog"
    if any(n.endswith("Fragment") or n == "PreferenceFragmentCompat" for n in names):
        return "fragment"
    if any(n.endswith("Activity") for n in names):
        return "activity"
    return None


def build_class_edges(project):
    """{(from, to): (種類, ラベル, 多重度)}"""
    edges = {}

    def add(a, b, kind, label="", mult=""):
        if a == b or a not in project.classes or b not in project.classes:
            return
        key = (a, b)
        old = edges.get(key)
        if old is None or EDGE_PRIORITY[kind] > EDGE_PRIORITY[old[0]]:
            edges[key] = (kind, label, mult)
        elif old[0] == kind == "assoc" and label and label not in old[1].split(", "):
            edges[key] = (kind, (old[1] + ", " + label) if old[1] else label, old[2] or mult)

    for d in project.classes.values():
        sf = d.file
        for sfq in d.super_fqns:
            sd = project.classes.get(sfq)
            if sd is None:
                continue
            kind = "implements" if sd.kind == "interface" and d.kind != "interface" else "extends"
            add(sfq, d.fqn, kind)
        members = list(d.members)
        for c in d.children.values():
            if c.is_companion:
                members += c.members
        for mem in members:
            if mem.kind != "prop" or not mem.type:
                continue
            inject = mem.ann("Inject") is not None or (mem.ctor and d.inject_ctor)
            for t in project.type_refs(sf, d, mem.type):
                if t == d.fqn:
                    continue
                inner = re.search(r"<[^<>]*\b%s\b" % re.escape(t.split(".")[-1]), mem.type)
                mult = "*" if (COLLECTION_RE.search(mem.type) and inner) or mem.type.endswith("[]") else ""
                add(d.fqn, t, "assoc", ("@Inject " if inject else "") + mem.name, mult)
        # @Inject コンストラクタの引数（Java、Kotlin の val なし）
        if d.inject_ctor:
            params = []
            if d.ctor_params:
                params = [p for p in d.ctor_params if not p.prop]
            for mem in d.members:
                if mem.kind == "ctor" and (mem.ann("Inject") is not None or d.kotlin):
                    params += mem.params
            for p in params:
                for t in project.type_refs(sf, d, p.type):
                    add(d.fqn, t, "assoc", "@Inject " + p.name)
        # Dagger のモジュール
        if d.ann("Module") is not None:
            for mem in d.members + [m for c in d.children.values() if c.is_companion for m in c.members]:
                if mem.kind != "fun":
                    continue
                rets = project.type_refs(sf, d, mem.type)
                if mem.ann("Binds") is not None and mem.params and rets:
                    for impl in project.type_refs(sf, d, mem.params[0].type):
                        add(rets[0], impl, "di", "@Binds " + d.name)
                elif mem.ann("Provides") is not None and rets and mem.body:
                    body = sf.text[mem.body[0]:mem.body[1] + 1]
                    for m in re.finditer(r"(?<![\w.])(?:new\s+)?([A-Z]\w*(?:\.[A-Z]\w*)*)\s*[(<]", body):
                        impl, _ = project.resolve_chain(sf, d, m.group(1).split("."))
                        if impl and impl != rets[0]:
                            idc = project.classes.get(impl)
                            if idc and rets[0] in [a.fqn for a in project.ancestors(idc)[0]]:
                                add(rets[0], impl, "di", "@Provides " + d.name)
    for d in project.classes.values():
        for t in d.refs:
            if t in project.classes and (d.fqn, t) not in edges and (t, d.fqn) not in edges:
                if t.startswith(d.fqn + ".") or d.fqn.startswith(t + "."):
                    continue
                add(d.fqn, t, "dep")
    return edges


def stereotype(project, d):
    if d.kind == "interface":
        return "interface"
    if d.kind == "enum":
        return "enumeration"
    if d.kind == "annotation":
        return "annotation"
    if d.kind == "object":
        return "object"
    if d.ann("Module") is not None:
        return "Dagger Module"
    if d.ann("Component") is not None:
        return "Dagger Component"
    if "abstract" in d.modifiers or "sealed" in d.modifiers:
        return "abstract"
    role = screen_role(project, d)
    if role:
        return {"activity": "Activity", "fragment": "Fragment", "dialog": "Dialog"}[role]
    if any(m.kind == "fun" and m.static and m.name == "getInstance" for m in d.members):
        return "singleton"
    return None


def member_lines(d, mode, limit):
    if mode == "none":
        return []
    items = []
    for name, _ in d.enum_constants:
        items.append(name)
    members = list(d.members)
    for c in d.children.values():
        if c.is_companion:
            members += c.members
    props = [m for m in members if m.kind == "prop"]
    funs = [m for m in members if m.kind == "fun"]
    for m in props + funs:
        if mode == "nonprivate" and m.vis == "-":
            continue
        if m.kind == "prop":
            t = m.vis + m.name + (": " + m.type if m.type else "")
        else:
            ps = ", ".join("%s: %s" % (p.name, p.type) if d.kotlin else "%s %s" % (p.type, p.name)
                           for p in m.params)
            if len(ps) > 60:
                ps = ps[:57] + "..."
            t = "%s%s(%s)" % (m.vis, m.name, ps)
            if m.type and m.type not in ("Unit", "void"):
                t += " " + m.type
        if m.static:
            t += "$"
        elif m.kind == "fun" and ("abstract" in m.modifiers or (d.kind == "interface" and not m.body)):
            t += "*"
        items.append(class_text(t))
    if len(items) > limit:
        rest = len(items) - limit
        items = items[:limit] + ["...ほか %d 件" % rest]
    return items


def render_class_diagram(project, fqns, full_fqns, edges, opts, title):
    """fqns: 図に載せるクラス。full_fqns: メンバーまで表示するクラス（それ以外は外部として薄く表示）。"""
    ids = IdMaker()
    names = defaultdict(int)
    for f in fqns:
        names[project.classes[f].simple] += 1
    lines = ["---", "title: %s" % title.replace(":", "："), "---", "classDiagram", "  direction LR"]
    ext_ids = []
    for f in sorted(fqns, key=lambda x: (x not in full_fqns, x)):
        d = project.classes[f]
        disp = d.simple if names[d.simple] == 1 else f
        cid = ids.get(f, disp)
        label = disp
        if d.type_params:
            label += "<%s>" % ", ".join(d.type_params)
        head = "  class %s" % cid
        if label != cid:
            head += '["%s"]' % label.replace('"', "'")
        body = []
        st = stereotype(project, d)
        if st:
            body.append("    <<%s>>" % st)
        if f in full_fqns:
            body += ["    " + l for l in member_lines(d, opts.members, opts.max_members)]
        else:
            ext_ids.append(cid)
        if body:
            lines.append(head + " {")
            lines += body
            lines.append("  }")
        else:
            lines.append(head)
    for (a, b), (kind, label, mult) in sorted(edges.items()):
        if a not in fqns or b not in fqns:
            continue
        ia, ib = ids.get(a, a), ids.get(b, b)
        lab = (" : " + class_text(label)) if label else ""
        if kind == "extends":
            lines.append("  %s <|-- %s" % (ia, ib))
        elif kind == "implements":
            lines.append("  %s <|.. %s" % (ia, ib))
        elif kind == "assoc":
            lines.append("  %s -->%s %s%s" % (ia, (' "%s"' % mult) if mult else "", ib, lab))
        elif kind == "di":
            lines.append("  %s ..> %s%s" % (ia, ib, lab or " : DI"))
        else:
            lines.append("  %s ..> %s" % (ia, ib))
    if ext_ids:
        lines.append("  classDef ext fill:#f3f3f3,stroke:#999,stroke-dasharray:4 3,color:#555")
        lines.append("  cssClass \"%s\" ext" % ",".join(ext_ids))
    return "\n".join(lines) + "\n"


def class_diagrams(project, opts):
    edges = build_class_edges(project)
    out = []
    classes = {f: d for f, d in project.classes.items()}
    if opts.focus:
        seeds = set()
        for name in opts.focus:
            for f, d in classes.items():
                if name in (f, d.name, d.simple):
                    seeds.add(f)
            if not any(name in (f, d.name, d.simple) for f, d in classes.items()):
                project.warnings.append("--focus %s に一致するクラスがありません" % name)
        adj = defaultdict(set)
        for (a, b) in edges:
            adj[a].add(b)
            adj[b].add(a)
        sel, frontier = set(seeds), set(seeds)
        for _ in range(opts.depth):
            nxt = set()
            for f in frontier:
                nxt |= adj[f]
            frontier = nxt - sel
            sel |= nxt
        if seeds:
            title = "クラス図: %s の周辺（深さ %d）" % (", ".join(sorted(classes[s].simple for s in seeds)), opts.depth)
            code = render_class_diagram(project, sel, sel, edges, opts, title)
            out.append(Diagram("class", "class-focus", title, code,
                               ["%s から依存関係を %d 段たどったクラスです（%d クラス）。" %
                                (", ".join(sorted(seeds)), opts.depth, len(sel))]))
        return out
    # パッケージ間の概要
    pkgs = defaultdict(list)
    for f, d in classes.items():
        pkgs[d.pkg or "(default)"].append(f)
    pedges = defaultdict(int)
    for (a, b), (kind, _, _) in edges.items():
        if kind in ("extends", "implements"):
            a, b = b, a           # 継承の辺は 親 → 子 で持っているので、子 → 親 の依存にする
        pa, pb = classes[a].pkg or "(default)", classes[b].pkg or "(default)"
        if pa != pb:
            pedges[(pa, pb)] += 1
    common = os.path.commonprefix([p.split(".") for p in pkgs]) if len(pkgs) > 1 else []
    def short(p):
        parts = p.split(".")
        return ".".join(parts[len(common):]) or p
    ids = IdMaker()
    lines = ["flowchart LR"]
    for p in sorted(pkgs):
        lines.append('  %s["%s<br/>%d クラス"]' % (ids.get(p, "p_" + p), q(short(p)), len(pkgs[p])))
    for (a, b), n in sorted(pedges.items()):
        lines.append('  %s -->|"%d"| %s' % (ids.get(a, a), n, ids.get(b, b)))
    note = ["矢印は、パッケージをまたぐ継承・実装・フィールドの型・DI・その他の参照の数です。"]
    if common:
        note.append("パッケージ名の共通部分 `%s` を省略しています。" % ".".join(common))
    out.append(Diagram("class", "class-packages", "パッケージ間の依存", "\n".join(lines) + "\n", note))
    for p in sorted(pkgs):
        inside = set(pkgs[p])
        sel = set(inside)
        for (a, b), (kind, _, _) in edges.items():
            if kind == "dep":
                continue
            if a in inside:
                sel.add(b)
            elif b in inside:
                sel.add(a)
        title = "クラス図: %s" % p
        code = render_class_diagram(project, sel, inside, edges, opts, title)
        notes = ["%d クラス。点線の枠は、ほかのパッケージのクラスです（継承・実装・フィールドの型・DI でつながるもの）。"
                 % len(inside)]
        out.append(Diagram("class", "class-" + p.replace(".", "-"), title, code, notes))
    return out


# ---------------------------------------------------------------------------
# 画面遷移図
# ---------------------------------------------------------------------------
ANDROID_NS = "{http://schemas.android.com/apk/res/android}"
APP_NS = "{http://schemas.android.com/apk/res-auto}"
TOOLS_NS = "{http://schemas.android.com/tools}"

KIND_LABEL = {
    "intent": "Intent", "result": "結果を受け取る", "fragment": "Fragment", "dialog": "ダイアログ",
    "helper": "ヘルパー", "via": "経由", "viewpager": "ViewPager", "implicit": "暗黙的 Intent",
    "navigation": "Navigation", "navstart": "NavHost",
}
CLASS_LITERAL_RE = re.compile(
    r"(?<![\w.])([A-Za-z_]\w*(?:\s*\.\s*[A-Za-z_]\w*)*)\s*(?:::\s*class(?:\s*\.\s*java)?|\.\s*class)\b"
    r"(?!\s*\.\s*(?:simpleName|name|canonicalName|qualifiedName|getSimpleName|getName|getCanonicalName|"
    r"java\s*\.\s*(?:simpleName|name|canonicalName)))")
ANKO_RE = re.compile(r"(?<![\w.])(?:startActivity|startActivityForResult|intentFor|launchActivity)\s*<\s*([\w.]+)\s*>")
STATIC_CALL_RE = re.compile(r"(?<![\w.])([A-Z]\w*(?:\s*\.\s*[A-Z]\w*)*)\s*\.\s*(?:Companion\s*\.\s*)?([a-z]\w*)\s*\(")
NEW_RE = re.compile(r"(?<![\w.])new\s+([A-Za-z_][\w.]*)\s*(?:<[^>]*>)?\s*\(")
KT_CTOR_CALL_RE = re.compile(r"(?<![\w.:@])([A-Z]\w*(?:\.[A-Z]\w*)*)\s*\(")
SELF_HELPER_NAMES = re.compile(r"^(?:start|launch|open|show|navigate|go|new|create|get|make|build|intent)", re.I)


class Site:
    """遷移を検出した場所。"""

    def __init__(self, sf, pos, owner, fun, target, kind, how):
        self.sf = sf
        self.pos = pos
        self.line = sf.line(pos)
        self.owner = owner        # Decl（コンパニオンは外側）
        self.fun = fun            # Member or None
        self.target = target      # fqn
        self.kind = kind
        self.how = how            # 検出した書き方の説明


def parse_manifests(project, manifests):
    """{fqn: {"launcher": bool, "actions": set, "deeplinks": list, "module":, "set":}}"""
    comps = OrderedDict()     # (タグ, 名前) -> 情報。後のマニフェストほど優先度が高い
    for path, mod, set_name in manifests:
        try:
            tree = ET.parse(path)
        except (ET.ParseError, OSError) as e:
            project.warnings.append("マニフェストを読めません: %s (%s)" % (path, e))
            continue
        root = tree.getroot()
        pkg = root.get("package") or (mod.namespace if mod else None) or (mod.application_id if mod else None) or ""
        app = root.find("application")
        if app is None:
            continue
        def full(name):
            if name.startswith("."):
                name = pkg + name
            elif "." not in name:
                name = pkg + "." + name
            return name.replace("$", ".")

        for el in list(app):
            if el.tag not in ("activity", "activity-alias"):
                continue
            own = el.get(ANDROID_NS + "name") or ""
            if not own:
                continue
            key = (el.tag, full(own))
            if el.get(TOOLS_NS + "node") == "remove":
                # 優先度の低いマニフェスト（main など）で宣言したものを取り除く
                comps.pop(key, None)
                continue
            target = el.get(ANDROID_NS + "targetActivity") if el.tag == "activity-alias" else None
            info = comps.setdefault(key, {"target": full(target or own), "launcher": False, "actions": set(),
                                          "deeplinks": [], "module": mod.name if mod else "", "set": set_name})
            for f in el.findall("intent-filter"):
                actions = {a.get(ANDROID_NS + "name") for a in f.findall("action")}
                cats = {c.get(ANDROID_NS + "name") for c in f.findall("category")}
                if "android.intent.action.MAIN" in actions and "android.intent.category.LAUNCHER" in cats:
                    info["launcher"] = True
                info["actions"] |= {a for a in actions if a}
                for dt in f.findall("data"):
                    sch = dt.get(ANDROID_NS + "scheme")
                    host = dt.get(ANDROID_NS + "host")
                    if sch:
                        info["deeplinks"].append("%s://%s%s" % (sch, host or "", dt.get(ANDROID_NS + "path") or
                                                                dt.get(ANDROID_NS + "pathPrefix") or ""))
    # activity-alias は、その対象の Activity にまとめる
    acts = OrderedDict()
    for c in comps.values():
        info = acts.setdefault(c["target"], {"launcher": False, "actions": set(), "deeplinks": [],
                                             "module": c["module"], "set": c["set"]})
        info["launcher"] = info["launcher"] or c["launcher"]
        info["actions"] |= c["actions"]
        info["deeplinks"] += c["deeplinks"]
    return acts


def detect_sites(project, screens):
    """直接の遷移（クラスリテラル・Fragment の生成・画面クラスの static 呼び出し）を集める。"""
    sites = []
    for sf in project.files:
        text = sf.text
        seen = set()

        def add(pos, target, kind, how):
            d = sf.decl_at(pos)
            if d is None:
                return
            if pos >= d.kw_start and pos < d.header_end and not d.is_companion:
                return  # 宣言のヘッダ（親クラスの指定など）
            key = (pos, target)
            if key in seen:
                return
            seen.add(key)
            f = sf.fun_at(pos)
            sites.append(Site(sf, pos, d.owner, f[3] if f else None, target, kind, how))

        def line_text(pos):
            a = text.rfind("\n", 0, pos) + 1
            b = text.find("\n", pos)
            return sf.raw[a:b if b >= 0 else len(text)]

        for m in CLASS_LITERAL_RE.finditer(text):
            d = sf.decl_at(m.start())
            fq, used = project.resolve_chain(sf, d, [s.strip() for s in m.group(1).split(".")])
            if fq in screens:
                lt = line_text(m.start())
                kind = "result" if ("ForResult" in lt or ".launch(" in lt) else (
                    "intent" if screens[fq]["role"] == "activity" else screens[fq]["role"])
                add(m.start(), fq, kind, "%s::class" % fq.split(".")[-1] if sf.kotlin else "%s.class" % fq.split(".")[-1])
        for m in ANKO_RE.finditer(text):
            d = sf.decl_at(m.start())
            fq, _ = project.resolve_chain(sf, d, m.group(1).split("."))
            if fq in screens:
                add(m.start(), fq, "intent", m.group(0))
        ctor_re = KT_CTOR_CALL_RE if sf.kotlin else NEW_RE
        for m in ctor_re.finditer(text):
            if sf.kotlin and re.search(r"(?:class|object|interface|fun)\s+$", text[max(0, m.start() - 12):m.start()]):
                continue
            d = sf.decl_at(m.start())
            fq, used = project.resolve_chain(sf, d, m.group(1).split("."))
            if fq in screens and screens[fq]["role"] in ("fragment", "dialog") and used == len(m.group(1).split(".")):
                add(m.start(), fq, screens[fq]["role"], ("%s()" if sf.kotlin else "new %s()") % fq.split(".")[-1])
        for m in STATIC_CALL_RE.finditer(text):
            d = sf.decl_at(m.start())
            segs = [s.strip() for s in m.group(1).split(".")]
            fq, used = project.resolve_chain(sf, d, segs)
            if fq not in screens or used != len(segs):
                continue
            meth = m.group(2)
            info = screens[fq]
            if meth not in info["self_helpers"] and not SELF_HELPER_NAMES.match(meth):
                continue
            kind = "helper" if info["role"] == "activity" else info["role"]
            add(m.start(), fq, kind, "%s.%s()" % (fq.split(".")[-1], meth))
    return sites


def implicit_sites(project, acts):
    """Intent("独自のアクション") と、マニフェストの intent-filter の突き合わせ。"""
    action_to = defaultdict(list)
    for fq, info in acts.items():
        for a in info["actions"]:
            if not a.startswith("android.intent."):
                action_to[a].append(fq)
    if not action_to:
        return []
    out = []
    pat = re.compile(r"(?<![\w.])(?:new\s+)?Intent\s*\(|\.setAction\s*\(|\.action\s*=")
    for sf in project.files:
        for m in pat.finditer(sf.text):
            expr = read_expression(sf, m.end())
            first = split_top(expr)[0] if expr.strip() else ""
            val, ok = eval_string_expr(project, first, sf)
            if ok and val in action_to:
                d = sf.decl_at(m.start())
                if d is None:
                    continue
                f = sf.fun_at(m.start())
                for fq in action_to[val]:
                    out.append(Site(sf, m.start(), d.owner, f[3] if f else None, fq, "implicit",
                                    'Intent("%s")' % val))
    return out


def pick_in_module(table, mod, name):
    """{(モジュール, 名前): 値} から、同じモジュールのものを優先して値を選ぶ。なければほかのモジュールのもの。"""
    if (mod, name) in table:
        return table[(mod, name)]
    for (_, n), v in table.items():
        if n == name:
            return v
    return None


def navigation_edges(project, res_dirs):
    """res/navigation/*.xml の遷移 [(from, to, kind, how, 場所)]、
    {(モジュール, グラフ名): 開始画面}、{(モジュール, レイアウト名): (モジュール, グラフ名) or None}。
    同じ名前のグラフやレイアウトがモジュールをまたいで上書きし合わないよう、モジュールごとに持つ。"""
    graphs = OrderedDict()    # (モジュール, グラフ名) -> (XML のルート, パス)
    edges = []
    for d, mod, _ in res_dirs:
        nav = os.path.join(d, "navigation")
        if not os.path.isdir(nav):
            continue
        for f in sorted(os.listdir(nav)):
            path = os.path.join(nav, f)
            if not f.endswith(".xml") or is_excluded(project.root, path, project.excludes):
                continue
            try:
                root = ET.parse(path).getroot()
            except (ET.ParseError, OSError) as e:
                project.warnings.append("ナビゲーションのグラフを読めません: %s (%s)" % (path, e))
                continue
            graphs[(mod, f[:-4])] = (root, path)

    def rid(v):
        return (v or "").split("/")[-1]

    def dest_class(el, gmod, depth=0):
        if el.tag in ("navigation",):
            start = rid(el.get(APP_NS + "startDestination"))
            for c in el:
                if rid(c.get(ANDROID_NS + "id")) == start:
                    return dest_class(c, gmod, depth + 1)
            return None
        if el.tag == "include":
            g = pick_in_module(graphs, gmod, rid(el.get(APP_NS + "graph")))
            if g is not None and depth < 5:
                return dest_class(g[0], gmod, depth + 1)
            return None
        name = el.get(ANDROID_NS + "name")
        if not name:
            return None
        return name.replace("$", ".")

    starts = {}
    for (gmod, gname), (root, path) in graphs.items():
        rel = os.path.relpath(path, project.root).replace(os.sep, "/")
        all_dests = {}

        def walk(el):
            for c in el:
                i = rid(c.get(ANDROID_NS + "id"))
                if c.tag in ("fragment", "activity", "dialog", "navigation", "include") and i:
                    all_dests[i] = c
                if c.tag == "navigation":
                    walk(c)
        walk(root)
        sc = dest_class(root, gmod)
        if sc:
            starts[(gmod, gname)] = sc

        def handle(el):
            for c in el:
                if c.tag in ("fragment", "activity", "dialog"):
                    src = dest_class(c, gmod)
                    for a in c.findall("action"):
                        dst_id = rid(a.get(APP_NS + "destination"))
                        dst = dest_class(all_dests[dst_id], gmod) if dst_id in all_dests else None
                        if src and dst:
                            edges.append((src, dst, "navigation", "action %s" % rid(a.get(ANDROID_NS + "id")),
                                          "%s" % rel))
                elif c.tag == "action":
                    dst_id = rid(c.get(APP_NS + "destination"))
                    dst = dest_class(all_dests[dst_id], gmod) if dst_id in all_dests else None
                    if dst:
                        edges.append(("@graph:" + gname, dst, "navigation",
                                      "global action %s" % rid(c.get(ANDROID_NS + "id")), rel))
                elif c.tag == "navigation":
                    handle(c)
        handle(root)
    # NavHost を置いたレイアウト → グラフ
    # 同じ名前のレイアウトは、優先度の高いソースセットのもの（res_dirs の後ろ）で置き換えてから読む
    layouts = OrderedDict()
    for d, mod, _ in res_dirs:
        for sub in sorted(os.listdir(d)) if os.path.isdir(d) else []:
            if not sub.startswith("layout"):
                continue
            ld = os.path.join(d, sub)
            for f in sorted(os.listdir(ld)):
                path = os.path.join(ld, f)
                if f.endswith(".xml") and not is_excluded(project.root, path, project.excludes):
                    layouts[(mod, sub, f)] = path
    layout_graph = OrderedDict()
    for (mod, _, f), path in layouts.items():
        try:
            txt, _ = read_text(path)
        except OSError:
            continue
        m = re.search(r'navGraph\s*=\s*"@navigation/(\w+)"', txt)
        # navGraph のないレイアウトも None として持つ（ほかのモジュールの同名レイアウトで補わない）。
        # layout と layout-land など修飾子の違うものは、どれかに navGraph があれば使う
        layout_graph.setdefault((mod, f[:-4]), None)
        if m:
            layout_graph[(mod, f[:-4])] = (mod, m.group(1))
    return edges, starts, layout_graph


def screen_diagram(project, acts, res_dirs):
    # 画面クラスの判定
    screens = OrderedDict()
    for fq, d in project.classes.items():
        role = screen_role(project, d)
        if role and d.kind == "class":
            screens[fq] = {"role": role, "abstract": "abstract" in d.modifiers, "decl": d,
                           "self_helpers": set(), "manifest": fq in acts}
    for fq, info in acts.items():
        if fq not in screens:
            screens[fq] = {"role": "activity", "abstract": False, "decl": None, "self_helpers": set(),
                           "manifest": True, "external": True}
    # 自分自身を起動する static / companion のヘルパー（DetailActivity.start() など）
    sites = detect_sites(project, screens)
    for s in sites:
        if s.owner.fqn == s.target and s.fun is not None:
            screens[s.target]["self_helpers"].add(s.fun.name)
    sites = detect_sites(project, screens)
    sites += implicit_sites(project, acts)

    edges = OrderedDict()   # (from, to) -> {"kinds": [], "sure": bool, "evidence": []}
    evidence = []

    def add_edge(src, dst, kind, sure, how, sf=None, line=None, via=None):
        if src == dst:
            return
        e = edges.setdefault((src, dst), {"kinds": [], "sure": False, "labels": []})
        label = KIND_LABEL.get(kind, kind)
        if kind == "helper":
            label = how
        if via:
            label = via
        if label not in e["labels"]:
            e["labels"].append(label)
        e["sure"] = e["sure"] or sure
        evidence.append([short_name(src), short_name(dst), KIND_LABEL.get(kind, kind),
                         "確実" if sure else "推定", how + ((" / 経由: " + via) if via else ""),
                         "%s:%d" % (sf.rel, line) if sf else (line or "")])

    def short_name(fq):
        if fq.startswith("@graph:"):
            return "(%s のどこからでも)" % fq[7:]
        return fq.split(".")[-1]

    def concrete_screen(d):
        info = screens.get(d.fqn)
        return info is not None and not info["abstract"] and info.get("decl") is not None

    def outer_screen(d):
        p = d.parent
        while p is not None:
            if concrete_screen(p.owner):
                return p.owner
            p = p.parent
        return None

    # 経由（ヘルパー・Navigator・基底クラス・アダプター）の伝播
    pending = []
    for s in sites:
        if s.owner.fqn == s.target:
            continue   # 自分自身を起動するヘルパーの中身（呼び出し側で検出する）
        static_fun = s.fun is not None and (s.fun.static or s.owner.kind == "object")
        if concrete_screen(s.owner) and not static_fun:
            add_edge(s.owner.fqn, s.target, s.kind, s.kind != "implicit", s.how, s.sf, s.line)
            continue
        outer = outer_screen(s.owner)
        if outer is not None:
            kind = "viewpager" if screens.get(s.target) and is_pager_adapter(project, s.owner) else s.kind
            add_edge(outer.fqn, s.target, kind, True, s.how, s.sf, s.line,
                     via=s.owner.simple if kind != "viewpager" else "ViewPager (%s)" % s.owner.name)
            continue
        pending.append((s.owner, s.fun, s.target, s.kind, s.how, s.sf, s.line,
                        "%s.%s()" % (s.owner.name, s.fun.name) if s.fun else s.owner.name, 0))
    # 呼び出し元を探す（最大 4 段）
    done = set()
    while pending:
        owner, fun, target, kind, how, sf0, line0, via, depth = pending.pop(0)
        key = (owner.fqn, fun.name if fun else None, target)
        if key in done or depth > 4:
            continue
        done.add(key)
        callers, explicit = find_callers(project, owner, fun)
        pager = is_pager_adapter(project, owner)
        if not explicit and owner.fqn in screens and screens[owner.fqn]["abstract"]:
            # 基底クラスのライフサイクルなどで呼ばれる → 基底クラスのノードから描く
            add_edge(owner.fqn, target, kind, False, how, sf0, line0, via=via)
            continue
        for csf, cpos, cdecl, cfun in callers:
            vkind = "viewpager" if pager else kind
            vvia = ("ViewPager (%s)" % owner.name) if pager else via
            if concrete_screen(cdecl) and not (cfun and cfun.static):
                add_edge(cdecl.fqn, target, vkind, False, how + " ← %s:%d" % (csf.rel, csf.line(cpos)),
                         sf0, line0, via=vvia)
            else:
                outer = outer_screen(cdecl)
                if outer is not None:
                    add_edge(outer.fqn, target, vkind, False, how, sf0, line0, via=vvia)
                else:
                    pending.append((cdecl, cfun, target, vkind, how, sf0, line0,
                                    ("%s.%s() → " % (cdecl.name, cfun.name) if cfun else cdecl.name + " → ") + vvia,
                                    depth + 1))
    # Navigation
    nav_edges, nav_starts, layout_graph = navigation_edges(project, res_dirs)
    for src, dst, kind, how, rel in nav_edges:
        for fq in (src, dst):
            if fq not in screens and not fq.startswith("@graph:"):
                screens[fq] = {"role": "fragment", "abstract": False, "decl": None, "self_helpers": set(),
                               "manifest": False, "external": True}
        add_edge(src, dst, kind, True, how, None, rel)
    if layout_graph:
        for fq, info in list(screens.items()):
            d = info.get("decl")
            if d is None:
                continue
            body = d.file.raw[d.kw_start:d.end + 1]
            mod = d.file.module
            for lay in OrderedDict.fromkeys(n for _, n in layout_graph):
                binding = "".join(w.capitalize() for w in lay.split("_")) + "Binding"
                if ("R.layout." + lay) not in body and not re.search(r"\b%s\b" % binding, body):
                    continue
                ref = pick_in_module(layout_graph, mod, lay)
                if ref is None:
                    continue
                start = pick_in_module(nav_starts, ref[0], ref[1])
                if start:
                    add_edge(fq, start, "navstart", True, "@layout/%s の navGraph=%s" % (lay, ref[1]),
                             d.file, d.line)
                    if start not in screens:
                        screens[start] = {"role": "fragment", "abstract": False, "decl": None,
                                          "self_helpers": set(), "manifest": False, "external": True}

    # --- Mermaid ---
    ids = IdMaker()
    used = set()
    for a, b in edges:
        used.add(a)
        used.add(b)
    lines = ["flowchart LR",
             "  classDef launcher fill:#e8f5e9,stroke:#2e7d32,stroke-width:2px",
             "  classDef fragment fill:#e3f2fd,stroke:#1565c0",
             "  classDef dialog fill:#fff8e1,stroke:#f9a825",
             "  classDef base fill:#f3f3f3,stroke:#999,stroke-dasharray:4 3",
             "  classDef external fill:#fafafa,stroke:#bbb,color:#777"]

    def node(fq):
        if fq.startswith("@graph:"):
            nid = ids.get(fq, "graph_" + fq[7:])
            return '  %s(["%s"])' % (nid, q("%s（グローバルアクション）" % fq[7:]))
        info = screens.get(fq, {"role": "activity", "abstract": False})
        nid = ids.get(fq, fq.split(".")[-1])
        name = q(fq.split(".")[-1])
        role = info["role"]
        if info.get("abstract"):
            s = '  %s[["%s（基底クラス）"]]:::base' % (nid, name)
        elif role == "fragment":
            s = '  %s("%s"):::fragment' % (nid, name)
        elif role == "dialog":
            s = '  %s{{"%s"}}:::dialog' % (nid, name)
        else:
            s = '  %s["%s"]' % (nid, name)
            if acts.get(fq, {}).get("launcher"):
                s += ":::launcher"
        if info.get("external") and "launcher" not in s:
            s += ":::external"
        return s

    launchers = [fq for fq, i in acts.items() if i["launcher"]]
    if launchers:
        lines.append("  start((起動)):::launcher")
    for fq in screens:
        if fq in used:
            lines.append(node(fq))
    for fq in sorted(used - set(screens)):
        lines.append(node(fq))
    for fq in launchers:
        lines.append("  start --> %s" % ids.get(fq, fq.split(".")[-1]))
    for (a, b), e in edges.items():
        lab = "、".join(e["labels"][:2]) + (" ほか" if len(e["labels"]) > 2 else "")
        arrow = "-->" if e["sure"] else "-.->"
        lines.append('  %s %s|"%s"| %s' % (ids.get(a, a), arrow, q(lab), ids.get(b, b)))
    isolated = [fq for fq, i in screens.items() if fq not in used and not i.get("abstract")
                and (i.get("decl") is not None or i.get("manifest"))]
    if isolated:
        lines.append('  subgraph isolated["遷移が見つからない画面"]')
        lines.append("    direction TB")
        for fq in isolated:
            lines.append("  " + node(fq))
        lines.append("  end")
    notes = [
        "実線は確実な遷移（クラスの直接指定・ヘルパーの呼び出し・Navigation の XML）、点線は推定した遷移"
        "（Navigator・基底クラス・アダプターなどを経由したもの、暗黙的 Intent）です。",
        "四角は Activity、角の丸い四角は Fragment、六角形はダイアログ、二重線の四角は基底クラスです。"
        "緑の枠は起動時の画面（MAIN / LAUNCHER）です。",
    ]
    if isolated:
        notes.append("「遷移が見つからない画面」の %d 画面は、どこからも遷移が検出できなかった画面です。"
                     "独自の Navigator、リフレクション、通知やディープリンクからの起動などを確認してください。"
                     % len(isolated))
    deeplinks = [(fq.split(".")[-1], dl) for fq, i in acts.items() for dl in i["deeplinks"]]
    if deeplinks:
        notes.append("ディープリンク: " + "、".join("%s ← %s" % (a, b) for a, b in deeplinks[:20]))
    table = {"headers": ["遷移元", "遷移先", "種類", "確度", "検出した書き方", "場所"], "rows": evidence}
    return [Diagram("screen", "screens", "画面遷移図", "\n".join(lines) + "\n", notes, table)]


def is_pager_adapter(project, d):
    _, ext = project.ancestors(d)
    return any("PagerAdapter" in n or n == "FragmentStateAdapter" for n in ext)


def find_callers(project, owner, fun):
    """owner.fun を呼んでいる場所 [(sf, pos, Decl, Member or None)]。fun が None なら owner を参照している場所。"""
    out = []
    static = fun is not None and (fun.static or owner.kind == "object")
    if fun is not None:
        name = fun.name
        pat = re.compile(r"(?<![\w$])%s\s*\(" % re.escape(name))
        for sf in project.files:
            if name not in sf.text:
                continue
            for m in pat.finditer(sf.text):
                d = sf.decl_at(m.start())
                if d is None:
                    continue
                cd = d.owner
                if cd.fqn == owner.fqn and fun.body and fun.start <= m.start() <= fun.body[0]:
                    continue  # 宣言そのもの
                pre = sf.text[max(0, m.start() - 6):m.start()]
                if re.search(r"fun\s+$", pre):
                    continue
                f = sf.fun_at(m.start())
                if f and f[3] is fun:
                    continue  # 再帰
                if static:
                    before = sf.text[max(0, m.start() - 80):m.start()]
                    mm = re.search(r"([A-Za-z_][\w.]*?)\s*\.\s*(?:Companion\s*\.\s*)?$", before)
                    if mm:
                        fq, _ = project.resolve_chain(sf, d, mm.group(1).split("."))
                        if fq != owner.fqn:
                            continue
                    elif cd.fqn != owner.fqn:
                        continue
                else:
                    anc = [a.fqn for a in project.ancestors(cd)[0]]
                    if not (cd.fqn == owner.fqn or owner.fqn in anc or owner.fqn in cd.refs or
                            any(owner.fqn in project.classes[a].refs for a in anc if a in project.classes)):
                        continue
                out.append((sf, m.start(), cd, f[3] if f else None))
    if out:
        return out, True
    if not out:
        # フレームワークから呼ばれるメソッド（getItem など）→ owner を参照しているクラス
        for d in project.classes.values():
            if owner.fqn in d.refs and d.fqn != owner.fqn:
                sf = d.file
                line = d.refs[owner.fqn]
                pos = sf.starts[line - 1] if line - 1 < len(sf.starts) else d.kw_start
                f = sf.fun_at(pos)
                out.append((sf, pos, d, f[3] if f else None))
    return out, False


# ---------------------------------------------------------------------------
# ER 図: Realm
# ---------------------------------------------------------------------------
REALM_COLL_RE = re.compile(r"^(RealmList|RealmSet|RealmDictionary|RealmResults)\s*<\s*(.+?)\s*>$")


def er_name(s):
    return re.sub(r"[^\w-]", "_", s) or "_"


def er_type(t):
    t = t.replace("?", "").strip()
    m = REALM_COLL_RE.match(t)
    if m:
        inner = er_type(m.group(2))
        return {"RealmList": "%s[]", "RealmSet": "Set(%s)", "RealmDictionary": "Dictionary(%s)",
                "RealmResults": "Results(%s)"}[m.group(1)] % inner
    t = t.split(".")[-1] if re.match(r"^[\w.]+$", t) else t
    t = t.replace("<", "(").replace(">", ")").replace(",", "-").replace(" ", "")
    t = re.sub(r"[^\w\[\]()-]", "_", t)
    return t if re.match(r"^[A-Za-z_]", t) else "T_" + t


def realm_models(project):
    models = OrderedDict()
    for fq, d in project.classes.items():
        names = {n.split(".")[-1]: c for n, c in d.supers}
        kotlin_sdk = any(v.startswith("io.realm.kotlin.") for v in d.file.imports.values()) or \
            any(s.startswith("io.realm.kotlin") for s in d.file.star_imports)
        info = None
        rc = d.ann("RealmClass")
        if "EmbeddedRealmObject" in names:
            info = {"sdk": "Kotlin SDK", "embedded": True}
        elif "RealmObject" in names:
            sdk = "Kotlin SDK" if (kotlin_sdk or (d.kotlin and not names["RealmObject"])) else "Java SDK"
            info = {"sdk": sdk, "embedded": False}
        elif "RealmModel" in names or rc is not None:
            info = {"sdk": "Java SDK", "embedded": False}
        if info is None or d.kind not in ("class", "object"):
            continue
        if rc and re.search(r"embedded\s*=\s*true", rc):
            info["embedded"] = True
        info["decl"] = d
        models[fq] = info
    return models


def realm_fields(d):
    out = []
    for mem in d.members:
        if mem.kind != "prop" or mem.static or mem.getter or not mem.type and not mem.delegate:
            continue
        if mem.ann("Ignore") is not None or mem.ann("Transient") is not None or "transient" in mem.modifiers:
            continue
        if "static" in mem.modifiers:
            continue
        if mem.delegate and not re.match(r"backlinks\b", mem.delegate):
            continue
        out.append(mem)
    return out


def realm_groups(project, models):
    groups = OrderedDict()
    for sf in project.files:
        for m in re.finditer(r"@RealmModule\s*\(", sf.text):
            pe = match_paren(sf.text, m.end() - 1)
            args = sf.text[m.end():pe]
            d = None
            for dd in sf.decls:
                if dd.start <= m.start() <= dd.kw_start:
                    d = dd
            if re.search(r"allClasses\s*=\s*true", args):
                continue
            cls = []
            for mm in re.finditer(r"([\w.]+)\s*(?:::\s*class|\.\s*class)", args):
                fq, _ = project.resolve_chain(sf, d, mm.group(1).split("."))
                if fq in models:
                    cls.append(fq)
            if cls:
                groups["RealmModule " + (d.name if d else sf.rel)] = cls
        for m in re.finditer(r"RealmConfiguration\s*\.\s*(?:Builder|create)\s*\(", sf.text):
            pe = match_paren(sf.text, m.end() - 1)
            args = sf.text[m.end():pe]
            if "schema" not in args and "setOf" not in args:
                continue
            d = sf.decl_at(m.start())
            cls = []
            for mm in re.finditer(r"([\w.]+)\s*::\s*class", args):
                fq, _ = project.resolve_chain(sf, d, mm.group(1).split("."))
                if fq in models:
                    cls.append(fq)
            if cls:
                groups["schema %s:%d" % (sf.rel.split("/")[-1], sf.line(m.start()))] = cls
    return groups


def realm_diagrams(project):
    models = realm_models(project)
    if not models:
        return []
    names = defaultdict(int)
    for fq in models:
        names[fq.split(".")[-1]] += 1
    ent = {fq: er_name(fq.split(".")[-1] if names[fq.split(".")[-1]] == 1 else fq) for fq in models}
    entities, rels, backs = {}, [], []
    for fq, info in models.items():
        d = info["decl"]
        sf = d.file
        attrs = []
        for mem in realm_fields(d):
            t = (mem.type or "").strip()
            nullable = t.endswith("?")
            base = t.rstrip("?").strip()
            if mem.delegate:
                mm = re.match(r"backlinks\s*\(\s*([\w.]+)\s*::\s*(\w+)", mem.delegate)
                if mm:
                    src, _ = project.resolve_chain(sf, d, mm.group(1).split("."))
                    backs.append((src, mm.group(2), fq, mem.name))
                continue
            la = mem.ann("LinkingObjects")
            if la is not None:
                cm = REALM_COLL_RE.match(base)
                src = None
                if cm:
                    src, _ = project.resolve_chain(sf, d, cm.group(2).rstrip("?").split("."))
                backs.append((src, ann_string(la), fq, mem.name))
                continue
            cm = REALM_COLL_RE.match(base)
            target_t = cm.group(2).rstrip("?") if cm else base
            target, _ = project.resolve_chain(sf, d, re.sub(r"<.*", "", target_t).split("."))
            if target in models:
                many = bool(cm)
                rels.append([fq, target, many, models[target]["embedded"], mem.name, cm.group(1) if cm else ""])
                continue
            flags = []
            key = ""
            if mem.ann("PrimaryKey") is not None:
                key = "PK"
            if mem.ann("Index") is not None or mem.ann("FullText") is not None:
                flags.append("index")
            if mem.ann("Required") is not None:
                flags.append("required")
            if nullable:
                flags.append("null可")
            pn = mem.ann("PersistedName") or mem.ann("RealmField")
            if pn is not None and ann_string(pn):
                flags.append("保存名: " + ann_string(pn))
            attrs.append((er_type(t) if t else "Any", er_name(mem.name), key, ", ".join(flags)))
        entities[fq] = attrs
    # 逆参照をラベルに反映
    extra = []
    for src, field, owner, name in backs:
        hit = False
        for r in rels:
            if r[0] == src and r[1] == owner and r[4] == field:
                r[4] = "%s ⇄ %s" % (field, name)
                hit = True
        if not hit and src in models:
            extra.append((owner, src, name))
    groups = realm_groups(project, models)
    if not groups:
        groups = OrderedDict([("Realm", list(models))])
    else:
        rest = [fq for fq in models if not any(fq in g for g in groups.values())]
        if rest:
            groups["（スキーマの指定なし）"] = rest
    out = []
    for gname, members in groups.items():
        sel = set(members)
        lines = ["erDiagram"]
        for fq in members:
            info = models[fq]
            lines.append("  %s {" % ent[fq])
            for t, n, key, comment in entities[fq]:
                lines.append("    %s %s%s%s" % (t, n, " " + key if key else "", ' "%s"' % q(comment) if comment else ""))
            if not entities[fq]:
                lines.append('    _ _ "%s"' % ("埋め込み" if info["embedded"] else "フィールドなし"))
            lines.append("  }")
        for a, b, many, emb, label, coll in rels:
            if a not in sel or b not in sel:
                continue
            if emb:
                card = "||--o{" if many else "||--o|"
            else:
                card = "|o..o{" if many else "}o..o|"
            lines.append('  %s %s %s : "%s"' % (ent[a], card, ent[b], q(label + (" (%s)" % coll if coll else ""))))
        for owner, src, name in extra:
            if owner in sel and src in sel:
                lines.append('  %s |o..o{ %s : "%s"' % (ent[owner], ent[src], q(name + " (逆参照)")))
        notes = ["Realm のモデルクラス %d 個（%s）。" % (len(members), "、".join(sorted({models[f]["sdk"] for f in members}))),
                 "実線は埋め込みオブジェクト（親に含まれる）、点線はほかのオブジェクトへの参照です。"
                 "`}o..o|` は 1 件への参照、`|o..o{` は RealmList などの複数件への参照です。"
                 "「a ⇄ b」は、b が a の逆参照（@LinkingObjects / backlinks）であることを表します。"]
        emb = [fq.split(".")[-1] for fq in members if models[fq]["embedded"]]
        if emb:
            notes.append("埋め込みオブジェクト: " + "、".join(emb))
        out.append(Diagram("er", "er-realm-" + er_name(gname).lower().strip("_"),
                           "ER 図（Realm）: %s" % gname, "\n".join(lines) + "\n", notes))
    return out


# ---------------------------------------------------------------------------
# ER 図: SQLiteOpenHelper の CREATE TABLE
# ---------------------------------------------------------------------------


def sql_statements(project):
    """[(SQL, 完全に解決できたか, SourceFile, 行, 所属する Decl, 定数名 or None)]"""
    out = []
    for sf in project.files:
        if not re.search(r"(?i)(CREATE\s+(?:TEMP\w*\s+)?TABLE|ALTER\s+TABLE)", sf.raw):
            continue
        done = set()
        for m in re.finditer(r"(?i)(CREATE\s+(?:TEMP\w*\s+)?TABLE|ALTER\s+TABLE)", sf.raw):
            if sf.text[m.start()] != " ":
                continue   # 文字列リテラルの中だけ
            j = m.start()
            while j > 0 and sf.text[j - 1] not in "=(,;{}":
                j -= 1
            if j in done:
                continue
            done.add(j)
            expr = read_expression(sf, j)
            expr = re.sub(r"^\s*return\b", "", expr)
            val, ok = eval_string_expr(project, expr, sf)
            pre = sf.text[max(0, j - 80):j]
            cm = re.search(r"([A-Za-z_]\w*)\s*(?::\s*String\s*)?=$", pre.rstrip())
            d = sf.decl_at(m.start())
            out.append((val, ok, sf, sf.line(m.start()), d.owner if d else None, cm.group(1) if cm else None))
    return out


def sql_split(s):
    """SQL の列定義を、括弧と引用符（' " ` [ ]）の外のカンマで分割する。< > は括弧として扱わない。"""
    out, cur, depth, quote = [], [], 0, None
    for c in s:
        if quote:
            if c == quote:
                quote = None
        elif c in "'\"`":
            quote = c
        elif c == "[":
            quote = "]"
        elif c == "(":
            depth += 1
        elif c == ")":
            depth = max(0, depth - 1)
        elif c == "," and depth == 0:
            out.append("".join(cur))
            cur = []
            continue
        cur.append(c)
    if "".join(cur).strip():
        out.append("".join(cur))
    return out


def parse_create(sql):
    """CREATE TABLE を解析して (テーブル名, [列], [(列, 参照先テーブル, 参照先列)])"""
    m = re.search(r"(?is)CREATE\s+(?:TEMP(?:ORARY)?\s+)?TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?"
                  r"([`\"\[]?[\w{}.$]+[`\"\]]?)\s*\(", sql)
    if not m:
        return None
    name = m.group(1).strip('`"[]')
    pe = match_paren(sql, m.end() - 1)
    body = sql[m.end():pe]
    cols, fks, pks = [], [], set()
    for item in sql_split(body):
        it = " ".join(item.split())
        up = it.upper()
        if re.match(r"(CONSTRAINT\s+\S+\s+)?PRIMARY\s+KEY", up):
            mm = re.search(r"\((.*?)\)", it)
            if mm:
                pks |= {c.strip().strip('`"[]') for c in mm.group(1).split(",")}
            continue
        if re.match(r"(CONSTRAINT\s+\S+\s+)?FOREIGN\s+KEY", up):
            mm = re.search(r"(?i)\((.*?)\)\s*REFERENCES\s+([`\"\[]?[\w{}.$]+[`\"\]]?)\s*(?:\((.*?)\))?", it)
            if mm:
                fks.append((mm.group(1).strip().strip('`"[]'), mm.group(2).strip('`"[]'),
                            (mm.group(3) or "").strip().strip('`"[]'), True))
            continue
        if re.match(r"(CONSTRAINT|UNIQUE|CHECK)\b", up):
            continue
        parts = it.split(None, 1)
        if not parts:
            continue
        cname = parts[0].strip('`"[]')
        rest = parts[1] if len(parts) > 1 else ""
        tm = re.match(r"([A-Za-z_]\w*(?:\s*\([^)]*\))?)", rest)
        ctype = tm.group(1) if tm and tm.group(1).upper() not in ("PRIMARY", "NOT", "UNIQUE", "DEFAULT",
                                                                    "REFERENCES", "CHECK", "NULL") else ""
        rup = rest.upper()
        flags = []
        pk = "PRIMARY KEY" in rup
        if "AUTOINCREMENT" in rup:
            flags.append("AUTOINCREMENT")
        if "NOT NULL" in rup:
            flags.append("NOT NULL")
        if re.search(r"\bUNIQUE\b", rup):
            flags.append("UNIQUE")
        dm = re.search(r"(?i)\bDEFAULT\s+('[^']*'|\S+)", rest)
        if dm:
            flags.append("DEFAULT " + dm.group(1))
        rm = re.search(r"(?i)REFERENCES\s+([`\"\[]?[\w{}.$]+[`\"\]]?)\s*(?:\((.*?)\))?", rest)
        if rm:
            fks.append((cname, rm.group(1).strip('`"[]'), (rm.group(2) or "").strip(), True))
        cols.append({"name": cname, "type": ctype, "pk": pk, "flags": flags,
                     "notnull": "NOT NULL" in rup or pk})
    for c in cols:
        if c["name"] in pks:
            c["pk"] = True
    return name, cols, fks


def norm_table(n):
    n = n.lower().strip("{}")
    n = re.sub(r"^(?:table_|tbl_|tb_|t_|m_)", "", n)
    n = re.sub(r"(?:_table|_tbl|_master)$", "", n)
    if n.endswith("ies"):
        n = n[:-3] + "y"
    elif n.endswith("ses") or n.endswith("xes"):
        n = n[:-2]
    elif n.endswith("s") and not n.endswith("ss"):
        n = n[:-1]
    return n


def sql_diagrams(project):
    stmts = sql_statements(project)
    if not stmts:
        return []
    helpers = [d for d in project.classes.values()
               if "SQLiteOpenHelper" in project.ancestors(d)[1]]
    dbs = OrderedDict()      # グループ名 -> {"tables": OrderedDict, "notes": []}
    for sql, ok, sf, line, owner, const in stmts:
        group = None
        if owner is not None and owner in helpers:
            group = owner
        elif const:
            for h in helpers:
                if re.search(r"\b%s\b" % re.escape(const), h.file.text[h.kw_start:h.end + 1]):
                    group = h
                    break
        if group is None and len(helpers) == 1:
            group = helpers[0]
        gname = group.simple if group is not None else (owner.simple if owner is not None else sf.rel)
        db = dbs.setdefault(gname, {"tables": OrderedDict(), "fks": [], "unresolved": [], "alters": []})
        if not ok:
            db["unresolved"].append("%s:%d" % (sf.rel, line))
        for part in sql.split(";"):
            pc = parse_create(part)
            if pc:
                name, cols, fks = pc
                db["tables"][name] = {"cols": cols, "src": "%s:%d" % (sf.rel, line)}
                db["fks"] += [(name,) + fk for fk in fks]
                continue
            am = re.search(r"(?is)ALTER\s+TABLE\s+([`\"\[]?[\w{}.$]+[`\"\]]?)\s+ADD\s+(?:COLUMN\s+)?"
                           r"([`\"\[]?\w+[`\"\]]?)\s*([A-Za-z_]\w*)?", part)
            if am:
                db["alters"].append((am.group(1).strip('`"[]'), am.group(2).strip('`"[]'), am.group(3) or "",
                                     "%s:%d" % (sf.rel, line)))
    out = []
    for gname, db in dbs.items():
        for t, c, typ, _ in db["alters"]:
            if t in db["tables"] and not any(x["name"] == c for x in db["tables"][t]["cols"]):
                db["tables"][t]["cols"].append({"name": c, "type": typ, "pk": False, "flags": ["ALTER で追加"],
                                                "notnull": False})
        tables = db["tables"]
        ent = {t: er_name(t.strip("{}")) for t in tables}
        lines = ["erDiagram"]
        fk_cols = {(t, c) for t, c, _, _, _ in db["fks"]}
        inferred = []
        norm = {}
        for t in tables:
            norm.setdefault(norm_table(t), t)
        for t, info in tables.items():
            for c in info["cols"]:
                if (t, c["name"]) in fk_cols or c["pk"]:
                    continue
                mm = re.match(r"^(\w+?)_?(?:id|ID|Id)$", c["name"])
                if mm and mm.group(1):
                    cand = norm.get(norm_table(mm.group(1)))
                    if cand and cand != t:
                        inferred.append((t, c["name"], cand))
        inferred_cols = {(t, c) for t, c, _ in inferred}
        for t, info in tables.items():
            lines.append("  %s {" % ent[t])
            for c in info["cols"]:
                keys = []
                if c["pk"]:
                    keys.append("PK")
                if (t, c["name"]) in fk_cols or (t, c["name"]) in inferred_cols:
                    keys.append("FK")
                comment = ", ".join(c["flags"])
                lines.append("    %s %s%s%s" % (er_type(c["type"] or "ANY"), er_name(c["name"]),
                                                (" " + ", ".join(keys)) if keys else "",
                                                ' "%s"' % q(comment) if comment else ""))
            if not info["cols"]:
                lines.append('    _ _ "列を読み取れませんでした"')
            lines.append("  }")
        for t, col, rt, _, _ in db["fks"]:
            if rt not in tables:
                tables_lower = {x.lower(): x for x in tables}
                rt = tables_lower.get(rt.lower(), rt)
            if rt not in ent:
                ent[rt] = er_name(rt.strip("{}"))
            notnull = any(c["name"] == col and c["notnull"] for c in tables[t]["cols"])
            lines.append('  %s %s %s : "%s"' % (ent[t], "}o--||" if notnull else "}o--o|", ent[rt], q(col)))
        for t, col, rt in inferred:
            lines.append('  %s }o..o| %s : "%s"' % (ent[t], ent[rt], q("推定: " + col)))
        notes = ["%s の CREATE TABLE から作った ER 図です（%d テーブル）。" % (gname, len(tables)),
                 "実線は REFERENCES / FOREIGN KEY で宣言された外部キー、点線は列名（`xxx_id` など）から推定した関係です。"]
        if db["unresolved"]:
            notes.append("文字列の一部を解決できなかった SQL があります（`{名前}` と表示しています）: "
                         + "、".join(db["unresolved"][:10]))
        rows = [[t, ent[t], len(i["cols"]), i["src"]] for t, i in tables.items()]
        out.append(Diagram("er", "er-sql-" + er_name(gname).lower(), "ER 図（SQLite）: %s" % gname,
                           "\n".join(lines) + "\n", notes,
                           {"headers": ["テーブル", "図の名前", "列の数", "CREATE TABLE の場所"], "rows": rows}))
    return out


# ---------------------------------------------------------------------------
# Retrofit → OpenAPI 3.0
# ---------------------------------------------------------------------------
HTTP_METHODS = ("GET", "POST", "PUT", "DELETE", "PATCH", "HEAD", "OPTIONS")
WRAPPERS = {"Call", "Response", "Single", "Observable", "Flowable", "Maybe", "Deferred", "Flow",
            "LiveData", "CompletableFuture", "Result", "ListenableFuture", "Optional"}
NO_CONTENT = {"Unit", "Void", "void", "Completable", "Nothing"}
PRIMITIVES = {
    "String": {"type": "string"}, "CharSequence": {"type": "string"}, "Char": {"type": "string"},
    "char": {"type": "string"}, "Character": {"type": "string"}, "UUID": {"type": "string", "format": "uuid"},
    "Int": {"type": "integer", "format": "int32"}, "int": {"type": "integer", "format": "int32"},
    "Integer": {"type": "integer", "format": "int32"}, "Short": {"type": "integer"}, "short": {"type": "integer"},
    "Byte": {"type": "integer"}, "byte": {"type": "integer"},
    "Long": {"type": "integer", "format": "int64"}, "long": {"type": "integer", "format": "int64"},
    "BigInteger": {"type": "integer"},
    "Float": {"type": "number", "format": "float"}, "float": {"type": "number", "format": "float"},
    "Double": {"type": "number", "format": "double"}, "double": {"type": "number", "format": "double"},
    "BigDecimal": {"type": "number"}, "Number": {"type": "number"},
    "Boolean": {"type": "boolean"}, "boolean": {"type": "boolean"},
    "Date": {"type": "string", "format": "date-time"}, "LocalDateTime": {"type": "string", "format": "date-time"},
    "ZonedDateTime": {"type": "string", "format": "date-time"}, "OffsetDateTime": {"type": "string", "format": "date-time"},
    "Instant": {"type": "string", "format": "date-time"}, "LocalDate": {"type": "string", "format": "date"},
    "ResponseBody": {"type": "string", "format": "binary"}, "RequestBody": {"type": "string", "format": "binary"},
    "Part": {"type": "string", "format": "binary"}, "File": {"type": "string", "format": "binary"},
    "ByteArray": {"type": "string", "format": "binary"},
    "Any": {}, "Object": {}, "JsonObject": {"type": "object"}, "JsonElement": {}, "JSONObject": {"type": "object"},
    "JsonArray": {"type": "array", "items": {}}, "JSONArray": {"type": "array", "items": {}},
}
ARRAYS = {"List", "MutableList", "ArrayList", "LinkedList", "Set", "MutableSet", "HashSet", "LinkedHashSet",
          "Collection", "Iterable", "Array", "Sequence"}
MAPS = {"Map", "MutableMap", "HashMap", "LinkedHashMap", "TreeMap"}


def parse_type(t):
    """'List<Foo?>?' -> ('List', [('Foo', [], True)], True)"""
    t = t.strip()
    nullable = t.endswith("?")
    t = t.rstrip("?").strip()
    t = re.sub(r"^(?:out|in)\s+", "", t)
    t = re.sub(r"^@\S+\s+", "", t)
    if t.endswith("[]"):
        return ("Array", [parse_type(t[:-2])], nullable)
    if t.endswith("..."):
        return ("Array", [parse_type(t[:-3])], nullable)
    m = re.match(r"^([\w.]+)\s*(?:<(.*)>)?$", t, re.S)
    if not m:
        return (t, [], nullable)
    args = [parse_type(a) for a in split_top(m.group(2))] if m.group(2) else []
    return (m.group(1), args, nullable)


def type_str(pt):
    n, args, nl = pt
    return n.split(".")[-1] + ("<%s>" % ", ".join(type_str(a) for a in args) if args else "") + ("?" if nl else "")


class SchemaBuilder:
    def __init__(self, project):
        self.project = project
        self.schemas = OrderedDict()
        self.names = {}

    def schema(self, pt, sf, ctx, bindings=None):
        sc = self._schema(pt, sf, ctx, bindings or {})
        if pt[2]:
            # OpenAPI 3.0 では $ref の隣の nullable は無視されるので、allOf で包む
            sc = {"allOf": [sc], "nullable": True} if "$ref" in sc else dict(sc, nullable=True)
        return sc

    def _schema(self, pt, sf, ctx, bindings):
        name, args, _ = pt
        simple = name.split(".")[-1]
        if name in bindings:
            return bindings[name]
        if simple in WRAPPERS and args:
            return self.schema(args[0], sf, ctx, bindings)
        if simple in ARRAYS or name == "kotlin.Array":
            return {"type": "array", "items": self.schema(args[0], sf, ctx, bindings) if args else {}}
        if simple in ("IntArray", "LongArray"):
            return {"type": "array", "items": PRIMITIVES["Int" if simple == "IntArray" else "Long"]}
        if simple in MAPS:
            return {"type": "object",
                    "additionalProperties": self.schema(args[1], sf, ctx, bindings) if len(args) > 1 else {}}
        fq, _ = self.project.resolve_chain(sf, ctx, name.split("."))
        if fq and fq in self.project.classes:
            d = self.project.classes[fq]
            arg_schemas = [self.schema(a, sf, ctx, bindings) for a in args]
            ref_name = self.ensure(d, arg_schemas)
            return {"$ref": "#/components/schemas/" + ref_name}
        if simple in PRIMITIVES:
            return dict(PRIMITIVES[simple])
        return {"description": "プロジェクト外の型: %s" % type_str(pt)}

    @staticmethod
    def label(sc):
        """型引数のスキーマから、コンポーネント名に使う短い名前を作る。"""
        if "$ref" in sc:
            return sc["$ref"].rsplit("/", 1)[-1]
        if "allOf" in sc:
            return SchemaBuilder.label(sc["allOf"][0])
        t = sc.get("type")
        if t == "array":
            return "List" + SchemaBuilder.label(sc.get("items") or {})
        if t == "object":
            return "Map" + SchemaBuilder.label(sc.get("additionalProperties") or {})
        named = {"int32": "Int", "int64": "Long", "float": "Float", "double": "Double"}
        if sc.get("format") in named:
            return named[sc["format"]]
        return (t or "Any").capitalize()

    def ensure(self, d, arg_schemas):
        # 書かれた型名（T など）ではなく、解決したスキーマで区別する
        key = (d.fqn, json.dumps(arg_schemas, sort_keys=True))
        if key in self.names:
            return self.names[key]
        base = d.simple.replace(".", "_") + "".join("_" + re.sub(r"\W", "", self.label(a)) for a in arg_schemas)
        used = set(self.names.values())
        name, n = base, 2
        if name in used:
            name = d.fqn.replace(".", "_") + base[len(d.simple):]
        while name in used:
            name, n = "%s_%d" % (base, n), n + 1
        self.names[key] = name
        self.schemas[name] = {}
        bindings = dict(zip(d.type_params, arg_schemas))
        self.schemas[name] = self.build(d, bindings)
        return name

    def inherited(self, d, bindings, seen):
        """[(クラス, そのクラスの型パラメーターの束縛)]。d 自身から祖先へ、親に渡した型引数を順に解決する。"""
        out = [(d, bindings)]
        seen.add(d.fqn)
        for fq in d.super_fqns:
            sd = self.project.classes.get(fq)
            if sd is None or fq in seen:
                continue
            args = d.super_args_fq.get(fq, [])
            sb = {tp: self.schema(parse_type(a), d.file, d, bindings) for tp, a in zip(sd.type_params, args)}
            out += self.inherited(sd, sb, seen)
        return out

    def build(self, d, bindings):
        sf = d.file
        if d.kind == "enum":
            vals = []
            for n, anns in d.enum_constants:
                v = None
                for an, args in anns:
                    if an in ("SerializedName", "Json", "SerialName", "JsonProperty"):
                        v = ann_string(args)
                vals.append(v or n)
            return {"type": "string", "enum": vals, "x-source": "%s:%d" % (sf.rel, d.line)}
        props, required = OrderedDict(), []
        for c, cb in reversed(self.inherited(d, bindings, set())):
            for mem in c.members:
                if mem.kind != "prop" or mem.static or mem.getter or not mem.type:
                    continue
                if mem.delegate or "transient" in mem.modifiers or mem.ann("Transient") is not None:
                    continue
                if mem.ann("Ignore") is not None or "static" in mem.modifiers:
                    continue
                if c.kotlin and not mem.ctor and not mem.init and "lateinit" not in mem.modifiers \
                        and "abstract" not in mem.modifiers:
                    continue
                jn = mem.name
                for an, args in mem.annotations:
                    if an in ("SerializedName", "Json", "SerialName", "JsonProperty"):
                        jn = ann_string(args) or jn
                pt = parse_type(mem.type)
                props[jn] = self.schema(pt, c.file, c, cb)
                if c.kotlin and not pt[2] and not mem.init:
                    required.append(jn)
        out = OrderedDict([("type", "object")])
        if required:
            out["required"] = required
        out["properties"] = props
        out["x-source"] = "%s:%d" % (sf.rel, d.line)
        return out


def api_docs(project, title, variant):
    sb = SchemaBuilder(project)
    abs_ops = []              # パスが / で始まる操作（baseUrl のパスの部分を置き換える）
    paths = OrderedDict()
    rows = []
    tags = []
    conflicts = []
    for d in project.classes.values():
        if d.kind != "interface":
            continue
        sf = d.file
        ops = []
        for mem in d.members:
            if mem.kind != "fun":
                continue
            method, path_expr = None, None
            for an, args in mem.annotations:
                if an in HTTP_METHODS:
                    method, path_expr = an, args
                elif an == "HTTP":
                    mm = re.search(r'method\s*=\s*"(\w+)"', args or "")
                    method = mm.group(1).upper() if mm else "GET"
                    pm = re.search(r'path\s*=\s*(.+?)(?:,\s*\w+\s*=|$)', args or "", re.S)
                    path_expr = pm.group(1) if pm else '""'
            if not method:
                continue
            ops.append((mem, method, path_expr))
        if not ops:
            continue
        tags.append(OrderedDict([("name", d.simple), ("description", "%s:%d" % (sf.rel, d.line))]))
        for mem, method, path_expr in ops:
            expr = re.sub(r"^\s*(?:value\s*=\s*)", "", path_expr or '""').strip()
            path, ok = eval_string_expr(project, expr, sf) if expr else ("", True)
            notes = []
            if not ok:
                notes.append("パスの一部を解決できませんでした")
            op = OrderedDict()
            op["tags"] = [d.simple]
            op["operationId"] = "%s_%s" % (d.simple.replace(".", "_"), mem.name)
            params, form, multipart = [], OrderedDict(), OrderedDict()
            body = None
            dynamic = False
            fixed_q = []
            server = None
            absolute = path.startswith("/")
            if re.match(r"^https?://", path):
                mm = re.match(r"^(https?://[^/]+)(.*)$", path)
                server, path = mm.group(1), mm.group(2)
            if "?" in path:
                path, qs = path.split("?", 1)
                for kv in qs.split("&"):
                    if kv:
                        k, _, v = kv.partition("=")
                        fixed_q.append((k, v))
            form_enc = mem.ann("FormUrlEncoded") is not None
            mp = mem.ann("Multipart") is not None
            for p in mem.params:
                anns = dict(p.annotations)
                pt = parse_type(p.type)
                required = d.kotlin and not pt[2] and not p.default
                if "Path" in anns:
                    params.append(OrderedDict([("name", ann_string(anns["Path"]) or p.name), ("in", "path"),
                                               ("required", True), ("schema", sb.schema(pt, sf, d))]))
                elif "Query" in anns:
                    sc = sb.schema(pt, sf, d)
                    params.append(OrderedDict([("name", ann_string(anns["Query"]) or p.name), ("in", "query"),
                                               ("required", bool(required)), ("schema", sc)]))
                elif "QueryMap" in anns:
                    notes.append("@QueryMap（任意のクエリ）: %s" % p.name)
                elif "Header" in anns:
                    params.append(OrderedDict([("name", ann_string(anns["Header"]) or p.name), ("in", "header"),
                                               ("required", bool(required)), ("schema", sb.schema(pt, sf, d))]))
                elif "HeaderMap" in anns:
                    notes.append("@HeaderMap（任意のヘッダー）: %s" % p.name)
                elif "Body" in anns:
                    body = sb.schema(pt, sf, d)
                elif "Field" in anns:
                    form[ann_string(anns["Field"]) or p.name] = sb.schema(pt, sf, d)
                elif "FieldMap" in anns:
                    notes.append("@FieldMap（任意のフォーム項目）: %s" % p.name)
                elif "Part" in anns:
                    multipart[ann_string(anns["Part"]) or p.name] = sb.schema(pt, sf, d)
                elif "PartMap" in anns:
                    notes.append("@PartMap（任意のマルチパート）: %s" % p.name)
                elif "Url" in anns:
                    dynamic = True
            for k, v in fixed_q:
                params.append(OrderedDict([("name", k), ("in", "query"), ("required", True),
                                           ("schema", OrderedDict([("type", "string"), ("enum", [v])]))]))
            for hv in [] if mem.ann("Headers") is None else string_literals(mem.ann("Headers")):
                k, _, v = hv.partition(":")
                params.append(OrderedDict([("name", k.strip()), ("in", "header"), ("required", True),
                                           ("schema", OrderedDict([("type", "string"), ("enum", [v.strip()])]))]))
            if dynamic:
                path = "/x-dynamic-url/" + op["operationId"]
                notes.append("@Url（実行時に URL を渡す）")
            if not path.startswith("/"):
                path = "/" + path
            if params:
                op["parameters"] = params
            if body is not None:
                op["requestBody"] = OrderedDict([("content", OrderedDict([("application/json",
                                                                          {"schema": body})]))])
            elif form or form_enc:
                op["requestBody"] = OrderedDict([("content", OrderedDict([("application/x-www-form-urlencoded", {
                    "schema": OrderedDict([("type", "object"), ("properties", form)])})]))])
            elif multipart or mp:
                op["requestBody"] = OrderedDict([("content", OrderedDict([("multipart/form-data", {
                    "schema": OrderedDict([("type", "object"), ("properties", multipart)])})]))])
            ret = parse_type(mem.type or "Unit")
            inner = ret
            while inner[0].split(".")[-1] in WRAPPERS and inner[1]:
                inner = inner[1][0]
            if inner[0].split(".")[-1] in NO_CONTENT or (mem.type is None):
                op["responses"] = OrderedDict([("200", {"description": "OK（本文なし）"})])
            else:
                op["responses"] = OrderedDict([("200", OrderedDict([
                    ("description", "OK"),
                    ("content", OrderedDict([("application/json", {"schema": sb.schema(inner, sf, d)})]))]))])
            if server:
                op["servers"] = [{"url": server}]
            elif absolute:
                abs_ops.append(op)
            if notes:
                op["description"] = "\n".join(notes)
            op["x-source"] = "%s:%d" % (sf.rel, mem.line)
            item = paths.setdefault(path, OrderedDict())
            lm = method.lower()
            if lm in item:
                conflicts.append("%s %s（%s と %s）" % (method, path, item[lm]["operationId"], op["operationId"]))
            else:
                item[lm] = op
            req = type_str(parse_type(next((p.type for p in mem.params if "Body" in dict(p.annotations)), ""))) \
                if any("Body" in dict(p.annotations) for p in mem.params) else ("form" if form else
                                                                                ("multipart" if multipart else ""))
            rows.append([method, path, "%s.%s" % (d.simple, mem.name), req,
                         type_str(inner) if inner[0].split(".")[-1] not in NO_CONTENT and mem.type else "",
                         "%s:%d" % (sf.rel, mem.line)])
    if not rows:
        return [], None
    servers = []
    for sf in project.files:
        for m in re.finditer(r"\.\s*baseUrl\s*\(", sf.text):
            expr = read_expression(sf, m.end())
            val, ok = eval_string_expr(project, expr, sf)
            if val and re.match(r"^https?://", val) and val not in [s["url"] for s in servers]:
                servers.append(OrderedDict([("url", val.rstrip("/")),
                                            ("description", "%s:%d" % (sf.rel, sf.line(m.start())))]))
    # Retrofit では、/ で始まるパスは baseUrl のホストだけを使い、baseUrl のパスの部分を捨てる
    origins = []
    for sv in servers:
        mm = re.match(r"^(https?://[^/]+)(/.*)?$", sv["url"])
        if mm and mm.group(2) and mm.group(2) != "/" and mm.group(1) not in [o["url"] for o in origins]:
            origins.append(OrderedDict([("url", mm.group(1)),
                                        ("description", "パスが / で始まるため、baseUrl のパスの部分は使われません")]))
    if origins:
        for op in abs_ops:
            op["servers"] = origins
    doc = OrderedDict()
    doc["openapi"] = "3.0.3"
    doc["info"] = OrderedDict([
        ("title", "%s API（ソースから推定）" % title),
        ("version", variant or "unknown"),
        ("description", "android-mermaid が Retrofit のインターフェースから自動生成したものです。"
                        "エラー時のレスポンス、Interceptor で付けるヘッダーや認証、@Url の実際の URL は含みません。"),
    ])
    if servers:
        doc["servers"] = servers
    doc["tags"] = tags
    doc["paths"] = paths
    if sb.schemas:
        doc["components"] = OrderedDict([("schemas", sb.schemas)])
    notes = ["Retrofit のインターフェース %d 個、エンドポイント %d 個。OpenAPI 3.0 の YAML を `openapi.yaml` に出力しました。"
             % (len(tags), len(rows))]
    if servers:
        notes.append("baseUrl: " + "、".join(s["url"] for s in servers))
    else:
        notes.append("baseUrl を文字列として読み取れませんでした。")
    if conflicts:
        notes.append("同じメソッドとパスの組み合わせが複数あるため、最初のものだけを YAML に入れました: " + "、".join(conflicts))
    table = {"headers": ["メソッド", "パス", "インターフェース.関数", "リクエスト", "レスポンス", "場所"], "rows": rows}
    return [Diagram("api", "api", "API ドキュメント（Retrofit）", None, notes, table)], doc


def to_yaml(obj, indent=0):
    sp = "  " * indent
    out = []
    key_ok = re.compile(r"^[A-Za-z_$][\w.$-]*$")

    def scalar(v):
        if v is True:
            return "true"
        if v is False:
            return "false"
        if v is None:
            return "null"
        if isinstance(v, (int, float)):
            return str(v)
        return json.dumps(str(v), ensure_ascii=False)

    def key(k):
        return k if key_ok.match(k) and k not in ("true", "false", "null", "yes", "no", "on", "off", "y", "n") \
            else json.dumps(k, ensure_ascii=False)

    if isinstance(obj, dict):
        if not obj:
            return sp + "{}\n"
        for k, v in obj.items():
            if isinstance(v, dict) and v:
                out.append("%s%s:\n%s" % (sp, key(k), to_yaml(v, indent + 1)))
            elif isinstance(v, list) and v:
                out.append("%s%s:\n%s" % (sp, key(k), to_yaml(v, indent + 1)))
            elif isinstance(v, dict):
                out.append("%s%s: {}\n" % (sp, key(k)))
            elif isinstance(v, list):
                out.append("%s%s: []\n" % (sp, key(k)))
            else:
                out.append("%s%s: %s\n" % (sp, key(k), scalar(v)))
        return "".join(out)
    if isinstance(obj, list):
        for v in obj:
            if isinstance(v, (dict, list)) and v:
                inner = to_yaml(v, indent + 1)
                out.append("%s- %s" % (sp, inner.lstrip()))
            elif isinstance(v, dict):
                out.append("%s- {}\n" % sp)
            elif isinstance(v, list):
                out.append("%s- []\n" % sp)
            else:
                out.append("%s- %s\n" % (sp, scalar(v)))
        return "".join(out)
    return sp + scalar(obj) + "\n"


# ---------------------------------------------------------------------------
# 出力
# ---------------------------------------------------------------------------
CATEGORY_FILES = OrderedDict([("class", ("classes.md", "クラス図")), ("screen", ("screens.md", "画面遷移図")),
                              ("er", ("er.md", "ER 図")), ("api", ("api.md", "API ドキュメント"))])


def edge_count(code):
    if not code:
        return 0
    return len(re.findall(r"(?m)^\s*\S+\s+(?:<\|--|<\|\.\.|-->|\.\.>|-\.->|[|}][|o](?:--|\.\.)[o|][|{])", code))


def md_table(t):
    def cell(v):
        return str(v).replace("|", "\\|").replace("\n", " ")
    out = ["| " + " | ".join(t["headers"]) + " |", "|" + "---|" * len(t["headers"])]
    for r in t["rows"]:
        out.append("| " + " | ".join(cell(c) for c in r) + " |")
    return "\n".join(out) + "\n"


def write_outputs(out_dir, diagrams, openapi, meta, html):
    os.makedirs(os.path.join(out_dir, "mmd"), exist_ok=True)
    written = []
    for d in diagrams:
        d.big = bool(d.code) and (len(d.code) > MERMAID_MAX_TEXT or edge_count(d.code) > MERMAID_MAX_EDGES)
        if d.big:
            d.notes.append("この図は Mermaid の既定の上限（%d 文字・%d 本の線）を超えています（%d 文字・%d 本）。"
                           "GitHub などでは表示できないことがあります。`--html` の HTML で見るか、`--focus` で絞り込んでください。"
                           % (MERMAID_MAX_TEXT, MERMAID_MAX_EDGES, len(d.code), edge_count(d.code)))
    for cat, (fname, label) in CATEGORY_FILES.items():
        items = [d for d in diagrams if d.category == cat]
        if not items:
            continue
        parts = ["# %s: %s\n" % (label, meta["title"]),
                 "android-mermaid で生成（バリアント: `%s`、%s）。\n" % (meta["variant"], meta["generated"])]
        if len(items) > 1:
            parts.append("\n".join("- [%s](#%s)" % (d.title, anchor(d.title)) for d in items) + "\n")
        for d in items:
            parts.append("\n## %s\n" % d.title)
            for n in d.notes:
                parts.append("- %s\n" % n)
            if d.code:
                parts.append("\n```mermaid\n%s```\n" % d.code)
                path = os.path.join(out_dir, "mmd", d.key + ".mmd")
                with open(path, "w", encoding="utf-8", newline="\n") as f:
                    f.write(d.code)
            if d.table and d.table["rows"]:
                parts.append("\n" + md_table(d.table))
        path = os.path.join(out_dir, fname)
        with open(path, "w", encoding="utf-8", newline="\n") as f:
            f.write("".join(parts))
        written.append(path)
    if openapi:
        path = os.path.join(out_dir, "openapi.yaml")
        with open(path, "w", encoding="utf-8", newline="\n") as f:
            f.write("# android-mermaid が Retrofit のインターフェースから生成（バリアント: %s）\n" % meta["variant"])
            f.write(to_yaml(openapi))
        written.append(path)
    # 目次
    idx = ["# 設計図: %s\n" % meta["title"],
           "android-mermaid で生成（バリアント: `%s`、%s）。\n" % (meta["variant"], meta["generated"]),
           "| 種類 | ファイル | 図の数 |", "|---|---|---|"]
    for cat, (fname, label) in CATEGORY_FILES.items():
        n = len([d for d in diagrams if d.category == cat])
        if n:
            if cat == "api":
                n = "エンドポイント %d" % sum(len(d.table["rows"]) for d in diagrams if d.category == cat and d.table)
            idx.append("| %s | [%s](%s) | %s |" % (label, fname, fname, n))
    if openapi:
        idx.append("| OpenAPI | [openapi.yaml](openapi.yaml) | - |")
    idx.append("\n## 解析した内容\n")
    for k, v in meta["summary"]:
        idx.append("- %s: %s" % (k, v))
    if meta["warnings"]:
        idx.append("\n## 警告\n")
        idx += ["- " + w for w in meta["warnings"]]
    path = os.path.join(out_dir, "README.md")
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write("\n".join(idx) + "\n")
    written.insert(0, path)
    if html:
        path = os.path.join(out_dir, "diagrams.html")
        write_html(path, diagrams, meta)
        written.append(path)
    return written


def anchor(title):
    a = title.strip().lower()
    a = re.sub(r"[^\w\- ]", "", a, flags=re.U)
    return a.replace(" ", "-")


def write_html(path, diagrams, meta):
    with open(TEMPLATE_PATH, "r", encoding="utf-8") as f:
        tpl = f.read()
    with open(MERMAID_JS_PATH, "r", encoding="utf-8") as f:
        js = f.read()
    data = {"title": meta["title"], "variant": meta["variant"], "generated": meta["generated"],
            "warnings": meta["warnings"],
            "diagrams": [{"category": d.category, "key": d.key, "title": d.title, "code": d.code,
                          "notes": d.notes, "table": d.table, "big": d.big} for d in diagrams]}
    # <script> の中に置くので、< を JSON として正しい \u003c にする（</script> や <!-- で途切れないように）
    payload = json.dumps(data, ensure_ascii=False).replace("<", "\\u003c")
    js = re.sub(r"</(script)", r"<\\/\1", js, flags=re.I)
    out = tpl.replace("__TITLE__", meta["title"].replace("&", "&amp;").replace("<", "&lt;"))
    a, _, b = out.partition("__DATA__")
    b1, _, b2 = b.partition("__MERMAID__")
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(a + payload + b1 + js + b2)


# ---------------------------------------------------------------------------
# メイン
# ---------------------------------------------------------------------------
def analyze(root, opts):
    quiet = opts.quiet
    modules = find_modules(root, opts.exclude)
    project = Project()
    project.root = root
    project.excludes = opts.exclude
    for mod in modules.values():
        project.warnings += mod.warnings
    chosen, all_variants, per_module = choose_variant(modules, opts.variant, quiet)
    sources, manifests, res_dirs = collect_sources(root, modules, per_module, opts.src_dir, opts.exclude)
    log("解析: %d ファイル（バリアント %s）" % (len(sources), chosen), quiet)
    enc_count = defaultdict(int)
    for path, rel, mod, set_name in sources:
        sf = SourceFile(path, rel, mod, set_name)
        try:
            parse_file(sf)
        except Exception as e:  # 1 ファイルの失敗で全体を止めない
            project.warnings.append("解析に失敗しました: %s (%s: %s)" % (rel, type(e).__name__, e))
            continue
        enc_count[sf.encoding] += 1
        project.add(sf)
    # 同じ fqn のクラスが複数（バリアントの指定漏れなど）
    dup = defaultdict(list)
    for sf in project.files:
        for d in sf.decls:
            if not d.is_companion:
                dup[d.fqn].append(sf.rel)
    for fq, rels in dup.items():
        if len(set(rels)) > 1:
            project.warnings.append("同じクラス %s が複数のファイルにあります: %s" % (fq, ", ".join(sorted(set(rels)))))
    for rel_dir, mod in modules.items():
        fl, bt = per_module.get(rel_dir, ((), None))
        if mod.has_android:
            fields = mod.fields_for(fl, bt)
            project.module_fields[mod] = fields
            ns = mod.namespace or mod.application_id
            if ns:
                project.ns_fields[ns + ".BuildConfig"] = fields
            for k, v in fields.items():
                project.build_fields.setdefault(k, v)
    project.resolve_supers()
    project.collect_refs()
    project.collect_string_consts()
    acts = parse_manifests(project, manifests)
    kinds = opts.only
    diagrams, openapi = [], None
    if "class" in kinds:
        diagrams += class_diagrams(project, opts)
    if "screen" in kinds:
        diagrams += screen_diagram(project, acts, res_dirs)
    if "er" in kinds:
        diagrams += realm_diagrams(project)
        diagrams += sql_diagrams(project)
    if "api" in kinds:
        docs, openapi = api_docs(project, opts.title or os.path.basename(os.path.abspath(root)), chosen)
        diagrams += docs
    summary = [
        ("ルート", os.path.basename(os.path.abspath(root))),
        ("バリアント", chosen),
        ("モジュール", ", ".join("%s（%s）" % (m.name, "+".join(m.source_set_names(*per_module.get(r, ((), None)))))
                              for r, m in sorted(modules.items()))),
        ("ソースファイル", "%d（%s）" % (len(project.files), "、".join("%s: %d" % kv for kv in sorted(enc_count.items())))),
        ("クラス", str(len(project.classes))),
        ("マニフェストの Activity", str(len(acts))),
    ]
    if enc_count.get("cp932"):
        project.warnings.append("%d ファイルを Shift_JIS（CP932）として読みました" % enc_count["cp932"])
    return project, diagrams, openapi, chosen, summary, modules, all_variants


def parse_args(argv):
    ap = argparse.ArgumentParser(
        description="Android プロジェクトのソースから Mermaid の設計図（クラス図・画面遷移図・ER 図）と "
                    "Retrofit の API ドキュメント（OpenAPI）を作ります。ネットワーク通信はしません。")
    ap.add_argument("root", help="Android プロジェクトのルートディレクトリ")
    ap.add_argument("-o", "--output", default="mermaid-out", help="出力先のディレクトリ（既定: ./mermaid-out）")
    ap.add_argument("--variant", help="解析するビルドバリアント（例: freeProdDebug）。省略時は最初の debug のバリアント")
    ap.add_argument("--list-variants", action="store_true", help="見つかったバリアントを表示して終了します")
    ap.add_argument("--only", default=",".join(ALL_KINDS),
                    help="作る図の種類をカンマ区切りで指定します: class,screen,er,api（既定: すべて）")
    ap.add_argument("--focus", action="append", default=[],
                    help="クラス図を、このクラス（単純名か完全修飾名）の周辺だけにします。複数指定できます")
    ap.add_argument("--depth", type=int, default=1, help="--focus でたどる段数（既定: 1）")
    ap.add_argument("--members", choices=("nonprivate", "all", "none"), default="nonprivate",
                    help="クラス図に表示するメンバー（既定: nonprivate = private 以外）")
    ap.add_argument("--max-members", type=int, default=15, help="1 クラスに表示するメンバーの上限（既定: 15）")
    ap.add_argument("--src-dir", action="append", default=[],
                    help="解析に加えるソースディレクトリ（ルートからの相対パス）。複数指定できます")
    ap.add_argument("--exclude", action="append", default=[],
                    help="除外するパス（ルートからの相対パスの glob）。複数指定できます")
    ap.add_argument("--html", action="store_true", help="mermaid.js を埋め込んだ単一 HTML（diagrams.html）も出力します")
    ap.add_argument("--title", help="出力に表示するタイトル（既定: ルートディレクトリ名）")
    ap.add_argument("-y", "--yes", action="store_true", help="出力先に既存のファイルがあっても確認せずに上書きします")
    ap.add_argument("-q", "--quiet", action="store_true", help="進捗の表示を抑制します")
    opts = ap.parse_args(argv)
    kinds = [k.strip() for k in opts.only.split(",") if k.strip()]
    bad = [k for k in kinds if k not in ALL_KINDS]
    if bad:
        ap.error("--only に指定できるのは %s です: %s" % (",".join(ALL_KINDS), ",".join(bad)))
    opts.only = kinds
    return opts


def main(argv=None):
    opts = parse_args(sys.argv[1:] if argv is None else argv)
    root = os.path.abspath(opts.root)
    if not os.path.isdir(root):
        raise SystemExit("ディレクトリが見つかりません: %s" % opts.root)
    if opts.list_variants:
        modules = find_modules(root, opts.exclude)
        for _, mod in sorted(modules.items()):
            if not mod.has_android:
                continue
            vs = [v for v, _, _ in mod.variants()]
            print("%s: %s" % (mod.name, ", ".join(vs)))
        return 0
    out_dir = os.path.abspath(opts.output)
    if out_dir == root or out_dir.startswith(root + os.sep):
        log("注意: 出力先が解析対象のプロジェクトの中です: %s" % out_dir, opts.quiet)
    existing = [f for f in REPORT_FILES if os.path.exists(os.path.join(out_dir, f))]
    mmd_dir = os.path.join(out_dir, "mmd")
    if os.path.isdir(mmd_dir) and any(f.endswith(".mmd") for f in os.listdir(mmd_dir)):
        existing.append("mmd/*.mmd")
    if existing and not opts.yes:
        if not sys.stdin.isatty():
            raise SystemExit("出力先に既存のファイルがあります（%s）。上書きする場合は -y を付けてください。"
                             % ", ".join(existing))
        ans = input("出力先 %s の既存のファイル（%s）を上書きします。よろしいですか？ [y/N] "
                    % (out_dir, ", ".join(existing)))
        if ans.strip().lower() not in ("y", "yes"):
            return 1
    project, diagrams, openapi, chosen, summary, modules, _ = analyze(root, opts)
    title = opts.title or os.path.basename(root)
    meta = {"title": title, "variant": chosen,
            "generated": datetime.datetime.now().strftime("%Y-%m-%d %H:%M"),
            "summary": summary, "warnings": project.warnings}
    # 前回の出力を消す（--only で一部だけ出すときに、古い図が残って食い違わないように）
    for f in REPORT_FILES:
        if os.path.isfile(os.path.join(out_dir, f)):
            os.remove(os.path.join(out_dir, f))
    if os.path.isdir(os.path.join(out_dir, "mmd")):
        for f in os.listdir(os.path.join(out_dir, "mmd")):
            if f.endswith(".mmd"):
                os.remove(os.path.join(out_dir, "mmd", f))
    written = write_outputs(out_dir, diagrams, openapi, meta, opts.html)
    for w in project.warnings:
        log("警告: " + w, opts.quiet)
    counts = OrderedDict()
    for d in diagrams:
        if d.code:
            counts[CATEGORY_FILES[d.category][1]] = counts.get(CATEGORY_FILES[d.category][1], 0) + 1
    log("図: %d（%s）" % (sum(counts.values()), "、".join("%s %d" % kv for kv in counts.items())), opts.quiet)
    for w in written:
        log("出力: " + os.path.relpath(w), opts.quiet)
    return 0


if __name__ == "__main__":
    sys.exit(main())
