#!/usr/bin/env python3
"""
android-code-reader: 難解な関数を読むための「読解ガイド」を、ローカルで開ける単一 HTML（と JSON）で作る静的解析ツール。

- Python 3.8+ 標準ライブラリのみで動作（追加インストール不要・ネットワーク通信なし・AI は使わない）
- 対象は Kotlin / Java のファイル。ファイルの中のすべての関数（または --function / --line で選んだ関数）について:
  - 行の到達条件: その行が実行される条件（外側の if / when / switch、前にある return などを合わせたもの）
  - 変数: 引数・ローカル変数・クラスのプロパティの、宣言・代入・参照の位置
  - this / it の対象: スコープ関数などの中で、this / it が何を指すか
  - 処理の目次: 空行・コメント・分岐で分けたまとまり
  - フローチャート: 分岐・ループ・return・例外の流れ
  - 呼び出し先と、同じファイルの中の呼び出し元
- 対象のファイルは読むだけで、書き換えない

使い方:
    python3 code_reader.py <ファイル.kt / .java> [...] [-f 関数名] [--line 行番号] [-o 出力.html] [--json 出力.json]
    python3 code_reader.py <ファイル> --list        # 関数の一覧（複雑な順）を表示して終了する
"""
import argparse
import bisect
import datetime
import json
import os
import re
import sys
from collections import OrderedDict

import statements as st
from statements import cm

av = cm.av
TOOL_NAME = "android-code-reader"
TOOL_DIR = os.path.dirname(os.path.abspath(__file__))
TEMPLATE_PATH = os.path.join(TOOL_DIR, "template.html")
DATA_MARKER = "/*__READER_DATA__*/null"

IDENT_RE = st.IDENT_RE
KEYWORDS = set("""if else when switch for while do try catch finally return throw break continue val var fun class interface
object is in as by where null true false this super new instanceof static final private public protected internal
override open abstract sealed data inline suspend operator infix lateinit const companion init constructor get set
import package void int long short byte char boolean float double synchronized volatile transient native default case
enum extends implements throws assert vararg out reified crossinline noinline tailrec external annotation typealias
yield record""".split())
OUTLINE_MIN_LINES = 10      # 中の分岐を目次に出す、まとまりの行数
OUTLINE_DEPTH = 4


class InputError(Exception):
    pass


# ---------------------------------------------------------------------------
# 字句: 文字列テンプレートの中の式を残した本文
# ---------------------------------------------------------------------------
STRING_RE = re.compile(r'"""[_\n]*"""|"_*"')


def exposed_text(src, clean, kotlin):
    """clean の文字列の中身を空白にし、Kotlin のテンプレート（$name・${式}）の式だけを元に戻したもの。"""
    out = list(clean)
    for m in STRING_RE.finditer(clean):
        for k in range(m.start(), m.end()):
            if out[k] != "\n":
                out[k] = " "
        if not kotlin:
            continue
        q = 3 if m.group().startswith('"""') else 1
        i, e = m.start() + q, m.end() - q
        while i < e:
            if src[i] == "\\" and q == 1:
                i += 2
                continue
            if src[i] == "$":
                nm = IDENT_RE.match(src, i + 1, e)
                if nm:
                    out[nm.start():nm.end()] = list(nm.group())
                    i = nm.end()
                    continue
                if src.startswith("{", i + 1):
                    j = min(cm._template_end(src, i + 2, kotlin), e)
                    inner = src[i + 2:j - 1]
                    out[i + 2:j - 1] = list(exposed_text(inner, cm.lex(inner, kotlin), kotlin))
                    i = j
                    continue
            i += 1
    return "".join(out)


# ---------------------------------------------------------------------------
# ファイル
# ---------------------------------------------------------------------------
class SourceFile:
    def __init__(self, path):
        self.path = path
        self.kotlin = path.endswith((".kt", ".kts"))
        self.src = cm.read_text(path).replace("\r\n", "\n").replace("\r", "\n")
        self.p = st.FnParser(self.src, self.kotlin).parse()
        self.text = exposed_text(self.src, self.p.clean, self.kotlin)
        self.lines = self.src.split("\n")
        self.balanced = all(self.p.clean.count(a) == self.p.clean.count(b) for a, b in ("{}", "()"))
        self.fns = sorted(self.p.fns, key=lambda f: f["decl"])
        self.members = [self.class_members(c) for c in self.p.class_ranges]

    def class_members(self, cls):
        """クラスのプロパティ・フィールド: [(名前, 位置, 代入できるか, 型)]。"""
        p, c = self.p, self.p.clean
        out = []
        brace_kind, brace = p.find_body(cls["start"], cls["end"], False)
        # find_body は ( ) を飛ばすので、クラスの本体の { になる
        head_end = brace if brace_kind == "block" else cls["end"]
        if self.kotlin:
            for m in re.compile(r"\b(val|var)\s+(\w+)\s*:\s*([^,=)]+)").finditer(c, cls["start"], head_end):
                out.append((m.group(2), m.start(2), m.group(1) == "var", m.group(3).strip()))
        if brace_kind != "block":
            return out
        i, end = brace + 1, min(p.close(brace), cls["end"])
        kt_re = re.compile(r"(val|var)\s+(?:<[^>]*>\s*)?(\w+)\s*(?::\s*([^=\n{]+))?(?!\s*\.)")
        java_re = st.BodyParser.JAVA_VAR
        begin = True
        while i < end:
            ch = c[i]
            if ch in "([{":
                i = p.close(i) + 1
                begin = begin or ch == "{"
                continue
            if ch in ";}":
                begin = True
                i += 1
                continue
            m = IDENT_RE.match(c, i, end)
            if not m:
                i += 1
                continue
            if self.kotlin and m.group() in ("val", "var"):
                m2 = kt_re.match(c, i, end)
                if m2:
                    out.append((m2.group(2), m2.start(2), m2.group(1) == "var", (m2.group(3) or "").strip()))
                    i = m2.end()
                    continue
            elif not self.kotlin and begin:
                j = i
                mods = re.compile(r"(?:(?:private|public|protected|static|final|volatile|transient)\s+)*").match(c, i, end)
                m2 = java_re.match(c, mods.end(), end)
                if m2 and m2.group(1).split()[0] not in KEYWORDS - {"int", "long", "short", "byte", "char", "boolean",
                                                                    "float", "double"}:
                    final = "final" in mods.group()
                    out.append((m2.group(2), m2.start(2), not final, m2.group(1)))
                    j = m2.end()
                    while j < end and c[j] != ";":      # 初期値と、int a, b; の続き
                        m3 = re.compile(r",\s*([A-Za-z_$][\w$]*)\s*(?=[=;,])").match(c, j, end)
                        if m3:
                            out.append((m3.group(1), m3.start(1), not final, m2.group(1)))
                        j = p.close(j) + 1 if c[j] in "([{" else j + 1
                    i = j
                    continue
                if mods.end() > i:
                    i = mods.end()
                    begin = False
                    continue
                begin = False
            i = m.end()
        return out

    def top_level(self):
        """トップレベルのプロパティ（Kotlin）。"""
        if not self.kotlin:
            return []
        c, out, i = self.p.clean, [], 0
        while i < len(c):
            if c[i] in "([{":
                i = self.p.close(i) + 1
                continue
            m = IDENT_RE.match(c, i)
            if not m:
                i += 1
                continue
            if m.group() in ("val", "var"):
                m2 = re.compile(r"(val|var)\s+(\w+)\s*(?::\s*([^=\n{]+))?(?!\s*\.)").match(c, i)
                if m2:
                    out.append((m2.group(2), m2.start(2), m2.group(1) == "var", (m2.group(3) or "").strip()))
            i = m.end()
        return out


# ---------------------------------------------------------------------------
# 関数 1 つの解析
# ---------------------------------------------------------------------------
class FunctionGuide:
    def __init__(self, sf, fn):
        self.sf, self.p, self.fn = sf, sf.p, fn
        self.c = sf.p.clean
        bp = self.bp = st.BodyParser(self.p)
        a, e = fn["body"], fn["end"]
        self.head_params()
        bp.scope_end.append(e)
        if fn["kind"] == "block":
            self.stmts = bp.block(a + 1, max(a + 1, e - 1))
        else:
            self.stmts = bp.expr_body(a + 1, e)
        self.l1, self.l2 = self.start_line(), self.p.line(max(fn["decl"], e - 1))
        self.lambdas = []
        self.collect_lambdas(self.stmts)
        self.conds = {}       # 行 → (walk の条件, 位置)
        flow = st.Flow(self.p, self.on_line)
        flow.walk(self.stmts, [], [])
        self.flow = flow
        self.variables()

    def start_line(self):
        """表示を始める行（前にあるコメント・注釈・修飾子を含める）。"""
        line = self.p.line(self.fn["decl"])
        clean = self.c.split("\n") if not hasattr(self.sf, "_clean_lines") else self.sf._clean_lines
        self.sf._clean_lines = clean
        while line > 1:
            o, c = self.sf.lines[line - 2].strip(), clean[line - 2].strip()
            if o and (not c or c.startswith("@") or re.match(r"^(?:(?:%s)\s*)+$" % "|".join(sorted(cm.KT_MODIFIERS)), c)):
                line -= 1
            else:
                break
        return line

    def head_params(self):
        c, fn = self.c, self.fn
        i, depth = fn["decl"], 0
        if self.p.kotlin and c.startswith("fun", i):
            i += 3
        while i < fn["body"]:
            if c[i] == "<":
                depth += 1
            elif c[i] == ">" and depth:
                depth -= 1
            elif c[i] == "(" and not depth:
                break
            i += 1
        self.receiver = ""
        if i < fn["body"] and c[i] == "(":
            self.bp.params(i + 1, self.p.close(i), fn["decl"], fn["end"])
            if fn["name"].endswith(".set"):     # setter の引数は型を書かない
                m = re.compile(r"\s*(\w+)\s*\)").match(c, i + 1)
                if m:
                    self.bp.declare(m.group(1), m.start(1), fn["decl"], fn["end"], "param", False)
            if self.p.kotlin and c.startswith("fun", fn["decl"]):
                sig = re.sub(r"^fun\s*(?:<[^(]*?>\s+)?", "", c[fn["decl"]:i]).strip()
                if "." in sig:
                    self.receiver = sig.rsplit(".", 1)[0].strip("?").strip()

    # --- 行の条件 ---
    PREFIX_RE = re.compile(r"^[\s})\]]*(?:else\b|\?:)?\s*$")

    def on_line(self, a, b, conds, ctx, force):
        p = self.p
        l1, l2 = p.line(a), p.line(max(a, b - 1))
        if not force and not self.PREFIX_RE.match(self.c[p.line_starts[l1 - 1]:a]):
            l1 += 1
        for x in range(l1, l2 + 1):
            self.conds[x] = (conds, max(a, p.line_starts[x - 1]))

    # --- ラムダと this / it ---
    def collect_lambdas(self, stmts):
        for s in stmts:
            if s["t"] == "lambda":
                self.lambdas.append(s)
            for ps in st.Flow.parts(s):
                self.collect_lambdas(ps)

    def enclosing(self, pos):
        """pos を含むラムダ（内側から）。"""
        return sorted((n for n in self.lambdas if n["a"] < pos < n["b"]), key=lambda n: n["b"] - n["a"])

    def recv_text(self, n, what):
        if what == "R":
            return st.code(st.short_text(self.p, n["recv"][0], n["recv"][1], 60)) if n["recv"] else ""
        if what == "A":
            return st.code(st.short_text(self.p, n["args"][0], n["args"][1], 60)) if n["args"] else ""
        return st.code(what)

    def class_name(self):
        return ".".join(self.fn["stack"])

    def this_of(self, pos, label=None):
        """this の指すもの: (説明, 行, 確実か)。"""
        maybe = []
        for n in self.enclosing(pos):
            line = self.p.line(n["a"])
            if n["member"]:
                if n.get("obj"):
                    if label is None:
                        return "無名オブジェクト（またはローカルのクラス）", line, True
                continue
            if not self.p.kotlin:
                continue
            t = st.SCOPE_FUNCS.get(n["callee"], (None, None))[0]
            if label is not None:
                if n["label"] == label and t:
                    return self.recv_text(n, t) or "外側の this", line, True
                continue
            if t:
                x = self.recv_text(n, t)
                if x:
                    return "%s（%s の受け手）" % (x, st.code(n["callee"])), line, True
            elif n["mode"] == "later":
                maybe.append(n)
        if label is not None:
            if label == self.fn["name"] and self.receiver:
                return "拡張関数の受け手 %s" % st.code(self.receiver), 0, True
            return "クラス %s のインスタンス" % st.code(label), 0, True
        if self.receiver:
            base = "拡張関数の受け手 %s" % st.code(self.receiver)
        elif self.fn["stack"]:
            base = "クラス %s のインスタンス" % st.code(self.class_name())
        else:
            base = "（クラスの外）"
        if maybe:
            n = maybe[0]
            return "%s。ただし %s が受け手を持つラムダを取るなら、その受け手" % (base, st.code(n["callee"] or "ラムダ")), \
                self.p.line(n["a"]), False
        return base, 0, True

    def it_of(self, pos):
        for n in self.enclosing(pos):
            if n["member"] or n.get("explicit"):
                continue
            line = self.p.line(n["a"])
            name = n["callee"]
            this, it = st.SCOPE_FUNCS.get(name, (None, None))
            if name in st.SCOPE_FUNCS:
                if it:
                    x = self.recv_text(n, it)
                    return "%s（%s の it）" % (x or "受け手", st.code(name)), line, True
                continue
            if name in st.EACH_FUNCS:
                if name == "repeat":
                    return "何回目か（0 から。%s）" % st.code(name), line, True
                if name not in st.EACH_NOT_ELEMENT:
                    x = self.recv_text(n, "R")
                    return "%s の要素（%s）" % (x or "コレクション", st.code(name)), line, True
            if n["stored"]:
                return "ラムダの引数" + ("（%s に入れた処理）" % st.code(name) if name else ""), line, False
            return "%s から渡される引数" % st.code(name), line, False
        return None

    # --- 変数 ---
    def variables(self):
        p, sf = self.p, self.sf
        a0, e0 = p.line_starts[self.l1 - 1], self.fn["end"]
        decls = [{"name": d[0], "pos": d[1], "from": d[2], "to": d[3], "kind": d[4], "mut": d[5], "type": d[6]}
                 for d in self.bp.decls]
        stack = self.fn["stack"]
        # 内側のクラスを優先。companion object のメンバーは外側のクラスからも名前だけで使える
        for depth in range(len(stack), 0, -1):
            for cls, members in zip(sf.p.class_ranges, sf.members):
                if cls["path"] in (stack[:depth], stack[:depth] + ["Companion"]) and cls["start"] <= self.fn["decl"] and \
                        cls["end"] >= self.fn["end"] or cls["path"] == stack[:depth] + ["Companion"]:
                    for name, pos, mut, typ in members:
                        decls.append({"name": name, "pos": pos, "from": -1, "to": p.n, "kind": "field", "mut": mut,
                                      "type": typ, "owner": ".".join(cls["path"]), "depth": depth})
        for name, pos, mut, typ in sf.top_level():
            decls.append({"name": name, "pos": pos, "from": -1, "to": p.n, "kind": "top", "mut": mut, "type": typ,
                          "depth": 0})
        by_name = {}
        for d in decls:
            d["occ"] = []
            by_name.setdefault(d["name"], []).append(d)
        self.names_at = {}      # 位置 → 変数
        self.ctx_occ = []       # this / it: (位置, 長さ, 語, 説明, 行, 確実か)
        text = sf.text
        opens = self.bracket_at(a0, e0)
        implicit = {n["id"] for n in self.lambdas if not n.get("explicit")}
        for m in IDENT_RE.finditer(text, a0, e0):
            w, s, e = m.group(), m.start(), m.end()
            if w in ("this", "it"):
                self.context_word(w, s, e, by_name, implicit)
                if w == "this":
                    continue
            if w not in by_name:
                continue
            k = s - 1
            while k >= 0 and text[k] in " \t\r\n":
                k -= 1
            via_this = False
            if k >= 0 and text[k] == "." and text[k - 1:k] != ".":
                q = k - 1
                while q >= 0 and text[q] in " \t\r\n?":
                    q -= 1
                if text[max(0, q - 3):q + 1] != "this" or (q >= 4 and (text[q - 4].isalnum() or text[q - 4] in "_.")):
                    continue
                via_this = True
                if self.this_of(q - 1)[0].startswith("`"):
                    continue            # apply などの中の this.name は受け手のもの
            if k >= 0 and (text[k] == "@" or text[k - 1:k + 1] == "::"):
                continue
            nx = e
            while nx < len(text) and text[nx] in " \t":
                nx += 1
            nxt = text[nx:nx + 2]
            if nxt[:1] == "@" and nx == e:
                continue
            d = self.resolve(by_name[w], s, via_this)
            if d is None:
                continue
            if nxt[:1] == "(" and d["kind"] in ("field", "top") and s != d["pos"]:
                if any(f["name"] == w for f in sf.fns):
                    continue                 # 同じ名前の関数の呼び出し
            if s == d["pos"]:
                kind = "d"
            else:
                if p.kotlin and nxt[:1] == "=" and nxt != "==" and opens.get(s) == "(":
                    continue                 # 名前付き引数
                if p.kotlin and re.compile(r"\s*:(?!:)").match(text, e) and opens.get(s) == "(":
                    continue                 # 別の宣言
                kind = "r"
                tail = text[nx:nx + 3]
                if re.match(r"=(?![=>])|[+\-*/%&|^]=(?!=)|\+\+|--|<<=|>>=", tail):
                    kind = "w"
                elif k >= 1 and text[k - 1:k + 1] in ("++", "--") and not via_this:
                    kind = "w"
                elif via_this and re.search(r"(?:\+\+|--)\s*this\s*\.\s*$", text[max(0, s - 20):s]):
                    kind = "w"
                if kind == "w" and re.match(r"=(?!=)", tail) is None:
                    kind = "u"               # += や ++: 読んで書く
            d["occ"].append((s, len(w), kind))
            self.names_at[s] = d
        self.vars = [d for d in decls if d["occ"] and (d["kind"] not in ("field", "top") or
                                                       any(k != "d" for _, _, k in d["occ"]))]
        self.vars.sort(key=lambda d: d["occ"][0][0])
        for i, d in enumerate(self.vars):
            d["id"] = i

    def bracket_at(self, a, b):
        """識別子の位置 → いちばん内側の開きかっこ。"""
        out, stack, c = {}, [], self.c
        for m in re.compile(r"[()\[\]{}]|[A-Za-z_$\u0080-\uffff][\w$]*").finditer(c, a, b):
            t = m.group()
            if t in "([{":
                stack.append(t)
            elif t in ")]}":
                if stack:
                    stack.pop()
            else:
                out[m.start()] = stack[-1] if stack else ""
        return out

    @staticmethod
    def resolve(cands, pos, via_this):
        best = None
        for d in cands:
            if d["kind"] in ("field", "top"):
                key = (0, d["depth"], 0)
            else:
                if via_this or not (pos == d["pos"] or d["from"] <= pos < d["to"]):
                    continue
                key = (1, d["from"], d["pos"])
            if pos == d["pos"]:
                key = (2, 0, 0)
            if best is None or key > best[0]:
                best = (key, d)
        return best[1] if best else None

    def context_word(self, w, s, e, by_name, implicit):
        text = self.sf.text
        if s > 0 and text[s - 1] == ".":
            return
        if w == "it":
            if not self.p.kotlin or (by_name.get("it") and self.resolve(by_name["it"], s, False)):
                return
            r = self.it_of(s)
            if r:
                self.ctx_occ.append((s, 2, "it") + r)
            return
        m = re.compile(r"@(\w+)").match(text, e)
        if re.match(r"\s*\(", text[e:e + 5]) and not self.p.kotlin:
            return                      # this(...) コンストラクタの呼び出し
        r = self.this_of(s, m.group(1) if m else None)
        self.ctx_occ.append((s, (m.end() if m else e) - s, "this") + r)

    # --- 古くなった条件 ---
    def stale_vars(self, item, pos):
        """条件を評価してから pos までの間に、条件の中の変数へ代入しているもの。"""
        out = []
        around = self.loops_at.get(pos)
        if around is None:
            around = self.loops_at[pos] = [x for x in self.loops if x[0] <= pos < x[1]]
        for a, b in item["r"]:
            loops = [(la, lb) for la, lb in around if not la <= a < lb]     # 条件の後ろで始まるループの中
            for s, d in self.in_range(a, b):
                if d["name"] in out or not d["mut"]:
                    continue
                for ws, _, k in d["occ"]:
                    if k not in ("w", "u") or a <= ws < b:
                        continue
                    if item["at"] <= ws < pos and not self.skipped(ws, pos) or any(la <= ws < lb for la, lb in loops):
                        out.append(d["name"])
                        break
        return out

    def skipped(self, ws, pos):
        """ws の代入が、pos に来る経路の上にないか（別の枝の中・必ず抜ける枝の中）。"""
        groups = self.write_groups.get(ws)
        if groups is None:
            groups = self.write_groups[ws] = [(x, rs) for rs in self.branches for x in rs if x[0] <= ws < x[1]]
        return any(not x[0] <= pos < x[1] and (not x[2] or any(y[0] <= pos < y[1] for y in rs)) for x, rs in groups)

    def in_range(self, a, b):
        keys = self.sorted_names
        i = bisect.bisect_left(keys, a)
        while i < len(keys) and keys[i] < b:
            yield keys[i], self.names_at[keys[i]]
            i += 1

    # --- 出力 ---
    def line_conditions(self):
        """(条件の表, 行 → [[条件の番号, 古い変数], ...])。"""
        self.sorted_names = sorted(self.names_at)
        self.loops, self.loops_at, self.write_groups = [], {}, {}
        self.branches = []      # 分岐ごとの、枝の [(開始, 終わり, 後ろの文に進むか)]

        def add_branches(bodies):
            self.branches.append([(x[0]["a"], x[-1]["b"], self.flow.falls_of(x)) for x in bodies if x])

        def loops(stmts):
            for s in stmts:
                if s["t"] == "if":
                    add_branches([s["then"], s["els"] or []])
                elif s["t"] == "switch" and not any(br["fall"] for br in s["branches"]):
                    self.branches.append([(br["a"], br["b"], bool(self.flow.own(s)) or self.flow.falls_of(br["body"]))
                                          for br in s["branches"]])
                if s["t"] == "loop" or s["t"] == "lambda" and s["mode"] != "once":
                    self.loops.append((s["a"], s["b"]))
                for ps in st.Flow.parts(s):
                    loops(ps)
        loops(self.stmts)
        table, index, out, cache = [], {}, OrderedDict(), {}
        kinds = self.p.kinds
        for line in range(self.p.line(self.fn["body"]), self.l2 + 1):
            if line not in self.conds or line - 1 >= len(kinds) or kinds[line - 1] != 1:
                continue
            conds, pos = self.conds[line]
            key = (tuple(id(x) for x in conds), pos)
            if key not in cache:
                row = []
                for it in st.items_of(self.p, conds):
                    k = (it["s"], it["l"], json.dumps(it.get("via")))
                    if k not in index:
                        index[k] = len(table)
                        table.append(clean_item(it))
                    stale = self.stale_vars(it, pos)
                    row.append([index[k]] + ([stale] if stale else []))
                cache[key] = row
            if cache[key]:
                out[line] = cache[key]
        # コメント・空行は、次のコードの行と同じにする
        nxt = None
        for line in range(self.l2, self.p.line(self.fn["body"]), -1):
            if line - 1 < len(kinds) and kinds[line - 1] == 1:
                nxt = out.get(line)
            elif nxt and kinds[line - 1] == 2:
                out[line] = nxt
        return table, out

    def pos(self, i):
        line = self.p.line(i)
        return line, i - self.p.line_starts[line - 1]

    def text(self, a, b, limit=100):
        return st.short_text(self.p, a, b, limit)

    def flow_tree(self, stmts):
        """フローチャート用の木。"""
        out = []
        for n in stmts:
            t = n["t"]
            l1, l2 = self.p.line(n.get("kwAt", n["a"])), self.p.line(max(n["a"], n["b"] - 1))
            base = OrderedDict([("t", t), ("l", l1), ("e", l2), ("falls", self.flow.falls(n))])
            if t in ("simple", "jump"):
                out += self.flow_tree(n["kids"])
                if t == "jump":
                    base["kw"] = n.get("implicit") if n.get("implicit") not in (None, "=") else n["kw"]
                    base["exit"] = n["kw"]
                base["x"] = self.text(n["a"], n["b"], 90)
                if t == "simple" and re.match(r"(?:require|check|error|TODO)\w*\s*\(", base["x"]) and \
                        n["kids"] and (n["kids"][-1].get("implicit")):
                    continue
                if n.get("implicit") and t == "jump" and n["implicit"] != "=":
                    base["x"] = "例外を投げる（%s）" % n["implicit"]
            elif t == "if":
                then, els = self.flow_tree(n["then"]), self.flow_tree(n["els"] or [])
                out += self.flow_tree(n.get("pre") or [])
                if (n.get("elvis") or n.get("synth")) and not then:
                    continue
                c = n["cond"]
                x = self.text(c[1], c[2], 90)
                yes, no = "はい", "いいえ"
                if c[0] == "n":
                    x += " が null？"
                elif not c[3]:
                    yes, no = "false", "true"
                else:
                    yes, no = "true", "false"
                base.update([("x", x), ("yes", yes), ("no", no), ("then", then), ("els", els)])
            elif t == "switch":
                out += self.flow_tree(n["pre"])
                brs = [OrderedDict([("x", self.label(br)), ("l", self.p.line(br["a"])), ("fall", bool(br["fall"])),
                    ("body", self.flow_tree(self.case_body(n, br)))]) for br in n["branches"]]
                x = self.text(n["subject"][0], n["subject"][1], 60) if n["subject"] else ""
                base.update([("x", (n["kw"] + " " + x).strip()), ("branches", brs),
                             ("hasElse", any(br["else"] for br in n["branches"]))])
            elif t == "loop":
                out += self.flow_tree(n["pre"])
                h = n["head"] or n["cond"] and n["cond"][1:3]
                kw = "do-while" if n["kw"] == "do" else n["kw"]
                base.update([("kw", n["kw"]), ("x", "%s (%s)" % (kw, self.text(h[0], h[1], 90) if h else "")),
                             ("body", self.flow_tree(n["body"]))])
            elif t == "try":
                base.update([("x", "try"), ("body", self.flow_tree(n["body"])),
                             ("catches", [OrderedDict([("x", "catch " + k["x"]), ("l", self.p.line(k["a"])),
                                                       ("body", self.flow_tree(k["body"]))]) for k in n["catches"]]),
                             ("final", self.flow_tree(n["final"]) if n["final"] is not None else None)])
            elif t == "block":
                out_body = self.flow_tree(n["body"])
                if not n["x"]:
                    out += out_body
                    continue
                base.update([("x", n["x"]), ("body", out_body)])
            else:
                body = self.flow_tree(n["body"])
                if not body or not self.worth(body):
                    continue
                name = n["callee"] or "ラムダ"
                x = {"once": "%s { }", "each": "%s { }（要素ごと）", "later": "%s に渡した処理（呼ばれたとき）"}[n["mode"]] % name
                if n["member"]:
                    x = "%s（呼ばれたとき）" % name
                if n["safe"]:
                    x += "　※ %s が null でないとき" % self.text(n["recv"][0], n["recv"][1], 40)
                base.update([("x", x), ("mode", n["mode"]), ("body", body)])
            out.append(base)
        return out

    @staticmethod
    def case_body(n, br):
        """最後の break（switch の外に出るだけ）を除いた、case の本体。"""
        body = br["body"]
        return body[:-1] if body and body[-1]["t"] == "jump" and body[-1]["target"] == n["id"] else body

    def label(self, br):
        other = "else" if self.p.kotlin else "default"
        return ", ".join([self.text(a, b, 60) for a, b in br["labels"]] + [other] * br["else"])

    @staticmethod
    def worth(body):
        """枠で囲んで見せる価値があるか（1 文だけの map { it.name } などは、元の文に任せる）。"""
        return len(body) > 1 or body[0]["t"] != "simple" and not (body[0]["t"] == "jump" and body[0]["exit"] == "return"
                                                                  and body[0]["l"] == body[0]["e"])

    def comment_between(self, a, b):
        """a〜b（文と文の間）の: (区切りがあるか, 見出しにするコメント)。"""
        gap = self.sf.src[a:b]
        clean = self.c[a:b]
        first = gap.find("\n")
        rows = gap[first + 1:].split("\n")[:-1] if first >= 0 else []
        cl = clean[first + 1:].split("\n")[:-1] if first >= 0 else []
        cut = any(not r.strip() for r in rows)
        title = []
        for r, c in zip(reversed(rows), reversed(cl)):
            if not r.strip() or c.strip():
                break
            title.insert(0, r)
        words = [re.sub(r"^\s*(?://+|/?\*+)\s?|\s*\*/\s*$", "", r).strip() for r in title]
        words = [w for w in words if w and not re.match(r"^[-=*_/#]+$", w)]
        return cut or bool(words), words[0][:80] if words else ""

    def outline(self, stmts, start, depth=0):
        groups, prev_end = [], start
        for n in stmts:
            cut, title = self.comment_between(prev_end, n["a"])
            core = self.core(n)
            big = core is not None and self.span(n) >= 5
            if not groups or cut or big or groups[-1]["big"]:
                groups.append({"title": title, "stmts": [], "big": big})
            groups[-1]["stmts"].append(n)
            prev_end = n["b"]
        out = []
        for g in groups:
            s = g["stmts"]
            l1, l2 = self.p.line(s[0]["a"]), self.p.line(max(s[0]["a"], s[-1]["b"] - 1))
            item = OrderedDict([("x", g["title"]), ("code", self.headline(s[0]) + (" …" if len(s) > 1 else "")),
                                ("l", l1), ("e", l2), ("kids", [])])
            if depth < OUTLINE_DEPTH and l2 - l1 + 1 >= OUTLINE_MIN_LINES:
                for n in s:
                    item["kids"] += self.outline_kids(n, depth + 1)
            out.append(item)
        return out

    def span(self, n):
        return self.p.line(max(n["a"], n["b"] - 1)) - self.p.line(n["a"]) + 1

    def core(self, n):
        """文の中心になっている分岐・ループ・ラムダ（return when … や、foo { … } の中身など）。"""
        if n["t"] in ("if", "switch", "loop", "try", "block"):
            return n
        if n["t"] == "simple" or n["t"] == "jump":
            big = [k for k in n["kids"] if self.span(k) >= 5]
            while big and big[0].get("elvis") and big[0]["then"]:
                big = big[0]["then"]
            return max(big, key=self.span) if big else None
        return n if n["t"] == "lambda" else None

    def headline(self, n):
        t = n["t"]
        if t == "if" and n["cond"][0] == "c":
            return "if (%s)" % self.text(n["cond"][1], n["cond"][2], 70)
        if t == "switch":
            return "%s (%s)" % (n["kw"], self.text(n["subject"][0], n["subject"][1], 60) if n["subject"] else "")
        if t == "loop":
            h = n["head"] or n["cond"] and n["cond"][1:3]
            return "%s (%s)" % (n["kw"], self.text(h[0], h[1], 70) if h else "")
        if t == "try":
            return "try / " + " / ".join(["catch"] * bool(n["catches"]) + ["finally"] * (n["final"] is not None))
        return self.text(n["a"], n["b"], 70)

    def outline_kids(self, n, depth):
        core = self.core(n)
        if core is None:
            return []
        parts = []
        t = core["t"]
        if t == "if":
            cur, first = core, True
            while True:
                parts.append((("if (%s)" if first else "else if (%s)") % self.text(cur["cond"][1], cur["cond"][2], 60),
                              cur["then"], cur["a"]))
                first = False
                els = cur["els"]
                if els and len(els) == 1 and els[0]["t"] == "if" and els[0]["cond"][0] == "c":
                    cur = els[0]
                    continue
                if els:
                    parts.append(("else", els, cur["elseAt"]))
                break
        elif t == "switch":
            parts = [(self.label(br) + " →", br["body"], br["a"]) for br in core["branches"]]
        elif t == "try":
            parts = [("try", core["body"], core["a"])] + [("catch " + k["x"], k["body"], k["a"]) for k in core["catches"]]
            if core["final"]:
                parts.append(("finally", core["final"], core["final"][0]["a"]))
        else:
            return self.outline(core["body"], core["body"][0]["a"], depth) if len(core["body"]) > 1 else \
                [k for s in core["body"] for k in self.outline_kids(s, depth)] if core["body"] else []
        out = []
        for title, body, a in parts:
            if not body:
                continue
            l1, l2 = self.p.line(a), self.p.line(max(a, body[-1]["b"] - 1))
            item = OrderedDict([("x", ""), ("code", title), ("l", l1), ("e", l2), ("kids", [])])
            if depth < OUTLINE_DEPTH and l2 - l1 + 1 >= OUTLINE_MIN_LINES:
                item["kids"] = self.outline(body, body[0]["a"], depth + 1)
            out.append(item)
        return out

    CALL_RE = re.compile(r"([A-Za-z_$\u0080-\uffff][\w$]*)\s*(?:<[\w$.,<>?*\s]*>\s*)?(?=(\(|\{))")

    def calls(self):
        """呼び出し先: 名前と受け手ごとにまとめる。"""
        text, a, b = self.sf.text, self.fn["body"], self.fn["end"]
        found = OrderedDict()
        same = {}
        for f in self.sf.fns:
            same.setdefault(f["name"], []).append(f)
        i = a
        while True:
            m = self.CALL_RE.search(text, i, b)
            if not m:
                break
            i = m.end(1)
            w, s = m.group(1), m.start(1)
            if w in KEYWORDS or w in st.SCOPE_FUNCS:
                continue
            k = s - 1
            while k >= 0 and text[k] in " \t\r\n":
                k -= 1
            prev = text[max(0, k - 11):k + 1]
            if re.search(r"\b(?:fun|class|interface|object|import)$", prev) or text[k] == "@":
                continue
            if m.group(2) == "{":
                if not self.p.kotlin or "\n" in text[m.end(1):m.end()] or re.search(r"[:)]$|\belse$|->$", prev) \
                        and not any(n["a"] == m.end() for n in self.lambdas):
                    continue
                if not any(n["a"] == m.end() and not n["member"] for n in self.lambdas):
                    continue
            recv = ""
            if text[k] == "." and text[k - 1:k] != ".":
                dot = k - 1 if text[k - 1:k] == "?" else k
                ra = self.bp.chain_start(dot)
                recv = self.text(ra, dot, 50)
            elif not self.p.kotlin and (text[k].isalnum() or text[k] in "_>]") and \
                    self.bp.word_back(k) not in ("return", "new", "throw", "else", "case", "assert", "yield"):
                continue            # Java のメソッドの宣言
            is_new = self.bp.word_back(k) == "new" if text[k].isalnum() else False
            local = []
            if recv in ("", "this") and not is_new:
                local = [self.p.line(f["decl"]) for f in same.get(w, [])]
            key = (recv, w, is_new or (w[:1].isupper() and not recv))
            c = found.setdefault(key, OrderedDict([("name", w), ("recv", recv), ("ctor", key[2]), ("lines", []),
                                                   ("defs", local)]))
            line = self.p.line(s)
            if line not in c["lines"]:
                c["lines"].append(line)
        return list(found.values())

    def spans(self):
        """色分け用の範囲: コメントと文字列。行 → [[列, 長さ, c / s], ...]。"""
        p, out = self.p, {}
        a, b = p.line_starts[self.l1 - 1], self.p.line_starts[self.l2] if self.l2 < len(p.line_starts) else p.n
        src, clean = p.src, p.clean
        i = a

        def add(s, e, k):
            for x in range(p.line(s), p.line(max(s, e - 1)) + 1):
                ls = p.line_starts[x - 1]
                le = ls + len(self.sf.lines[x - 1])
                u, v = max(s, ls), min(e, le)
                if v > u:
                    out.setdefault(x, []).append([u - ls, v - u, k])
        while i < b:
            if clean[i] in "\"'":
                q = clean[i]
                m = STRING_RE.match(clean, i) if q == '"' else re.compile(r"'_*'?").match(clean, i)
                e = m.end() if m else i + 1
                add(i, e, "s")
                i = e
            elif clean[i] == " " and src[i] != " " and not src[i].isspace():
                e = i
                while e < b and (clean[e] == " " or src[e] == "\n") and (src[e] != "\n" or clean[e + 1:e + 2] == " " and
                                                                          src[e + 1:e + 2] != " "):
                    e += 1
                add(i, max(e, i + 1), "c")
                i = max(e, i + 1)
            else:
                i += 1
        return out

    def export(self):
        fn, p = self.fn, self.p
        table, lines = self.line_conditions()
        vs = []
        for d in self.vars:
            occ = [list(self.pos(s)) + [ln, k] for s, ln, k in d["occ"]]
            vs.append(OrderedDict([("name", d["name"]), ("kind", d["kind"]), ("mutable", d["mut"]), ("type", d["type"]),
                                   ("owner", d.get("owner", "")), ("declLine", p.line(d["pos"])), ("occ", occ)]))
        ctx = [OrderedDict([("l", self.pos(s)[0]), ("c", self.pos(s)[1]), ("n", ln), ("w", w), ("s", x), ("from", fl),
                            ("sure", sure)]) for s, ln, w, x, fl, sure in self.ctx_occ]
        body_line = p.line(fn["body"])
        first = self.stmts[0]["a"] if self.stmts else 0
        outline = self.outline(self.stmts, first)
        if outline and self.stmts:
            t = self.comment_between(fn["body"] + 1, first)[1]
            outline[0]["x"] = outline[0]["x"] or t
        exits = [OrderedDict([("l", p.line(j["a"])), ("kw", j["kw"]), ("x", self.text(j["a"], j["b"], 90))])
                 for j in self.flow.outs_of(self.stmts) if not (j.get("implicit") == "=")]
        return OrderedDict([
            ("class", fn["class"]), ("name", fn["name"]), ("line", fn["line"]), ("endLine", fn["endLine"]),
            ("lines", fn["lines"]), ("complexity", fn["complexity"]), ("nesting", fn["nesting"]), ("params", fn["params"]),
            ("startLine", self.l1), ("bodyLine", body_line), ("source", self.sf.lines[self.l1 - 1:self.l2]),
            ("spans", OrderedDict((str(k), v) for k, v in sorted(self.spans().items()))),
            ("conditions", table), ("lineConditions", OrderedDict((str(k), v) for k, v in sorted(lines.items()))),
            ("variables", vs), ("context", ctx), ("outline", outline), ("exits", exits), ("calls", self.calls()),
            ("flow", self.flow_tree(self.stmts))])


def clean_item(it):
    out = OrderedDict([("kind", it["k"]), ("text", it["s"]), ("value", it["v"]), ("line", it["l"])])
    for k in ("x", "labels"):
        if k in it:
            out[k] = it[k]
    if it.get("via"):
        out["via"] = it["via"]
    if "items" in it:
        out["items"] = [clean_item(x) for x in it["items"]]
    return out


# ---------------------------------------------------------------------------
# バリアント
# ---------------------------------------------------------------------------
def find_root(path):
    """ファイルから上にたどって見つかる、プロジェクトのルート（settings.gradle のある場所）。なければ None。"""
    d = os.path.dirname(os.path.abspath(path))
    while True:
        if any(os.path.isfile(os.path.join(d, n)) for n in ("settings.gradle", "settings.gradle.kts")):
            return d
        up = os.path.dirname(d)
        if up == d:
            return None
        d = up


class Variants:
    """ファイルがどのバリアントに入るか（ルートごとに 1 回だけ Gradle を読む）。"""

    def __init__(self, project=None):
        self.project = project
        self.cache = {}

    def label(self, path, warnings):
        """(ルート, ルートからの相対パス, ソースセット, 説明)。"""
        root = self.project or find_root(path)
        full = os.path.abspath(path)
        if not root:
            return None, os.path.basename(path), "", ""
        root = os.path.abspath(root)
        rel = os.path.relpath(full, root).replace(os.sep, "/")
        if rel.startswith("../"):
            raise InputError("%s は --project のディレクトリの中にありません" % path)
        if root not in self.cache:
            modules = av.find_modules(root)
            self.cache[root] = modules, av.SourceSetIndex(root, modules)
        modules, index = self.cache[root]
        locs = index.classify_all(rel)
        ctxs = [cm.ctx_of(x) for x in locs]
        notes = []
        variants, masks = cm.plan_masks(modules, ctxs, notes)
        if any("読み取れなかった" in n for n in notes):
            return root, rel, locs[0].label, ""
        warnings.extend(n for n in notes if n not in warnings)
        m = 0
        for c in ctxs:
            m |= masks[c]
        return root, rel, locs[0].label, cm.mask_label(m, (1 << len(variants)) - 1, variants)


# ---------------------------------------------------------------------------
# 全体
# ---------------------------------------------------------------------------
def full_name(f):
    return (f["class"] + "." if f["class"] else "") + f["name"]


def select_functions(fns, names, line):
    """--function / --line に合う関数。"""
    out = fns
    if names:
        out = [f for f in out if any(n == f["name"] or n == full_name(f) or full_name(f).endswith("." + n) for n in names)]
    if line:
        out = [f for f in out if f["line"] <= line <= f["endLine"]]
        if out and not names:
            out = [min(out, key=lambda f: f["endLine"] - f["line"])]
    return out


def order_key(f):
    return -f["complexity"], -f["lines"], f["line"]


def load_files(paths):
    files, seen = [], set()
    for path in paths:
        if os.path.isdir(path):
            raise InputError("ディレクトリは指定できません。Kotlin / Java のファイルを指定してください: %s" % path)
        if not os.path.isfile(path):
            raise InputError("ファイルが見つかりません: %s" % path)
        if not path.endswith((".kt", ".kts", ".java")):
            raise InputError("Kotlin / Java のファイル（.kt / .kts / .java）を指定してください: %s" % path)
        real = os.path.realpath(path)
        if real not in seen:
            seen.add(real)
            files.append(SourceFile(path))
    return files


def analyze(paths, names=(), line=None, project=None, title=None):
    if line and len(paths) > 1:
        raise InputError("--line は、ファイルを 1 つだけ指定したときに使えます")
    files = load_files(paths)
    warnings, out_files, functions = [], [], []
    variants = Variants(project)
    hit = {n: False for n in names}
    for fi, sf in enumerate(files):
        root, rel, sset, label = variants.label(sf.path, warnings)
        out_files.append(OrderedDict([("path", rel), ("language", "kotlin" if sf.kotlin else "java"),
                                      ("sourceSet", sset), ("variants", label), ("functions", len(sf.fns))]))
        if not sf.balanced:
            warnings.append("%s は { } か ( ) の数が合いません。解析の結果がずれている可能性があります" % rel)
        chosen = select_functions(sf.fns, names, line)
        for n in names:
            hit[n] = hit[n] or bool(select_functions(sf.fns, [n], line))
        for f in chosen:
            try:
                g = FunctionGuide(sf, f).export()
            except RecursionError:
                warnings.append("%s の %s は入れ子が深すぎて解析できませんでした" % (rel, full_name(f)))
                continue
            functions.append(OrderedDict([("file", fi)] + list(g.items())))
    missing = [n for n, ok in hit.items() if not ok]
    if missing:
        raise InputError("関数が見つかりません: %s（--list で一覧を確認してください）" % ", ".join(missing))
    if line and not functions:
        raise InputError("%d 行目を含む関数が見つかりません（--list で一覧を確認してください）" % line)
    if not functions:
        raise InputError("本体のある関数が見つかりません: %s" % ", ".join(paths))
    functions.sort(key=lambda f: order_key(f) + (f["file"],))
    return OrderedDict([
        ("meta", OrderedDict([("tool", TOOL_NAME), ("title", title or ", ".join(os.path.basename(p) for p in paths)),
                              ("generated", datetime.datetime.now().strftime("%Y-%m-%d %H:%M")),
                              ("warnings", warnings)])),
        ("files", out_files), ("functions", functions)])


def write_html(data, out_path):
    with open(TEMPLATE_PATH, "r", encoding="utf-8") as f:
        tpl = f.read()
    payload = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
    payload = payload.replace("</", "<\\/").replace("<!--", "<\\!--")
    payload = payload.replace("\u2028", "\\u2028").replace("\u2029", "\\u2029")
    if DATA_MARKER not in tpl:
        raise RuntimeError("template.html にデータの埋め込み位置がありません")
    with open(out_path, "w", encoding="utf-8") as f:
        f.write(tpl.replace(DATA_MARKER, payload))


def write_json(data, out_path):
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
        f.write("\n")


def print_list(files):
    print("複雑度  行数  ネスト  位置  関数")
    for sf in files:
        for f in sorted(sf.fns, key=order_key):
            print("%6d %5d %7d  %s:%d  %s" % (f["complexity"], f["lines"], f["nesting"], os.path.basename(sf.path),
                                             f["line"], full_name(f)))


def positive(s):
    v = int(s)
    if v < 1:
        raise ValueError(s)
    return v


class ArgParser(argparse.ArgumentParser):
    def error(self, message):
        print("エラー: %s" % message, file=sys.stderr)
        sys.exit(2)


def main(argv=None):
    ap = ArgParser(description="難解な Kotlin / Java の関数を読むためのガイド（行の到達条件・変数・this / it・目次・"
                               "フローチャート・呼び出し先）を、単一 HTML で出力します。")
    ap.add_argument("files", nargs="+", metavar="FILE", help="Kotlin / Java のファイル（複数指定可）")
    ap.add_argument("-f", "--function", action="append", default=[], metavar="NAME",
                    help="この関数だけを出す（関数名、または クラス名.関数名）。複数指定可。既定はファイルの中のすべての関数")
    ap.add_argument("--line", type=positive, metavar="N", help="この行を含む関数だけを出す")
    ap.add_argument("-o", "--output", default="code-reader.html", help="出力 HTML（既定: code-reader.html）")
    ap.add_argument("--json", metavar="PATH", help="解析結果を JSON でも出力する場合のパス")
    ap.add_argument("--project", metavar="DIR",
                    help="プロジェクトのルート。既定は、ファイルから上にたどって settings.gradle(.kts) のある場所")
    ap.add_argument("--list", action="store_true", help="関数の一覧を複雑な順に表示して終了する")
    ap.add_argument("--title", help="HTML に表示するタイトル（既定: ファイル名）")
    ap.add_argument("-q", "--quiet", action="store_true", help="サマリーの表示を抑制する")
    args = ap.parse_args(argv)
    try:
        if args.project and not os.path.isdir(args.project):
            raise InputError("ディレクトリが見つかりません: %s" % args.project)
        if args.list:
            print_list(load_files(args.files))
            return 0
        data = analyze(args.files, args.function, args.line, args.project, args.title)
    except InputError as e:
        print("エラー: %s" % e, file=sys.stderr)
        return 2
    write_html(data, args.output)
    if args.json:
        write_json(data, args.json)
    if not args.quiet:
        err = sys.stderr
        print("関数: %d 件" % len(data["functions"]), file=err)
        for f in data["functions"][:10]:
            print("  複雑度 %3d  %4d 行  %s" % (f["complexity"], f["lines"], full_name(f)), file=err)
        for w in data["meta"]["warnings"]:
            print("注意: %s" % w, file=err)
        print("HTML を出力しました: %s" % os.path.abspath(args.output), file=err)
        if args.json:
            print("JSON を出力しました: %s" % os.path.abspath(args.json), file=err)
    return 0


if __name__ == "__main__":
    sys.exit(main())
