#!/usr/bin/env python3
"""
android-stale-tests: Android プロジェクトの test / androidTest ソースセットから、
メンテナンスされておらずコンパイル・実行できない可能性が高いテストを静的に検出し、
ローカルで開ける単一 HTML（と CSV / JSON）に一覧化するツール。

- Python 3.8+ 標準ライブラリのみで動作（追加インストール不要・ネットワーク通信なし）
- ビルドせずに、ソース・リソース・Gradle ファイルを正規表現ベースで解析する
- 対象プロジェクトのファイルは読むだけで、書き換えない
- 主な検出内容
  - プロジェクト内に存在しないクラス・関数・パッケージの import
  - 存在しないメンバー（Foo.bar / mock した変数の repo.load() など）、見つからないクラス名
  - 引数の数・名前付き引数の名前が宣言に合わない呼び出し（Foo(...) / Foo.bar(...) / repo.load(...) など）
  - 存在しないリソース（R.string.x）、レイアウトがない ViewBinding
  - 参照できないクラス（別モジュールのテストや別のテストソースセットにしかない）
  - AndroidX 移行済みなのに残っている android.support、Kotlin synthetics、android.test の古い API
  - 依存関係にないテストライブラリ、JUnit 5 が有効になっていない、Robolectric なしの AndroidJUnit4
  - @Ignore / @Disabled、テストがないファイル、雛形のテスト、テスト対象が見つからないテスト
  - （--git）テスト対象より長く更新されていないテスト

- ビルドバリアント（フレーバー × ビルドタイプ）を考慮する（../android-common/android_variants.py を使う）
  - テストのファイルごとに、コンパイルされるバリアント（testFree なら free のバリアント）を求め、
    参照するクラス・メンバー・依存関係が、そのバリアントで使えるかを判定する
  - 一部のバリアントだけで見つからないもの（src/test から free にしかないクラスを使うなど）は、
    そのバリアントを付けて指摘する
  - sourceSets で追加したディレクトリ（flavors/paid/java など）も読む
  - --variant を指定すると、そのバリアントでコンパイルされるテストだけを、そのバリアントで判定する

使い方:
    python3 stale_tests.py <プロジェクトのルート> [-o 出力.html] [--csv 出力.csv] [--json 出力.json]
                           [--exclude 'legacy/*'] [--project-package com.example] [--git]
                           [--variant freeDebug] [--list-variants]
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
from collections import Counter, OrderedDict, defaultdict

TOOL_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(TOOL_DIR, os.pardir, "android-common"))
try:
    import android_variants as av
except ImportError:
    raise SystemExit("android-common/android_variants.py が見つかりません。"
                     "android-stale-tests と android-common を同じディレクトリに置いてください。")

TEMPLATE_PATH = os.path.join(TOOL_DIR, "template.html")
DATA_MARKER = "/*__STALE_TESTS_DATA__*/null"

ALWAYS_SKIP_DIRS = av.ALWAYS_SKIP_DIRS
OUTSIDE_SRC_SKIP_DIRS = av.OUTSIDE_SRC_SKIP_DIRS
BUILD_LOGIC_DIRS = {"buildSrc", "build-logic", "buildLogic", "build-conventions", "convention-plugins"}

SEV_ORDER = {"error": 0, "warning": 1, "info": 2}

# id: (既定の重要度, 名前, 説明)
RULES = OrderedDict([
    ("unresolved-import", ("error", "見つからない import",
                           "プロジェクト内のパッケージを指しているのに、クラス・関数・パッケージが見つからない import")),
    ("invisible-class", ("error", "参照できないクラス",
                         "クラスはあるが、別のモジュールのテストや別のテストソースセットにしかなく、このテストからは参照できない")),
    ("missing-generated", ("error", "生成元がない生成クラス",
                           "ViewBinding のレイアウトや、Safe Args の遷移先が見つからない")),
    ("missing-member", ("error", "存在しないメンバー",
                        "Foo.bar のように、プロジェクト内のクラス・object・companion・enum に存在しないメンバーを使っている")),
    ("argument-mismatch", ("error", "引数が合わない",
                           "コンストラクタ・Foo.bar(...)・トップレベル関数の呼び出しの引数の数・名前付き引数の名前が、"
                           "プロジェクト内の宣言（どのオーバーロードにも）に合わない")),
    ("support-library", ("error", "android.support の残り",
                         "AndroidX に移行済みのプロジェクトで android.support のクラスを使っている")),
    ("synthetics", ("error", "Kotlin synthetics",
                    "kotlinx.android.synthetic を使っている。kotlin-android-extensions は Kotlin 1.8 で削除された")),
    ("missing-instance-member", ("warning", "存在しないメンバー（変数経由）",
                                 "型がプロジェクト内のクラスの変数（mock した変数など）から、存在しない関数・プロパティを呼んでいる")),
    ("argument-mismatch-instance", ("warning", "引数が合わない（変数経由）",
                                    "型がプロジェクト内のクラスの変数（mock した変数など）からの呼び出しの引数の数・"
                                    "名前付き引数の名前が、宣言（どのオーバーロードにも）に合わない")),
    ("unresolved-type", ("warning", "見つからないクラス名",
                         "import も同じパッケージの宣言もないクラス名を使っている（外部のワイルドカード import があるファイルは調べない）")),
    ("missing-resource", ("warning", "存在しないリソース",
                          "R.string.x などのリソースがプロジェクト内に見つからない（ライブラリのリソースなら問題ない）")),
    ("missing-dependency", ("warning", "依存関係にないライブラリ",
                            "import しているテストライブラリが、モジュールの依存関係に見つからない、または別のテストソースセット用にしかない")),
    ("junit5-not-enabled", ("warning", "JUnit 5 が有効になっていない",
                            "JUnit 5 のテストがあるのに useJUnitPlatform() も android-junit5 プラグインもなく、テストが実行されない")),
    ("android-in-unit-test", ("warning", "Robolectric なしの Android テスト",
                              "src/test で AndroidJUnit4 や ApplicationProvider を使っているのに Robolectric の依存がない")),
    ("android-test-base", ("warning", "android.test の古い API",
                           "AndroidTestCase などの android.test の API。非推奨で、API 28 以降は useLibrary の指定が必要")),
    ("no-instrumentation-runner", ("warning", "testInstrumentationRunner がない",
                                   "androidTest があるのに testInstrumentationRunner の指定が見つからない")),
    ("old-instrumentation-runner", ("error", "古い testInstrumentationRunner",
                                    "AndroidX に移行済みなのに android.support.test のランナーを指定している")),
    ("not-in-build", ("warning", "ビルドに含まれないテスト",
                      "どのビルドバリアントのテスト用ソースセットにも入らない場所にあり、コンパイル・実行されない"
                      "（Gradle を読み取れていない場合もある）")),
    ("ignored", ("info", "無効化されたテスト", "@Ignore / @Disabled が付いている")),
    ("no-tests", ("info", "テストがない", "テストらしい名前なのに @Test などのテストが 1 つもない")),
    ("template-test", ("info", "雛形のテスト", "Android Studio がプロジェクト作成時に生成するサンプルのテスト")),
    ("subject-missing", ("info", "テスト対象が見つからない",
                         "FooTest の Foo にあたるクラス・ファイル・関数が、プロダクションコードに見つからない")),
    ("junit3", ("info", "JUnit 3 形式", "junit.framework.TestCase を継承している古い形式のテスト")),
    ("older-than-subject", ("info", "対象より古いテスト",
                            "（--git）テスト対象のファイルが更新されているのに、テストは長く更新されていない")),
])

STATUS_LABELS = OrderedDict([
    ("broken", "壊れている可能性が高い"),
    ("suspect", "要確認"),
    ("disabled", "無効化済み"),
    ("ok", "問題は見つからない"),
])

# import しているパッケージ → (ライブラリ名, 依存関係に現れるキーワード)。長い接頭辞を優先する
LIBRARIES = [
    ("org.junit.jupiter", "JUnit 5", ["junit.jupiter", "junit5", "android.junit5"]),
    ("org.junit.platform", "JUnit Platform", ["junit.platform", "junit.jupiter", "junit5"]),
    ("org.junit", "JUnit 4", ["junit"]),
    ("junit.framework", "JUnit", ["junit"]),
    ("org.mockito.kotlin", "mockito-kotlin", ["mockito.kotlin"]),
    ("com.nhaarman.mockitokotlin2", "mockito-kotlin (nhaarman)", ["mockitokotlin2", "mockito.kotlin"]),
    ("com.nhaarman.mockito_kotlin", "mockito-kotlin (nhaarman)", ["mockito.kotlin"]),
    ("org.mockito", "Mockito", ["mockito"]),
    ("io.mockk", "MockK", ["mockk"]),
    ("org.robolectric", "Robolectric", ["robolectric"]),
    ("com.google.common.truth", "Truth", ["truth"]),
    ("org.assertj", "AssertJ", ["assertj"]),
    ("org.hamcrest", "Hamcrest", ["hamcrest", "junit", "espresso"]),
    ("androidx.test.espresso", "Espresso", ["espresso"]),
    ("androidx.test.ext.junit", "androidx.test.ext:junit", ["ext.junit", "androidx.test.ext", "androidx.junit", "junit.ktx", "test.ext"]),
    ("androidx.test.ext.truth", "androidx.test.ext:truth", ["ext.truth", "androidx.test.ext", "test.ext"]),
    ("androidx.test.uiautomator", "UI Automator", ["uiautomator"]),
    ("androidx.test", "AndroidX Test", ["androidx.test", "espresso", "robolectric", "test.runner", "test.core",
                                        "test.rules", "androidx.junit", "test.ext"]),
    ("androidx.compose.ui.test", "Compose UI Test", ["ui.test", "compose.test"]),
    ("kotlinx.coroutines.test", "kotlinx-coroutines-test", ["coroutines.test"]),
    ("app.cash.turbine", "Turbine", ["turbine"]),
    ("io.kotest", "Kotest", ["kotest"]),
    ("kotlin.test", "kotlin-test", ["kotlin.test"]),
    ("androidx.arch.core.executor.testing", "androidx.arch.core:core-testing", ["core.testing", "arch.core"]),
    ("android.arch.core.executor.testing", "android.arch.core:core-testing", ["core.testing", "arch.core"]),
    ("okhttp3.mockwebserver", "MockWebServer", ["mockwebserver"]),
    ("mockwebserver3", "MockWebServer", ["mockwebserver"]),
    ("dagger.hilt.android.testing", "Hilt testing", ["hilt.android.testing"]),
    ("androidx.room.testing", "Room testing", ["room.testing"]),
    ("androidx.work.testing", "WorkManager testing", ["work.testing"]),
    ("androidx.navigation.testing", "Navigation testing", ["navigation.testing"]),
    ("androidx.fragment.app.testing", "Fragment testing", ["fragment.testing"]),
]

KOTEST_SPECS = {"StringSpec", "FunSpec", "DescribeSpec", "BehaviorSpec", "ShouldSpec", "WordSpec", "FreeSpec",
                "FeatureSpec", "ExpectSpec", "AnnotationSpec"}
JUNIT3_BASES = {"TestCase", "junit.framework.TestCase"}
ANDROID_TEST_BASES = {"AndroidTestCase", "InstrumentationTestCase", "ActivityInstrumentationTestCase2",
                      "ActivityUnitTestCase", "ApplicationTestCase", "ServiceTestCase", "ProviderTestCase2",
                      "LoaderTestCase", "SingleLaunchActivityTestCase", "ActivityTestCase", "SyncBaseInstrumentation"}
TEST_NAME_SUFFIXES = ["InstrumentationTest", "InstrumentedTest", "IntegrationTest", "RobolectricTest", "AndroidTest",
                      "UnitTest", "UiTest", "ScreenTest", "TestCase", "Tests", "Test", "Spec", "IT"]
TEMPLATE_TESTS = {"ExampleUnitTest", "ExampleInstrumentedTest"}

RES_FILE_TYPES = {"anim", "animator", "drawable", "font", "interpolator", "layout", "menu", "mipmap",
                  "navigation", "raw", "transition", "xml", "color"}
RES_TYPES = RES_FILE_TYPES | {"array", "attr", "bool", "dimen", "fraction", "id", "integer", "plurals", "string",
                              "style", "styleable"}
VALUE_TAGS = {"string": "string", "plurals": "plurals", "string-array": "array", "integer-array": "array",
              "array": "array", "color": "color", "dimen": "dimen", "style": "style", "integer": "integer",
              "bool": "bool", "fraction": "fraction", "attr": "attr", "drawable": "drawable"}

KOTLIN_BUILTINS = set("""
Any Unit Nothing String CharSequence Int Long Short Byte Double Float Boolean Char Number Array
IntArray LongArray ShortArray ByteArray DoubleArray FloatArray BooleanArray CharArray UInt ULong UByte UShort
UIntArray ULongArray UByteArray UShortArray List MutableList ArrayList Map MutableMap HashMap LinkedHashMap
Set MutableSet HashSet LinkedHashSet Collection MutableCollection Iterable MutableIterable Iterator
MutableIterator ListIterator MutableListIterator Sequence Pair Triple Comparable Comparator Enum Annotation
Throwable Exception RuntimeException Error IllegalArgumentException IllegalStateException NullPointerException
IndexOutOfBoundsException UnsupportedOperationException NoSuchElementException ClassCastException
ArithmeticException NumberFormatException ConcurrentModificationException AssertionError
KotlinNullPointerException UninitializedPropertyAccessException NotImplementedError TODO Lazy Result Regex
MatchResult MatchGroup RegexOption StringBuilder Appendable IntRange LongRange CharRange ClosedRange
OpenEndRange IntProgression LongProgression CharProgression Function Deprecated DeprecationLevel ReplaceWith
Suppress JvmStatic JvmField JvmOverloads JvmName JvmMultifileClass JvmSuppressWildcards JvmWildcard JvmInline
JvmRecord JvmDefault Throws Volatile Transient Synchronized Strictfp PublishedApi Target Retention
MustBeDocumented Repeatable AnnotationTarget AnnotationRetention OptIn RequiresOptIn ExperimentalStdlibApi
SinceKotlin UnsafeVariance DslMarker BuilderInference Metadata KotlinVersion LazyThreadSafetyMode
Object Integer Character Class ClassLoader Math StrictMath System Thread Runnable Process Runtime StringBuffer
Void AutoCloseable Cloneable Override SuppressWarnings SafeVarargs FunctionalInterface InterruptedException
CloneNotSupportedException ReflectiveOperationException ClassNotFoundException SecurityException
StackOverflowError OutOfMemoryError ThreadLocal InheritableThreadLocal Record ArrayIndexOutOfBoundsException
StringIndexOutOfBoundsException NegativeArraySizeException ExceptionInInitializerError LinkageError
NoClassDefFoundError VirtualMachineError InternalError Package Iterable Readable ThreadGroup
IllegalMonitorStateException NoSuchFieldException NoSuchMethodException InstantiationException
IllegalAccessException TypeNotPresentException EnumConstantNotPresentException AbstractMethodError
IncompatibleClassChangeError UnsatisfiedLinkError Deprecated StackTraceElement ProcessBuilder
""".split())

# どの型の変数にも使える名前（Any のメンバー・標準ライブラリの拡張関数）
ANY_MEMBERS = {"equals", "hashCode", "toString", "javaClass", "getClass", "let", "also", "apply", "run", "takeIf",
               "takeUnless", "to", "use", "isInitialized", "notify", "notifyAll", "wait", "clone", "finalize",
               "compareTo", "invoke", "ifEmpty", "orEmpty"}
ENUM_MEMBERS = {"name", "ordinal", "values", "valueOf", "entries", "compareTo", "declaringClass",
                "getDeclaringClass"}
STATIC_EXTRA = {"class", "java", "this", "super", "serializer", "CREATOR", "Companion", "INSTANCE"}
CLOSED_SUPERS = {"Any", "Object", "Serializable", "java.io.Serializable", "Cloneable"}
JAVA_KEYWORDS = {"if", "for", "while", "switch", "catch", "return", "new", "synchronized", "throw", "else", "do",
                 "try", "case", "assert", "super", "this", "instanceof", "default", "throws", "finally"}

GENERATED_RE = re.compile(
    r"^(?:R|BR|BuildConfig|Manifest|Dagger\w+|Hilt_\w+|"
    r"\w+_(?:Factory|MembersInjector|Impl|HiltModules\w*|GeneratedInjector|ComponentTreeDeps|AssistedFactory\w*)|"
    r"\w+(?:Binding|BindingImpl|Directions|Args|JsonAdapter|OuterClass|Grpc))$")

PACKAGE_RE = re.compile(r"^[ \t]*package[ \t]+([\w.]+)", re.MULTILINE)
IMPORT_RE = re.compile(r"^[ \t]*import[ \t]+(static[ \t]+)?(\w+(?:\.\w+)*)(\.\*)?(?:[ \t]+as[ \t]+(\w+))?",
                       re.MULTILINE)
DECL_RE = re.compile(r"(?<![\w.:$@])(class|interface|object|enum(?!\s+class\b)|record|typealias)\s+([A-Za-z_]\w*)")
ANNOTATION_DECL_RE = re.compile(r"@interface\s+([A-Za-z_]\w*)")
COMPANION_RE = re.compile(r"(?<![\w.$])companion\s+object\b(?:[ \t]+([A-Za-z_]\w*))?")
K_FUN_RE = re.compile(r"(?<![\w.$])fun\s+(?:<([^>]*)>\s*)?((?:\w+(?:<[^>]*>)?\??\.)*)([A-Za-z_]\w*)\s*\(")
K_PROP_RE = re.compile(r"(?<![\w.$])(?:val|var)\s+(?:<([^>]*)>\s*)?((?:\w+(?:<[^>]*>)?\??\.)*)([A-Za-z_]\w*)")
CTOR_PROP_RE = re.compile(r"(?<![\w$])(?:val|var)\s+([A-Za-z_]\w*)")
J_METHOD_RE = re.compile(r"(?<![\w.$])([A-Za-z_]\w*)\s*\([^(){};]*\)\s*(?:throws\s+[\w.,\s]+)?(?:\{|;|default\b)")
J_FIELD_RE = re.compile(r"(?<=[\w>\]])\s+([A-Za-z_]\w*)\s*(?==[^=]|;|,)")
TEST_ANN_RE = re.compile(r"(?<![\w.])@(?:org\.junit\.(?:jupiter\.api\.)?)?"
                         r"(?:Test|ParameterizedTest|RepeatedTest|TestFactory|TestTemplate)\b")
IGNORE_RE = re.compile(r"(?<![\w.])@(?:org\.junit\.(?:jupiter\.api\.)?)?(?:Ignore|Disabled)\b")
JUNIT3_METHOD_RE = re.compile(r"(?<![\w.])(?:fun|void)\s+(test\w*)\s*\(")
CAP_RE = re.compile(r"(?<![\w.$])([A-Z]\w*)")
DECLNAME_RE = re.compile(r"(?<![\w.$])(?:val|var|fun|class|interface|object|typealias|enum|record)\s+"
                         r"(?:<[^>]*>\s*)?(?:[\w.]+\.)?([A-Za-z_]\w*)")
J_VARDECL_RE = re.compile(r"(?<![\w.$])([A-Z][\w.]*)(?:\s*<[^;=(){}]*>)?(?:\s*\[\s*\])*\s+([a-z_]\w*)\s*(?=[=;,):])")
K_TYPED_RE = re.compile(r"(?<![\w.$])([a-z_]\w*)\s*:\s*([A-Z]\w*(?:\.[A-Z]\w*)*)")
K_INIT_RE = re.compile(r"(?<![\w.$])(?:val|var)\s+([a-z_]\w*)\s*=\s*(?:"
                       r"(?:mockk|mock|spyk|spy|relaxedMockk|mockkClass)\s*<\s*([A-Z]\w*)|"
                       r"(?:mockk|mock|spy|mockkClass)\s*\(\s*([A-Z]\w*)\s*(?:::class|\.class)|"
                       r"([A-Z]\w*)\s*\()")
TPARAM_RE = re.compile(r"(?:\bfun\s*|\b(?:class|interface)\s+\w+\s*|"
                       r"\b(?:public|private|protected|static|final|abstract|synchronized)\s+)<([^<>]*(?:<[^<>]*>[^<>]*)*)>")


# ---------------------------------------------------------------------------
# 前処理
# ---------------------------------------------------------------------------
def _blank(s):
    return "".join("\n" if ch == "\n" else " " for ch in s)


def tokenize(src, kotlin, literals=None):
    """コメントと文字列・文字リテラルを空白にした本文を返す。位置は保持する。
    literals: リストを渡すと、文字列・文字リテラルの (始まり, 終わり) を足す（引数の数を数えるため）。"""
    def lit(t):
        if literals is not None:
            literals.append((i, i + len(t)))
        return _blank(t)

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
            j = i + len(delim)
            while j < n:
                if src.startswith(delim, j):
                    break
                if src[j] == "\\" and (not raw or not kotlin):
                    j += 2
                    continue
                if src[j] == "\n" and not raw:
                    break
                j += 1
            end = min(j + len(delim), n) if src.startswith(delim, j) else min(j, n)
            out.append(lit(src[i:end]))
            i = end
        elif c == "'":
            j = i + 1
            while j < n and src[j] != "'" and src[j] != "\n":
                j += 2 if src[j] == "\\" else 1
            j = min(j + 1, n)
            out.append(lit(src[i:j]))
            i = j
        else:
            out.append(c)
            i += 1
    code = "".join(out)
    if kotlin:
        # `テスト名` のようなバッククォートの名前は、中の語を拾わないように _ で埋める
        code = re.sub(r"`[^`\n]*`", lambda m: "_" * len(m.group(0)), code)
    return code


def line_at(text, pos):
    return text.count("\n", 0, pos) + 1


def match_brace(code, start):
    depth = 0
    for j in range(start, len(code)):
        c = code[j]
        if c == "{":
            depth += 1
        elif c == "}":
            depth -= 1
            if depth == 0:
                return j
    return len(code)


def flat_view(code, lo, hi):
    """code[lo:hi] のうち、入れ子の { } の中身を空白にしたもの（最初の階層の { } は残す）。"""
    out, depth = [], 0
    for j in range(lo, hi):
        c = code[j]
        if c == "{":
            depth += 1
            out.append("{" if depth == 1 else " ")
        elif c == "}":
            out.append("}" if depth == 1 else " ")
            depth = max(0, depth - 1)
        elif depth == 0 or c == "\n":
            out.append(c)
        else:
            out.append(" ")
    return "".join(out)


def split_top(s, sep=","):
    parts, depth, cur = [], 0, []
    for ch in s:
        if ch in "(<[{":
            depth += 1
        elif ch in ")>]}":
            depth = max(0, depth - 1)
        if ch == sep and depth == 0:
            parts.append("".join(cur))
            cur = []
        else:
            cur.append(ch)
    parts.append("".join(cur))
    return [p.strip() for p in parts if p.strip()]


def strip_generics(s):
    prev = None
    while prev != s:
        prev = s
        s = re.sub(r"<[^<>]*>", "", s)
    return s


GENERIC_ARGS_RE = re.compile(r"(?<=[\w?])<[\w\s,.?*:]*>")


def match_paren(code, start):
    """code[start] の '(' に対応する ')' の位置。見つからない・対応が崩れているときは -1。"""
    depth = 0
    for j in range(start, len(code)):
        c = code[j]
        if c in "([{":
            depth += 1
        elif c in ")]}":
            depth -= 1
            if depth == 0:
                return j if c == ")" else -1
            if depth < 0:
                return -1
    return -1


def split_args(s):
    """引数・仮引数の並びを、最上位の ',' で分ける。型引数（List<A, B>）と関数型の -> の中では分けない。
    a < b のような比較は、< の前に空白があれば型引数とみなさない。"""
    s = s.replace("->", "  ")
    prev = None if "<" in s else s
    while prev != s:
        prev = s
        s = GENERIC_ARGS_RE.sub(lambda m: " " * len(m.group(0)), s)
    parts, depth, start = [], 0, 0
    for k, ch in enumerate(s):
        if ch in "([{":
            depth += 1
        elif ch in ")]}":
            depth = max(0, depth - 1)
        elif ch == "," and depth == 0:
            parts.append((start, k))
            start = k + 1
    parts.append((start, len(s)))
    return [s[a:b].strip() for a, b in parts if s[a:b].strip()]


def _has_default(part):
    depth = 0
    for k, ch in enumerate(part):
        if ch in "([{":
            depth += 1
        elif ch in ")]}":
            depth = max(0, depth - 1)
        elif ch == "=" and depth == 0 and part[k + 1:k + 2] != "=" and part[k - 1:k] not in ("=", "!", "<", ">"):
            return True
    return False


ANNOTATION_USE_RE = re.compile(r"@[\w.]+(?::[\w.]+)?(?:\s*\((?:[^()]|\([^()]*\))*\))?")
K_PARAM_RE = re.compile(r"\s*(?:(?:vararg|noinline|crossinline|val|var|private|protected|internal|public|override|"
                        r"open|final|lateinit)\s+)*([A-Za-z_]\w*)\s*:")


def parse_params(s, kotlin):
    """仮引数の並びを [(名前, 既定値があるか, vararg か)] にする。読み取れなければ None。"""
    params = []
    for part in split_args(s):
        part = ANNOTATION_USE_RE.sub(" ", part)
        if kotlin:
            m = K_PARAM_RE.match(part)
            if not m:
                return None
            params.append((m.group(1), _has_default(part), bool(re.search(r"(?<![\w$])vararg\b", part))))
        else:
            m = re.search(r"([A-Za-z_]\w*)\s*(?:\[\s*\]\s*)*$", part)
            if not m or len(re.findall(r"[A-Za-z_][\w.]*", part)) < 2:
                return None
            params.append((m.group(1), False, "..." in part))
    return params


_CONT_RE = re.compile(r"[ \t\n]*(?::|,|where\b|\{|\)|by\b|extends\b|implements\b)")


def scan_header(code, i, kotlin):
    """クラス名の直後 i からヘッダーを読み、(ヘッダーの終わり, 本体の '{' の位置 or None) を返す。"""
    n = len(code)
    paren = angle = 0
    j = i
    while j < n:
        c = code[j]
        if c in "([":
            paren += 1
        elif c in ")]":
            paren = max(0, paren - 1)
        elif paren == 0 and c == "<":
            angle += 1
        elif paren == 0 and c == ">" and angle > 0 and code[j - 1] != "-":
            angle -= 1
        elif paren == 0 and angle == 0:
            if c == "{":
                return j, j
            if c in ";}=":
                return j, None
            if kotlin and c == "\n":
                prev = code[i:j].rstrip()
                if not (prev.endswith((":", ",")) or prev == "" or _CONT_RE.match(code, j)):
                    return j, None
        j += 1
    return n, None


def parse_supers(header, kotlin):
    """ヘッダーから親クラス・インターフェースの名前のリストを返す。"""
    result = []
    if kotlin:
        paren = angle = 0
        colon = -1
        for k, ch in enumerate(header):
            if ch in "([":
                paren += 1
            elif ch in ")]":
                paren = max(0, paren - 1)
            elif paren == 0 and ch == "<":
                angle += 1
            elif paren == 0 and ch == ">" and angle > 0 and header[k - 1] != "-":
                angle -= 1
            elif paren == 0 and angle == 0 and ch == ":":
                colon = k
                break
        if colon < 0:
            return []
        rest = re.split(r"\bwhere\b", header[colon + 1:])[0]
        for entry in split_top(rest):
            entry = re.sub(r"^(?:@[\w.]+(?:\([^)]*\))?\s*)+", "", entry)
            entry = re.split(r"\bby\b", entry)[0]
            m = re.match(r"([\w.]+)", entry)
            if m:
                result.append(m.group(1))
    else:
        h = strip_generics(header)
        m = re.search(r"\bextends\s+([\w.\s,]+?)(?=\bimplements\b|$)", h)
        if m:
            result += [x.strip() for x in m.group(1).split(",") if x.strip()]
        m = re.search(r"\bimplements\s+([\w.\s,]+)", h)
        if m:
            result += [x.strip() for x in m.group(1).split(",") if x.strip()]
    return result


def read_text(path):
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            s = f.read()
    except OSError as e:
        print("読み込めませんでした: %s (%s)" % (path, e), file=sys.stderr)
        return ""
    if s.startswith("\ufeff"):
        s = s[1:]
    return s.replace("\r\n", "\n").replace("\r", "\n")


def norm_dep(s):
    """依存関係の照合用に、区切り文字をそろえた小文字の文字列にする。"""
    return "." + re.sub(r"[-_.:/()\"'\s,+]+", ".", s.lower()) + "."


def norm_key(s):
    return s.lower().replace("-", ".").replace("_", ".")


def binding_name(layout):
    return "".join(p[:1].upper() + p[1:] for p in layout.split("_") if p) + "Binding"


# ---------------------------------------------------------------------------
# ソースセット
# ---------------------------------------------------------------------------
def source_set_of(rel):
    parts = rel.split("/")
    if "src" in parts:
        i = parts.index("src")
        if i + 1 < len(parts) - 1:
            return parts[i + 1]
    return None


def set_kind(sset, shared_names=()):
    """登録されていないディレクトリ名からの推定。テストかどうかは共通の接頭辞の規則（test・testFree は
    テスト、testdata・latest はテストではない）で判定する。"""
    if sset is None:
        return "main"
    if sset in shared_names or sset.lower().startswith("sharedtest"):
        return "shared"
    return {"test": "test", "androidTest": "androidTest", "testFixtures": "fixtures"}.get(av.test_kind(sset), "main")


TEST_KINDS = ("test", "androidTest", "shared")


def module_of(rel, module_dirs):
    parts = rel.split("/")
    for k in range(len(parts) - 1, -1, -1):
        cand = "/".join(parts[:k])
        if cand in module_dirs:
            return cand
    return None


def module_name(mdir):
    if mdir is None:
        return "(no-gradle)"
    return ":" + mdir.replace("/", ":") if mdir else ":"


# ---------------------------------------------------------------------------
# Kotlin / Java の解析
# ---------------------------------------------------------------------------
class Sig(object):
    """関数・コンストラクタの引数の並び。params: (名前, 既定値があるか, vararg か) のタプル。"""
    __slots__ = ("params", "kotlin")

    def __init__(self, params, kotlin):
        self.params = tuple(params)
        self.kotlin = kotlin

    def text(self, name):
        return "%s(%s)" % (name, ", ".join(("vararg " if v else "") + n + (" = …" if dflt else "")
                                           for n, dflt, v in self.params))


class Decl(object):
    __slots__ = ("name", "fqn", "pkg", "ctx", "keyword", "kinds", "supers", "members", "nested", "outer",
                 "line", "start", "hdr_end", "body", "end", "funcs", "props", "ctors", "unknown")

    def __init__(self, **kw):
        self.kinds = set()
        self.supers = []
        self.members = set()
        self.funcs = defaultdict(list)   # 関数名 → [Sig]
        self.props = set()               # プロパティ・フィールドの名前（関数型のプロパティの呼び出しは調べない）
        self.ctors = None                # [Sig]（None: コンストラクタを調べない）
        self.unknown = set()             # 宣言の引数を読み取れなかった関数名
        self.nested = {}
        self.outer = None
        self.body = None
        for k, v in kw.items():
            setattr(self, k, v)

    @property
    def display(self):
        names, c = [], self
        while c is not None:
            names.append(c.name)
            c = c.outer
        return ".".join(reversed(names))


class FileCtx(object):
    __slots__ = ("rel", "module", "sset", "skind", "kotlin", "text", "code", "pkg", "imports", "explicit",
                 "wildcards", "decls", "toplevel", "lines", "mask", "outside", "topfuncs", "literals")

    def __init__(self, **kw):
        self.literals = ()
        self.topfuncs = defaultdict(list)   # Kotlin のトップレベル関数（拡張関数を除く）の名前 → [Sig]
        self.mask = 0          # 本番のファイル: 宣言が存在するバリアント。テストのファイル: コンパイルされるバリアント
        self.outside = False   # どのバリアントのソースセットにも入らない場所
        for k, v in kw.items():
            setattr(self, k, v)

    def line_text(self, line):
        if self.lines is None:
            self.lines = self.text.split("\n")
        if 1 <= line <= len(self.lines):
            s = self.lines[line - 1].strip()
            return s if len(s) <= 200 else s[:200] + "…"
        return ""


def _add_members_kotlin(view, members, ext, generic_ext, toplevel=False):
    for rx in (K_FUN_RE, K_PROP_RE):
        for m in rx.finditer(view):
            _record_member(m.group(1), m.group(2), m.group(3), members, ext, generic_ext)
            if toplevel and m.group(2):
                members.add(m.group(3))  # トップレベルの拡張関数は名前で import できる


def _record_member(tparams, recv, name, members, ext, generic_ext):
    recv = (recv or "").rstrip(".")
    if not recv:
        if members is not None:
            members.add(name)
            _add_accessors(name, members)
        return
    base = strip_generics(recv).rstrip("?")
    tps = {p.strip().split(":")[0].strip() for p in (tparams or "").split(",") if p.strip()}
    if base in tps or re.match(r"^[A-Z]$", base):
        generic_ext.add(name)
        return
    if base.endswith(".Companion"):
        base = base[:-len(".Companion")]
    ext[base.rsplit(".", 1)[-1]].add(name)


def _add_accessors(name, members):
    """Kotlin のプロパティと Java のゲッター・セッターを相互に引けるようにする。"""
    cap = name[:1].upper() + name[1:]
    if name.startswith("is") and len(name) > 2 and name[2:3].isupper():
        members.add("set" + name[2:])
    members.add("get" + cap)
    members.add("set" + cap)
    m = re.match(r"^(get|set|is)([A-Z]\w*)$", name)
    if m:
        prop = m.group(2)[:1].lower() + m.group(2)[1:]
        members.add(prop)
        if m.group(1) == "is":
            members.add(name)


def _enum_entries(view):
    head = view.split(";", 1)[0]
    if "{" in head:
        head = head.split("{", 1)[0] if head.strip().startswith("{") else head
    out = []
    for item in split_top(head):
        m = re.match(r"^(?:@\w+(?:\([^)]*\))?\s*)*([A-Za-z_]\w*)", item)
        if m:
            out.append(m.group(1))
    return out


def parse_source(text, rel, module, sset, skind, kotlin, ext, generic_ext):
    literals = []
    code = tokenize(text, kotlin, literals)
    pm = PACKAGE_RE.search(code)
    pkg = pm.group(1) if pm else ""
    imports, explicit, wildcards = [], {}, []
    for m in IMPORT_RE.finditer(code):
        fq, wildcard, alias = m.group(2), bool(m.group(3)), m.group(4)
        imp = {"fq": fq, "wildcard": wildcard, "alias": alias, "static": bool(m.group(1)),
               "line": line_at(code, m.start(2))}
        imports.append(imp)
        if wildcard:
            wildcards.append(fq)
        else:
            explicit[alias or fq.rsplit(".", 1)[-1]] = fq
    ctx = FileCtx(rel=rel, module=module, sset=sset, skind=skind, kotlin=kotlin, text=text, code=code, pkg=pkg,
                  imports=imports, explicit=explicit, wildcards=wildcards, decls=[], toplevel=set(), lines=None,
                  literals=literals)

    decls = []
    for m in DECL_RE.finditer(code):
        kw, name = m.group(1), m.group(2)
        if kw == "enum" and name == "class":
            continue
        if kw in ("object", "typealias") and not kotlin:
            continue
        if kw == "record" and kotlin:
            continue
        before = code[max(0, m.start() - 60):m.start()]
        d = Decl(name=name, pkg=pkg, ctx=ctx, keyword=kw, line=line_at(code, m.start(2)), start=m.start())
        if kw == "typealias":
            d.kinds.add("typealias")
            d.hdr_end = d.end = m.end()
            decls.append(d)
            continue
        if kw == "enum" or re.search(r"\benum\s+$", before):
            d.kinds.add("enum")
        if kotlin and re.search(r"\bdata\s+(?:\w+\s+)*$", before):
            d.kinds.add("data")
        if kotlin and re.search(r"\bannotation\s+(?:\w+\s+)*$", before):
            d.kinds.add("annotation")
        if kw == "object":
            d.kinds.add("object")
        if kw == "interface":
            d.kinds.add("interface")
        hdr_end, body = scan_header(code, m.end(), kotlin)
        d.hdr_end, d.body = hdr_end, body
        d.end = match_brace(code, body) if body is not None else hdr_end
        header = code[m.end():hdr_end]
        d.supers = parse_supers(header, kotlin)
        if kotlin:
            paren = re.match(r"\s*(?:<[^{]*?>\s*)?(?:[\w@\s()]*?constructor\s*)?\(", header)
            if paren:
                close = header.find(")", paren.end())
                for pm2 in CTOR_PROP_RE.finditer(header[paren.end() - 1:close if close >= 0 else len(header)]):
                    d.members.add(pm2.group(1))
                    d.props.add(pm2.group(1))
                    _add_accessors(pm2.group(1), d.members)
                pclose = match_paren(header, paren.end() - 1)
                params = parse_params(header[paren.end():pclose], True) if pclose >= 0 else None
                d.ctors = [Sig(params, True)] if params is not None else None
                if params is not None and "data" in d.kinds:
                    d.funcs["copy"].append(Sig([(n, True, False) for n, _, _ in params], True))
            else:
                d.ctors = []   # 主コンストラクタなし（あとで副コンストラクタを足す）
        elif kw == "record":
            pm2 = re.match(r"\s*(?:<[^>]*>)?\s*\(([^)]*)\)", header)
            d.ctors = []
            if pm2:
                for p in split_top(pm2.group(1)):
                    nm = re.findall(r"([A-Za-z_]\w*)\s*$", p)
                    if nm:
                        d.members.add(nm[0])
                params = parse_params(pm2.group(1), False)
                d.ctors = [Sig(params, False)] if params is not None else None
        else:
            d.ctors = []
        decls.append(d)
    for m in ANNOTATION_DECL_RE.finditer(code):
        hdr_end, body = scan_header(code, m.end(), kotlin)
        d = Decl(name=m.group(1), pkg=pkg, ctx=ctx, keyword="annotation", line=line_at(code, m.start(1)),
                 start=m.start(), hdr_end=hdr_end, body=body)
        d.end = match_brace(code, body) if body is not None else hdr_end
        d.kinds.add("annotation")
        decls.append(d)
    if kotlin:
        for m in COMPANION_RE.finditer(code):
            hdr_end, body = scan_header(code, m.end(), kotlin)
            d = Decl(name=m.group(1) or "Companion", pkg=pkg, ctx=ctx, keyword="object",
                     line=line_at(code, m.start()), start=m.start(), hdr_end=hdr_end, body=body)
            d.end = match_brace(code, body) if body is not None else hdr_end
            d.kinds.update(("object", "companion"))
            d.supers = parse_supers(code[m.end():hdr_end], kotlin)
            decls.append(d)
    decls.sort(key=lambda x: x.start)

    for d in decls:
        best = None
        for o in decls:
            if o is not d and o.body is not None and o.body < d.start < o.end:
                if best is None or o.body > best.body:
                    best = o
        d.outer = best
        if best is not None:
            best.nested[d.name] = d
            if "companion" in d.kinds:
                best.kinds.add("has-companion")
    views = {}
    for d in decls:
        d.fqn = ".".join(x for x in [pkg, d.display] if x)
        if d.body is None:
            continue
        view = views[id(d)] = flat_view(code, d.body + 1, d.end)
        if kotlin:
            _add_members_kotlin(view, d.members, ext, generic_ext)
        else:
            for m in J_METHOD_RE.finditer(view):
                if m.group(1) not in JAVA_KEYWORDS:
                    d.members.add(m.group(1))
                    _add_accessors(m.group(1), d.members)
            for m in J_FIELD_RE.finditer(view):
                if m.group(1) not in JAVA_KEYWORDS:
                    d.members.add(m.group(1))
        if "enum" in d.kinds:
            d.members.update(_enum_entries(view))
    for d in decls:
        _collect_sigs(d, views.get(id(d)), kotlin, decls)
    # companion の中身は外側のクラスのメンバーとしても扱う（Foo.bar で使えるため）
    for d in decls:
        if "companion" in d.kinds and d.outer is not None:
            d.outer.members |= d.members
            d.outer.nested.update(d.nested)
            for k, v in d.funcs.items():
                d.outer.funcs[k].extend(v)
            d.outer.props |= d.props
            d.outer.unknown |= d.unknown

    if kotlin:
        top = flat_view(code, 0, len(code))
        for d in decls:  # クラスのヘッダー（コンストラクタの val など）はトップレベルの宣言ではない
            if d.outer is None:
                top = top[:d.start] + _blank(top[d.start:d.hdr_end]) + top[d.hdr_end:]
        local_members = set()
        _add_members_kotlin(top, local_members, ext, generic_ext, toplevel=True)
        ctx.toplevel = local_members
        unknown = set()
        _kotlin_sigs(top, ctx.topfuncs, unknown)
        for name in unknown:
            ctx.topfuncs[name].append(None)
    ctx.decls = decls
    return ctx


def _kotlin_sigs(view, funcs, unknown):
    """view（入れ子の { } を空白にしたもの）から、レシーバーのない fun の引数の並びを集める。"""
    for m in K_FUN_RE.finditer(view):
        if m.group(2):
            continue
        close = match_paren(view, m.end() - 1)
        params = parse_params(view[m.end():close], True) if close >= 0 else None
        if params is None:
            unknown.add(m.group(3))
        else:
            funcs[m.group(3)].append(Sig(params, True))


J_CALLABLE_RE = re.compile(r"(?<![\w.$@])([A-Za-z_]\w*)\s*\(")
J_AFTER_DECL_RE = re.compile(r"\s*(?:throws\s+[\w.,\s]+?)?\s*(?:\{|;|default\b)")
J_MODIFIERS = {"public", "private", "protected"}


def _java_sigs(d, view):
    """Java のクラスの本体（flat_view）から、メソッドとコンストラクタの引数の並びを集める。"""
    for m in J_CALLABLE_RE.finditer(view):
        name = m.group(1)
        if name in JAVA_KEYWORDS:
            continue
        close = match_paren(view, m.end() - 1)
        if close < 0 or not J_AFTER_DECL_RE.match(view, close + 1):
            continue
        before = view[:m.start()].rstrip()
        pw = re.search(r"([\w$]+)$", before)
        if name == d.name:
            if not (before == "" or before[-1] in "{};)" or (pw and pw.group(1) in J_MODIFIERS)):
                continue
        elif not before or not (before[-1] in ">]" or (pw and pw.group(1) not in ("new", "return", "throw", "else"))):
            continue
        params = parse_params(view[m.end():close], False)
        if name != d.name:
            d.members.add(name)   # J_METHOD_RE は引数に ( ) のあるメソッド（@Named("x") など）を拾えない
            _add_accessors(name, d.members)
        if name == d.name:
            if params is None or d.ctors is None:
                d.ctors = None
            else:
                d.ctors.append(Sig(params, False))
        elif params is None:
            d.unknown.add(name)
        else:
            d.funcs[name].append(Sig(params, False))


def _collect_sigs(d, view, kotlin, decls):
    """宣言 d の関数・コンストラクタの引数の並びと、プロパティの名前を集める。view: d の本体の flat_view。"""
    if d.kinds & {"interface", "object", "annotation", "enum", "typealias", "companion"}:
        d.ctors = None
    if d.body is None:
        if d.ctors == [] and not kotlin and d.keyword == "class":
            d.ctors = [Sig((), False)]
        elif d.ctors == [] and kotlin:
            d.ctors = [Sig((), True)]
        return
    lo = d.body + 1
    # 入れ子のクラスのヘッダー（constructor(...) など）は、このクラスのものではない
    for o in decls:
        if o.outer is d:
            a, b = max(o.start - lo, 0), max(o.hdr_end - lo, 0)
            view = view[:a] + _blank(view[a:b]) + view[b:]
    if kotlin:
        _kotlin_sigs(view, d.funcs, d.unknown)
        for m in K_PROP_RE.finditer(view):
            if not m.group(2):
                d.props.add(m.group(3))
        if d.ctors is not None:
            for m in re.finditer(r"(?<![\w.$])constructor\s*\(", view):
                close = match_paren(view, m.end() - 1)
                params = parse_params(view[m.end():close], True) if close >= 0 else None
                if params is None:
                    d.ctors = None
                    break
                d.ctors.append(Sig(params, True))
        if d.ctors == []:
            d.ctors = [Sig((), True)]
    else:
        _java_sigs(d, view)
        if d.ctors == []:
            d.ctors = [Sig((), False)]


def parse_aidl(text, rel, module, sset, skind):
    code = tokenize(text, False)
    pm = PACKAGE_RE.search(code)
    pkg = pm.group(1) if pm else ""
    ctx = FileCtx(rel=rel, module=module, sset=sset, skind=skind, kotlin=False, text=text, code=code, pkg=pkg,
                  imports=[], explicit={}, wildcards=[], decls=[], toplevel=set(), lines=None)
    for m in re.finditer(r"(?<![\w.])(?:interface|parcelable)\s+([A-Za-z_]\w*)", code):
        d = Decl(name=m.group(1), pkg=pkg, ctx=ctx, keyword="aidl", line=line_at(code, m.start(1)),
                 start=m.start(), hdr_end=m.end(), end=m.end())
        d.kinds.add("aidl")
        d.fqn = ".".join(x for x in [pkg, d.name] if x)
        ctx.decls.append(d)
    return ctx


# ---------------------------------------------------------------------------
# Gradle
# ---------------------------------------------------------------------------
class Catalog(object):
    def __init__(self):
        self.libs = {}
        self.bundles = {}


def parse_catalog(text):
    cat = Catalog()
    section = None
    lines = text.split("\n")
    i = 0
    while i < len(lines):
        raw = lines[i].split("#", 1)[0].rstrip()
        i += 1
        sm = re.match(r"^\s*\[([\w.-]+)\]\s*$", raw)
        if sm:
            section = sm.group(1)
            continue
        km = re.match(r"^\s*([\w.-]+)\s*=\s*(.*)$", raw)
        if not km:
            continue
        key, val = norm_key(km.group(1)), km.group(2)
        if section == "libraries":
            mm = re.search(r"module\s*=\s*\"([^\"]+)\"", val)
            if mm:
                cat.libs[key] = mm.group(1)
            else:
                g = re.search(r"group\s*=\s*\"([^\"]+)\"", val)
                n = re.search(r"name\s*=\s*\"([^\"]+)\"", val)
                if g and n:
                    cat.libs[key] = g.group(1) + ":" + n.group(1)
                else:
                    s = re.match(r"\s*\"([^\"]+)\"", val)
                    if s:
                        cat.libs[key] = s.group(1)
        elif section == "bundles":
            buf = val
            while "]" not in buf and i < len(lines):
                buf += " " + lines[i].split("#", 1)[0]
                i += 1
            cat.bundles[key] = [norm_key(x) for x in re.findall(r"\"([^\"]+)\"", buf)]
    return cat


# KTS の "testFreeImplementation"(...) のような引用符付きの設定名も読む
DEP_RE = re.compile(r"(?:^|[{;])[ \t]*(?:\"([A-Za-z]\w*)\"[ \t]*(?=\()|([A-Za-z]\w*))[ \t]*(?:\(|[ \t])[ \t]*([^\n;{}]*)",
                    re.MULTILINE)
CONFIG_SUFFIX_RE = re.compile(r"(Implementation|Api|CompileOnly|RuntimeOnly|Compile)$")
PROJECT_DEP_RE = re.compile(r"project\s*\(\s*(?:path\s*[:=]\s*)?[\"']([^\"']+)[\"']")
DOTTED_RE = re.compile(r"(?<![\w.$])([A-Za-z]\w*)((?:\.[A-Za-z_]\w*)+)")
EXT_VALUE_RE = re.compile(r"[\"']?([A-Za-z_]\w*)[\"']?\s*[:=]\s*[\"']([^\"'$\s]+:[^\"'\s]+)[\"']")


def dep_source_set(cfg):
    """設定名から、依存関係を追加するソースセットの名前（testFreeImplementation → testFree、implementation → main）。"""
    base = CONFIG_SUFFIX_RE.sub("", cfg) if cfg[:1].islower() else cfg
    if base == cfg:
        base = re.sub(r"(implementation|api|compileOnly|runtimeOnly|compile)$", "", cfg)
    return base or "main"


def dep_category(cfg):
    low = cfg.lower()
    if not low.endswith(("implementation", "api", "compileonly", "runtimeonly", "compile")):
        return None
    if low.startswith("androidtest"):
        return "android"
    if low.startswith("testfixtures"):
        return "fixtures"
    if low.startswith("test"):
        return "unit"
    return "prod"


class Module(object):
    def __init__(self, mdir, text):
        self.dir = mdir
        self.name = module_name(mdir)
        self.text = text
        self.norm = norm_dep(text)
        self.deps = defaultdict(list)          # 区分 → [(照合用の文字列, ソースセット名)]
        self.unresolved = set()                # 解決できない参照がある区分
        self.project_refs = defaultdict(set)   # 区分 → {(モジュール名, ソースセット名)}
        self.shared_sets = set(re.findall(r"src/(\w+)/", text))


def parse_dependencies(mod, catalogs, ext_values):
    for m in DEP_RE.finditer(mod.text):
        cfg = m.group(1) or m.group(2)
        cat = dep_category(cfg)
        if cat is None:
            continue
        sset = dep_source_set(cfg)
        raw = m.group(3)
        coords = re.findall(r"[\"']([^\"']+)[\"']", raw)
        for pm in PROJECT_DEP_RE.finditer(raw):
            mod.project_refs[cat].add((pm.group(1) if pm.group(1).startswith(":") else ":" + pm.group(1), sset))
        stripped = re.sub(r"[\"'][^\"']*[\"']", " ", PROJECT_DEP_RE.sub("", raw))
        for dm in DOTTED_RE.finditer(stripped):
            acc, rest = dm.group(1), dm.group(2)[1:]
            if acc in catalogs:
                c = catalogs[acc]
                if rest.startswith("bundles."):
                    for k in c.bundles.get(norm_key(rest[8:]), []):
                        if k in c.libs:
                            coords.append(c.libs[k])
                elif norm_key(rest) in c.libs:
                    coords.append(c.libs[norm_key(rest)])
                else:
                    mod.unresolved.add(cat)
            elif acc == "projects":
                mod.project_refs[cat].add(("~" + re.sub(r"[-_:.]", "", rest.lower()), sset))
            elif acc in ("platform", "enforcedPlatform", "kotlin", "files", "fileTree"):
                continue
            else:
                last = rest.rsplit(".", 1)[-1]
                if last in ext_values:
                    coords.append(ext_values[last])
                else:
                    mod.unresolved.add(cat)
        mod.deps[cat].append((norm_dep(raw + " " + " ".join(coords)), sset))


# ---------------------------------------------------------------------------
# プロジェクトの走査
# ---------------------------------------------------------------------------
class Project(object):
    def __init__(self):
        self.ctxs = []
        self.types_by_fqn = defaultdict(list)
        self.types_by_name = defaultdict(list)
        self.packages = set()
        self.toplevel = defaultdict(set)
        self.main_toplevel_names = set()
        self.main_file_bases = set()
        self.ext = defaultdict(set)
        self.top_funcs = defaultdict(list)   # (パッケージ, 関数名) → [トップレベルに宣言のある FileCtx]
        self.top_fun_names = set()
        self.ext_all = None
        self.generic_ext = set()
        self.resources = defaultdict(set)
        self.layouts = set()
        self.custom_bindings = set()
        self.nav_dests = set()
        self.has_nav = False
        self.modules = {}
        self.module_dirs = set()
        self.shared_text = ""
        self.scope_roots = set()
        self.external_prefixes = []
        self.androidx = False
        self.memo = {}
        # ビルドバリアント
        self.variants = [("(すべて)", (), None)]
        self.all_mask = 1
        self.set_masks = {}       # (モジュール, ソースセット名) → {"main" / "test" / "androidTest" / "testFixtures": マスク}
        self.kind_universe = {}   # (モジュール, テストの種類) → その種類のテストがあり得るバリアント

    # --- ビルドバリアント ---
    def set_mask(self, module, set_name, kind):
        """モジュールのソースセットが、kind（main / test / androidTest / testFixtures）として入るバリアント。"""
        m = self.set_masks.get((module, set_name))
        if m is None:
            return 0
        return m.get(kind, 0)

    def universe(self, ctx):
        """ctx の種類のファイルがあり得るバリアント（androidTest なら testBuildType のバリアント）。"""
        if ctx.skind == "androidTest":
            return self.kind_universe.get((ctx.module, "androidTest"), 0) or self.all_mask
        return self.all_mask

    def vlabel(self, mask):
        if mask == self.all_mask:
            return ""
        if not mask:
            return "ビルド外"
        return av.describe_variant_set([i for i in range(len(self.variants)) if mask >> i & 1], self.variants)

    def where_missing(self, missing, ctx):
        """一部のバリアントだけで見つからないときの補足（すべてなら空）。"""
        if missing == ctx.mask or not missing:
            return ""
        return "（%s のバリアントで発生）" % self.vlabel(missing)

    def avail(self, decls, ctx):
        """decls のうち ctx から参照できるものが存在する、ctx のバリアントのマスク。"""
        m = 0
        for d in decls:
            if self.kind_visible(d, ctx):
                m |= d.ctx.mask
        return m & ctx.mask

    # --- 型の解決 ---
    def is_project_scoped(self, fq):
        if any(fq == p or fq.startswith(p + ".") for p in self.external_prefixes):
            return False
        return any(fq == r or fq.startswith(r + ".") for r in self.scope_roots)

    def resolve_type(self, name, ctx):
        """name（Outer.Inner も可）をファイル ctx から解決し、宣言のリストを返す（見つからなければ []）。"""
        if "." in name:
            first, rest = name.split(".", 1)
            cur = self.resolve_type(first, ctx)
            for seg in rest.split("."):
                nxt = []
                for d in cur:
                    if seg in d.nested:
                        nxt.append(d.nested[seg])
                cur = nxt
                if not cur:
                    break
            return cur
        local = [d for d in ctx.decls if d.name == name]
        if local:
            return local
        if name in ctx.explicit:
            return list(self.types_by_fqn.get(ctx.explicit[name], []))
        found = self.types_by_fqn.get((ctx.pkg + "." + name) if ctx.pkg else name)
        if found:
            return list(found)
        for w in ctx.wildcards:
            found = self.types_by_fqn.get(w + "." + name)
            if found:
                return list(found)
            for d in self.types_by_fqn.get(w, []):
                if name in d.nested:
                    return [d.nested[name]]
        return []

    def visible(self, d, ctx):
        """ctx のコンパイルされるバリアントのどれかで、d を参照できるか。"""
        return self.kind_visible(d, ctx) and bool(d.ctx.mask & ctx.mask)

    def kind_visible(self, d, ctx):
        """ソースセットの種類（main / test / androidTest）とモジュールだけで見た、参照できるか。"""
        dk = d.ctx.skind
        if dk in ("main", "fixtures"):
            return True
        if dk not in TEST_KINDS:
            return True
        if d.ctx.module != ctx.module:
            return False
        if ctx.skind == "shared":
            return True
        return dk == ctx.skind or dk == "shared"

    def members_of(self, d, guard=None):
        """(メンバー名の集合, 完全に分かっているか) を返す。親が外部のクラスなら不完全。"""
        key = id(d)
        if key in self.memo:
            return self.memo[key]
        guard = guard or set()
        if key in guard:
            return set(), False
        guard.add(key)
        ms = set(d.members) | set(d.nested.keys()) | ANY_MEMBERS
        closed = not (d.kinds & {"typealias", "aidl", "annotation"})
        if "enum" in d.kinds:
            ms |= ENUM_MEMBERS
        if "data" in d.kinds:
            ms |= {"copy"} | {"component%d" % k for k in range(1, 23)}
        if "has-companion" in d.kinds:
            ms.add("Companion")
        if "object" in d.kinds:
            ms.add("INSTANCE")
        for s in d.supers:
            base = strip_generics(s)
            if base in CLOSED_SUPERS:
                continue
            cands = self.resolve_type(base, d.ctx)
            if not cands:
                closed = False
                continue
            # 同じ完全修飾名の親が複数のソースセットにあるときは、同時に存在するものを選ぶ
            same = [c for c in cands if c.ctx.mask & d.ctx.mask] or cands
            sms, sclosed = self.members_of(same[0], guard)
            ms |= sms
            closed = closed and sclosed
        self.memo[key] = (ms, closed)
        return ms, closed

    def funcs_of(self, d, guard=None):
        """(関数名 → [Sig], プロパティ名, 引数を読み取れなかった関数名, 完全に分かっているか)。親のものも含む。"""
        key = ("funcs", id(d))
        if key in self.memo:
            return self.memo[key]
        guard = guard or set()
        if key in guard:
            return {}, set(), set(), False
        guard.add(key)
        funcs = defaultdict(list)
        for k, v in d.funcs.items():
            funcs[k].extend(v)
        props, unknown = set(d.props), set(d.unknown)
        closed = not (d.kinds & {"typealias", "aidl", "annotation"})
        for s in d.supers:
            base = strip_generics(s)
            if base in CLOSED_SUPERS:
                continue
            cands = self.resolve_type(base, d.ctx)
            if not cands:
                closed = False
                continue
            same = [c for c in cands if c.ctx.mask & d.ctx.mask] or cands
            f2, p2, u2, c2 = self.funcs_of(same[0], guard)
            for k, v in f2.items():
                funcs[k].extend(v)
            props |= p2
            unknown |= u2
            closed = closed and c2
        self.memo[key] = (funcs, props, unknown, closed)
        return self.memo[key]

    def ext_names_for(self, d, guard=None):
        guard = guard or set()
        if id(d) in guard:
            return set()
        guard.add(id(d))
        names = set(self.ext.get(d.name, ()))
        for s in d.supers:
            for c in self.resolve_type(strip_generics(s), d.ctx)[:1]:
                names |= self.ext_names_for(c, guard)
        return names


def walk(root, excludes):
    out = []
    for dirpath, dirnames, filenames in os.walk(root):
        rel_dir = os.path.relpath(dirpath, root)
        parts = [] if rel_dir == "." else rel_dir.split(os.sep)
        in_src = "src" in parts
        keep = []
        for d in dirnames:
            if d in ALWAYS_SKIP_DIRS or (not in_src and d in OUTSIDE_SRC_SKIP_DIRS):
                continue
            rel_child = "/".join(parts + [d])
            if any(fnmatch.fnmatch(rel_child, pat) for pat in excludes):
                continue
            keep.append(d)
        dirnames[:] = sorted(keep)
        for f in sorted(filenames):
            rel = "/".join(parts + [f])
            if any(fnmatch.fnmatch(rel, pat) for pat in excludes):
                continue
            out.append((os.path.join(dirpath, f), rel))
    return out


def collect_values(text, proj):
    for m in re.finditer(r"<(string|plurals|string-array|integer-array|array|color|dimen|style|integer|bool|"
                         r"fraction|attr|drawable|item)\b([^>]*)>", text):
        attrs = m.group(2)
        nm = re.search(r"\bname\s*=\s*\"([^\"]+)\"", attrs)
        if not nm or nm.group(1).startswith("android:"):
            continue
        name = nm.group(1).replace(".", "_")
        tag = m.group(1)
        if tag == "item":
            tm = re.search(r"\btype\s*=\s*\"(\w+)\"", attrs)
            if not tm:
                continue
            proj.resources[tm.group(1)].add(name)
        else:
            proj.resources[VALUE_TAGS[tag]].add(name)
    for m in re.finditer(r"<declare-styleable\s[^>]*name\s*=\s*\"([^\"]+)\"[^>]*>(.*?)</declare-styleable>",
                         text, re.S):
        sname = m.group(1).replace(".", "_")
        proj.resources["styleable"].add(sname)
        for am in re.finditer(r"<attr\s[^>]*name\s*=\s*\"([^\"]+)\"", m.group(2)):
            a = am.group(1)
            proj.resources["styleable"].add(sname + "_" + a.replace("android:", "android_").replace(".", "_"))
            if not a.startswith("android:"):
                proj.resources["attr"].add(a.replace(".", "_"))


def scan_project(root, excludes=(), project_packages=(), external_packages=(), use_git=False, stale_days=365,
                 verbose=True, variant=None):
    t0 = time.time()
    proj = Project()
    proj.external_prefixes = list(external_packages)
    warnings = []
    entries = walk(root, list(excludes))
    av_modules = av.find_modules(os.path.abspath(root), list(excludes))
    for am in av_modules.values():
        warnings.extend(am.warnings)
    index = av.SourceSetIndex(os.path.abspath(root), av_modules)
    av.variant_plans(av_modules, variant)   # 見つからないバリアント名なら VariantError
    # 「どのバリアントにも入らない」はすべてのバリアントで決めるため、--variant のときも全バリアントで求めてから絞る
    plans, notes = av.variant_plans(av_modules)

    # ビルドロジック（buildSrc や includeBuild したディレクトリ）
    logic_roots = set()
    for _, rel in entries:
        parts = rel.split("/")
        if parts[-1] in ("settings.gradle", "settings.gradle.kts") and len(parts) > 1:
            logic_roots.add("/".join(parts[:-1]))
        if parts[0] in BUILD_LOGIC_DIRS and len(parts) > 1:
            logic_roots.add(parts[0])

    def in_logic(rel):
        return any(rel == r or rel.startswith(r + "/") for r in logic_roots)

    shared_texts, props_texts, catalogs, gradle_texts = [], [], {}, []
    build_files = {}
    sources, res_files, manifests = [], [], []
    for path, rel in entries:
        name = rel.rsplit("/", 1)[-1]
        if in_logic(rel):
            if name.endswith((".gradle", ".gradle.kts", ".kt", ".java", ".toml")):
                t = read_text(path)
                shared_texts.append(t)
                gradle_texts.append(t)
            continue
        if name in ("build.gradle", "build.gradle.kts"):
            mdir = rel.rsplit("/", 1)[0] if "/" in rel else ""
            build_files[mdir] = build_files.get(mdir, "") + "\n" + read_text(path)
            proj.module_dirs.add(mdir)
        elif name.endswith((".gradle", ".gradle.kts")):
            t = read_text(path)
            gradle_texts.append(t)
            if not name.startswith("settings."):
                shared_texts.append(t)
        elif name == "gradle.properties":
            props_texts.append(read_text(path))
        elif name.endswith(".versions.toml"):
            catalogs[name[:-len(".versions.toml")]] = parse_catalog(read_text(path))
        elif name.endswith((".kt", ".java", ".aidl")) and ("src" in rel.split("/") or index.classify(rel).registered):
            sources.append((path, rel))
        elif name.endswith(".xml") and "/res/" in "/" + rel and len(rel.split("/")) >= 3 \
                and rel.split("/")[-3] == "res":
            res_files.append((path, rel))
        elif name == "AndroidManifest.xml":
            manifests.append((path, rel))
    gradle_texts += build_files.values()

    ext_values = {}
    for t in gradle_texts:
        for m in EXT_VALUE_RE.finditer(t):
            ext_values.setdefault(m.group(1), m.group(2))
    for mdir, text in build_files.items():
        mod = Module(mdir, text)
        parse_dependencies(mod, catalogs, ext_values)
        proj.modules[mdir] = mod
        for m in re.finditer(r"\b(?:namespace|applicationId)\s*[=(]?\s*[\"']([\w.]+)[\"']", text):
            proj.scope_roots.add(m.group(1))
    root_mod = proj.modules.get("")
    proj.shared_text = norm_dep("\n".join(shared_texts + ([root_mod.text] if root_mod else [])))
    props = "\n".join(props_texts)
    all_build = "\n".join(build_files.values()) + "\n".join(shared_texts)
    proj.androidx = bool(re.search(r"android\.useAndroidX\s*=\s*true", props)) or "androidx." in all_build
    for path, rel in manifests:
        m = re.search(r"<manifest\b[^>]*\bpackage\s*=\s*\"([\w.]+)\"", read_text(path))
        if m:
            proj.scope_roots.add(m.group(1))
    proj.scope_roots.update(project_packages)

    # リソース
    for path, rel in res_files:
        parts = rel.split("/")
        dtype = parts[-2].split("-", 1)[0]
        fname = parts[-1][:-4]
        text = read_text(path)
        if dtype == "values":
            collect_values(text, proj)
        elif dtype in RES_FILE_TYPES:
            proj.resources[dtype].add(fname)
            if dtype == "layout":
                proj.layouts.add(fname)
                for dm in re.finditer(r"<data\b[^>]*\bclass\s*=\s*\"([^\"]+)\"", text):
                    proj.custom_bindings.add(dm.group(1).rsplit(".", 1)[-1])
            if dtype == "navigation":
                proj.has_nav = True
                for nm in re.finditer(r"android:name\s*=\s*\"([\w.$]+)\"", text):
                    proj.nav_dests.add(nm.group(1).rsplit(".", 1)[-1].rsplit("$", 1)[-1])
        for im in re.finditer(r"@\+id/([\w.]+)", text):
            proj.resources["id"].add(im.group(1).replace(".", "_"))

    # ビルドバリアント: (モジュール, ソースセット) ごとに、入るバリアントのマスク
    for n in notes:
        warnings.append("バリアントの対応を決められません: " + n)
    proj.variants = [(name, flavors, bt) for name, flavors, bt, _ in plans]
    proj.all_mask = (1 << len(plans)) - 1
    fallback = plans[0][3] is None
    if fallback and any(m.has_android for m in av_modules.values()):
        warnings.append("ビルドバリアントを読み取れなかったため、すべてのソースセットをまとめて判定しました")
    for v, (_, _, _, sets) in enumerate(plans):
        for mrel, kinds in (sets or {}).items():
            for kind, names in kinds.items():
                for n in names:
                    d = proj.set_masks.setdefault((mrel, n), {})
                    d[kind] = d.get(kind, 0) | (1 << v)
                if names:
                    proj.kind_universe[(mrel, kind)] = proj.kind_universe.get((mrel, kind), 0) | (1 << v)

    # ソース
    for path, rel in sources:
        mdir = module_of(rel, proj.module_dirs)
        mod = proj.modules.get(mdir)
        locs = [l for l in index.classify_all(rel) if l.registered]
        if locs:
            kinds = {l.test_kind for l in locs}
            if "test" in kinds and "androidTest" in kinds:
                skind = "shared"
            else:
                skind = {"test": "test", "androidTest": "androidTest", "testFixtures": "fixtures"}.get(
                    next(iter(kinds)), "main")
            sset = source_set_of(rel) if skind == "shared" else locs[0].source_set
        else:
            sset = source_set_of(rel)
            skind = set_kind(sset, mod.shared_sets if mod else ())
        text = read_text(path)
        if rel.endswith(".aidl"):
            ctx = parse_aidl(text, rel, mdir, sset, skind)
        else:
            ctx = parse_source(text, rel, mdir, sset, skind, rel.endswith(".kt"), proj.ext, proj.generic_ext)
        if fallback:
            ctx.mask = proj.all_mask
        else:
            for l in locs:
                ctx.mask |= proj.set_mask(l.module, l.source_set, l.test_kind or "main")
            if not ctx.mask:
                ctx.outside = "inactive" if locs else "unregistered"
                if skind in TEST_KINDS:
                    ctx.mask = proj.all_mask   # コンパイルされないテストも、ほかの点はすべてのバリアントで調べる
        proj.ctxs.append(ctx)
        if ctx.pkg:
            proj.packages.add(ctx.pkg)
        for d in ctx.decls:
            proj.types_by_fqn[d.fqn].append(d)
            proj.types_by_name[d.name].append(d)
        for name in ctx.topfuncs:
            proj.top_funcs[(ctx.pkg, name)].append(ctx)
            proj.top_fun_names.add(name)
        if ctx.toplevel:
            proj.toplevel[ctx.pkg] |= ctx.toplevel
            facade = re.search(r"@file\s*:\s*JvmName\s*\(\s*\"(\w+)\"", text)
            fname = facade.group(1) if facade else os.path.basename(rel)[:-3] + "Kt"
            fd = Decl(name=fname, pkg=ctx.pkg, ctx=ctx, keyword="facade", line=1, start=0, hdr_end=0, end=0)
            fd.kinds.add("facade")
            fd.members = set(ctx.toplevel)
            fd.ctors = None
            for name, sigs in ctx.topfuncs.items():
                if None in sigs:
                    fd.unknown.add(name)
                fd.funcs[name] = [x for x in sigs if x is not None]
            fd.fqn = ".".join(x for x in [ctx.pkg, fname] if x)
            proj.types_by_fqn[fd.fqn].append(fd)
            proj.types_by_name[fname].append(fd)
        if skind in ("main", "fixtures"):
            proj.main_toplevel_names |= ctx.toplevel
            proj.main_file_bases.add(os.path.basename(rel).rsplit(".", 1)[0])
    for pkg in proj.packages:
        if pkg.count(".") >= 2:
            proj.scope_roots.add(pkg)
    if variant:
        narrow_to_variant(proj, [p[0] for p in plans].index(variant))

    if verbose:
        print("ソース %d ファイル / リソース %d ファイル / モジュール %d を読み込みました"
              % (len(sources), len(res_files), len(proj.modules)), file=sys.stderr)

    test_ctxs = [c for c in proj.ctxs if c.skind in TEST_KINDS and not c.rel.endswith(".aidl")]
    if variant:
        test_ctxs = [c for c in test_ctxs if not c.outside and c.mask]   # 指定したバリアントでコンパイルされるテストだけ
    files = [analyze_test(proj, c) for c in test_ctxs]

    git_times = {}
    if use_git:
        git_times, gw = git_last_modified(root)
        if gw:
            warnings.append(gw)
        for f in files:
            f["gitTest"] = git_times.get(f["path"])
            subj = f.get("subjectPath")
            f["gitSubject"] = git_times.get(subj) if subj else None
            if f["gitTest"] and f["gitSubject"] and f["gitSubject"] - f["gitTest"] > stale_days * 86400:
                f["findings"].append(finding(
                    "older-than-subject", f["line0"],
                    "テスト対象（%s）は %s に更新されていますが、テストは %s から更新されていません"
                    % (os.path.basename(subj), fmt_date(f["gitSubject"]), fmt_date(f["gitTest"])), ""))

    sets = sourceset_findings(proj, files)
    for f in files:
        finalize(f)
    files.sort(key=lambda f: (list(STATUS_LABELS).index(f["status"]), f["path"]))
    return build_result(root, proj, files, sets, warnings, t0, use_git, len(sources), variant)


def narrow_to_variant(proj, sel):
    """全バリアントで求めたマスクを、sel 番目のバリアント 1 つ（ビット 0）に絞る。"""
    pick = lambda m: (m >> sel) & 1
    for d in proj.set_masks.values():
        for k in d:
            d[k] = pick(d[k])
    for k in proj.kind_universe:
        proj.kind_universe[k] = pick(proj.kind_universe[k])
    for c in proj.ctxs:
        c.mask = pick(c.mask)
    proj.variants = [proj.variants[sel]]
    proj.all_mask = 1


def fmt_date(ts):
    return datetime.datetime.fromtimestamp(ts).strftime("%Y-%m-%d")


def git_last_modified(root):
    try:
        prefix = subprocess.run(["git", "-C", root, "rev-parse", "--show-prefix"], capture_output=True,
                                text=True, timeout=60, check=True).stdout.strip()
        out = subprocess.run(["git", "-C", root, "log", "--format=%x00%ct", "--name-only", "--no-renames",
                              "--", "."], capture_output=True, text=True, timeout=600, check=True,
                             encoding="utf-8", errors="replace").stdout
    except (OSError, subprocess.SubprocessError) as e:
        return {}, "git の履歴を読めませんでした（%s）" % e.__class__.__name__
    times, cur = {}, None
    for ln in out.split("\n"):
        if ln.startswith("\x00"):
            cur = int(ln[1:].strip() or 0)
        elif ln.strip() and cur is not None:
            p = ln.strip()
            if p.startswith(prefix):
                times.setdefault(p[len(prefix):], cur)
    return times, None


# ---------------------------------------------------------------------------
# テストファイルの判定
# ---------------------------------------------------------------------------
def finding(rule, line, msg, code, sev=None):
    return {"rule": rule, "sev": sev or RULES[rule][0], "line": line, "msg": msg, "code": code}


DEP_KIND = {"unit": "test", "android": "androidTest", "prod": "main", "fixtures": "testFixtures"}


def dep_mask(proj, mod, cat, sset):
    """依存関係の設定（モジュール mod の cat 区分、ソースセット sset 用）が効くバリアント。"""
    if (mod.dir, sset) not in proj.set_masks:
        return proj.all_mask   # ソースセットとして分からない設定（独自の configuration など）はすべてに効くとみなす
    return proj.set_mask(mod.dir, sset, DEP_KIND[cat])


def dep_status(proj, ctx, keywords):
    """(状態, 見つからないバリアントのマスク)。状態は 'ok' / 'other'（別のテストソースセット用にしかない）/
    'missing' / 'unknown'。テストがコンパイルされるバリアントごとに、そのバリアントで効く依存関係だけで判定する。"""
    mod = proj.modules.get(ctx.module)
    if mod is None:
        return "unknown", 0
    cats = {"test": ("unit", "prod", "fixtures"), "androidTest": ("android", "prod", "fixtures"),
            "shared": ("unit", "android", "prod", "fixtures")}[ctx.skind]
    kws = [norm_dep(k) for k in keywords]
    if any(k in proj.shared_text for k in kws):
        return "ok", 0

    def entries(m, cs, guard):
        """[(照合用の文字列, 効くバリアント)]"""
        if m.dir in guard:
            return []
        guard.add(m.dir)
        out = []
        for c in cs:
            for text, sset in m.deps.get(c, []):
                out.append((text, dep_mask(proj, m, c, sset)))
            for ref, sset in m.project_refs.get(c, ()):
                target = find_module(proj, ref)
                if target is not None:
                    mask = dep_mask(proj, m, c, sset)
                    out += [(t, mask) for t, _ in entries(target, ("prod", "fixtures"), guard)]
                    out.append((target.norm, mask))
        return out

    ok = 0
    for t, mask in entries(mod, cats, set()):
        if any(k in t for k in kws):
            ok |= mask
    missing = ctx.mask & ~ok
    if not missing:
        return "ok", 0
    if any(c in mod.unresolved for c in cats):
        return "unknown", 0
    if missing == ctx.mask:
        other = {"test": ("android",), "androidTest": ("unit",), "shared": ()}[ctx.skind]
        if any(k in t for k in kws for t, _ in entries(mod, other, set())):
            return "other", missing
    return "missing", missing


def find_module(proj, ref):
    if ref.startswith("~"):
        key = ref[1:]
        for m in proj.modules.values():
            if re.sub(r"[-_:./]", "", m.dir.lower()) == key:
                return m
        return None
    for m in proj.modules.values():
        if m.name == ref:
            return m
    return None


def module_has(proj, ctx, pattern):
    mod = proj.modules.get(ctx.module)
    text = (mod.norm if mod else "") + proj.shared_text
    return re.search(pattern, text) is not None


def classify_import(proj, ctx, imp):
    """import を判定して (種類, 詳細) を返す。
    種類: ok / external / missing / invisible / generated-missing"""
    fq = imp["fq"]
    if imp["wildcard"]:
        if fq in proj.packages or fq in proj.types_by_fqn:
            return "ok", None
        if proj.is_project_scoped(fq):
            return "missing", "パッケージ %s が見つかりません" % fq
        return "external", None
    decls = proj.types_by_fqn.get(fq)
    if decls:
        missing = ctx.mask & ~proj.avail(decls, ctx)
        if missing:
            return "invisible", (best_decl(proj, decls, ctx), missing)
        return "ok", None
    segs = fq.split(".")
    pkg, last = (".".join(segs[:-1]), segs[-1])
    if last in proj.toplevel.get(pkg, ()):
        return "ok", None
    for k in range(len(segs) - 1, 0, -1):
        pre = ".".join(segs[:k])
        if pre in proj.types_by_fqn:
            cur = proj.types_by_fqn[pre][0]
            rest = segs[k:]
            for idx, seg in enumerate(rest):
                if seg in cur.nested:
                    cur = cur.nested[seg]
                    continue
                ms, closed = proj.members_of(cur)
                if idx == len(rest) - 1 and (seg in ms or seg in proj.ext.get(cur.name, ()) or not closed):
                    return "ok", None
                return "missing", "%s に %s が見つかりません" % (cur.display, seg)
            return "ok", None
    if pkg in proj.packages or proj.is_project_scoped(fq):
        if GENERATED_RE.match(last):
            return check_generated(proj, last)
        if pkg in proj.packages:
            return "missing", "パッケージ %s に %s が見つかりません" % (pkg, last)
        return "missing", "パッケージ %s が見つかりません" % pkg
    return "external", None


def best_decl(proj, decls, ctx):
    """見つからない理由の説明に使う宣言: 種類としては参照できる（別のバリアントにある）ものを優先する。"""
    return next((d for d in decls if proj.kind_visible(d, ctx) and d.ctx.mask), None) or \
        next((d for d in decls if proj.kind_visible(d, ctx)), None) or decls[0]


def check_generated(proj, name):
    if name.endswith("Binding") and name != "Binding":
        if name in proj.custom_bindings or name in {binding_name(l) for l in proj.layouts}:
            return "ok", None
        snake = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "_", name[:-len("Binding")]).lower()
        return "generated-missing", "レイアウト %s.xml が見つかりません（%s の生成元）" % (snake, name)
    for suffix in ("Directions", "Args"):
        if name.endswith(suffix) and proj.has_nav:
            base = name[:-len(suffix)]
            if base and base not in proj.nav_dests:
                return "generated-missing", ("ナビゲーションの遷移先に %s が見つかりません（%s の生成元）"
                                             % (base, name))
    return "ok", None


def analyze_test(proj, ctx):
    code, kotlin = ctx.code, ctx.kotlin
    findings = []
    base_name = os.path.basename(ctx.rel).rsplit(".", 1)[0]

    def add(rule, pos_or_line, msg, sev=None, is_line=False, miss=None):
        """miss: 見つからないバリアントのマスク（テストがコンパイルされるバリアントの一部だけなら、そのバリアントを付ける）。"""
        line = pos_or_line if is_line else line_at(code, pos_or_line)
        f = finding(rule, line, msg + (proj.where_missing(miss, ctx) if miss else ""), ctx.line_text(line), sev)
        if miss and miss != ctx.mask:
            f["in"] = [i for i in range(len(proj.variants)) if miss >> i & 1]
            f["inLabel"] = proj.vlabel(miss)
        findings.append(f)

    if ctx.outside == "unregistered":
        add("not-in-build", 1, "%s はどのソースセットにも登録されていないため、コンパイル・実行されません"
            "（build-logic などで追加している場合は問題ありません）" % (os.path.dirname(ctx.rel) or "."), is_line=True)
    elif ctx.outside:
        add("not-in-build", 1, "ソースセット %s は、どのビルドバリアントのテストにも使われません" % ctx.sset, is_line=True)

    # --- import ---
    external_wildcard = False
    support_lines, synth_lines, android_test_lines = [], [], []
    libs_used = OrderedDict()
    imported_names = set()
    for imp in ctx.imports:
        fq, line = imp["fq"], imp["line"]
        if not imp["wildcard"]:
            imported_names.add(imp["alias"] or fq.rsplit(".", 1)[-1])
        kind, detail = classify_import(proj, ctx, imp)
        if kind == "missing":
            add("unresolved-import", line, "import %s%s: %s" % (fq, ".*" if imp["wildcard"] else "", detail),
                is_line=True)
        elif kind == "invisible":
            decl, miss = detail
            add("invisible-class", line, "%s は %s（%s）にしかありません"
                % (fq, decl.ctx.rel, where_label(proj, decl.ctx)), is_line=True, miss=miss,
                sev="warning" if decl.ctx.outside else None)
        elif kind == "generated-missing":
            add("missing-generated", line, detail, is_line=True)
        elif kind == "external":
            if imp["wildcard"] and fq.rsplit(".", 1)[-1][:1].islower():
                external_wildcard = True  # パッケージのワイルドカード（Assert.* のようなクラスのものは除く）
            if fq.startswith("android.support."):
                support_lines.append(line)
            elif fq.startswith("kotlinx.android.synthetic"):
                synth_lines.append(line)
            elif fq.startswith("android.test.") or fq == "android.test":
                android_test_lines.append(line)
            lib = match_library(fq)
            if lib and lib[0] not in libs_used:
                libs_used[lib[0]] = (lib, line, fq)
    if support_lines and proj.androidx:
        add("support-library", support_lines[0], "android.support の import が %d 件あります（AndroidX に移行済み）"
            % len(support_lines), is_line=True)
    if synth_lines:
        has_plugin = module_has(proj, ctx, r"android\.extensions")
        add("synthetics", synth_lines[0],
            "kotlinx.android.synthetic を使っています" +
            ("（kotlin-android-extensions を適用していますが、Kotlin 1.8 以降では使えません）" if has_plugin
             else "（kotlin-android-extensions プラグインが見つかりません）"),
            sev="warning" if has_plugin else "error", is_line=True)
    if android_test_lines:
        has_lib = module_has(proj, ctx, r"uselibrary\.[\w.]*android\.test")
        add("android-test-base", android_test_lines[0],
            "android.test の API を使っています" +
            ("（非推奨）" if has_lib else "（API 28 以降は useLibrary 'android.test.base' などの指定が必要）"),
            sev="info" if has_lib else "warning", is_line=True)
    for prefix, (lib, line, fq) in libs_used.items():
        st, miss = dep_status(proj, ctx, lib[2])
        if st == "missing":
            add("missing-dependency", line, "%s（%s）の依存関係が %s に見つかりません"
                % (lib[1], prefix, module_name(ctx.module)), is_line=True, miss=miss)
        elif st == "other":
            other = "androidTest" if ctx.skind == "test" else "test"
            add("missing-dependency", line, "%s（%s）は %s 用の依存関係にしかありません"
                % (lib[1], prefix, other), is_line=True)

    # --- テストの数・無効化 ---
    top = [d for d in ctx.decls if d.outer is None and "facade" not in d.kinds]
    first_top = top[0] if top else None
    supers = set()
    for d in top:
        supers.update(strip_generics(s).rsplit(".", 1)[-1] for s in d.supers)
    test_count = len(TEST_ANN_RE.findall(code))
    junit3 = bool(supers & JUNIT3_BASES) or bool(supers & ANDROID_TEST_BASES)
    kotest = bool(supers & KOTEST_SPECS)
    if junit3:
        test_count += len(JUNIT3_METHOD_RE.findall(code))
    class_ignored, ignored = False, 0
    for m in IGNORE_RE.finditer(code):
        if first_top is not None and m.start() < first_top.start:
            class_ignored = True
        else:
            ignored += 1
    looks_test = any(base_name.endswith(s) for s in TEST_NAME_SUFFIXES)
    kind = "test" if (test_count or kotest or junit3 or looks_test) else "helper"
    line0 = first_top.line if first_top else 1

    if supers & JUNIT3_BASES:
        add("junit3", line0, "junit.framework.TestCase を継承しています", is_line=True)
    if class_ignored:
        add("ignored", line0, "クラス全体に @Ignore / @Disabled が付いています", is_line=True)
    elif ignored:
        add("ignored", line0, "@Ignore / @Disabled が付いたテスト: %d / %d" % (ignored, test_count), is_line=True)
    if kind == "test" and not test_count and not kotest:
        add("no-tests", line0, "@Test などのテストが見つかりません", is_line=True)
    if base_name in TEMPLATE_TESTS:
        add("template-test", line0, "Android Studio が生成した雛形のテストです", is_line=True)

    subject_path = None
    if kind == "test" and base_name not in TEMPLATE_TESTS:
        subject_name = None
        for s in TEST_NAME_SUFFIXES:
            if base_name.endswith(s) and len(base_name) > len(s):
                subject_name = base_name[:-len(s)]
                break
        if subject_name:
            subject_path = find_subject(proj, subject_name)
            if subject_path is None:
                add("subject-missing", line0, "テスト対象と思われる %s がプロダクションコードに見つかりません"
                    % subject_name, is_line=True)

    # --- JUnit 5・Robolectric ---
    if ctx.skind in ("test", "shared") and "org.junit.jupiter" in libs_used:
        if not module_has(proj, ctx, r"usejunitplatform|android\.junit5|de\.mannodermaus"):
            add("junit5-not-enabled", libs_used["org.junit.jupiter"][1],
                "JUnit 5 を使っていますが、useJUnitPlatform() も android-junit5 プラグインも見つかりません",
                is_line=True)
    if ctx.skind == "test":
        m = re.search(r"(?<![\w.])(AndroidJUnit4|ApplicationProvider|InstrumentationRegistry)\b", code)
        if m and not support_lines and "org.robolectric" not in libs_used and \
                dep_status(proj, ctx, ["robolectric"])[0] in ("missing", "other"):
            add("android-in-unit-test", m.start(),
                "src/test で %s を使っていますが、Robolectric の依存関係が見つかりません（実行時に失敗します）"
                % m.group(1))

    # --- クラス名・メンバー・リソース ---
    body = re.sub(r"^[ \t]*(?:import|package)\b[^\n]*", lambda m: " " * len(m.group(0)), code, flags=re.M)
    check_types(proj, ctx, body, imported_names, external_wildcard, add)
    check_members(proj, ctx, body, imported_names, add)
    argbody = fill_literals(body, ctx.literals)
    check_calls(proj, ctx, body, argbody, imported_names, add)
    check_resources(proj, ctx, body, add)

    universe = proj.universe(ctx)
    return {"path": ctx.rel, "module": module_name(ctx.module), "set": ctx.sset or "", "setKind": ctx.skind,
            "in": [] if ctx.outside else (None if ctx.mask == proj.all_mask else
                                          [i for i in range(len(proj.variants)) if ctx.mask >> i & 1]),
            "inLabel": "ビルド外" if ctx.outside else ("" if ctx.mask in (proj.all_mask, universe)
                                                     else proj.vlabel(ctx.mask)),
            "lang": "kotlin" if kotlin else "java", "kind": kind, "tests": test_count, "kotest": kotest,
            "ignored": ignored, "classIgnored": class_ignored, "findings": findings, "line0": line0,
            "subjectPath": subject_path}


def where_label(proj, c):
    if c.outside:
        return "%s の %s、どのバリアントにも入らない場所" % (module_name(c.module), c.sset or "?")
    if c.mask not in (proj.all_mask, proj.universe(c)) and proj.vlabel(c.mask) != c.sset:
        return "%s の %s、%s のバリアント" % (module_name(c.module), c.sset or "?", proj.vlabel(c.mask))
    return "%s の %s" % (module_name(c.module), c.sset or "?")


def match_library(fq):
    best = None
    for lib in LIBRARIES:
        if fq == lib[0] or fq.startswith(lib[0] + "."):
            if best is None or len(lib[0]) > len(best[0]):
                best = lib
    return best


def find_subject(proj, name):
    def main_decl(cands):
        for d in cands:
            if d.ctx.skind in ("main", "fixtures") and "facade" not in d.kinds:
                return d
        return None
    d = main_decl(proj.types_by_name.get(name, []))
    if d:
        return d.ctx.rel
    for c in proj.ctxs:
        if c.skind in ("main", "fixtures") and os.path.basename(c.rel).rsplit(".", 1)[0] == name:
            return c.rel
    if name[:1].lower() + name[1:] in proj.main_toplevel_names:
        for c in proj.ctxs:
            if c.skind in ("main", "fixtures") and (name[:1].lower() + name[1:]) in c.toplevel:
                return c.rel
    for tname, cands in proj.types_by_name.items():
        if len(tname) >= 4 and len(name) >= 4 and (tname.startswith(name) or tname.endswith(name)
                                                    or name.startswith(tname) or name.endswith(tname)):
            d = main_decl(cands)
            if d:
                return d.ctx.rel
    return None


def local_names(ctx, body):
    names = set()
    for m in DECLNAME_RE.finditer(body):
        names.add(m.group(1))
    for m in J_VARDECL_RE.finditer(body):
        names.add(m.group(2))
    for m in TPARAM_RE.finditer(body):
        for p in split_top(m.group(1)):
            mm = re.match(r"(?:in\s+|out\s+|reified\s+)*([A-Za-z_]\w*)", p)
            if mm:
                names.add(mm.group(1))
    for d in ctx.decls:
        names.add(d.name)
    return names


def check_types(proj, ctx, body, imported_names, external_wildcard, add):
    if external_wildcard:
        return
    known = imported_names | local_names(ctx, body) | KOTLIN_BUILTINS
    for d in ctx.decls:
        ms, _ = proj.members_of(d)
        known |= ms
    same_pkg_top = proj.toplevel.get(ctx.pkg, set())
    reported = {}
    for m in CAP_RE.finditer(body):
        name = m.group(1)
        if len(name) < 2 or re.match(r"^[A-Z0-9_]+$", name) or name in known or name in same_pkg_top:
            continue
        if name in reported:
            reported[name][1] += 1
            continue
        cands = proj.resolve_type(name, ctx)
        if cands:
            miss = ctx.mask & ~proj.avail(cands, ctx)
            if miss:
                reported[name] = [m.start(), 1, best_decl(proj, cands, ctx), miss]
            else:
                known.add(name)
            continue
        if any(name in proj.toplevel.get(w, ()) for w in ctx.wildcards):
            known.add(name)
            continue
        reported[name] = [m.start(), 1, None, None]
    for name, (pos, count, decl, miss) in reported.items():
        extra = "（%d 箇所）" % count if count > 1 else ""
        if decl is not None:
            add("invisible-class", pos, "%s は %s（%s）にしかありません%s"
                % (name, decl.ctx.rel, where_label(proj, decl.ctx), extra), miss=miss,
                sev="warning" if decl.ctx.outside else None)
        else:
            add("unresolved-type", pos, "%s が見つかりません（import も同じパッケージの宣言もありません）%s"
                % (name, extra))


def check_members(proj, ctx, body, imported_names, add):
    allowed_any = ANY_MEMBERS | proj.generic_ext | imported_names

    def missing(decl, member, static):
        ms, closed = proj.members_of(decl)
        if not closed or member in ms or member in allowed_any:
            return False
        if static and member in STATIC_EXTRA:
            return False
        return member not in proj.ext_names_for(decl)

    def miss_mask(cands, member, static):
        """型が存在するバリアントのうち、メンバーが見つからないバリアント（同じ名前の型がフレーバーごとにあるときは
        それぞれのメンバーで判定する）。"""
        have = there = 0
        for d in cands:
            there |= d.ctx.mask
            if not missing(d, member, static):
                have |= d.ctx.mask
        return there & ctx.mask & ~have

    def visible_types(name):
        return [d for d in proj.resolve_type(name, ctx) if proj.visible(d, ctx)]

    # 静的なアクセス（Foo.bar / Foo::bar）
    reported = set()
    for m in re.finditer(r"(?<![\w.$])([A-Z]\w*)\s*(\.|::)\s*([A-Za-z_]\w*)", body):
        tname, member = m.group(1), m.group(3)
        if (tname, member) in reported or member in STATIC_EXTRA:
            continue
        cands = visible_types(tname)
        if not cands:
            continue
        miss = miss_mask(cands, member, True)
        if miss:
            reported.add((tname, member))
            d = next((x for x in cands if x.ctx.mask & miss), cands[0])
            add("missing-member", m.start(1), "%s に %s が見つかりません" % (d.display, member), miss=miss)

    # コンストラクタの呼び出しに続くアクセス（Kotlin: Foo().bar()、Java: new Foo().bar()）
    ctor = (r"(?<![\w.$])([A-Z]\w*)" if ctx.kotlin else r"\bnew\s+([A-Z]\w*)") + \
        r"\s*\((?:[^()]|\([^()]*\))*\)\s*(?:\?|!!)?\s*\.\s*([A-Za-z_]\w*)"
    for m in re.finditer(ctor, body):
        tname, member = m.group(1), m.group(2)
        if (tname + "()", member) in reported:
            continue
        cands = [d for d in visible_types(tname) if not (d.kinds & {"facade", "annotation", "object"})]
        if not cands:
            continue
        miss = miss_mask(cands, member, False)
        if miss:
            reported.add((tname + "()", member))
            d = next((x for x in cands if x.ctx.mask & miss), cands[0])
            add("missing-member", m.start(1), "%s() の %s: %s に %s が見つかりません"
                % (tname, member, d.display, member), miss=miss)

    # 変数経由のアクセス
    resolved = variable_types(proj, ctx, body)
    if not resolved:
        return
    pat = re.compile(r"(?:(?<![\w.$])|(?<=this\.))(%s)\s*(?:\?|!!)?\s*\.\s*([A-Za-z_]\w*)"
                     % "|".join(re.escape(v) for v in sorted(resolved, key=len, reverse=True)))
    reported = set()
    for m in pat.finditer(body):
        var, member = m.group(1), m.group(2)
        if (var, member) in reported:
            continue
        cands = resolved[var]
        miss = miss_mask(cands, member, False)
        if miss:
            reported.add((var, member))
            d = next((x for x in cands if x.ctx.mask & miss), cands[0])
            add("missing-instance-member", m.start(1), "%s.%s: %s に %s が見つかりません"
                % (var, member, d.display, member), miss=miss)


def variable_types(proj, ctx, body):
    """ファイル内で型が 1 つに決まる変数 → その型の宣言（参照できるもの）。"""
    var_types = defaultdict(set)
    if ctx.kotlin:
        for m in K_TYPED_RE.finditer(body):
            var_types[m.group(1)].add(m.group(2))
        for m in K_INIT_RE.finditer(body):
            t = m.group(2) or m.group(3) or m.group(4)
            var_types[m.group(1)].add(t)
    else:
        for m in J_VARDECL_RE.finditer(body):
            var_types[m.group(2)].add(m.group(1))
    resolved = {}
    for var, types in var_types.items():
        if len(types) != 1:
            continue
        t = next(iter(types))
        cands = [d for d in proj.resolve_type(t, ctx) if proj.visible(d, ctx)]
        if cands and not (cands[0].kinds & {"facade", "annotation"}):
            resolved[var] = cands
    return resolved


CALL_TARGS = r"\s*(?:<[^<>()\n]*(?:<[^<>()\n]*>[^<>()\n]*)*>)?\s*"
K_DECL_WORDS = {"fun", "class", "interface", "object", "val", "var", "typealias", "enum", "annotation", "is", "as",
                "constructor", "import", "package"}


TRAILING_LAMBDA_RE = re.compile(r"[ \t]*(\n\s*)?(\w+@\s*)?\{")
NAMED_ARG_RE = re.compile(r"([A-Za-z_]\w*)\s*=(?!=)")


def parse_call(body, pos, kotlin, lambda_ok=True):
    """body[pos] が '(' か '{' の呼び出しの引数を読む。
    (位置引数の数, 名前付き引数の名前のリスト, 末尾のラムダがあるか)。判定しない形（*spread、名前付きのあとの
    位置引数、改行をはさんだ { など）や読み取れないときは None。"""
    npos, named, trailing = 0, [], False
    if body[pos] == "(":
        close = match_paren(body, pos)
        if close < 0:
            return None
        for a in split_args(body[pos + 1:close]):
            nm = NAMED_ARG_RE.match(a) if kotlin else None
            if nm:
                named.append(nm.group(1))
            elif named or (kotlin and a.startswith("*")):
                return None
            else:
                npos += 1
        if kotlin and lambda_ok:
            m = TRAILING_LAMBDA_RE.match(body, close + 1)
            if m:
                if m.group(1):
                    return None   # 改行のあとの { が末尾のラムダかは決めない
                trailing = True
    elif kotlin:
        trailing = True
    else:
        return None
    return npos, named, trailing


def sig_accepts(sig, npos, named, trailing):
    """引数の並び sig が、この呼び出しを受け付けるか（Java の宣言への名前付き引数は判定しない）。"""
    params = sig.params
    if named and not sig.kotlin:
        return True
    filled = set()
    avail = len(params)
    if trailing:
        if not params:
            return False
        filled.add(len(params) - 1)
        avail -= 1
    vi = next((i for i in range(avail) if params[i][2]), None)
    if vi is None:
        if npos > avail:
            return False
        filled.update(range(npos))
    else:
        filled.update(range(min(npos, vi + 1) if npos <= vi else vi + 1))
    names = [p[0] for p in params]
    for n in named:
        if n not in names or names.index(n) in filled:
            return False
        filled.add(names.index(n))
    return all(i in filled or p[1] or p[2] for i, p in enumerate(params))


def mismatch_message(label, name, sigs, call):
    npos, named, trailing = call
    shown = " / ".join(x.text(name) for x in sigs[:3]) + (" ほか %d 件" % (len(sigs) - 3) if len(sigs) > 3 else "")
    bad = [n for n in named if all(n not in [p[0] for p in x.params] for x in sigs if x.kotlin)]
    if bad and any(x.kotlin for x in sigs):
        return "%s: 名前付き引数 %s が宣言にありません（宣言: %s）" % (label, ", ".join(bad), shown)
    k = npos + len(named) + (1 if trailing else 0)
    return "%s: 引数 %d 個の呼び出しが宣言に合いません（宣言: %s）" % (label, k, shown)


def fill_literals(body, literals):
    """文字列・文字リテラルの位置を 0 で埋める（空白のままだと引数として数えられない）。"""
    if not literals:
        return body
    out, prev = [], 0
    for a, b in literals:
        out.append(body[prev:a])
        out.append(re.sub(r"[^\n]", "0", body[a:b]))
        prev = b
    out.append(body[prev:])
    return "".join(out)


def check_calls(proj, ctx, body, argbody, imported_names, add):
    """関数・コンストラクタの呼び出しの引数の数・名前付き引数の名前を、宣言と比べる。
    argbody: body と同じ位置で、文字列リテラルを 0 で埋めたもの（引数を数えるのに使う）。"""
    kotlin = ctx.kotlin
    local = local_names(ctx, body)
    allowed_any = ANY_MEMBERS | proj.generic_ext | imported_names
    reported = OrderedDict()
    judged = {}

    def member_sigs(d, name):
        funcs, props, unknown, closed = proj.funcs_of(d)
        if not closed or name in props or name in unknown or not funcs.get(name) or name in allowed_any:
            return None
        if name in proj.ext_names_for(d):
            return None
        return funcs[name]

    def judge(entries, call):
        """entries: [(バリアントのマスク, [Sig] か None（判定しない）)]。合わないバリアントのマスクと Sig の一覧。"""
        have = there = 0
        sigs_all = []
        for mask, sigs in entries:
            there |= mask
            if sigs is None or any(sig_accepts(x, *call) for x in sigs):
                have |= mask
            else:
                sigs_all.extend(x for x in sigs if x not in sigs_all)
        return there & ctx.mask & ~have, sigs_all

    def check(rule, key, pos, label, name, entries, open_pos, lambda_ok=True):
        call = parse_call(argbody, open_pos, kotlin, lambda_ok)
        if call is None:
            return
        ck = (key, call[0], tuple(call[1]), call[2])
        if ck not in judged:
            judged[ck] = judge(entries, call)
        miss, sigs = judged[ck]
        if not miss:
            return
        msg = mismatch_message(label, name, sigs, call)
        if (key, msg) in reported:
            reported[(key, msg)][3] += 1
        else:
            reported[(key, msg)] = [rule, pos, msg, 1, miss]

    def visible_types(name):
        return [d for d in proj.resolve_type(name, ctx) if proj.visible(d, ctx)]

    def ctor_entries(cands):
        out = []
        for d in cands:
            if d.kinds & {"facade", "aidl"} or d.ctors is None or d.funcs.get("invoke"):
                continue
            out.append((d.ctx.mask, d.ctors))
        return out

    # コンストラクタ（Kotlin: Foo(...)、Java: new Foo(...)）
    if kotlin:
        ctor_re = r"(?<![\w.$@:])([A-Z]\w*(?:\.[A-Z]\w*)*)" + CALL_TARGS + r"\("
    else:
        ctor_re = r"\bnew\s+([A-Z]\w*(?:\.[A-Z]\w*)*)" + CALL_TARGS + r"\("
    for m in re.finditer(ctor_re, body):
        tname = m.group(1)
        if kotlin:
            pw = re.search(r"(\w+)\s*$", body[max(0, m.start() - 40):m.start()])
            if (pw and pw.group(1) in K_DECL_WORDS) or tname in local or tname in proj.top_fun_names:
                continue
            # 親クラスのコンストラクタの呼び出しなら、直後の { はクラスの本体
            in_header = any(d.start <= m.start() < d.hdr_end for d in ctx.decls) or \
                bool(re.search(r"\bobject\s*:\s*$", body[max(0, m.start() - 40):m.start()]))
        else:
            in_header = False
        cands = visible_types(tname)
        entries = ctor_entries(cands)
        if not entries:
            continue
        d = cands[0]
        check("argument-mismatch", ("ctor", tname), m.start(1), "%s(...)" % d.display, d.display, entries,
              m.end() - 1, not in_header)

    # Foo.bar(...)（object・companion・static）
    for m in re.finditer(r"(?<![\w.$])([A-Z]\w*)\s*\.\s*([a-z_]\w*)" + CALL_TARGS + (r"([({])" if kotlin else r"(\()"),
                         body):
        tname, name = m.group(1), m.group(2)
        cands = [d for d in visible_types(tname) if "annotation" not in d.kinds]
        if not cands:
            continue
        entries = [(d.ctx.mask, member_sigs(d, name)) for d in cands]
        check("argument-mismatch", ("static", tname, name), m.start(1), "%s.%s(...)" % (cands[0].display, name),
              name, entries, m.start(3))

    # コンストラクタの呼び出しに続く呼び出し（Kotlin: Foo().bar(...)、Java: new Foo().bar(...)）
    chain = (r"(?<![\w.$])([A-Z]\w*)" if kotlin else r"\bnew\s+([A-Z]\w*)") + \
        r"\s*\((?:[^()]|\([^()]*\))*\)\s*(?:\?|!!)?\s*\.\s*([A-Za-z_]\w*)" + CALL_TARGS + \
        (r"([({])" if kotlin else r"(\()")
    for m in re.finditer(chain, body):
        tname, name = m.group(1), m.group(2)
        if tname in local or tname in proj.top_fun_names:
            continue
        cands = [d for d in visible_types(tname) if not (d.kinds & {"facade", "annotation", "object"})]
        if not cands:
            continue
        entries = [(d.ctx.mask, member_sigs(d, name)) for d in cands]
        check("argument-mismatch", ("new", tname, name), m.start(1), "%s(...).%s(...)" % (cands[0].display, name),
              name, entries, m.start(3))

    # 変数経由（repo.load(...)、every { repo.load(any()) } など）
    resolved = variable_types(proj, ctx, body)
    if resolved:
        pat = re.compile(r"(?:(?<![\w.$])|(?<=this\.))(%s)\s*(?:\?|!!)?\s*\.\s*([A-Za-z_]\w*)%s%s"
                         % ("|".join(re.escape(v) for v in sorted(resolved, key=len, reverse=True)), CALL_TARGS,
                            r"([({])" if kotlin else r"(\()"))
        for m in pat.finditer(body):
            var, name = m.group(1), m.group(2)
            cands = resolved[var]
            entries = [(d.ctx.mask, member_sigs(d, name)) for d in cands]
            check("argument-mismatch-instance", ("var", var, name), m.start(1),
                  "%s.%s(...)（%s）" % (var, name, cands[0].display), name, entries, m.start(3))

    # トップレベル関数（Kotlin: import したもの・同じパッケージ・ワイルドカード。Java: static import したもの）
    own = set()
    for d in ctx.decls:
        own |= proj.members_of(d)[0]
    for m in re.finditer(r"(?<![\w.$:@])([a-z_]\w*)" + CALL_TARGS + (r"([({])" if kotlin else r"(\()"), body):
        name = m.group(1)
        if name in local or name in own or name in KOTLIN_BUILTINS:
            continue
        pw = re.search(r"(\w+)\s*$", body[max(0, m.start() - 40):m.start()])
        if pw and pw.group(1) in K_DECL_WORDS | {"new"}:
            continue
        entries = top_level_entries(proj, ctx, name, member_sigs)
        if not entries:
            continue
        check("argument-mismatch", ("top", name), m.start(1), "%s(...)" % name, name, entries, m.start(2))

    for rule, pos, msg, count, miss in reported.values():
        add(rule, pos, msg + ("（%d 箇所）" % count if count > 1 else ""), miss=miss)


def top_level_entries(proj, ctx, name, member_sigs):
    """トップレベル関数 name の呼び出し先: [(バリアントのマスク, [Sig] か None)]。プロジェクトの関数でなければ []。"""
    def from_files(pkg, real):
        out = []
        for fctx in proj.top_funcs.get((pkg, real), ()):
            if not proj.kind_visible(_CtxRef(fctx), ctx):
                continue
            sigs = fctx.topfuncs[real]
            out.append((fctx.mask, None if None in sigs else sigs))
        return out

    fq = ctx.explicit.get(name)
    if fq:
        if "." not in fq:
            return []
        parent, real = fq.rsplit(".", 1)
        out = from_files(parent, real)
        if out:
            return out
        return [(d.ctx.mask, member_sigs(d, real)) for d in proj.types_by_fqn.get(parent, [])
                if proj.visible(d, ctx)]
    if proj.ext_all is None:
        proj.ext_all = set().union(*proj.ext.values()) if proj.ext else set()
    if not ctx.kotlin or name in proj.ext_all or name in proj.generic_ext:
        return []
    out = from_files(ctx.pkg, name)
    if out:
        return out
    for w in ctx.wildcards:
        out += from_files(w, name)
    return out


class _CtxRef(object):
    __slots__ = ("ctx",)

    def __init__(self, ctx):
        self.ctx = ctx


def check_resources(proj, ctx, body, add):
    r_names = {}
    bare_external = False
    for imp in ctx.imports:
        if imp["wildcard"]:
            continue
        fq = imp["fq"]
        if fq.rsplit(".", 1)[-1] != "R":
            continue
        project = fq.rsplit(".", 1)[0] in proj.packages or proj.is_project_scoped(fq)
        if imp["alias"]:
            r_names[imp["alias"]] = project
        elif not project:
            bare_external = True
    r_names.setdefault("R", not bare_external)
    pat = re.compile(r"(?<![\w.$])((?:[a-z_]\w*\.)+)?(%s)\s*\.\s*([a-z]\w*)\s*\.\s*([A-Za-z_]\w*)"
                     % "|".join(re.escape(n) for n in r_names))
    reported = set()
    for m in pat.finditer(body):
        qual, rname, rtype, name = m.group(1), m.group(2), m.group(3), m.group(4)
        if rtype not in RES_TYPES:
            continue
        if qual:
            q = qual.rstrip(".")
            if not (q in proj.packages or proj.is_project_scoped(q + ".R")):
                continue
        elif not r_names.get(rname):
            continue
        if name in proj.resources.get(rtype, ()) or (rtype, name) in reported:
            continue
        reported.add((rtype, name))
        add("missing-resource", m.start(2), "R.%s.%s が見つかりません" % (rtype, name))


# ---------------------------------------------------------------------------
# 集計
# ---------------------------------------------------------------------------
def sourceset_findings(proj, files):
    groups = OrderedDict()
    for f in sorted(files, key=lambda x: (x["module"], x["set"])):
        groups.setdefault((f["module"], f["set"], f["setKind"]), []).append(f)
    sets = []
    for (mname, sset, skind), fs in groups.items():
        findings = []
        mdir = next((m.dir for m in proj.modules.values() if m.name == mname), None)
        mod = proj.modules.get(mdir) if mdir is not None else None
        if skind == "androidTest" and mod is not None:
            text = mod.text + "\n" + proj.shared_text
            if not re.search(r"testInstrumentationRunner", text, re.I):
                findings.append(finding("no-instrumentation-runner", 0,
                                        "%s に testInstrumentationRunner の指定が見つかりません" % mname, ""))
            elif proj.androidx and re.search(r"testInstrumentationRunner\b[^\n]*android\.support\.test", mod.text):
                findings.append(finding("old-instrumentation-runner", 0,
                                        "testInstrumentationRunner に android.support.test のランナーを指定しています",
                                        ""))
        sets.append({"module": mname, "set": sset, "setKind": skind, "findings": findings,
                     "paths": [f["path"] for f in fs]})
    return sets


def finalize(f):
    f["findings"].sort(key=lambda x: (SEV_ORDER[x["sev"]], x["line"]))
    sevs = {x["sev"] for x in f["findings"]}
    if "error" in sevs:
        f["status"] = "broken"
    elif "warning" in sevs:
        f["status"] = "suspect"
    elif f["classIgnored"] or (f["tests"] and f["ignored"] >= f["tests"]):
        f["status"] = "disabled"
    else:
        f["status"] = "ok"
    f["disabled"] = bool(f["classIgnored"] or (f["tests"] and f["ignored"] >= f["tests"]))
    f.pop("line0", None)


def build_result(root, proj, files, sets, warnings, t0, use_git, n_sources, variant=None):
    by_path = {f["path"]: f for f in files}
    set_rows = []
    for s in sets:
        fs = [by_path[p] for p in s["paths"]]
        counts = Counter(f["status"] for f in fs if f["kind"] == "test")
        set_rows.append({"module": s["module"], "set": s["set"], "setKind": s["setKind"],
                         "files": len([f for f in fs if f["kind"] == "test"]),
                         "helpers": len([f for f in fs if f["kind"] == "helper"]),
                         "tests": sum(f["tests"] for f in fs),
                         "status": {k: counts.get(k, 0) for k in STATUS_LABELS},
                         "findings": s["findings"]})
    rule_counts = Counter()
    rule_files = Counter()
    for f in files:
        seen = set()
        for x in f["findings"]:
            rule_counts[x["rule"]] += 1
            seen.add(x["rule"])
        for r in seen:
            rule_files[r] += 1
    for s in sets:
        for x in s["findings"]:
            rule_counts[x["rule"]] += 1
    status_counts = Counter(f["status"] for f in files if f["kind"] == "test")
    return {
        "meta": {
            "title": os.path.basename(os.path.abspath(root)) or root,
            "root": os.path.abspath(root),
            "generated": datetime.datetime.now().strftime("%Y-%m-%d %H:%M"),
            "elapsed": round(time.time() - t0, 2),
            "sources": n_sources,
            "androidx": proj.androidx,
            "git": use_git,
            "warnings": warnings,
            "statuses": [{"id": k, "label": v, "count": status_counts.get(k, 0)} for k, v in STATUS_LABELS.items()],
            "rules": [{"id": k, "sev": v[0], "label": v[1], "desc": v[2], "count": rule_counts.get(k, 0),
                       "files": rule_files.get(k, 0)} for k, v in RULES.items()],
            "variants": [v[0] for v in proj.variants],
            "variant": variant,
            "partialFindings": sum(1 for f in files for x in f["findings"] if x.get("in")),
            "notInBuild": sum(1 for f in files if f["inLabel"] == "ビルド外"),
            "testFiles": sum(1 for f in files if f["kind"] == "test"),
            "helperFiles": sum(1 for f in files if f["kind"] == "helper"),
            "tests": sum(f["tests"] for f in files),
        },
        "files": files,
        "sets": set_rows,
    }


# ---------------------------------------------------------------------------
# 出力
# ---------------------------------------------------------------------------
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


CSV_HEADER = ["状態", "種類", "モジュール", "ソースセット", "ファイル", "テスト数", "重要度", "ルール", "行",
              "内容", "コード", "コンパイルされるバリアント", "指摘が当てはまるバリアント"]
SEV_LABELS = {"error": "エラー", "warning": "警告", "info": "情報"}


def write_csv(data, out_path):
    rules = {r["id"]: r["label"] for r in data["meta"]["rules"]}
    with open(out_path, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(CSV_HEADER)
        for x in data["files"]:
            head = [STATUS_LABELS[x["status"]], "テスト" if x["kind"] == "test" else "ヘルパー", x["module"],
                    x["set"], x["path"], x["tests"]]
            file_in = x.get("inLabel") or "すべて"
            if not x["findings"]:
                w.writerow(head + ["", "", "", "", "", file_in, ""])
            for fd in x["findings"]:
                w.writerow(head + [SEV_LABELS[fd["sev"]], rules[fd["rule"]], fd["line"] or "", fd["msg"], fd["code"],
                                   file_in, fd.get("inLabel") or ""])
        for s in data["sets"]:
            for fd in s["findings"]:
                w.writerow(["", "ソースセット", s["module"], s["set"], "", s["tests"], SEV_LABELS[fd["sev"]],
                            rules[fd["rule"]], "", fd["msg"], "", "", ""])


def write_json(data, out_path):
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)


def print_summary(data, out=None):
    out = out or sys.stderr
    meta = data["meta"]
    print("", file=out)
    print("テストファイル: %d（テスト %d 件）/ ヘルパー: %d" % (meta["testFiles"], meta["tests"], meta["helperFiles"]),
          file=out)
    for s in meta["statuses"]:
        print("  %s: %d" % (s["label"], s["count"]), file=out)
    top = [r for r in meta["rules"] if r["count"]]
    if top:
        print("検出したもの:", file=out)
        for r in top:
            print("  [%s] %s: %d 件" % (SEV_LABELS[r["sev"]], r["label"], r["count"]), file=out)
    if meta["variant"]:
        print("バリアント: %s（このバリアントでコンパイルされるテストを、このバリアントで判定）" % meta["variant"], file=out)
    elif len(meta["variants"]) > 1:
        print("バリアント: %d 個（それぞれで判定して合わせる。一部のバリアントだけで起きる指摘: %d 件）"
              % (len(meta["variants"]), meta["partialFindings"]), file=out)
    for w in meta["warnings"]:
        print("警告: " + w, file=out)


def main(argv=None):
    ap = argparse.ArgumentParser(
        description="Android プロジェクトの test / androidTest から、メンテナンスされておらずコンパイル・実行できない"
                    "可能性が高いテストを検出し、HTML / CSV / JSON で一覧化します。")
    ap.add_argument("project", help="Android プロジェクトのルートディレクトリ")
    ap.add_argument("-o", "--output", default="stale-tests.html", help="出力 HTML（既定: stale-tests.html）")
    ap.add_argument("--csv", help="検出結果を CSV でも出力する場合のパス")
    ap.add_argument("--json", help="検出結果を JSON でも出力する場合のパス")
    ap.add_argument("--exclude", action="append", default=[], metavar="GLOB",
                    help="除外するパス（ルートからの相対, glob）。複数指定可。例: 'legacy/*'")
    ap.add_argument("--project-package", action="append", default=[], metavar="PKG",
                    help="プロジェクトのパッケージとして扱う接頭辞。複数指定可（namespace などから自動で判定したものに追加）")
    ap.add_argument("--external-package", action="append", default=[], metavar="PKG",
                    help="プロジェクト外（社内ライブラリなど）として扱うパッケージの接頭辞。複数指定可")
    ap.add_argument("--git", action="store_true",
                    help="git の履歴から最終更新日を読み、テスト対象より長く更新されていないテストを示す")
    ap.add_argument("--stale-days", type=int, default=365, metavar="N",
                    help="--git で「対象より古い」とする日数の差（既定: 365）")
    ap.add_argument("--variant", metavar="NAME",
                    help="このビルドバリアント（例: freeDebug）でコンパイルされるテストだけを、このバリアントで判定する。"
                         "既定はすべてのバリアントでそれぞれ判定して合わせる")
    ap.add_argument("--list-variants", action="store_true", help="ビルドバリアントの一覧を表示して終了する")
    ap.add_argument("--title", help="HTML に表示するタイトル（既定: ルートディレクトリ名）")
    ap.add_argument("-q", "--quiet", action="store_true", help="進捗とサマリーの表示を抑制する")
    args = ap.parse_args(argv)

    if not os.path.isdir(args.project):
        ap.error("ディレクトリが見つかりません: %s" % args.project)
    if args.list_variants:
        lines = av.describe_variants(av.find_modules(os.path.abspath(args.project), args.exclude))
        print("\n".join(lines) if lines else "ビルドバリアントが見つかりません")
        return 0
    try:
        data = scan_project(args.project, args.exclude, args.project_package, args.external_package,
                            use_git=args.git, stale_days=args.stale_days, verbose=not args.quiet,
                            variant=args.variant)
    except av.VariantError as e:
        print(str(e), file=sys.stderr)
        return 2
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
    return 0


if __name__ == "__main__":
    sys.exit(main())
