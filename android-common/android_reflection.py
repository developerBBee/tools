#!/usr/bin/env python3
"""
android_reflection: ソースの文字列と ProGuard / R8 の設定から、リフレクションで使われる可能性がある
クラス・名前を集める共通モジュール（android-var-to-val・android-visibility が使う）。

- Python 3.8+ 標準ライブラリのみ。型は解決せず、単純名で結び付ける（迷うときは「可能性あり」に倒す）
- 手がかり（KINDS）
    string … 宣言の名前と同じ文字列リテラル（getDeclaredField("x")・ObjectAnimator の "x" など）
    class  … X::class・X.class で渡されているクラス
    model  … JSON などのモデル（fromJson・fromXml・TypeToken<…>・Retrofit の戻り値と @Body・@SerializedName）と、
             そのプロパティの型・継承元のクラス
    keep   … ProGuard / R8 の -keep ルールに名前（パッケージ）が書かれたクラス
"""
import fnmatch
import os
import re

import android_variants as av

KINDS = ("string", "class", "model", "keep")
# クラスに付いていると、メンバーをライブラリがリフレクションで使うことがあるアノテーション
CLASS_ANNOTATIONS = {
    "Serializable", "Parcelize", "Entity", "JsonClass", "Keep", "RealmClass", "Dao", "Database", "DatabaseView",
    "Fts4", "Root", "Xml", "Table", "JsonAdapter", "TypeConverters", "Element",
}
# 継承しているとフレームワークがリフレクションでインスタンスを作るクラス（名前の末尾で見分ける）
FRAMEWORK_SUFFIXES = ("Activity", "Fragment", "Service", "Receiver", "Provider", "Application", "Worker",
                      "ViewModel", "View", "Layout", "BackupAgent", "Initializer")

ID = r"[^\W\d]\w*"
DOTTED = ID + r"(?:\s*\.\s*" + ID + r")*"
IDENT_RE = re.compile(ID + r"\Z")
DOTTED_LITERAL_RE = re.compile(r"[\w$]+(?:[.$/][\w$]+)+\Z")
DOTTED_RE = re.compile(DOTTED)
PACKAGE_RE = re.compile(r"^[ \t]*package[ \t]+([\w.`]+)", re.M)
CLASS_RE = re.compile(r"(?<![:.\w])(class|interface|object|enum|record)\s+(%s)" % ID)
ANNOTATION_RE = re.compile(r"@(?:%s\s*:\s*)?(%s)" % (ID, DOTTED))
MODIFIER_RE = re.compile(r"(?:public|private|protected|internal|open|abstract|sealed|data|final|static|inner|enum|"
                         r"value|inline|annotation|companion|fun)\Z")
PROP_RE = re.compile(r"\b(?:val|var)\s+(?:`[^`\n]+`|%s)\s*(:|=)" % ID)
SERIALIZED_RE = re.compile(r"@(?:\w+:)?(?:[\w.]+\.)?(SerializedName|Expose|Json|JsonProperty|SerialName)\b")
# クラス名を得るだけのもの（Foo::class.java.simpleName など。ログのタグに多い）は数えない
KT_CLASS_REF_RE = re.compile(r"(%s)\s*::\s*class\b(?!(?:\s*\.\s*java\w*)?\s*\.\s*"
                             r"(?:simpleName|name|canonicalName|qualifiedName|getSimpleName|getName|getCanonicalName)\b)"
                             % DOTTED)
JAVA_CLASS_REF_RE = re.compile(r"(%s)\s*\.\s*class\b(?!\s*\.\s*get(?:Simple|Canonical)?Name\b)" % DOTTED)
MODEL_CALLS = ("fromJson", "fromXml", "getAdapter", "adapter", "readValue", "convertValue", "treeToValue",
               "parseObject", "decodeFromString", "getParameterized", "newParameterizedType", "toObject", "toObjects")
MODEL_CALL_RE = re.compile(r"\b(%s)\s*(?=[<(])" % "|".join(MODEL_CALLS))
MODEL_TYPE_RE = re.compile(r"\b(TypeToken|TypeReference)\s*(?=<)")
RETROFIT_RE = re.compile(r"@(GET|POST|PUT|DELETE|PATCH|HEAD|OPTIONS|HTTP)\b")
BODY_RE = re.compile(r"@(?:Body|Part|PartMap|FieldMap)\b")
ANIM_NAME_RE = re.compile(r"\b(?:propertyName|attributeName)\s*=\s*[\"']([\w.]+)[\"']")
KEEP_RE = re.compile(r"-keep\w*(?:\s*,\s*\w+)*((?:(?!\s-[a-z])[^{])*)")
KEEP_CLASS_RE = re.compile(r"(?<![\w.$*?])!?(?:class|interface|enum)\s+(.+?)(?=\s+(?:extends|implements)\b|\s*\Z)", re.S)


CODE_STOP_RE = re.compile(r"[\"'/{}]")
STR_STOP_RE = re.compile(r'["\\$\n]')
NOT_NEWLINE_RE = re.compile(r"[^\n]")


def split_literals(src):
    """(コメントと文字列の中身を空白にした本文, [(位置, 文字列リテラルの値)])。位置と改行は保つ。
    ${ … } の中はコードとして残す。式の入った文字列は、値が決まらないのでリテラルに含めない。"""
    out, n, i = list(src), len(src), 0
    literals = []
    modes = [["code", 0]]   # ["code", { の深さ] / ["str", 生文字列か, 始まり, 式を含むか]

    def blank(a, b):
        b = min(b, n)
        out[a:b] = NOT_NEWLINE_RE.sub(" ", src[a:b])

    while i < n:
        mode = modes[-1]
        m = (CODE_STOP_RE if mode[0] == "code" else STR_STOP_RE).search(src, i)
        j = m.start() if m else n
        if mode[0] == "str":
            blank(i, j)
        i = j
        if i >= n:
            break
        c = src[i]
        if mode[0] == "code":
            if src.startswith("//", i):
                j = src.find("\n", i)
                j = n if j < 0 else j
                blank(i, j)
                i = j
            elif src.startswith("/*", i):
                depth, j = 1, i + 2
                while j < n and depth:
                    if src.startswith("*/", j):
                        depth, j = depth - 1, j + 2
                    elif src.startswith("/*", j):
                        depth, j = depth + 1, j + 2
                    else:
                        j += 1
                blank(i, j)
                i = j
            elif c == '"':
                raw = src.startswith('"""', i)
                i += 3 if raw else 1
                modes.append(["str", raw, i, False])
            elif c == "'":
                j = i + 1
                while j < n and src[j] not in "'\n":
                    j += 2 if src[j] == "\\" else 1
                blank(i + 1, j)
                i = min(j + 1, n)
            else:
                if c == "{":
                    mode[1] += 1
                elif c == "}":
                    if mode[1] == 0 and len(modes) > 1:
                        out[i] = ")"
                        modes.pop()
                    else:
                        mode[1] -= 1
                i += 1
        else:
            raw, start = mode[1], mode[2]
            if src.startswith('"""', i) if raw else c in '"\n':
                if not mode[3]:
                    literals.append((start, src[start:i]))
                modes.pop()
                i += 3 if raw else 1
            elif not raw and c == "\\":
                blank(i, i + 2)
                i += 2
            elif c == "$" and src.startswith("{", i + 1):
                mode[3] = True
                out[i], out[i + 1] = " ", "("
                modes.append(["code", 0])
                i += 2
            else:
                if c != "\n":
                    out[i] = " "
                i += 1
    return "".join(out), literals


def close_of(text, i, limit=20000):
    """text[i] の ( か < に対応する閉じ括弧の位置（見つからなければ None）。"""
    o, c = text[i], ")" if text[i] == "(" else ">"
    depth = 0
    for k in range(i, min(len(text), i + limit)):
        ch = text[k]
        if ch == o:
            depth += 1
        elif ch == c and not (c == ">" and text[k - 1] == "-"):
            depth -= 1
            if not depth:
                return k
        elif c == ">" and ch in ";{}":
            return None
    return None


def type_names(text):
    """型の文字列に出てくる名前（A.B は B）。"""
    return {re.split(r"\s*\.\s*", m.group(0))[-1] for m in DOTTED_RE.finditer(text)}


def take_type(text, i):
    """i から始まる型の文字列（, ) = 改行などの手前まで）。"""
    depth = 0
    for k in range(i, len(text)):
        c = text[k]
        if c in "<([":
            depth += 1
        elif c in ">)]":
            if c == ">" and text[k - 1] == "-":
                continue
            depth -= 1
            if depth < 0:
                return text[i:k]
        elif depth == 0 and c in ",={};\n":
            return text[i:k]
    return text[i:]


class ClassInfo:
    __slots__ = ("fqs", "supers", "types", "annotations", "serialized")

    def __init__(self):
        self.fqs, self.supers, self.types, self.annotations = set(), set(), set(), set()
        self.serialized = False


class ReflectionIndex:
    """add_source・add_files で集めてから finish() を呼び、class_reasons・name_reasons で尋ねる。"""

    def __init__(self, ignore=()):
        self.ignore = set(KINDS) if "all" in ignore else set(ignore)
        self.classes = {}           # 単純名 → ClassInfo（同じ名前はまとめる）
        self.literals = {}          # 文字列 → 最初の場所
        self.class_literals = {}    # "a.b.Foo" の Foo → 最初の場所
        self.class_refs = {}        # ::class のクラス → 最初の場所
        self.seeds = {}             # モデルのクラス → 理由
        self.models = {}
        self.keep_rules = []        # (場所, [クラスの指定])
        self.kept = {}
        self.warnings = []

    # -- 集める ----------------------------------------------------------------
    def add_source(self, rel, raw, java=False, test=False):
        """Kotlin / Java のファイル。テストのファイルからは、文字列だけを集める（mock(X::class) などは無関係のため）。"""
        code, literals = split_literals(raw)

        def where(pos):
            return "%s:%d" % (rel, code.count("\n", 0, pos) + 1)
        spans = []   # アノテーションの引数（ライブラリが読む値で、宣言の名前ではない）
        if literals:
            for m in re.finditer(r"@[\w.:]+\s*\(", code):
                end = close_of(code, m.end() - 1)
                if end is not None:
                    spans.append((m.start(), end))
        for pos, value in literals:
            # 1 文字のもの（"x" など）は、偶然の一致がほとんどなので数えない
            simple, dotted = len(value) > 1 and IDENT_RE.match(value), DOTTED_LITERAL_RE.match(value)
            if not simple and not dotted or any(a < pos < b for a, b in spans):
                continue
            if simple:
                if value not in self.literals:
                    self.literals[value] = where(pos)
            else:
                name = re.split(r"[.$/]", value)[-1]
                if name not in self.class_literals:
                    self.class_literals[name] = where(pos)
        self._classes(code, java)
        if test:
            return
        ref_re = JAVA_CLASS_REF_RE if java else KT_CLASS_REF_RE
        for m in ref_re.finditer(code):
            for name in type_names(m.group(1)):
                if name not in self.class_refs:
                    self.class_refs[name] = where(m.start())

        def seed(names, label, pos):
            for name in names:
                if name not in self.seeds:
                    self.seeds[name] = "%s（%s）" % (label, where(pos))
        for m in MODEL_CALL_RE.finditer(code):
            i = m.end()
            names = set()
            if code[i] == "<":
                end = close_of(code, i, 1000)
                if end is None:
                    continue
                names |= type_names(code[i + 1:end])
                i = end + 1
            if code[i:i + 1] == "(":
                end = close_of(code, i)
                if end is not None:
                    for r in ref_re.finditer(code, i, end):
                        names |= type_names(r.group(1))
            seed(names, "%s に渡している" % m.group(1), m.start())
        for m in MODEL_TYPE_RE.finditer(code):
            end = close_of(code, m.end(), 1000)
            if end is not None:
                seed(type_names(code[m.end() + 1:end]), "%s<…> に渡している" % m.group(1), m.start())
        for m in RETROFIT_RE.finditer(code):
            seed(self._retrofit(code, m.start()), "Retrofit の API で使っている", m.start())

    @staticmethod
    def _retrofit(code, i):
        """@GET などの付いた関数の、戻り値と @Body などの引数の型。"""
        while True:   # アノテーションを飛ばす
            m = re.compile(r"\s*@[\w.:]+\s*").match(code, i)
            if not m:
                break
            i = m.end()
            if code[i:i + 1] == "(":
                end = close_of(code, i)
                if end is None:
                    return set()
                i = end + 1
        m = re.compile(r"[^(){};=]*\(").match(code, i)
        if not m:
            return set()
        end = close_of(code, m.end() - 1)
        if end is None:
            return set()
        names = type_names(code[i:m.end() - 1])   # Java の戻り値（Call<Item> name）
        r = re.compile(r"\s*:\s*").match(code, end + 1)
        if r:
            names |= type_names(take_type(code, r.end()))
        params = code[m.end():end]
        for b in BODY_RE.finditer(params):
            k = b.end()
            opened = re.compile(r"\s*\(").match(params, k)
            if opened:
                k = (close_of(params, opened.end() - 1) or k) + 1
            depth, e = 0, k
            while e < len(params) and not (params[e] == "," and depth == 0):
                depth += {"<": 1, "(": 1, ">": -1, ")": -1}.get(params[e], 0)
                e += 1
            names |= type_names(params[k:e])
        return names

    def _classes(self, code, java):
        """クラスの宣言・継承元・プロパティの型を集める。"""
        heads = []
        for m in CLASS_RE.finditer(code):
            heads.append((m.start(), m.end(), m.group(2)))
        if not heads:
            return
        pairs, stack, children = {}, [], {}
        for m in re.finditer(r"[{}]", code):
            if m.group(0) == "{":
                children.setdefault(stack[-1] if stack else None, []).append(m.start())
                stack.append(m.start())
            elif stack:
                pairs[stack.pop()] = m.start()
        pm = PACKAGE_RE.search(code)
        pkg = pm.group(1).replace("`", "") + "." if pm else ""
        opened = []   # [(名前, 終わり)] 外側のクラス
        for start, end, name in heads:
            info = self.classes.setdefault(name, ClassInfo())
            stop, brace = self._header_end(code, end, java)
            header = code[end:stop]
            while opened and opened[-1][1] < start:
                opened.pop()
            info.fqs.add(pkg + "$".join([o[0] for o in opened] + [name]))
            body = ""
            if brace:
                close = pairs.get(stop, len(code))
                opened.append((name, close))
                parts, k = [], stop + 1
                for c in children.get(stop, ()):
                    parts.append(code[k:c])
                    k = pairs.get(c, close) + 1
                parts.append(code[k:close])
                body = "\n".join(parts)
            info.annotations |= self._annotations_before(code, start)
            if SERIALIZED_RE.search(header) or SERIALIZED_RE.search(body):
                info.serialized = True
            self._supers(info, header, java)
            for text in (header, body):
                for m in PROP_RE.finditer(text):
                    t = take_type(text, m.end())
                    if m.group(1) == ":":
                        info.types |= type_names(t)
                    else:   # 型を省いた = Child() / = emptyList<Child>()
                        info.types |= set(re.findall(r"\b(%s)\s*\(" % ID, t))
                        for g in re.findall(r"<([^=;{}]*)>", t):
                            info.types |= type_names(g)
            if java:
                for stmt in body.split(";"):
                    stmt = re.sub(r"@[\w.]+(?:\s*\([^()]*\))?", " ", stmt).split("=")[0]
                    if "(" not in stmt:
                        info.types |= type_names(stmt)

    @staticmethod
    def _header_end(code, i, java):
        """(宣言のヘッダーの終わり, 本体の { か)。"""
        depth = 0
        for k in range(i, len(code)):
            c = code[k]
            if c in "([":
                depth += 1
            elif c in ")]":
                depth -= 1
                if depth < 0:
                    return k, False
            elif depth == 0 and c == "{":
                return k, True
            elif depth == 0 and c in ";}":
                return k, False
            elif depth == 0 and c == "\n" and not java:
                before = code[i:k].rstrip()[-1:]
                if before not in (":", ",") and not re.match(r"\s*(?:[:,{(]|where\b|@|(?:private|internal|protected)\s+"
                                                             r"constructor\b|constructor\b)", code[k:k + 300]):
                    return k, False
        return len(code), False

    @staticmethod
    def _annotations_before(code, start):
        """宣言のキーワードの前に続く修飾子とアノテーションのうち、アノテーションの名前。"""
        names, k = set(), start

        def back(j, ok):
            while j > 0 and ok(code[j - 1]):
                j -= 1
            return j
        while True:
            k = back(k, str.isspace)
            called = k > 0 and code[k - 1] == ")"
            if called:
                depth = 0
                while k > 0:
                    k -= 1
                    depth += {")": 1, "(": -1}.get(code[k], 0)
                    if not depth:
                        break
                k = back(k, str.isspace)
            j = back(k, lambda c: c.isalnum() or c in "_.")
            word, at = code[j:k], j
            if at > 0 and code[at - 1] == ":":   # @field:Foo
                at = back(at - 1, lambda c: c.isalnum() or c == "_")
            if word and at > 0 and code[at - 1] == "@":
                names.add(word.split(".")[-1])
                k = at - 1
            elif word and not called and MODIFIER_RE.match(word):
                k = j
            else:
                return names

    @staticmethod
    def _supers(info, header, java):
        if java:
            m = re.search(r"\b(?:extends|implements)\b(.*)", header, re.S)
            text = m.group(1).replace("implements", ",") if m else ""
        else:
            out, depth = [], 0
            for c in header:   # コンストラクタ・継承元の引数を除く
                if c in "([":
                    depth += 1
                elif c in ")]":
                    depth -= 1
                elif depth == 0:
                    out.append(c)
            text = re.sub(r"<[^<>]*:[^<>]*>", " ", "".join(out)).partition(":")[2].split(" where ")[0]
            text = re.sub(r"\bby\s+\S+", " ", text)
        info.supers |= type_names(text)

    def add_files(self, root, excludes=()):
        """ProGuard / R8 の設定と、アニメーションの XML（propertyName）を集める。"""
        for dirpath, dirnames, filenames in os.walk(root):
            rel_dir = os.path.relpath(dirpath, root)
            parts = [] if rel_dir == "." else rel_dir.split(os.sep)
            dirnames[:] = sorted(
                d for d in dirnames if d not in av.ALWAYS_SKIP_DIRS and d != "node_modules" and
                ("src" in parts or d not in av.OUTSIDE_SRC_SKIP_DIRS) and
                not any(fnmatch.fnmatch("/".join(parts + [d]), g) for g in excludes))
            in_res = len(parts) >= 2 and parts[-2] == "res" and parts[-1].split("-")[0] in ("animator", "xml")
            for f in sorted(filenames):
                low = f.lower()
                keep = low.endswith(".pro") or (("proguard" in low or "consumer-rules" in low) and
                                                low.endswith((".txt", ".cfg", ".conf", ".rules")))
                if not keep and not (in_res and low.endswith(".xml")):
                    continue
                rel = "/".join(parts + [f])
                if any(fnmatch.fnmatch(rel, g) for g in excludes):
                    continue
                try:
                    with open(os.path.join(dirpath, f), encoding="utf-8", errors="replace") as fp:
                        text = fp.read()
                except OSError as e:
                    self.warnings.append("読み込めませんでした: %s (%s)" % (rel, e))
                    continue
                if keep:
                    self.add_keep_rules(rel, text)
                else:
                    text = re.sub(r"<!--.*?-->", lambda m: re.sub(r"[^\n]", " ", m.group(0)), text, flags=re.S)
                    for m in ANIM_NAME_RE.finditer(text):
                        self.literals.setdefault(m.group(1), "%s:%d" % (rel, text.count("\n", 0, m.start()) + 1))

    def add_keep_rules(self, rel, text):
        text = re.sub(r"#[^\n]*", lambda m: " " * len(m.group(0)), text)
        for m in KEEP_RE.finditer(text):
            cm = KEEP_CLASS_RE.search(m.group(1))   # 次の指定（-dontwarn など）の手前まで
            if not cm or cm.group(0).startswith("!"):
                continue
            pats = [p.strip() for p in cm.group(1).split(",")]
            # 名前のない * や ** は、継承元・アノテーションでの指定なので、クラスを特定できない
            pats = [p for p in pats if p and not p.startswith("!") and re.search(r"\w", p)]
            if pats:
                self.keep_rules.append(("%s:%d" % (rel, text.count("\n", 0, m.start()) + 1), pats))

    # -- まとめる --------------------------------------------------------------
    def finish(self):
        queue = []
        for name, info in sorted(self.classes.items()):
            if name in self.seeds:
                self.models[name] = self.seeds[name]
            elif info.serialized:
                self.models[name] = "@SerializedName などが付いたプロパティがある"
            else:
                continue
            queue.append(name)
        while queue:
            name = queue.pop(0)
            info = self.classes[name]
            for other in sorted((info.types | info.supers) & set(self.classes)):
                if other not in self.models:
                    self.models[other] = "モデル %s から使われている" % name
                    queue.append(other)
        total = len(self.classes)
        for where, pats in self.keep_rules:
            rx = re.compile("|".join("(?:%s)" % keep_pattern(p) for p in pats))
            hit = [n for n, info in self.classes.items() if any(rx.fullmatch(fq) for fq in info.fqs)]
            for n in hit:
                self.kept.setdefault(n, where)
            if "keep" not in self.ignore and total >= 10 and len(hit) * 2 > total:
                self.warnings.append("-keep ルール（%s）が %d 個のクラスのうち %d 個に当たるため、多くの検出を「要確認」に"
                                     "しました（--ignore-reflection keep で無効にできます）" % (where, total, len(hit)))

    def is_framework(self, name):
        """Activity など、フレームワークがインスタンスを作るだけのクラス（継承をたどる）。"""
        seen, stack = set(), [name]
        while stack:
            n = stack.pop()
            if n in seen or n not in self.classes:
                continue
            seen.add(n)
            for s in self.classes[n].supers:
                if s.endswith(FRAMEWORK_SUFFIXES):
                    return True
                stack.append(s)
        return False

    # -- 尋ねる ----------------------------------------------------------------
    def class_reasons(self, name, function=False):
        """クラス name（またはそのメンバー）の理由。function は、メンバーが関数のとき（モデルは関数を使わない）。"""
        out = []
        if name in self.models and "model" not in self.ignore and not function:
            out.append("JSON などのモデル: %s" % self.models[name])
        elif name in self.class_refs and "class" not in self.ignore and not self.is_framework(name):
            out.append("%s のクラスオブジェクト（::class / .class）を渡している（%s）" % (name, self.class_refs[name]))
        if name in self.kept and "keep" not in self.ignore:
            out.append("%s が ProGuard / R8 の -keep ルールにある（%s）" % (name, self.kept[name]))
        return out

    def annotation_reasons(self, name):
        info = self.classes.get(name)
        anns = sorted(info.annotations & CLASS_ANNOTATIONS) if info else []
        if not anns:
            return []
        return ["クラスのアノテーション: %s（ライブラリがリフレクションで使うことがある）" % ", ".join("@" + a for a in anns)]

    def name_reasons(self, name, kind):
        """宣言の名前と同じ文字列リテラル。kind: prop / fun / class。"""
        if "string" in self.ignore:
            return []
        cap = name[:1].upper() + name[1:]
        cands = [name]
        if kind == "prop":
            cands += ["get" + cap, "set" + cap]
            if re.match(r"is[A-Z]", name):
                cands += ["set" + name[2:], name[2:3].lower() + name[3:]]
        elif kind == "fun" and re.match(r"[gs]et[^\Wa-z_]", name):
            cands += [name[3:4].lower() + name[4:], name[3:]]
        for c in cands:
            where = self.literals.get(c) or (self.class_literals.get(c) if kind == "class" else None)
            if where:
                return ['同じ名前の文字列 "%s" がある（リフレクションで名前を指定している可能性。%s）' % (c, where)]
        return []


def keep_pattern(p):
    """ProGuard のクラスの指定（* ** ?）を正規表現にする。"""
    out, i = [], 0
    while i < len(p):
        if p.startswith("**", i):
            out.append(".*")
            i += 2
            continue
        out.append({"*": r"[^.]*", "?": r"[^.]"}.get(p[i]) or re.escape(p[i]))
        i += 1
    return "".join(out)
