#!/usr/bin/env python3
"""
android-dev-speed: git の履歴から、開発の速さに関する指標の推移（月ごと・週ごと）をチーム単位で集計し、
ローカルで開ける単一 HTML（と CSV / JSON）で出力する。

- Python 3.8+ 標準ライブラリのみで動作（追加インストール不要・ネットワーク通信なし）
- 履歴はローカルの git コマンド（git log など）で読むだけで、リポジトリは書き換えない
- 活動の量: コミット・変更行数・変更したファイル・活動した人数・ブランチへの取り込み（マージ / 直接のコミット）
- 速さ: 最初のコミットからマージまでの日数、コミットからリリース（タグ）までの日数、リリースの回数
- 手戻り: 不具合修正らしいコミットと revert の割合
- 個人別の数値・名前は出力しない（出すのは期間ごとの人数だけ）。点数や順位も付けない

使い方:
    python3 dev_speed.py <プロジェクトのルート> [-o 出力.html] [--branch develop] [--since 2025-01-01]
                         [--unit month|week] [--json 出力.json] [--csv 期間ごと.csv] ...
"""
import argparse
import csv
import datetime
import fnmatch
import json
import math
import os
import re
import subprocess
import sys
import time
from collections import OrderedDict

TOOL_NAME = "android-dev-speed"
TOOL_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(TOOL_DIR, os.pardir, "android-common"))
try:
    import android_variants as av
except ImportError:  # pragma: no cover
    raise SystemExit("android-common/android_variants.py が見つかりません。"
                     "android-dev-speed と android-common を同じディレクトリに置いてください。")
TEMPLATE_PATH = os.path.join(TOOL_DIR, "template.html")
DATA_MARKER = "/*__DEV_SPEED_DATA__*/null"

DAY = 86400.0
DEFAULT_MONTHS = 12
DEFAULT_EXTS = ["kt", "java", "xml", "kts", "gradle"]
# 不具合修正らしいコミットの件名（android-hotspots の既定と同じ）
DEFAULT_FIX_PATTERN = r"(?i)\b(fix|fixes|fixed|bug|bugfix|hotfix)\b|不具合|バグ|障害"
REVERT_RE = re.compile(r"^Revert\b", re.I)
# バージョン番号の形のタグ（1.2.3 / v1.2 / release-1.2.3 / app/v1.2.3 / v1.2.3+45 / v1.2.3-45）。-rc1・-beta などは含めない
DEFAULT_TAG_PATTERN = r"^(?:.*[^0-9A-Za-z.])?[vV]?\d+(?:\.\d+)+(?:[+_-]\d+)?$"
# 作業用ではない、長く続くブランチ。ここからのマージは同期やリリースの作業とみなし、マージの件数と日数に含めない
DEFAULT_LONG_BRANCH_PATTERN = r"^(main|master|develop|development|trunk|release([/_-].*)?)$"
UNITS = OrderedDict([("month", "月"), ("week", "週")])
WINDOW = {"month": 3, "week": 4}      # 要約で比べる、直近の期間の数
HISTOGRAM = [("1 日未満", 1), ("1〜3 日", 3), ("3〜7 日", 7), ("7〜14 日", 14), ("14〜30 日", 30), ("30 日以上", None)]
OUTSIDE_SRC_SKIP_DIRS = set(av.OUTSIDE_SRC_SKIP_DIRS) | {"intermediates"}

RS, US = "\x1e", "\x1f"


class GitError(Exception):
    """git の実行の失敗（終了コード 1）。"""


class UsageError(Exception):
    """指定の誤り（終了コード 2）。"""


# ---------------------------------------------------------------------------
# git の呼び出し（読み取りだけ）
# ---------------------------------------------------------------------------
def git(root, args, stdin=None):
    cmd = ["git", "-C", root, "-c", "core.quotepath=false", "-c", "log.showSignature=false",
           "-c", "i18n.logOutputEncoding=UTF-8"] + args
    # GIT_NO_LAZY_FETCH: 部分クローンで足りないオブジェクトを取りに行かせない（通信しないため）
    env = dict(os.environ, LC_ALL="C", GIT_TERMINAL_PROMPT="0", GIT_OPTIONAL_LOCKS="0", GIT_NO_LAZY_FETCH="1")
    try:
        p = subprocess.run(cmd, input=(stdin or "").encode("utf-8"),
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env)
    except FileNotFoundError:
        raise GitError("git コマンドが見つかりません。git をインストールして PATH に追加してください")
    if p.returncode != 0:
        raise GitError("git %s が失敗しました: %s" % (args[0], p.stderr.decode("utf-8", "replace").strip()))
    return p.stdout.decode("utf-8", "replace")


def resolve_branch(root, branch):
    """(表示する名前, コミットのハッシュ)。"""
    ref = branch or "HEAD"
    if ref.startswith("-"):
        raise UsageError("--branch の指定が正しくありません: %s" % ref)
    try:
        sha = git(root, ["rev-parse", "--verify", "--quiet", ref + "^{commit}"]).strip()
    except GitError:
        if branch:
            raise UsageError("ブランチが見つかりません: %s（git branch -a で確認してください）" % branch)
        raise GitError("コミットがありません（git log で履歴を確認してください）")
    if branch:
        return branch, sha
    name = git(root, ["rev-parse", "--abbrev-ref", "HEAD"]).strip()
    return name, sha


def read_tags(root, tag_re):
    """リリースとみなすタグ [{"names", "sha", "time"}]（古い順）と、形が合わないタグの数。

    日時は、注釈付きタグはタグを付けた日時、軽量タグはコミットの日時（git の creatordate）。
    同じコミットに付いた複数のタグは、1 回のリリースにまとめる。
    """
    out = git(root, ["for-each-ref", "refs/tags", "--format=%(refname:strip=2)" + US + "%(objectname)" + US
                     + "%(*objectname)" + US + "%(objecttype)" + US + "%(*objecttype)" + US + "%(creatordate:unix)"])
    by_sha, other = OrderedDict(), 0
    for line in out.split("\n"):
        if not line:
            continue
        name, obj, peeled, otype, ptype, ts = line.split(US)
        if (ptype or otype) != "commit" or not ts.strip().isdigit():
            continue
        if not tag_re.search(name):
            other += 1
            continue
        t = by_sha.setdefault(peeled or obj, {"names": [], "sha": peeled or obj, "time": int(ts)})
        t["names"].append(name)
        t["time"] = min(t["time"], int(ts))
    return list(by_sha.values()), other


def read_graph(root, tips):
    """tips からたどれるすべてのコミット: {sha: {"parents", "at", "ct", "author", "subject"}}。"""
    fmt = US.join(["%H", "%P", "%at", "%ct", "%aN", "%s"])
    out = git(root, ["log", "--stdin", "--no-color", "--format=" + fmt], "\n".join(tips) + "\n")
    graph = {}
    for line in out.split("\n"):
        f = line.split(US, 5)
        if len(f) < 6:
            continue
        graph[f[0]] = {"parents": f[1].split(), "at": _int(f[2]), "ct": _int(f[3]), "author": f[4], "subject": f[5]}
    return graph


def _int(s):
    try:
        return int(s)
    except ValueError:
        return 0


def read_changes(root, shas):
    """{sha: [(ルートからの相対パス, 追加, 削除)]}。ルートの外の変更は入らない。"""
    if not shas:
        return {}
    out = git(root, ["log", "--stdin", "--no-walk=unsorted", "-z", "--numstat", "-M", "--relative", "--no-color",
                     "--no-ext-diff", "--no-textconv", "--format=" + RS + "%H"], "\n".join(shas) + "\n")
    result = {}
    for rec in out.split(RS)[1:]:
        tokens = rec.split("\0")
        changes = result.setdefault(tokens[0].strip(), [])
        i = 1
        while i < len(tokens):
            parts = tokens[i].lstrip("\n").split("\t", 2)
            i += 1
            if len(parts) < 3:
                continue
            path = parts[2]
            if path == "":      # ファイル名の変更: 次の 2 つが変更前と変更後の名前
                if i + 1 >= len(tokens):
                    break
                path = tokens[i + 1]
                i += 2
            changes.append((path, int(parts[0]) if parts[0].isdigit() else 0,    # バイナリは "-"
                            int(parts[1]) if parts[1].isdigit() else 0))
    return result


def load_ignore_revs(path):
    """.git-blame-ignore-revs の形式（1 行に 1 つのコミットのハッシュ。# 以降はコメント）。"""
    revs = set()
    with open(path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.split("#", 1)[0].strip().lower()
            if line:
                revs.add(line)
    return revs


# ---------------------------------------------------------------------------
# 期間
# ---------------------------------------------------------------------------
DATE_RE = re.compile(r"^\d{4}-\d{1,2}-\d{1,2}$")


def midnight(d):
    """その日の 0 時（このコンピューターのタイムゾーン）の UNIX 時刻。"""
    return int(time.mktime((d.year, d.month, d.day, 0, 0, 0, 0, 0, -1)))


def local_date(t):
    return datetime.datetime.fromtimestamp(t).date()


def parse_when(root, value, option):
    """git と同じ書き方の日時を UNIX 時刻にする。日付だけなら、--since はその日の 0 時、--until はその日の終わり。"""
    if DATE_RE.match(value):
        try:
            d = datetime.date(*map(int, value.split("-")))
        except ValueError:
            raise UsageError("%s の日付が正しくありません: %s" % (option, value))
        return midnight(d if option == "--since" else d + datetime.timedelta(days=1))
    out = git(root, ["rev-parse", "--since=" + value]).strip()     # "--max-age=<UNIX 時刻>"
    return int(out.rsplit("=", 1)[1])


def month_start(d, back=0):
    n = d.year * 12 + d.month - 1 - back
    return datetime.date(n // 12, n % 12 + 1, 1)


def make_periods(unit, since, until):
    """since 以上 until 未満を覆う期間の並び。端が切れている期間は partial にする。"""
    d = local_date(since)
    d = month_start(d) if unit == "month" else d - datetime.timedelta(days=d.weekday())
    periods = []
    while midnight(d) < until:
        nxt = month_start(d, -1) if unit == "month" else d + datetime.timedelta(days=7)
        periods.append({"key": d.strftime("%Y-%m") if unit == "month" else d.isoformat(),
                        "start": midnight(d), "end": midnight(nxt),
                        "partial": midnight(d) < since or midnight(nxt) > until})
        d = nxt
    return periods


# ---------------------------------------------------------------------------
# 履歴のたどり方
# ---------------------------------------------------------------------------
def walk_new(graph, tips, seen):
    """tips からたどれるコミットのうち seen にないもの。seen にも足す。"""
    new, stack = [], [t for t in tips if t in graph]
    while stack:
        s = stack.pop()
        if s in seen:
            continue
        seen.add(s)
        new.append(s)
        stack.extend(p for p in graph[s]["parents"] if p in graph and p not in seen)
    return new


SOURCE_BRANCH_RES = [
    re.compile(r"^Merge pull request #\d+ from [^/\s]+/(\S+)"),                 # GitHub（所有者を除く）
    re.compile(r"^Merged in (\S+) \(pull request"),                             # Bitbucket
    re.compile(r"^Merge (?:remote-tracking )?branch '(?:(?:refs/remotes/)?origin/)?([^']+)'"),    # git・GitLab
]


def source_branch(subject):
    """マージコミットの件名から、取り込んだブランチの名前を読む（分からなければ None）。"""
    for r in SOURCE_BRANCH_RES:
        m = r.match(subject)
        if m:
            return m.group(1)
    return None


def first_parent_steps(graph, tip):
    """ブランチの本流（最初の親だけをたどった並び）を古い順に見る。

    戻り値: [(sha, マージで新しく入ったコミットのリスト。マージでなければ None)]
    マージで入ったコミットは「マージ^1..マージ^2」と同じ（それまでの本流からたどれないもの）。
    """
    chain, s, visited = [], tip, set()
    while s in graph and s not in visited:
        visited.add(s)
        chain.append(s)
        s = graph[s]["parents"][0] if graph[s]["parents"] else None
    seen, steps = set(), []
    for s in reversed(chain):
        others = graph[s]["parents"][1:]
        side = walk_new(graph, others, seen) if others else None
        seen.add(s)
        steps.append((s, side))
    return steps


def assign_releases(graph, tags):
    """古い順に、それぞれのタグで初めて入ったコミットを割り当てる。最初のタグは比べる相手がないので None。"""
    order = sorted((t for t in tags if t["sha"] in graph), key=lambda t: (t["time"], graph[t["sha"]]["ct"], t["names"]))
    seen = set()
    for i, t in enumerate(order):
        new = walk_new(graph, [t["sha"]], seen)
        t["new"] = new if i else None
    return order


# ---------------------------------------------------------------------------
# 集計
# ---------------------------------------------------------------------------
def percentile(values, q):
    """線形補間の分位点。"""
    if not values:
        return None
    v = sorted(values)
    pos = (len(v) - 1) * q
    lo = int(math.floor(pos))
    hi = min(lo + 1, len(v) - 1)
    return v[lo] + (v[hi] - v[lo]) * (pos - lo)


def stat(values):
    r = lambda x: None if x is None else round(x, 2)
    return {"n": len(values), "median": r(percentile(values, .5)), "p75": r(percentile(values, .75))}


def aggregate(events, start, end):
    """start 以上 end 未満の指標。中央値は、期間ごとの中央値からではなく元の値から求める。"""
    inside = lambda rows: [r for r in rows if start <= r["t"] < end]
    commits, merges = inside(events["commits"]), inside(events["merges"])
    direct, releases = inside(events["direct"]), inside(events["releases"])
    files, authors = set(), set()
    for c in commits:
        files.update(c["files"])
        authors.add(c["author"])
    n = len(commits)
    fixes, reverts = sum(c["fix"] for c in commits), sum(c["revert"] for c in commits)
    rate = lambda x: round(100.0 * x / n, 1) if n else None
    return OrderedDict([
        ("commits", n), ("added", sum(c["added"] for c in commits)), ("deleted", sum(c["deleted"] for c in commits)),
        ("files", len(files)), ("authors", len(authors)),
        ("merges", len(merges)), ("direct", len(direct)), ("mergeDays", stat([m["days"] for m in merges])),
        ("releases", len(releases)), ("releaseDays", stat([d for r in releases for d in r["days"]])),
        ("fixes", fixes), ("fixRate", rate(fixes)), ("reverts", reverts), ("revertRate", rate(reverts)),
    ])


def build_unit(unit, events, since, until):
    periods = make_periods(unit, since, until)
    rows = []
    for p in periods:
        lo, hi = max(p["start"], since), min(p["end"], until)
        row = OrderedDict([("key", p["key"]), ("start", fmt_date(p["start"])),
                           ("end", fmt_date(p["end"] - 1)), ("partial", p["partial"])])
        row.update(aggregate(events, lo, hi))
        rows.append(row)
    # 途中の期間を除いた直近 n 期間と、その前の n 期間
    full, n = [p for p in periods if not p["partial"]], WINDOW[unit]
    windows = {"size": n, "recent": None, "previous": None}
    for name, ps in (("recent", full[-n:]), ("previous", full[-2 * n:-n])):
        if len(ps) == n:
            w = OrderedDict([("from", ps[0]["key"]), ("to", ps[-1]["key"])])
            w.update(aggregate(events, ps[0]["start"], ps[-1]["end"]))
            windows[name] = w
    return {"periods": rows, "windows": windows}


def is_generated_path(rel):
    """src/ の外にある build/ などの中のファイル（生成物）か。"""
    for p in rel.split("/")[:-1]:
        if p == "src":
            return False
        if p in OUTSIDE_SRC_SKIP_DIRS:
            return True
    return False


def run_scan(root, branch=None, since=None, until=None, unit="month", exts=None, excludes=(), ignore_revs=None,
             exclude_author=None, tag_pattern=DEFAULT_TAG_PATTERN, fix_pattern=DEFAULT_FIX_PATTERN,
             long_branch_pattern=DEFAULT_LONG_BRANCH_PATTERN, verbose=True, now=None):
    t0 = time.time()
    root = os.path.abspath(root)
    now = int(now or time.time())
    warnings = []
    git(root, ["rev-parse", "--show-toplevel"])
    branch_name, tip = resolve_branch(root, branch)
    if git(root, ["rev-parse", "--is-shallow-repository"]).strip() == "true":
        warnings.append("浅いクローン（shallow clone）のため、履歴が途中までしかありません。"
                        "git fetch --unshallow で全体を取得してから実行してください")

    if not branch and not re.search(DEFAULT_LONG_BRANCH_PATTERN, branch_name):
        warnings.append("今チェックアウトしている %s を集計しました。チーム全体の推移を見るには、--branch で main や develop を指定してください"
                        % (branch_name if branch_name != "HEAD" else "コミット（ブランチの外）"))

    tags, other_tags = read_tags(root, re.compile(tag_pattern))
    graph = read_graph(root, [tip] + [t["sha"] for t in tags])

    # 期間
    until_t = parse_when(root, until, "--until") if until else now
    if since is None:
        # 履歴が短いときは最初のコミットの月から（始まる前の期間を 0 件として比べないため）
        first = min(c["ct"] for c in graph.values())
        since_t = max(midnight(month_start(local_date(until_t - 1), DEFAULT_MONTHS)),
                      min(midnight(month_start(local_date(first))), until_t - 1))
    elif since.strip().lower() == "all":
        since_t = min([c["ct"] for c in graph.values()] + [until_t - 1])
    else:
        since_t = parse_when(root, since, "--since")
    if since_t >= until_t:
        raise UsageError("期間が正しくありません（始まり %s が終わり %s より後です）。--since / --until を確認してください"
                         % (fmt_time(since_t), fmt_time(until_t)))
    in_range = lambda t: since_t <= t < until_t

    # ブランチの本流・リリース
    steps = first_parent_steps(graph, tip)
    seen_tags = assign_releases(graph, [t for t in tags if t["time"] < until_t])
    on_branch = set()
    walk_new(graph, [tip], on_branch)

    # 変更の内容が要るコミットだけを読む
    need = {s for s in on_branch if in_range(graph[s]["ct"])}
    for s, side in steps:
        if side and in_range(graph[s]["ct"]):
            need.update(side)
    for t in seen_tags:
        if t["new"] and in_range(t["time"]):
            need.update(t["new"])
    need = sorted(s for s in need if len(graph[s]["parents"]) < 2)
    if verbose:
        print("コミット: %d 件を読みます" % len(need), file=sys.stderr)
    changes = read_changes(root, need)

    ignore_revs = {r.lower() for r in (ignore_revs or ())}
    short_revs = tuple(r for r in ignore_revs if len(r) >= 7)
    author_re = re.compile(exclude_author) if exclude_author else None
    suffixes = tuple("." + e.lstrip(".") for e in (exts or DEFAULT_EXTS))
    skipped = {"ignored": 0, "author": 0, "outside": 0}
    kept = {}       # sha -> 対象の変更
    for s in need:
        if s in ignore_revs or (short_revs and s.startswith(short_revs)):
            reason = "ignored"
        elif author_re and author_re.search(graph[s]["author"]):
            reason = "author"
        else:
            files = [c for c in changes.get(s, []) if not is_generated_path(c[0])
                     and not any(fnmatch.fnmatch(c[0], g) for g in excludes)]
            if files:
                kept[s] = files
                continue
            reason = "outside"
        if s in on_branch and in_range(graph[s]["ct"]):
            skipped[reason] += 1

    # 出来事の並び（"t" の日時の期間に数える）
    fix_re = re.compile(fix_pattern) if fix_pattern else None
    commits = []
    for s, files in kept.items():
        g = graph[s]
        if s not in on_branch or not in_range(g["ct"]):
            continue
        code = [f for f in files if f[0].endswith(suffixes)]
        revert = bool(REVERT_RE.search(g["subject"]))
        commits.append({"t": g["ct"], "author": g["author"], "files": [f[0] for f in files],
                        "added": sum(f[1] for f in code), "deleted": sum(f[2] for f in code), "revert": revert,
                        "fix": bool(fix_re and not revert and fix_re.search(g["subject"]))})
    long_re = re.compile(long_branch_pattern) if long_branch_pattern else None
    merges, direct, sync = [], [], 0
    for s, side in steps:
        t = graph[s]["ct"]
        if not in_range(t):
            continue
        if side is None:
            if s in kept:
                direct.append({"t": t})
            continue
        work = [x for x in side if x in kept]
        if not work:
            continue
        src = source_branch(graph[s]["subject"])
        if src and (src == branch_name or (long_re and long_re.search(src))):
            sync += 1
            continue
        merges.append({"t": t, "days": max(0, t - min(graph[x]["at"] for x in work)) / DAY})
    releases = []
    for t in seen_tags:
        if in_range(t["time"]):
            days = [max(0, t["time"] - graph[x]["at"]) / DAY for x in (t["new"] or []) if x in kept]
            releases.append({"t": t["time"], "days": days, "names": t["names"], "first": t["new"] is None})
    events = {"commits": commits, "merges": merges, "direct": direct, "releases": releases}

    if not commits:
        warnings.append("この期間に、対象のコミットがありません（%s 〜 %s）" % (fmt_date(since_t), fmt_date(until_t - 1)))
    elif not merges:
        warnings.append("この期間に、作業ブランチのマージコミットがないため、マージまでの日数を出せません"
                        "（squash / rebase で取り込む運用では、元のコミットが残りません）")
    if not tags:
        warnings.append("リリースとみなすタグがないため、リリースの指標を出せません（形の合わないタグ: %d 個）。"
                        "タグの形は --tag-pattern で指定できます" % other_tags)

    hist, lo = [], 0
    for label, hi in HISTOGRAM:
        hist.append({"label": label, "count": sum(1 for m in merges if m["days"] >= lo and (hi is None or m["days"] < hi))})
        lo = hi
    meta = OrderedDict([
        ("tool", TOOL_NAME), ("title", os.path.basename(root)),
        ("generated", time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(now))),
        ("branch", branch_name), ("head", tip[:10]), ("since", fmt_date(since_t)), ("until", fmt_date(until_t - 1)),
        ("unit", unit), ("exts", [s[1:] for s in suffixes]), ("excludes", list(excludes)),
        ("tagPattern", tag_pattern), ("fixPattern", fix_pattern or ""), ("longBranchPattern", long_branch_pattern or ""),
        ("counts", OrderedDict([("syncMerges", sync), ("otherTags", other_tags), ("ignoredCommits", skipped["ignored"]),
                                ("excludedAuthorCommits", skipped["author"]), ("outsideCommits", skipped["outside"])])),
        ("warnings", warnings), ("seconds", 0),
    ])
    data = OrderedDict([
        ("meta", meta), ("total", aggregate(events, since_t, until_t)),
        ("units", OrderedDict((u, build_unit(u, events, since_t, until_t)) for u in UNITS)),
        ("mergeHistogram", hist),
        ("releases", [OrderedDict([("tags", r["names"]), ("date", fmt_date(r["t"])), ("first", r["first"]),
                                   ("commits", None if r["first"] else len(r["days"])), ("days", stat(r["days"]))])
                      for r in reversed(releases)]),
    ])
    meta["seconds"] = round(time.time() - t0, 2)
    return data


# ---------------------------------------------------------------------------
# 出力
# ---------------------------------------------------------------------------
def fmt_date(t):
    return local_date(t).isoformat()


def fmt_time(t):
    return datetime.datetime.fromtimestamp(t).strftime("%Y-%m-%d %H:%M")


PERIOD_COLUMNS = [
    ("期間", lambda r: r["key"]), ("開始日", lambda r: r["start"]), ("終了日", lambda r: r["end"]),
    ("途中の期間", lambda r: "途中" if r["partial"] else ""),
    ("コミット", lambda r: r["commits"]), ("追加行", lambda r: r["added"]), ("削除行", lambda r: r["deleted"]),
    ("変更したファイル", lambda r: r["files"]), ("活動した人数", lambda r: r["authors"]),
    ("マージ", lambda r: r["merges"]), ("直接のコミット", lambda r: r["direct"]),
    ("マージまでの日数（中央値）", lambda r: r["mergeDays"]["median"]),
    ("マージまでの日数（75%点）", lambda r: r["mergeDays"]["p75"]),
    ("リリース", lambda r: r["releases"]), ("リリースに入ったコミット", lambda r: r["releaseDays"]["n"]),
    ("リリースまでの日数（中央値）", lambda r: r["releaseDays"]["median"]),
    ("リリースまでの日数（75%点）", lambda r: r["releaseDays"]["p75"]),
    ("不具合修正らしいコミット", lambda r: r["fixes"]), ("不具合修正の割合（%）", lambda r: r["fixRate"]),
    ("revert", lambda r: r["reverts"]), ("revert の割合（%）", lambda r: r["revertRate"]),
]
RELEASE_COLUMNS = [
    ("タグ", lambda r: " ".join(r["tags"])), ("日付", lambda r: r["date"]), ("入ったコミット", lambda r: r["commits"]),
    ("リリースまでの日数（中央値）", lambda r: r["days"]["median"]),
    ("リリースまでの日数（75%点）", lambda r: r["days"]["p75"]),
]


def write_csv(rows, columns, out_path):
    with open(out_path, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow([c[0] for c in columns])
        for r in rows:
            w.writerow(["" if v is None else v for v in (c[1](r) for c in columns)])


def write_json(data, out_path):
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


def write_html(data, out_path):
    with open(TEMPLATE_PATH, "r", encoding="utf-8") as f:
        template = f.read()
    if DATA_MARKER not in template:
        raise ValueError("template.html にデータの埋め込み位置がありません")
    blob = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
    blob = blob.replace("</", "<\\/").replace("<!--", "<\\!--").replace("\u2028", "\\u2028").replace("\u2029", "\\u2029")
    with open(out_path, "w", encoding="utf-8") as f:
        f.write(template.replace(DATA_MARKER, blob, 1))


def print_summary(data):
    m, t = data["meta"], data["total"]
    days = lambda s: "―" if s["median"] is None else "%.1f 日（%d 件の中央値）" % (s["median"], s["n"])
    pct = lambda v: "―" if v is None else "%.1f%%" % v
    print("%s（%s） %s 〜 %s" % (m["title"], m["branch"], m["since"], m["until"]))
    print("  コミット %d / マージ %d / 直接のコミット %d / リリース %d / 活動した人数 %d"
          % (t["commits"], t["merges"], t["direct"], t["releases"], t["authors"]))
    print("  最初のコミットからマージまで: %s" % days(t["mergeDays"]))
    print("  コミットからリリースまで:     %s" % days(t["releaseDays"]))
    print("  不具合修正らしいコミット: %s / revert: %s" % (pct(t["fixRate"]), pct(t["revertRate"])))
    for w in m["warnings"]:
        print("  注意: " + w)


def check_regex(value, option):
    if value:
        try:
            re.compile(value)
        except re.error as e:
            raise UsageError("%s の正規表現が正しくありません: %s" % (option, e))


def main(argv=None):
    ap = argparse.ArgumentParser(
        description="git の履歴から、開発の速さに関する指標の推移をチーム単位で集計し、HTML / CSV / JSON で出力します。")
    ap.add_argument("project", help="Android プロジェクトのルートディレクトリ（git リポジトリの中）")
    ap.add_argument("-o", "--output", default="dev-speed.html", help="出力 HTML（既定: dev-speed.html）")
    ap.add_argument("--branch", metavar="NAME", help="集計するブランチ（例: develop, origin/main）。既定は今の HEAD")
    ap.add_argument("--since", help="この日時以降を集計する（例: 2025-01-01, '6 months ago'）。all で全期間"
                                    "（既定: %d か月前の月の初日。履歴がそれより短ければ最初のコミットの月）" % DEFAULT_MONTHS)
    ap.add_argument("--until", help="この日時までを集計する（既定: 現在）")
    ap.add_argument("--unit", choices=list(UNITS), default="month",
                    help="CSV と、HTML で最初に表示する期間の単位（既定: month）")
    ap.add_argument("--tag-pattern", default=DEFAULT_TAG_PATTERN, metavar="REGEX",
                    help="リリースとみなすタグ名の正規表現（既定: v1.2.3 のようなバージョン番号。-rc1 などは含めない）")
    ap.add_argument("--fix-pattern", default=DEFAULT_FIX_PATTERN, metavar="REGEX",
                    help="不具合修正のコミットとみなす件名の正規表現。空文字で数えない（既定: fix・bug・不具合など）")
    ap.add_argument("--long-branch-pattern", default=DEFAULT_LONG_BRANCH_PATTERN, metavar="REGEX",
                    help="マージの指標に含めない、長く続くブランチの名前の正規表現。空文字で除かない"
                         "（既定: main・master・develop・release/* など）")
    ap.add_argument("--exclude-author", metavar="REGEX", help="数えない作者名の正規表現。bot を除くときに使う（例: '\\[bot\\]$'）")
    ap.add_argument("--ext", action="append", metavar="EXT",
                    help="変更行数を数える拡張子。複数指定できます（既定: %s）" % " ".join(DEFAULT_EXTS))
    ap.add_argument("--exclude", action="append", default=[], metavar="GLOB",
                    help="除外するパス（ルートからの相対, glob）。複数指定可。例: '*/legacy/*'")
    ap.add_argument("--ignore-revs-file", metavar="PATH",
                    help="数えないコミットの一覧（.git-blame-ignore-revs の形式）。一括の整形などのコミットを除く")
    ap.add_argument("--json", metavar="PATH", help="結果を JSON でも出力する場合のパス")
    ap.add_argument("--csv", metavar="PATH", help="期間ごとの指標を CSV でも出力する場合のパス")
    ap.add_argument("--csv-releases", metavar="PATH", help="リリースの一覧を CSV でも出力する場合のパス")
    ap.add_argument("--title", help="HTML に表示するタイトル（既定: ルートディレクトリ名）")
    ap.add_argument("-q", "--quiet", action="store_true", help="進捗とサマリーの表示を抑制する")
    args = ap.parse_args(argv)

    try:
        if not os.path.isdir(args.project):
            raise UsageError("ディレクトリが見つかりません: %s" % args.project)
        for v, o in ((args.tag_pattern, "--tag-pattern"), (args.fix_pattern, "--fix-pattern"),
                     (args.long_branch_pattern, "--long-branch-pattern"), (args.exclude_author, "--exclude-author")):
            check_regex(v, o)
        revs = None
        if args.ignore_revs_file:
            try:
                revs = load_ignore_revs(args.ignore_revs_file)
            except (OSError, UnicodeDecodeError) as e:
                raise UsageError("--ignore-revs-file を読み込めません: %s" % e)
        data = run_scan(args.project, branch=args.branch, since=args.since, until=args.until, unit=args.unit,
                        exts=args.ext, excludes=args.exclude, ignore_revs=revs, exclude_author=args.exclude_author,
                        tag_pattern=args.tag_pattern, fix_pattern=args.fix_pattern,
                        long_branch_pattern=args.long_branch_pattern, verbose=not args.quiet)
        if args.title:
            data["meta"]["title"] = args.title
        write_html(data, args.output)
        outputs = [("HTML", args.output)]
        if args.json:
            write_json(data, args.json)
            outputs.append(("JSON", args.json))
        if args.csv:
            write_csv(data["units"][args.unit]["periods"], PERIOD_COLUMNS, args.csv)
            outputs.append(("CSV（期間ごと）", args.csv))
        if args.csv_releases:
            write_csv(data["releases"], RELEASE_COLUMNS, args.csv_releases)
            outputs.append(("CSV（リリース）", args.csv_releases))
    except UsageError as e:
        print("エラー: %s" % e, file=sys.stderr)
        return 2
    except (GitError, OSError, ValueError) as e:
        print("エラー: %s" % e, file=sys.stderr)
        return 1
    if not args.quiet:
        print_summary(data)
        print("", file=sys.stderr)
        for label, path in outputs:
            print("%s を出力しました: %s" % (label, os.path.abspath(path)), file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
