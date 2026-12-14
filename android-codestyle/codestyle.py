#!/usr/bin/env python3
"""
android-codestyle: Android Studio / IntelliJ IDEA のプロジェクトのコードスタイル設定
（.idea/codeStyles/Project.xml と codeStyleConfig.xml）を解析して、
設定されている内容を日本語の説明つきで一覧表示する静的解析ツール。

- Python 3.8+ 標準ライブラリのみで動作（追加インストール不要・ネットワーク通信なし）
- 対象のファイルは読むだけで書き換えない
- 言語ごと（全般 / Kotlin / Java / XML …）に、設定値を「長い場合は折り返す（1）」のような
  読める形にして表示する。import の並び順・ワイルドカード import のパッケージ・
  XML 属性などの並び替えルール（arrangement）も読みやすくする
- codeStyleConfig.xml から、Project.xml が実際に使われる設定かどうかを判定する
- ルートの .editorconfig があれば、その内容も表示する（IDE では Project.xml より優先されるため）

使い方:
    python3 codestyle.py <プロジェクトのルート | .idea | .idea/codeStyles | Project.xml>
                         [-o 出力.html] [--csv 出力.csv] [--json 出力.json] [--text] [--no-html]
"""
import argparse
import csv
import datetime
import json
import os
import sys
import xml.etree.ElementTree as ET
from collections import OrderedDict

TOOL_DIR = os.path.dirname(os.path.abspath(__file__))
TEMPLATE_PATH = os.path.join(TOOL_DIR, "template.html")
DATA_MARKER = "/*__CODESTYLE_DATA__*/null"
INT_MAX = "2147483647"

# ---------------------------------------------------------------------------
# 設定項目の説明
# ---------------------------------------------------------------------------

LABELS = {
    # 全般
    "LINE_SEPARATOR": "改行コード",
    "RIGHT_MARGIN": "右マージン（ハードラップする桁数）",
    "WRAP_WHEN_TYPING_REACHES_RIGHT_MARGIN": "右マージンに達したら入力中に折り返す",
    "WRAP_ON_TYPING": "右マージンに達したら入力中に折り返す",
    "SOFT_MARGINS": "ビジュアルガイド（ソフトマージン）の桁",
    "FORMATTER_TAGS_ENABLED": "@formatter:off / on のマーカーを有効にする",
    "FORMATTER_OFF_TAG": "フォーマッターをオフにするマーカー",
    "FORMATTER_ON_TAG": "フォーマッターをオンにするマーカー",
    "FORMATTER_TAGS_ACCEPT_REGEXP": "マーカーを正規表現として扱う",
    "AUTODETECT_INDENTS": "ファイルのインデントを検出して使う",
    "ENABLE_SECOND_REFORMAT": "2 回目の再フォーマットを有効にする",
    "OTHER_INDENT_OPTIONS": "その他のファイルのインデント",
    "USE_SAME_INDENTS": "すべての言語で同じインデントを使う（旧形式）",
    # インデント
    "INDENT_SIZE": "インデント",
    "CONTINUATION_INDENT_SIZE": "継続インデント",
    "TAB_SIZE": "タブ幅",
    "USE_TAB_CHARACTER": "タブ文字を使う",
    "SMART_TABS": "スマートタブ",
    "LABEL_INDENT_SIZE": "ラベルのインデント",
    "LABEL_INDENT_ABSOLUTE": "ラベルを絶対位置でインデントする",
    "KEEP_INDENTS_ON_EMPTY_LINES": "空行のインデントを残す",
    "USE_RELATIVE_INDENTS": "相対インデントを使う",
    # 空行・改行の保持
    "KEEP_LINE_BREAKS": "改行を保持する",
    "KEEP_FIRST_COLUMN_COMMENT": "1 桁目のコメントを保持する",
    "KEEP_CONTROL_STATEMENT_IN_ONE_LINE": "制御文を 1 行のまま保持する",
    "KEEP_BLANK_LINES_IN_CODE": "コード中に保持する空行の最大数",
    "KEEP_BLANK_LINES_IN_DECLARATIONS": "宣言中に保持する空行の最大数",
    "KEEP_BLANK_LINES_BEFORE_RBRACE": "} の前に保持する空行の最大数",
    "KEEP_BLANK_LINES_BETWEEN_PACKAGE_DECLARATION_AND_HEADER": "package の前に保持する空行の最大数",
    "KEEP_SIMPLE_BLOCKS_IN_ONE_LINE": "単純なブロックを 1 行のまま保持する",
    "KEEP_SIMPLE_METHODS_IN_ONE_LINE": "単純なメソッドを 1 行のまま保持する",
    "KEEP_SIMPLE_LAMBDAS_IN_ONE_LINE": "単純なラムダを 1 行のまま保持する",
    "KEEP_SIMPLE_CLASSES_IN_ONE_LINE": "単純なクラスを 1 行のまま保持する",
    "KEEP_MULTIPLE_EXPRESSIONS_IN_ONE_LINE": "複数の式を 1 行のまま保持する",
    "BLANK_LINES_BEFORE_PACKAGE": "package の前の空行",
    "BLANK_LINES_AFTER_PACKAGE": "package の後の空行",
    "BLANK_LINES_BEFORE_IMPORTS": "import の前の空行",
    "BLANK_LINES_AFTER_IMPORTS": "import の後の空行",
    "BLANK_LINES_AROUND_CLASS": "クラスの前後の空行",
    "BLANK_LINES_AROUND_FIELD": "フィールドの前後の空行",
    "BLANK_LINES_AROUND_METHOD": "メソッドの前後の空行",
    "BLANK_LINES_AROUND_FIELD_IN_INTERFACE": "インターフェースのフィールドの前後の空行",
    "BLANK_LINES_AROUND_METHOD_IN_INTERFACE": "インターフェースのメソッドの前後の空行",
    "BLANK_LINES_BEFORE_METHOD_BODY": "メソッド本体の前の空行",
    "BLANK_LINES_AFTER_CLASS_HEADER": "クラスの宣言の後の空行",
    "BLANK_LINES_AFTER_ANONYMOUS_CLASS_HEADER": "無名クラスの宣言の後の空行",
    "BLANK_LINES_BEFORE_CLASS_END": "クラスの終わりの前の空行",
    "BLANK_LINES_AROUND_BLOCK_WHEN_BRANCHES": "when の分岐（ブロック）の前後の空行",
    "BLANK_LINES_BEFORE_DECLARATION_WITH_COMMENT_OR_ANNOTATION_ON_SEPARATE_LINE":
        "別の行にコメント・アノテーションがある宣言の前の空行",
    # 揃え
    "ALIGN_MULTILINE_PARAMETERS": "複数行の引数（宣言）を揃える",
    "ALIGN_MULTILINE_PARAMETERS_IN_CALLS": "複数行の引数（呼び出し）を揃える",
    "ALIGN_MULTILINE_EXTENDS_LIST": "複数行の継承リストを揃える",
    "ALIGN_MULTILINE_BINARY_OPERATION": "複数行の二項演算を揃える",
    "ALIGN_MULTILINE_ASSIGNMENT": "複数行の代入を揃える",
    "ALIGN_MULTILINE_TERNARY_OPERATION": "複数行の三項演算を揃える",
    "ALIGN_MULTILINE_CHAINED_METHODS": "複数行のメソッドチェーンを揃える",
    "ALIGN_MULTILINE_ARRAY_INITIALIZER_EXPRESSION": "複数行の配列初期化を揃える",
    "ALIGN_MULTILINE_METHOD_BRACKETS": "複数行のメソッドの括弧を揃える",
    "ALIGN_MULTILINE_EXTENDS_LIST_IN_PARENTHESES": "複数行の継承リストを括弧内で揃える",
    "ALIGN_IN_COLUMNS_CASE_BRANCH": "when の分岐を列で揃える",
    "ALIGN_GROUP_FIELD_DECLARATIONS": "フィールドの宣言を列で揃える",
    # 折り返し
    "WRAP_LONG_LINES": "長い行を折り返す",
    "WRAP_COMMENTS": "コメントを右マージンで折り返す",
    "CALL_PARAMETERS_WRAP": "引数（呼び出し）の折り返し",
    "METHOD_PARAMETERS_WRAP": "引数（宣言）の折り返し",
    "EXTENDS_LIST_WRAP": "継承リストの折り返し",
    "EXTENDS_KEYWORD_WRAP": "extends キーワードの折り返し",
    "THROWS_LIST_WRAP": "throws リストの折り返し",
    "METHOD_CALL_CHAIN_WRAP": "メソッドチェーンの折り返し",
    "ASSIGNMENT_WRAP": "代入の折り返し",
    "BINARY_OPERATION_WRAP": "二項演算の折り返し",
    "TERNARY_OPERATION_WRAP": "三項演算の折り返し",
    "ARRAY_INITIALIZER_WRAP": "配列初期化の折り返し",
    "ENUM_CONSTANTS_WRAP": "enum 定数の折り返し",
    "FOR_STATEMENT_WRAP": "for 文の折り返し",
    "RESOURCE_LIST_WRAP": "try-with-resources の折り返し",
    "CLASS_ANNOTATION_WRAP": "クラスのアノテーションの折り返し",
    "METHOD_ANNOTATION_WRAP": "メソッドのアノテーションの折り返し",
    "FIELD_ANNOTATION_WRAP": "フィールドのアノテーションの折り返し",
    "PARAMETER_ANNOTATION_WRAP": "引数のアノテーションの折り返し",
    "VARIABLE_ANNOTATION_WRAP": "ローカル変数のアノテーションの折り返し",
    "ENUM_FIELD_ANNOTATION_WRAP": "enum 定数のアノテーションの折り返し",
    "WRAP_EXPRESSION_BODY_FUNCTIONS": "式本体の関数（= 式）の折り返し",
    "WRAP_ELVIS_EXPRESSIONS": "エルビス演算子（?:）の折り返し",
    "WRAP_FIRST_METHOD_IN_CALL_CHAIN": "メソッドチェーンの最初の呼び出しも折り返す",
    "CALL_PARAMETERS_LPAREN_ON_NEXT_LINE": "引数（呼び出し）: ( の後で改行する",
    "CALL_PARAMETERS_RPAREN_ON_NEXT_LINE": "引数（呼び出し）: ) の前で改行する",
    "METHOD_PARAMETERS_LPAREN_ON_NEXT_LINE": "引数（宣言）: ( の後で改行する",
    "METHOD_PARAMETERS_RPAREN_ON_NEXT_LINE": "引数（宣言）: ) の前で改行する",
    "PARENTHESES_EXPRESSION_LPAREN_WRAP": "括弧の式: ( の後で改行する",
    "PARENTHESES_EXPRESSION_RPAREN_WRAP": "括弧の式: ) の前で改行する",
    "IF_RPAREN_ON_NEW_LINE": "if の条件: ) の前で改行する",
    "PLACE_ASSIGNMENT_SIGN_ON_NEXT_LINE": "代入の = を次の行に置く",
    "BINARY_OPERATION_SIGN_ON_NEXT_LINE": "二項演算子を次の行に置く",
    "TERNARY_OPERATION_SIGNS_ON_NEXT_LINE": "三項演算子の ? : を次の行に置く",
    "LINE_BREAK_AFTER_MULTILINE_WHEN_ENTRY": "複数行の when の分岐の後に空行を入れる",
    # 波括弧
    "BRACE_STYLE": "波括弧の位置（その他）",
    "CLASS_BRACE_STYLE": "波括弧の位置（クラス）",
    "METHOD_BRACE_STYLE": "波括弧の位置（メソッド）",
    "LAMBDA_BRACE_STYLE": "波括弧の位置（ラムダ）",
    "LBRACE_ON_NEXT_LINE": "{ を次の行に置く",
    "IF_BRACE_FORCE": "if の波括弧を強制する",
    "FOR_BRACE_FORCE": "for の波括弧を強制する",
    "WHILE_BRACE_FORCE": "while の波括弧を強制する",
    "DOWHILE_BRACE_FORCE": "do-while の波括弧を強制する",
    "ELSE_ON_NEW_LINE": "else を新しい行に置く",
    "CATCH_ON_NEW_LINE": "catch を新しい行に置く",
    "FINALLY_ON_NEW_LINE": "finally を新しい行に置く",
    "WHILE_ON_NEW_LINE": "do-while の while を新しい行に置く",
    "SPECIAL_ELSE_IF_TREATMENT": "else if を特別扱いする",
    # 空白
    "SPACE_AFTER_COMMA": "カンマの後に空白",
    "SPACE_BEFORE_COMMA": "カンマの前に空白",
    "SPACE_AFTER_SEMICOLON": "セミコロンの後に空白",
    "SPACE_AFTER_TYPE_CAST": "キャストの後に空白",
    "SPACE_AROUND_ASSIGNMENT_OPERATORS": "代入演算子の前後に空白",
    "SPACE_AROUND_LOGICAL_OPERATORS": "論理演算子の前後に空白",
    "SPACE_AROUND_EQUALITY_OPERATORS": "等価演算子の前後に空白",
    "SPACE_AROUND_RELATIONAL_OPERATORS": "比較演算子の前後に空白",
    "SPACE_AROUND_ADDITIVE_OPERATORS": "加減算演算子の前後に空白",
    "SPACE_AROUND_MULTIPLICATIVE_OPERATORS": "乗除算演算子の前後に空白",
    "SPACE_AROUND_UNARY_OPERATOR": "単項演算子の前後に空白",
    "SPACE_AROUND_LAMBDA_ARROW": "ラムダの矢印の前後に空白",
    "SPACE_AROUND_RANGE": "範囲演算子（..）の前後に空白",
    "SPACE_AROUND_FUNCTION_TYPE_ARROW": "関数型の矢印の前後に空白",
    "SPACE_AROUND_WHEN_ARROW": "when の矢印の前後に空白",
    "SPACE_BEFORE_LAMBDA_ARROW": "ラムダの矢印の前に空白",
    "SPACE_BEFORE_TYPE_COLON": "型の : の前に空白",
    "SPACE_AFTER_TYPE_COLON": "型の : の後に空白",
    "SPACE_BEFORE_EXTEND_COLON": "継承の : の前に空白",
    "SPACE_AFTER_EXTEND_COLON": "継承の : の後に空白",
    "SPACE_BEFORE_WHEN_PARENTHESES": "when の ( の前に空白",
    "SPACE_BEFORE_IF_PARENTHESES": "if の ( の前に空白",
    "SPACE_BEFORE_FOR_PARENTHESES": "for の ( の前に空白",
    "SPACE_BEFORE_WHILE_PARENTHESES": "while の ( の前に空白",
    "SPACE_BEFORE_CATCH_PARENTHESES": "catch の ( の前に空白",
    "SPACE_BEFORE_METHOD_PARENTHESES": "メソッド宣言の ( の前に空白",
    "SPACE_BEFORE_METHOD_CALL_PARENTHESES": "メソッド呼び出しの ( の前に空白",
    "SPACE_BEFORE_ANNOTATION_ARRAY_INITIALIZER_LBRACE": "アノテーションの配列の { の前に空白",
    "SPACE_BEFORE_ARRAY_INITIALIZER_LBRACE": "配列初期化の { の前に空白",
    "SPACE_WITHIN_BRACES": "波括弧の内側に空白",
    "SPACE_WITHIN_PARENTHESES": "丸括弧の内側に空白",
    "SPACE_WITHIN_BRACKETS": "角括弧の内側に空白",
    "SPACE_WITHIN_ARRAY_INITIALIZER_BRACES": "配列初期化の波括弧の内側に空白",
    "SPACE_BEFORE_QUEST": "? の前に空白",
    "SPACE_AFTER_QUEST": "? の後に空白",
    "SPACE_BEFORE_COLON": ": の前に空白",
    "SPACE_AFTER_COLON": ": の後に空白",
    "INSERT_WHITESPACES_IN_SIMPLE_ONE_LINE_METHOD": "1 行の単純なメソッドの波括弧の内側に空白",
    # コメント
    "LINE_COMMENT_AT_FIRST_COLUMN": "行コメントを 1 桁目に置く",
    "BLOCK_COMMENT_AT_FIRST_COLUMN": "ブロックコメントを 1 桁目に置く",
    "LINE_COMMENT_ADD_SPACE": "行コメントの // の後に空白を入れる",
    "LINE_COMMENT_ADD_SPACE_ON_REFORMAT": "再フォーマット時に行コメントの // の後に空白を入れる",
    "BLOCK_COMMENT_ADD_SPACE": "ブロックコメントの /* の後に空白を入れる",
    # 並び替え
    "FORCE_REARRANGE_MODE": "再フォーマット時の並び替え",
    # Kotlin
    "CODE_STYLE_DEFAULTS": "ベースにするスタイル",
    "NAME_COUNT_TO_USE_STAR_IMPORT": "この数以上の名前を同じパッケージから import したらワイルドカード import にする",
    "NAME_COUNT_TO_USE_STAR_IMPORT_FOR_MEMBERS": "この数以上のメンバーを import したらワイルドカード import にする",
    "IMPORT_NESTED_CLASSES": "ネストしたクラスを import する",
    "PACKAGES_TO_USE_STAR_IMPORTS": "常にワイルドカード import するパッケージ",
    "PACKAGES_IMPORT_LAYOUT": "import の並び順",
    "ALLOW_TRAILING_COMMA": "末尾カンマを使う（宣言側）",
    "ALLOW_TRAILING_COMMA_ON_CALL_SITE": "末尾カンマを使う（呼び出し側）",
    "CONTINUATION_INDENT_IN_PARAMETER_LISTS": "引数リスト（宣言）に継続インデントを使う",
    "CONTINUATION_INDENT_IN_ARGUMENT_LISTS": "引数リスト（呼び出し）に継続インデントを使う",
    "CONTINUATION_INDENT_FOR_EXPRESSION_BODIES": "式本体に継続インデントを使う",
    "CONTINUATION_INDENT_FOR_CHAINED_CALLS": "メソッドチェーンに継続インデントを使う",
    "CONTINUATION_INDENT_IN_SUPERTYPE_LISTS": "継承リストに継続インデントを使う",
    "CONTINUATION_INDENT_IN_IF_CONDITIONS": "if の条件に継続インデントを使う",
    "CONTINUATION_INDENT_IN_ELVIS": "エルビス演算子に継続インデントを使う",
    "INDENT_BEFORE_ARROW_ON_NEW_LINE": "改行した矢印の前でインデントする",
    # Java
    "CLASS_COUNT_TO_USE_IMPORT_ON_DEMAND": "この数以上のクラスを同じパッケージから import したらワイルドカード import にする",
    "NAMES_COUNT_TO_USE_IMPORT_ON_DEMAND": "この数以上の static メンバーを import したらワイルドカード import にする",
    "IMPORT_LAYOUT_TABLE": "import の並び順",
    "PACKAGES_TO_USE_IMPORT_ON_DEMAND": "常にワイルドカード import するパッケージ",
    "USE_SINGLE_CLASS_IMPORTS": "単一クラスの import を使う",
    "USE_FQ_CLASS_NAMES": "完全修飾名を使う",
    "INSERT_INNER_CLASS_IMPORTS": "内部クラスを import する",
    "LAYOUT_STATIC_IMPORTS_SEPARATELY": "static import を分けて並べる",
    "LAYOUT_ON_DEMAND_IMPORT_FROM_SAME_PACKAGE_FIRST": "同じパッケージのワイルドカード import を先に並べる",
    "GENERATE_FINAL_LOCALS": "生成するローカル変数に final を付ける",
    "GENERATE_FINAL_PARAMETERS": "生成する引数に final を付ける",
    "FIELD_NAME_PREFIX": "フィールド名の接頭辞",
    "STATIC_FIELD_NAME_PREFIX": "static フィールド名の接頭辞",
    "PARAMETER_NAME_PREFIX": "引数名の接頭辞",
    "LOCAL_VARIABLE_NAME_PREFIX": "ローカル変数名の接頭辞",
    "FIELD_NAME_SUFFIX": "フィールド名の接尾辞",
    "JD_ALIGN_PARAM_COMMENTS": "Javadoc: @param の説明を揃える",
    "JD_ALIGN_EXCEPTION_COMMENTS": "Javadoc: @throws の説明を揃える",
    "JD_ADD_BLANK_AFTER_DESCRIPTION": "Javadoc: 説明の後に空行を入れる",
    "JD_P_AT_EMPTY_LINES": "Javadoc: 空行に <p> を入れる",
    "JD_KEEP_EMPTY_LINES": "Javadoc: 空行を保持する",
    "JD_KEEP_EMPTY_PARAMETER": "Javadoc: 説明のない @param を保持する",
    "JD_KEEP_EMPTY_RETURN": "Javadoc: 説明のない @return を保持する",
    "JD_KEEP_EMPTY_EXCEPTION": "Javadoc: 説明のない @throws を保持する",
    "ENABLE_JAVADOC_FORMATTING": "Javadoc をフォーマットする",
    # XML
    "XML_KEEP_LINE_BREAKS": "改行を保持する",
    "XML_KEEP_LINE_BREAKS_IN_TEXT": "テキスト中の改行を保持する",
    "XML_KEEP_BLANK_LINES": "保持する空行の最大数",
    "XML_ALIGN_ATTRIBUTES": "属性を揃える",
    "XML_ALIGN_TEXT": "テキストを揃える",
    "XML_ATTRIBUTE_WRAP": "属性の折り返し",
    "XML_TEXT_WRAP": "テキストの折り返し",
    "XML_KEEP_WHITESPACES": "空白を保持する",
    "XML_KEEP_WHITE_SPACES_INSIDE_CDATA": "CDATA の中の空白を保持する",
    "XML_SPACE_AROUND_EQUALITY_IN_ATTRIBUTE": "属性の = の前後に空白",
    "XML_SPACE_AFTER_TAG_NAME": "タグ名の後に空白",
    "XML_SPACE_INSIDE_EMPTY_TAG": "空要素タグの /> の前に空白",
    "XML_KEEP_WHITESPACES_AROUND_CDATA": "CDATA の前後の空白",
    "XML_LEGACY_SETTINGS_IMPORTED": "旧形式の設定を取り込み済み（IDE の内部用）",
    # Android XML
    "USE_CUSTOM_SETTINGS": "Android 用の XML の設定を使う",
    "LAYOUT_SETTINGS": "レイアウトファイルの設定",
    "MANIFEST_SETTINGS": "AndroidManifest.xml の設定",
    "VALUE_RESOURCE_FILE_SETTINGS": "values リソースの設定",
    "OTHER_SETTINGS": "その他の XML の設定",
    "INSERT_LINE_BREAK_BEFORE_FIRST_ATTRIBUTE": "最初の属性の前で改行する",
    "INSERT_LINE_BREAK_BEFORE_NAMESPACE_DECLARATION": "名前空間の宣言の前で改行する",
    "INSERT_LINE_BREAK_AFTER_LAST_ATTRIBUTE": "最後の属性の後で改行する",
    "INSERT_BLANK_LINE_BEFORE_TAG": "タグの前に空行を入れる",
    "INSERT_LINE_BREAKS_AROUND_STYLE": "style の前後で改行する",
    "WRAP_ATTRIBUTES": "属性の折り返し",
    # codeStyleConfig.xml
    "USE_PER_PROJECT_SETTINGS": "プロジェクトのコードスタイル（Project.xml）を使う",
    "PREFERRED_PROJECT_CODE_STYLE": "使う IDE のスキーム",
}

WRAP_VALUES = {"0": "折り返さない", "1": "長い場合は折り返す", "2": "常に折り返す",
               "4": "1 項目ずつ折り返す", "5": "長い場合は 1 項目ずつ折り返す"}
BRACE_VALUES = {"1": "同じ行の末尾", "2": "次の行", "3": "次の行（字下げする）",
                "4": "次の行（それぞれ字下げする）", "5": "折り返した場合は次の行"}
FORCE_BRACE_VALUES = {"0": "強制しない", "1": "複数行の場合は付ける", "3": "常に付ける"}
REARRANGE_VALUES = {"0": "再フォーマットのダイアログの指定に従う", "1": "常に並び替える", "2": "並び替えない"}
WRAP_ON_TYPING_VALUES = {"-1": "既定に従う", "0": "折り返さない", "1": "折り返す"}
LINE_SEPARATOR_VALUES = {"\n": "LF（\\n）", "\r\n": "CRLF（\\r\\n）", "\r": "CR（\\r）"}
STYLE_DEFAULTS_VALUES = {"KOTLIN_OFFICIAL": "Kotlin コーディング規約"}
STAR_IMPORT_NAMES = {"NAME_COUNT_TO_USE_STAR_IMPORT", "NAME_COUNT_TO_USE_STAR_IMPORT_FOR_MEMBERS",
                     "CLASS_COUNT_TO_USE_IMPORT_ON_DEMAND", "NAMES_COUNT_TO_USE_IMPORT_ON_DEMAND"}
WRAP_NAMES = {"WRAP_EXPRESSION_BODY_FUNCTIONS", "WRAP_ELVIS_EXPRESSIONS", "WRAP_ATTRIBUTES"}
IMPORT_LIST_NAMES = {"PACKAGES_IMPORT_LAYOUT", "IMPORT_LAYOUT_TABLE"}
STAR_PACKAGE_NAMES = {"PACKAGES_TO_USE_STAR_IMPORTS", "PACKAGES_TO_USE_IMPORT_ON_DEMAND"}

# 言語: (表示順, 表示名)
LANGUAGES = OrderedDict([
    ("kotlin", "Kotlin"), ("java", "Java"), ("xml", "XML"), ("groovy", "Groovy"),
    ("json", "JSON"), ("yaml", "YAML"), ("properties", "Properties"), ("toml", "TOML"),
    ("protobuf", "Protocol Buffers"), ("markdown", "Markdown"), ("html", "HTML"),
    ("css", "CSS"), ("javascript", "JavaScript"), ("typescript", "TypeScript"),
    ("shell script", "Shell Script"), ("sql", "SQL"), ("genericsql", "SQL"),
    ("objectivec", "C / C++"),
])

# code_scheme 直下の言語固有の要素: タグ -> (言語のキー, グループ名)
CUSTOM_TAGS = {
    "JetCodeStyleSettings": ("kotlin", "Kotlin の固有設定"),
    "JavaCodeStyleSettings": ("java", "Java の固有設定"),
    "XML": ("xml", "XML の固有設定"),
    "AndroidXmlCodeStyleSettings": ("xml", "Android の XML の設定"),
    "GroovyCodeStyleSettings": ("groovy", "Groovy の固有設定"),
    "JSON": ("json", "JSON の固有設定"),
    "JsonCodeStyleSettings": ("json", "JSON の固有設定"),
    "YAMLCodeStyleSettings": ("yaml", "YAML の固有設定"),
    "Properties": ("properties", "Properties の固有設定"),
    "PropertiesCodeStyleSettings": ("properties", "Properties の固有設定"),
    "TomlCodeStyleSettings": ("toml", "TOML の固有設定"),
    "MarkdownCodeStyleSettings": ("markdown", "Markdown の固有設定"),
    "HTMLCodeStyleSettings": ("html", "HTML の固有設定"),
    "CssCodeStyleSettings": ("css", "CSS の固有設定"),
    "JSCodeStyleSettings": ("javascript", "JavaScript の固有設定"),
    "TypeScriptCodeStyleSettings": ("typescript", "TypeScript の固有設定"),
    "SqlCodeStyleSettings": ("sql", "SQL の固有設定"),
    "Objective-C": ("objectivec", "C / C++ の固有設定"),
    "Objective-C-extensions": ("objectivec", "C / C++ の拡張設定"),
}

ARRANGEMENT_TOKENS = {
    "NAME": "名前", "XML_ATTRIBUTE": "XML 属性", "XML_NAMESPACE": "名前空間", "XML_TAG": "XML タグ",
}
ORDER_VALUES = {"BY_NAME": "名前順", "KEEP": "元の順"}


def lang_key(name):
    return (name or "").strip().lower()


def lang_label(key, original=None):
    return LANGUAGES.get(key) or original or key


# ---------------------------------------------------------------------------
# 値の表示
# ---------------------------------------------------------------------------

def decode_value(name, raw):
    """生の値を読める表示にする。読み替えた場合は末尾に（生の値）を付ける。"""
    if raw is None:
        return ""

    def coded(table):
        return "%s（%s）" % (table[raw], raw) if raw in table else raw

    if name == "LINE_SEPARATOR":
        return LINE_SEPARATOR_VALUES.get(raw, repr(raw))
    if name == "WRAP_ON_TYPING":
        return coded(WRAP_ON_TYPING_VALUES)
    if name.endswith("_WRAP") or name in WRAP_NAMES:
        return coded(WRAP_VALUES)
    if name.endswith("BRACE_STYLE"):
        return coded(BRACE_VALUES)
    if name.endswith("_BRACE_FORCE"):
        return coded(FORCE_BRACE_VALUES)
    if name == "FORCE_REARRANGE_MODE":
        return coded(REARRANGE_VALUES)
    if name == "CODE_STYLE_DEFAULTS":
        return coded(STYLE_DEFAULTS_VALUES)
    if name in STAR_IMPORT_NAMES and raw == INT_MAX:
        return "ワイルドカード import にしない（%s）" % raw
    if raw == "true":
        return "はい"
    if raw == "false":
        return "いいえ"
    if raw == "":
        return "（空）"
    return raw


def _flag(el, attr):
    return (el.get(attr) or "").lower() == "true"


def format_package(el):
    """<package name alias withSubpackages static/> を 1 行の表示にする。"""
    name = el.get("name", "")
    if _flag(el, "alias"):
        text = "別名つきの import（import ... as ...）すべて"
    elif name == "":
        text = "その他すべての import"
    else:
        text = name + ".*"
        if _flag(el, "withSubpackages"):
            text += "（サブパッケージを含む）"
    if _flag(el, "static"):
        text = "static " + text
    return text


def compact_xml(el):
    s = ET.tostring(el, encoding="unicode")
    return " ".join(s.split())


# ---------------------------------------------------------------------------
# 解析
# ---------------------------------------------------------------------------

def parse_option(el):
    name = el.get("name", "")
    item = OrderedDict([("name", name), ("label", LABELS.get(name, "")), ("raw", None),
                        ("display", ""), ("entries", None), ("sub", None)])
    if "value" in el.attrib:
        item["raw"] = el.get("value")
        item["display"] = decode_value(name, item["raw"])
        return item
    val = el.find("value")
    container = val if val is not None else el
    children = list(container)
    if not children:
        text = (container.text or "").strip()
        item["raw"] = text
        item["display"] = decode_value(name, text)
        return item
    entries, subs = [], []
    for c in children:
        if c.tag == "package":
            entries.append(format_package(c))
        elif c.tag == "emptyLine":
            entries.append("（空行）")
        elif c.tag == "option":
            subs.append(parse_option(c))
        else:
            entries.append(compact_xml(c))
    if entries:
        item["entries"] = entries
        item["display"] = " / ".join(entries)
    if subs:
        item["sub"] = subs
        if not entries:
            item["display"] = "%d 項目" % len(subs)
    return item


def parse_options(el):
    return [parse_option(c) for c in el if c.tag == "option"]


def render_match(el):
    """arrangement の <match> の中身を読める式にする。"""
    tag = el.tag
    kids = list(el)
    if tag in ("AND", "OR"):
        joiner = " かつ " if tag == "AND" else " または "
        parts = []
        for k in kids:
            s = render_match(k)
            if k.tag in ("AND", "OR") and k.tag != tag:
                s = "(" + s + ")"
            parts.append(s)
        return joiner.join(parts)
    label = ARRANGEMENT_TOKENS.get(tag, tag)
    text = (el.text or "").strip()
    if kids:
        return label + "[" + ", ".join(render_match(k) for k in kids) + "]"
    if text and text.lower() != "true":
        return "%s: %s" % (label, text)
    return label


def parse_arrangement(el):
    groups = []
    for g in el.iter("group"):
        t = (g.findtext("type") or "").strip()
        o = (g.findtext("order") or "").strip()
        groups.append("%s（%s）" % (t, ORDER_VALUES.get(o, o)) if o else t)
    sections = []
    rules_el = el.find("rules")
    if rules_el is not None:
        for sec in rules_el:
            rule_els = [sec] if sec.tag == "rule" else [r for r in sec if r.tag == "rule"]
            rules = []
            for r in rule_els:
                m = r.find("match")
                cond = " かつ ".join(render_match(k) for k in m) if m is not None else ""
                order = (r.findtext("order") or "").strip()
                alias = (r.findtext("alias") or "").strip()
                rules.append(OrderedDict([("match", cond), ("order", ORDER_VALUES.get(order, order)),
                                          ("alias", alias)]))
            attrs = OrderedDict((k, v) for k, v in sec.attrib.items())
            sections.append(OrderedDict([("attrs", attrs), ("rules", rules)]))
    tokens = []
    tok_el = el.find("tokens")
    if tok_el is not None:
        for t in tok_el:
            tokens.append(compact_xml(t))
    return OrderedDict([("groups", groups), ("sections", sections), ("tokens", tokens)])


def _group(title, source, items):
    return OrderedDict([("title", title), ("source", source), ("items", items)])


def parse_scheme(scheme):
    """<code_scheme> を言語ごとのセクションにまとめる。"""
    general = []
    langs = OrderedDict()   # key -> {"key","label","groups":[],"arrangement":None}

    def lang_entry(key, original=None):
        if key not in langs:
            langs[key] = OrderedDict([("key", key), ("label", lang_label(key, original)),
                                      ("groups", []), ("arrangement", None)])
        return langs[key]

    for child in scheme:
        tag = child.tag
        if tag == "option":
            general.append(parse_option(child))
        elif tag == "codeStyleSettings":
            original = child.get("language", "")
            entry = lang_entry(lang_key(original), original)
            opts = parse_options(child)
            if opts:
                entry["groups"].append(_group("共通の設定", "codeStyleSettings", opts))
            for sub in child:
                if sub.tag == "option":
                    continue
                if sub.tag == "indentOptions":
                    entry["groups"].append(_group("インデント", "codeStyleSettings/indentOptions",
                                                  parse_options(sub)))
                elif sub.tag == "arrangement":
                    entry["arrangement"] = parse_arrangement(sub)
                else:
                    entry["groups"].append(_group(sub.tag, "codeStyleSettings/" + sub.tag,
                                                  parse_options(sub)))
        elif tag in CUSTOM_TAGS:
            key, title = CUSTOM_TAGS[tag]
            lang_entry(key)["groups"].append(_group(title, tag, parse_options(child)))
        else:
            title = tag
            if child.attrib:
                title += " " + " ".join('%s="%s"' % kv for kv in child.attrib.items())
            entry = lang_entry("__other__", "その他")
            entry["groups"].append(_group(title, tag, parse_options(child)))

    order = list(LANGUAGES.keys())
    keys = sorted(langs.keys(), key=lambda k: (k == "__other__", order.index(k) if k in order else len(order), k))
    sections = [OrderedDict([("key", "general"), ("label", "全般"),
                             ("groups", [_group("全般", "code_scheme", general)] if general else []),
                             ("arrangement", None)])]
    sections += [langs[k] for k in keys]
    return sections


def find_item(groups, name, source_prefix=None):
    for g in groups:
        if source_prefix and not g["source"].startswith(source_prefix):
            continue
        for it in g["items"]:
            if it["name"] == name:
                return it
    return None


def resolve_paths(target):
    """入力のパスから (ルート, Project.xml, codeStyleConfig.xml) を求める。見つからないものは None。"""
    target = os.path.abspath(target)
    if os.path.isfile(target):
        d = os.path.dirname(target)
        cfg = os.path.join(d, "codeStyleConfig.xml")
        root = None
        if os.path.basename(d) == "codeStyles" and os.path.basename(os.path.dirname(d)) == ".idea":
            root = os.path.dirname(os.path.dirname(d))
        if os.path.basename(target) == "codeStyleConfig.xml":
            proj = os.path.join(d, "Project.xml")
            return root, (proj if os.path.isfile(proj) else None), target
        return root, target, (cfg if os.path.isfile(cfg) else None)
    if os.path.isdir(os.path.join(target, ".idea", "codeStyles")):
        root, d = target, os.path.join(target, ".idea", "codeStyles")
    elif os.path.basename(target) == "codeStyles":
        d = target
        parent = os.path.dirname(target)
        root = os.path.dirname(parent) if os.path.basename(parent) == ".idea" else None
    elif os.path.basename(target) == ".idea":
        root, d = os.path.dirname(target), os.path.join(target, "codeStyles")
    else:
        return target, None, None
    proj = os.path.join(d, "Project.xml")
    cfg = os.path.join(d, "codeStyleConfig.xml")
    return root, (proj if os.path.isfile(proj) else None), (cfg if os.path.isfile(cfg) else None)


def read_text(path):
    with open(path, "r", encoding="utf-8-sig", errors="replace") as f:
        return f.read()


def parse_xml(path, warnings):
    text = read_text(path)
    try:
        return ET.fromstring(text), text
    except ET.ParseError as e:
        warnings.append("%s を XML として読めませんでした: %s" % (os.path.basename(path), e))
        return None, text


def parse_config(path, warnings):
    out = OrderedDict([("path", path), ("options", []), ("use_per_project", None), ("preferred", None)])
    if not path:
        return out
    root, _ = parse_xml(path, warnings)
    if root is None:
        return out
    state = root.find("state")
    opts = parse_options(state if state is not None else root)
    out["options"] = opts
    for o in opts:
        if o["name"] == "USE_PER_PROJECT_SETTINGS":
            out["use_per_project"] = (o["raw"] or "").lower() == "true"
        elif o["name"] == "PREFERRED_PROJECT_CODE_STYLE":
            out["preferred"] = o["raw"]
    if out["use_per_project"] is None:
        # 既定値（false）は書き出されないので、項目がなければ false とみなす
        out["use_per_project"] = False
    return out


def parse_editorconfig(path):
    preamble, sections, cur = [], [], None
    for line in read_text(path).splitlines():
        s = line.strip()
        if not s or s[0] in "#;":
            continue
        if s.startswith("[") and s.endswith("]"):
            cur = OrderedDict([("name", s[1:-1]), ("props", [])])
            sections.append(cur)
        elif "=" in s:
            k, v = s.split("=", 1)
            (cur["props"] if cur is not None else preamble).append([k.strip(), v.strip()])
    return OrderedDict([("path", path), ("preamble", preamble), ("sections", sections)])


def build_summary(sections, config, has_project):
    general = sections[0]["groups"]
    cards = []
    if config["use_per_project"] is True:
        cards.append(["使われる設定", "Project.xml（プロジェクトの設定）", "ok"])
    elif config["use_per_project"] is False:
        pref = config["preferred"] or "Default"
        cards.append(["使われる設定", "IDE のスキーム「%s」" % pref, "warn"])
    elif has_project:
        cards.append(["使われる設定", "不明（codeStyleConfig.xml がありません）", "warn"])
    rm = find_item(general, "RIGHT_MARGIN")
    cards.append(["右マージン", rm["display"] if rm else "未設定（既定値）", "" if rm else "dim"])
    ls = find_item(general, "LINE_SEPARATOR")
    cards.append(["改行コード", ls["display"] if ls else "未設定（OS の既定）", "" if ls else "dim"])
    count = sum(count_items(g["items"]) for s in sections for g in s["groups"])
    cards.append(["設定されている項目", str(count), ""])

    langs = []
    for s in sections[1:]:
        if s["key"] == "__other__":
            continue
        g = s["groups"]

        def val(name, prefix=None):
            it = find_item(g, name, prefix)
            return it["display"] if it else ""
        rules = sum(len(sec["rules"]) for sec in s["arrangement"]["sections"]) if s["arrangement"] else 0
        langs.append(OrderedDict([
            ("key", s["key"]), ("label", s["label"]),
            ("indent", val("INDENT_SIZE", "codeStyleSettings/indentOptions")),
            ("continuation", val("CONTINUATION_INDENT_SIZE", "codeStyleSettings/indentOptions")),
            ("tab", val("TAB_SIZE", "codeStyleSettings/indentOptions")),
            ("use_tab", val("USE_TAB_CHARACTER", "codeStyleSettings/indentOptions")),
            ("right_margin", val("RIGHT_MARGIN", "codeStyleSettings")),
            ("rules", rules),
            ("count", sum(count_items(x["items"]) for x in g)),
        ]))

    imports = []
    for s in sections[1:]:
        for gr in s["groups"]:
            for it in gr["items"]:
                if it["name"] in STAR_IMPORT_NAMES or it["name"] in IMPORT_LIST_NAMES \
                        or it["name"] in STAR_PACKAGE_NAMES or it["name"] == "IMPORT_NESTED_CLASSES":
                    imports.append(OrderedDict([("lang", s["label"]), ("item", it)]))
    return OrderedDict([("cards", cards), ("languages", langs), ("imports", imports)])


def count_items(items):
    n = 0
    for it in items:
        n += count_items(it["sub"]) if it["sub"] and not it["entries"] else 1
    return n


def scan(target):
    warnings = []
    root, proj, cfg = resolve_paths(target)
    if not proj and not cfg:
        raise FileNotFoundError("コードスタイルの設定が見つかりません（.idea/codeStyles/Project.xml）: %s" % target)
    scheme_name, version, raw_xml, sections = None, None, "", parse_scheme(ET.Element("code_scheme"))
    if proj:
        el, raw_xml = parse_xml(proj, warnings)
        if el is not None:
            scheme = el if el.tag == "code_scheme" else el.find("code_scheme")
            if scheme is None:
                warnings.append("Project.xml に <code_scheme> がありません")
            else:
                scheme_name, version = scheme.get("name"), scheme.get("version")
                sections = parse_scheme(scheme)
    else:
        warnings.append("Project.xml がありません。IDE のスキームが使われます")
    config = parse_config(cfg, warnings)
    if proj and config["use_per_project"] is False:
        warnings.append("codeStyleConfig.xml で USE_PER_PROJECT_SETTINGS が false のため、"
                        "Project.xml ではなく IDE のスキーム「%s」が使われます" % (config["preferred"] or "Default"))
    if proj and cfg is None:
        warnings.append("codeStyleConfig.xml がありません。IDE によっては Project.xml が使われないことがあります")
    editorconfig = None
    if root and os.path.isfile(os.path.join(root, ".editorconfig")):
        editorconfig = parse_editorconfig(os.path.join(root, ".editorconfig"))
    base = root or os.path.dirname(proj or cfg)

    def rel(p):
        return os.path.relpath(p, base) if p else None

    if editorconfig:
        editorconfig["path"] = rel(editorconfig["path"])
    config["path"] = rel(config["path"])
    return OrderedDict([
        ("meta", OrderedDict([
            ("title", os.path.basename(os.path.normpath(base))),
            ("root", base),
            ("project_xml", rel(proj)),
            ("config_xml", config["path"]),
            ("scheme", scheme_name),
            ("version", version),
            ("generated", datetime.datetime.now().strftime("%Y-%m-%d %H:%M")),
            ("warnings", warnings),
        ])),
        ("config", config),
        ("summary", build_summary(sections, config, bool(proj))),
        ("sections", sections),
        ("editorconfig", editorconfig),
        ("raw_xml", raw_xml),
    ])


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


def write_json(data, out_path):
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
        f.write("\n")


CSV_HEADER = ["言語", "グループ", "設定名", "説明", "値", "生の値", "XML の場所"]


def iter_rows(data):
    for s in data["sections"]:
        for g in s["groups"]:
            for row in _item_rows(s["label"], g, g["items"], ""):
                yield row
        arr = s["arrangement"]
        if arr:
            for i, sec in enumerate(arr["sections"], 1):
                for r in sec["rules"]:
                    v = r["match"] + ("（%s）" % r["order"] if r["order"] else "")
                    yield [s["label"], "並び替えルール", "セクション %d" % i, "", v, "", "arrangement"]


def _item_rows(lang, group, items, prefix):
    for it in items:
        name = prefix + it["name"]
        if it["sub"] and not it["entries"]:
            for row in _item_rows(lang, group, it["sub"], name + "."):
                yield row
            continue
        raw = it["raw"] if it["raw"] is not None else " / ".join(it["entries"] or [])
        yield [lang, group["title"], name, it["label"], it["display"], raw, group["source"]]


def write_csv(data, out_path):
    with open(out_path, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(CSV_HEADER)
        for row in iter_rows(data):
            w.writerow([str(c).replace("\r", "\\r").replace("\n", "\\n") for c in row])


def print_text(data, out=None):
    """設定の全体をターミナル向けのテキストで表示する。"""
    out = out or sys.stdout
    m = data["meta"]
    p = lambda s="": print(s, file=out)  # noqa: E731
    p("コードスタイル: %s" % m["title"])
    if m["project_xml"]:
        p("  %s（スキーム: %s, version %s）" % (m["project_xml"], m["scheme"] or "-", m["version"] or "-"))
    for label, value, _ in data["summary"]["cards"]:
        p("  %s: %s" % (label, value))
    for w in m["warnings"]:
        p("  警告: " + w)

    def show(items, depth):
        for it in items:
            pad = "  " * depth
            head = "%s%s" % (pad, it["name"])
            if it["label"]:
                head += "  — " + it["label"]
            if it["entries"]:
                p(head + ":")
                for e in it["entries"]:
                    p("%s    - %s" % (pad, e))
            elif it["sub"]:
                p(head + ":")
            else:
                p("%s = %s" % (head, it["display"]))
            if it["sub"]:
                show(it["sub"], depth + 1)

    for s in data["sections"]:
        if not s["groups"] and not s["arrangement"]:
            continue
        p()
        p("■ " + s["label"])
        for g in s["groups"]:
            p("  [%s]" % g["title"])
            show(g["items"], 2)
        arr = s["arrangement"]
        if arr:
            p("  [並び替えルール]")
            if arr["groups"]:
                p("    グループ: " + ", ".join(arr["groups"]))
            for i, sec in enumerate(arr["sections"], 1):
                for r in sec["rules"]:
                    p("    %2d. %s%s" % (i, r["match"], "（%s）" % r["order"] if r["order"] else ""))
    ec = data["editorconfig"]
    if ec:
        p()
        p("■ EditorConfig（%s）" % ec["path"])
        for k, v in ec["preamble"]:
            p("  %s = %s" % (k, v))
        for sec in ec["sections"]:
            p("  [%s]" % sec["name"])
            for k, v in sec["props"]:
                p("    %s = %s" % (k, v))


def print_summary(data, out=None):
    out = out or sys.stderr
    print("", file=out)
    for label, value, _ in data["summary"]["cards"]:
        print("%s: %s" % (label, value), file=out)
    langs = [l["label"] for l in data["summary"]["languages"]]
    if langs:
        print("設定のある言語: " + ", ".join(langs), file=out)
    if data["editorconfig"]:
        print(".editorconfig があります（IDE では Project.xml より優先されます）", file=out)
    for w in data["meta"]["warnings"]:
        print("警告: " + w, file=out)


def main(argv=None):
    ap = argparse.ArgumentParser(
        description="Android Studio / IntelliJ のコードスタイル設定（.idea/codeStyles/Project.xml）を解析し、"
                    "設定内容を HTML / CSV / JSON / テキストで表示します。")
    ap.add_argument("target", nargs="?", default=".",
                    help="プロジェクトのルート、.idea、.idea/codeStyles、または Project.xml のパス（既定: .）")
    ap.add_argument("-o", "--output", default="codestyle.html", help="出力 HTML（既定: codestyle.html）")
    ap.add_argument("--csv", help="設定の一覧を CSV でも出力する場合のパス")
    ap.add_argument("--json", help="解析結果を JSON でも出力する場合のパス")
    ap.add_argument("--text", action="store_true", help="設定の全体をテキストで標準出力に表示する")
    ap.add_argument("--no-html", action="store_true", help="HTML を出力しない")
    ap.add_argument("--title", help="HTML に表示するタイトル（既定: ルートディレクトリ名）")
    ap.add_argument("-q", "--quiet", action="store_true", help="サマリーの表示を抑制する")
    args = ap.parse_args(argv)

    if not os.path.exists(args.target):
        ap.error("パスが見つかりません: %s" % args.target)
    try:
        data = scan(args.target)
    except FileNotFoundError as e:
        print("エラー: %s" % e, file=sys.stderr)
        return 1
    if args.title:
        data["meta"]["title"] = args.title
    outputs = []
    if not args.no_html:
        write_html(data, args.output)
        outputs.append(("HTML", args.output))
    if args.csv:
        write_csv(data, args.csv)
        outputs.append(("CSV", args.csv))
    if args.json:
        write_json(data, args.json)
        outputs.append(("JSON", args.json))
    if args.text:
        print_text(data)
    if not args.quiet:
        if not args.text:
            print_summary(data)
        if outputs:
            print("", file=sys.stderr)
        for label, path in outputs:
            print("%s を出力しました: %s" % (label, os.path.abspath(path)), file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
