#!/usr/bin/env python3
"""
android-hotspots: Android プロジェクトの git の履歴から、ファイルごとの変更の多さを数え、
コードの複雑さと掛け合わせて「よく変わるのに複雑なファイル（ホットスポット）」を順位付けする。
ローカルで開ける単一 HTML（と CSV / JSON）で出力する。

- Python 3.8+ 標準ライブラリのみで動作（追加インストール不要・ネットワーク通信なし）
- 履歴はローカルの git コマンド（git log / git ls-files）で読むだけで、リポジトリは書き換えない
- ファイルごと: 変更したコミットの数・変更した人の数・変更した行数・不具合修正らしいコミットの数・主な担当者
- ホットスポットのスコア = 変更したコミットの数 × 複雑さ
  - 複雑さは android-code-metrics の --json の出力（--metrics）から取る。
    指定しない場合は、コード行数（空行とコメントだけの行を除いた行数）で代用する
- 一緒に変更されることが多いファイルの組（変更の結合）も出力する
- ファイル名の変更（git mv）をたどり、変更前の名前の履歴も今の名前に合算する

使い方:
    python3 hotspots.py <プロジェクトのルート> [-o 出力.html] [--metrics code-metrics.json]
                        [--since '1 year ago'] [--json 出力.json] [--csv ファイル.csv] ...
"""
import argparse
import csv
import datetime
import fnmatch
import json
import os
import re
import subprocess
import sys
import time
import unicodedata
from collections import Counter, OrderedDict, defaultdict
from itertools import combinations

TOOL_NAME = "android-hotspots"
METRICS_TOOL_NAME = "android-code-metrics"
TOOL_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(TOOL_DIR, os.pardir, "android-common"))
try:
    import android_variants as av
except ImportError:  # pragma: no cover
    raise SystemExit("android-common/android_variants.py が見つかりません。"
                     "android-hotspots と android-common を同じディレクトリに置いてください。")
TEMPLATE_PATH = os.path.join(TOOL_DIR, "template.html")
DATA_MARKER = "/*__HOTSPOTS_DATA__*/null"

DEFAULT_SINCE = "1 year ago"
DEFAULT_EXTS = ["kt", "java"]
# 不具合修正らしいコミットの件名。チームの書き方に合わせて --fix-pattern で変える
DEFAULT_FIX_PATTERN = r"(?i)\b(fix|fixes|fixed|bug|bugfix|hotfix)\b|不具合|バグ|障害"
COMPLEXITY_KINDS = OrderedDict([
    ("sum", "複雑度の合計"),
    ("max", "最大の複雑度"),
    ("lines", "コード行数"),
])
OUTSIDE_SRC_SKIP_DIRS = set(av.OUTSIDE_SRC_SKIP_DIRS) | {"intermediates"}
OUTSIDE_LABEL = "ビルド外"
LANGS = {"kt": "kotlin", "java": "java"}

# git log の出力の区切り（コミットの先頭に RS、項目の間に US を入れる）
RS, US = "\x1e", "\x1f"


# ---------------------------------------------------------------------------
# git の呼び出し（読み取りだけ）
# ---------------------------------------------------------------------------
class GitError(Exception):
    pass


def git(root, args):
    cmd = ["git", "-C", root, "-c", "core.quotepath=false", "-c", "log.showSignature=false",
           "-c", "i18n.logOutputEncoding=UTF-8"] + args
    env = dict(os.environ, LC_ALL="C", GIT_TERMINAL_PROMPT="0", GIT_OPTIONAL_LOCKS="0")
    try:
        p = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env)
    except FileNotFoundError:
        raise GitError("git コマンドが見つかりません。git をインストールして PATH に追加してください")
    if p.returncode != 0:
        msg = p.stderr.decode("utf-8", "replace").strip()
        raise GitError("git %s が失敗しました: %s" % (args[0], msg))
    return p.stdout.decode("utf-8", "replace")


def load_ignore_revs(path):
    """.git-blame-ignore-revs の形式（1 行に 1 つのコミットのハッシュ。# 以降はコメント）。"""
    revs = set()
    with open(path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.split("#", 1)[0].strip()
            if line:
                revs.add(line.lower())
    return revs


def _rev_ignored(sha, ignore_revs):
    """ハッシュは先頭の 7 文字以上の省略形でも指定できる。"""
    if not ignore_revs:
        return False
    return sha in ignore_revs or any(len(r) >= 7 and sha.startswith(r) for r in ignore_revs)


def parse_log(out):
    """git log -z --numstat の出力を、コミットのリストにする（新しい順）。

    各コミット: {"sha", "author", "time", "subject", "changes": [(path, added, deleted, old_path)]}
    old_path はファイル名の変更のときだけ入る（それ以外は None）。
    """
    commits = []
    for rec in out.split(RS)[1:]:
        head, _, rest = rec.partition("\0")
        fields = head.split(US)
        if len(fields) < 4:
            continue
        sha, author, ts, subject = fields[0], fields[1], fields[2], US.join(fields[3:])
        tokens = rest.split("\0")
        changes = []
        i = 0
        while i < len(tokens):
            tok = tokens[i].lstrip("\n")
            i += 1
            if not tok:
                continue
            parts = tok.split("\t", 2)
            if len(parts) < 3:
                continue
            added = int(parts[0]) if parts[0].isdigit() else 0  # バイナリは "-"
            deleted = int(parts[1]) if parts[1].isdigit() else 0
            if parts[2] == "":  # ファイル名の変更: 次の 2 つが変更前と変更後の名前
                if i + 1 >= len(tokens):
                    break
                old, new = tokens[i], tokens[i + 1]
                i += 2
                changes.append((new, added, deleted, old))
            else:
                changes.append((parts[2], added, deleted, None))
        try:
            t = int(ts)
        except ValueError:
            t = 0
        commits.append({"sha": sha, "author": author, "time": t, "subject": subject, "changes": changes})
    return commits


def read_history(root, since, until):
    args = ["log", "--no-merges", "-z", "--numstat", "-M", "--relative", "--no-color",
            "--format=" + RS + "%H" + US + "%aN" + US + "%at" + US + "%s"]
    if since:
        args.append("--since=" + since)
    if until:
        args.append("--until=" + until)
    args += ["--", "."]
    return parse_log(git(root, args))


def tracked_files(root):
    """ルート以下で git が管理している今のファイル（ルートからの相対パス）。"""
    out = git(root, ["ls-files", "-z", "--", "."])
    return [p for p in out.split("\0") if p]


# ---------------------------------------------------------------------------
# ファイルの分類
# ---------------------------------------------------------------------------
def is_generated_path(rel):
    """src/ の外にある build/ などの中のファイル（生成物）か。"""
    parts = rel.split("/")[:-1]
    for p in parts:
        if p == "src":
            return False
        if p in OUTSIDE_SRC_SKIP_DIRS or p.startswith("."):
            return True
    return False


def select_files(tracked, exts, excludes, include_tests, index):
    """対象にするファイル: {path: {"sourceSet", "test", "language", "locs"}}。"""
    suffixes = tuple("." + e.lstrip(".") for e in exts)
    selected = OrderedDict()
    for p in sorted(tracked):
        if not p.endswith(suffixes) or is_generated_path(p):
            continue
        if any(fnmatch.fnmatch(p, pat) for pat in excludes):
            continue
        locs = index.classify_all(p)
        # テストの判定は接頭辞（test / androidTest / testFixtures）。"latest" はテストではない
        test = any(loc.is_test for loc in locs)
        if test and not include_tests:
            continue
        ext = p.rsplit(".", 1)[-1]
        selected[p] = {"sourceSet": locs[0].label, "test": test, "language": LANGS.get(ext, ext), "locs": locs}
    return selected


SET_KINDS = ("main", "test", "androidTest", "testFixtures")


def ctx_of(loc):
    """(モジュールの相対ディレクトリ, ソースセット名)。どのソースセットにも属さなければ "?<名前>"。"""
    return (loc.module, loc.source_set or "?" + (loc.dir_name or ""))


def plan_masks(modules, ctxs, warnings):
    """(バリアントの並び [(名前, フレーバー, ビルドタイプ)], コンテキスト → 含まれるバリアントのビットマスク)。
    Gradle を読めないときは、すべての場所を 1 つの仮のバリアントに含める（従来どおりすべてを数える）。"""
    plans, notes = av.variant_plans(modules)
    for n in notes:
        warnings.append("バリアントの対応を決められません: " + n)
    variants = [(name, flavors, bt) for name, flavors, bt, _ in plans]
    fallback = plans[0][3] is None
    if fallback and ctxs:
        warnings.append("ビルドバリアントを読み取れなかったため、すべての場所のファイルを対象にしました")
    mask = {}
    for ctx in ctxs:
        mrel, name = ctx
        m = 0
        for v, (_, _, _, sets) in enumerate(plans):
            if fallback or (not name.startswith("?") and mrel in sets and any(name in sets[mrel][k] for k in SET_KINDS)):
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


def read_text(path):
    with open(path, "rb") as f:
        raw = f.read()
    for enc in ("utf-8-sig", "cp932", "latin-1"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", "replace")


def count_code_lines(src):
    """空行とコメントだけの行を除いた行数（文字列の中の // や /* は考えない簡易版）。"""
    n = 0
    in_block = False
    for line in src.splitlines():
        s = line.strip()
        code = False
        while s:
            if in_block:
                end = s.find("*/")
                if end < 0:
                    s = ""
                    break
                s = s[end + 2:].strip()
                in_block = False
                continue
            if s.startswith("//"):
                break
            if s.startswith("/*"):
                in_block = True
                s = s[2:]
                continue
            code = True
            # 行の途中から始まるブロックコメントの状態を追う
            idx = s.find("/*")
            line_comment = s.find("//")
            if idx >= 0 and (line_comment < 0 or idx < line_comment):
                rest = s[idx + 2:]
                end = rest.find("*/")
                if end < 0:
                    in_block = True
                    break
                s = rest[end + 2:].strip()
                continue
            break
        if code:
            n += 1
    return n


# ---------------------------------------------------------------------------
# android-code-metrics の JSON
# ---------------------------------------------------------------------------
def load_metrics(path):
    with open(path, "r", encoding="utf-8") as f:
        data = json.load(f)
    if data.get("meta", {}).get("tool") != METRICS_TOOL_NAME:
        raise ValueError("--metrics には、android-code-metrics の --json で出力したファイルを指定してください: %s" % path)
    out = {}
    for f in data.get("files", []):
        out[f["file"]] = {"code": f.get("code", 0), "sum": f.get("sumComplexity", 0),
                          "max": f.get("maxComplexity", 0)}
    return out, data["meta"].get("generated", ""), data["meta"]


# ---------------------------------------------------------------------------
# 集計
# ---------------------------------------------------------------------------
def resolve_renames(commits):
    """新しい順のコミットをたどり、各変更のパスを今の名前に置き換える。

    戻り値: 各コミットの [(今の名前, added, deleted)]（同じコミットで同じファイルは 1 つにまとめる）
    """
    alias = {}

    def current(p):
        seen = set()
        while p in alias and p not in seen:
            seen.add(p)
            p = alias[p]
        return p

    resolved = []
    for c in commits:
        merged = OrderedDict()
        for path, added, deleted, old in c["changes"]:
            cur = current(path)
            if old is not None and old != path:
                alias[old] = cur
            a, d = merged.get(cur, (0, 0))
            merged[cur] = (a + added, d + deleted)
        resolved.append([(p, a, d) for p, (a, d) in merged.items()])
    return resolved


def run_scan(root, since=DEFAULT_SINCE, until=None, exts=None, excludes=(), include_tests=True,
             metrics_path=None, complexity=None, ignore_revs=None, fix_pattern=DEFAULT_FIX_PATTERN,
             max_changeset=30, min_shared=5, min_coupling=30, anonymize=False, verbose=True, variant=None):
    t0 = time.time()
    exts = exts or DEFAULT_EXTS
    root = os.path.abspath(root)
    warnings = []

    top = git(root, ["rev-parse", "--show-toplevel"]).strip()
    try:
        head = git(root, ["rev-parse", "--short", "HEAD"]).strip()
    except GitError:
        raise GitError("コミットがありません（git log で履歴を確認してください）")
    shallow = git(root, ["rev-parse", "--is-shallow-repository"]).strip() == "true"
    if shallow:
        warnings.append("浅いクローン（shallow clone）のため、履歴が途中までしかありません。"
                        "git fetch --unshallow で全体を取得してから実行してください")

    av_modules = av.find_modules(root, list(excludes))
    index = av.SourceSetIndex(root, av_modules)
    if variant:
        av.variant_plans(av_modules, variant)   # 見つからないバリアント名なら VariantError
    selected = select_files(tracked_files(root), exts, list(excludes), include_tests, index)
    ctxs = sorted({ctx_of(loc) for info in selected.values() for loc in info["locs"]},
                  key=lambda c: (c[0] or "", c[1]))
    variants, ctx_mask = plan_masks(av_modules, ctxs, warnings)
    nv = len(variants)
    all_mask = (1 << nv) - 1
    masks = {}
    for p, info in selected.items():
        m = 0
        for loc in info["locs"]:
            m |= ctx_mask[ctx_of(loc)]
        masks[p] = m
    if variant:
        # 「ビルド外」かどうかはすべてのバリアントで決めてから、選んだバリアントに入るファイルだけにする
        sel = [v[0] for v in variants].index(variant)
        selected = OrderedDict((p, info) for p, info in selected.items() if masks[p] >> sel & 1)
        masks = {p: 1 for p in selected}
        variants, nv, all_mask = [variants[sel]], 1, 1
    if verbose:
        print("対象ファイル: %d 件" % len(selected), file=sys.stderr)

    # 複雑さ
    metrics, metrics_generated = (None, "")
    if metrics_path:
        metrics, metrics_generated, metrics_meta = load_metrics(metrics_path)
        if "variants" in metrics_meta and metrics_meta.get("variant") != variant:
            warnings.append("--metrics の JSON は、解析したバリアントが今回と違います（--metrics: %s / 今回: %s）。"
                            "同じ --variant で作った JSON を指定してください"
                            % (metrics_meta.get("variant") or "すべて", variant or "すべて"))
    if complexity is None:
        complexity = "sum" if metrics is not None else "lines"
    if complexity != "lines" and metrics is None:
        raise ValueError("--complexity %s には --metrics が必要です" % complexity)

    commits = read_history(root, since, until)
    if verbose:
        print("コミット: %d 件を読みました" % len(commits), file=sys.stderr)
    ignore_revs = {r.lower() for r in (ignore_revs or ())}
    fix_re = re.compile(fix_pattern) if fix_pattern else None
    resolved = resolve_renames(commits)

    authors = []
    author_index = {}
    commit_rows = []   # HTML 用: [time, author, subject, fix]
    file_changes = defaultdict(list)  # path -> [(commit_index, added, deleted)]
    ignored = 0
    coupling_commits = []
    bulk = 0
    for c, changes in zip(commits, resolved):
        if _rev_ignored(c["sha"].lower(), ignore_revs):
            ignored += 1
            continue
        targets = [(p, a, d) for p, a, d in changes if p in selected]
        if not targets:
            continue
        name = c["author"]
        if name not in author_index:
            author_index[name] = len(authors)
            authors.append(name)
        ci = len(commit_rows)
        fix = bool(fix_re.search(c["subject"])) if fix_re else False
        commit_rows.append([c["time"], author_index[name], c["subject"], int(fix), c["sha"][:10]])
        for p, a, d in targets:
            file_changes[p].append((ci, a, d))
        if len(changes) > max_changeset:
            bulk += 1
        elif len(targets) >= 2:
            coupling_commits.append(sorted(p for p, _, _ in targets))
    if ignored:
        warnings.append("--ignore-revs-file のコミット %d 件を除きました" % ignored)
    if anonymize:
        # コミットの多い順に「開発者 1」「開発者 2」…と名前を付ける
        cnt = Counter(r[1] for r in commit_rows)
        order = sorted(range(len(authors)), key=lambda i: (-cnt[i], authors[i]))
        renamed = [""] * len(authors)
        for rank, i in enumerate(order, 1):
            renamed[i] = "開発者 %d" % rank
        authors = renamed

    modules = sorted({module_name(av_modules, info["locs"][0].module, root) for info in selected.values()})
    module_index = {m: i for i, m in enumerate(modules)}

    files = []
    missing_metrics = 0
    for p, info in selected.items():
        code = None
        cx = None
        m = metrics.get(p) if metrics is not None else None
        if metrics is not None and m is None:
            missing_metrics += 1
        if m is not None:
            code = m["code"]
            cx = m[complexity] if complexity != "lines" else m["code"]
        if code is None:
            try:
                code = count_code_lines(read_text(os.path.join(root, p)))
            except OSError:
                code = 0
            if complexity == "lines":
                cx = code
        ch = file_changes.get(p, [])
        revs = len(ch)
        ac = Counter(commit_rows[ci][1] for ci, _, _ in ch)
        main_author, main_count = (ac.most_common(1)[0] if ac else (None, 0))
        times = [commit_rows[ci][0] for ci, _, _ in ch]
        files.append(OrderedDict([
            ("path", p), ("module", module_index[module_name(av_modules, info["locs"][0].module, root)]),
            ("sourceSet", info["sourceSet"]), ("test", info["test"]), ("language", info["language"]),
            ("code", code), ("complexity", cx),
            ("revisions", revs), ("authors", len(ac)),
            ("added", sum(a for _, a, _ in ch)), ("deleted", sum(d for _, _, d in ch)),
            ("fixes", sum(commit_rows[ci][3] for ci, _, _ in ch)),
            ("mainAuthor", main_author), ("mainAuthorShare", round(main_count * 100.0 / revs, 1) if revs else 0),
            ("firstChange", min(times) if times else None), ("lastChange", max(times) if times else None),
            ("score", revs * (cx or 0)),
            ("changes", [[ci, a, d] for ci, a, d in ch]),
            ("in", mask_list(masks[p], all_mask, nv)), ("inLabel", mask_label(masks[p], all_mask, variants)),
            ("outside", not masks[p]),
        ]))
    if missing_metrics:
        warnings.append("--metrics の JSON にないファイルが %d 件あります（--metrics を作ったときのルートや"
                        "除外の設定が違う可能性があります）。これらのファイルの複雑さは空欄にし、スコアは 0 にします"
                        % missing_metrics)

    outside = sorted({"%s/%s" % (modules[f["module"]], f["sourceSet"]) for f in files if f["outside"]})
    if outside:
        warnings.append("どのバリアントにも入らない場所のファイルは「%s」として、順位の最後に回しました: %s"
                        % (OUTSIDE_LABEL, ", ".join(outside)))

    # スコアの順位と、最大値を 100 とした値。ビルド外のファイルは、ビルドに入るファイルの後ろに並べる
    max_score = max([f["score"] for f in files if not f["outside"]] or [0]) or 1
    order = sorted(range(len(files)), key=lambda i: (files[i]["outside"], -files[i]["score"],
                                                     -files[i]["revisions"], files[i]["path"]))
    for rank, i in enumerate(order, 1):
        files[i]["rank"] = rank
        files[i]["scoreNorm"] = round(files[i]["score"] * 100.0 / max_score, 1)

    couplings = compute_couplings(files, coupling_commits, min_shared, min_coupling, masks)

    data = {
        "meta": OrderedDict([
            ("tool", TOOL_NAME),
            ("title", os.path.basename(root.rstrip(os.sep)) or root),
            ("generated", datetime.datetime.now().strftime("%Y-%m-%d %H:%M")),
            ("head", head),
            ("gitRoot", os.path.basename(top)),
            ("since", since or ""), ("until", until or ""),
            ("extensions", list(exts)), ("includeTests", include_tests), ("excludes", list(excludes)),
            ("complexity", complexity), ("complexityLabel", COMPLEXITY_KINDS[complexity]),
            ("metrics", os.path.basename(metrics_path) if metrics_path else ""),
            ("metricsGenerated", metrics_generated),
            ("fixPattern", fix_pattern or ""),
            ("maxChangeset", max_changeset), ("minShared", min_shared), ("minCoupling", min_coupling),
            ("commitsRead", len(commits)), ("commits", len(commit_rows)), ("bulkCommits", bulk),
            ("anonymized", anonymize),
            ("elapsed", round(time.time() - t0, 2)),
            ("warnings", warnings),
            ("variants", [v[0] for v in variants]),
            ("variant", variant),
            ("outsideFiles", sum(1 for f in files if f["outside"])),
        ]),
        "modules": modules,
        "authors": authors,
        "commits": commit_rows,
        "files": files,
        "couplings": couplings,
    }
    if verbose:
        print("集計しました (%.1f 秒)" % (time.time() - t0), file=sys.stderr)
    return data


def compute_couplings(files, coupling_commits, min_shared, min_coupling, masks=None):
    """一緒に変更されたコミットの数（shared）と、結合度 = shared / 2 つのファイルの変更の数の平均 × 100。
    coexist は 2 つのファイルが同じバリアントに入るか（free と paid の同じ名前のファイルの組なら False）。"""
    index = {f["path"]: i for i, f in enumerate(files)}
    shared = Counter()
    for paths in coupling_commits:
        for a, b in combinations(paths, 2):
            shared[(a, b)] += 1
    out = []
    for (a, b), n in shared.items():
        if n < min_shared:
            continue
        fa, fb = files[index[a]], files[index[b]]
        degree = n * 200.0 / (fa["revisions"] + fb["revisions"])
        if degree < min_coupling:
            continue
        out.append(OrderedDict([
            ("a", index[a]), ("b", index[b]), ("shared", n), ("degree", round(degree, 1)),
            ("sameModule", fa["module"] == fb["module"]),
            ("withTest", fa["test"] != fb["test"]),
            ("coexist", bool(masks[a] & masks[b]) if masks is not None else True),
            ("outside", fa.get("outside", False) or fb.get("outside", False)),
        ]))
    out.sort(key=lambda c: (-c["degree"], -c["shared"], files[c["a"]]["path"], files[c["b"]]["path"]))
    return out


# ---------------------------------------------------------------------------
# 出力
# ---------------------------------------------------------------------------
def fmt_date(t):
    return datetime.datetime.fromtimestamp(t).strftime("%Y-%m-%d") if t else ""


def readable_files(data):
    modules, authors = data["modules"], data["authors"]
    names = data["meta"]["variants"]
    for f in sorted(data["files"], key=lambda f: f["rank"]):
        yield OrderedDict([
            ("rank", f["rank"]), ("score", f["score"]), ("scoreNorm", f["scoreNorm"]),
            ("module", modules[f["module"]]), ("sourceSet", f["sourceSet"]), ("language", f["language"]),
            ("file", f["path"]), ("revisions", f["revisions"]),
            ("complexity", "" if f["complexity"] is None else f["complexity"]), ("code", f["code"]),
            ("authors", f["authors"]), ("mainAuthor", "" if f["mainAuthor"] is None else authors[f["mainAuthor"]]),
            ("mainAuthorShare", f["mainAuthorShare"]), ("added", f["added"]), ("deleted", f["deleted"]),
            ("fixes", f["fixes"]), ("firstChange", fmt_date(f["firstChange"])),
            ("lastChange", fmt_date(f["lastChange"])), ("variants", f["inLabel"]),
            ("in", None if f["in"] is None else [names[i] for i in f["in"]]),
        ])


def readable_couplings(data):
    files, modules = data["files"], data["modules"]
    for c in data["couplings"]:
        fa, fb = files[c["a"]], files[c["b"]]
        yield OrderedDict([
            ("fileA", fa["path"]), ("fileB", fb["path"]),
            ("moduleA", modules[fa["module"]]), ("moduleB", modules[fb["module"]]),
            ("shared", c["shared"]), ("degree", c["degree"]),
            ("revisionsA", fa["revisions"]), ("revisionsB", fb["revisions"]),
            ("sameModule", int(c["sameModule"])), ("withTest", int(c["withTest"])),
            ("coexist", int(c["coexist"])), ("outside", int(c["outside"])),
        ])


def write_csv(rows, out_path):
    rows = [OrderedDict((k, v) for k, v in r.items() if k != "in") for r in rows]
    with open(out_path, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        if rows:
            w.writerow(list(rows[0].keys()))
        for r in rows:
            w.writerow(list(r.values()))


def write_json(data, out_path):
    out = OrderedDict([
        ("meta", data["meta"]),
        ("modules", data["modules"]),
        ("files", list(readable_files(data))),
        ("couplings", list(readable_couplings(data))),
    ])
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)


def html_data(data):
    """HTML に埋め込む、キーを短くしたデータ。"""
    files = [{"p": f["path"], "m": f["module"], "s": f["sourceSet"], "t": f["test"],
              "k": "kt" if f["language"] == "kotlin" else f["language"], "c": f["code"], "x": f["complexity"],
              "r": f["revisions"], "au": f["authors"], "ad": f["added"], "de": f["deleted"], "fx": f["fixes"],
              "ma": f["mainAuthor"], "ms": f["mainAuthorShare"], "sc": f["score"], "sn": f["scoreNorm"],
              "rk": f["rank"], "ch": f["changes"], "v": f["in"], "vl": f["inLabel"]} for f in data["files"]]
    cps = [[c["a"], c["b"], c["shared"], c["degree"], int(c["sameModule"]), int(c["withTest"]), int(c["coexist"])]
           for c in data["couplings"]]
    return {"meta": data["meta"], "modules": data["modules"], "authors": data["authors"],
            "commits": data["commits"], "files": files, "couplings": cps}


def write_html(data, out_path):
    with open(TEMPLATE_PATH, "r", encoding="utf-8") as f:
        tpl = f.read()
    payload = json.dumps(html_data(data), ensure_ascii=False, separators=(",", ":"))
    payload = payload.replace("</", "<\\/").replace("<!--", "<\\!--")
    payload = payload.replace("\u2028", "\\u2028").replace("\u2029", "\\u2029")
    if DATA_MARKER not in tpl:
        raise RuntimeError("template.html にデータの埋め込み位置がありません")
    with open(out_path, "w", encoding="utf-8") as f:
        f.write(tpl.replace(DATA_MARKER, payload, 1))


def _width(text):
    return sum(2 if unicodedata.east_asian_width(ch) in "WF" else 1 for ch in text)


def print_summary(data, top_n=20, out=None):
    out = out or sys.stderr
    m = data["meta"]
    files = data["files"]
    changed = [f for f in files if f["revisions"]]
    period = m["since"] or "最初"
    if m["until"]:
        period += " 〜 " + m["until"]
    else:
        period += " 〜 今"
    print("", file=out)
    print("== 履歴（%s） ==" % period, file=out)
    print("  コミット: %d 件 / 変更されたファイル: %d / %d 件 / 変更した人: %d 人" % (
        m["commits"], len(changed), len(files), len({c[1] for c in data["commits"]})), file=out)
    print("  複雑さ: %s%s" % (m["complexityLabel"], "（%s）" % m["metrics"] if m["metrics"] else
                             "（--metrics を指定すると、複雑度で順位付けできます）"), file=out)
    if m.get("variant"):
        print("  バリアント: %s（このバリアントに入るファイルだけ）" % m["variant"], file=out)
    for w in m["warnings"]:
        print("  注意: " + w, file=out)
    ranked = [f for f in sorted(files, key=lambda f: f["rank"]) if f["score"] > 0 and not f["outside"]][:top_n]
    print("", file=out)
    print("== ホットスポット 上位 %d 件（スコア = 変更したコミットの数 × %s） ==" % (len(ranked), m["complexityLabel"]),
          file=out)
    if not ranked:
        print("  （期間内に変更されたファイルがありません）", file=out)
        return
    print("  %4s %6s %6s %7s %4s  %s" % ("順位", "スコア", "変更", "複雑さ", "人数", "ファイル"), file=out)
    for f in ranked:
        print("  %6d %8.1f %8d %10s %6d  %s%s" % (f["rank"], f["scoreNorm"], f["revisions"],
                                                f["complexity"], f["authors"], f["path"],
                                                "  [%s]" % f["inLabel"] if f["inLabel"] else ""), file=out)
    out_changed = [f for f in files if f["outside"] and f["revisions"]]
    if out_changed:
        print("  ※ %sのファイルの変更（%d ファイル）は順位の最後に回しています（HTML・CSV で確認できます）"
              % (OUTSIDE_LABEL, len(out_changed)), file=out)
    cps = [c for c in data["couplings"] if not c["withTest"] and not c["outside"]][:10]
    if cps:
        print("", file=out)
        print("== 一緒に変更されることが多いファイル 上位 %d 組（テストとの組を除く） ==" % len(cps), file=out)
        for c in cps:
            print("  %5.1f%% %4d 回  %s  ⇔  %s%s" % (c["degree"], c["shared"], files[c["a"]]["path"],
                                                     files[c["b"]]["path"],
                                                     "" if c["coexist"] else "  [別のバリアント]"), file=out)


def positive_int(s):
    v = int(s)
    if v < 0:
        raise argparse.ArgumentTypeError("0 以上の整数を指定してください")
    return v


def main(argv=None):
    ap = argparse.ArgumentParser(
        description="git の履歴の変更の多さとコードの複雑さから、ホットスポット（よく変わるのに複雑なファイル）を"
                    "順位付けし、HTML / CSV / JSON で出力します。")
    ap.add_argument("project", help="Android プロジェクトのルートディレクトリ（git リポジトリの中）")
    ap.add_argument("-o", "--output", default="hotspots.html", help="出力 HTML（既定: hotspots.html）")
    ap.add_argument("--metrics", metavar="JSON",
                    help="android-code-metrics の --json の出力。指定すると複雑度で順位付けします")
    ap.add_argument("--complexity", choices=list(COMPLEXITY_KINDS),
                    help="スコアに使う複雑さ: sum=複雑度の合計, max=最大の複雑度, lines=コード行数"
                         "（既定: --metrics があれば sum、なければ lines）")
    ap.add_argument("--since", default=DEFAULT_SINCE,
                    help="この日時より後のコミットを数える。git log --since と同じ書き方"
                         "（例: '2025-01-01', '6 months ago'）。all で全期間（既定: '%s'）" % DEFAULT_SINCE)
    ap.add_argument("--until", help="この日時より前のコミットを数える（git log --until と同じ書き方）")
    ap.add_argument("--ext", action="append", metavar="EXT",
                    help="対象にする拡張子。複数指定できます（既定: kt と java）")
    ap.add_argument("--exclude", action="append", default=[], metavar="GLOB",
                    help="除外するパス（ルートからの相対, glob）。複数指定可。例: '*/legacy/*'")
    ap.add_argument("--exclude-tests", action="store_true",
                    help="src/test, src/androidTest などテスト用のソースセットを除外する")
    ap.add_argument("--variant", metavar="NAME",
                    help="このビルドバリアント（例: freeDebug）に入るファイルだけを順位付けする。"
                         "既定はすべてのソースセットのファイルを対象にし、どのバリアントに入るかを付ける")
    ap.add_argument("--list-variants", action="store_true", help="ビルドバリアントの一覧を表示して終了する")
    ap.add_argument("--ignore-revs-file", metavar="PATH",
                    help="数えないコミットの一覧（.git-blame-ignore-revs の形式）。一括の整形などのコミットを除く")
    ap.add_argument("--fix-pattern", default=DEFAULT_FIX_PATTERN, metavar="REGEX",
                    help="不具合修正のコミットとみなす件名の正規表現。空文字で数えない（既定: %s）"
                    % DEFAULT_FIX_PATTERN.replace("%", "%%"))
    ap.add_argument("--max-changeset", type=positive_int, default=30, metavar="N",
                    help="変更の結合を数えるとき、これより多くのファイルを変更したコミットを除く（既定: 30）")
    ap.add_argument("--min-shared", type=positive_int, default=5, metavar="N",
                    help="変更の結合に出す、一緒に変更されたコミットの数の下限（既定: 5）")
    ap.add_argument("--min-coupling", type=positive_int, default=30, metavar="PCT",
                    help="変更の結合に出す、結合度（%%）の下限（既定: 30）")
    ap.add_argument("--anonymize-authors", action="store_true",
                    help="変更した人の名前を「開発者 1」「開発者 2」…に置き換える")
    ap.add_argument("--json", metavar="PATH", help="結果を JSON でも出力する場合のパス")
    ap.add_argument("--csv", metavar="PATH", help="ファイルごとの結果を CSV でも出力する場合のパス")
    ap.add_argument("--csv-coupling", metavar="PATH", help="変更の結合を CSV でも出力する場合のパス")
    ap.add_argument("--top", type=positive_int, default=20, metavar="N",
                    help="ターミナルに表示するホットスポットの件数（既定: 20）")
    ap.add_argument("--title", help="HTML に表示するタイトル（既定: ルートディレクトリ名）")
    ap.add_argument("-q", "--quiet", action="store_true", help="進捗とサマリーの表示を抑制する")
    args = ap.parse_args(argv)

    if not os.path.isdir(args.project):
        ap.error("ディレクトリが見つかりません: %s" % args.project)
    if args.list_variants:
        lines = av.describe_variants(av.find_modules(args.project, args.exclude))
        print("\n".join(lines) if lines else "ビルドバリアントが見つかりません（Gradle の android { } を読み取れません）")
        return 0
    since = "" if args.since.strip().lower() == "all" else args.since
    if args.fix_pattern:
        try:
            re.compile(args.fix_pattern)
        except re.error as e:
            ap.error("--fix-pattern の正規表現が正しくありません: %s" % e)
    ignore_revs = None
    if args.ignore_revs_file:
        try:
            ignore_revs = load_ignore_revs(args.ignore_revs_file)
        except OSError as e:
            ap.error("--ignore-revs-file を読み込めません: %s" % e)

    try:
        data = run_scan(args.project, since=since, until=args.until, exts=args.ext, excludes=args.exclude,
                        include_tests=not args.exclude_tests, metrics_path=args.metrics,
                        complexity=args.complexity, ignore_revs=ignore_revs, fix_pattern=args.fix_pattern,
                        max_changeset=args.max_changeset, min_shared=args.min_shared,
                        min_coupling=args.min_coupling, anonymize=args.anonymize_authors,
                        verbose=not args.quiet, variant=args.variant)
    except av.VariantError as e:
        print("エラー: %s" % e, file=sys.stderr)
        return 2
    except GitError as e:
        print("エラー: %s" % e, file=sys.stderr)
        return 1
    except (OSError, ValueError, KeyError) as e:
        print("エラー: %s" % e, file=sys.stderr)
        return 1
    if args.title:
        data["meta"]["title"] = args.title

    write_html(data, args.output)
    outputs = [("HTML", args.output)]
    if args.json:
        write_json(data, args.json)
        outputs.append(("JSON", args.json))
    if args.csv:
        write_csv(readable_files(data), args.csv)
        outputs.append(("CSV（ファイル）", args.csv))
    if args.csv_coupling:
        write_csv(readable_couplings(data), args.csv_coupling)
        outputs.append(("CSV（変更の結合）", args.csv_coupling))
    if not args.quiet:
        print_summary(data, args.top)
        print("", file=sys.stderr)
        for label, path in outputs:
            print("%s を出力しました: %s" % (label, os.path.abspath(path)), file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
