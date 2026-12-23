#!/usr/bin/env python3
"""
android-report: android-run-all の結果から、印刷・PDF 向けのレポート（単一 HTML）を作る。

- Python 3.8+ 標準ライブラリのみで動作（追加インストール不要・ネットワーク通信なし）
- 素材は run-all の出力ディレクトリ（output/<プロジェクト名>/<実行日時>/）の summary.json と各ツールの JSON
- 章は「全体の要約」「改善項目の一覧」「ホットスポットの上位」の 3 つ
- 改善項目の優先度（高・中・低）は、このツールに決まった規則で付ける（AI は使わない）。
  JSON の設定ファイル（--rules）で項目ごとに変えられる。ホットスポットの上位のファイルを含む項目は 1 段上げる
- 同じプロジェクトの直前の実行結果があれば、主な指標と項目の件数の増減を載せる（--no-compare で無効）
- A4 縦に印刷できるように整える。ブラウザの「PDF に保存」で PDF にする想定
- run-all の出力は読むだけで、書くのはレポート（-o・--json・--csv）だけ

使い方:
    python3 report.py <run-all の実行日時のディレクトリ> [-o report.html] [--json report.json] [--csv items.csv]
                      [--rules rules.json] [--compare 前回のディレクトリ | --no-compare]
                      [--hotspots N] [--top-files N] [--title TITLE] [-q]
    python3 report.py --print-rules     # 既定の規則を JSON で表示する（--rules の雛形）
"""
import argparse
import csv
import datetime
import html
import json
import os
import re
import sys
from collections import OrderedDict, defaultdict

TOOL_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(TOOL_DIR, os.pardir, "android-common"))
try:
    import android_variants as av
except ImportError:  # pragma: no cover
    print("エラー: android-common/android_variants.py が見つかりません。リポジトリごと配置してください。",
          file=sys.stderr)
    sys.exit(2)

TOOL_NAME = "android-report"
RUN_DIR_RE = re.compile(r"^\d{8}-\d{6}(-\d+)?$")
OUTSIDE_LABEL = "ビルド外"

PRIORITIES = ["high", "medium", "low"]
PRIORITY_LABELS = {"high": "高", "medium": "中", "low": "低"}
PRIORITY_MARKS = {"high": "■", "medium": "▲", "low": "○"}
PRIORITY_VALUES = PRIORITIES + ["off"]

# 各ツールの JSON（run-all の出力ディレクトリからの相対パス）と、表示名
SOURCES = OrderedDict([
    ("code-metrics", ("code-metrics/code-metrics.json", "コードの規模と複雑さ")),
    ("deprecation-scan", ("deprecation-scan/deprecation.json", "非推奨 API・古い書き方")),
    ("var-to-val", ("var-to-val/var-to-val.json", "val にできる var")),
    ("visibility", ("visibility/visibility.json", "可視性を狭められる宣言")),
    ("data-class", ("data-class/data-class.json", "data class にできるクラス")),
    ("hardcoded", ("hardcoded/hardcoded.json", "ハードコードされた文字列・数値")),
    ("nonnull", ("nonnull/nonnull.json", "NonNull にできる Nullable")),
    ("gson-models", ("gson-models/gson-models.json", "Gson の対象クラス")),
    ("unused-resources", ("unused-resources/unused-resources.json", "未使用リソース")),
    ("depgraph", ("depgraph/depgraph.json", "クラスの依存関係")),
    ("stale-tests", ("stale-tests/stale-tests.json", "メンテされていないテスト")),
    ("hotspots", ("hotspots/hotspots.json", "ホットスポット（git の履歴）")),
])

# 改善項目の定義: id -> (ツール, 項目名, 既定の優先度, 単位, 対応の目安)
# 非推奨 API（deprecation.<ルール ID>）は、ルールごとに項目を作り、ルールの重要度で既定の優先度を決める
ITEM_DEFS = OrderedDict([
    ("stale-tests.broken", ("stale-tests", "壊れている可能性が高いテスト", "high", "ファイル",
                            "コンパイル・実行できるように直すか、不要なら削除する")),
    ("stale-tests.suspect", ("stale-tests", "要確認のテスト", "medium", "ファイル",
                             "指摘の内容を確かめ、必要なら直す")),
    ("stale-tests.disabled", ("stale-tests", "無効化されたテスト", "low", "ファイル",
                              "無効化の理由を確かめ、直して有効にするか削除する")),
    ("depgraph.cycles", ("depgraph", "クラスの循環依存", "high", "個",
                         "依存の向きを整理し（インターフェースを挟むなど）、循環をなくす")),
    ("code-metrics.complexity", ("code-metrics", "複雑度が閾値を超える関数", "medium", "関数",
                                 "関数を分割し、条件分岐を減らす")),
    ("code-metrics.functionLines", ("code-metrics", "行数が閾値を超える関数", "medium", "関数",
                                    "関数を役割ごとに分割する")),
    ("code-metrics.classLines", ("code-metrics", "行数が閾値を超えるクラス", "medium", "クラス",
                                 "クラスを責務ごとに分割する")),
    ("code-metrics.nesting", ("code-metrics", "ネストが閾値より深い関数", "low", "関数",
                              "早期 return などでネストを浅くする")),
    ("code-metrics.params", ("code-metrics", "引数の数が閾値を超える関数", "low", "関数",
                             "引数をデータクラスなどにまとめる")),
    ("code-metrics.java", ("code-metrics", "Java のファイル", "low", "ファイル",
                           "Kotlin への変換を検討する")),
    ("unused-resources.unused", ("unused-resources", "未使用リソース", "medium", "件",
                                 "使われていないことを確かめて削除する")),
    ("unused-resources.indirect", ("unused-resources", "使われない定義からのみ参照されるリソース", "low", "件",
                                   "参照元の使われない定義と合わせて削除を検討する")),
    ("unused-resources.unknown", ("unused-resources", "ビルド外からのみ参照されるリソース", "low", "件",
                                  "ビルド外の参照元と合わせて整理する")),
    ("unused-resources.test", ("unused-resources", "テストからのみ参照されるリソース", "low", "件",
                               "テスト用のソースセットへ移すか、不要なら削除する")),
    ("visibility.unused", ("visibility", "参照が見つからない宣言", "medium", "件",
                           "使われていないことを確かめて削除する")),
    ("visibility.private", ("visibility", "private にできる宣言", "low", "件", "private に変える")),
    ("visibility.test", ("visibility", "外からはテストだけが参照する宣言", "low", "件",
                         "テストからの参照を見直し、可視性を狭める")),
    ("visibility.internal", ("visibility", "internal にできる宣言", "low", "件", "internal に変える")),
    ("visibility.review", ("visibility", "可視性を狭められるか要確認の宣言", "low", "件",
                           "リフレクション・DI・XML からの参照を確かめてから判断する")),
    ("hardcoded.ui", ("hardcoded", "画面に出る文字列の直書き", "medium", "件",
                      "文字列リソース（strings.xml）に移す")),
    ("hardcoded.magic", ("hardcoded", "マジックナンバー", "low", "件", "意味の分かる名前の定数にする")),
    ("nonnull.nonnull", ("nonnull", "NonNull にできる Nullable な型", "low", "件",
                         "型の ? を外し、不要になった null の確認を消す")),
    ("gson-models.null", ("gson-models", "NonNull なのに null が入りうる Gson のクラス", "medium", "クラス",
                          "型を Nullable にするか、すべての引数に既定値を付ける")),
    ("gson-models.shape", ("gson-models", "Gson で作れない・注意が要る型", "medium", "クラス",
                           "アダプターの登録・@Transient などで直す")),
    ("gson-models.noname", ("gson-models", "難読化で JSON の名前が変わる Gson のクラス", "medium", "クラス",
                            "フィールドに @SerializedName を付ける")),
    ("gson-models.default", ("gson-models", "既定値が使われない Gson のクラス", "low", "クラス",
                             "すべての引数に既定値を付ける")),
    ("var-to-val.val", ("var-to-val", "val にできる var", "low", "件", "var を val に変える")),
    ("var-to-val.public", ("var-to-val", "公開されていて代入のない var", "low", "件",
                           "外からの代入が不要なら val に変える")),
    ("var-to-val.review", ("var-to-val", "val にできるか要確認の var", "low", "件",
                           "アノテーション・フレームワークの要件を確かめてから判断する")),
    ("data-class.ready", ("data-class", "data class にできるクラス", "low", "クラス",
                          "class に data を付ける（インスタンスで比べている箇所がないか確かめる）")),
    ("data-class.move", ("data-class", "プロパティをコンストラクタに移せば data class にできるクラス", "low", "クラス",
                         "プロパティをプライマリコンストラクタに移してから data を付ける")),
    ("data-class.review", ("data-class", "data class にできるか要確認のクラス", "low", "クラス",
                           "関数・継承・private constructor などを確かめてから判断する")),
])
DEPRECATION_DEFAULTS = {"high": "high", "medium": "medium", "low": "low", "info": "low"}
DEPRECATION_SEVERITY_LABELS = {"high": "高", "medium": "中", "low": "低", "info": "情報"}
DEFAULT_HOTSPOT_TOP = 10
CM_LIMIT_LABELS = {"複雑度": "complexity", "関数の行数": "functionLines", "ネストの深さ": "nesting",
                   "引数の数": "params"}


class UsageError(Exception):
    """引数・設定の誤り（終了コード 2）。"""


# ---------------------------------------------------------------- 読み込み

def load_json(path):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def load_run(run_dir):
    """run-all の実行日時のディレクトリを読む。{"summary", "data": {key: json}, "status": {key: str}}"""
    summary = load_json(os.path.join(run_dir, "summary.json"))
    if not isinstance(summary, dict) or "tools" not in summary:
        raise UsageError("%s に run-all の summary.json がありません" % run_dir)
    status = {t["key"]: t for t in summary["tools"]}
    data = {}
    for key, (rel, _label) in SOURCES.items():
        t = status.get(key)
        if t is None or t.get("status") != "ok":
            continue
        d = load_json(os.path.join(run_dir, rel))
        if isinstance(d, dict):
            data[key] = d
    return {"dir": run_dir, "summary": summary, "data": data, "status": status}


def find_previous_run(run_dir):
    """同じプロジェクトのディレクトリから、run_dir の直前の実行（summary.json があるもの）を探す。"""
    run_dir = os.path.abspath(run_dir)
    parent, current = os.path.split(run_dir)
    try:
        names = os.listdir(parent)
    except OSError:
        return None
    for name in sorted((n for n in names if RUN_DIR_RE.match(n)), key=run_sort_key, reverse=True):
        if run_sort_key(name) >= run_sort_key(current):
            continue
        if os.path.isfile(os.path.join(parent, name, "summary.json")):
            return os.path.join(parent, name)
    return None


def run_sort_key(name):
    m = re.match(r"^(\d{8}-\d{6})(?:-(\d+))?$", name)
    if not m:
        return (name, 0)
    return (m.group(1), int(m.group(2) or 1))


# ---------------------------------------------------------------- 規則

def default_rules():
    pri = OrderedDict((k, v[2]) for k, v in ITEM_DEFS.items())
    for sev in ("high", "medium", "low", "info"):
        pri["deprecation." + sev] = DEPRECATION_DEFAULTS[sev]
    return OrderedDict([("priorities", pri), ("hotspotBoost", True), ("hotspotTop", DEFAULT_HOTSPOT_TOP)])


def load_rules(path):
    rules = default_rules()
    if not path:
        return rules
    raw = load_json(path)
    if raw is None:
        raise UsageError("規則のファイルを JSON として読めません: %s" % path)
    if not isinstance(raw, dict):
        raise UsageError("規則のファイルの中身はオブジェクトにしてください: %s" % path)
    for k in raw:
        if k not in rules:
            raise UsageError("規則のファイルに不明なキーがあります: %s（使えるキー: %s）"
                             % (k, ", ".join(rules)))
    pri = raw.get("priorities", {})
    if not isinstance(pri, dict):
        raise UsageError("規則のファイルの priorities はオブジェクトにしてください")
    for item_id, value in pri.items():
        if item_id not in rules["priorities"] and not item_id.startswith("deprecation."):
            raise UsageError("規則のファイルに不明な項目があります: %s（--print-rules で一覧を表示できます）"
                             % item_id)
        if value not in PRIORITY_VALUES:
            raise UsageError("規則のファイルの %s の値が不正です: %r（%s のどれか）"
                             % (item_id, value, " / ".join(PRIORITY_VALUES)))
        rules["priorities"][item_id] = value
    if "hotspotBoost" in raw:
        if not isinstance(raw["hotspotBoost"], bool):
            raise UsageError("規則のファイルの hotspotBoost は true か false にしてください")
        rules["hotspotBoost"] = raw["hotspotBoost"]
    if "hotspotTop" in raw:
        v = raw["hotspotTop"]
        if not isinstance(v, int) or isinstance(v, bool) or v < 0:
            raise UsageError("規則のファイルの hotspotTop は 0 以上の整数にしてください")
        rules["hotspotTop"] = v
    return rules


def priority_for(item, rules):
    pri = rules["priorities"]
    if item["id"] in pri:
        return pri[item["id"]]
    if item.get("severity"):
        return pri.get("deprecation." + item["severity"], DEPRECATION_DEFAULTS.get(item["severity"], "low"))
    return "low"


# ---------------------------------------------------------------- 集計

def is_outside(label):
    return label == OUTSIDE_LABEL


def new_item(item_id, label=None, tool=None, unit=None, hint=None, severity=None):
    d = ITEM_DEFS.get(item_id)
    return {"id": item_id, "tool": tool or d[0], "label": label or d[1], "unit": unit or d[3],
            "hint": hint if hint is not None else d[4], "severity": severity, "count": 0,
            "files": OrderedDict(), "examples": []}


def add_file(item, path, n=1):
    item["files"][path] = item["files"].get(path, 0) + n


def items_stale_tests(d):
    items = OrderedDict((s, new_item("stale-tests." + s)) for s in ("broken", "suspect", "disabled"))
    for f in d.get("files", []):
        it = items.get(f.get("status"))
        if it is None:
            continue
        it["count"] += 1
        add_file(it, f["path"], max(1, len(f.get("findings") or [])))
    return list(items.values())


def items_depgraph(d):
    it = new_item("depgraph.cycles")
    nodes = {n["id"]: n for n in d.get("nodes", [])}
    for c in d.get("cycles", []):
        it["count"] += 1
        names = []
        for nid in c.get("nodes", []):
            n = nodes.get(nid)
            names.append(n["name"] if n else nid)
            for loc in (n or {}).get("locations", []):
                add_file(it, loc.rsplit(":", 1)[0])
        it["examples"].append(" → ".join(names + names[:1]))
    return [it]


def code_metrics_scope(f):
    """合計に数えるファイルか（テスト・ビルド外を除く。code-metrics の totals と同じ）。"""
    return not is_outside(f.get("variants", "")) and not av.is_test_source_set(f.get("sourceSet", ""))


def items_code_metrics(d):
    keys = ("complexity", "functionLines", "classLines", "nesting", "params", "java")
    items = OrderedDict((k, new_item("code-metrics." + k)) for k in keys)
    for fn in d.get("functions", []):
        if not code_metrics_scope(fn):
            continue
        for label in (fn.get("over") or "").split():
            key = CM_LIMIT_LABELS.get(label)
            if key:
                items[key]["count"] += 1
                add_file(items[key], fn["file"])
    limit = (d.get("limits") or {}).get("classLines")
    for c in d.get("classes", []):
        if limit is not None and code_metrics_scope(c) and c.get("lines", 0) > limit:
            items["classLines"]["count"] += 1
            add_file(items["classLines"], c["file"])
    for f in d.get("files", []):
        if f.get("language") == "java" and code_metrics_scope(f):
            items["java"]["count"] += 1
            add_file(items["java"], f["file"], f.get("code", 0))
    items["java"]["fileUnit"] = "行"
    return list(items.values())


def items_deprecation(d):
    rules = OrderedDict((r["id"], r) for r in d.get("rules", []))
    items = OrderedDict()
    for f in d.get("findings", []):
        if is_outside(f.get("variants", "")):
            continue
        rid = f.get("rule")
        it = items.get(rid)
        if it is None:
            r = rules.get(rid, {})
            sev = r.get("severity") or f.get("severity") or "low"
            it = items[rid] = new_item("deprecation." + rid, label=r.get("title") or f.get("title") or rid,
                                       tool="deprecation-scan", unit="件",
                                       hint=r.get("replacement") or f.get("replacement") or "", severity=sev)
            it["category"] = r.get("category") or f.get("category") or ""
        it["count"] += 1
        add_file(it, f["file"])
    return list(items.values())


def items_unused_resources(d):
    items = OrderedDict((s, new_item("unused-resources." + s)) for s in ("unused", "indirect", "unknown", "test"))
    for r in d.get("resources", []):
        it = items.get(r.get("status"))
        if it is None:
            continue
        it["count"] += 1
        locs = r.get("locations") or []
        add_file(it, locs[0]["file"] if locs else "%s/%s" % (r.get("type"), r.get("name")))
    return list(items.values())


def items_findings(d, tool, statuses):
    items = OrderedDict((s, new_item("%s.%s" % (tool, s))) for s in statuses)
    for f in d.get("findings", []):
        it = items.get(f.get("status"))
        if it is None or is_outside(f.get("variants", "")):
            continue
        it["count"] += 1
        add_file(it, f["file"])
    return list(items.values())


def items_gson(d):
    """注意の種類ごとの、クラスの数。要確認・アノテーションのみのクラスと、JSON の値が null のときだけの注意は載せない。"""
    items = OrderedDict((k, new_item("gson-models." + k)) for k in ("null", "shape", "noname", "default"))
    for f in d.get("findings", []):
        if f.get("status") != "confirmed" or is_outside(f.get("variants", "")):
            continue
        for flag in f.get("flags", []):
            if flag in items:
                items[flag]["count"] += 1
                add_file(items[flag], f["file"])
    return list(items.values())


def collect_items(run):
    data = run["data"]
    items = []
    if "stale-tests" in data:
        items += items_stale_tests(data["stale-tests"])
    if "depgraph" in data:
        items += items_depgraph(data["depgraph"])
    if "deprecation-scan" in data:
        items += items_deprecation(data["deprecation-scan"])
    if "code-metrics" in data:
        items += items_code_metrics(data["code-metrics"])
    if "unused-resources" in data:
        items += items_unused_resources(data["unused-resources"])
    if "visibility" in data:
        items += items_findings(data["visibility"], "visibility", ("unused", "private", "test", "internal", "review"))
    if "var-to-val" in data:
        items += items_findings(data["var-to-val"], "var-to-val", ("val", "public", "review"))
    if "data-class" in data:
        items += items_findings(data["data-class"], "data-class", ("ready", "move", "review"))
    if "hardcoded" in data:     # 要確認・その他の文字列・参考の数値は、改善項目に入れない
        items += items_findings(data["hardcoded"], "hardcoded", ("ui", "magic"))
    if "nonnull" in data:       # 要確認は、改善項目に入れない
        items += items_findings(data["nonnull"], "nonnull", ("nonnull",))
    if "gson-models" in data:
        items += items_gson(data["gson-models"])
    return items


def hotspot_files(run, top):
    d = run["data"].get("hotspots")
    if not d:
        return []
    files = [f for f in d.get("files", []) if not is_outside(f.get("variants", ""))]
    files.sort(key=lambda f: f.get("rank", 0))
    return files[:top]


def rank_items(items, rules, hot_paths):
    """優先度を付けて並べる。件数 0 の項目と off の項目は除く。"""
    out = []
    for it in items:
        if it["count"] <= 0:
            continue
        base = priority_for(it, rules)
        if base == "off":
            continue
        it["basePriority"] = base
        hot = sorted(p for p in it["files"] if p in hot_paths)
        it["hotspotFiles"] = hot
        boosted = bool(rules["hotspotBoost"] and hot and base != "high")
        it["boosted"] = boosted
        it["priority"] = PRIORITIES[PRIORITIES.index(base) - 1] if boosted else base
        out.append(it)
    out.sort(key=lambda it: (PRIORITIES.index(it["priority"]), -it["count"], it["id"]))
    return out


def top_files(item, n):
    return sorted(item["files"].items(), key=lambda kv: (-kv[1], kv[0]))[:n]


# ---------------------------------------------------------------- 指標

def metric(key, label, value, unit="", better="down", fmt="int", group=""):
    return OrderedDict([("key", key), ("label", label), ("value", value), ("unit", unit),
                        ("better", better), ("format", fmt), ("group", group)])


def collect_metrics(run):
    data = run["data"]
    m = []
    cm = data.get("code-metrics")
    if cm:
        t = cm.get("totals", {})
        code = t.get("codeLines", 0)
        m.append(metric("files", "ファイル数", t.get("files"), "", "none", group="規模"))
        m.append(metric("codeLines", "コード行数", code, "行", "none", group="規模"))
        m.append(metric("javaRatio", "Java の割合（コード行）",
                        round(100.0 * t.get("javaCodeLines", 0) / code, 1) if code else 0.0, "%", "down", "float",
                        group="規模"))
        m.append(metric("avgComplexity", "関数の平均複雑度", t.get("avgComplexity"), "", "down", "float",
                        group="複雑さ"))
        over = sum(1 for fn in cm.get("functions", []) if code_metrics_scope(fn) and (fn.get("over") or "").strip())
        m.append(metric("overFunctions", "閾値を超える関数", over, "関数", group="複雑さ"))
    dep = data.get("deprecation-scan")
    if dep:
        by = defaultdict(int)
        for f in dep.get("findings", []):
            if not is_outside(f.get("variants", "")):
                by[f.get("severity")] += 1
        m.append(metric("deprecationHigh", "非推奨 API（重要度 高）", by["high"], "件", group="非推奨 API"))
        m.append(metric("deprecationAll", "非推奨 API（すべて）", sum(by.values()), "件", group="非推奨 API"))
    st = data.get("stale-tests")
    if st:
        by = defaultdict(int)
        for f in st.get("files", []):
            by[f.get("status")] += 1
        m.append(metric("testFiles", "テストのファイル", len(st.get("files", [])), "ファイル", "none", group="テスト"))
        m.append(metric("brokenTests", "壊れている可能性が高いテスト", by["broken"], "ファイル", group="テスト"))
        m.append(metric("suspectTests", "要確認のテスト", by["suspect"], "ファイル", group="テスト"))
    dg = data.get("depgraph")
    if dg:
        m.append(metric("cycles", "クラスの循環依存", len(dg.get("cycles", [])), "個", group="設計"))
    ur = data.get("unused-resources")
    if ur:
        m.append(metric("unusedResources", "未使用リソース",
                        sum(1 for r in ur.get("resources", []) if r.get("status") == "unused"), "件", group="リソース"))
    vv = data.get("var-to-val")
    if vv:
        m.append(metric("varToVal", "val にできる var", (vv.get("meta", {}).get("counts") or {}).get("val", 0), "件",
                        group="書き方"))
    vis = data.get("visibility")
    if vis:
        c = vis.get("meta", {}).get("counts") or {}
        m.append(metric("visibility", "可視性を狭められる宣言",
                        sum(c.get(k, 0) for k in ("private", "test", "internal")), "件", group="書き方"))
        m.append(metric("unusedDeclarations", "参照が見つからない宣言", c.get("unused", 0), "件", group="書き方"))
    dcl = data.get("data-class")
    if dcl:
        m.append(metric("dataClass", "data class にできるクラス", (dcl.get("meta", {}).get("counts") or {}).get("ready", 0),
                        "クラス", group="書き方"))
    hc = data.get("hardcoded")
    if hc:
        c = hc.get("meta", {}).get("counts") or {}
        m.append(metric("hardcodedText", "画面に出る文字列の直書き", c.get("ui", 0), "件", group="書き方"))
        m.append(metric("magicNumbers", "マジックナンバー", c.get("magic", 0), "件", group="書き方"))
    nu = data.get("nonnull")
    if nu:
        m.append(metric("nonnull", "NonNull にできる Nullable な型",
                        (nu.get("meta", {}).get("counts") or {}).get("nonnull", 0), "件", group="書き方"))
    gm = data.get("gson-models")
    if gm:
        m.append(metric("gsonNull", "NonNull なのに null が入りうる Gson のクラス",
                        sum(1 for f in gm.get("findings", []) if f.get("status") == "confirmed" and
                            "null" in f.get("flags", []) and not is_outside(f.get("variants", ""))), "クラス",
                        group="書き方"))
    return m


def tool_variants(run):
    """ツールごとの解析したバリアント（meta.variant。None = すべて）。"""
    out = {}
    for key, d in run["data"].items():
        meta = d.get("meta") or {}
        if "variant" in meta:
            out[key] = meta.get("variant")
    return out


# ---------------------------------------------------------------- レポートの組み立て

def build_report(run, rules, previous=None, hotspot_top=DEFAULT_HOTSPOT_TOP, title=None):
    summary = run["summary"]
    hot = hotspot_files(run, rules["hotspotTop"])
    items = rank_items(collect_items(run), rules, set(f["file"] for f in hot))
    metrics = collect_metrics(run)
    notes = []
    prev_items, prev_metrics = {}, {}
    resolved = []
    if previous:
        prev_metrics = {x["key"]: x["value"] for x in collect_metrics(previous)}
        prev_items = {it["id"]: it["count"] for it in collect_items(previous)}
        for key, (rel, label) in SOURCES.items():
            if key in run["data"] and key not in previous["data"]:
                notes.append("前回は %s の結果がないため、その指標・項目は比べていません。" % label)
        cur_v, prev_v = tool_variants(run), tool_variants(previous)
        for key in cur_v:
            if key in prev_v and cur_v[key] != prev_v[key]:
                notes.append("%s は、前回と今回で解析したバリアントが違います（前回: %s、今回: %s）。増減は参考にしてください。"
                             % (SOURCES[key][1], prev_v[key] or "すべて", cur_v[key] or "すべて"))
        for x in metrics:
            x["previous"] = prev_metrics.get(x["key"])
        for it in items:
            if it["tool"] in previous["data"]:
                it["previous"] = prev_items.get(it["id"], 0)
        cur_ids = set(it["id"] for it in collect_items(run) if it["count"] > 0)
        for item_id, count in sorted(prev_items.items()):
            tool = item_id.split(".", 1)[0]
            if count > 0 and item_id not in cur_ids and tool in run["data"]:
                resolved.append({"id": item_id, "previous": count})
    missing = []
    for key, (rel, label) in SOURCES.items():
        if key in run["data"]:
            continue
        t = run["status"].get(key)
        if t is None:
            reason = "実行していません"
        elif t.get("status") == "skipped":
            reason = "スキップ（%s）" % (t.get("note") or "").strip() if t.get("note") else "スキップ"
        elif t.get("status") == "failed":
            reason = "失敗"
        else:
            reason = "結果の JSON を読めません"
        missing.append({"key": key, "label": label, "reason": reason})
    hs_meta = (run["data"].get("hotspots") or {}).get("meta") or {}
    report = OrderedDict([
        ("meta", OrderedDict([
            ("tool", TOOL_NAME), ("title", title or summary.get("name") or ""),
            ("generated", datetime.datetime.now().strftime("%Y-%m-%d %H:%M")),
            ("run", summary.get("run")), ("started", summary.get("started")),
            ("project", summary.get("project")), ("variant", summary.get("variant")),
            ("previous", (previous["summary"].get("run") if previous else None)),
            ("previousStarted", (previous["summary"].get("started") if previous else None)),
            ("rules", rules), ("notes", notes), ("missing", missing),
            ("toolVariants", tool_variants(run)),
            ("hasHotspots", "hotspots" in run["data"]),
        ])),
        ("metrics", metrics),
        ("items", items),
        ("resolved", resolved),
        ("hotspots", hotspot_files(run, hotspot_top)),
        ("hotspotMeta", OrderedDict((k, hs_meta.get(k)) for k in ("since", "until", "commits", "head", "complexityLabel"))),
        ("couplings", ((run["data"].get("hotspots") or {}).get("couplings") or [])[:5]),
    ])
    return report


def item_counts_label(item):
    return "%d %s" % (item["count"], item["unit"])


# ---------------------------------------------------------------- 出力

def fmt_num(v, fmt="int"):
    if v is None:
        return "—"
    if fmt == "float":
        return "%.1f" % v
    return "{:,}".format(v)


def delta_text(cur, prev, better="down", fmt="int"):
    """前回との差の表示。白黒でも分かるように、記号と言葉を付ける。"""
    if prev is None or cur is None:
        return ""
    diff = round(cur - prev, 1) if fmt == "float" else cur - prev
    if not diff:
        return "±0"
    sign = "+" if diff > 0 else "−"
    num = ("%.1f" % abs(diff)) if fmt == "float" else "{:,}".format(abs(diff))
    word = ""
    if better == "down":
        word = "（改善）" if diff < 0 else "（悪化）"
    elif better == "up":
        word = "（改善）" if diff > 0 else "（悪化）"
    return "%s%s%s" % (sign, num, word)


def delta_class(cur, prev, better):
    if prev is None or cur is None or cur == prev or better == "none":
        return ""
    good = (cur < prev) if better == "down" else (cur > prev)
    return " good" if good else " bad"


def render_html(report, top_n):
    e = html.escape
    meta = report["meta"]
    has_prev = bool(meta.get("previous"))
    parts = []

    # 表紙と全体の要約
    parts.append('<section class="page cover">')
    parts.append('<p class="kicker">静的解析レポート</p><h1>%s</h1>' % e(meta["title"]))
    info = [("実行日時", meta.get("started") or meta.get("run") or ""),
            ("対象", meta.get("project") or ""),
            ("前回", "%s と比べています" % meta["previousStarted"] if has_prev else "比べていません"),
            ("作成", meta["generated"])]
    parts.append('<dl class="info">%s</dl>' % "".join("<dt>%s</dt><dd>%s</dd>" % (e(k), e(str(v))) for k, v in info))
    counts = defaultdict(int)
    for it in report["items"]:
        counts[it["priority"]] += 1
    parts.append('<div class="pricount">%s</div>' % "".join(
        '<div class="pc %s"><span class="mark">%s</span><span class="n">%d</span><span class="l">優先度 %s の改善項目</span></div>'
        % (p, PRIORITY_MARKS[p], counts[p], PRIORITY_LABELS[p]) for p in PRIORITIES))
    parts.append('<h2>1. 全体の要約</h2>')
    groups = OrderedDict()
    for x in report["metrics"]:
        groups.setdefault(x["group"], []).append(x)
    rows = []
    for g, xs in groups.items():
        for i, x in enumerate(xs):
            cells = ['<th class="grp" rowspan="%d">%s</th>' % (len(xs), e(g))] if i == 0 else []
            cells += [
                     "<td>%s</td>" % e(x["label"]),
                     '<td class="num">%s<span class="unit">%s</span></td>' % (fmt_num(x["value"], x["format"]), e(x["unit"]))]
            if has_prev:
                cells.append('<td class="num">%s</td>' % fmt_num(x.get("previous"), x["format"]))
                cells.append('<td class="delta%s">%s</td>' % (
                    delta_class(x["value"], x.get("previous"), x["better"]),
                    e(delta_text(x["value"], x.get("previous"), x["better"], x["format"]))))
            rows.append("<tr>%s</tr>" % "".join(cells))
    head = "<th>分類</th><th>指標</th><th>今回</th>" + ("<th>前回</th><th>増減</th>" if has_prev else "")
    parts.append('<table class="metrics"><thead><tr>%s</tr></thead><tbody>%s</tbody></table>' % (head, "".join(rows)))
    notes = list(meta.get("notes") or [])
    parts.append('<ul class="notes">')
    parts.append("<li>件数には、テスト用のソースセット（ツールの既定で対象にしないもの）と、どのバリアントにも入らない「ビルド外」のファイルを含めていません。</li>")
    for n in notes:
        parts.append("<li>%s</li>" % e(n))
    for mi in meta.get("missing") or []:
        parts.append("<li>%s: %s。この結果の指標・項目はありません。</li>" % (e(mi["label"]), e(mi["reason"])))
    parts.append("</ul></section>")

    # 改善項目の一覧
    parts.append('<section class="page"><h2>2. 改善項目の一覧</h2>')
    rules = meta["rules"]
    boost = ("ホットスポットの上位 %d 件のファイルを含む項目は、優先度を 1 段上げています（↑）。" % rules["hotspotTop"]
             if rules["hotspotBoost"] and meta.get("hasHotspots") else "")
    parts.append('<p class="lead">各ツールの検出を種類ごとにまとめ、決まった規則で優先度を付けています（規則は android-report の README）。%s'
                 '各項目の「主なファイル」は件数の多い順に %d 件までです。詳しくは各ツールのレポートを見てください。</p>' % (e(boost), top_n))
    if not report["items"]:
        parts.append('<p class="empty">改善項目は見つかりませんでした。</p>')
    else:
        head = "<th>優先度</th><th>項目</th><th>件数</th>" + ("<th>前回</th>" if has_prev else "") + "<th>主なファイル・対応の目安</th>"
        rows = []
        for it in report["items"]:
            p = it["priority"]
            pri = '<span class="pri %s">%s %s</span>' % (p, PRIORITY_MARKS[p], PRIORITY_LABELS[p])
            if it.get("boosted"):
                pri += '<span class="boost">↑ホットスポット（元は%s）</span>' % PRIORITY_LABELS[it["basePriority"]]
            label = '<div class="ilabel">%s</div><div class="isrc">%s%s</div>' % (
                e(it["label"]), e(SOURCES[it["tool"]][1]),
                e("・重要度 %s" % DEPRECATION_SEVERITY_LABELS.get(it["severity"], it["severity"])) if it.get("severity") else "")
            detail = []
            if it["examples"]:
                detail.append('<ul class="files">%s</ul>' % "".join(
                    "<li>%s</li>" % e(x) for x in it["examples"][:top_n]))
            else:
                unit = it.get("fileUnit", "件")
                detail.append('<ul class="files">%s</ul>' % "".join(
                    '<li><code>%s</code>%s<span class="fc">%s</span></li>' % (
                        e(path), ' <span class="hot">HS</span>' if path in it["hotspotFiles"] else "",
                        e("（%d %s）" % (n, unit))) for path, n in top_files(it, top_n)))
            if len(it["files"]) > top_n and not it["examples"]:
                detail.append('<p class="more">ほか %d ファイル</p>' % (len(it["files"]) - top_n))
            if it["hint"]:
                detail.append('<p class="hint">対応の目安: %s</p>' % e(it["hint"]))
            cells = ['<td class="pcell">%s</td>' % pri, "<td>%s</td>" % label,
                     '<td class="num">%s</td>' % e(item_counts_label(it))]
            if has_prev:
                prev = it.get("previous")
                cells.append('<td class="num">%s<div class="delta%s">%s</div></td>' % (
                    fmt_num(prev), delta_class(it["count"], prev, "down"), e(delta_text(it["count"], prev))))
            cells.append("<td>%s</td>" % "".join(detail))
            rows.append('<tr class="%s">%s</tr>' % (p, "".join(cells)))
        parts.append('<table class="items"><thead><tr>%s</tr></thead><tbody>%s</tbody></table>' % (head, "".join(rows)))
        parts.append('<p class="legend">HS = ホットスポットの上位のファイル。■ 高 ▲ 中 ○ 低 は印刷しても区別できるように記号を付けています。</p>')
    if report["resolved"]:
        parts.append("<h3>前回からなくなった項目</h3><ul class=\"notes\">%s</ul>" % "".join(
            "<li>%s（前回 %d 件）</li>" % (e(item_label(r["id"])), r["previous"]) for r in report["resolved"]))
    parts.append("</section>")

    # ホットスポット
    parts.append('<section class="page"><h2>3. ホットスポットの上位</h2>')
    hs = report["hotspots"]
    hm = report["hotspotMeta"]
    if not hs:
        reason = "ホットスポットの結果がありません（git リポジトリではない、または実行していません）。" \
            if "hotspots" in [m["key"] for m in meta.get("missing") or []] else "対象のファイルがありません。"
        parts.append('<p class="empty">%s</p>' % e(reason))
    else:
        period = "%s から%s" % (hm.get("since") or "最初", ("%s まで" % hm["until"]) if hm.get("until") else "今まで")
        parts.append('<p class="lead">変更の多さ（コミット数）と複雑さ（%s）を掛け合わせた順位の上位 %d 件です。期間: %s、コミット %s 件。'
                     '変更が多く複雑なファイルほど、不具合が入りやすく、改善の効果が大きい候補です。主な担当者の割合が高いファイルは、'
                     '知識が 1 人に偏っています。</p>' % (e(hm.get("complexityLabel") or "複雑度"), len(hs), e(period),
                                                     fmt_num(hm.get("commits"))))
        # 担当者が 1 人だけのリポジトリでは、偏りの印を付けない（すべてのファイルに付いてしまうため）
        multi_author = any((f.get("authors") or 0) >= 2 for f in hs)
        rows = []
        for f in hs:
            share = f.get("mainAuthorShare")
            rows.append("<tr><td class=\"num\">%d</td><td><code>%s</code>%s</td><td class=\"num\">%s</td><td class=\"num\">%s</td>"
                        "<td class=\"num\">%s</td><td class=\"num\">%s</td><td class=\"num\">%s</td><td class=\"num\">%s%s</td></tr>" % (
                            f.get("rank", 0), e(f["file"]),
                            ' <span class="var">%s</span>' % e(f["variants"]) if f.get("variants") else "",
                            fmt_num(f.get("revisions")), fmt_num(f.get("complexity")), fmt_num(f.get("code")),
                            fmt_num(f.get("fixes")), fmt_num(f.get("authors")),
                            "%.0f%%" % share if share is not None else "—",
                            " ⚠" if multi_author and share is not None and share >= 80 else ""))
        parts.append('<table class="hstable"><thead><tr><th>順位</th><th>ファイル</th><th>変更</th><th>複雑さ</th><th>コード行</th>'
                     '<th>修正</th><th>担当者</th><th>主な担当者</th></tr></thead><tbody>%s</tbody></table>' % "".join(rows))
        parts.append('<p class="legend">修正 = メッセージが不具合の修正に見えるコミットの数。⚠ = 主な担当者の割合が 80% 以上（担当者が 2 人以上いるときだけ。担当者の名前は載せていません）。</p>')
        if report["couplings"]:
            parts.append("<h3>一緒に変わることが多いファイルの組</h3>")
            parts.append('<table class="hstable"><thead><tr><th>ファイル A</th><th>ファイル B</th><th>一緒の変更</th><th>度合い</th></tr></thead><tbody>%s</tbody></table>' % "".join(
                "<tr><td><code>%s</code></td><td><code>%s</code></td><td class=\"num\">%s</td><td class=\"num\">%s</td></tr>" % (
                    e(c.get("fileA", "")), e(c.get("fileB", "")),
                    fmt_num(c.get("shared")), ("%s%%" % c["degree"]) if c.get("degree") is not None else "—")
                for c in report["couplings"]))
    parts.append("</section>")

    with open(os.path.join(TOOL_DIR, "template.html"), encoding="utf-8") as f:
        tpl = f.read()
    return tpl.replace("__TITLE__", e(meta["title"])).replace("<!--__BODY__-->", "\n".join(parts))


def item_label(item_id):
    if item_id in ITEM_DEFS:
        return ITEM_DEFS[item_id][1]
    if item_id.startswith("deprecation."):
        return "非推奨 API: " + item_id.split(".", 1)[1]
    return item_id


CSV_HEADER = ["priority", "id", "label", "tool", "count", "unit", "previous", "basePriority", "hotspotBoost",
              "files", "hint"]


def write_csv(path, report, top_n):
    with open(path, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(CSV_HEADER)
        for it in report["items"]:
            w.writerow([PRIORITY_LABELS[it["priority"]], it["id"], it["label"], it["tool"], it["count"], it["unit"],
                        "" if it.get("previous") is None else it["previous"], PRIORITY_LABELS[it["basePriority"]],
                        1 if it["boosted"] else 0,
                        " / ".join("%s (%d)" % (p, n) for p, n in top_files(it, top_n)), it["hint"]])


def json_ready(report, top_n):
    out = OrderedDict(report)
    items = []
    for it in report["items"]:
        d = OrderedDict((k, v) for k, v in it.items() if k != "files")
        d["fileCount"] = len(it["files"])
        d["topFiles"] = [{"file": p, "count": n} for p, n in top_files(it, top_n)]
        items.append(d)
    out["items"] = items
    return out


# ---------------------------------------------------------------- CLI

def build_parser():
    p = argparse.ArgumentParser(
        description="android-run-all の結果から、印刷・PDF 向けのレポート（単一 HTML）を作ります。",
        formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("run_dir", nargs="?", help="run-all の実行日時のディレクトリ（output/<名前>/<実行日時>）")
    p.add_argument("-o", "--output", help="HTML の出力先（既定: <run_dir>/report.html）")
    p.add_argument("--json", help="レポートの内容を JSON にも書く")
    p.add_argument("--csv", help="改善項目の一覧を CSV（BOM 付き UTF-8）にも書く")
    p.add_argument("--rules", help="優先度の規則を変える JSON ファイル（雛形は --print-rules）")
    p.add_argument("--compare", metavar="DIR", help="比べる前回の実行日時のディレクトリ（既定: 同じプロジェクトの直前の実行）")
    p.add_argument("--no-compare", action="store_true", help="前回の結果と比べない")
    p.add_argument("--hotspots", type=int, default=DEFAULT_HOTSPOT_TOP, metavar="N",
                   help="「ホットスポットの上位」の章に載せる件数（既定: %d）" % DEFAULT_HOTSPOT_TOP)
    p.add_argument("--top-files", type=int, default=5, metavar="N", help="改善項目ごとに載せるファイルの数（既定: 5）")
    p.add_argument("--title", help="レポートのタイトル（既定: run-all のプロジェクト名）")
    p.add_argument("--print-rules", action="store_true", help="既定の規則を JSON で表示して終了する")
    p.add_argument("-q", "--quiet", action="store_true", help="進捗とサマリーを表示しない")
    return p


def main(argv=None):
    args = build_parser().parse_args(argv)
    try:
        if args.print_rules:
            print(json.dumps(default_rules(), ensure_ascii=False, indent=2))
            return 0
        if not args.run_dir:
            raise UsageError("run-all の実行日時のディレクトリを指定してください")
        if args.compare and args.no_compare:
            raise UsageError("--compare と --no-compare は同時に指定できません")
        if args.hotspots < 0 or args.top_files < 1:
            raise UsageError("--hotspots は 0 以上、--top-files は 1 以上にしてください")
        run_dir = os.path.abspath(args.run_dir)
        if not os.path.isdir(run_dir):
            raise UsageError("ディレクトリが見つかりません: %s" % args.run_dir)
        rules = load_rules(args.rules)
        run = load_run(run_dir)
        previous = None
        if args.compare:
            if not os.path.isdir(args.compare):
                raise UsageError("前回のディレクトリが見つかりません: %s" % args.compare)
            previous = load_run(os.path.abspath(args.compare))
        elif not args.no_compare:
            prev_dir = find_previous_run(run_dir)
            if prev_dir:
                try:
                    previous = load_run(prev_dir)
                except UsageError:
                    previous = None
    except UsageError as ex:
        print("エラー: %s" % ex, file=sys.stderr)
        return 2

    report = build_report(run, rules, previous, args.hotspots, args.title)
    out = args.output or os.path.join(run_dir, "report.html")
    with open(out, "w", encoding="utf-8") as f:
        f.write(render_html(report, args.top_files))
    if args.json:
        with open(args.json, "w", encoding="utf-8") as f:
            json.dump(json_ready(report, args.top_files), f, ensure_ascii=False, indent=2)
    if args.csv:
        write_csv(args.csv, report, args.top_files)
    if not args.quiet:
        counts = defaultdict(int)
        for it in report["items"]:
            counts[it["priority"]] += 1
        print("改善項目: 高 %d / 中 %d / 低 %d" % (counts["high"], counts["medium"], counts["low"]), file=sys.stderr)
        if report["meta"]["previous"]:
            print("前回（%s）と比べました" % report["meta"]["previous"], file=sys.stderr)
        print("出力: %s" % out, file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
