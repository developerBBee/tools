#!/usr/bin/env python3
"""
android_variants: Android プロジェクトのビルドバリアントとソースセットを扱う共通モジュール。

各ツール（android-mermaid、android-unused-resources など）から読み込んで使う。単体では実行しない。

- Python 3.8+ 標準ライブラリのみ。ネットワーク通信をしない。対象プロジェクトのファイルは読むだけ
- build.gradle / build.gradle.kts を正規表現ベースで読み、次を求める
  - フレーバー（次元つき）・ビルドタイプ・バリアントの一覧
  - ソースセットごとのディレクトリ（sourceSets の srcDir / srcDirs / setSrcDirs / manifest.srcFile）
  - モジュール間のバリアントの対応（matchingFallbacks・missingDimensionStrategy）
- ファイルのパスが、どのモジュールのどのソースセットに属するか（どこにも属さないか）を判定する

使い方（ツール側）:
    sys.path.insert(0, os.path.join(<ツールのディレクトリ>, "..", "android-common"))
    import android_variants as av

    modules = av.find_modules(root, excludes)
    names = av.project_variants(modules)            # バリアント名 → (モジュール, フレーバー, ビルドタイプ)
    plan = av.plan_variant(modules, "freeProdDebug")  # モジュールごとのフレーバー・ビルドタイプ
    index = av.SourceSetIndex(root, modules)
    loc = index.classify("app/src/free/java/A.kt")  # → SourceLocation
"""
import fnmatch
import itertools
import os
import re
import sys
from collections import OrderedDict, defaultdict

ALWAYS_SKIP_DIRS = {".git", ".gradle", ".idea", ".kotlin", ".cxx", ".externalNativeBuild",
                    "node_modules", ".svn", ".hg", "__pycache__"}
OUTSIDE_SRC_SKIP_DIRS = {"build", "out", "generated", "intermediates"}

# テスト用のソースセットの接頭辞（Android Gradle プラグインが作る名前）
TEST_PREFIXES = ("androidTest", "testFixtures", "test")
KINDS = ("java", "res", "manifest")


def log(msg, quiet=False):
    if not quiet:
        print(msg, file=sys.stderr)


# ---------------------------------------------------------------------------
# テスト用のソースセット
# ---------------------------------------------------------------------------
def test_kind(set_name):
    """ソースセット名がテスト用なら "test" / "androidTest" / "testFixtures"、そうでなければ None。

    test・testFree・testFreeDebug のように、接頭辞のあとが大文字で始まる（または何もない）ものだけをテストとみなす。
    "latest" や "contest" のように、名前の途中に test を含むフレーバーはテストではない。"""
    if not set_name:
        return None
    for p in TEST_PREFIXES:
        if set_name == p or (set_name.startswith(p) and set_name[len(p):len(p) + 1].isupper()):
            return p
    return None


def is_test_source_set(set_name):
    return test_kind(set_name) is not None


def looks_like_test_dir(name):
    """登録されていないディレクトリ名が、テスト用らしいか（sharedTest など）。"""
    return is_test_source_set(name) or bool(re.search(r"[a-z]Test$", name or ""))


def cap(s):
    return s[:1].upper() + s[1:]


# ---------------------------------------------------------------------------
# ファイルの読み込み（UTF-8 → CP932 → latin-1 の順に試す）
# ---------------------------------------------------------------------------
def read_text(path):
    """(テキスト, 使った文字コード) を返す。"""
    with open(path, "rb") as f:
        raw = f.read()
    for enc in ("utf-8-sig", "cp932"):
        try:
            return raw.decode(enc), ("utf-8" if enc == "utf-8-sig" else enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", "replace"), "utf-8(置換)"


# ---------------------------------------------------------------------------
# 前処理: コメント・文字列リテラルを空白化（改行と文字位置は保持）
# ---------------------------------------------------------------------------
def _blank(s):
    return "".join("\n" if ch == "\n" else " " for ch in s)


def strip_code(src, kotlin=True):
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
        elif c == '"':
            raw = src.startswith('"""', i)
            delim = '"""' if raw else '"'
            out.append(" " * len(delim))
            j = i + len(delim)
            while j < n:
                if src.startswith(delim, j):
                    out.append(" " * len(delim))
                    j += len(delim)
                    break
                ch = src[j]
                if ch == "\\" and (not raw or not kotlin):
                    out.append(_blank(src[j:j + 2]))
                    j += 2
                    continue
                if ch == "\n" and not raw:
                    break
                if kotlin and ch == "$" and src.startswith("${", j):
                    depth, k = 1, j + 2
                    while k < n and depth:
                        if src[k] == "{":
                            depth += 1
                        elif src[k] == "}":
                            depth -= 1
                        k += 1
                    inner = src[j + 2:k - 1] if depth == 0 else src[j + 2:k]
                    inner = inner.replace("{", " ").replace("}", " ").replace('"', " ")
                    out.append("  " + inner + (" " if depth == 0 else ""))
                    j = k
                    continue
                out.append("\n" if ch == "\n" else " ")
                j += 1
            i = j
        elif c == "'":
            j = i + 1
            while j < n and src[j] != "'" and src[j] != "\n":
                j += 2 if src[j] == "\\" else 1
            j = min(j + 1, n)
            out.append(_blank(src[i:j]))
            i = j
        elif c == "`" and kotlin:
            j = src.find("`", i + 1)
            if j < 0 or "\n" in src[i:j]:
                out.append(" ")
                i += 1
                continue
            out.append("_" * (j + 1 - i))
            i = j + 1
        else:
            out.append(c)
            i += 1
    return "".join(out)


def match_paren(text, i, open_ch="(", close_ch=")"):
    """text[i] == open_ch のとき、対応する close_ch の位置（なければ len）。"""
    depth = 0
    for j in range(i, len(text)):
        c = text[j]
        if c == open_ch:
            depth += 1
        elif c == close_ch:
            depth -= 1
            if depth == 0:
                return j
    return len(text)


def string_literals(s):
    """s に含まれる文字列リテラル（"..." と '...'）の中身。"""
    out = []
    for m in re.finditer(r'"((?:[^"\\\n]|\\.)*)"|\'((?:[^\'\\\n]|\\.)*)\'', s):
        out.append(m.group(1) if m.group(1) is not None else m.group(2))
    return out


def unescape(s):
    return re.sub(r'\\(.)', lambda m: {"n": "\n", "t": "\t"}.get(m.group(1), m.group(1)), s)


# ---------------------------------------------------------------------------
# Gradle の解析
# ---------------------------------------------------------------------------
GRADLE_CHILD_RE = re.compile(
    r"(?:(?:create|register|maybeCreate|getByName|named)\s*\(\s*[\"'](\w+)[\"']\s*\)|"
    r"[\"']?([A-Za-z_]\w*)[\"']?)\s*\{")
APP_PLUGIN_RE = re.compile(r"com\.android\.application|android[._-]application|androidApplication")
LIB_PLUGIN_RE = re.compile(r"com\.android\.(?:library|dynamic-feature|test)|android[._-](?:library|dynamic)|"
                           r"androidLibrary")


def gradle_block(text, name, start=0, end=None):
    """`name {` のブロック本体の範囲 (開始, 終了) を返す（最初の 1 つ）。"""
    end = len(text) if end is None else end
    m = re.compile(r"(?<![\w.])%s\s*\{" % re.escape(name)).search(text, start, end)
    if not m:
        return None
    ob = m.end() - 1
    cb = match_paren(text, ob, "{", "}")
    return ob + 1, min(cb, end)


def gradle_children(raw, text, start, end):
    """ブロック本体の直下にある子ブロック [(名前, 開始, 終了)]。

    KTS の create("x") の名前は text では空白になっているので raw で探し、
    コメントや文字列の中（text で空白になっている位置）は飛ばす。"""
    out = []
    i = start
    while i < end:
        m = GRADLE_CHILD_RE.search(raw, i, end)
        if not m:
            break
        if text[m.start()] != raw[m.start()] or text[m.end() - 1] != "{":
            i = m.start() + 1
            continue
        ob = m.end() - 1
        cb = match_paren(text, ob, "{", "}")
        # 直下かどうか（start から m.start() までの { } が釣り合っている）
        seg = text[start:m.start()]
        if seg.count("{") == seg.count("}"):
            name = m.group(1) or m.group(2)
            if name not in ("java", "kotlin", "res", "manifest", "assets", "if", "else"):
                out.append((name, ob + 1, cb))
            i = cb + 1
        else:
            i = m.end()
    return out


def read_statement(raw, i):
    """i から文の終わり（括弧の外の改行 or ;）までを返す。"""
    depth = 0
    j = i
    while j < len(raw):
        c = raw[j]
        if c in "([":
            depth += 1
        elif c in ")]":
            depth -= 1
            if depth < 0:
                break
        elif (c == "\n" and depth <= 0) or c == ";":
            break
        j += 1
    return raw[i:j]


def build_config_fields(raw, text, start, end):
    out = {}
    for m in re.finditer(r"buildConfigField\b", text[start:end]):
        stmt = read_statement(raw, start + m.end())
        lits = string_literals(stmt)
        if len(lits) >= 3:
            val = unescape(lits[2]).strip()
            if len(val) >= 2 and val[0] == val[-1] == '"':
                val = val[1:-1]
            out[lits[1]] = val
    return out


def clean_gradle_path(p):
    p = p.strip()
    p = re.sub(r"^\$\{?projectDir\}?/?", "", p)
    p = re.sub(r"^\$\{?project\.projectDir\}?/?", "", p)
    return p


def _literals_after(raw, text, start, end, word):
    """ブロック内の `word ...` の文に含まれる文字列リテラル（文ごと）。"""
    out = []
    for m in re.finditer(r"(?<![\w.])%s\b" % re.escape(word), text[start:end]):
        out.append(string_literals(read_statement(raw, start + m.end())))
    return out


class Module:
    def __init__(self, rel_dir):
        self.rel_dir = rel_dir                 # ルートからの相対パス（ルートは ""）
        self.name = ":" + rel_dir.replace("/", ":") if rel_dir else ":"
        self.dimensions = []
        # name -> {"dimension":, "fields":, "fallbacks": [...], "missing": {次元: [フレーバー]}}
        self.flavors = OrderedDict()
        self.build_types = OrderedDict([("debug", {}), ("release", {})])  # name -> buildConfigField
        self.build_type_fallbacks = {}         # name -> [matchingFallbacks]
        self.missing_strategies = {}           # defaultConfig の missingDimensionStrategy: 次元 -> [フレーバー]
        self.test_build_type = "debug"
        self.default_fields = {}
        self.namespace = None
        self.application_id = None
        self.is_application = False
        # source set name -> {"java": (replace?, [dirs]), "res": ..., "manifest": path}
        self.source_sets = defaultdict(dict)
        self.warnings = []
        self.has_android = False

    # ---- バリアント -------------------------------------------------------
    def dimension_groups(self):
        """[(次元, [フレーバー, ...])]（1 つ目の次元ほど優先度が高い）。"""
        dims = self.dimensions or []
        groups = []
        if self.flavors:
            if not dims:
                dims = sorted({f["dimension"] or "" for f in self.flavors.values()})
            for d in dims:
                g = [n for n, f in self.flavors.items() if (f["dimension"] or "") == d or
                     (len(dims) == 1 and not f["dimension"])]
                if g:
                    groups.append((d, g))
        return groups

    def variants(self):
        """[(バリアント名, (フレーバー, ...), ビルドタイプ)]。Android でないモジュールは空。"""
        if not self.has_android:
            return []
        groups = [g for _, g in self.dimension_groups()]
        out = []
        for combo in itertools.product(*groups) if groups else [()]:
            for bt in self.build_types:
                out.append((variant_name(combo, bt), tuple(combo), bt))
        return out

    def flavor_dimension(self, flavor):
        for d, g in self.dimension_groups():
            if flavor in g:
                return d
        return None

    # ---- ソースセット ----------------------------------------------------
    def source_set_names(self, flavors, build_type):
        """バリアントに含まれる本番のソースセット（優先度の低い順）。"""
        if not self.has_android:
            return ["main"]
        return self._set_names("", flavors, build_type)

    def test_source_set_names(self, flavors, build_type, kind="test"):
        """バリアントのテスト用のソースセット（優先度の低い順）。kind: test / androidTest / testFixtures。

        androidTest は testBuildType（既定 debug）のバリアントにだけある。"""
        if not self.has_android:
            return [kind] if kind != "androidTest" else []
        if kind == "androidTest" and build_type != self.test_build_type:
            return []
        return self._set_names(kind, flavors, build_type)

    @staticmethod
    def _set_names(prefix, flavors, build_type):
        def nm(s):
            if not prefix:
                return s
            return prefix if s == "main" else prefix + cap(s)
        combined = (flavors[0] + "".join(cap(f) for f in flavors[1:])) if flavors else ""
        # 1 つ目の次元のフレーバーほど優先度が高い（後ろに置く）
        names = ["main"] + list(reversed(flavors))
        if len(flavors) > 1:
            names.append(combined)
        if build_type:
            names.append(build_type)
            if combined:
                names.append(combined + cap(build_type))
        out = []
        for n in names:
            n = nm(n)
            if n not in out:
                out.append(n)
        return out

    def all_source_set_names(self):
        """どれかのバリアントに含まれるソースセット（本番とテスト）の名前。"""
        out = []

        def add(names):
            for n in names:
                if n not in out:
                    out.append(n)
        if not self.has_android:
            add(["main", "test", "testFixtures"])
        for _, fl, bt in self.variants():
            add(self.source_set_names(fl, bt))
            for kind in ("test", "androidTest", "testFixtures"):
                add(self.test_source_set_names(fl, bt, kind))
        return out

    def dirs_for(self, set_name, kind):
        """ソースセットの java/kotlin, res のディレクトリ、マニフェスト（モジュールからの相対パス）。"""
        conf = self.source_sets.get(set_name, {})
        if kind == "java":
            dirs = []
            for k in ("java", "kotlin"):
                own = ["src/%s/%s" % (set_name, k)]
                if k in conf:
                    replace, vals = conf[k]
                    own = list(vals) if replace else own + list(vals)
                dirs += [d for d in own if d not in dirs]
            return dirs
        if kind == "res":
            dirs = ["src/%s/res" % set_name]
            if "res" in conf:
                replace, vals = conf["res"]
                dirs = (vals if replace else dirs + vals)
            return dirs
        if kind == "manifest":
            return [conf.get("manifest") or "src/%s/AndroidManifest.xml" % set_name]
        return []

    def fields_for(self, flavors, build_type):
        """buildConfigField の値（build type > 1 番目の flavor > … > defaultConfig）。"""
        out = dict(self.default_fields)
        for f in reversed(flavors):
            out.update(self.flavors.get(f, {}).get("fields", {}))
        out.update(self.build_types.get(build_type, {}) or {})
        return out


def variant_name(flavors, build_type):
    name = "".join([flavors[0]] + [cap(c) for c in flavors[1:]]) if flavors else ""
    if not build_type:
        return name or "main"
    return (name + cap(build_type)) if name else build_type


def parse_gradle(module, path):
    raw, _ = read_text(path)
    text = strip_code(raw, kotlin=True)
    blk = gradle_block(text, "android")
    module.is_application = bool(APP_PLUGIN_RE.search(text) or APP_PLUGIN_RE.search(
        " ".join(string_literals(raw))))
    if not blk:
        return
    module.has_android = True
    a0, a1 = blk
    m = re.search(r"namespace\s*=?\s*[\"']([\w.]+)[\"']", raw[a0:a1])
    if m:
        module.namespace = m.group(1)
    m = re.search(r"applicationId\s*=?\s*[\"']([\w.]+)[\"']", raw[a0:a1])
    if m:
        module.application_id = m.group(1)
    lib_plugin = LIB_PLUGIN_RE.search(text) or LIB_PLUGIN_RE.search(" ".join(string_literals(raw)))
    if not module.is_application and module.application_id and not lib_plugin:
        module.is_application = True
    for m in re.finditer(r"flavorDimensions", text[a0:a1]):
        stmt = read_statement(raw, a0 + m.end())
        for d in string_literals(stmt):
            if d not in module.dimensions:
                module.dimensions.append(d)
    m = re.search(r"testBuildType\s*=?\s*\(?\s*[\"'](\w+)[\"']", raw[a0:a1])
    if m and text[a0 + m.start()] != " ":
        module.test_build_type = m.group(1)
    dc = gradle_block(text, "defaultConfig", a0, a1)
    if dc:
        module.default_fields = build_config_fields(raw, text, *dc)
        module.missing_strategies = _missing_strategies(raw, text, *dc)
    pf = gradle_block(text, "productFlavors", a0, a1)
    if pf:
        for name, s, e in gradle_children(raw, text, *pf):
            dm = re.search(r"dimension\s*=?\s*\(?\s*[\"'](\w+)[\"']", raw[s:e])
            module.flavors[name] = {"dimension": dm.group(1) if dm else None,
                                    "fields": build_config_fields(raw, text, s, e),
                                    "fallbacks": _fallbacks(raw, text, s, e),
                                    "missing": _missing_strategies(raw, text, s, e)}
    bt = gradle_block(text, "buildTypes", a0, a1)
    if bt:
        for name, s, e in gradle_children(raw, text, *bt):
            module.build_types[name] = build_config_fields(raw, text, s, e)
            fb = _fallbacks(raw, text, s, e)
            if fb:
                module.build_type_fallbacks[name] = fb
    if len(module.flavors) and not module.dimensions:
        dims = {f["dimension"] for f in module.flavors.values() if f["dimension"]}
        module.dimensions = sorted(dims)
    _parse_source_sets(module, raw, text, a0, a1)


def _fallbacks(raw, text, s, e):
    out = []
    for lits in _literals_after(raw, text, s, e, "matchingFallbacks"):
        out += [x for x in lits if x not in out]
    return out


def _missing_strategies(raw, text, s, e):
    out = {}
    for lits in _literals_after(raw, text, s, e, "missingDimensionStrategy"):
        if len(lits) >= 2:
            out[lits[0]] = lits[1:]
    return out


def _parse_source_sets(module, raw, text, a0, a1):
    ss = gradle_block(text, "sourceSets", a0, a1)

    def apply(set_name, kind, op, stmt):
        vals = [clean_gradle_path(v) for v in string_literals(stmt)]
        if "$" in stmt.replace("$projectDir", "").replace("${projectDir}", "") or \
                (not vals and stmt.strip()):
            module.warnings.append("%s の sourceSets.%s.%s を読み取れませんでした: %s"
                                   % (module.name, set_name, kind, stmt.strip()[:80]))
        if kind == "manifest":
            if vals:
                module.source_sets[set_name]["manifest"] = vals[0]
            return
        key = kind
        replace = op in ("=", "setSrcDirs")
        prev = module.source_sets[set_name].get(key, (False, []))
        if replace:
            module.source_sets[set_name][key] = (True, vals)
        else:
            module.source_sets[set_name][key] = (prev[0], prev[1] + vals)

    prop_re = r"(srcDirs|srcDir|srcFile|setSrcDirs)\s*(\+=|=|\(|(?=[\"'\[]))"
    # 平らな書き方: main.java.srcDirs = [...] / sourceSets.main.java.srcDir "x"
    flat = re.compile(r"(?:getByName\(\s*[\"'](\w+)[\"']\s*\)|(?<![\w.])(?:sourceSets\s*\.\s*)?(\w+))"
                      r"\s*\.\s*(java|kotlin|res|manifest)\s*\.\s*" + prop_re)
    for m in flat.finditer(raw, a0, a1):
        if text[m.start()] == " ":
            continue
        name = m.group(1) or m.group(2)
        if name == "sourceSets":
            continue
        op = "=" if m.group(5) == "=" or m.group(4) == "setSrcDirs" else "+"
        apply(name, m.group(3), op, read_statement(raw, m.end()))
    if ss:
        for name, s, e in gradle_children(raw, text, *ss):
            body_raw = raw[s:e]
            for m in re.finditer(r"(?<![\w.])(java|kotlin|res|manifest)\s*\.\s*" + prop_re, body_raw):
                if text[s + m.start()] == " ":
                    continue
                op = "=" if m.group(3) == "=" or m.group(2) == "setSrcDirs" else "+"
                apply(name, m.group(1), op, read_statement(raw, s + m.end()))
            for kind in ("java", "kotlin", "res", "manifest"):
                kb = gradle_block(text, kind, s, e)
                if not kb:
                    continue
                for m in re.finditer(r"(?<![\w.])" + prop_re, raw[kb[0]:kb[1]]):
                    if text[kb[0] + m.start()] == " ":
                        continue
                    op = "=" if m.group(2) == "=" or m.group(1) == "setSrcDirs" else "+"
                    apply(name, kind, op, read_statement(raw, kb[0] + m.end()))


def find_modules(root, excludes=()):
    """{ルートからの相対ディレクトリ: Module}。build.gradle がなければ Eclipse ADT 構成として扱う。"""
    modules = {}
    for dirpath, dirnames, filenames in os.walk(root):
        rel = os.path.relpath(dirpath, root).replace(os.sep, "/")
        rel = "" if rel == "." else rel
        dirnames[:] = sorted(d for d in dirnames if d not in ALWAYS_SKIP_DIRS and
                             d not in OUTSIDE_SRC_SKIP_DIRS and d != "src" and
                             not any(fnmatch.fnmatch((rel + "/" + d).lstrip("/"), p) for p in excludes))
        for f in ("build.gradle.kts", "build.gradle"):
            if f in filenames:
                mod = Module(rel)
                parse_gradle(mod, os.path.join(dirpath, f))
                if not mod.has_android and os.path.isfile(os.path.join(dirpath, "src", "main", "AndroidManifest.xml")):
                    # android { } を規約プラグイン（build-logic など）で設定しているモジュール
                    mod.has_android = True
                    mod.warnings.append("%s の %s に android { } がないため、フレーバーなしの Android のモジュール"
                                        "（debug / release）として扱いました" % (mod.name, f))
                modules[rel] = mod
                break
    if not modules:
        # Gradle のない Eclipse ADT 構成
        mod = Module("")
        mod.source_sets["main"] = {"java": (True, ["src"]), "res": (True, ["res"]),
                                   "manifest": "AndroidManifest.xml"}
        mod.has_android = True
        mod.is_application = True
        modules[""] = mod
    return modules


# ---------------------------------------------------------------------------
# プロジェクトのバリアント
# ---------------------------------------------------------------------------
class VariantError(Exception):
    pass


def base_modules(modules):
    """バリアントの基準にするモジュール: アプリのモジュール（なければ Android のモジュールすべて）。"""
    android = [(r, m) for r, m in sorted(modules.items()) if m.has_android]
    apps = [(r, m) for r, m in android if m.is_application]
    return apps or android


def project_variants(modules):
    """OrderedDict: バリアント名 → (モジュールの相対ディレクトリ, (フレーバー, ...), ビルドタイプ)。

    アプリのモジュールのバリアントだけを並べる（ライブラリのバリアントは、アプリのバリアントに合わせて決まる）。
    アプリのモジュールがないときは、Android のモジュールすべてのバリアント。"""
    out = OrderedDict()
    for rel, mod in base_modules(modules):
        for vname, flavors, bt in mod.variants():
            out.setdefault(vname, (rel, flavors, bt))
    return out


def default_variant(modules):
    """既定のバリアント: フレーバーがあれば最初の debug のもの、なければ debug（なければ最初のもの）。"""
    allv = project_variants(modules)
    flavored = [v for v, (_, f, _) in allv.items() if f]
    if flavored:
        debug = [v for v in flavored if allv[v][2] == "debug"]
        return (debug or flavored)[0]
    if "debug" in allv:
        return "debug"
    return next(iter(allv), None)


class ModuleVariant:
    """1 つのモジュールで、プロジェクトのバリアントに対応するフレーバーとビルドタイプ。"""

    def __init__(self, flavors, build_type, notes=()):
        self.flavors = tuple(flavors)
        self.build_type = build_type
        self.notes = list(notes)       # 対応を決められなかった次元・ビルドタイプの説明

    def __iter__(self):                # (flavors, build_type) として展開できる
        return iter((self.flavors, self.build_type))

    def __repr__(self):
        return "ModuleVariant(%r, %r, %r)" % (self.flavors, self.build_type, self.notes)


def match_module(mod, requester, req_flavors, req_bt):
    """requester のバリアント (req_flavors, req_bt) を使うとき、mod で使われるフレーバーとビルドタイプ。

    Android Gradle プラグインのバリアントの対応づけに合わせる:
    - ビルドタイプ: 同じ名前 → requester のビルドタイプの matchingFallbacks の順
    - フレーバー: 次元ごとに、同じ次元の同じ名前 → requester のフレーバーの matchingFallbacks →
      missingDimensionStrategy（requester の選んだフレーバー、defaultConfig の順）→ 次元にフレーバーが 1 つだけならそれ
    """
    notes = []
    if not mod.has_android:
        return ModuleVariant((), None)
    if req_bt in mod.build_types:
        bt = req_bt
    else:
        bt = next((b for b in requester.build_type_fallbacks.get(req_bt, []) if b in mod.build_types), None)
        if bt is None:
            notes.append("%s にビルドタイプ %s（または matchingFallbacks）がありません" % (mod.name, req_bt))
    req_by_dim = {}
    for f in req_flavors:
        req_by_dim.setdefault(requester.flavor_dimension(f), f)
    strategies = []
    for f in req_flavors:
        strategies.append(requester.flavors.get(f, {}).get("missing", {}))
    strategies.append(requester.missing_strategies)
    chosen = []
    for dim, group in mod.dimension_groups():
        pick = None
        rf = req_by_dim.get(dim)
        if rf is not None:
            if rf in group:
                pick = rf
            else:
                pick = next((x for x in requester.flavors.get(rf, {}).get("fallbacks", []) if x in group), None)
        if pick is None:
            for st in strategies:
                pick = next((x for x in st.get(dim, []) if x in group), None)
                if pick:
                    break
        if pick is None:
            # 次元の名前が違うが、同じ名前のフレーバーがある（古い書き方）
            pick = next((f for f in req_flavors if f in group), None)
        if pick is None and len(group) == 1:
            pick = group[0]
        if pick is None:
            notes.append("%s の次元 %s のフレーバーを決められません（%s）" % (mod.name, dim or "(なし)", ", ".join(group)))
            continue
        chosen.append(pick)
    return ModuleVariant(chosen, bt, notes)


def plan_variant(modules, name):
    """プロジェクトのバリアント name について、{モジュールの相対ディレクトリ: ModuleVariant}。

    name がアプリのモジュールのバリアントでなければ VariantError（ライブラリだけのバリアント名などを受け付けない）。"""
    allv = project_variants(modules)
    if name not in allv:
        raise VariantError("バリアント %s が見つかりません。見つかったバリアント: %s"
                           % (name, ", ".join(allv) or "(なし)"))
    req_rel, req_flavors, req_bt = allv[name]
    requester = modules[req_rel]
    plan = {}
    for rel, mod in modules.items():
        if not mod.has_android:
            plan[rel] = ModuleVariant((), None)
            continue
        own = {v: (f, b) for v, f, b in mod.variants()}
        if rel == req_rel or name in own and own[name] == (req_flavors, req_bt):
            plan[rel] = ModuleVariant(req_flavors, req_bt)
        else:
            plan[rel] = match_module(mod, requester, req_flavors, req_bt)
    return plan


def active_source_sets(modules, plan):
    """{モジュールの相対ディレクトリ: {"main": [...], "test": [...], "androidTest": [...], "testFixtures": [...]}}。

    それぞれ優先度の低い順。"""
    out = {}
    for rel, mod in modules.items():
        mv = plan.get(rel) or ModuleVariant((), None)
        sets = {"main": mod.source_set_names(mv.flavors, mv.build_type)}
        for kind in ("test", "androidTest", "testFixtures"):
            sets[kind] = mod.test_source_set_names(mv.flavors, mv.build_type, kind)
        out[rel] = sets
    return out


def variant_plans(modules, selected=None):
    """バリアントごとの有効なソースセット: ([(名前, (フレーバー, ...), ビルドタイプ, sets)], notes)。

    sets は active_source_sets の結果。バリアントを読み取れない（Gradle を読めない）ときは、
    [("(すべて)", (), None, None)] を返す（sets が None = 登録されているソースセットをすべて有効にする）。
    selected を指定すると、そのバリアントだけを返す。アプリのバリアントでなければ VariantError。
    notes はモジュールの対応を決められなかった説明（重複なし）。"""
    names = project_variants(modules)
    if selected and selected not in names:
        raise VariantError("バリアント %s が見つかりません。--list-variants で一覧を確認してください。"
                           "\n見つかったバリアント: %s" % (selected, ", ".join(names) or "(なし)"))
    out, notes = [], []
    for name, (_, flavors, bt) in names.items():
        if selected and name != selected:
            continue
        plan = plan_variant(modules, name)
        for mv in plan.values():
            for n in mv.notes:
                if n not in notes:
                    notes.append(n)
        out.append((name, flavors, bt, active_source_sets(modules, plan)))
    if not out:
        out.append(("(すべて)", (), None, None))
    return out, notes


def describe_variant_set(indices, variants):
    """バリアントの添字の集合を「free × debug」のような短い説明にする（すべてなら ""）。

    variants は (名前, (フレーバー, ...), ビルドタイプ, ...) の並び。直積で表せないときは名前を並べる。"""
    idx = sorted(set(indices))
    if not idx or len(idx) == len(variants):
        return ""
    rows = [tuple(variants[i][1]) + ((variants[i][2],) if variants[i][2] else ()) for i in range(len(variants))]
    width = len(rows[0])
    if all(len(r) == width for r in rows) and width:
        chosen = {rows[i] for i in idx}
        per_pos = [sorted({r[p] for r in chosen}, key=lambda v: [x[p] for x in rows].index(v)) for p in range(width)]
        combos = set(itertools.product(*per_pos))
        if combos & set(rows) == chosen:
            parts = []
            for p in range(width):
                every = {r[p] for r in rows}
                if set(per_pos[p]) != every:
                    parts.append("/".join(per_pos[p]))
            if parts:
                return " × ".join(parts)
    names = [variants[i][0] for i in idx]
    return ", ".join(names[:4]) + ("ほか %d 個" % (len(names) - 4) if len(names) > 4 else "")


def describe_variants(modules):
    """--list-variants 用の行: ["アプリ :app: freeDebug, ...", ...]。"""
    base = {r for r, _ in base_modules(modules)}
    lines = []
    for rel, mod in sorted(modules.items()):
        if not mod.has_android:
            continue
        vs = [v for v, _, _ in mod.variants()]
        label = "アプリ" if mod.is_application else ("ライブラリ" if rel not in base else "モジュール")
        lines.append("%s %s: %s" % (label, mod.name, ", ".join(vs)))
    return lines


# ---------------------------------------------------------------------------
# ファイルがどのソースセットに属するか
# ---------------------------------------------------------------------------
class SourceLocation:
    """ファイルの所属。

    module   : モジュールの相対ディレクトリ（どのモジュールにも属さなければ None）
    source_set: ソースセット名（どのソースセットにも属さなければ None）
    kind     : "java" / "res" / "manifest" / None
    dir_name : src/<名前>/ の <名前>（ソースセットに属さないときの説明用）
    """
    __slots__ = ("module", "source_set", "kind", "dir_name")

    def __init__(self, module, source_set, kind, dir_name=None):
        self.module = module
        self.source_set = source_set
        self.kind = kind
        self.dir_name = dir_name

    @property
    def registered(self):
        return self.source_set is not None

    @property
    def test_kind(self):
        return test_kind(self.source_set) if self.source_set else None

    @property
    def is_test(self):
        if self.source_set:
            return is_test_source_set(self.source_set)
        return looks_like_test_dir(self.dir_name)

    @property
    def label(self):
        """表示用のソースセット名（属さないときは src/ のディレクトリ名）。"""
        return self.source_set or self.dir_name or ""

    def __repr__(self):
        return "SourceLocation(%r, %r, %r, %r)" % (self.module, self.source_set, self.kind, self.dir_name)


class SourceSetIndex:
    """どれかのバリアントに含まれるソースセットのディレクトリの索引。"""

    def __init__(self, root, modules):
        self.root = root
        self.modules = modules
        self.module_dirs = sorted(modules, key=len, reverse=True)
        entries = []
        for rel, mod in modules.items():
            names = mod.all_source_set_names()
            for n in mod.source_sets:
                if n not in names:
                    names.append(n)
            for name in names:
                for kind in KINDS:
                    for d in mod.dirs_for(name, kind):
                        p = os.path.normpath(os.path.join(rel, d)).replace(os.sep, "/")
                        if p.startswith("../"):
                            continue
                        entries.append((p, rel, name, kind))
        # 長いパスから照合する（src/main/java より flavors/paid/java の中の方を優先、など）
        entries.sort(key=lambda e: -len(e[0]))
        self.entries = entries

    def module_of(self, rel):
        for m in self.module_dirs:
            if m == "" or rel == m or rel.startswith(m + "/"):
                return m
        return None

    def classify(self, rel):
        rel = rel.replace(os.sep, "/")
        for p, mrel, name, kind in self.entries:
            if kind == "manifest":
                if rel == p:
                    return SourceLocation(mrel, name, kind)
            elif rel.startswith(p + "/"):
                return SourceLocation(mrel, name, kind)
        mod = self.module_of(rel)
        sub = rel[len(mod) + 1:] if mod else rel
        parts = sub.split("/")
        dir_name = parts[1] if len(parts) > 2 and parts[0] == "src" else None
        return SourceLocation(mod, None, None, dir_name)

    def classify_all(self, rel):
        """classify と同じだが、同じディレクトリが複数のソースセットに登録されているとき（test と androidTest の
        両方に追加した src/sharedTest/java など）は、そのすべてを返す。どこにも属さなければ classify の結果 1 つ。"""
        rel = rel.replace(os.sep, "/")
        hit = None
        out = []
        for p, mrel, name, kind in self.entries:
            if hit is not None and len(p) < len(hit):
                break
            if (kind == "manifest" and rel == p) or (kind != "manifest" and rel.startswith(p + "/")):
                if hit is None:
                    hit = p
                if p == hit and not any(o.source_set == name and o.module == mrel for o in out):
                    out.append(SourceLocation(mrel, name, kind))
        return out or [self.classify(rel)]

    def set_names(self, module_rel):
        mod = self.modules.get(module_rel)
        return mod.all_source_set_names() if mod else []


def module_label(modules, rel):
    if rel is None:
        return "(no-gradle)"
    mod = modules.get(rel)
    return mod.name if mod else (":" + rel.replace("/", ":") if rel else ":")
