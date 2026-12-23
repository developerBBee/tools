#!/usr/bin/env python3
"""
android-run-all: このリポジトリの解析ツールを、1 つの Android プロジェクトに対してまとめて実行する。

- Python 3.8+ 標準ライブラリのみで動作（追加インストール不要・ネットワーク通信なし）
- 各ツールは、このリポジトリにあるスクリプトをそのまま子プロセスで実行する
- 出力は <出力ルート>/<プロジェクト名>/<実行日時>/<ツール名>/ にまとめる
  （出力ルートの既定は、このリポジトリの output/）
- 実行日時のディレクトリには、各レポートへのリンクをまとめた index.html と summary.json を置く
- android-codestyle は .idea/codeStyles がなければスキップする（--exclude は渡さない）
- android-code-metrics を先に実行し、その JSON を android-hotspots に渡す
- 同じプロジェクトの前回の結果があれば、android-code-metrics・android-deprecation-scan・
  android-var-to-val・android-visibility・android-data-class・android-hardcoded・android-nonnull・android-gson-models の --compare に自動で渡す（--no-compare で無効）
- 最後に android-report で、印刷・PDF 向けのレポート（report.html）を作る（--no-report で作らない）
- ビルドバリアント（--variant）を受け付けるツール（今は android-mermaid）に渡す。
  --variant を省略すると、対象プロジェクトの build.gradle から見つけたバリアントの一覧を表示して
  選ばせる（-y を付けたとき・端末から実行していないときは、最初の debug のバリアントを使う）
- 対象プロジェクトのファイルは読むだけで、書き換えない

使い方:
    python3 run_all.py <プロジェクトのルート> [--name 名前] [--only TOOL,...] [--skip TOOL,...]
                       [--exclude GLOB] [--exclude-tests] [--variant NAME] [-y]
                       [--args TOOL=引数] [--output-root DIR] ...
    python3 run_all.py <プロジェクトのルート> --list-variants
"""
import argparse
import datetime
import html
import json
import os
import re
import shlex
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
REPO_ROOT = os.path.dirname(HERE)
DEFAULT_OUTPUT_ROOT = os.path.join(REPO_ROOT, "output")
RUN_DIR_RE = re.compile(r"^\d{8}-\d{6}(-\d+)?$")


# 実行順に並べる。hotspots は code-metrics の JSON を使うので後ろに置く。
# exclude_tests: True = --exclude-tests を渡せる / None = 渡さない（テストを含めないか、テストが対象のツール）
# exclude: False = --exclude を渡さない（ソースを走査しないツール）
# requires_path: プロジェクトのルートからの相対パス。存在しなければ実行せずにスキップする
# variant: "required" = 1 つのバリアントを解析する（選んだバリアントを必ず渡す）
#          "optional" = 既定はすべてのバリアントを判定して合わせる（--variant を明示したときだけ渡す）
#          なし = バリアントを区別しない（すべてのソースセットをまとめて解析する）
TOOLS = [
    {
        "key": "code-metrics", "dir": "android-code-metrics", "script": "code_metrics.py",
        "label": "コードの規模と複雑さ", "main": "code-metrics.html",
        "outputs": [("-o", "code-metrics.html"), ("--json", "code-metrics.json"),
                    ("--csv", "functions.csv"), ("--csv-files", "files.csv")],
        "exclude_tests": True, "compare": "code-metrics.json", "variant": "optional",
        "variant_all": "すべてのバリアント（ビルド外のファイルは合計に含めず、一部のバリアントだけのファイルに印を付ける）",
    },
    {
        "key": "deprecation-scan", "dir": "android-deprecation-scan", "script": "deprecation_scan.py",
        "label": "非推奨 API・古い書き方", "main": "deprecation-report.html",
        "outputs": [("-o", "deprecation-report.html"), ("--json", "deprecation.json"),
                    ("--csv", "deprecation.csv")],
        "exclude_tests": True, "compare": "deprecation.json", "variant": "optional",
        "variant_all": "すべてのバリアント（一部のバリアントだけの検出に印を付け、ビルド外の検出は件数に含めず分けて示す）",
    },
    {
        "key": "var-to-val", "dir": "android-var-to-val", "script": "var_to_val.py",
        "label": "val にできる var", "main": "var-to-val.html",
        "outputs": [("-o", "var-to-val.html"), ("--json", "var-to-val.json"), ("--csv", "var-to-val.csv")],
        "exclude_tests": None, "compare": "var-to-val.json", "variant": "optional",
        "variant_all": "すべてのバリアント（再代入はすべてのバリアントで探し、一部のバリアントだけの宣言に印を付け、ビルド外の宣言は件数に含めず分けて示す）",
    },
    {
        "key": "visibility", "dir": "android-visibility", "script": "visibility.py",
        "label": "可視性を狭められる宣言", "main": "visibility.html",
        "outputs": [("-o", "visibility.html"), ("--json", "visibility.json"), ("--csv", "visibility.csv")],
        "exclude_tests": None, "compare": "visibility.json", "variant": "optional",
        "variant_all": "すべてのバリアント（参照はすべてのバリアントで探し、一部のバリアントだけの宣言に印を付け、ビルド外の宣言は件数に含めず分けて示す）",
    },
    {
        "key": "data-class", "dir": "android-data-class", "script": "data_class.py",
        "label": "data class にできるクラス", "main": "data-class.html",
        "outputs": [("-o", "data-class.html"), ("--json", "data-class.json"), ("--csv", "data-class.csv")],
        "exclude_tests": None, "compare": "data-class.json", "variant": "optional",
        "variant_all": "すべてのバリアント（スーパークラスはすべてのバリアントでたどり、一部のバリアントだけのクラスに印を付け、ビルド外のクラスは件数に含めず分けて示す）",
    },
    {
        "key": "hardcoded", "dir": "android-hardcoded", "script": "hardcoded.py",
        "label": "ハードコードされた文字列・数値", "main": "hardcoded.html",
        "outputs": [("-o", "hardcoded.html"), ("--json", "hardcoded.json"), ("--csv", "hardcoded.csv")],
        "exclude_tests": None, "compare": "hardcoded.json", "variant": "optional",
        "variant_all": "すべてのバリアント（一部のバリアントだけの検出に印を付け、ビルド外の検出は件数に含めず分けて示す）",
    },
    {
        "key": "nonnull", "dir": "android-nonnull", "script": "nonnull.py",
        "label": "NonNull にできる Nullable", "main": "nonnull.html",
        "outputs": [("-o", "nonnull.html"), ("--json", "nonnull.json"), ("--csv", "nonnull.csv")],
        "exclude_tests": None, "compare": "nonnull.json", "variant": "optional",
        "variant_all": "すべてのバリアント（入る値はすべてのバリアントで調べ、一部のバリアントだけの宣言に印を付け、ビルド外の宣言は件数に含めず分けて示す）",
    },
    {
        "key": "gson-models", "dir": "android-gson-models", "script": "gson_models.py",
        "label": "Gson の対象クラス", "main": "gson-models.html",
        "outputs": [("-o", "gson-models.html"), ("--json", "gson-models.json"), ("--csv", "gson-models.csv")],
        "exclude_tests": None, "compare": "gson-models.json", "variant": "optional",
        "variant_all": "すべてのバリアント（使っている箇所はすべてのバリアントで探し、一部のバリアントだけのクラスに印を付け、ビルド外のクラスは件数に含めず分けて示す）",
    },
    {
        "key": "unused-resources", "dir": "android-unused-resources", "script": "unused_resources.py",
        "label": "未使用リソース", "main": "unused-resources.html",
        "outputs": [("-o", "unused-resources.html"), ("--json", "unused-resources.json"),
                    ("--csv", "unused-resources.csv")],
        "exclude_tests": None, "variant": "optional",
    },
    {
        "key": "depgraph", "dir": "android-depgraph", "script": "depgraph.py",
        "label": "クラスの依存関係", "main": "depgraph.html",
        "outputs": [("-o", "depgraph.html"), ("--json", "depgraph.json")],
        "exclude_tests": None, "variant": "optional",
        "variant_all": "すべてのバリアント（一部のバリアントだけのクラス・ビルド外のクラスに印を付け、循環はバリアントごとに判定）",
    },
    {
        "key": "ui-files", "dir": "android-ui-files", "script": "ui_files.py",
        "label": "画面と UI ファイル", "main": "ui-files.html",
        "outputs": [("-o", "ui-files.html"), ("--json", "ui-files.json"), ("--csv", "ui-files.csv")],
        "exclude_tests": None, "variant": "optional",
        "variant_all": "すべてのバリアント（一部のバリアントだけのもの・ビルド外のものに印を付ける）",
    },
    {
        "key": "mermaid", "dir": "android-mermaid", "script": "mermaid_diagrams.py",
        "label": "Mermaid の設計図・API ドキュメント", "main": "diagrams.html",
        "outputs": [("-o", ".")], "fixed_args": ["--html", "-y"],
        "exclude_tests": None, "variant": "required",
    },
    {
        "key": "stale-tests", "dir": "android-stale-tests", "script": "stale_tests.py",
        "label": "メンテされていないテスト", "main": "stale-tests.html",
        "outputs": [("-o", "stale-tests.html"), ("--json", "stale-tests.json"), ("--csv", "stale-tests.csv")],
        "exclude_tests": None, "variant": "optional",
        "variant_all": "すべてのバリアント（一部のバリアントだけで当てはまる指摘・ビルド外のテストに印を付ける）",
    },
    {
        "key": "codestyle", "dir": "android-codestyle", "script": "codestyle.py",
        "label": "コードスタイルの設定", "main": "codestyle.html",
        "outputs": [("-o", "codestyle.html"), ("--json", "codestyle.json"), ("--csv", "codestyle.csv")],
        "exclude_tests": None, "exclude": False, "requires_path": os.path.join(".idea", "codeStyles"),
    },
    {
        "key": "hotspots", "dir": "android-hotspots", "script": "hotspots.py",
        "label": "ホットスポット（git の履歴）", "main": "hotspots.html",
        "outputs": [("-o", "hotspots.html"), ("--json", "hotspots.json"), ("--csv", "hotspots.csv"),
                    ("--csv-coupling", "coupling.csv")],
        "exclude_tests": True, "needs_git": True, "variant": "optional",
        "variant_all": "すべてのバリアント（一部のバリアントだけのファイルに印を付け、ビルド外のファイルは順位の最後に回す）",
    },
    {
        "key": "dev-speed", "dir": "android-dev-speed", "script": "dev_speed.py",
        "label": "開発スピードの推移（git の履歴）", "main": "dev-speed.html",
        "outputs": [("-o", "dev-speed.html"), ("--json", "dev-speed.json"), ("--csv", "dev-speed.csv"),
                    ("--csv-releases", "releases.csv")],
        "exclude_tests": None, "needs_git": True,
    },
]
TOOL_KEYS = [t["key"] for t in TOOLS]
REPORT_SCRIPT = os.path.join(REPO_ROOT, "android-report", "report.py")
REPORT_FILES = [("-o", "report.html"), ("--json", "report.json"), ("--csv", "report-items.csv")]


def parse_tool_list(value, option):
    keys = [k.strip() for k in value.split(",") if k.strip()]
    for k in keys:
        if k not in TOOL_KEYS:
            raise SystemExit("%s に不明なツール名があります: %s（使えるもの: %s）" % (option, k, ", ".join(TOOL_KEYS)))
    return keys


def parse_extra_args(values):
    extra = {}
    for v in values or []:
        key, sep, rest = v.partition("=")
        key = key.strip()
        if not sep or key not in TOOL_KEYS:
            raise SystemExit("--args は TOOL=引数 の形で指定してください（TOOL: %s）: %s" % (", ".join(TOOL_KEYS), v))
        extra.setdefault(key, []).extend(shlex.split(rest))
    return extra


def find_variants(project, excludes):
    """android-common の Gradle 解析を使って、プロジェクトのビルドバリアントの一覧を返す。

    戻り値: (アプリのモジュールのバリアント名のリスト（見つかった順）, 既定のバリアント,
             --list-variants 用の行のリスト)
    """
    common_dir = os.path.join(REPO_ROOT, "android-common")
    if common_dir not in sys.path:
        sys.path.insert(0, common_dir)
    import android_variants as av
    modules = av.find_modules(project, excludes or [])
    names = list(av.project_variants(modules))
    return names, av.default_variant(modules), av.describe_variants(modules)


def ask_variant(names, default, input_fn=input, out=None):
    """バリアントの一覧を番号つきで表示して選ばせる。空のまま Enter で既定を使う。"""
    out = out or sys.stdout
    print("解析するビルドバリアントを選んでください（android-mermaid に渡します）:", file=out)
    for i, n in enumerate(names, 1):
        print("  %2d) %s%s" % (i, n, "  （既定）" if n == default else ""), file=out)
    while True:
        try:
            ans = input_fn("番号またはバリアント名 [Enter で %s]: " % default).strip()
        except EOFError:
            ans = ""
        if not ans:
            return default
        if ans.isdigit() and 1 <= int(ans) <= len(names):
            return names[int(ans) - 1]
        if ans in names:
            return ans
        print("  %s は一覧にありません。もう一度入力してください。" % ans, file=out)


def resolve_variant(args, project, tools, extra, log, interactive):
    """--variant を決める。バリアントを受け付けるツールを実行しない場合は None。

    1 つのバリアントが必要なツール（mermaid）を実行しないときは、--variant を明示したときだけ返す。"""
    if not any(t.get("variant") for t in tools):
        if args.variant:
            log("注意: --variant を受け付けるツールを実行しないため、--variant は使いません")
        return None
    required = [t for t in tools if t.get("variant") == "required" and "--variant" not in extra.get(t["key"], [])]
    if not required and not args.variant:
        return None
    names, default, _ = find_variants(project, args.exclude)
    if args.variant:
        if args.variant not in names:
            # 引数の誤りなので、ほかのツールと同じく「エラー: 」で始めて終了コード 2
            print("エラー: バリアント %s が見つかりません。--list-variants で一覧を確認してください。"
                  "\n見つかったバリアント: %s" % (args.variant, ", ".join(names) or "(なし)"), file=sys.stderr)
            raise SystemExit(2)
        return args.variant
    if not names:
        return None
    if len(names) == 1:
        return names[0]
    if interactive:
        return ask_variant(names, default)
    log("注意: --variant の指定がないため、%s を解析します（--list-variants で一覧を表示できます）" % default)
    return default


def safe_name(name):
    """ディレクトリ名に使えない文字を _ に置き換える。"""
    name = re.sub(r"[^\w.\-]+", "_", name, flags=re.UNICODE).strip("._")
    return name or "project"


def is_git_work_tree(path):
    try:
        r = subprocess.run(["git", "-C", path, "rev-parse", "--is-inside-work-tree"],
                           stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, universal_newlines=True)
    except OSError:
        return False
    return r.returncode == 0 and r.stdout.strip() == "true"


def make_run_dir(project_dir, now):
    base = now.strftime("%Y%m%d-%H%M%S")
    name, n = base, 1
    while os.path.exists(os.path.join(project_dir, name)):
        n += 1
        name = "%s-%d" % (base, n)
    return os.path.join(project_dir, name)


def find_previous(project_dir, current_name, tool_key, filename):
    """同じプロジェクトの前回以前の実行から、いちばん新しい tool_key/filename を探す。"""
    try:
        names = os.listdir(project_dir)
    except OSError:
        return None
    for name in sorted((n for n in names if RUN_DIR_RE.match(n) and n != current_name), reverse=True):
        if name > current_name:
            continue
        path = os.path.join(project_dir, name, tool_key, filename)
        if os.path.isfile(path):
            return path
    return None


def build_command(tool, project, out_dir, args, extra, context):
    cmd = [sys.executable, os.path.join(REPO_ROOT, tool["dir"], tool["script"]), project]
    for opt, fname in tool["outputs"]:
        cmd += [opt, out_dir if fname == "." else os.path.join(out_dir, fname)]
    cmd += tool.get("fixed_args", [])
    if tool.get("exclude", True):
        for g in args.exclude or []:
            cmd += ["--exclude", g]
    if args.exclude_tests and tool["exclude_tests"]:
        cmd.append("--exclude-tests")
    if args.title:
        cmd += ["--title", args.title]
    if tool.get("compare") and context.get("previous", {}).get(tool["key"]):
        cmd += ["--compare", context["previous"][tool["key"]]]
    mode = tool.get("variant")
    if mode and context.get("variant") and "--variant" not in extra.get(tool["key"], []) and \
            (mode == "required" or context.get("variant_explicit")):
        cmd += ["--variant", context["variant"]]
    if tool["key"] == "hotspots" and context.get("metrics_json"):
        cmd += ["--metrics", context["metrics_json"]]
    cmd += extra.get(tool["key"], [])
    return cmd


def variant_scope(tool, cmd):
    """ツールが解析したバリアントの説明（index.html と summary.json に書く）。"""
    if "--variant" in cmd:
        return "バリアント %s" % cmd[len(cmd) - 1 - cmd[::-1].index("--variant") + 1]
    if tool.get("variant") == "optional":
        return tool.get("variant_all", "すべてのバリアント（それぞれ判定して合わせる）")
    if tool.get("variant") == "required":
        return "既定のバリアント"
    if tool.get("exclude", True):
        return "バリアントを区別しない（すべてのソースセット）"
    return None


def list_files(out_dir):
    files = []
    for root, _dirs, names in os.walk(out_dir):
        for n in names:
            if n == "run.log":
                continue
            files.append(os.path.relpath(os.path.join(root, n), out_dir).replace(os.sep, "/"))
    return sorted(files)


def run_tool(cmd, out_dir):
    """ツールを実行し、標準出力と標準エラーを out_dir/run.log に保存する。"""
    env = dict(os.environ)
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    start = time.time()
    try:
        r = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env=env)
        code, output = r.returncode, r.stdout.decode("utf-8", errors="replace")
    except OSError as e:
        code, output = 127, "実行できませんでした: %s\n" % e
    elapsed = time.time() - start
    with open(os.path.join(out_dir, "run.log"), "w", encoding="utf-8") as f:
        f.write("$ " + " ".join(shlex.quote(c) for c in cmd) + "\n\n")
        f.write(output)
        f.write("\n[終了コード %d / %.1f 秒]\n" % (code, elapsed))
    return code, output, elapsed


STATUS_LABEL = {"ok": "成功", "failed": "失敗", "skipped": "スキップ"}

INDEX_CSS = """
:root{--bg:#fff;--fg:#1f2328;--muted:#656d76;--line:#d0d7de;--card:#f6f8fa;--ok:#1a7f37;--ng:#cf222e;--skip:#9a6700;--link:#0969da}
@media (prefers-color-scheme:dark){:root{--bg:#0d1117;--fg:#e6edf3;--muted:#8d96a0;--line:#30363d;--card:#161b22;--ok:#3fb950;--ng:#f85149;--skip:#d29922;--link:#4493f8}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--fg);font:14px/1.6 system-ui,-apple-system,"Segoe UI","Hiragino Sans","Noto Sans JP",Meiryo,sans-serif}
main{max-width:1000px;margin:0 auto;padding:24px}h1{font-size:22px;margin:0 0 4px}.meta{color:var(--muted);margin:0 0 20px}
.meta code{font-size:12px}a{color:var(--link)}
.card{border:1px solid var(--line);border-radius:8px;background:var(--card);padding:14px 16px;margin:0 0 12px}
.head{display:flex;gap:12px;align-items:baseline;flex-wrap:wrap}.head h2{font-size:16px;margin:0}.tool{color:var(--muted);font-size:12px}
.badge{font-size:12px;font-weight:600;padding:1px 8px;border-radius:10px;border:1px solid currentColor}
.ok{color:var(--ok)}.failed{color:var(--ng)}.skipped{color:var(--skip)}.time{color:var(--muted);font-size:12px;margin-left:auto}
.main{display:inline-block;margin:8px 0 4px;font-weight:600}.files{margin:4px 0 0;padding:0;list-style:none;display:flex;flex-wrap:wrap;gap:4px 14px;font-size:13px}
.note{color:var(--muted);font-size:13px;margin:6px 0 0;white-space:pre-wrap}
.scope{color:var(--muted);font-size:12px;margin:2px 0 0}
"""


def run_report(run_dir, no_compare):
    """android-report でレポートを作る。summary.json に書く情報を返す。"""
    cmd = [sys.executable, REPORT_SCRIPT, run_dir, "-q"]
    for opt, name in REPORT_FILES:
        cmd += [opt, os.path.join(run_dir, name)]
    if no_compare:
        cmd.append("--no-compare")
    try:
        proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        code, output = proc.returncode, proc.stdout.decode("utf-8", "replace")
    except OSError as ex:
        code, output = -1, str(ex)
    with open(os.path.join(run_dir, "report.log"), "w", encoding="utf-8") as f:
        f.write(output)
    files = [name for _opt, name in REPORT_FILES if os.path.isfile(os.path.join(run_dir, name))]
    entry = {"status": "ok" if code == 0 else "failed", "returncode": code, "command": cmd, "files": files}
    if code != 0:
        entry["note"] = tail(output, 5)
    return entry


def write_index(run_dir, summary):
    e = html.escape
    rows = []
    rep = summary.get("report")
    if rep:
        if rep["status"] == "ok" and "report.html" in rep["files"]:
            others = "".join('<li><a href="%s">%s</a></li>' % (e(f), e(f))
                             for f in rep["files"] + ["report.log"] if f != "report.html")
            rows.append('<section class="card"><div class="head"><h2>印刷・PDF 向けのレポート</h2>'
                        '<span class="tool">android-report</span><span class="badge ok">成功</span></div>'
                        '<p class="scope">全体の要約・改善項目の一覧・ホットスポットの上位。ブラウザの印刷で PDF に保存できます。</p>'
                        '<a class="main" href="report.html">レポートを開く</a><ul class="files">%s</ul></section>' % others)
        else:
            rows.append('<section class="card"><div class="head"><h2>印刷・PDF 向けのレポート</h2>'
                        '<span class="tool">android-report</span><span class="badge failed">失敗</span></div>'
                        '<ul class="files"><li><a href="report.log">report.log</a></li></ul>'
                        '<p class="note">%s</p></section>' % e(rep.get("note") or ""))
    for t in summary["tools"]:
        st = t["status"]
        parts = ['<section class="card"><div class="head"><h2>%s</h2><span class="tool">%s</span>'
                 '<span class="badge %s">%s</span>' % (e(t["label"]), e(t["key"]), st, STATUS_LABEL[st])]
        if t.get("seconds") is not None:
            parts.append('<span class="time">%.1f 秒</span>' % t["seconds"])
        parts.append("</div>")
        if t.get("variant") and st != "skipped":
            parts.append('<p class="scope">解析範囲: %s</p>' % e(t["variant"]))
        main = t["key"] + "/" + t["main"]
        if t["main"] in t.get("files", []):
            parts.append('<a class="main" href="%s">レポートを開く</a>' % e(main))
        others = [f for f in t.get("files", []) if f != t["main"]]
        if others or st != "skipped":
            links = ['<li><a href="%s">%s</a></li>' % (e(t["key"] + "/" + f), e(f)) for f in others]
            if st != "skipped":
                links.append('<li><a href="%s">run.log</a></li>' % e(t["key"] + "/run.log"))
            parts.append('<ul class="files">%s</ul>' % "".join(links))
        if t.get("note"):
            parts.append('<p class="note">%s</p>' % e(t["note"]))
        parts.append("</section>")
        rows.append("".join(parts))
    counts = {k: sum(1 for t in summary["tools"] if t["status"] == k) for k in STATUS_LABEL}
    doc = """<!DOCTYPE html>
<html lang="ja"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>%(title)s - 解析結果 %(run)s</title><style>%(css)s</style></head>
<body><main><h1>%(title)s の解析結果</h1>
<p class="meta">実行日時 %(started)s%(variant)s ・ 成功 %(ok)d / 失敗 %(failed)d / スキップ %(skipped)d ・ 合計 %(total).1f 秒<br>
対象 <code>%(project)s</code></p>
%(rows)s
</main></body></html>
""" % {"title": e(summary["name"]), "run": e(summary["run"]), "css": INDEX_CSS, "started": e(summary["started"]),
       "ok": counts["ok"], "failed": counts["failed"], "skipped": counts["skipped"],
       "variant": " ・ 選んだバリアント <code>%s</code>（使うかどうかはツールごとの「解析範囲」を参照）"
                  % e(summary["variant"]) if summary.get("variant") else "",
       "total": summary["seconds"], "project": e(summary["project"]), "rows": "\n".join(rows)}
    path = os.path.join(run_dir, "index.html")
    with open(path, "w", encoding="utf-8") as f:
        f.write(doc)
    return path


def tail(text, n):
    lines = [l for l in text.rstrip().splitlines() if l.strip()]
    return "\n".join(lines[-n:])


def main(argv=None):
    ap = argparse.ArgumentParser(
        description="このリポジトリの解析ツールを、1 つの Android プロジェクトに対してまとめて実行し、"
                    "<出力ルート>/<プロジェクト名>/<実行日時>/ に結果をまとめます。")
    ap.add_argument("project", nargs="?", help="Android プロジェクトのルートディレクトリ")
    ap.add_argument("--name", help="出力に使うプロジェクト名（既定: ルートディレクトリ名）")
    ap.add_argument("--output-root", default=DEFAULT_OUTPUT_ROOT,
                    help="出力ルート（既定: このリポジトリの output/）")
    ap.add_argument("--only", metavar="TOOL,...", help="実行するツールをカンマ区切りで指定する")
    ap.add_argument("--skip", metavar="TOOL,...", help="実行しないツールをカンマ区切りで指定する")
    ap.add_argument("--exclude", metavar="GLOB", action="append",
                    help="除外するパス（ルートからの相対, glob）。全ツールに渡す。複数指定可")
    ap.add_argument("--exclude-tests", action="store_true",
                    help="テスト用のソースセットを除外する（対応するツールにだけ渡す）")
    ap.add_argument("--title", help="各レポートに表示するタイトル（既定: 各ツールの既定 = ルートディレクトリ名）")
    ap.add_argument("--variant", metavar="NAME",
                    help="解析するビルドバリアント（例: freeProdDebug）。対応するツール（mermaid・unused-resources）"
                         "にだけ渡す。省略すると mermaid 用に一覧から選ぶ（-y・端末以外では最初の debug のバリアント）。"
                         "unused-resources は、省略するとすべてのバリアントを判定して合わせる")
    ap.add_argument("--list-variants", action="store_true", help="対象プロジェクトのバリアントを表示して終了する")
    ap.add_argument("-y", "--yes", action="store_true", help="確認せずに進める（バリアントは既定のものを使う）")
    ap.add_argument("--args", metavar="TOOL=ARGS", action="append",
                    help="特定のツールに追加で渡す引数。例: --args 'hotspots=--since all'。複数指定可")
    ap.add_argument("--no-report", action="store_true",
                    help="印刷・PDF 向けのレポート（android-report の report.html）を作らない")
    ap.add_argument("--no-compare", action="store_true",
                    help="前回の結果との比較（code-metrics / deprecation-scan / var-to-val / visibility / data-class / hardcoded / nonnull / gson-models の --compare）をしない")
    ap.add_argument("-n", "--dry-run", action="store_true", help="実行するコマンドを表示するだけで、実行しない")
    ap.add_argument("--list-tools", action="store_true", help="実行できるツールの一覧を表示して終了する")
    ap.add_argument("-q", "--quiet", action="store_true", help="進捗の表示を抑制する")
    args = ap.parse_args(argv)

    if args.list_tools:
        for t in TOOLS:
            print("%-18s %s（%s/%s）" % (t["key"], t["label"], t["dir"], t["script"]))
        return 0
    if not args.project:
        ap.error("プロジェクトのルートディレクトリを指定してください")
    project = os.path.abspath(args.project)
    if not os.path.isdir(project):
        print("エラー: ディレクトリが見つかりません: %s" % args.project, file=sys.stderr)
        return 2
    if args.list_variants:
        _, default, lines = find_variants(project, args.exclude)
        for line in lines:
            print(line)
        if default:
            print("既定: %s" % default)
        return 0

    selected = parse_tool_list(args.only, "--only") if args.only else list(TOOL_KEYS)
    skipped = set(parse_tool_list(args.skip, "--skip")) if args.skip else set()
    tools = [t for t in TOOLS if t["key"] in selected and t["key"] not in skipped]
    if not tools:
        print("エラー: 実行するツールがありません", file=sys.stderr)
        return 2
    extra = parse_extra_args(args.args)

    name = safe_name(args.name or os.path.basename(project.rstrip(os.sep)))
    project_dir = os.path.join(os.path.abspath(args.output_root), name)
    now = datetime.datetime.now()
    run_dir = make_run_dir(project_dir, now)
    run_name = os.path.basename(run_dir)
    log = (lambda *a: None) if args.quiet else (lambda *a: print(*a, flush=True))
    interactive = not args.yes and sys.stdin.isatty() and sys.stdout.isatty()
    variant = resolve_variant(args, project, tools, extra, log, interactive)

    context = {"previous": {}, "variant": variant, "variant_explicit": bool(args.variant)}
    if not args.no_compare:
        for t in tools:
            if t.get("compare"):
                prev = find_previous(project_dir, run_name, t["key"], t["compare"])
                if prev:
                    context["previous"][t["key"]] = prev
    git_ok = is_git_work_tree(project)

    log("対象: %s" % project)
    log("出力: %s" % run_dir)
    if variant:
        log("バリアント: %s" % variant)
    if not args.dry_run:
        os.makedirs(run_dir)

    results = []
    start_all = time.time()
    for i, t in enumerate(tools, 1):
        out_dir = os.path.join(run_dir, t["key"])
        entry = {"key": t["key"], "label": t["label"], "main": t["main"], "status": "skipped",
                 "seconds": None, "files": []}
        results.append(entry)
        prefix = "[%d/%d] %-17s" % (i, len(tools), t["key"])
        if t.get("needs_git") and not git_ok:
            entry["note"] = "git リポジトリではないため実行しませんでした。"
            log("%s スキップ（git リポジトリではありません）" % prefix)
            continue
        req = t.get("requires_path")
        if req and not os.path.exists(os.path.join(project, req)):
            entry["note"] = "%s がないため実行しませんでした。" % req.replace(os.sep, "/")
            log("%s スキップ（%s がありません）" % (prefix, req.replace(os.sep, "/")))
            continue
        if t["key"] == "hotspots" and any(r["key"] == "code-metrics" and r["status"] == "ok" for r in results):
            context["metrics_json"] = os.path.join(run_dir, "code-metrics", "code-metrics.json")
        cmd = build_command(t, project, out_dir, args, extra, context)
        entry["command"] = cmd
        entry["variant"] = variant_scope(t, cmd)
        if t.get("compare") and context["previous"].get(t["key"]):
            entry["compare"] = os.path.relpath(context["previous"][t["key"]], run_dir).replace(os.sep, "/")
        if args.dry_run:
            print(" ".join(shlex.quote(c) for c in cmd))
            continue
        os.makedirs(out_dir, exist_ok=True)
        log("%s 実行中..." % prefix)
        code, output, elapsed = run_tool(cmd, out_dir)
        entry["seconds"] = round(elapsed, 2)
        entry["returncode"] = code
        entry["files"] = list_files(out_dir)
        entry["status"] = "ok" if code == 0 else "failed"
        if code == 0:
            if entry.get("compare"):
                entry["note"] = "前回の結果（%s）と比較しました。" % entry["compare"]
            log("%s 成功（%.1f 秒）" % (prefix, elapsed))
        else:
            entry["note"] = tail(output, 5)
            log("%s 失敗（終了コード %d）。詳細: %s" % (prefix, code, os.path.join(out_dir, "run.log")))
            if not args.quiet:
                print("    " + tail(output, 5).replace("\n", "\n    "), flush=True)

    if args.dry_run:
        return 0

    summary = {
        "name": name, "run": run_name, "project": project,
        "started": now.strftime("%Y-%m-%d %H:%M:%S"),
        "variant": variant,
        "seconds": round(time.time() - start_all, 2),
        "tools": results,
    }
    summary_path = os.path.join(run_dir, "summary.json")
    with open(summary_path, "w", encoding="utf-8") as f:
        json.dump(summary, f, ensure_ascii=False, indent=2)
    if not args.no_report:
        log("レポート（android-report）を作成中...")
        summary["report"] = run_report(run_dir, args.no_compare)
        if summary["report"]["status"] == "ok":
            log("レポート: %s" % os.path.join(run_dir, "report.html"))
        else:
            log("レポートの作成に失敗しました。詳細: %s" % os.path.join(run_dir, "report.log"))
        with open(summary_path, "w", encoding="utf-8") as f:
            json.dump(summary, f, ensure_ascii=False, indent=2)
    index = write_index(run_dir, summary)
    failed = [r["key"] for r in results if r["status"] == "failed"]
    if summary.get("report", {}).get("status") == "failed":
        failed.append("report")
    log("")
    log("完了: 成功 %d / 失敗 %d / スキップ %d" % (
        sum(r["status"] == "ok" for r in results), len(failed), sum(r["status"] == "skipped" for r in results)))
    log("一覧: %s" % index)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
