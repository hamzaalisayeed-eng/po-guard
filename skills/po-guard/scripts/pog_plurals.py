"""Plural rules: a CLDR rule evaluator and a small parser for gettext's C plural expressions.

Catalog text is never passed to eval(). Expressions become nested tuples that evaluate() walks.
"""
import functools
import json
import os
import re

CATS = ("zero", "one", "two", "few", "many", "other")
ALIASES = {"iw": "he", "in": "id", "ji": "yi", "jw": "jv", "tl": "fil", "mo": "ro", "sh": "sr"}
SAMPLE = 1000        # integers 0..1000 decide which forms matter in practice
OFTEN = 5            # GNU msgfmt relaxes its format check for forms used fewer than 5 times there
LARGE = (10 ** 4, 10 ** 5, 10 ** 6, 10 ** 6 + 1, 2 * 10 ** 6)
MAX_NESTING = 300    # evaluate() recurses once per level
_U64 = (1 << 64) - 1


class PluralError(ValueError):
    pass


# ---------------------------------------------------------------- C expressions

_CTOK = re.compile(r"\s*(?:(\d+)|(n)|(\|\||&&|==|!=|<=|>=|[<>+\-*/%!?:()]))")
_LEVELS = (("||",), ("&&",), ("==", "!="), ("<", ">", "<=", ">="), ("+", "-"), ("*", "/", "%"))


def parse_expression(text):
    """Parse a Plural-Forms expression. Raises PluralError with a readable reason."""
    text = text.strip()
    if len(text) > 2000:
        raise PluralError("expression is longer than 2000 characters")
    tokens, pos = [], 0
    while pos < len(text):
        m = _CTOK.match(text, pos)
        if not m:
            raise PluralError("unexpected %r" % text[pos:pos + 10])
        if m.group(1):
            if len(m.group(1)) > 18:
                raise PluralError("number is too large")
            tokens.append(int(m.group(1)))
        else:
            tokens.append(m.group(2) or m.group(3))
        pos = m.end()
    if not tokens:
        raise PluralError("expression is empty")
    tokens.append(None)
    at = [0]
    height = {}              # id(node) -> levels below it; nodes stay alive in 'made'
    made = []

    def node(*parts):
        made.append(parts)
        height[id(parts)] = tall = 1 + max(height.get(id(p), 0) for p in parts[1:] if isinstance(p, tuple)) \
            if any(isinstance(p, tuple) for p in parts[1:]) else 1
        if tall > MAX_NESTING:
            raise PluralError("expression is nested too deeply")
        return parts

    def take():
        at[0] += 1
        return tokens[at[0] - 1]

    def ternary(depth):
        if depth > 60:
            raise PluralError("expression is nested too deeply")
        cond = binary(0, depth)
        if tokens[at[0]] == "?":
            take()
            yes = ternary(depth + 1)
            if take() != ":":
                raise PluralError("'?' without ':'")
            return node("?", cond, yes, ternary(depth + 1))
        return cond

    def binary(level, depth):
        if level == len(_LEVELS):
            return unary(depth)
        left = binary(level + 1, depth)
        while tokens[at[0]] in _LEVELS[level]:
            op = take()
            left = node(op, left, binary(level + 1, depth))
        return left

    def unary(depth):
        tok = take()
        if tok == "!":
            if depth > 60:
                raise PluralError("expression is nested too deeply")
            return node("!", unary(depth + 1))
        if tok == "(":
            inner = ternary(depth + 1)
            if take() != ")":
                raise PluralError("missing ')'")
            return inner
        if tok == "n" or isinstance(tok, int):
            return tok
        raise PluralError("unexpected end" if tok is None else "unexpected %r" % tok)

    tree = ternary(0)
    if tokens[at[0]] is not None:
        raise PluralError("unexpected %r after the expression" % (tokens[at[0]],))
    return tree


def evaluate(tree, n):
    """Evaluate with C semantics (unsigned long, truncating division)."""
    if tree == "n":
        return n
    if isinstance(tree, int):
        return tree
    op = tree[0]
    if op == "?":
        return evaluate(tree[2] if evaluate(tree[1], n) else tree[3], n)
    a = evaluate(tree[1], n)
    if op == "!":
        return int(not a)
    if op == "||":
        return int(bool(a) or bool(evaluate(tree[2], n)))
    if op == "&&":
        return int(bool(a) and bool(evaluate(tree[2], n)))
    b = evaluate(tree[2], n)
    if op in "/%":
        if b == 0:
            raise PluralError("division by zero for n=%d" % n)
        return a // b if op == "/" else a % b
    if op == "==":
        return int(a == b)
    if op == "!=":
        return int(a != b)
    if op == "<":
        return int(a < b)
    if op == ">":
        return int(a > b)
    if op == "<=":
        return int(a <= b)
    if op == ">=":
        return int(a >= b)
    return {"+": a + b, "-": a - b, "*": a * b}[op] & _U64


class PluralForms:
    """A parsed Plural-Forms header value."""

    def __init__(self, value):
        self.value = value
        m = re.search(r"nplurals\s*=\s*(\d+)", value)
        if not m:
            raise PluralError("no 'nplurals=<number>'")
        self.nplurals = int(m.group(1)) if len(m.group(1)) < 4 else 1000
        if not 1 <= self.nplurals <= 20:
            raise PluralError("nplurals=%s is out of range" % m.group(1)[:12])
        m = re.search(r"(?<![A-Za-z])plural\s*=\s*([^;]*)", value)
        if not m:
            raise PluralError("no 'plural=<expression>'")
        self.tree = parse_expression(m.group(1))
        self.table = []
        for n in tuple(range(SAMPLE + 1)) + LARGE:
            form = evaluate(self.tree, n)
            if form >= self.nplurals:
                raise PluralError("gives form %d for n=%d, but nplurals=%d" % (form, n, self.nplurals))
            self.table.append(form)
        self.table, self.large = self.table[:SAMPLE + 1], set(self.table[SAMPLE + 1:])
        self.counts = [self.table.count(i) for i in range(self.nplurals)]

    def form(self, n):
        return evaluate(self.tree, n)

    def usage(self, i):
        """'single' number, 'zero-one', a 'few', 'often' or 'unused'."""
        if not self.reachable(i):
            return "unused"
        if self.counts[i] == 1 and i not in self.large:
            return "single"
        if self.counts[i] == 2 and self.table[0] == self.table[1] == i and i not in self.large:
            return "zero-one"
        return "often" if self.counts[i] >= OFTEN else "few"

    def reachable(self, i):
        return i < self.nplurals and (self.counts[i] > 0 or i in self.large)

    def samples(self, i, limit=5):
        return [n for n in range(SAMPLE + 1) if self.table[n] == i][:limit]


# ---------------------------------------------------------------- CLDR

_data = None


def _load():
    global _data
    if _data is None:
        path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "cldr_plurals.json")
        with open(path, encoding="utf-8") as f:
            raw = json.load(f)
        _data = {}
        for kind in ("cardinal", "ordinal"):
            table = _data[kind] = {}
            for locales, rules in raw[kind]:
                parsed = [(cat, _parse_rule(rule)) for cat, rule in rules.items()]
                for loc in locales.split():
                    table[loc] = parsed
    return _data


def _parse_rule(rule):
    out = []
    for clause in rule.split(" or ") if rule else []:
        conds = []
        for cond in clause.split(" and "):
            m = re.match(r"([nivwftce])(?: % (\d+))? (!?=) ([\d.,]+)$", cond.strip())
            ranges = []
            for part in m.group(4).split(","):
                lo, _, hi = part.partition("..")
                ranges.append((int(lo), int(hi or lo)))
            conds.append((m.group(1), int(m.group(2) or 0), m.group(3) == "=", ranges))
        out.append(conds)
    return out


def language(tag, kind="cardinal"):
    """Best matching key in the CLDR table for a locale tag, or None if the language is unknown."""
    if not tag:
        return None
    parts = re.split(r"[-_@.]", tag.strip())
    lang = parts[0].lower()
    table = _load()[kind]
    for cand in [lang] + ([ALIASES[lang]] if lang in ALIASES else []):
        for region in parts[1:]:
            if cand + "_" + region.upper() in table:
                return cand + "_" + region.upper()
        if cand in table:
            return cand
    return None


def operands(number):
    """CLDR operands for an int or a decimal string such as '1.50'."""
    text = str(number)
    whole, _, frac = text.partition(".")
    trimmed = frac.rstrip("0")
    i = int(whole)
    return {"n": float(text) if trimmed else i, "i": i, "v": len(frac), "w": len(trimmed),
            "f": int(frac or 0), "t": int(trimmed or 0), "c": 0, "e": 0}


def category(lang, number, kind="cardinal"):
    ops = operands(number)
    for cat, clauses in _load()[kind][lang]:
        if cat == "other":
            continue
        for conds in clauses:
            for op, mod, equal, ranges in conds:
                val = ops[op]
                if mod:
                    val = val % mod
                hit = any(lo <= val <= hi and val == int(val) for lo, hi in ranges)
                if hit != equal:
                    break
            else:
                return cat
    return "other"


_info = {}


def categories(lang, kind="cardinal"):
    """{category: integers in 0..1000 that use it}. An empty list means decimals or very large numbers only."""
    key = (lang, kind)
    if key not in _info:
        out = {cat: [] for cat in CATS if cat in dict(_load()[kind][lang])}
        for n in range(SAMPLE + 1):
            out[category(lang, n, kind)].append(n)
        _info[key] = out
    return _info[key]


def _c_rule(clauses):
    """C expression for integers, or None when the rule cannot match one below a million."""
    ors = []
    for conds in clauses:
        ands = []
        for op, mod, equal, ranges in conds:
            if op in "vwftce":       # all zero for a plain integer
                if any(lo <= 0 <= hi for lo, hi in ranges) != equal:
                    ands = None
                    break
                continue
            left = "n%%%d" % mod if mod else "n"
            alts = []
            for lo, hi in ranges:
                if lo == hi:
                    alts.append("%s%s%d" % (left, "==" if equal else "!=", lo))
                elif equal:
                    alts.append("%s<=%d" % (left, hi) if lo == 0 else "(%s>=%d && %s<=%d)" % (left, lo, left, hi))
                else:
                    alts.append("%s>%d" % (left, hi) if lo == 0 else "(%s<%d || %s>%d)" % (left, lo, left, hi))
            text = (" || " if equal else " && ").join(alts)
            ands.append("(%s)" % text if len(alts) > 1 and equal else text)
        if ands is None:
            continue
        if not ands:
            return "1"
        ors.append(" && ".join(ands))
    if not ors:
        return None
    return " || ".join("(%s)" % o if " && " in o and len(ors) > 1 else o for o in ors)


def suggest(lang):
    """(Plural-Forms value, [category per form]) derived from CLDR for whole numbers up to a thousand."""
    used = [c for c, ns in categories(lang).items() if ns]
    rules = dict(_load()["cardinal"][lang])
    body = ""
    for i, cat in enumerate(used[:-1]):
        body += "%s ? %d : " % (_c_rule(rules[cat]), i)
    return "nplurals=%d; plural=%s%d;" % (len(used), body, len(used) - 1), used


@functools.lru_cache(maxsize=1000)
def compare_with_cldr(forms, lang):
    """How a header relates to CLDR for 0..1000: ('same'|'merges'|'differs', example)."""
    first, merged = {}, None
    by_number = {n: cat for cat, ns in categories(lang).items() for n in ns}
    for n in range(SAMPLE + 1):
        cat = by_number[n]
        first.setdefault(forms.table[n], (n, cat))
        n0, cat0 = first[forms.table[n]]
        if cat0 != cat and merged is None:
            merged = (n0, cat0, n, cat)
    used = [c for c, ns in categories(lang).items() if ns]
    if merged is None:
        return "same", None          # at least as fine as CLDR
    if len(set(forms.table)) < len(used):
        return "merges", merged
    return "differs", merged
