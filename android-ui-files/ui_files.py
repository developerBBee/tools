#!/usr/bin/env python3
"""
android-ui-files: Android プロジェクト（View + XML レイアウト）の UI ファイルを一覧化し、
Activity / Fragment / View などのクラスとレイアウトファイルの関係を、
ローカルで開ける単一 HTML（と CSV / JSON）に出力する静的解析ツール。

- Python 3.8+ 標準ライブラリのみで動作（追加インストール不要・ネットワーク通信なし）
- レイアウト側（カスタム View のタグ、<fragment> / FragmentContainerView の android:name、
  tools:context、<include> などの @layout/x）と、コード側（setContentView / inflate /
  Fragment(R.layout.x) / ViewBinding / DataBindingUtil / Kotlin synthetics）から関連付ける
- コードで生成している Fragment・Dialog・Adapter・View なども子として関連付ける
  （Activity への参照は画面遷移とみなして関連付けない）
- クラス宣言の前やレイアウトのルート要素の外にある「〇〇画面」というコメントを画面名として拾う
  （クラスや関数の { } の中・ルート要素の中のコメントは遷移先の可能性があるので拾わない）

使い方:
    python3 ui_files.py <プロジェクトのルート> [-o 出力.html] [--csv 出力.csv] [--json 出力.json]
                        [--keyword 画面 --keyword ダイアログ] [--exclude 'legacy/*']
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
from xml.parsers import expat

TOOL_DIR = os.path.dirname(os.path.abspath(__file__))
TEMPLATE_PATH = os.path.join(TOOL_DIR, "template.html")
DATA_MARKER = "/*__UI_DATA__*/null"

ALWAYS_SKIP_DIRS = {".git", ".gradle", ".idea", ".kotlin", ".cxx", ".externalNativeBuild",
                    "node_modules", ".svn", ".hg", "__pycache__"}
OUTSIDE_SRC_SKIP_DIRS = {"build", "out", "generated", "intermediates"}

KINDS = OrderedDict([
    ("activity", "Activity"),
    ("fragment", "Fragment"),
    ("dialog", "Dialog"),
    ("view", "View"),
    ("adapter", "Adapter"),
    ("viewholder", "ViewHolder"),
    ("other", "その他"),
])

# 関連付けの根拠。並び順はツリーでの表示順（コードでの主要な関連付けを先に出す）
VIA_ORDER = ["setContentView", "コンストラクタ", "ViewBinding", "DataBinding", "synthetics", "inflate",
             "R.layout", "tools:context", "include", "<fragment>", "FragmentContainerView", "<view>",
             "カスタム View", "コード"]

DEFAULT_KEYWORDS = ["画面"]

VIEW_NAMES = {"View", "ViewGroup", "SurfaceView", "TextureView", "WebView", "VideoView", "Space",
              "ImageView", "TextView", "EditText", "Button", "ImageButton", "CheckBox", "RadioButton",
              "Switch", "ToggleButton", "Spinner", "ProgressBar", "SeekBar", "RatingBar", "Toolbar",
              "ViewAnimator", "ViewFlipper", "ViewSwitcher", "TextSwitcher", "ImageSwitcher",
              "Chronometer", "TextClock", "CalendarView", "DatePicker", "TimePicker", "NumberPicker",
              "Chip", "Slider", "RangeSlider", "MaterialCardView", "SwitchCompat", "SwitchMaterial"}
VIEW_SUFFIXES = ("View", "Layout", "Button", "Bar", "Spinner", "Picker", "CheckBox", "EditText",
                 "Group", "Pager", "Pager2", "Toolbar", "TextView", "ImageView")
ACTIVITY_NAMES = {"ActivityGroup"}

DECL_RE = re.compile(r"(?<![\w.:$@])(class|interface|object)\s+([A-Za-z_]\w*)")
PACKAGE_RE = re.compile(r"^[ \t]*package[ \t]+([\w.]+)", re.MULTILINE)
IMPORT_RE = re.compile(r"^[ \t]*import[ \t]+(static[ \t]+)?([\w.]+)(?:[ \t]+as[ \t]+(\w+))?", re.MULTILINE)
R_ALIAS_IMPORT_RE = re.compile(r"^[ \t]*import[ \t]+[\w.]*\bR[ \t]+as[ \t]+(\w+)", re.MULTILINE)
BINDING_RE = re.compile(r"\b([A-Z]\w*Binding)\b")
SYNTHETIC_RE = re.compile(r"\bkotlinx\.android\.synthetic\.\w+\.(\w+)")
LAYOUT_ATTR_REF_RE = re.compile(r"^@(?:\+)?layout/([A-Za-z0-9_]+)$")
GENERIC_BINDINGS = {"ViewBinding", "ViewDataBinding", "Binding"}

# 「画面」の直後にこれが続く場合は「画面遷移」「画面サイズ」「画面ID」などとみなして拾わない
_KW_TAIL = r"(?![\u3400-\u9fff\u30a1-\u30fa\u30fcA-Za-z0-9\uff21-\uff3a\uff41-\uff5a\uff10-\uff19])"
_PARTICLES = "をとのはがやへにでもか、。,"


# ---------------------------------------------------------------------------
# Kotlin / Java の前処理: コメントと文字列を空白化し、コメントを位置つきで取り出す
# ---------------------------------------------------------------------------
def _blank(s):
    return "".join("\n" if ch == "\n" else " " for ch in s)


def tokenize(src, kotlin):
    """(コメントと文字列を空白化した本文, [(開始位置, 終了位置, コメント原文)]) を返す。位置は保持する。"""
    out, comments = [], []
    i, n = 0, len(src)
    while i < n:
        c = src[i]
        nx = src[i + 1] if i + 1 < n else ""
        if c == "/" and nx == "/":
            j = src.find("\n", i)
            j = n if j < 0 else j
            comments.append((i, j, src[i:j]))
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
            comments.append((i, j, src[i:j]))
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
    return "".join(out), comments


def line_at(text, pos):
    return text.count("\n", 0, pos) + 1


def layout_binding_name(layout):
    """activity_main → ActivityMainBinding"""
    return "".join(p[:1].upper() + p[1:] for p in layout.split("_") if p) + "Binding"


def match_brace(code, start):
    """code[start] の '{' に対応する '}' の位置（見つからなければ末尾）。"""
    depth = 0
    for j in range(start, len(code)):
        c = code[j]
        if c == "{":
            depth += 1
        elif c == "}":
            depth -= 1
            if depth == 0:
                return j
    return len(code)


def split_top(s, sep=","):
    """括弧・山括弧の外にある sep で分割する。"""
    parts, depth, cur = [], 0, []
    for ch in s:
        if ch in "(<[":
            depth += 1
        elif ch in ")>]":
            depth = max(0, depth - 1)
        if ch == sep and depth == 0:
            parts.append("".join(cur))
            cur = []
        else:
            cur.append(ch)
    parts.append("".join(cur))
    return [p.strip() for p in parts if p.strip()]


# ---------------------------------------------------------------------------
# 画面名（「〇〇画面」）の抽出
# ---------------------------------------------------------------------------
def clean_comment(raw):
    """コメント記号を取り除いた本文（行のリスト）。"""
    s = raw
    if s.startswith("<!--"):
        s = s[4:]
        if s.endswith("-->"):
            s = s[:-3]
    elif s.startswith("/*"):
        s = s[2:]
        if s.endswith("*/"):
            s = s[:-2]
        s = s.lstrip("*")
    elif s.startswith("//"):
        s = s[2:].lstrip("/")
    lines = []
    for ln in s.split("\n"):
        ln = ln.strip()
        if ln.startswith("*"):
            ln = ln[1:].strip()
        if ln.startswith("//"):
            ln = ln.lstrip("/").strip()
        if ln:
            lines.append(ln)
    return lines


def screen_phrases(lines, keywords):
    """コメント本文から「〇〇画面」のような語句を取り出す。"""
    found = []
    for kw in keywords:
        pat = re.compile(r"(?:(?!%s)[\w・ー\-]){1,40}%s%s" % (re.escape(kw), re.escape(kw), _KW_TAIL))
        for ln in lines:
            prev_end = -1
            for m in pat.finditer(ln):
                phrase = m.group(0)
                if m.start() == prev_end:
                    # 「ログイン画面とホーム画面」の「とホーム画面」→「ホーム画面」
                    body = phrase[:-len(kw)].lstrip(_PARTICLES)
                    phrase = (body + kw) if body else phrase
                prev_end = m.end()
                if phrase not in found:
                    found.append(phrase)
    return found


def screen_entries(comments, keywords):
    """[(行番号, コメント原文)] → [{"name", "text", "line"}]"""
    out, seen = [], set()
    for line, raw in comments:
        lines = clean_comment(raw)
        for ph in screen_phrases(lines, keywords):
            if ph in seen:
                continue
            seen.add(ph)
            out.append({"name": ph, "text": "\n".join(lines), "line": line})
    return out


# ---------------------------------------------------------------------------
# プロジェクト走査
# ---------------------------------------------------------------------------
def is_test_path(rel):
    parts = rel.split("/")
    if "src" in parts:
        i = parts.index("src")
        if i + 1 < len(parts):
            ss = parts[i + 1].lower()
            return ss.startswith("test") or ss.startswith("androidtest")
    return False


def classify(rel):
    parts = rel.split("/")
    name = parts[-1]
    if name.startswith("."):
        return None
    if len(parts) >= 3 and parts[-3] == "res" and name.endswith(".xml"):
        base, _, qual = parts[-2].partition("-")
        if base == "layout":
            return ("layout", qual)
        return None
    if name.endswith(".kt"):
        return ("kotlin", None)
    if name.endswith(".java"):
        return ("java", None)
    if name == "AndroidManifest.xml":
        return ("manifest", None)
    return None


def find_files(root, excludes):
    module_dirs, files = set(), []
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
        if any(f in ("build.gradle", "build.gradle.kts") for f in filenames):
            module_dirs.add("/".join(parts))
        for f in sorted(filenames):
            rel = "/".join(parts + [f])
            c = classify(rel)
            if not c or is_test_path(rel) or any(fnmatch.fnmatch(rel, pat) for pat in excludes):
                continue
            files.append((os.path.join(dirpath, f), rel, c[0], c[1]))
    return files, module_dirs


def module_of(rel, module_dirs):
    parts = rel.split("/")
    for k in range(len(parts) - 1, -1, -1):
        cand = "/".join(parts[:k])
        if cand in module_dirs:
            return ":" + cand.replace("/", ":") if cand else ":"
    return "(no-gradle)"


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


# ---------------------------------------------------------------------------
# Kotlin / Java のクラス宣言
# ---------------------------------------------------------------------------
class ClassDecl(object):
    __slots__ = ("name", "fqn", "pkg", "file", "module", "lang", "line", "keyword", "decl", "hdr_end",
                 "body", "end", "outer", "supers", "imports", "kind", "chain", "screen", "nested")

    def __init__(self, **kw):
        self.nested = []
        self.kind = None
        self.chain = []
        self.screen = []
        for k, v in kw.items():
            setattr(self, k, v)

    @property
    def display(self):
        names, c = [], self
        while c is not None:
            names.append(c.name)
            c = c.outer
        return ".".join(reversed(names))


_CONT_RE = re.compile(r"[ \t\n]*(?::|,|where\b|\{|\)|by\b|extends\b|implements\b)")


def scan_header(code, i, kotlin):
    """クラス名の直後 i からヘッダーを読み、(ヘッダーの終わり, 本体の '{' の位置 or None) を返す。"""
    n = len(code)
    paren = angle = 0
    j = i
    while j < n:
        c = code[j]
        if c in "([":
            paren += 1
        elif c in ")]":
            paren = max(0, paren - 1)
        elif paren == 0 and c == "<":
            angle += 1
        elif paren == 0 and c == ">" and angle > 0 and code[j - 1] != "-":
            angle -= 1
        elif paren == 0 and angle == 0:
            if c == "{":
                return j, j
            if c in ";}=":
                return j, None
            if kotlin and c == "\n":
                prev = code[i:j].rstrip()
                if not (prev.endswith((":", ",")) or prev == "" or _CONT_RE.match(code, j)):
                    return j, None
        j += 1
    return n, None


def strip_generics(s):
    prev = None
    while prev != s:
        prev = s
        s = re.sub(r"<[^<>]*>", "", s)
    return s


def parse_supers(header, kotlin):
    """ヘッダーから [(親の名前, コンストラクタ呼び出しあり)] を返す。クラス（呼び出しあり）を先に並べる。"""
    result = []
    if kotlin:
        paren = angle = 0
        colon = -1
        for k, ch in enumerate(header):
            if ch in "([":
                paren += 1
            elif ch in ")]":
                paren = max(0, paren - 1)
            elif paren == 0 and ch == "<":
                angle += 1
            elif paren == 0 and ch == ">" and angle > 0 and header[k - 1] != "-":
                angle -= 1
            elif paren == 0 and angle == 0 and ch == ":":
                colon = k
                break
        if colon < 0:
            return []
        rest = re.split(r"\bwhere\b", header[colon + 1:])[0]
        for entry in split_top(rest):
            entry = re.sub(r"^(?:@[\w.]+(?:\([^)]*\))?\s*)+", "", entry)
            entry = re.split(r"\bby\b", entry)[0]
            m = re.match(r"([\w.]+)", entry)
            if m:
                result.append((m.group(1), "(" in entry))
    else:
        h = strip_generics(header)
        m = re.search(r"\bextends\s+([\w.\s,]+?)(?=\bimplements\b|$)", h)
        if m:
            result += [(x.strip(), True) for x in m.group(1).split(",") if x.strip()]
        m = re.search(r"\bimplements\s+([\w.\s,]+)", h)
        if m:
            result += [(x.strip(), False) for x in m.group(1).split(",") if x.strip()]
    result.sort(key=lambda t: not t[1])
    return result


def parse_source(text, rel, module, kotlin):
    """1 ファイルを解析して (クラス宣言のリスト, ファイル情報) を返す。"""
    code, comments = tokenize(text, kotlin)
    pm = PACKAGE_RE.search(code)
    pkg = pm.group(1) if pm else ""
    imports = {}
    for m in IMPORT_RE.finditer(code):
        if m.group(1):
            continue
        fq = m.group(2)
        imports[m.group(3) or fq.rsplit(".", 1)[-1]] = fq

    decls = []
    for m in DECL_RE.finditer(code):
        before = code[max(0, m.start() - 40):m.start()]
        if m.group(1) == "object" and re.search(r"\bcompanion\s+$", before):
            continue  # companion object は外側のクラスの一部として扱う
        hdr_end, body = scan_header(code, m.end(), kotlin)
        end = match_brace(code, body) if body is not None else hdr_end
        decls.append(ClassDecl(
            name=m.group(2), pkg=pkg, file=rel, module=module, lang="kotlin" if kotlin else "java",
            line=line_at(text, m.start(2)), keyword=m.group(1), decl=m.start(), hdr_end=hdr_end,
            body=body, end=end, outer=None, imports=imports,
            supers=parse_supers(code[m.end():hdr_end], kotlin)))

    # 入れ子関係
    for d in decls:
        best = None
        for o in decls:
            if o is not d and o.body is not None and o.body < d.decl < o.end:
                if best is None or o.body > best.body:
                    best = o
        d.outer = best
        if best is not None:
            best.nested.append(d)
    for d in decls:
        d.fqn = ".".join(x for x in [pkg, d.display] if x)

    # 画面名: { } の外のコメントだけを、次（なければ直前）のトップレベルのクラスに割り当てる
    opens = [k for k, ch in enumerate(code) if ch == "{"]
    closes = [k for k, ch in enumerate(code) if ch == "}"]
    top = [d for d in decls if d.outer is None]
    assigned = defaultdict(list)
    for (s, e, raw) in comments:
        depth = bisect.bisect_left(opens, s) - bisect.bisect_left(closes, s)
        if depth != 0 or not top:
            continue
        owner = next((d for d in top if d.decl <= s < d.hdr_end), None)
        if owner is None:
            owner = next((d for d in top if d.decl >= e), None) or top[-1]
        assigned[id(owner)].append((line_at(text, s), raw))
    for d in top:
        d.screen = assigned.get(id(d), [])
    return decls, {"code": code, "text": text, "pkg": pkg, "imports": imports, "kotlin": kotlin}


def owner_at(decls, pos):
    """pos を含む一番内側のクラス（ヘッダーも含む）。"""
    best = None
    for d in decls:
        if d.decl <= pos <= d.end and (best is None or d.decl > best.decl):
            best = d
    return best


# ---------------------------------------------------------------------------
# レイアウト XML
# ---------------------------------------------------------------------------
def local(attr):
    return attr.rsplit(":", 1)[-1]


def parse_layout(text):
    """レイアウトを解析して、要素・属性の参照と、ルート要素の外にあるコメントを返す。"""
    info = {"root": None, "tags": [], "attrs": [], "comments": [], "dataClass": None, "error": None}
    stack = []
    p = expat.ParserCreate()

    def start(tag, attrs):
        line = p.CurrentLineNumber
        if info["root"] is None:
            info["root"] = tag
        info["tags"].append((tag, attrs, line, len(stack)))
        if tag == "data" and stack and stack[0] == "layout" and attrs.get("class"):
            info["dataClass"] = attrs["class"]
        stack.append(tag)

    def end(tag):
        stack.pop()

    def comment(data):
        depth = len(stack)
        # ルート要素の外。<layout>（データバインディング）の場合は、その直下も外側とみなす
        if depth == 0 or (depth == 1 and stack[0] == "layout"):
            info["comments"].append((p.CurrentLineNumber, "<!--" + data + "-->"))

    p.StartElementHandler = start
    p.EndElementHandler = end
    p.CommentHandler = comment
    try:
        p.Parse(text, True)
    except expat.ExpatError as e:
        info["error"] = str(e)
        if not info["tags"]:
            _parse_layout_fallback(text, info)
    return info


def _parse_layout_fallback(text, info):
    """XML として読めない場合の簡易解析。"""
    first = re.search(r"<(?![?!])", text)
    head = text[:first.start()] if first else text
    for m in re.finditer(r"<!--(.*?)-->", head, re.DOTALL):
        info["comments"].append((line_at(text, m.start()), m.group(0)))
    body = re.sub(r"<!--.*?-->", lambda m: _blank(m.group(0)), text, flags=re.DOTALL)
    for m in re.finditer(r"<([A-Za-z_][\w.$:-]*)([^>]*)>", body, re.DOTALL):
        attrs = dict(re.findall(r"""([\w:.-]+)\s*=\s*["']([^"']*)["']""", m.group(2)))
        if info["root"] is None:
            info["root"] = m.group(1)
        info["tags"].append((m.group(1), attrs, line_at(text, m.start()), 1))


# ---------------------------------------------------------------------------
# 解析本体
# ---------------------------------------------------------------------------
def kind_of_name(name):
    last = name.rsplit(".", 1)[-1]
    if last.endswith("ViewHolder"):
        return "viewholder"
    if last.endswith("Activity") or last in ACTIVITY_NAMES:
        return "activity"
    if last.endswith("Fragment") or last.endswith("FragmentCompat"):
        return "fragment"
    if last.endswith("Adapter"):
        return "adapter"
    if last.endswith("Dialog"):
        return "dialog"
    if last in VIEW_NAMES or last.endswith(VIEW_SUFFIXES):
        return "view"
    return None


class Project(object):
    def __init__(self):
        self.classes = []
        self.by_fqn = {}
        self.by_simple = defaultdict(list)

    def add(self, d):
        self.classes.append(d)
        self.by_fqn[d.fqn] = d
        self.by_simple[d.name].append(d)

    def resolve(self, name, ctx=None, pkg=None, imports=None):
        """名前（単純名か、ドット区切り）をプロジェクト内のクラスに解決する。"""
        name = name.replace("$", ".")
        if ctx is not None:
            pkg, imports = ctx.pkg, ctx.imports
        imports = imports or {}
        if name in self.by_fqn:
            return self.by_fqn[name]
        head, _, rest = name.partition(".")
        if rest:
            if head in imports:
                c = self.by_fqn.get(imports[head] + "." + rest)
                if c:
                    return c
            if pkg and pkg + "." + name in self.by_fqn:
                return self.by_fqn[pkg + "." + name]
            cands = [c for c in self.by_simple.get(name.rsplit(".", 1)[-1], [])
                     if c.fqn.endswith("." + name)]
            return cands[0] if len(cands) == 1 else None
        cands = self.by_simple.get(name, [])
        if not cands:
            return None
        # 入れ子のクラス（自分・外側のクラスの中）
        o = ctx
        while o is not None:
            for c in o.nested:
                if c.name == name:
                    return c
            if o.outer is None:
                break
            o = o.outer
        if name in imports:
            c = self.by_fqn.get(imports[name])
            if c:
                return c
            return None  # プロジェクト外のクラスを import している
        same = [c for c in cands if c.pkg == pkg and c.outer is None]
        if len(same) == 1:
            return same[0]
        tops = [c for c in cands if c.outer is None]
        if len(tops) == 1:
            return tops[0]
        return cands[0] if len(cands) == 1 else None

    def resolve_ref(self, ref, pkg_hint=None):
        """レイアウトや Manifest のクラス名（.ui.Main / com.x.Main / Main$Inner）を解決する。"""
        ref = ref.replace("$", ".").strip()
        if not ref:
            return None
        if ref.startswith("."):
            ref = ref[1:]
            if pkg_hint and pkg_hint + "." + ref in self.by_fqn:
                return self.by_fqn[pkg_hint + "." + ref]
        if ref in self.by_fqn:
            return self.by_fqn[ref]
        last = ref.rsplit(".", 1)[-1]
        cands = [c for c in self.by_simple.get(last, []) if c.fqn == ref or c.fqn.endswith("." + ref)]
        if len(cands) == 1:
            return cands[0]
        if "." not in ref:
            tops = [c for c in self.by_simple.get(ref, []) if c.outer is None]
            if len(tops) == 1:
                return tops[0]
        return None


def determine_kinds(proj, manifest_activities):
    memo = {}

    def visit(c, guard):
        if c.fqn in memo:
            return memo[c.fqn]
        if c.fqn in guard:
            return (None, [])
        guard = guard | {c.fqn}
        for (sname, _call) in c.supers:
            pc = proj.resolve(sname, c)
            if pc is not None:
                k, chain = visit(pc, guard)
                if k:
                    memo[c.fqn] = (k, [pc.display] + chain)
                    return memo[c.fqn]
            else:
                k = kind_of_name(sname)
                if k:
                    memo[c.fqn] = (k, [sname])
                    return memo[c.fqn]
        k = None
        if c.fqn in manifest_activities:
            k = "activity"
        elif c.keyword == "class" and any(proj.resolve(s, c) is None for s, _ in c.supers):
            # プロジェクト外の親を継承していて、親の名前で判断できない場合は自分の名前で判断する
            own = kind_of_name(c.name)
            if own in ("activity", "fragment", "adapter", "viewholder", "dialog"):
                k = own
        memo[c.fqn] = (k, [s for s, _ in c.supers[:1]] if k else [])
        return memo[c.fqn]

    for c in proj.classes:
        k, chain = visit(c, frozenset())
        c.kind = k
        c.chain = chain


def via_for_rlayout(code, pos, decl):
    """R.layout.x の参照箇所の文脈から、関連付けの根拠を決める。"""
    start = max(code.rfind(";", 0, pos), code.rfind("{", 0, pos), code.rfind("}", 0, pos),
                code.rfind("\n\n", 0, pos), pos - 300)
    ctx = code[start + 1:pos]
    if decl is not None and decl.decl <= pos < decl.hdr_end:
        return "コンストラクタ"
    if "DataBindingUtil" in ctx:
        return "DataBinding"
    if "setContentView" in ctx:
        return "setContentView"
    if re.search(r"\bsuper\s*\(\s*$", ctx):
        return "コンストラクタ"
    if "inflate" in ctx:
        return "inflate"
    return "R.layout"


def scan_project(root, excludes, keywords, verbose=True):
    t0 = time.time()
    root = os.path.abspath(root)
    files, module_dirs = find_files(root, excludes)
    warnings = []
    proj = Project()
    sources = []        # (rel, module, decls, info)
    layout_files = []   # (rel, module, qualifier, name, info)
    manifests = []
    for path, rel, kind, extra in files:
        module = module_of(rel, module_dirs)
        if kind in ("kotlin", "java"):
            text = read_text(path)
            decls, info = parse_source(text, rel, module, kind == "kotlin")
            for d in decls:
                proj.add(d)
            sources.append((rel, module, decls, info))
        elif kind == "layout":
            text = read_text(path)
            info = parse_layout(text)
            if info["error"]:
                warnings.append("XML として読めませんでした（簡易解析しました）: %s (%s)" % (rel, info["error"]))
            name = os.path.splitext(os.path.basename(rel))[0]
            layout_files.append((rel, module, extra, name, info))
        elif kind == "manifest":
            manifests.append((rel, module, read_text(path)))
    if verbose:
        print("解析中: Kotlin/Java %d ファイル、レイアウト %d ファイル"
              % (len(sources), len(layout_files)), file=sys.stderr)

    # --- Manifest: Activity の宣言と、パッケージ名（相対クラス名の解決用）
    module_pkg = {}
    manifest_activities = set()
    launcher = set()
    for rel, module, text in manifests:
        pm = re.search(r"<manifest\b[^>]*\bpackage\s*=\s*[\"']([\w.]+)[\"']", text)
        if pm:
            module_pkg.setdefault(module, pm.group(1))
        body = re.sub(r"<!--.*?-->", "", text, flags=re.DOTALL)
        for m in re.finditer(r"<(activity|activity-alias)\b([^>]*?)(/>|>(.*?)</\1\s*>)", body, re.DOTALL):
            nm = re.search(r"android:(?:name|targetActivity)\s*=\s*[\"']([\w.$]+)[\"']", m.group(2))
            if not nm:
                continue
            c = proj.resolve_ref(nm.group(1), module_pkg.get(module))
            if c:
                manifest_activities.add(c.fqn)
                if m.group(4) and "android.intent.category.LAUNCHER" in m.group(4):
                    launcher.add(c.fqn)
    # Gradle の namespace（AGP 7 以降は Manifest の package の代わりに使われる）
    for mdir in module_dirs:
        for g in ("build.gradle", "build.gradle.kts"):
            gp = os.path.join(root, mdir, g)
            if os.path.isfile(gp):
                m = re.search(r"\bnamespace\s*=?\s*[\"']([\w.]+)[\"']", read_text(gp))
                if m:
                    module_pkg[":" + mdir.replace("/", ":") if mdir else ":"] = m.group(1)

    determine_kinds(proj, manifest_activities)

    # --- レイアウト: 修飾子違いを 1 つにまとめる
    layouts = OrderedDict()
    binding_to_layout = {}
    for rel, module, qual, name, info in sorted(layout_files, key=lambda t: (t[3], t[2], t[0])):
        lay = layouts.setdefault(name, {"name": name, "variants": [], "screen": [], "external": [],
                                        "root": None, "dataBinding": False, "modules": []})
        lay["variants"].append({"path": rel, "qualifier": qual or "", "module": module})
        if module not in lay["modules"]:
            lay["modules"].append(module)
        if lay["root"] is None:
            lay["root"] = info["root"]
        if info["root"] == "layout":
            lay["dataBinding"] = True
        binding_to_layout[layout_binding_name(name)] = name
        if info["dataClass"]:
            binding_to_layout[info["dataClass"].rsplit(".", 1)[-1]] = name
        for e in screen_entries(info["comments"], keywords):
            if all(e["name"] != x["name"] for x in lay["screen"]):
                e["file"] = rel
                lay["screen"].append(e)

    edges = OrderedDict()   # (from, to) → {"f", "t", "via": [根拠], "refs": [{"via", "file", "line"}]}

    def add_edge(f, t, via, file, line):
        if f == t:
            return
        e = edges.setdefault((f, t), {"f": f, "t": t, "via": [], "refs": []})
        if via not in e["via"]:
            e["via"].append(via)
        if len(e["refs"]) < 20 and not any(r["file"] == file and r["line"] == line for r in e["refs"]):
            e["refs"].append({"via": via, "file": file, "line": line})

    used_as_view = set()
    # --- レイアウト → クラス / レイアウト
    for rel, module, qual, name, info in layout_files:
        lid = "l:" + name
        pkg_hint = module_pkg.get(module)
        lay = layouts[name]
        for tag, attrs, line, depth in info["tags"]:
            for a, v in attrs.items():
                lm = LAYOUT_ATTR_REF_RE.match(v.strip())
                if lm and lm.group(1) in layouts:
                    via = "include" if tag == "include" and a == "layout" else local(a)
                    if tag == "fragment" and local(a) == "layout":
                        continue  # <fragment tools:layout> はプレビュー用なので数えない
                    add_edge(lid, "l:" + lm.group(1), via, rel, line)
                if a == "tools:context":
                    c = proj.resolve_ref(v, pkg_hint)
                    if c is not None:
                        add_edge("c:" + c.fqn, lid, "tools:context", rel, line)
            cls_ref, via = None, None
            if tag == "fragment" or tag.endswith("FragmentContainerView"):
                cls_ref = attrs.get("android:name") or attrs.get("class")
                via = "<fragment>" if tag == "fragment" else "FragmentContainerView"
            elif tag == "view" and attrs.get("class"):
                cls_ref, via = attrs["class"], "<view>"
            elif "." in tag and tag not in ("layout",):
                cls_ref, via = tag, "カスタム View"
            if cls_ref:
                c = proj.resolve_ref(cls_ref, pkg_hint)
                if c is not None:
                    add_edge(lid, "c:" + c.fqn, via, rel, line)
                    if via in ("カスタム View", "<view>"):
                        used_as_view.add(c.fqn)
                    if tag.endswith("FragmentContainerView") and "." in tag and \
                            proj.resolve_ref(tag, pkg_hint) is None:
                        _add_external(lay, tag)
                else:
                    _add_external(lay, cls_ref.replace("$", "."))
                    if tag.endswith("FragmentContainerView") and "." in tag and cls_ref != tag:
                        _add_external(lay, tag)

    for c in proj.classes:
        if c.fqn in used_as_view and c.kind is None:
            c.kind = "view"

    # --- コード → レイアウト
    for rel, module, decls, info in sources:
        code = info["code"]
        text = info["text"]
        if not decls:
            continue
        aliases = ["R"] + R_ALIAS_IMPORT_RE.findall(code)
        r_re = re.compile(r"(?<![\w$])(?:[\w]+\.)*(?:%s)\s*\.\s*layout\s*\.\s*(\w+)"
                          % "|".join(re.escape(a) for a in aliases))
        for m in r_re.finditer(code):
            name = m.group(1)
            d = owner_at(decls, m.start())
            if d is None or name not in layouts:
                continue
            add_edge("c:" + d.fqn, "l:" + name, via_for_rlayout(code, m.start(), d), rel, line_at(text, m.start()))
        for m in BINDING_RE.finditer(code):
            b = m.group(1)
            if b in GENERIC_BINDINGS or b not in binding_to_layout:
                continue
            d = owner_at(decls, m.start())
            if d is None:
                continue
            lname = binding_to_layout[b]
            if re.match(r"[ \t]*import\b", code[code.rfind("\n", 0, m.start()) + 1:m.start()]):
                continue
            via = "DataBinding" if layouts[lname]["dataBinding"] else "ViewBinding"
            add_edge("c:" + d.fqn, "l:" + lname, via, rel, line_at(text, m.start()))
        for m in SYNTHETIC_RE.finditer(code):
            lname = m.group(1)
            if lname not in layouts:
                continue
            for d in decls:
                if d.outer is None:
                    add_edge("c:" + d.fqn, "l:" + lname, "synthetics", rel, line_at(text, m.start()))

    # --- 一覧に含めるクラス: UI 系の種類か、レイアウトを使っているもの
    has_layout = {e["f"] for e in edges.values() if e["f"].startswith("c:") and e["t"].startswith("l:")}
    shown = OrderedDict()
    for c in proj.classes:
        if c.kind is None and ("c:" + c.fqn) in has_layout:
            c.kind = "other"
        if c.kind is not None:
            if c.kind == "other" and c.keyword == "interface":
                continue
            shown[c.fqn] = c

    # --- コード → UI クラス（Activity 以外）の生成・参照
    targets = defaultdict(list)
    for c in shown.values():
        if c.kind != "activity":
            targets[c.name].append(c)
    if targets:
        names_re = re.compile(
            r"(?<![\w$])(%s)\s*(?:\(|\.\s*\w+\s*\(|::\s*class\b|\.\s*class\b)"
            % "|".join(sorted((re.escape(n) for n in targets), key=len, reverse=True)))
        for rel, module, decls, info in sources:
            code, text = info["code"], info["text"]
            for m in names_re.finditer(code):
                pre = code[max(0, m.start() - 20):m.start()]
                if re.search(r"\b(class|interface|object|fun|import|package)\s+$", pre) or pre.rstrip().endswith("."):
                    continue
                d = owner_at(decls, m.start())
                if d is None or d.fqn not in shown:
                    # 表示しないクラス（ViewModel など）の中の参照は、表示する外側のクラスに付ける
                    while d is not None and d.fqn not in shown:
                        d = d.outer
                    if d is None:
                        continue
                if d.decl <= m.start() < d.hdr_end:
                    continue  # ヘッダー（継承・コンストラクタ引数の型）は生成ではない
                tgt = proj.resolve(m.group(1), d)
                if tgt is None or tgt.fqn not in shown or tgt.kind == "activity" or tgt is d:
                    continue
                o, skip = d.outer, False
                while o is not None:
                    skip = skip or o is tgt
                    o = o.outer
                if skip or _is_ancestor(proj, tgt, d):
                    continue
                add_edge("c:" + d.fqn, "c:" + tgt.fqn, "コード", rel, line_at(text, m.start()))

    # 表示しないクラスに付いた辺を除く
    valid = {"c:" + f for f in shown} | {"l:" + n for n in layouts}
    edge_list = [e for e in edges.values() if e["f"] in valid and e["t"] in valid]
    def via_rank(v):
        return VIA_ORDER.index(v) if v in VIA_ORDER else len(VIA_ORDER)
    for e in edge_list:
        e["via"].sort(key=via_rank)
        e["refs"].sort(key=lambda r: (via_rank(r["via"]), r["file"], r["line"]))

    # --- 画面名
    for c in shown.values():
        c.screen = screen_entries(c.screen, keywords) if c.outer is None else []

    data = build_result(root, shown, layouts, edge_list, launcher, module_dirs, keywords, warnings, t0,
                        len(sources))
    return data


def _add_external(lay, name):
    if name and name not in lay["external"]:
        lay["external"].append(name)


def _is_ancestor(proj, maybe_parent, c, guard=None):
    guard = guard or set()
    for s, _ in c.supers:
        p = proj.resolve(s, c)
        if p is None or p.fqn in guard:
            continue
        if p is maybe_parent:
            return True
        guard.add(p.fqn)
        if _is_ancestor(proj, maybe_parent, p, guard):
            return True
    return False


# ---------------------------------------------------------------------------
# 結果の組み立てと出力
# ---------------------------------------------------------------------------
def build_result(root, shown, layouts, edges, launcher, module_dirs, keywords, warnings, t0, n_sources):
    classes = []
    for c in sorted(shown.values(), key=lambda c: (list(KINDS).index(c.kind), c.display.lower(), c.fqn)):
        classes.append(OrderedDict([
            ("id", "c:" + c.fqn), ("name", c.display), ("fqn", c.fqn), ("kind", c.kind),
            ("chain", c.chain), ("file", c.file), ("line", c.line), ("module", c.module),
            ("lang", c.lang), ("launcher", c.fqn in launcher),
            ("screen", c.screen),
        ]))
    layout_list = []
    for name in sorted(layouts):
        lay = layouts[name]
        layout_list.append(OrderedDict([
            ("id", "l:" + name), ("name", name), ("root", lay["root"]), ("dataBinding", lay["dataBinding"]),
            ("variants", lay["variants"]), ("modules", lay["modules"]), ("screen", lay["screen"]),
            ("external", sorted(lay["external"])),
        ]))

    # ツリーの根: Activity（ランチャーを先に）→ どこからも参照されないクラス → 残り（循環しているもの）
    out_adj = defaultdict(list)
    incoming = Counter()
    for e in edges:
        out_adj[e["f"]].append(e["t"])
        incoming[e["t"]] += 1
    acts = [c for c in classes if c["kind"] == "activity"]
    acts.sort(key=lambda c: (not c["launcher"], c["name"].lower()))
    roots = [c["id"] for c in acts]
    seen = set()

    def mark(start):
        stack = [start]
        while stack:
            n = stack.pop()
            if n in seen:
                continue
            seen.add(n)
            stack.extend(out_adj[n])
    for r in roots:
        mark(r)
    reached_from_activity = set(seen)
    orphan_roots = []
    for c in classes:
        if c["id"] not in seen and incoming[c["id"]] == 0:
            orphan_roots.append(c["id"])
            mark(c["id"])
    for c in classes:
        if c["id"] not in seen:
            orphan_roots.append(c["id"])
            mark(c["id"])

    for c in classes:
        c["reached"] = c["id"] in reached_from_activity
    for l in layout_list:
        l["reached"] = l["id"] in reached_from_activity

    kinds = Counter(c["kind"] for c in classes)
    meta = OrderedDict([
        ("title", os.path.basename(root.rstrip(os.sep)) or root),
        ("root", root),
        ("generated", datetime.datetime.now().strftime("%Y-%m-%d %H:%M")),
        ("elapsed", round(time.time() - t0, 2)),
        ("sourceFiles", n_sources),
        ("keywords", keywords),
        ("kinds", [{"id": k, "label": v, "count": kinds.get(k, 0)} for k, v in KINDS.items()]),
        ("warnings", warnings),
    ])
    return OrderedDict([
        ("meta", meta), ("classes", classes), ("layouts", layout_list),
        ("edges", [OrderedDict([("f", e["f"]), ("t", e["t"]), ("via", e["via"]), ("refs", e["refs"])])
                   for e in edges]),
        ("roots", roots), ("orphanRoots", orphan_roots),
    ])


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


CSV_HEADER = ["区分", "種類", "名前", "画面名", "レイアウト / 使用しているクラス", "子のクラス",
              "使われている場所", "Activity から到達", "モジュール", "ファイル", "行"]


def _names(data):
    names = {c["id"]: c["name"] for c in data["classes"]}
    names.update({l["id"]: l["name"] + ".xml" for l in data["layouts"]})
    return names


def write_csv(data, out_path):
    names = _names(data)
    out_e, in_e = defaultdict(list), defaultdict(list)
    for e in data["edges"]:
        out_e[e["f"]].append(e)
        in_e[e["t"]].append(e)

    def fmt(es, key):
        return "; ".join("%s (%s)" % (names[e[key]], "/".join(e["via"])) for e in es)

    with open(out_path, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(CSV_HEADER)
        kind_label = dict(KINDS)
        for c in data["classes"]:
            outs = out_e[c["id"]]
            w.writerow(["クラス", kind_label[c["kind"]], c["fqn"], " / ".join(s["name"] for s in c["screen"]),
                        fmt([e for e in outs if e["t"].startswith("l:")], "t"),
                        fmt([e for e in outs if e["t"].startswith("c:")], "t"),
                        fmt(in_e[c["id"]], "f"), "はい" if c["reached"] else "いいえ",
                        c["module"], c["file"], c["line"]])
        for l in data["layouts"]:
            outs = out_e[l["id"]]
            w.writerow(["レイアウト", "layout", l["name"], " / ".join(s["name"] for s in l["screen"]),
                        "; ".join([names[e["t"]] for e in outs if e["t"].startswith("c:")] + l["external"]),
                        fmt([e for e in outs if e["t"].startswith("l:")], "t"),
                        fmt(in_e[l["id"]], "f"), "はい" if l["reached"] else "いいえ",
                        ", ".join(l["modules"]), "; ".join(v["path"] for v in l["variants"]), ""])


def write_json(data, out_path):
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)


def print_summary(data, out=None):
    out = out or sys.stderr
    kinds = data["meta"]["kinds"]
    print("", file=out)
    print("クラス: " + " / ".join("%s %d" % (k["label"], k["count"]) for k in kinds if k["count"]), file=out)
    print("レイアウト: %d" % len(data["layouts"]), file=out)
    with_screen = sum(1 for c in data["classes"] if c["screen"]) + sum(1 for l in data["layouts"] if l["screen"])
    print("画面名のコメントがあるもの: %d" % with_screen, file=out)
    has_layout = {e["f"] for e in data["edges"] if e["t"].startswith("l:")}
    no_layout = [c for c in data["classes"] if c["kind"] in ("activity", "fragment") and c["id"] not in has_layout]
    referenced = {e["t"] for e in data["edges"]}
    unused_layouts = [l for l in data["layouts"] if l["id"] not in referenced]
    if no_layout:
        print("レイアウトが見つからない Activity / Fragment: %d" % len(no_layout), file=out)
    if unused_layouts:
        print("どこからも使われていないレイアウト: %d" % len(unused_layouts), file=out)
    for w in data["meta"]["warnings"]:
        print("警告: " + w, file=out)


def main(argv=None):
    ap = argparse.ArgumentParser(
        description="Android プロジェクトの UI ファイル（Activity / Fragment / View とレイアウト）を関連付けて"
                    "一覧化し、HTML / CSV / JSON で出力します。")
    ap.add_argument("project", help="Android プロジェクトのルートディレクトリ")
    ap.add_argument("-o", "--output", default="ui-files.html", help="出力 HTML（既定: ui-files.html）")
    ap.add_argument("--csv", help="一覧を CSV でも出力する場合のパス")
    ap.add_argument("--json", help="解析結果を JSON でも出力する場合のパス")
    ap.add_argument("--keyword", action="append", default=[], metavar="WORD",
                    help="画面名として拾う語（既定: 画面）。複数指定可。指定すると既定は置き換わる")
    ap.add_argument("--exclude", action="append", default=[], metavar="GLOB",
                    help="除外するパス（ルートからの相対, glob）。複数指定可。例: '*/legacy/*'")
    ap.add_argument("--title", help="HTML に表示するタイトル（既定: ルートディレクトリ名）")
    ap.add_argument("-q", "--quiet", action="store_true", help="進捗とサマリーの表示を抑制する")
    args = ap.parse_args(argv)

    if not os.path.isdir(args.project):
        ap.error("ディレクトリが見つかりません: %s" % args.project)
    keywords = [k for k in args.keyword if k.strip()] or list(DEFAULT_KEYWORDS)
    data = scan_project(args.project, args.exclude, keywords, verbose=not args.quiet)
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
