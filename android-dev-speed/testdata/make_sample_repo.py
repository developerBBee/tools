#!/usr/bin/env python3
"""
android-dev-speed のテスト用のダミーの git リポジトリを作る。

    python3 testdata/make_sample_repo.py /tmp/dev-speed-sample

<出力先>/android/ がプロジェクトのルート（<出力先>/server/ はプロジェクトの外）。日時と作者は固定。

main の履歴（日時はすべて 12:00 +0900。→ はマージ）:
- 2025-12-01 Initial import（v1.0.0）
- feature/login: 2026-01-05 と 01-07 → 01-09（4 日）
- feature/list:  2026-01-10 → 01-20（10 日）。途中の 01-15 に main を取り込む（main のコミットは数えない）
- 2026-01-12 Add menu (#3)（squash。直接のコミット）
- 2026-01-25 v1.1.0（注釈付き。タグの日時は 01-26）。同じコミットに 1.1.0-100 もある
- fix/crash: 2026-02-03 → 02-03（0 日。件名は fix:）
- release/1.2 → 2026-02-10（長く続くブランチなのでマージに数えない。中のコミット 02-09 は数える）
- 2026-02-11 Revert "fix: ..."（revert。不具合修正には数えない）
- 2026-02-12 server/ だけの変更（対象外）、02-13 の bot のコミット、02-14 の一括の整形
- server-only: 02-15 → 02-16（プロジェクトの外だけのマージ。対象外）
- 2026-02-20 v1.2.0（軽量。02-14 のコミットではなく、02-20 のコミットに付く）、v1.3.0-rc1 はリリースに数えない
- 2026-03-05 Add settings（まだリリースされていない）
"""
import os
import subprocess
import sys

NAMES = ("Alice", "Bob", "dep[bot]")


class Repo:
    def __init__(self, path):
        self.path = path
        os.makedirs(path, exist_ok=True)
        self.run("init", "-q")
        self.run("symbolic-ref", "HEAD", "refs/heads/main")

    def run(self, *args, date=None, who="Alice"):
        env = dict(os.environ, GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_SYSTEM=os.devnull, LC_ALL="C")
        mail = "%s@example.com" % who.strip("[]").replace("[", "-").lower()
        env.update(GIT_AUTHOR_NAME=who, GIT_AUTHOR_EMAIL=mail, GIT_COMMITTER_NAME=who, GIT_COMMITTER_EMAIL=mail)
        if date:
            stamp = date + "T12:00:00+0900"
            env.update(GIT_AUTHOR_DATE=stamp, GIT_COMMITTER_DATE=stamp)
        return subprocess.run(["git", "-c", "commit.gpgsign=false", "-c", "tag.gpgsign=false"] + list(args),
                              cwd=self.path, check=True, env=env, stdout=subprocess.PIPE).stdout.decode().strip()

    def commit(self, date, subject, rel, lines=10, who="Alice"):
        full = os.path.join(self.path, rel)
        os.makedirs(os.path.dirname(full), exist_ok=True)
        with open(full, "a", encoding="utf-8") as f:
            f.write("".join("// %s %d\n" % (date, i) for i in range(lines)))
        self.run("add", "-A")
        self.run("commit", "-q", "-m", subject, date=date, who=who)
        return self.run("rev-parse", "HEAD")

    def merge(self, date, branch, subject):
        self.run("merge", "-q", "--no-ff", "-m", subject, branch, date=date)


SRC = "android/app/src/main/java/com/example/"


def make(path):
    """リポジトリを作り、一括の整形のコミットのハッシュを返す。"""
    r = Repo(path)
    r.commit("2025-12-01", "Initial import", SRC + "Main.kt", 100)
    r.run("tag", "v1.0.0")
    r.run("checkout", "-q", "-b", "feature/login")
    r.commit("2026-01-05", "Add login", SRC + "Login.kt")
    r.commit("2026-01-07", "Login layout", "android/app/src/main/res/layout/login.xml", 5, "Bob")
    r.run("checkout", "-q", "main")
    r.merge("2026-01-09", "feature/login", "Merge pull request #1 from example/feature/login")
    r.run("checkout", "-q", "-b", "feature/list")
    r.commit("2026-01-10", "Add list", SRC + "List.kt")
    r.run("checkout", "-q", "main")
    r.commit("2026-01-12", "Add menu (#3)", SRC + "Menu.kt", who="Bob")
    r.run("checkout", "-q", "feature/list")
    r.merge("2026-01-15", "main", "Merge branch 'main' into feature/list")
    r.run("checkout", "-q", "main")
    r.merge("2026-01-20", "feature/list", "Merge branch 'feature/list'")
    r.commit("2026-01-25", "Bump version", "android/app/build.gradle", 1)
    r.run("tag", "-a", "v1.1.0", "-m", "1.1.0", date="2026-01-26")
    r.run("tag", "-a", "1.1.0-100", "-m", "build 100", date="2026-01-26")
    r.run("checkout", "-q", "-b", "fix/crash")
    r.commit("2026-02-03", "fix: crash on rotate", SRC + "Main.kt", 2, "Bob")
    r.run("checkout", "-q", "main")
    r.merge("2026-02-03", "fix/crash", "Merge branch 'fix/crash' into 'main'")
    r.run("checkout", "-q", "-b", "release/1.2")
    r.commit("2026-02-09", "Prepare release", "android/README.md", 3)
    r.run("checkout", "-q", "main")
    r.merge("2026-02-10", "release/1.2", "Merge branch 'release/1.2'")
    r.commit("2026-02-11", 'Revert "fix: crash on rotate"', SRC + "Main.kt", 2)
    r.commit("2026-02-12", "Server only", "server/Server.kt", 50)
    r.commit("2026-02-13", "Update dependency", "android/app/build.gradle", 1, "dep[bot]")
    reformat = r.commit("2026-02-14", "Reformat", SRC + "Main.kt", 1000)
    r.run("checkout", "-q", "-b", "server-only")
    r.commit("2026-02-15", "Server again", "server/Server.kt", 5)
    r.run("checkout", "-q", "main")
    r.merge("2026-02-16", "server-only", "Merge branch 'server-only'")
    r.commit("2026-02-20", "Generated", "android/app/build/generated/Gen.kt", 500)
    r.run("tag", "v1.2.0")
    r.run("tag", "v1.3.0-rc1")
    r.commit("2026-03-05", "Add settings", SRC + "Settings.kt", 7)
    return reformat


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit("使い方: python3 make_sample_repo.py <出力先>")
    print("一括の整形のコミット: %s" % make(sys.argv[1]))
