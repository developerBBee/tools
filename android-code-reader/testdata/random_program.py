#!/usr/bin/env python3
"""テスト用: ランダムな関数を Kotlin / Java で書き出し、同じものを実行して、通った行での条件を確かめる。

変数はすべて値の変わらない真偽値 a〜e と、整数 m（0〜3）なので、「行の到達条件」は、その行を通ったときに必ず成り立つはず。
"""
import random

NAMES = "abcde"
MAX_STEPS = 400


class Return(Exception):
    pass


class Throw(Exception):
    pass


class Break(Exception):
    def __init__(self, label):
        Exception.__init__(self)
        self.label = label


class Continue(Break):
    pass


class LambdaReturn(Exception):
    def __init__(self, label):
        Exception.__init__(self)
        self.label = label


class Program:
    def __init__(self, seed, kotlin):
        self.r = random.Random(seed)
        self.kt = kotlin
        self.lines = []
        self.labels = 0
        self.tree = []
        self.emit("fun f(a: Boolean, b: Boolean, c: Boolean, d: Boolean, e: Boolean, m: Int) {" if kotlin else
                  "class X { void f(boolean a, boolean b, boolean c, boolean d, boolean e, int m) {")
        self.tree = self.block(0, [], [])
        self.emit("}" if kotlin else "} }")
        self.source = "\n".join(self.lines) + "\n"

    def emit(self, s):
        self.lines.append(s)
        return len(self.lines)

    # --- 条件 ---
    def cond(self, depth=0):
        k = self.r.random()
        if k < 0.5 or depth > 2:
            return ("v", self.r.choice(NAMES))
        if k < 0.65:
            return ("!", self.cond(depth + 1))
        return ("&&" if k < 0.83 else "||", self.cond(depth + 1), self.cond(depth + 1))

    def show(self, c, top=True):
        if c[0] == "v":
            return c[1]
        if c[0] == "!":
            return "!" + self.show(c[1], False)
        s = "%s %s %s" % (self.show(c[1], False), c[0], self.show(c[2], False))
        return s if top else "(" + s + ")"

    # --- 文 ---
    def block(self, depth, loops, lambdas):
        return [self.stmt(depth, loops, lambdas) for _ in range(self.r.randint(1, 4 if depth < 2 else 2))]

    def stmt(self, depth, loops, lambdas):
        r, pad = self.r, "  " * (depth + 1)
        k = r.random()
        if depth > 3 or k < 0.2:
            return ("s", self.emit(pad + "foo()" + ("" if self.kt else ";")))
        if k < 0.45:
            c = self.cond()
            if r.random() < 0.3:
                kind, text = self.jump(loops, lambdas)
                n = self.emit("%sif (%s) %s" % (pad, self.show(c), text))
                return ("if", n, c, [("j", n) + kind], [])
            n = self.emit("%sif (%s) {" % (pad, self.show(c)))
            then = self.block(depth + 1, loops, lambdas)
            els = []
            if r.random() < 0.5:
                self.emit(pad + "} else {")
                els = self.block(depth + 1, loops, lambdas)
            self.emit(pad + "}")
            return ("if", n, c, then, els)
        if k < 0.55:
            c, (kind, text) = self.cond(), self.jump(loops, lambdas)
            n = self.emit("%sif (%s) {" % (pad, self.show(c)))
            j = self.emit("%s  %s" % (pad, text))
            self.emit(pad + "}")
            return ("if", n, c, [("j", j) + kind], [])
        if k < 0.7:
            self.labels += 1
            label = "l%d" % self.labels
            kind = r.choice(["while", "for", "do"])
            c = self.cond()
            lab = label + ("@ " if self.kt else ": ")
            if kind == "while":
                n = self.emit("%s%swhile (%s) {" % (pad, lab, self.show(c)))
            elif kind == "for":
                n = self.emit("%s%sfor (%s) {" % (pad, lab, "i in 0..1" if self.kt else "int i = 0; i < 2; i++"))
            else:
                n = self.emit("%s%sdo {" % (pad, lab))
            body = self.block(depth + 1, loops + [label], lambdas)
            self.emit(pad + ("} while (%s)" % self.show(c) + ("" if self.kt else ";") if kind == "do" else "}"))
            return ("loop", n, kind, c, body, label)
        if k < 0.82:
            return self.switch(depth, loops, lambdas, pad)
        if k < 0.92:
            n = self.emit(pad + "try {")
            body = self.block(depth + 1, loops, lambdas)
            self.emit(pad + ("} catch (x: E) {" if self.kt else "} catch (E x) {"))
            cat = self.block(depth + 1, loops, lambdas)
            self.emit(pad + "}")
            return ("try", n, body, cat)
        if self.kt:
            self.labels += 1
            label = "k%d" % self.labels
            each = r.random() < 0.5
            n = self.emit("%s%s %s@{" % (pad, "xs.forEach" if each else "run", label))
            body = self.block(depth + 1, [], lambdas + [label])
            self.emit(pad + "}")
            return ("lam", n, each, body, label)
        return ("s", self.emit(pad + "foo();"))

    def switch(self, depth, loops, lambdas, pad):
        r = self.r
        if self.kt and r.random() < 0.4:            # 条件だけの when
            n = self.emit(pad + "when {")
            brs = []
            for _ in range(r.randint(1, 3)):
                c = self.cond()
                self.emit("%s  %s -> {" % (pad, self.show(c)))
                brs.append((c, self.block(depth + 1, loops, lambdas)))
                self.emit(pad + "  }")
            if r.random() < 0.6:
                self.emit(pad + "  else -> {")
                brs.append((None, self.block(depth + 1, loops, lambdas)))
                self.emit(pad + "  }")
            self.emit(pad + "}")
            return ("when", n, brs)
        n = self.emit(pad + ("when (m) {" if self.kt else "switch (m) {"))
        vals = r.sample(range(4), r.randint(1, 3))
        brs = []
        cases = [[v] for v in vals]
        if len(cases) > 1 and r.random() < 0.4:
            cases = [cases[0] + cases[1]] + cases[2:]
        if r.random() < 0.6:
            cases.append([])
            if not self.kt and r.random() < 0.3:
                r.shuffle(cases)
        for vs in cases:
            if self.kt:
                self.emit("%s  %s -> {" % (pad, ", ".join(map(str, vs)) or "else"))
            else:
                self.emit("%s  %s" % (pad, " ".join("case %d:" % v for v in vs) or "default:"))
            body = self.block(depth + 1, loops if self.kt else loops + [None], lambdas)
            if self.kt:
                self.emit(pad + "  }")
            elif r.random() < 0.6:
                body.append(("j", self.emit(pad + "    break;"), "break", None))
            brs.append((vs, body))
        self.emit(pad + "}")
        return ("switch", n, brs)

    def jump(self, loops, lambdas):
        r = self.r
        end = "" if self.kt else ";"
        k = r.random()
        real = [x for x in loops if x]
        if loops and k < 0.5:
            kw = r.choice(["break", "continue"])
            if real and (r.random() < 0.4 or (kw == "continue" or self.kt) and loops[-1] is None):
                label = r.choice(real)
                return (kw, label), "%s%s%s%s" % (kw, "@" if self.kt else " ", label, end)
            if kw == "continue" and not real:
                return ("return", None), "return" + end
            return (kw, None), kw + end
        if lambdas and k < 0.7:
            label = r.choice(lambdas)
            return ("lreturn", label), "return@" + label
        if k < 0.9:
            return ("return", None), "return" + end
        return ("throw", None), "throw E()" if self.kt else "throw new E();"

    # --- 実行 ---
    def run(self, env, visit):
        self.steps = 0
        self.env, self.visit = env, visit
        try:
            self.exec_block(self.tree)
        except (Return, Throw):
            pass
        except StopIteration:
            pass

    def ev(self, c):
        if c[0] == "v":
            return self.env[c[1]]
        if c[0] == "!":
            return not self.ev(c[1])
        return self.ev(c[1]) and self.ev(c[2]) if c[0] == "&&" else self.ev(c[1]) or self.ev(c[2])

    def exec_block(self, stmts):
        for s in stmts:
            self.exec(s)

    def exec(self, s):
        self.steps += 1
        if self.steps > MAX_STEPS:
            raise StopIteration
        self.visit(s[1])
        t = s[0]
        if t == "j":
            kind, label = s[2], s[3]
            raise {"return": Return, "throw": Throw}[kind]() if kind in ("return", "throw") else \
                LambdaReturn(label) if kind == "lreturn" else (Break if kind == "break" else Continue)(label)
        if t == "if":
            self.exec_block(s[3] if self.ev(s[2]) else s[4])
        elif t == "loop":
            self.loop(s)
        elif t == "when":
            for c, body in s[2]:
                if c is None or self.ev(c):
                    self.exec_block(body)
                    break
        elif t == "switch":
            m = self.env["m"]
            at = next((i for i, (vs, _) in enumerate(s[2]) if m in vs), None)
            if at is None:
                at = next((i for i, (vs, _) in enumerate(s[2]) if not vs), None)
            if at is None:
                return
            if self.kt:
                self.exec_block(s[2][at][1])
                return
            try:
                for _, body in s[2][at:]:
                    self.exec_block(body)
            except Continue:
                raise
            except Break as e:
                if e.label:
                    raise
        elif t == "try":
            try:
                self.exec_block(s[2])
            except Throw:
                self.exec_block(s[3])
        elif t == "lam":
            for _ in range(2 if s[2] else 1):
                try:
                    self.exec_block(s[3])
                except LambdaReturn as e:
                    if e.label != s[4]:
                        raise

    def loop(self, s):
        _, _, kind, c, body, label = s
        n = 0
        while True:
            if kind == "while" and not self.ev(c) or kind == "for" and n >= 2:
                return
            n += 1
            self.steps += 1
            if self.steps > MAX_STEPS:
                raise StopIteration
            try:
                self.exec_block(body)
            except Continue as e:
                if e.label not in (None, label):
                    raise
            except Break as e:
                if e.label not in (None, label):
                    raise
                return
            if kind == "do" and not self.ev(c):
                return
