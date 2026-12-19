#!/usr/bin/env python3
"""
android-hotspots のテスト用のダミーの git リポジトリを作る。

    python3 testdata/make_sample_repo.py /tmp/hotspots-sample

<出力先>/android/ が Android プロジェクトのルートです（<出力先>/server/ はプロジェクトの外のファイル）。
日時と作者を固定してコミットするので、何度作っても同じ履歴になります（コミットのハッシュは git の版で変わることがあります）。

履歴の概要（2026-01-01 以降。2024 年の「Initial import」1 件と、プロジェクトの外の server/ だけを変えたコミットは数えない）:
- MainActivity.kt: 9 回変更（Alice 6 / Bob 3）。うち件名が不具合修正らしいもの（fix: / 不具合）が 3 件
- MainActivityTest.kt: 6 回変更。MainActivity.kt と 6 回一緒に変更（テストとの組）
- UserRepository.kt と core の UserApi.kt: それぞれ 7 回変更し、7 回とも一緒に変更（別モジュールの変更の結合）
- LegacyHelper.java: 2 回変更したあと util/ へ名前を変更（git mv）し、さらに 1 回変更。今の名前で 4 回
- Stable.kt: 2024 年に追加。2026 年は一括の整形で 1 回だけ変更。コードはいちばん長い
- 「Reformat all files」: .kt を全部変更する一括の整形（--ignore-revs-file で除く対象。ハッシュは make() の戻り値）
- app/build/generated/Gen.kt: 生成物（対象外）
- server/Server.kt: プロジェクトの外（対象外）
"""
import os
import shutil
import subprocess
import sys

AUTHORS = {
    "alice": ("Alice", "alice@example.com"),
    "bob": ("Bob", "bob@example.com"),
    "carol": ("Carol", "carol@example.com"),
}

P = "android/"
MAIN = P + "app/src/main/java/com/example/MainActivity.kt"
REPO = P + "app/src/main/java/com/example/UserRepository.kt"
API = P + "core/src/main/java/com/example/core/UserApi.kt"
LEGACY_OLD = P + "app/src/main/java/com/example/LegacyHelper.java"
LEGACY_NEW = P + "app/src/main/java/com/example/util/LegacyHelper.java"
STABLE = P + "core/src/main/java/com/example/core/Stable.kt"
TEST = P + "app/src/test/java/com/example/MainActivityTest.kt"
GEN = P + "app/build/generated/Gen.kt"
SERVER = "server/Server.kt"


def kt_body(name, n):
    lines = ["package com.example", "", "// %s" % name, "/* ブロック", "   コメント */", "class %s {" % name]
    lines += ["    fun f%d() = %d" % (i, i) for i in range(n)]
    lines += ["}", ""]
    return "\n".join(lines)


def java_body(n):
    lines = ["package com.example;", "", "public class LegacyHelper {"]
    lines += ["    int f%d() { return %d; }" % (i, i) for i in range(n)]
    lines += ["}", ""]
    return "\n".join(lines)


class Repo:
    def __init__(self, path):
        self.path = path
        self.files = {}
        os.makedirs(path, exist_ok=True)
        self.run("init", "-q")

    def run(self, *args, env=None):
        e = dict(os.environ)
        e.update({"GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_SYSTEM": os.devnull, "LC_ALL": "C"})
        if env:
            e.update(env)
        subprocess.run(["git", "-c", "init.defaultBranch=main", "-c", "commit.gpgsign=false"] + list(args),
                       cwd=self.path, check=True, env=e, stdout=subprocess.DEVNULL)

    def write(self, rel, text):
        full = os.path.join(self.path, rel)
        os.makedirs(os.path.dirname(full), exist_ok=True)
        with open(full, "w", encoding="utf-8") as f:
            f.write(text)
        self.files[rel] = text

    def append(self, rel, line):
        self.write(rel, self.files[rel] + line + "\n")

    def commit(self, who, date, subject):
        name, mail = AUTHORS[who]
        stamp = date + "T12:00:00+0900"
        self.run("add", "-A")
        self.run("commit", "-q", "-m", subject,
                 env={"GIT_AUTHOR_NAME": name, "GIT_AUTHOR_EMAIL": mail, "GIT_AUTHOR_DATE": stamp,
                      "GIT_COMMITTER_NAME": name, "GIT_COMMITTER_EMAIL": mail, "GIT_COMMITTER_DATE": stamp})

    def head(self):
        out = subprocess.run(["git", "rev-parse", "HEAD"], cwd=self.path, check=True,
                             stdout=subprocess.PIPE, env=dict(os.environ, GIT_CONFIG_GLOBAL=os.devnull))
        return out.stdout.decode().strip()


def make(path):
    """リポジトリを作り、一括の整形コミットのハッシュを返す。"""
    r = Repo(path)
    # 2024 年（期間外）のコミット
    r.write(P + "settings.gradle", "include ':app', ':core'\n")
    r.write(P + "app/build.gradle", "plugins { id 'com.android.application' }\n")
    r.write(P + "core/build.gradle", "plugins { id 'java-library' }\n")
    r.write(STABLE, kt_body("Stable", 200))
    r.write(SERVER, kt_body("Server", 5))
    r.commit("carol", "2024-03-01", "Initial import")

    r.write(MAIN, kt_body("MainActivity", 100))
    r.write(REPO, kt_body("UserRepository", 30))
    r.write(API, kt_body("UserApi", 20))
    r.write(LEGACY_OLD, java_body(40))
    r.write(TEST, kt_body("MainActivityTest", 10))
    r.write(GEN, kt_body("Gen", 10))
    r.commit("alice", "2026-01-05", "Add screens")  # MainActivity 1, Repo/API 共変更 1, Legacy 1, Test 1

    for i, (who, subj) in enumerate([("alice", "fix: crash on rotate"), ("alice", "不具合の修正"),
                                     ("bob", "Add menu"), ("alice", "Refactor")]):
        r.append(MAIN, "// change %d" % i)
        r.append(TEST, "// change %d" % i if i < 3 else "")
        r.commit(who, "2026-01-%02d" % (10 + i), subj)  # MainActivity 2..5、Test と一緒に 3 回（4 回目は Test も変更）

    for i in range(5):
        r.append(REPO, "// sync %d" % i)
        r.append(API, "// sync %d" % i)
        r.commit("bob" if i % 2 else "carol", "2026-02-%02d" % (1 + i), "Sync user api %d" % i)  # 共変更 2..6

    r.append(LEGACY_OLD, "// tweak")
    r.commit("carol", "2026-03-01", "Tweak helper")  # Legacy 2
    os.makedirs(os.path.join(path, os.path.dirname(LEGACY_NEW)), exist_ok=True)
    r.run("mv", LEGACY_OLD, LEGACY_NEW)
    r.files[LEGACY_NEW] = r.files.pop(LEGACY_OLD)
    r.commit("carol", "2026-03-02", "Move helper to util")  # 名前の変更だけ（数える）
    r.append(LEGACY_NEW, "// after move")
    r.commit("bob", "2026-03-03", "Bug fix in helper")  # Legacy: 2026 年の変更は追加・tweak・move・after move = 4

    for rel in sorted(r.files):
        if rel.endswith((".kt", ".java")) and rel != GEN and rel != SERVER:
            r.write(rel, r.files[rel].replace("    fun f0", "    fun  f0"))
    r.commit("bob", "2026-04-01", "Reformat all files")
    formatting = r.head()

    for i in range(3):
        r.append(MAIN, "// later %d" % i)
        r.commit("bob" if i == 0 else "alice", "2026-05-%02d" % (1 + i), "fix: later %d" % i if i == 0 else "Update %d" % i)
    r.append(SERVER, "// server change")
    r.commit("carol", "2026-06-01", "Server change")
    return formatting


V_FREE_GATE = "app/src/free/java/com/example/v/FeatureGate.kt"
V_PAID_GATE = "app/flavors/paid/java/com/example/v/FeatureGate.kt"
V_LATEST = "app/src/latest/java/com/example/v/LatestFeature.kt"
V_OLD = "app/src/old/java/com/example/v/OldThing.kt"
V_MAIN = "app/src/main/java/com/example/v/MainActivity.kt"


def make_variant(path, sample_dir, extra_files=()):
    """android-common の variant-sample をコピーして git リポジトリにし、バリアントを確かめる履歴を作る。

    - 2026-01-05: すべてを追加
    - free と paid の FeatureGate.kt を 5 回一緒に変更（同じバリアントに入らない組の変更の結合）
    - LatestFeature.kt（latest はテストではない）を 3 回、src/old の OldThing.kt（ビルド外）を 4 回変更
    - MainActivity.kt を 1 回変更
    """
    shutil.copytree(sample_dir, path)
    for rel, text in extra_files:
        full = os.path.join(path, rel)
        os.makedirs(os.path.dirname(full), exist_ok=True)
        with open(full, "w", encoding="utf-8") as f:
            f.write(text)
    r = Repo(path)

    def touch(rel, n):
        with open(os.path.join(path, rel), "a", encoding="utf-8") as f:
            f.write("// change %d\n" % n)

    r.commit("alice", "2026-01-05", "Import variant sample")
    day = 6
    for i in range(5):
        touch(V_FREE_GATE, i)
        touch(V_PAID_GATE, i)
        r.commit("bob", "2026-01-%02d" % day, "Change feature gates %d" % i)
        day += 1
    for i in range(4):
        touch(V_OLD, i)
        if i < 3:
            touch(V_LATEST, i)
        r.commit("carol", "2026-01-%02d" % day, "fix: latest and old %d" % i)
        day += 1
    touch(V_MAIN, 0)
    r.commit("alice", "2026-01-%02d" % day, "Change main")


if __name__ == "__main__":
    if len(sys.argv) != 2:
        print("使い方: python3 make_sample_repo.py <出力先のディレクトリ>", file=sys.stderr)
        sys.exit(2)
    if os.path.exists(sys.argv[1]) and os.listdir(sys.argv[1]):
        print("出力先が空ではありません: %s" % sys.argv[1], file=sys.stderr)
        sys.exit(1)
    sha = make(sys.argv[1])
    print("作成しました: %s（Android プロジェクトのルートは android/、整形のコミット: %s）"
          % (os.path.join(sys.argv[1], "android"), sha))
