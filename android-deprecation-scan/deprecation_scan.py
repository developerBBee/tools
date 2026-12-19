#!/usr/bin/env python3
"""
android-deprecation-scan: Android プロジェクトの非推奨 API・古い書き方を検出し、
ローカルで開ける単一 HTML（と CSV / JSON）に一覧化する静的解析ツール。

- Python 3.8+ 標準ライブラリのみで動作（追加インストール不要・ネットワーク通信なし）
- 対象: Kotlin / Java / Gradle（Groovy・Kotlin DSL）/ libs.versions.toml /
        gradle.properties / AndroidManifest.xml / res 配下の XML
- ルールは rules.json に定義（--rules で追加、--disable で無効化）
- コメントは検出対象外。Kotlin / Java は文字列リテラルの中も対象外

使い方:
    python3 deprecation_scan.py <プロジェクトのルート> [-o 出力.html] [--csv 出力.csv]
                                [--json 出力.json] [--compare 前回.json] ...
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
from collections import Counter, OrderedDict

TOOL_NAME = "android-deprecation-scan"
TOOL_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(TOOL_DIR, os.pardir, "android-common"))
try:
    import android_variants as av
except ImportError:  # pragma: no cover
    raise SystemExit("android-common/android_variants.py が見つかりません。"
                     "android-deprecation-scan と android-common を同じディレクトリに置いてください。")
TEMPLATE_PATH = os.path.join(TOOL_DIR, "template.html")
RULES_PATH = os.path.join(TOOL_DIR, "rules.json")
DATA_MARKER = "/*__SCAN_DATA__*/null"

SEVERITIES = ["high", "medium", "low", "info"]
SEVERITY_LABELS = {"high": "高", "medium": "中", "low": "低", "info": "情報"}
KINDS = ["kotlin", "java", "gradle", "toml", "properties", "manifest", "xml"]
KIND_ALIASES = {"code": ["kotlin", "java"], "all": KINDS}

# どこにあってもスキップするディレクトリ
ALWAYS_SKIP_DIRS = set(av.ALWAYS_SKIP_DIRS) | {"node_modules", ".svn", ".hg", "__pycache__"}
# src/ 配下以外にあるときだけスキップするディレクトリ（パッケージ名として使われ得るため）
OUTSIDE_SRC_SKIP_DIRS = set(av.OUTSIDE_SRC_SKIP_DIRS) | {"intermediates"}
# モジュール単位の設定ファイル。ソースセットに属さず、どのバリアントでも使われる
MODULE_LEVEL_KINDS = ("gradle", "toml", "properties")
OUTSIDE_LABEL = "ビルド外"

IGNORE_RE = re.compile(r"deprecation-scan:ignore(-next-line)?(?:\[([^\]]*)\])?")
SNIPPET_MAX = 240


# ---------------------------------------------------------------------------
# ルール
# ---------------------------------------------------------------------------
class Rule:
    def __init__(self, d, source):
        for key in ("id", "severity", "title", "targets", "pattern"):
            if key not in d:
                raise ValueError("%s: ルールに %s がありません: %r" % (source, key, d.get("id")))
        self.id = d["id"]
        self.severity = d["severity"]
        if self.severity not in SEVERITIES:
            raise ValueError("%s: %s の severity が不正です: %s" % (source, self.id, self.severity))
        self.category = d.get("category", "その他")
        self.title = d["title"]
        self.message = d.get("message", "")
        self.replacement = d.get("replacement", "")
        self.match_strings = bool(d.get("match_strings", False))
        self.source = source
        kinds = []
        for t in d["targets"]:
            for k in KIND_ALIASES.get(t, [t]):
                if k not in KINDS:
                    raise ValueError("%s: %s の targets が不正です: %s" % (source, self.id, t))
                if k not in kinds:
                    kinds.append(k)
        self.targets = kinds
        try:
            self.regex = re.compile(d["pattern"], re.MULTILINE)
            self.require = re.compile(d["require"], re.MULTILINE) if d.get("require") else None
        except re.error as e:
            raise ValueError("%s: %s の正規表現が不正です: %s" % (source, self.id, e))
        self.pattern = d["pattern"]

    def to_json(self):
        return {"id": self.id, "severity": self.severity, "category": self.category,
                "title": self.title, "message": self.message, "replacement": self.replacement,
                "targets": self.targets, "pattern": self.pattern, "source": self.source}


def load_rules(paths, disabled, min_severity):
    """rules.json と追加ルールを読み込む。同じ id は後のファイルで上書きする。"""
    rules = OrderedDict()
    for path in paths:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        items = data["rules"] if isinstance(data, dict) else data
        source = "builtin" if os.path.abspath(path) == RULES_PATH else os.path.basename(path)
        for d in items:
            if d.get("disabled"):
                rules.pop(d.get("id"), None)
                continue
            r = Rule(d, source)
            rules[r.id] = r
    unknown = [i for i in disabled if i not in rules]
    if unknown:
        raise ValueError("--disable に存在しないルール ID があります: %s" % ", ".join(unknown))
    limit = SEVERITIES.index(min_severity)
    return [r for r in rules.values()
            if r.id not in disabled and SEVERITIES.index(r.severity) <= limit]


# ---------------------------------------------------------------------------
# 前処理: コメント（と必要に応じて文字列リテラル）を空白化。改行と文字位置は保持する
# ---------------------------------------------------------------------------
def _blank(s):
    return "".join("\n" if ch == "\n" else " " for ch in s)


def strip_c_like(src, kotlin, keep_strings, single_quote_strings=False):
    """Kotlin / Java / Gradle 用。// と /* */ を空白化し、keep_strings=False なら文字列の中身も空白化する。"""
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
        elif c == '"' or (c == "'" and single_quote_strings):
            triple = c * 3
            raw = src.startswith(triple, i)
            delim = triple if raw else c
            j = i + len(delim)
            while j < n:
                if src.startswith(delim, j):
                    j += len(delim)
                    break
                if src[j] == "\\" and (not raw or not kotlin):
                    j += 2
                    continue
                if src[j] == "\n" and not raw:  # 閉じ忘れ対策
                    break
                j += 1
            j = min(j, n)
            if keep_strings:
                out.append(src[i:j])
            else:
                body = src[i:j]
                # 区切りの引用符は残し、中身だけ空白化
                k = len(delim)
                end_k = len(delim) if body.endswith(delim) and len(body) >= 2 * k else 0
                out.append(body[:k] + _blank(body[k:len(body) - end_k]) + body[len(body) - end_k:])
            i = j
        elif c == "'":  # 文字リテラル
            j = i + 1
            while j < n and src[j] != "'" and src[j] != "\n":
                j += 2 if src[j] == "\\" else 1
            j = min(j + 1, n)
            out.append(src[i:j] if keep_strings else _blank(src[i:j]))
            i = j
        else:
            out.append(c)
            i += 1
    return "".join(out)


def strip_hash_comments(src, quote_aware):
    """toml / properties 用。# 以降（properties は行頭の # と !）を空白化する。"""
    lines = src.split("\n")
    out = []
    for line in lines:
        if not quote_aware:
            s = line.lstrip()
            out.append(_blank(line) if s.startswith("#") or s.startswith("!") else line)
            continue
        quote, cut = None, None
        for idx, ch in enumerate(line):
            if quote:
                if ch == "\\" and quote == '"':
                    continue
                if ch == quote:
                    quote = None
            elif ch in "\"'":
                quote = ch
            elif ch == "#":
                cut = idx
                break
        out.append(line if cut is None else line[:cut] + " " * (len(line) - cut))
    return "\n".join(out)


XML_COMMENT_RE = re.compile(r"<!--.*?-->", re.DOTALL)


def strip_xml(src):
    return XML_COMMENT_RE.sub(lambda m: _blank(m.group(0)), src)


def clean_texts(src, kind):
    """(コメントと文字列を除いた本文, コメントだけ除いた本文) を返す。"""
    if kind in ("kotlin", "java"):
        kotlin = kind == "kotlin"
        return strip_c_like(src, kotlin, False), strip_c_like(src, kotlin, True)
    if kind == "gradle":
        t = strip_c_like(src, True, True, single_quote_strings=True)
        return t, t
    if kind == "toml":
        t = strip_hash_comments(src, True)
        return t, t
    if kind == "properties":
        t = strip_hash_comments(src, False)
        return t, t
    t = strip_xml(src)
    return t, t


# ---------------------------------------------------------------------------
# プロジェクト走査
# ---------------------------------------------------------------------------
def file_kind(rel):
    name = rel.rsplit("/", 1)[-1]
    if name.endswith(".gradle") or name.endswith(".gradle.kts"):
        return "gradle"
    if name.endswith(".kt"):
        return "kotlin"
    if name.endswith(".java"):
        return "java"
    if name.endswith(".versions.toml"):
        return "toml"
    if name == "gradle.properties":
        return "properties"
    if name == "AndroidManifest.xml":
        return "manifest"
    if name.endswith(".xml") and "/res/" in "/" + rel:
        return "xml"
    return None


def find_files(root, include_tests, excludes, index):
    """[(絶対パス, 相対パス, 種類, [SourceLocation, ...])]。テスト用のソースセットは include_tests のときだけ。"""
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
            locs = index.classify_all(rel)
            # テストの判定は接頭辞（test / androidTest / testFixtures）。"latest" はテストではない
            if not include_tests and kind not in MODULE_LEVEL_KINDS and any(loc.is_test for loc in locs):
                continue
            files.append((os.path.join(dirpath, f), rel, kind, locs))
    return files


SET_KINDS = ("main", "test", "androidTest", "testFixtures")
BUILD_CTX = "@build"


def ctx_of(loc, kind):
    """(モジュールの相対ディレクトリ, ソースセット名)。build.gradle などモジュール単位のファイルは "@build"、
    どのソースセットにも属さなければ "?<名前>"。"""
    if kind in MODULE_LEVEL_KINDS and not loc.source_set:
        return (loc.module, BUILD_CTX)
    return (loc.module, loc.source_set or "?" + (loc.dir_name or ""))


def plan_masks(modules, ctxs, warnings):
    """(バリアントの並び [(名前, フレーバー, ビルドタイプ)], コンテキスト → 含まれるバリアントのビットマスク)。
    Gradle を読めないときは、すべての場所を 1 つの仮のバリアントに含める（従来どおりすべてを検査する）。"""
    plans, notes = av.variant_plans(modules)
    for n in notes:
        warnings.append("バリアントの対応を決められません: " + n)
    variants = [(name, flavors, bt) for name, flavors, bt, _ in plans]
    fallback = plans[0][3] is None
    if fallback and any(c[1] != BUILD_CTX for c in ctxs):
        warnings.append("ビルドバリアントを読み取れなかったため、すべての場所のファイルを検査対象にしました")
    all_mask = (1 << len(plans)) - 1
    mask = {}
    for ctx in ctxs:
        mrel, name = ctx
        if fallback or name == BUILD_CTX:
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
        return "(no-gradle)"   # Gradle のない構成（従来と同じ表示）
    return av.module_label(modules, rel)


def mask_list(m, all_mask, n):
    """ビットマスク → バリアントの添字のリスト（すべてなら None）。"""
    if m == all_mask:
        return None
    return [i for i in range(n) if m >> i & 1]


def mask_label(m, all_mask, variants):
    """「free × dev のみ」のような説明（すべてなら ""、どれにも入らなければ「ビルド外」）。"""
    if m == all_mask:
        return ""
    if not m:
        return OUTSIDE_LABEL
    return av.describe_variant_set([i for i in range(len(variants)) if m >> i & 1], variants) + " のみ"


# ---------------------------------------------------------------------------
# 検出
# ---------------------------------------------------------------------------
def parse_ignores(raw_lines):
    """行番号(1始まり) → 無視するルール ID の集合（None なら全ルール）。"""
    ignores = {}

    def add(line_no, ids):
        cur = ignores.get(line_no, set())
        if ids is None or cur is None:
            ignores[line_no] = None
        else:
            ignores[line_no] = cur | ids

    for idx, line in enumerate(raw_lines, 1):
        if "deprecation-scan:ignore" not in line:
            continue
        for m in IGNORE_RE.finditer(line):
            ids = None
            if m.group(2) is not None:
                ids = {s.strip() for s in m.group(2).split(",") if s.strip()} or None
            add(idx + 1 if m.group(1) else idx, ids)
    return ignores


def scan_file(path, kind, rules):
    """(検出リスト, 抑制された件数のカウンタ) を返す。検出は (rule, line, col, length, raw_line)。"""
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            src = f.read()
    except OSError as e:
        print("読み込めませんでした: %s (%s)" % (path, e), file=sys.stderr)
        return [], Counter()
    if src.startswith("\ufeff"):
        src = src[1:]
    src = src.replace("\r\n", "\n").replace("\r", "\n")
    targets = [r for r in rules if kind in r.targets]
    if not targets:
        return [], Counter()
    cleaned, with_strings = clean_texts(src, kind)
    raw_lines = src.split("\n")
    line_starts = [0]
    for m in re.finditer("\n", src):
        line_starts.append(m.end())
    ignores = parse_ignores(raw_lines)
    found, suppressed = [], Counter()
    for r in targets:
        text = with_strings if r.match_strings else cleaned
        if r.require and not r.require.search(text):
            continue
        seen_lines = set()
        for m in r.regex.finditer(text):
            if m.end() == m.start():
                continue
            pos = m.start()
            # マッチ先頭の空白・改行は飛ばす（^[ \t]* などのパターン用）
            while pos < m.end() and text[pos] in " \t\n":
                pos += 1
            line_idx = bisect.bisect_right(line_starts, pos) - 1
            line_no = line_idx + 1
            if line_no in seen_lines:
                continue
            seen_lines.add(line_no)
            ign = ignores.get(line_no, False)
            if ign is None or (ign and r.id in ign):
                suppressed[r.id] += 1
                continue
            col = pos - line_starts[line_idx]
            line_end = line_starts[line_idx + 1] - 1 if line_idx + 1 < len(line_starts) else len(src)
            length = max(1, min(m.end(), line_end) - pos)
            found.append((r, line_no, col, length, raw_lines[line_idx]))
    return found, suppressed


def make_snippet(raw_line, col, length):
    """先頭の空白を詰め、長すぎる行は検出位置の周辺だけを切り出す。"""
    line = raw_line.rstrip().replace("\t", " ")  # 1 文字ずつ置き換えるので列はずれない
    lead = len(line) - len(line.lstrip())
    line = line[lead:]
    col = max(0, col - lead)
    if len(line) > SNIPPET_MAX:
        start = max(0, min(col - 60, len(line) - SNIPPET_MAX))
        prefix = "…" if start > 0 else ""
        line = prefix + line[start:start + SNIPPET_MAX] + ("…" if start + SNIPPET_MAX < len(line) else "")
        col = col - start + len(prefix)
    length = max(1, min(length, len(line) - col))
    return line, col, length


def run_scan(root, rules, include_tests, excludes, verbose=True, variant=None):
    t0 = time.time()
    av_modules = av.find_modules(root, excludes)
    index = av.SourceSetIndex(root, av_modules)
    if variant:
        av.variant_plans(av_modules, variant)   # 見つからないバリアント名なら VariantError
    files = find_files(root, include_tests, excludes, index)
    warnings = []
    ctxs = sorted({ctx_of(loc, kind) for _, _, kind, locs in files for loc in locs},
                  key=lambda c: (c[0] or "", c[1]))
    variants, ctx_mask = plan_masks(av_modules, ctxs, warnings)
    nv = len(variants)
    all_mask = (1 << nv) - 1
    masks = []
    for _, _, kind, locs in files:
        m = 0
        for loc in locs:
            m |= ctx_mask[ctx_of(loc, kind)]
        masks.append(m)
    if variant:
        # 「ビルド外」かどうかはすべてのバリアントで決めてから、選んだバリアントに入るファイルだけにする
        sel = [v[0] for v in variants].index(variant)
        keep = [i for i, m in enumerate(masks) if m >> sel & 1]
        files = [files[i] for i in keep]
        masks = [1] * len(keep)
        variants, nv, all_mask = [variants[sel]], 1, 1
    outside_places = sorted({"%s/%s" % (module_name(av_modules, locs[0].module, root), locs[0].label)
                             for (_, _, _, locs), m in zip(files, masks) if not m})
    if outside_places:
        warnings.append("どのバリアントにも入らない場所のファイルは「%s」として分けました: %s"
                        % (OUTSIDE_LABEL, ", ".join(outside_places)))
    kind_counts = Counter(k for _, _, k, _ in files)
    if verbose:
        print("対象ファイル: %d 件 (%s)" % (len(files), ", ".join(
            "%s %d" % (k, kind_counts[k]) for k in KINDS if kind_counts[k])), file=sys.stderr)

    rule_index = {r.id: i for i, r in enumerate(rules)}
    file_rows, findings = [], []
    suppressed = Counter()
    modules = sorted({module_name(av_modules, locs[0].module, root) for _, _, _, locs in files})
    module_index = {m: i for i, m in enumerate(modules)}
    for n, ((path, rel, kind, locs), m) in enumerate(zip(files, masks), 1):
        found, sup = scan_file(path, kind, rules)
        suppressed.update(sup)
        if verbose and n % 500 == 0:
            print("  %d / %d ファイル..." % (n, len(files)), file=sys.stderr)
        if not found:
            continue
        fi = len(file_rows)
        file_rows.append({"p": rel, "m": module_index[module_name(av_modules, locs[0].module, root)],
                          "s": locs[0].label, "k": kind,
                          "v": mask_list(m, all_mask, nv), "vl": mask_label(m, all_mask, variants)})
        found.sort(key=lambda x: (x[1], x[2], rule_index[x[0].id]))
        for r, line_no, col, length, raw in found:
            snippet, scol, slen = make_snippet(raw, col, length)
            findings.append([rule_index[r.id], fi, line_no, scol, slen, snippet])

    # 件数（count）はビルドに入る場所の検出だけ。どのバリアントにも入らない場所の検出は outside に分ける
    outside_files = {i for i, f in enumerate(file_rows) if f["v"] == []}
    counts = Counter(f[0] for f in findings if f[1] not in outside_files)
    outside_counts = Counter(f[0] for f in findings if f[1] in outside_files)
    data = {
        "meta": {
            "tool": TOOL_NAME,
            "title": os.path.basename(os.path.abspath(root).rstrip(os.sep)) or root,
            "generated": datetime.datetime.now().strftime("%Y-%m-%d %H:%M"),
            "scannedFiles": len(files),
            "scannedByKind": {k: kind_counts[k] for k in KINDS if kind_counts[k]},
            "outsideFiles": sum(1 for m in masks if not m),
            "outsideFindings": sum(outside_counts.values()),
            "includeTests": include_tests,
            "excludes": excludes,
            "elapsed": round(time.time() - t0, 2),
            "suppressed": sum(suppressed.values()),
            "warnings": warnings,
            "variants": [v[0] for v in variants],
            "variant": variant,
        },
        "severities": [{"id": s, "label": SEVERITY_LABELS[s]} for s in SEVERITIES],
        "rules": [dict(r.to_json(), count=counts[i], outside=outside_counts[i], suppressed=suppressed[r.id])
                  for i, r in enumerate(rules)],
        "modules": modules,
        "files": file_rows,   # v: 入るバリアントの添字（null = すべて、[] = ビルド外）、vl: その説明
        "findings": findings,  # [ルール, ファイル, 行, 列, 長さ, コード]
        "baseline": None,
    }
    if verbose:
        print("検出: %d 件 / %d ファイル (%.1f 秒)" % (len(findings), len(file_rows), time.time() - t0),
              file=sys.stderr)
    return data


# ---------------------------------------------------------------------------
# 前回結果との比較
# ---------------------------------------------------------------------------
def load_baseline(path):
    with open(path, "r", encoding="utf-8") as f:
        prev = json.load(f)
    if prev.get("meta", {}).get("tool") != TOOL_NAME:
        raise ValueError("--compare には、このツールの --json で出力したファイルを指定してください: %s" % path)
    by_rule = {r["id"]: r["count"] for r in prev["rules"]}
    meta = prev.get("meta", {})
    return {"generated": meta.get("generated", ""), "total": sum(by_rule.values()),
            "byRule": by_rule, "path": os.path.basename(path),
            # 前回の版がビルドバリアントを考慮していたか（していなければ、ビルド外の検出も件数に含まれている）
            "variantAware": "variants" in meta, "variant": meta.get("variant")}


def compare_notes(data):
    """前回と数え方が違うときの注意。"""
    base = data.get("baseline")
    if not base:
        return []
    notes = []
    if not base.get("variantAware") and data["meta"]["outsideFindings"]:
        notes.append("前回の結果はビルド外の検出（%d 件）も件数に含めていたため、増減にその分が含まれます"
                     % data["meta"]["outsideFindings"])
    if base.get("variantAware") and base.get("variant") != data["meta"].get("variant"):
        notes.append("前回と解析したバリアントが異なります（前回: %s / 今回: %s）"
                     % (base.get("variant") or "すべて", data["meta"].get("variant") or "すべて"))
    return notes


# ---------------------------------------------------------------------------
# 出力
# ---------------------------------------------------------------------------
def readable_findings(data):
    rules, files, modules = data["rules"], data["files"], data["modules"]
    names = data["meta"]["variants"]
    for ri, fi, line, col, _length, code in data["findings"]:
        r, f = rules[ri], files[fi]
        yield OrderedDict([
            ("severity", r["severity"]), ("category", r["category"]), ("rule", r["id"]),
            ("title", r["title"]), ("module", modules[f["m"]]), ("sourceSet", f["s"]),
            ("kind", f["k"]), ("file", f["p"]), ("line", line), ("column", col + 1),
            ("code", code), ("replacement", r["replacement"]), ("variants", f["vl"]),
            ("in", None if f["v"] is None else [names[i] for i in f["v"]]),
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


CSV_COLUMNS = ["severity", "category", "rule", "title", "module", "sourceSet", "kind",
               "file", "line", "column", "code", "replacement", "variants"]


def write_csv(data, out_path):
    # Excel で文字化けしないよう BOM 付き UTF-8
    with open(out_path, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        header = None
        for row in readable_findings(data):
            row.pop("in")
            if header is None:
                header = list(row.keys())
                w.writerow(header)
            row["severity"] = SEVERITY_LABELS[row["severity"]]
            w.writerow(list(row.values()))
        if header is None:
            w.writerow(CSV_COLUMNS)


def write_json(data, out_path):
    out = OrderedDict([
        ("meta", data["meta"]),
        ("rules", [OrderedDict([(k, r[k]) for k in ("id", "severity", "category", "title", "count",
                                                    "outside", "suppressed", "message", "replacement")])
                   for r in data["rules"]]),
        ("findings", list(readable_findings(data))),
    ])
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)


def print_summary(data, out=None):
    out = out or sys.stderr
    rules = data["rules"]
    base = data.get("baseline")
    by_sev = Counter()
    for r in rules:
        by_sev[r["severity"]] += r["count"]

    def delta(cur, prev):
        d = cur - prev
        return " (%+d)" % d if d else " (±0)"

    print("", file=out)
    for w in data["meta"].get("warnings", []):
        print("注意: " + w, file=out)
    if data["meta"].get("variant"):
        print("バリアント: %s（このバリアントに入るファイルだけを検査）" % data["meta"]["variant"], file=out)
    print("重要度別: " + " / ".join(
        "%s %d" % (SEVERITY_LABELS[s], by_sev[s]) for s in SEVERITIES), file=out)
    if data["meta"].get("outsideFindings"):
        print("%s: %d 件（どのバリアントにも入らない場所の検出。上の件数には含めていません）"
              % (OUTSIDE_LABEL, data["meta"]["outsideFindings"]), file=out)
    for n in compare_notes(data):
        print("注意: " + n, file=out)
    if base:
        total = sum(by_sev.values())
        prev_total = sum(c for rid, c in base["byRule"].items() if any(r["id"] == rid for r in rules))
        print("前回 (%s) との差: 合計 %d%s" % (base["generated"], total, delta(total, prev_total)),
              file=out)
    top = sorted((r for r in rules if r["count"]), key=lambda r: (SEVERITIES.index(r["severity"]), -r["count"]))
    if top:
        print("ルール別（重要度順）:", file=out)
        for r in top[:15]:
            extra = delta(r["count"], base["byRule"].get(r["id"], 0)) if base else ""
            print("  [%s] %-34s %5d%s" % (SEVERITY_LABELS[r["severity"]], r["id"], r["count"], extra),
                  file=out)
        if len(top) > 15:
            print("  ...ほか %d ルール（HTML / CSV を参照）" % (len(top) - 15), file=out)
    if base:
        current = {r["id"]: r["count"] for r in rules}
        fixed = [rid for rid, c in base["byRule"].items() if c and current.get(rid) == 0]
        if fixed:
            print("解消したルール: " + ", ".join(fixed), file=out)
        skipped = [rid for rid, c in base["byRule"].items() if c and rid not in current]
        if skipped:
            print("今回は対象外のルール（無効化・重要度の指定など）: " + ", ".join(skipped), file=out)


def list_rules(rules):
    for r in rules:
        print("%-34s %-4s %-18s %s" % (r.id, SEVERITY_LABELS[r.severity], ",".join(r.targets), r.title))


def main(argv=None):
    ap = argparse.ArgumentParser(
        description="Android プロジェクトの非推奨 API・古い書き方を検出し、HTML / CSV / JSON で出力します。")
    ap.add_argument("project", nargs="?", help="Android プロジェクトのルートディレクトリ")
    ap.add_argument("-o", "--output", default="deprecation-report.html",
                    help="出力 HTML（既定: deprecation-report.html）")
    ap.add_argument("--csv", help="検出結果を CSV でも出力する場合のパス")
    ap.add_argument("--json", help="検出結果を JSON でも出力する場合のパス（--compare の入力に使えます）")
    ap.add_argument("--compare", metavar="JSON", help="前回の --json の出力と比べて、ルールごとの増減を表示する")
    ap.add_argument("--rules", action="append", default=[], metavar="JSON",
                    help="追加のルールファイル。同じ id は上書き。複数指定可")
    ap.add_argument("--disable", action="append", default=[], metavar="ID",
                    help="無効にするルール ID（カンマ区切り可）。複数指定可")
    ap.add_argument("--min-severity", choices=SEVERITIES, default="info",
                    help="この重要度以上のルールだけを使う（high / medium / low / info。既定: info = すべて）")
    ap.add_argument("--exclude-tests", action="store_true",
                    help="src/test, src/androidTest などテスト用のソースセットを除外する")
    ap.add_argument("--exclude", action="append", default=[], metavar="GLOB",
                    help="除外するパス（ルートからの相対, glob）。複数指定可。例: '*/legacy/*'")
    ap.add_argument("--variant", metavar="NAME",
                    help="このビルドバリアント（例: freeDebug）に入るファイルだけを検査する。"
                         "既定はすべてのソースセットを検査し、どのバリアントに入るかを付ける")
    ap.add_argument("--list-variants", action="store_true", help="ビルドバリアントの一覧を表示して終了する")
    ap.add_argument("--fail-on", choices=SEVERITIES, metavar="SEVERITY",
                    help="この重要度以上の検出があれば終了コード 1 を返す（CI 用。ビルド外の検出は数えない）")
    ap.add_argument("--title", help="HTML に表示するタイトル（既定: ルートディレクトリ名）")
    ap.add_argument("--list-rules", action="store_true", help="有効なルールの一覧を表示して終了する")
    ap.add_argument("-q", "--quiet", action="store_true", help="進捗とサマリーの表示を抑制する")
    args = ap.parse_args(argv)

    disabled = {s.strip() for v in args.disable for s in v.split(",") if s.strip()}
    try:
        rules = load_rules([RULES_PATH] + args.rules, disabled, args.min_severity)
    except (OSError, ValueError) as e:
        ap.error(str(e))
    if args.list_rules:
        list_rules(rules)
        return 0
    if not args.project:
        ap.error("プロジェクトのルートディレクトリを指定してください")
    if not os.path.isdir(args.project):
        ap.error("ディレクトリが見つかりません: %s" % args.project)
    if args.list_variants:
        lines = av.describe_variants(av.find_modules(args.project, args.exclude))
        print("\n".join(lines) if lines else "ビルドバリアントが見つかりません（Gradle の android { } を読み取れません）")
        return 0

    baseline = None
    if args.compare:
        try:
            baseline = load_baseline(args.compare)
        except (OSError, ValueError, KeyError) as e:
            ap.error("--compare を読み込めません: %s" % e)

    try:
        data = run_scan(args.project, rules, not args.exclude_tests, args.exclude, verbose=not args.quiet,
                        variant=args.variant)
    except av.VariantError as e:
        print("エラー: %s" % e, file=sys.stderr)
        return 2
    data["baseline"] = baseline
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

    if args.fail_on:
        limit = SEVERITIES.index(args.fail_on)
        hits = sum(r["count"] for r in data["rules"] if SEVERITIES.index(r["severity"]) <= limit)
        if hits:
            if not args.quiet:
                print("重要度「%s」以上の検出が %d 件あります" % (SEVERITY_LABELS[args.fail_on], hits),
                      file=sys.stderr)
            return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
