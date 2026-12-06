#!/usr/bin/env python3
"""Android のマルチモジュール・クリーンアーキテクチャ構成の雛形を対話式で生成するツール。

templates/ 以下のテンプレートを「共通 + 選択したパターンの差分」の順に重ねて出力する。

- templates/common/            常に使う
- templates/ui/<ui>/           UI の方式ごと（現在は view のみ）
- templates/network/<network>/ 通信ライブラリごと（retrofit / ktor）

テンプレートの書式:
- ファイル内容の {{key}} を置換する（key は render_context() を参照）
- パスの __key__ を置換する（__package__ はパッケージ名のディレクトリ）
- 行全体が %%if key == value / %%if key != value / %%else / %%endif の行で
  条件分岐する（入れ子可。行末の %% は省略可）
- gitignore.txt は .gitignore として出力する

外部ライブラリ不要（Python 3.8 以上の標準ライブラリのみ）。
"""

from __future__ import annotations

import argparse
import glob
import os
import re
import shutil
import subprocess
import sys
import tempfile
from xml.sax.saxutils import escape as xml_escape

TOOL_DIR = os.path.dirname(os.path.abspath(__file__))
TEMPLATE_DIR = os.path.join(TOOL_DIR, "templates")

GRADLE_VERSION = "9.9.3"
COMPILE_SDK = 37
TARGET_SDK = 37
MIN_SDK_LOWEST = 26  # アダプティブアイコン（mipmap-anydpi）のみ同梱しているため

# 選択肢。先頭が既定値。将来パターンを増やすときはここと templates/ に追加する。
UI_CHOICES = [("view", "View (XML) + Fragment + Navigation Component")]
DI_CHOICES = [("hilt", "Hilt")]
NETWORK_CHOICES = [("retrofit", "Retrofit + OkHttp"), ("ktor", "Ktor Client")]

RENAMES = {"gitignore.txt": ".gitignore"}

KOTLIN_KEYWORDS = {
    "as", "break", "class", "continue", "do", "else", "false", "for", "fun", "if", "in",
    "interface", "is", "null", "object", "package", "return", "super", "this", "throw",
    "true", "try", "typealias", "typeof", "val", "var", "when", "while",
}
JAVA_KEYWORDS = {
    "abstract", "assert", "boolean", "byte", "case", "catch", "char", "const", "default",
    "double", "enum", "extends", "final", "finally", "float", "goto", "implements", "import",
    "instanceof", "int", "long", "native", "new", "private", "protected", "public", "short",
    "static", "strictfp", "switch", "synchronized", "throws", "transient", "void", "volatile",
}

NAME_RE = re.compile(r"^[A-Za-z][A-Za-z0-9 _-]*$")
PACKAGE_RE = re.compile(r"^[a-z][a-z0-9_]*(\.[a-z][a-z0-9_]*)+$")
PLACEHOLDER_RE = re.compile(r"\{\{([a-z_]+)\}\}")
DIRECTIVE_RE = re.compile(r"^\s*%%(if\s+(\w+)\s*(==|!=)\s*(\w+)|else|endif)\s*(?:%%)?\s*$")


# ---------------------------------------------------------------- 入力

def ask(label: str, default: str | None = None) -> str:
    suffix = f" [{default}]" if default is not None else ""
    try:
        value = input(f"{label}{suffix}: ").strip()
    except EOFError:
        print()
        sys.exit(1)
    return value or (default or "")


def ask_until_valid(label, default, validate):
    while True:
        value = ask(label, default)
        error = validate(value)
        if error is None:
            return value
        print(f"  ✗ {error}")


def ask_choice(label: str, choices: list[tuple[str, str]]) -> str:
    keys = [k for k, _ in choices]
    if len(choices) == 1:
        print(f"{label}: {choices[0][0]}（{choices[0][1]}。現在はこれのみ）")
        return keys[0]
    print(f"{label}:")
    for i, (key, desc) in enumerate(choices, 1):
        print(f"  {i}) {key:<10} {desc}")

    def validate(v):
        if v in keys or (v.isdigit() and 1 <= int(v) <= len(keys)):
            return None
        return f"{' / '.join(keys)} または番号で入力してください"

    value = ask_until_valid("  選択", keys[0], validate)
    return keys[int(value) - 1] if value.isdigit() else value


def validate_name(v: str):
    if not NAME_RE.match(v):
        return "英字で始まり、英数字・スペース・_・- のみ使えます"
    return None


def validate_package(v: str):
    if not PACKAGE_RE.match(v):
        return "例: com.example.myapp（小文字英数字と _、2 階層以上）"
    bad = [s for s in v.split(".") if s in KOTLIN_KEYWORDS or s in JAVA_KEYWORDS]
    if bad:
        return f"予約語は使えません: {', '.join(bad)}"
    return None


def validate_min_sdk(v: str):
    if not v.isdigit() or not (MIN_SDK_LOWEST <= int(v) <= TARGET_SDK):
        return f"{MIN_SDK_LOWEST}〜{TARGET_SDK} の整数で入力してください"
    return None


def to_pascal(name: str) -> str:
    return "".join(p[:1].upper() + p[1:] for p in re.split(r"[ _-]+", name) if p)


def to_identifier(name: str) -> str:
    return re.sub(r"[^a-z0-9]", "", name.lower())


# ---------------------------------------------------------------- テンプレート処理

def preprocess(text: str, context: dict[str, str], path: str) -> str:
    """%%if%% / %%else%% / %%endif%% の行を評価する。"""
    out = []
    stack: list[tuple[bool, bool]] = []  # (親が有効か, この分岐が有効か)
    active = True
    for lineno, line in enumerate(text.splitlines(keepends=True), 1):
        m = DIRECTIVE_RE.match(line)
        if not m:
            if active:
                out.append(line)
            continue
        directive = m.group(1)
        if directive.startswith("if"):
            key, op, value = m.group(2), m.group(3), m.group(4)
            if key not in context:
                raise ValueError(f"{path}:{lineno}: 未知の条件キー {key}")
            cond = (context[key] == value) == (op == "==")
            stack.append((active, cond))
            active = active and cond
        elif directive == "else":
            if not stack:
                raise ValueError(f"{path}:{lineno}: 対応する %%if%% がありません")
            parent, cond = stack[-1]
            stack[-1] = (parent, not cond)
            active = parent and not cond
        else:  # endif
            if not stack:
                raise ValueError(f"{path}:{lineno}: 対応する %%if%% がありません")
            active = stack.pop()[0]
    if stack:
        raise ValueError(f"{path}: %%endif%% が足りません")
    return "".join(out)


def substitute(text: str, context: dict[str, str], path: str) -> str:
    def repl(m):
        key = m.group(1)
        if key not in context:
            raise ValueError(f"{path}: 未知のプレースホルダ {{{{{key}}}}}")
        return context[key]

    return PLACEHOLDER_RE.sub(repl, text)


def import_sort_key(line: str):
    """ktlint（android_studio スタイル）の import 順: その他, java, javax, kotlin, エイリアス。"""
    path = line[len("import "):].strip()
    if " as " in path:
        group = 4
    elif path.startswith("java."):
        group = 1
    elif path.startswith("javax."):
        group = 2
    elif path.startswith("kotlin.") or path == "kotlin":
        group = 3
    else:
        group = 0
    return group, path


def sort_kotlin_imports(text: str) -> str:
    """パッケージ名を置換すると import 順が崩れることがあるため並べ直す。"""
    lines = text.split("\n")
    idx = [i for i, l in enumerate(lines) if l.startswith("import ")]
    if not idx:
        return text
    first, last = idx[0], idx[-1]
    block = lines[first:last + 1]
    if any(l.strip() and not l.startswith("import ") for l in block):
        return text  # 想定外の形式は触らない
    imports = sorted({l.rstrip() for l in block if l.strip()}, key=import_sort_key)
    return "\n".join(lines[:first] + imports + lines[last + 1:])


def overlay_dirs(ctx: dict[str, str]) -> list[str]:
    return [
        os.path.join(TEMPLATE_DIR, "common"),
        os.path.join(TEMPLATE_DIR, "ui", ctx["ui"]),
        os.path.join(TEMPLATE_DIR, "network", ctx["network"]),
    ]


def render_files(ctx: dict[str, str]) -> dict[str, str]:
    """出力する相対パス → 内容。後の overlay が同じパスを上書きする。"""
    path_vars = {"__package__": ctx["package"].replace(".", "/"), "__app_class__": ctx["app_class"]}
    files: dict[str, str] = {}
    for base in overlay_dirs(ctx):
        if not os.path.isdir(base):
            raise FileNotFoundError(f"テンプレートがありません: {os.path.relpath(base, TOOL_DIR)}")
        for root, dirs, names in os.walk(base):
            dirs.sort()
            for name in sorted(names):
                if name == ".DS_Store":
                    continue
                src = os.path.join(root, name)
                rel = os.path.relpath(src, base)
                for k, v in path_vars.items():
                    rel = rel.replace(k, v)
                head, tail = os.path.split(rel)
                rel = os.path.join(head, RENAMES.get(tail, tail))
                with open(src, encoding="utf-8") as f:
                    text = f.read()
                text = preprocess(text, ctx, src)
                text = substitute(text, ctx, src)
                if rel.endswith(".kt"):
                    text = sort_kotlin_imports(text)
                files[rel] = text
    return files


# ---------------------------------------------------------------- Gradle Wrapper

def find_gradle() -> str | None:
    found = shutil.which("gradle")
    if found:
        return found
    pattern = os.path.expanduser("~/.gradle/wrapper/dists/gradle-*/*/gradle-*/bin/gradle")
    candidates = [p for p in glob.glob(pattern) if os.access(p, os.X_OK)]

    def version_key(p):
        m = re.search(r"gradle-(\d+(?:\.\d+)*)", os.path.basename(os.path.dirname(os.path.dirname(p))))
        return tuple(int(x) for x in m.group(1).split(".")) if m else ()

    return max(candidates, key=version_key) if candidates else None


def write_wrapper_properties(out_dir: str):
    path = os.path.join(out_dir, "gradle", "wrapper", "gradle-wrapper.properties")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(
            "distributionBase=GRADLE_USER_HOME\n"
            "distributionPath=wrapper/dists\n"
            f"distributionUrl=https\\://services.gradle.org/distributions/gradle-{GRADLE_VERSION}-bin.zip\n"
            "networkTimeout=10000\n"
            "validateDistributionUrl=true\n"
            "zipStoreBase=GRADLE_USER_HOME\n"
            "zipStorePath=wrapper/dists\n"
        )


def generate_wrapper(out_dir: str) -> bool:
    """空のプロジェクトで `gradle wrapper` を実行し、gradlew 一式をコピーする。"""
    gradle = find_gradle()
    if gradle is None:
        return False
    with tempfile.TemporaryDirectory() as tmp:
        open(os.path.join(tmp, "settings.gradle.kts"), "w").close()
        cmd = [gradle, "wrapper", "--gradle-version", GRADLE_VERSION, "--distribution-type", "bin", "-q"]
        try:
            subprocess.run(cmd, cwd=tmp, check=True, timeout=300)
        except (subprocess.SubprocessError, OSError) as e:
            print(f"  ! gradle wrapper の生成に失敗しました: {e}")
            return False
        for rel in ["gradlew", "gradlew.bat", "gradle/wrapper/gradle-wrapper.jar"]:
            dst = os.path.join(out_dir, rel)
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            shutil.copy2(os.path.join(tmp, rel), dst)
    os.chmod(os.path.join(out_dir, "gradlew"), 0o755)
    return True


# ---------------------------------------------------------------- main

def build_context(args) -> dict[str, str]:
    interactive = not args.yes

    def pick(value, label, default, validate):
        if value is not None:
            error = validate(value)
            if error:
                sys.exit(f"{label}: {error}")
            return value
        return ask_until_valid(label, default, validate) if interactive else default

    name = pick(args.name, "アプリ名", "MyApp", validate_name)
    package = pick(args.package, "パッケージ名", f"com.example.{to_identifier(name)}", validate_package)
    min_sdk = pick(args.min_sdk, "minSdk", str(MIN_SDK_LOWEST), validate_min_sdk)

    def choose(value, label, choices):
        if value is not None:
            return value
        return ask_choice(label, choices) if interactive else choices[0][0]

    ui = choose(args.ui, "UI", UI_CHOICES)
    di = choose(args.di, "DI", DI_CHOICES)
    network = choose(args.network, "通信ライブラリ", NETWORK_CHOICES)

    return {
        "app_name": name,
        "app_name_xml": xml_escape(name).replace("'", "\\'"),
        "project_name": name.replace(" ", ""),
        "app_class": to_pascal(name),
        "plugin_prefix": to_identifier(name),
        "package": package,
        "min_sdk": min_sdk,
        "compile_sdk": str(COMPILE_SDK),
        "target_sdk": str(TARGET_SDK),
        "ui": ui,
        "di": di,
        "network": network,
    }


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Android マルチモジュール・クリーンアーキテクチャの雛形を生成する",
    )
    parser.add_argument("--name", help="アプリ名（既定: MyApp）")
    parser.add_argument("--package", help="パッケージ名 / applicationId（既定: com.example.<アプリ名>）")
    parser.add_argument("--min-sdk", help=f"minSdk（既定: {MIN_SDK_LOWEST}）")
    parser.add_argument("--ui", choices=[k for k, _ in UI_CHOICES])
    parser.add_argument("--di", choices=[k for k, _ in DI_CHOICES])
    parser.add_argument("--network", choices=[k for k, _ in NETWORK_CHOICES])
    parser.add_argument("-o", "--output-dir", default=".", help="この中に <アプリ名>/ を作る（既定: カレント）")
    parser.add_argument("-y", "--yes", action="store_true", help="質問せず、未指定の項目は既定値を使う")
    parser.add_argument("--no-wrapper", action="store_true", help="gradlew を生成しない")
    args = parser.parse_args()

    ctx = build_context(args)
    out_dir = os.path.abspath(os.path.join(args.output_dir, ctx["project_name"]))
    if os.path.exists(out_dir) and os.listdir(out_dir):
        print(f"✗ 出力先が空ではありません: {out_dir}")
        return 1

    print()
    print(f"  出力先     : {out_dir}")
    print(f"  パッケージ : {ctx['package']}")
    print(f"  minSdk     : {ctx['min_sdk']}（compileSdk / targetSdk: {COMPILE_SDK}）")
    print(f"  構成       : UI={ctx['ui']}, DI={ctx['di']}, 通信={ctx['network']}")
    if not args.yes and ask("生成しますか？ (y/n)", "y").lower() not in ("y", "yes"):
        print("中止しました")
        return 1

    try:
        files = render_files(ctx)
    except (ValueError, FileNotFoundError) as e:
        print(f"✗ テンプレートの処理に失敗しました: {e}")
        return 1

    for rel, text in files.items():
        path = os.path.join(out_dir, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
    write_wrapper_properties(out_dir)
    print(f"\n✓ {len(files)} ファイルを生成しました")

    if args.no_wrapper:
        print("  gradlew は生成していません（Android Studio で開くか `gradle wrapper` を実行してください）")
    elif generate_wrapper(out_dir):
        print(f"✓ Gradle Wrapper（{GRADLE_VERSION}）を生成しました")
    else:
        print("  ! gradle が見つからないため gradlew は生成していません。")
        print("    Android Studio で開くか、gradle をインストールして `gradle wrapper` を実行してください。")

    print(f"\n次のステップ:\n  cd {out_dir}\n  ./gradlew assembleDevDebug")
    return 0


if __name__ == "__main__":
    sys.exit(main())
