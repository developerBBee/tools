#!/usr/bin/env python3
"""
android-refactor: 解析ツールの結果を使って、確実に直せるものだけを書き換える

run-all の結果（android-var-to-val・android-visibility の JSON）を読み、次の 2 つを Kotlin のソースに当てる。

  val      … android-var-to-val の「val にできる」: var を val にする
             （本体のない setter（private set など）は val に書けないので消す）
  private  … android-visibility の「private にできる」: private を付ける
             （public / internal / protected と書いてあれば private に置き換える）

「要確認」などほかの区分と、どのバリアントにも入らない場所（ビルド外）の検出は書き換えない。

既定では書き込まない（dry-run）。差分（unified diff。対象のルートで `git apply` できる）と、
単一 HTML のプレビューを出す。--apply を指定したときだけ、対象のファイルに書き込む。

解析のあとにソースが変わっていることがあるため、書き換える前に、検出の行（JSON の code）が
今のソースの行と一致するかを確かめる。一致しないものは書き換えず「古い結果」として示す。

使い方:
    python3 refactor.py output/MyApp/20261221-120000/          # run-all の実行日時のディレクトリ
    python3 refactor.py output/MyApp/                          # いちばん新しい実行を使う
    python3 refactor.py output/MyApp/ --kind val --exclude 'app/src/legacy/*'
    python3 refactor.py output/MyApp/ --select refactor-selection.json --apply
    python3 refactor.py --project ~/src/MyApp --var-to-val var-to-val.json --visibility visibility.json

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

HERE = os.path.dirname(os.path.abspath(__file__))
TEMPLATE_PATH = os.path.join(HERE, "template.html")
DATA_MARKER = "/*__REFACTOR_DATA__*/null"
TOOL_NAME = "android-refactor"

KINDS = ["val", "private"]
KIND_LABELS = {"val": "val にする", "private": "private にする"}
# 書き換えの種類ごとの入力（run-all のディレクトリ名・ファイル名、JSON の meta.tool、対象の区分）
SOURCES = {
    "val": {"dir": "var-to-val", "file": "var-to-val.json", "tool": "android-var-to-val", "status": "val",
            "option": "--var-to-val"},
    "private": {"dir": "visibility", "file": "visibility.json", "tool": "android-visibility", "status": "private",
                "option": "--visibility"},
}
STATES = ["ok", "moved", "stale", "skip"]
STATE_LABELS = {"ok": "適用できる", "moved": "適用できる（行が移動）", "stale": "古い結果", "skip": "位置を特定できない"}
APPLICABLE = ("ok", "moved")
OUTSIDE_LABEL = "ビルド外"
SNIPPET_MAX = 160   # var-to-val・visibility の make_snippet と同じ

# Kotlin の修飾子（https://kotlinlang.org/docs/keyword-reference.html#modifier-keywords）
VISIBILITIES = ("public", "protected", "internal", "private")
MODIFIERS = set(VISIBILITIES) | {
    "expect", "actual", "final", "open", "abstract", "sealed", "const", "external", "override", "lateinit",
    "tailrec", "vararg", "suspend", "inner", "enum", "annotation", "companion", "inline", "value", "infix",
    "operator", "data", "noinline", "crossinline", "reified",
}
DECL_KEYWORDS = r"(?:fun|val|var|class|object|interface|typealias)"
SETTER_RE = re.compile(r"(?:@[\w.:]+(?:\([^()]*\))?\s+|(?:%s|override|open|final|inline|external)\s+)*set"
                       % "|".join(VISIBILITIES))


class InputError(Exception):
    """引数・入力ファイルの誤り（終了コード 2）。"""


# ---------------------------------------------------------------------------
# 入力
# ---------------------------------------------------------------------------
def run_dir_key(name):
    """run-all の実行日時のディレクトリ名（20261221-120000, 20261221-120000-2）の並べ方。"""
    m = re.match(r"^(\d{8}-\d{6})(?:-(\d+))?$", name)
    return (m.group(1), int(m.group(2) or 1)) if m else (name, 0)


def resolve_run_dir(path):
    """実行日時のディレクトリ（summary.json がある）か、その親（いちばん新しい実行を使う）。"""
    if os.path.isfile(os.path.join(path, "summary.json")):
        return path
    runs = [n for n in os.listdir(path) if os.path.isfile(os.path.join(path, n, "summary.json"))]
    if not runs:
        raise InputError("run-all の結果（summary.json）が見つかりません: %s" % path)
    return os.path.join(path, max(runs, key=run_dir_key))


def load_tool_json(path, kind):
    src = SOURCES[kind]
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError) as e:
        raise InputError("%s を読み込めません: %s" % (path, e))
    tool = data.get("meta", {}).get("tool") if isinstance(data, dict) else None
    if tool != src["tool"]:
        raise InputError("%s は %s の JSON ではありません（meta.tool: %s）" % (path, src["tool"], tool))
    if not isinstance(data.get("findings"), list):
        raise InputError("%s に findings がありません" % path)
    return data


def load_inputs(results=None, project=None, paths=None, kinds=KINDS):
    """入力の JSON と対象のプロジェクトを決める。

    戻り値: (project, {kind: (path, data)}, run_dir, warnings)
    """
    paths = dict(paths or {})
    warnings = []
    run_dir = None
    summary = {}
    if results:
        if not os.path.isdir(results):
            raise InputError("ディレクトリが見つかりません: %s" % results)
        run_dir = resolve_run_dir(results)
        try:
            with open(os.path.join(run_dir, "summary.json"), "r", encoding="utf-8") as f:
                summary = json.load(f)
        except (OSError, ValueError) as e:
            raise InputError("summary.json を読み込めません: %s" % e)
    sources = {}
    for kind in kinds:
        path = paths.get(kind)
        if not path and run_dir:
            cand = os.path.join(run_dir, SOURCES[kind]["dir"], SOURCES[kind]["file"])
            if os.path.isfile(cand):
                path = cand
            else:
                warnings.append("%s の結果がないため、「%s」は扱いません（%s）"
                                % (SOURCES[kind]["tool"], KIND_LABELS[kind],
                                   os.path.relpath(cand, run_dir).replace(os.sep, "/")))
                continue
        if not path:
            continue
        sources[kind] = (path, load_tool_json(path, kind))
        if "ignoreReflection" not in sources[kind][1].get("meta", {}):
            warnings.append("%s の結果は、リフレクションの可能性を調べない以前の版のものです。解析し直してください"
                            % SOURCES[kind]["tool"])
    if not sources:
        raise InputError("解析結果がありません。run-all の結果のディレクトリか、--var-to-val / --visibility を"
                         "指定してください")
    project = project or summary.get("project")
    if not project:
        raise InputError("対象のプロジェクトが分かりません。--project で指定してください")
    if not os.path.isdir(project):
        raise InputError("対象のプロジェクトのディレクトリが見つかりません: %s（--project で指定できます）" % project)
    return project, sources, run_dir, warnings


# ---------------------------------------------------------------------------
# 行の照合
# ---------------------------------------------------------------------------
def make_snippet(raw_line, col):
    """var-to-val・visibility の make_snippet と同じ（JSON の code と比べるため）。"""
    line = raw_line.rstrip().replace("\t", " ")
    lead = len(line) - len(line.lstrip())
    line = line[lead:]
    col = max(0, col - lead)
    if len(line) > SNIPPET_MAX:
        start = max(0, min(col - 40, len(line) - SNIPPET_MAX))
        prefix = "…" if start > 0 else ""
        line = prefix + line[start:start + SNIPPET_MAX] + ("…" if start + SNIPPET_MAX < len(line) else "")
    return line


def line_matches(line, code, col0):
    """今のソースの行 line が、解析したときの行（code）と同じか。"""
    if col0 is not None and make_snippet(line, col0) == code:
        return True
    norm = line.rstrip().replace("\t", " ").strip()
    if "…" not in code:
        return norm == code
    parts = [p for p in code.split("…") if p]
    return bool(parts) and all(p in norm for p in parts)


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
        self.lines = [self.line(i + 1) for i in range(len(self.starts))]

    def line(self, n):
        """n 行目（1 始まり）の内容（改行を含まない）。"""
        s = self.starts[n - 1]
        e = self.text.find("\n", s)
        e = len(self.text) if e < 0 else e
        return self.text[s:e].rstrip("\r")

    def offset(self, line, col0):
        return self.starts[line - 1] + col0

    def line_end(self, line):
        """n 行目の改行の直後の位置（最後の行は末尾）。"""
        e = self.text.find("\n", self.starts[line - 1])
        return len(self.text) if e < 0 else e + 1

    def encoded(self, text):
        return (("\ufeff" if self.bom else "") + text).encode("utf-8")


def find_line(sf, f, col0):
    """検出の行を探す。(行, 状態, 理由)。行が変わっていれば、同じ内容の行がファイルに 1 つだけあるときに使う。"""
    line, code = f.get("line"), f.get("code", "")
    if isinstance(line, int) and 1 <= line <= len(sf.lines) and line_matches(sf.lines[line - 1], code, col0):
        return line, "ok", ""
    hits = [i + 1 for i, text in enumerate(sf.lines) if line_matches(text, code, None)]
    if len(hits) == 1:
        return hits[0], "moved", "%d 行目から %d 行目に移動しています" % (line, hits[0])
    if hits:
        return None, "stale", "解析したときの行（%d 行目）と内容が違い、同じ内容の行が %d か所あります" % (line, len(hits))
    return None, "stale", "解析したときの行（%d 行目）と内容が違います。解析し直してください" % line


# ---------------------------------------------------------------------------
# 書き換えの位置
# ---------------------------------------------------------------------------
def first_name(f):
    """var-to-val の name（分解宣言は "a, b"）の先頭の名前。"""
    return f.get("name", "").split(",")[0].strip().strip("`")


def locate_var(text, f, col0):
    """行 text の中の var の位置（0 始まり）。見つからなければ None。"""
    def is_var(i):
        return text[i:i + 3] == "var" and (i == 0 or not (text[i - 1].isalnum() or text[i - 1] == "_")) \
            and (i + 3 >= len(text) or not (text[i + 3].isalnum() or text[i + 3] == "_"))
    if col0 is not None and 0 <= col0 < len(text) and is_var(col0):
        return col0
    name = re.escape(first_name(f))
    hits = [m.start() for m in re.finditer(r"\bvar\s*(?:\(\s*`?%s`?|`?%s`?\b)" % (name, name), text)]
    return hits[0] if len(hits) == 1 else None


def locate_name(text, name, col0):
    if col0 is not None and (text[col0:].startswith(name) or text[col0:].startswith("`" + name + "`")):
        return col0
    hits = [m.start() for m in re.finditer(r"(?<![\w`])`?%s`?(?![\w`])" % re.escape(name), text)]
    hits = [h for h in hits if re.search(r"\b%s\b" % DECL_KEYWORDS, text[:h])]
    return hits[0] if len(hits) == 1 else None


def modifier_region(text, name_col):
    """宣言の名前の前にある修飾子の範囲 (開始, キーワードの位置)。見つからなければ None。

    キーワード（fun / val / class など）の前に続く修飾子をさかのぼる。アノテーションは範囲に含めない。
    """
    kws = list(re.finditer(r"\b%s\b" % DECL_KEYWORDS, text[:name_col]))
    if not kws:
        return None
    kw = kws[-1]
    start = kw.start()
    words = MODIFIERS | ({"fun"} if kw.group(0) == "interface" else set())   # fun interface
    while True:
        m = re.search(r"(?:^|(?<=\s))([a-z]+)\s+$", text[:start])
        if not m or m.group(1) not in words:
            break
        start = m.start(1)
    return start, kw.start()


def plan_val(sf, f, line, col0):
    """var → val の編集 [(開始, 終わり, 置き換え)]。できなければ (None, 理由)。"""
    if "setter" not in f and f.get("kind") in ("member", "top"):
        # 以前の版の var-to-val の JSON には setter の範囲がない。private set が残るおそれがあるので書き換えない
        return None, "以前の版の var-to-val の結果で、setter（private set など）の有無が分かりません。解析し直してください"
    text = sf.lines[line - 1]
    i = locate_var(text, f, col0)
    if i is None:
        return None, "行の中に var が見つかりません"
    off = sf.offset(line, i)
    edits = [(off, off + 3, "val")]
    setter = f.get("setter")
    if setter:
        try:
            l1, c1, l2, c2 = [int(x) for x in setter]
        except (TypeError, ValueError):
            return None, "setter の位置を読み取れません"
        delta = line - f["line"]
        l1, l2 = l1 + delta, l2 + delta
        if not (1 <= l1 <= l2 <= len(sf.lines)):
            return None, "setter の位置がファイルの外です"
        s, e = sf.offset(l1, c1 - 1), sf.offset(l2, c2 - 1)
        body = sf.text[s:e]
        if not SETTER_RE.fullmatch(body.replace("\r", "")):
            return None, "本体のない setter（private set など）が解析したときの位置にありません"
        before = sf.text[sf.starts[l1 - 1]:s]
        after = sf.text[e:sf.line_end(l2)]
        if before.strip() == "" and after.strip() == "":
            s, e = sf.starts[l1 - 1], sf.line_end(l2)   # 行ごと消す
        else:
            while s > 0 and sf.text[s - 1] in " \t":
                s -= 1
        edits.append((s, e, ""))
    return edits, ""


def plan_private(sf, f, line, col0):
    text = sf.lines[line - 1]
    name = f.get("name", "").strip("`")
    i = locate_name(text, name, col0)
    if i is None:
        return None, "行の中に宣言の名前が見つかりません"
    region = modifier_region(text, i)
    if region is None:
        return None, "宣言のキーワード（fun / val / class など）が同じ行にありません"
    start, kw = region
    mods = list(re.finditer(r"\b(%s)\b" % "|".join(VISIBILITIES), text[start:kw]))
    expected = f.get("visibility") or "public"
    if mods:
        m = mods[0]
        if m.group(1) == "private":
            return None, "すでに private です"
        if m.group(1) != expected:
            return None, "可視性が解析したときと違います（%s → %s）" % (expected, m.group(1))
        off = sf.offset(line, start + m.start(1))
        return [(off, off + len(m.group(1)), "private")], ""
    if expected != "public":
        return None, "可視性が解析したときと違います（%s → 書いていない）" % expected
    off = sf.offset(line, start)
    return [(off, off, "private ")], ""


def apply_edits(text, edits):
    """編集を後ろから当てる。同じ位置では置き換え（var → val）を挿入（private ）より先に当てる。"""
    for s, e, rep in sorted(edits, key=lambda x: (x[0], x[1]), reverse=True):
        text = text[:s] + rep + text[e:]
    return text


def preview(sf, edits):
    """変更の前後の行 [{"line", "before", "after"}]（after が None は行を消す）。"""
    lo = min(s for s, _, _ in edits)
    end = max(e for _, e, _ in edits)
    first = bisect.bisect_right(sf.starts, lo)   # lo を含む行（1 始まり）
    last = first
    while last < len(sf.starts) and sf.starts[last] < end:
        last += 1
    seg_s, seg_e = sf.starts[first - 1], sf.line_end(last)
    seg = sf.text[seg_s:seg_e]
    new = apply_edits(seg, [(s - seg_s, e - seg_s, r) for s, e, r in edits])
    old_lines = [x.rstrip("\r") for x in seg.split("\n")]
    new_lines = [x.rstrip("\r") for x in new.split("\n")]
    if seg.endswith("\n"):
        old_lines.pop()
        if new_lines and new_lines[-1] == "":
            new_lines.pop()
    rows = []
    for i, before in enumerate(old_lines):
        rows.append({"line": first + i, "before": before, "after": new_lines[i] if i < len(new_lines) else None})
    return rows


# ---------------------------------------------------------------------------
# 計画
# ---------------------------------------------------------------------------
def change_id(kind, f):
    return "%s:%s:%s:%s" % (kind, f.get("file", ""), f.get("line", ""), f.get("name", ""))


def path_selected(path, includes, excludes):
    if includes and not any(fnmatch.fnmatch(path, p) for p in includes):
        return False
    return not any(fnmatch.fnmatch(path, p) for p in excludes)


def build_plan(project, sources, kinds=KINDS, includes=(), excludes=(), select=None):
    """書き換えの計画を作る（ファイルには書き込まない）。"""
    t0 = time.time()
    changes = []
    counts = OrderedDict()
    files = {}
    warnings = []
    seen = set()
    for kind in KINDS:
        if kind not in sources:
            continue
        path, data = sources[kind]
        status = SOURCES[kind]["status"]
        c = counts[kind] = OrderedDict([("findings", len(data["findings"])), ("target", 0), ("otherStatus", 0),
                                        ("outside", 0), ("filtered", 0)])
        for f in data["findings"]:
            if f.get("status") != status:
                c["otherStatus"] += 1
                continue
            if f.get("variants") == OUTSIDE_LABEL:
                c["outside"] += 1
                continue
            rel = f.get("file", "")
            if kind not in kinds or not path_selected(rel, includes, excludes):
                c["filtered"] += 1
                continue
            cid = change_id(kind, f)
            if cid in seen:
                continue
            seen.add(cid)
            c["target"] += 1
            col0 = f["column"] - 1 if isinstance(f.get("column"), int) and f["column"] >= 1 else None
            ch = OrderedDict([
                ("id", cid), ("kind", kind), ("state", "skip"), ("file", rel), ("line", f.get("line")),
                ("newLine", None), ("name", f.get("name", "")), ("declKind", f.get("kind", "")),
                ("container", f.get("container", "")), ("variants", f.get("variants", "")),
                ("reason", ""), ("lines", []), ("selected", False),
            ])
            changes.append(ch)
            full = os.path.join(project, rel)
            if rel not in files:
                try:
                    files[rel] = SourceFile(full)
                except OSError:
                    files[rel] = "ファイルが見つかりません"
                except UnicodeDecodeError:
                    files[rel] = "UTF-8 として読めません"
            sf = files[rel]
            if isinstance(sf, str):
                ch["state"], ch["reason"] = "stale" if sf.startswith("ファイルが") else "skip", sf
                continue
            line, state, why = find_line(sf, f, col0)
            if line is None:
                ch["state"], ch["reason"] = state, why
                continue
            plan = plan_val if kind == "val" else plan_private
            edits, err = plan(sf, f, line, col0 if state == "ok" else None)
            if edits is None:
                ch["state"], ch["reason"] = "skip", err
                continue
            ch["state"], ch["reason"], ch["newLine"] = state, why, line
            ch["edits"] = edits
            ch["lines"] = preview(sf, edits)
    # 同じ位置を 2 つの変更が書き換えるもの（通常は起きない）は、後のほうを外す
    by_file = {}
    for ch in changes:
        if ch["state"] in APPLICABLE:
            by_file.setdefault(ch["file"], []).append(ch)
    for rel, chs in by_file.items():
        taken = []
        for ch in chs:
            spans = [(s, e) for s, e, _ in ch["edits"] if e > s]
            if any(s < te and ts < e for s, e in spans for ts, te in taken):
                ch["state"], ch["reason"] = "skip", "ほかの変更と同じ位置を書き換えます"
                continue
            taken += spans
    select_ids = None
    if select is not None:
        select_ids = set(select)
        known = {ch["id"] for ch in changes}
        missing = sorted(select_ids - known)
        if missing:
            warnings.append("--select の %d 件は、今回の対象に見つかりませんでした（例: %s）"
                            % (len(missing), missing[0]))
    for ch in changes:
        ch["selected"] = ch["state"] in APPLICABLE and (select_ids is None or ch["id"] in select_ids)
    changes.sort(key=lambda c: (c["file"], c["newLine"] or c["line"] or 0, KINDS.index(c["kind"]), c["name"]))
    meta = OrderedDict([
        ("tool", TOOL_NAME), ("project", os.path.abspath(project)),
        ("title", os.path.basename(os.path.abspath(project).rstrip(os.sep)) or project),
        ("generated", time.strftime("%Y-%m-%d %H:%M")),
        ("sources", OrderedDict((k, OrderedDict([("path", os.path.abspath(p)),
                                                 ("generated", d["meta"].get("generated", ""))]))
                                for k, (p, d) in sources.items())),
        ("kinds", [k for k in KINDS if k in kinds and k in sources]),
        ("includes", list(includes)), ("excludes", list(excludes)),
        ("select", select is not None),
        ("counts", counts),
        ("states", OrderedDict((s, sum(1 for c in changes if c["state"] == s)) for s in STATES)),
        ("selectedChanges", sum(1 for c in changes if c["selected"])),
        ("selectedFiles", len({c["file"] for c in changes if c["selected"]})),
        ("warnings", warnings),
        ("elapsed", round(time.time() - t0, 2)),
    ])
    return {"meta": meta, "changes": changes, "_files": files}


def new_texts(plan):
    """選んだ変更を当てた後のファイルの内容 {相対パス: (SourceFile, 新しい本文)}。"""
    edits = {}
    for ch in plan["changes"]:
        if ch["selected"]:
            edits.setdefault(ch["file"], []).extend(ch["edits"])
    return OrderedDict((rel, (plan["_files"][rel], apply_edits(plan["_files"][rel].text, eds)))
                       for rel, eds in sorted(edits.items()))


def split_lines(text):
    """改行（\n）だけで分ける（splitlines は \x0c や U+2028 でも分けてしまう）。"""
    return re.findall(r"[^\n]*\n|[^\n]+$", text)


def make_patch(plan):
    """unified diff（対象のルートで git apply / patch -p1 できる）。"""
    out = []
    for rel, (sf, text) in new_texts(plan).items():
        bom = "\ufeff" if sf.bom else ""   # 差分の 1 行目にも BOM を残す（git apply がバイトで比べるため）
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
    changes = []
    for ch in plan["changes"]:
        ch = OrderedDict((k, v) for k, v in ch.items() if k != "edits")
        changes.append(ch)
    return OrderedDict([("meta", plan["meta"]), ("changes", changes)])


def write_html(plan, out_path, patch):
    with open(TEMPLATE_PATH, "r", encoding="utf-8") as f:
        tpl = f.read()
    data = public_plan(plan)
    data["patchLines"] = patch.count("\n")
    data["labels"] = {"kinds": KIND_LABELS, "states": STATE_LABELS}
    payload = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
    payload = payload.replace("</", "<\\/").replace("<!--", "<\\!--")
    payload = payload.replace("\u2028", "\\u2028").replace("\u2029", "\\u2029")
    if DATA_MARKER not in tpl:
        raise RuntimeError("template.html にデータの埋め込み位置がありません")
    with open(out_path, "w", encoding="utf-8") as f:
        f.write(tpl.replace(DATA_MARKER, payload, 1))


CSV_COLUMNS = ["id", "kind", "state", "selected", "file", "line", "newLine", "name", "declKind", "container",
               "variants", "before", "after", "reason"]


def write_csv(plan, out_path):
    with open(out_path, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(CSV_COLUMNS)
        for ch in plan["changes"]:
            before = "\n".join(r["before"] for r in ch["lines"])
            after = "\n".join(r["after"] for r in ch["lines"] if r["after"] is not None)
            w.writerow([ch["id"], KIND_LABELS[ch["kind"]], STATE_LABELS[ch["state"]], "1" if ch["selected"] else "",
                        ch["file"], ch["line"], ch["newLine"] or "", ch["name"], ch["declKind"], ch["container"],
                        ch["variants"], before, after, ch["reason"]])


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
        raise InputError("--select は、refactor の HTML で保存した選択の JSON を指定してください: %s" % path)
    return [str(x) for x in data["ids"]]


def print_summary(plan, out=None):
    out = out or sys.stderr
    meta = plan["meta"]
    print("対象: %s" % meta["project"], file=out)
    for kind, c in meta["counts"].items():
        n = Counter(ch["state"] for ch in plan["changes"] if ch["kind"] == kind)
        print("  %s: %d 件（適用できる %d / 古い結果 %d / 位置を特定できない %d）%s"
              % (KIND_LABELS[kind], c["target"], n["ok"] + n["moved"], n["stale"], n["skip"],
                 "　ビルド外 %d 件は対象外" % c["outside"] if c["outside"] else ""), file=out)
    print("選んだ変更: %d 件（%d ファイル）" % (meta["selectedChanges"], meta["selectedFiles"]), file=out)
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
        description="run-all の解析結果（var-to-val・visibility）から、確実に直せるもの（var → val、private にする）"
                    "だけを書き換えます。既定では書き込まず、差分（.patch）と HTML のプレビューを出力します。")
    ap.add_argument("results", nargs="?",
                    help="run-all の実行日時のディレクトリ（output/<名前>/<実行日時>/）。"
                         "output/<名前>/ を指定すると、いちばん新しい実行を使う")
    ap.add_argument("--project", help="対象のプロジェクトのルート（既定: run-all の summary.json の project）")
    ap.add_argument("--var-to-val", metavar="JSON", help="android-var-to-val の --json の出力（run-all の結果より優先）")
    ap.add_argument("--visibility", metavar="JSON", help="android-visibility の --json の出力（run-all の結果より優先）")
    ap.add_argument("--kind", action="append", choices=KINDS,
                    help="書き換えの種類（val: var を val にする / private: private にする）。複数指定可。既定は両方")
    ap.add_argument("--include", action="append", default=[], metavar="GLOB",
                    help="このパス（ルートからの相対, glob）のファイルだけを対象にする。複数指定可")
    ap.add_argument("--exclude", action="append", default=[], metavar="GLOB",
                    help="対象から外すパス（ルートからの相対, glob）。複数指定可")
    ap.add_argument("--select", metavar="JSON", help="HTML の「選択を保存」で保存した JSON。選んだ変更だけを当てる")
    ap.add_argument("-o", "--output", default="refactor.html", help="出力 HTML（既定: refactor.html）")
    ap.add_argument("--patch", default="refactor.patch", help="出力する差分（既定: refactor.patch）")
    ap.add_argument("--csv", help="変更の一覧を CSV でも出力する場合のパス")
    ap.add_argument("--json", help="変更の一覧を JSON でも出力する場合のパス")
    ap.add_argument("--apply", action="store_true", help="選んだ変更を対象のファイルに書き込む（既定は書き込まない）")
    ap.add_argument("-y", "--yes", action="store_true", help="--apply の確認を省略する")
    ap.add_argument("-q", "--quiet", action="store_true", help="サマリーの表示を抑制する")
    args = ap.parse_args(argv)

    kinds = args.kind or KINDS
    paths = {"val": args.var_to_val, "private": args.visibility}
    if not args.results and not any(paths.values()):
        return fail("run-all の結果のディレクトリか、--var-to-val / --visibility を指定してください")
    try:
        select = load_select(args.select) if args.select else None
        project, sources, run_dir, warnings = load_inputs(args.results, args.project, paths, kinds)
        missing = [k for k in (args.kind or []) if k not in sources]
        if missing:
            raise InputError("「%s」の解析結果がありません（%s を指定してください）"
                             % (KIND_LABELS[missing[0]], SOURCES[missing[0]]["option"]))
    except InputError as e:
        return fail(str(e))
    plan = build_plan(project, sources, kinds, args.include, args.exclude, select)
    plan["meta"]["warnings"] = warnings + plan["meta"]["warnings"]
    plan["meta"]["runDir"] = os.path.abspath(run_dir) if run_dir else ""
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

    if not args.apply:
        if not args.quiet and plan["meta"]["selectedChanges"]:
            print("ファイルは書き換えていません。書き込むには --apply を指定してください"
                  "（差分は対象のルートで git apply でも当てられます）", file=sys.stderr)
        return 0
    n = plan["meta"]["selectedChanges"]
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
        print("%d 個のファイルに書き込みました。解析の結果は古くなったので、run-all を実行し直してください"
              % written, file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
