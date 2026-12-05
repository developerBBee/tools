#!/usr/bin/env python3
"""
android-depgraph: Android プロジェクト (Kotlin / Java) のクラス依存グラフを
ローカルで開ける単一 HTML として出力する静的解析ツール。

- Python 3.8+ 標準ライブラリのみで動作（追加インストール不要）
- 正規表現ベースの軽量パーサ（コンパイルは不要）
- build/ 配下などの生成コードは無視
- プロジェクト外のクラス（android.*, androidx.*, サードパーティ等）は無視

使い方:
    python3 depgraph.py <プロジェクトのルート> [-o 出力.html] [--json 出力.json]
                        [--include-tests] [--exclude GLOB ...]
"""
import argparse
import fnmatch
import json
import os
import re
import sys
import time
from collections import defaultdict

TOOL_DIR = os.path.dirname(os.path.abspath(__file__))
TEMPLATE_PATH = os.path.join(TOOL_DIR, "template.html")

# どこにあってもスキップするディレクトリ
ALWAYS_SKIP_DIRS = {".git", ".gradle", ".idea", ".kotlin", ".cxx", ".externalNativeBuild",
                    "node_modules", ".svn", ".hg", "__pycache__"}
# src/ 配下以外にあるときだけスキップするディレクトリ（パッケージ名として使われ得るため）
OUTSIDE_SRC_SKIP_DIRS = {"build", "out", "generated"}

EDGE_EXTENDS = 1
EDGE_IMPLEMENTS = 2
EDGE_REF = 4

KOTLIN_MODIFIERS = {
    "public", "private", "protected", "internal", "open", "abstract", "final", "sealed",
    "data", "inner", "enum", "annotation", "value", "inline", "override", "expect",
    "actual", "external", "lateinit", "static", "strictfp", "fun", "non-sealed",
}

DECL_RE_KT = re.compile(
    r"(?<![\w.:$@])(enum\s+class|annotation\s+class|class|interface|object)\s+([A-Za-z_]\w*)")
DECL_RE_JAVA = re.compile(
    r"(?<![\w.:$@])(@interface|enum|class|interface|record)\s+([A-Za-z_]\w*)")
TYPEALIAS_RE = re.compile(r"(?<![\w.])typealias\s+([A-Za-z_]\w*)")
ANNOTATION_RE = re.compile(r"@(?:\w+:)?[A-Za-z_][\w.]*(?:\s*\((?:[^()]|\([^()]*\))*\))?")
PACKAGE_RE = re.compile(r"^\s*package\s+([\w.`]+)\s*;?", re.M)
IMPORT_RE = re.compile(r"^\s*import\s+(static\s+)?([\w.`]+?)(\.\*)?(?:\s+as\s+(\w+))?\s*;?\s*$", re.M)
TOP_FUN_RE = re.compile(
    r"(?<![\w.])fun\s+(?!interface\b)(?:<[^>{}()]*>\s*)?(?:[\w.<>?,* ]+?\.)?([A-Za-z_]\w*)\s*\(")
TOP_PROP_RE = re.compile(
    r"(?<![\w.])(?:val|var)\s+(?:<[^>{}()]*>\s*)?(?:[\w.<>?,* ]+?\.)?([A-Za-z_]\w*)(?=\s*(?:[:=]|by\b))")
CHAIN_RE = re.compile(r"(?<![\w.$])[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*")

KEYWORDS = {
    # Kotlin
    "as", "break", "class", "continue", "do", "else", "false", "for", "fun", "if", "in",
    "interface", "is", "null", "object", "package", "return", "super", "this", "throw",
    "true", "try", "typealias", "typeof", "val", "var", "when", "while", "by", "catch",
    "constructor", "delegate", "dynamic", "field", "file", "finally", "get", "import", "init",
    "param", "property", "receiver", "set", "setparam", "where", "it",
    # Java
    "abstract", "assert", "boolean", "byte", "case", "char", "const", "default", "double",
    "enum", "extends", "final", "float", "goto", "implements", "instanceof", "int", "long",
    "native", "new", "private", "protected", "public", "short", "static", "switch",
    "synchronized", "throws", "transient", "void", "volatile", "record", "var",
}


# ---------------------------------------------------------------------------
# 前処理: コメント・文字列リテラルを空白化（改行と文字位置は保持）
# ---------------------------------------------------------------------------
def _blank(s):
    return "".join("\n" if ch == "\n" else " " for ch in s)


def strip_code(src, kotlin):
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
                if ch == "\n" and not raw:  # 閉じ忘れ対策
                    break
                if kotlin and ch == "$" and src.startswith("${", j):
                    # 文字列テンプレート内のコードは残す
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


def compute_depths(text):
    """各位置の {} 深さ・() 深さ、および { → } の対応表を返す。"""
    n = len(text)
    bd = [0] * (n + 1)
    pd = [0] * (n + 1)
    match = {}
    stack = []
    b = p = 0
    for i, c in enumerate(text):
        bd[i] = b
        pd[i] = p
        if c == "{":
            stack.append(i)
            b += 1
        elif c == "}":
            if stack:
                match[stack.pop()] = i
            b = max(0, b - 1)
        elif c == "(":
            p += 1
        elif c == ")":
            p = max(0, p - 1)
    bd[n] = b
    pd[n] = p
    return bd, pd, match


def line_of(text, pos, line_starts):
    # 二分探索で行番号（1 始まり）
    lo, hi = 0, len(line_starts) - 1
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if line_starts[mid] <= pos:
            lo = mid
        else:
            hi = mid - 1
    return lo + 1


# ---------------------------------------------------------------------------
# 宣言の解析
# ---------------------------------------------------------------------------
class Decl:
    __slots__ = ("name", "kind", "start", "kw_start", "name_end", "header_end", "body_start",
                 "end", "parent", "fqn", "line", "supers", "node")

    def __init__(self):
        self.parent = None
        self.supers = []
        self.node = None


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
                if last_sig in ":,(<" or nxt in ":,{(." or word in ("where", "constructor",
                                                                     "extends", "implements",
                                                                     "permits"):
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


def remove_angles(s):
    s = s.replace("->", "  ")
    out, depth = [], 0
    for ch in s:
        if ch == "<":
            depth += 1
        elif ch == ">":
            depth = max(0, depth - 1)
        elif depth == 0:
            out.append(ch)
    return "".join(out)


def remove_parens(s):
    out, depth = [], 0
    for ch in s:
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth = max(0, depth - 1)
        elif depth == 0:
            out.append(ch)
    return "".join(out)


def clean_type(item):
    item = ANNOTATION_RE.sub(" ", item)
    item = re.split(r"\bby\b", item)[0]
    item = item.replace("?", " ").strip()
    m = re.match(r"([A-Za-z_][\w.]*)", item)
    return m.group(1).rstrip(".") if m else None


def parse_supers(header, kotlin):
    h = remove_parens(remove_angles(header))
    names = []
    if kotlin:
        idx = h.find(":")
        if idx < 0:
            return []
        part = re.split(r"\bwhere\b", h[idx + 1:])[0]
        for item in part.split(","):
            t = clean_type(item)
            if t:
                names.append(t)
    else:
        for kw in ("extends", "implements"):
            m = re.search(r"\b%s\b(.*?)(?=\bextends\b|\bimplements\b|\bpermits\b|$)" % kw, h, re.S)
            if m:
                for item in m.group(1).split(","):
                    t = clean_type(item)
                    if t:
                        names.append(t)
    return names


class SourceFile:
    def __init__(self, path, rel, module, kotlin):
        self.path = path
        self.rel = rel
        self.module = module
        self.kotlin = kotlin
        self.text = ""
        self.pkg = ""
        self.imports = []      # (fqn, alias or None, star)
        self.decls = []
        self.top_members = {}  # name -> 'fun' | 'val'
        self.file_node = None
        self.loc = 0


def parse_file(sf):
    with open(sf.path, "r", encoding="utf-8", errors="replace") as f:
        src = f.read()
    if src.startswith("\ufeff"):
        src = src[1:]
    sf.loc = src.count("\n") + 1
    text = strip_code(src, sf.kotlin)

    m = PACKAGE_RE.search(text)
    if m:
        sf.pkg = m.group(1).replace("`", "")
        text = text[:m.start()] + _blank(text[m.start():m.end()]) + text[m.end():]
    for m in list(IMPORT_RE.finditer(text)):
        fqn = m.group(2).replace("`", "")
        sf.imports.append((fqn, m.group(4), bool(m.group(3))))
    text = IMPORT_RE.sub(lambda mm: _blank(mm.group(0)), text)
    sf.text = text

    bd, pd, match = compute_depths(text)
    line_starts = [0] + [i + 1 for i, ch in enumerate(text) if ch == "\n"]
    ann_by_end = {}
    for am in ANNOTATION_RE.finditer(text):
        ann_by_end[am.end()] = am.start()

    decls = []
    decl_re = DECL_RE_KT if sf.kotlin else DECL_RE_JAVA
    for m in decl_re.finditer(text):
        kw = re.sub(r"\s+", " ", m.group(1))
        name = m.group(2)
        if name in KEYWORDS:
            continue
        line_start = text.rfind("\n", 0, m.start()) + 1
        if sf.kotlin and re.search(r"\bcompanion\b", text[line_start:m.start()]):
            continue
        d = Decl()
        d.name = name
        d.kind = {"enum class": "enum", "annotation class": "annotation", "@interface": "annotation",
                  "class": "class", "interface": "interface", "object": "object", "enum": "enum",
                  "record": "record"}[kw]
        d.kw_start = m.start()
        d.start = extended_start(text, m.start(), ann_by_end)
        d.name_end = m.end()
        body, hend = find_header_end(text, m.end())
        d.header_end = hend
        d.body_start = body
        d.end = (match.get(body, len(text)) + 1) if body is not None else hend
        d.line = line_of(text, m.start(), line_starts)
        d.supers = parse_supers(text[m.end():hend], sf.kotlin)
        decls.append(d)

    if sf.kotlin:
        for m in TYPEALIAS_RE.finditer(text):
            if bd[m.start()] != 0:
                continue
            d = Decl()
            d.name = m.group(1)
            d.kind = "typealias"
            d.kw_start = m.start()
            d.start = extended_start(text, m.start(), ann_by_end)
            d.name_end = m.end()
            eol = text.find("\n", m.end())
            eol = len(text) if eol < 0 else eol
            d.header_end = d.end = eol
            d.body_start = None
            d.line = line_of(text, m.start(), line_starts)
            decls.append(d)

    decls.sort(key=lambda d: d.start)
    # 親（入れ子）を決定
    for i, d in enumerate(decls):
        best = None
        for o in decls:
            if o is d or o.body_start is None:
                continue
            if o.body_start < d.kw_start < o.end:
                if best is None or o.body_start > best.body_start:
                    best = o
        d.parent = best
    for d in decls:
        chain = []
        p = d
        while p is not None:
            chain.append(p.name)
            p = p.parent
        local = ".".join(reversed(chain))
        d.fqn = (sf.pkg + "." + local) if sf.pkg else local
    sf.decls = decls

    # Kotlin のトップレベル関数・プロパティ
    if sf.kotlin:
        def outside_decls(pos):
            return not any(dd.start <= pos < dd.end for dd in decls)
        for m in TOP_FUN_RE.finditer(text):
            if bd[m.start()] == 0 and pd[m.start()] == 0 and outside_decls(m.start()):
                sf.top_members[m.group(1)] = "fun"
        for m in TOP_PROP_RE.finditer(text):
            if bd[m.start()] == 0 and pd[m.start()] == 0 and outside_decls(m.start()):
                sf.top_members.setdefault(m.group(1), "val")


# ---------------------------------------------------------------------------
# プロジェクト走査
# ---------------------------------------------------------------------------
def find_sources(root, include_tests, excludes):
    module_dirs = set()
    sources = []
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
            rel_child = os.path.join(rel_dir, d) if parts else d
            if any(fnmatch.fnmatch(rel_child.replace(os.sep, "/"), pat) for pat in excludes):
                continue
            keep.append(d)
        dirnames[:] = sorted(keep)
        if any(f in ("build.gradle", "build.gradle.kts") for f in filenames):
            module_dirs.add(rel_dir if parts else "")
        for f in filenames:
            if not (f.endswith(".kt") or f.endswith(".java")):
                continue
            rel = (os.path.join(rel_dir, f) if parts else f).replace(os.sep, "/")
            if any(fnmatch.fnmatch(rel, pat) for pat in excludes):
                continue
            if not include_tests and is_test_path(rel):
                continue
            sources.append((os.path.join(dirpath, f), rel))
    return sources, module_dirs


def is_test_path(rel):
    parts = rel.split("/")
    if "src" in parts:
        i = parts.index("src")
        if i + 1 < len(parts) and "test" in parts[i + 1].lower():
            return True
    return False


def module_of(rel, module_dirs):
    parts = rel.split("/")
    for k in range(len(parts) - 1, -1, -1):
        cand = "/".join(parts[:k])
        if cand in module_dirs:
            return ":" + cand.replace("/", ":") if cand else ":"
    return "(no-gradle)"


# ---------------------------------------------------------------------------
# グラフ構築
# ---------------------------------------------------------------------------
def build_graph(root, include_tests, excludes, verbose=True):
    t0 = time.time()
    sources, module_dirs = find_sources(root, include_tests, excludes)
    if verbose:
        print("ソースファイル: %d 件" % len(sources), file=sys.stderr)

    files = []
    for path, rel in sources:
        sf = SourceFile(path, rel, module_of(rel, module_dirs), rel.endswith(".kt"))
        try:
            parse_file(sf)
        except Exception as e:  # 1 ファイルの失敗で全体を止めない
            print("警告: 解析に失敗しました %s (%s)" % (rel, e), file=sys.stderr)
            continue
        files.append(sf)

    nodes = []
    node_by_id = {}

    def add_node(nid, name, kind, pkg, module, rel, line):
        if nid in node_by_id:
            nd = nodes[node_by_id[nid]]
            loc = "%s:%d" % (rel, line)
            if loc not in nd["f"]:
                nd["f"].append(loc)
            return node_by_id[nid]
        idx = len(nodes)
        nodes.append({"id": nid, "n": name, "k": kind, "p": pkg, "m": module,
                      "f": ["%s:%d" % (rel, line)], "t": None})
        node_by_id[nid] = idx
        return idx

    classes = {}                                   # fqn -> node idx
    pkg_classes = defaultdict(dict)                # pkg -> simple -> idx (トップレベルのみ)
    pkg_members = defaultdict(lambda: defaultdict(list))  # pkg -> name -> [(idx, kind)]

    for sf in files:
        for d in sf.decls:
            local = d.fqn[len(sf.pkg) + 1:] if sf.pkg else d.fqn
            d.node = add_node(d.fqn, local, d.kind, sf.pkg, sf.module, sf.rel, d.line)
            classes[d.fqn] = d.node
            if d.parent is None:
                pkg_classes[sf.pkg][d.name] = d.node
        if sf.kotlin and sf.top_members:
            ensure_file_node(sf, add_node)
            for name, kind in sf.top_members.items():
                pkg_members[sf.pkg][name].append((sf.file_node, kind))

    for sf in files:
        for d in sf.decls:
            top = d
            while top.parent is not None:
                top = top.parent
            nodes[d.node]["t"] = top.node
        if sf.file_node is not None:
            nodes[sf.file_node]["t"] = sf.file_node

    edges = defaultdict(lambda: [0, 0])  # (src, dst) -> [kinds, count]

    def add_edge(s, t, kind):
        if s is None or t is None or s == t:
            return
        e = edges[(s, t)]
        e[0] |= kind
        e[1] += 1

    for sf in files:
        resolve_file(sf, classes, pkg_classes, pkg_members, nodes, add_node, add_edge)

    for nd in nodes:
        if nd["t"] is None:
            nd["t"] = node_by_id[nd["id"]]

    modules = sorted({nd["m"] for nd in nodes})
    mod_idx = {m: i for i, m in enumerate(modules)}
    for nd in nodes:
        nd["m"] = mod_idx[nd["m"]]

    edge_list = sorted([[s, t, v[0], v[1]] for (s, t), v in edges.items()])
    if verbose:
        print("ノード: %d / エッジ: %d / モジュール: %d (%.1f 秒)"
              % (len(nodes), len(edge_list), len(modules), time.time() - t0), file=sys.stderr)
    return {
        "meta": {
            "title": os.path.basename(os.path.abspath(root)),
            "generatedAt": time.strftime("%Y-%m-%d %H:%M:%S"),
            "files": len(files),
            "loc": sum(sf.loc for sf in files),
            "includeTests": include_tests,
        },
        "modules": modules,
        "nodes": nodes,
        "edges": edge_list,
    }


def ensure_file_node(sf, add_node):
    if sf.file_node is None:
        fname = sf.rel.rsplit("/", 1)[-1]
        sf.file_node = add_node("file:" + sf.rel, fname, "file", sf.pkg, sf.module, sf.rel, 1)
    return sf.file_node


def resolve_file(sf, classes, pkg_classes, pkg_members, nodes, add_node, add_edge):
    text = sf.text
    explicit = {}  # local name -> [idx]（外部なら空リスト）
    stars = []
    for fqn, alias, star in sf.imports:
        if star:
            stars.append(fqn)
            continue
        local = alias or fqn.rsplit(".", 1)[-1]
        explicit[local] = resolve_import(fqn, classes, pkg_members)

    decls = sf.decls

    def owner_of(pos):
        best = None
        for d in decls:
            if d.start <= pos < d.end and (best is None or d.start >= best.start):
                best = d
        return best

    def resolve_simple(name, owner, is_call):
        p = owner
        while p is not None:
            idx = classes.get(p.fqn + "." + name)
            if idx is not None:
                return [idx]
            if p.name == name:
                return [p.node]
            p = p.parent
        if name in explicit:
            return explicit[name]
        idx = pkg_classes.get(sf.pkg, {}).get(name)
        if idx is not None:
            return [idx]
        res = member_hits(pkg_members.get(sf.pkg), name, is_call)
        if res:
            return res
        for sp in stars:
            idx = classes.get(sp + "." + name)
            if idx is not None:
                return [idx]
            res = member_hits(pkg_members.get(sp), name, is_call)
            if res:
                return res
        return []

    def source_of(owner):
        if owner is not None:
            return owner.node
        if sf.kotlin:
            return ensure_file_node(sf, add_node)
        return None

    # 継承・実装
    for d in decls:
        for sname in d.supers:
            segs = sname.split(".")
            targets = resolve_chain(segs, d.parent, resolve_simple, classes, pkg_members, nodes, False)
            for t in targets:
                kind = EDGE_IMPLEMENTS if nodes[t]["k"] == "interface" else EDGE_EXTENDS
                if nodes[t]["k"] in ("file", "typealias"):
                    kind = EDGE_REF
                add_edge(d.node, t, kind)

    # 参照
    n = len(text)
    for m in CHAIN_RE.finditer(text):
        chain = m.group(0)
        first = chain.split(".", 1)[0]
        if first in KEYWORDS and "." not in chain:
            continue
        segs = chain.split(".")
        k = m.end()
        while k < n and text[k] in " \t":
            k += 1
        is_call = k < n and text[k] in "({"
        if m.start() >= 2 and text[m.start() - 2:m.start()] == "::":
            is_call = True
        owner = owner_of(m.start())
        targets = resolve_chain(segs, owner, resolve_simple, classes, pkg_members, nodes, is_call)
        if not targets:
            continue
        src = source_of(owner)
        for t in targets:
            add_edge(src, t, EDGE_REF)


def member_hits(members, name, is_call):
    if not members or name not in members:
        return []
    out = []
    for idx, kind in members[name]:
        if kind == "val" or is_call or name[:1].isupper():
            out.append(idx)
    return out


def resolve_import(fqn, classes, pkg_members):
    if fqn in classes:
        return [classes[fqn]]
    segs = fqn.split(".")
    pkg, last = ".".join(segs[:-1]), segs[-1]
    if pkg in pkg_members and last in pkg_members[pkg]:
        return [i for i, _ in pkg_members[pkg][last]]
    for k in range(len(segs) - 1, 0, -1):
        p = ".".join(segs[:k])
        if p in classes:
            return [classes[p]]
    return []


def resolve_chain(segs, owner, resolve_simple, classes, pkg_members, nodes, is_call):
    first = segs[0]
    single_call = is_call and len(segs) == 1
    hits = resolve_simple(first, owner, single_call)
    if hits:
        if len(hits) == 1 and len(segs) > 1:
            cur = hits[0]
            # 入れ子クラスへ伸ばす（Outer.Inner）。クラスのノード ID は FQN
            fqn = nodes[cur]["id"]
            if not fqn.startswith("file:"):
                for s in segs[1:]:
                    nxt = classes.get(fqn + "." + s)
                    if nxt is None:
                        break
                    fqn, cur = fqn + "." + s, nxt
            return [cur]
        return hits
    if len(segs) > 1 and first[:1].islower():
        for k in range(len(segs), 1, -1):
            p = ".".join(segs[:k])
            if p in classes:
                return [classes[p]]
            pkg = ".".join(segs[:k - 1])
            if pkg in pkg_members and segs[k - 1] in pkg_members[pkg]:
                return [i for i, _ in pkg_members[pkg][segs[k - 1]]]
    return []


# ---------------------------------------------------------------------------
# 出力
# ---------------------------------------------------------------------------
def write_html(data, out_path):
    with open(TEMPLATE_PATH, "r", encoding="utf-8") as f:
        tpl = f.read()
    payload = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
    payload = payload.replace("</", "<\\/").replace("\u2028", "\\u2028").replace("\u2029", "\\u2029")
    html = tpl.replace("/*__DEPGRAPH_DATA__*/null", payload, 1)
    with open(out_path, "w", encoding="utf-8") as f:
        f.write(html)


def write_json(data, out_path):
    nodes = data["nodes"]
    kinds = {EDGE_EXTENDS: "extends", EDGE_IMPLEMENTS: "implements", EDGE_REF: "ref"}
    readable = {
        "meta": data["meta"],
        "modules": data["modules"],
        "nodes": [{"id": n["id"], "name": n["n"], "kind": n["k"], "package": n["p"],
                   "module": data["modules"][n["m"]], "topLevel": nodes[n["t"]]["id"],
                   "locations": n["f"]} for n in nodes],
        "edges": [{"from": nodes[s]["id"], "to": nodes[t]["id"],
                   "kinds": [v for b, v in kinds.items() if k & b], "count": c}
                  for s, t, k, c in data["edges"]],
    }
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(readable, f, ensure_ascii=False, indent=1)


def main(argv=None):
    ap = argparse.ArgumentParser(
        description="Android (Kotlin/Java) プロジェクトのクラス依存グラフを HTML で出力します。")
    ap.add_argument("project", help="Android プロジェクトのルートディレクトリ")
    ap.add_argument("-o", "--output", default="depgraph.html", help="出力 HTML (既定: depgraph.html)")
    ap.add_argument("--json", help="依存データを JSON でも出力する場合のパス")
    ap.add_argument("--include-tests", action="store_true",
                    help="src/test, src/androidTest などテストソースセットも含める")
    ap.add_argument("--exclude", action="append", default=[], metavar="GLOB",
                    help="除外するパス（ルートからの相対, glob）。複数指定可。例: '*/legacy/*'")
    ap.add_argument("--title", help="HTML に表示するタイトル（既定: ルートディレクトリ名）")
    ap.add_argument("-q", "--quiet", action="store_true", help="進捗表示を抑制")
    args = ap.parse_args(argv)

    if not os.path.isdir(args.project):
        ap.error("ディレクトリが見つかりません: %s" % args.project)
    data = build_graph(args.project, args.include_tests, args.exclude, verbose=not args.quiet)
    if args.title:
        data["meta"]["title"] = args.title
    write_html(data, args.output)
    if not args.quiet:
        print("HTML を出力しました: %s" % os.path.abspath(args.output), file=sys.stderr)
    if args.json:
        write_json(data, args.json)
        if not args.quiet:
            print("JSON を出力しました: %s" % os.path.abspath(args.json), file=sys.stderr)


if __name__ == "__main__":
    main()
