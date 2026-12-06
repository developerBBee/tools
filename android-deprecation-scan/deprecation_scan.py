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

TOOL_DIR = os.path.dirname(os.path.abspath(__file__))
TEMPLATE_PATH = os.path.join(TOOL_DIR, "template.html")
RULES_PATH = os.path.join(TOOL_DIR, "rules.json")
DATA_MARKER = "/*__SCAN_DATA__*/null"

SEVERITIES = ["high", "medium", "low", "info"]
SEVERITY_LABELS = {"high": "高", "medium": "中", "low": "低", "info": "情報"}
KINDS = ["kotlin", "java", "gradle", "toml", "properties", "manifest", "xml"]
KIND_ALIASES = {"code": ["kotlin", "java"], "all": KINDS}

# どこにあってもスキップするディレクトリ
ALWAYS_SKIP_DIRS = {".git", ".gradle", ".idea", ".kotlin", ".cxx", ".externalNativeBuild",
                    "node_modules", ".svn", ".hg", "__pycache__"}
# src/ 配下以外にあるときだけスキップするディレクトリ（パッケージ名として使われ得るため）
OUTSIDE_SRC_SKIP_DIRS = {"build", "out", "generated", "intermediates"}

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


def source_set_of(rel):
    parts = rel.split("/")
    if "src" in parts:
        i = parts.index("src")
        if i + 1 < len(parts) - 1:
            return parts[i + 1]
    return ""


def is_test_source_set(ss):
    return "test" in ss.lower()


def find_files(root, include_tests, excludes):
    module_dirs = set()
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
            rel_child = (os.path.join(rel_dir, d) if parts else d).replace(os.sep, "/")
            if any(fnmatch.fnmatch(rel_child, pat) for pat in excludes):
                continue
            keep.append(d)
        dirnames[:] = sorted(keep)
        if any(f in ("build.gradle", "build.gradle.kts") for f in filenames):
            module_dirs.add("/".join(parts))
        for f in sorted(filenames):
            rel = "/".join(parts + [f])
            kind = file_kind(rel)
            if not kind:
                continue
            if any(fnmatch.fnmatch(rel, pat) for pat in excludes):
                continue
            ss = source_set_of(rel)
            if not include_tests and is_test_source_set(ss):
                continue
            files.append((os.path.join(dirpath, f), rel, kind, ss))
    return files, module_dirs


def module_of(rel, module_dirs):
    parts = rel.split("/")
    for k in range(len(parts) - 1, -1, -1):
        cand = "/".join(parts[:k])
        if cand in module_dirs:
            return ":" + cand.replace("/", ":") if cand else ":"
    return "(no-gradle)"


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


def run_scan(root, rules, include_tests, excludes, verbose=True):
    t0 = time.time()
    files, module_dirs = find_files(root, include_tests, excludes)
    kind_counts = Counter(k for _, _, k, _ in files)
    if verbose:
        print("対象ファイル: %d 件 (%s)" % (len(files), ", ".join(
            "%s %d" % (k, kind_counts[k]) for k in KINDS if kind_counts[k])), file=sys.stderr)

    rule_index = {r.id: i for i, r in enumerate(rules)}
    file_rows, findings = [], []
    suppressed = Counter()
    modules = sorted({module_of(rel, module_dirs) for _, rel, _, _ in files})
    module_index = {m: i for i, m in enumerate(modules)}
    for n, (path, rel, kind, ss) in enumerate(files, 1):
        found, sup = scan_file(path, kind, rules)
        suppressed.update(sup)
        if verbose and n % 500 == 0:
            print("  %d / %d ファイル..." % (n, len(files)), file=sys.stderr)
        if not found:
            continue
        fi = len(file_rows)
        file_rows.append({"p": rel, "m": module_index[module_of(rel, module_dirs)], "s": ss, "k": kind})
        found.sort(key=lambda x: (x[1], x[2], rule_index[x[0].id]))
        for r, line_no, col, length, raw in found:
            snippet, scol, slen = make_snippet(raw, col, length)
            findings.append([rule_index[r.id], fi, line_no, scol, slen, snippet])

    counts = Counter(f[0] for f in findings)
    data = {
        "meta": {
            "tool": "android-deprecation-scan",
            "title": os.path.basename(os.path.abspath(root).rstrip(os.sep)) or root,
            "generated": datetime.datetime.now().strftime("%Y-%m-%d %H:%M"),
            "scannedFiles": len(files),
            "scannedByKind": {k: kind_counts[k] for k in KINDS if kind_counts[k]},
            "includeTests": include_tests,
            "excludes": excludes,
            "elapsed": round(time.time() - t0, 2),
            "suppressed": sum(suppressed.values()),
        },
        "severities": [{"id": s, "label": SEVERITY_LABELS[s]} for s in SEVERITIES],
        "rules": [dict(r.to_json(), count=counts[i], suppressed=suppressed[r.id])
                  for i, r in enumerate(rules)],
        "modules": modules,
        "files": file_rows,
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
    if prev.get("meta", {}).get("tool") != "android-deprecation-scan":
        raise ValueError("--compare には、このツールの --json で出力したファイルを指定してください: %s" % path)
    by_rule = {r["id"]: r["count"] for r in prev["rules"]}
    return {"generated": prev["meta"].get("generated", ""), "total": sum(by_rule.values()),
            "byRule": by_rule, "path": os.path.basename(path)}


# ---------------------------------------------------------------------------
# 出力
# ---------------------------------------------------------------------------
def readable_findings(data):
    rules, files, modules = data["rules"], data["files"], data["modules"]
    for ri, fi, line, col, _length, code in data["findings"]:
        r, f = rules[ri], files[fi]
        yield OrderedDict([
            ("severity", r["severity"]), ("category", r["category"]), ("rule", r["id"]),
            ("title", r["title"]), ("module", modules[f["m"]]), ("sourceSet", f["s"]),
            ("kind", f["k"]), ("file", f["p"]), ("line", line), ("column", col + 1),
            ("code", code), ("replacement", r["replacement"]),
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


def write_csv(data, out_path):
    # Excel で文字化けしないよう BOM 付き UTF-8
    with open(out_path, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        header = None
        for row in readable_findings(data):
            if header is None:
                header = list(row.keys())
                w.writerow(header)
            row["severity"] = SEVERITY_LABELS[row["severity"]]
            w.writerow(list(row.values()))
        if header is None:
            w.writerow(["severity", "category", "rule", "title", "module", "sourceSet", "kind",
                        "file", "line", "column", "code", "replacement"])


def write_json(data, out_path):
    out = OrderedDict([
        ("meta", data["meta"]),
        ("rules", [OrderedDict([(k, r[k]) for k in ("id", "severity", "category", "title", "count",
                                                    "suppressed", "message", "replacement")])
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
    print("重要度別: " + " / ".join(
        "%s %d" % (SEVERITY_LABELS[s], by_sev[s]) for s in SEVERITIES), file=out)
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
    ap.add_argument("--fail-on", choices=SEVERITIES, metavar="SEVERITY",
                    help="この重要度以上の検出があれば終了コード 1 を返す（CI 用）")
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

    baseline = None
    if args.compare:
        try:
            baseline = load_baseline(args.compare)
        except (OSError, ValueError, KeyError) as e:
            ap.error("--compare を読み込めません: %s" % e)

    data = run_scan(args.project, rules, not args.exclude_tests, args.exclude, verbose=not args.quiet)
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
