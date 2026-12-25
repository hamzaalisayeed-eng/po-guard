"""Placeholder syntaxes. parse(fmt, text) lists the arguments of a string; compare() finds what a translation broke."""
import re
import string

FLAGS = {"c-format": "c", "objc-format": "c", "php-format": "php", "python-format": "python",
         "python-brace-format": "python-brace"}
STYLES = ("c", "php", "python", "python-brace", "drupal", "i18next", "icu", "brace", "auto", "none")


class FormatError(ValueError):
    pass


class IcuError(FormatError):
    def __init__(self, pos, why):
        FormatError.__init__(self, "%s (at character %d)" % (why, pos + 1))
        self.pos = pos


# ---------------------------------------------------------------- printf family

_C = re.compile(r"%(?:(?P<pos>\d{1,6})\$)?(?P<flags>[-+ #0'I]*)(?P<width>\*(?:\d{1,6}\$)?|[1-9]\d*)?"
                r"(?:\.(?P<prec>\*(?:\d{1,6}\$)?|\d*))?(?P<len>hh|h|ll|l|L|q|j|z|t)?(?P<conv>[diouxXeEfFgGaAcCsSpn@m%]|<PRI[a-zA-Z0-9]+>)")
_PHP = re.compile(r"%(?:(?P<pos>\d{1,6})\$)?(?P<flags>(?:[-+ 0]|'.)*)(?P<width>[1-9]\d*)?(?:\.(?P<prec>\d*))?(?P<conv>[bcdeEfFgGhHosuxX%])", re.S)
_PY = re.compile(r"%(?:\((?P<name>[^()]*(?:\([^()]*\)[^()]*)*)\))?(?P<flags>[-+ #0]*)(?P<width>\*|[1-9]\d*)?"
                 r"(?:\.(?P<prec>\*|\d*))?[hlL]?(?P<conv>[diouxXeEfFgGcrsa%])")
_CLASS = {}
for _chars, _name in (("di", "int"), ("ouxXbB", "uint"), ("eEfFgGaAhH", "float"), ("cC", "char"),
                      ("sS", "str"), ("@", "object"), ("p", "pointer"), ("n", "count")):
    for _c in _chars:
        _CLASS[_c] = _name


def _printf(text, style):
    rx = {"c": _C, "php": _PHP, "python": _PY}[style]
    args, spans, nxt, numbered, plain, pos = {}, [], 1, False, False, 0

    def add(key, kind, start, end):
        if key in args and args[key] != kind and style != "python":
            raise FormatError("argument %s is used with two types" % key)
        args.setdefault(key, kind)
        spans.append((start, end, key))
    while True:
        pos = text.find("%", pos)
        if pos < 0:
            break
        m = rx.match(text, pos)
        if not m:
            raise FormatError("'%s' is not a valid %s placeholder; a literal percent sign is written %%%%"
                              % (text[pos:pos + 6], style))
        g = m.groupdict()
        conv = g["conv"]
        if conv == "%" or conv == "m":
            if conv == "%" and m.group() != "%%":
                raise FormatError("'%s' is not a valid placeholder; a literal percent sign is written %%%%" % m.group())
            spans.append((pos, m.end(), None))
            pos = m.end()
            continue
        kind = _CLASS.get(conv, "int")
        if conv.startswith("<PRI"):
            kind = "int" if conv[4] in "di" else "uint"
        if style == "python":
            kind = {"a": "str", "r": "str", "s": "str", "u": "int", "o": "int", "x": "int", "X": "int"}.get(conv, kind)
        size = conv if conv.startswith("<PRI") else (g.get("len") or "") if style == "c" else ""
        name = g.get("name")
        for star in (g["width"], g["prec"]):
            if star and star.startswith("*"):
                if len(star) > 1:
                    add(int(star[1:-1]), ("int", ""), pos, m.end())
                elif name is None and not g.get("pos"):
                    add(nxt, ("int", ""), pos, m.end())
                    nxt += 1
        if name is not None:
            numbered = True
            add(name, (kind, size), pos, m.end())
        elif g.get("pos"):
            if int(g["pos"]) == 0:
                raise FormatError("argument numbers start at 1")
            numbered = True
            add(int(g["pos"]), (kind, size), pos, m.end())
        else:
            plain = True
            add(nxt, (kind, size), pos, m.end())
            nxt += 1
        # PHP allows %s next to %1$s, but the two count separately and it is nearly always a mistake
        if numbered and plain:
            raise FormatError("mixes %s and unnumbered placeholders" % ("named" if name is not None or style == "python" else "numbered"))
        pos = m.end()
    return args, spans


# ---------------------------------------------------------------- brace families

def _python_brace(text):
    args, auto, manual = {}, 0, False

    def walk(s, depth):
        nonlocal auto, manual
        if depth > 2:
            raise FormatError("format specs are nested too deeply")
        try:
            parts = list(string.Formatter().parse(s))
        except ValueError as e:
            raise FormatError("invalid str.format text: %s; literal braces are written {{ and }}" % e)
        for _, field, spec, conv in parts:
            if field is None:
                continue
            if conv is not None and conv not in ("r", "s", "a"):
                raise FormatError("unknown conversion !%s" % conv)
            root = re.match(r"[^.\[]*", field).group()
            if root == "":
                field = str(auto) + field
                auto += 1
            elif root.isdigit():
                manual = True
            args.setdefault(field, (spec or "", conv or ""))
            if spec:
                walk(spec, depth + 1)
    walk(text, 0)
    if auto and manual:
        raise FormatError("mixes {} with numbered {0}")
    return args, None


_I18N = re.compile(r"\{\{(-?)([^{}]*)\}\}")


def _nesting(text):
    """(start, end, key) of each $t(key, options). One pass, so hostile text cannot make it slow."""
    out, stack = [], []
    if "$t(" not in text:
        return out
    for m in re.finditer(r"[()]", text):
        if m.group() == "(":
            stack.append(m.end())
        elif stack:
            start = stack.pop()
            if text[max(0, start - 3):start] == "$t(":
                key = re.compile(r"[^,()]*").match(text, start, m.start()).group().strip().strip("'\"").strip()
                if key:
                    out.append((start - 3, m.end(), key))
    return sorted(out)


def _i18next(text):
    args, spans = {}, []
    rest, pos = [], 0
    for m in _I18N.finditer(text):
        name, _, fmt = m.group(2).partition(",")
        if not name.strip():
            continue
        rest.append(text[pos:m.start()])
        pos = m.end()
        args.setdefault(name.strip(), (m.group(1), fmt.strip()))
        spans.append((m.start(), m.end(), name.strip()))
    for start, end, key in _nesting(text):
        args.setdefault("$t(%s)" % key, ("", ""))
        spans.append((start, end, None))
    rest = "".join(rest) + text[pos:]
    if "{{" in rest or "}}" in rest:
        raise FormatError("'{{' and '}}' do not pair up")
    return args, spans


_BRACE = re.compile(r"\{\s*([\w.$-]+)\s*\}")
_DRUPAL = re.compile(r"(?<![\w@%!:])[@%!:][A-Za-z][\w-]*")


def _regex(rx, text, group=0):
    found = list(rx.finditer(text))
    return {m.group(group): ("", "") for m in found}, [(m.start(), m.end(), m.group(group)) for m in found]


# Unflagged strings: only shapes that are very unlikely in prose. No '% d' (as in "100 % de"), and in the
# source no letter straight after the conversion.
_AUTO = (r"%\([A-Za-z_][\w.]*\)[-+#0]*(?:[1-9]\d*)?(?:\.\d+)?[diouxXeEfFgGcrsa]|%\d{1,6}\$[-+0]*(?:[1-9]\d*)?(?:\.\d+)?l{0,2}[sdiufgxXc@]|"
         r"%(?:\.\d+)?(?:l{1,2}|z)?[sdiufgxX@]|\{\{\s*[\w.]+\s*\}\}|\$?\{[A-Za-z_][\w.]*\}|\{\d+\}|%[A-Za-z_]\w*%")
_AUTO_STRICT = re.compile("(?:%s)(?![A-Za-z])" % _AUTO)
_AUTO_LOOSE = re.compile("(?:%s)" % _AUTO)


def _auto(text, strict):
    args, spans, nxt = {}, [], 1
    for m in (_AUTO_STRICT if strict else _AUTO_LOOSE).finditer(text):
        tok = m.group()
        if tok[0] == "%" and tok[1] != "(" and not tok.endswith("%"):
            num = re.match(r"%(\d+)\$", tok)
            key = "%%%d$" % (int(num.group(1)) if num else nxt)
            nxt += not num
            args.setdefault(key, (_CLASS.get(tok[-1], "str"), ""))
        else:
            key = re.sub(r"\s", "", tok)
            args.setdefault(key, ("", ""))
        spans.append((m.start(), m.end(), key))
    return args, spans


# ---------------------------------------------------------------- ICU MessageFormat

_PLURAL_KEYS = {"zero", "one", "two", "few", "many", "other"}


def icu(text):
    """Parse into nodes: ('text'|'quoted'|'pound'|'hash'|'stray', start, end), ('arg', start, end, name, type, style),
    ('plural'|'selectordinal'|'select', start, end, name, {key: nodes}).

    '#' is the number only directly inside a plural choice (ICU4J MessagePattern: "only in an immediate sub-message
    of the pluralStyle"; FormatJS does the same). Deeper, inside a select, it is a 'hash': literal text."""
    end = len(text)

    def ws(i):
        while i < end and text[i].isspace():
            i += 1
        return i

    def word(i):
        j = i
        while j < end and not text[j].isspace() and text[j] not in "{},#'=<>" + '"':
            j += 1
        return text[i:j], j

    def message(i, depth, in_plural, below_plural):
        if depth > 20:
            raise IcuError(i, "nested too deeply")
        nodes, start = [], i

        def flush(j):
            if j > start:
                nodes.append(("text", start, j))
        while i < end:
            c = text[i]
            if c == "'":
                follow = text[i + 1:i + 2]
                if follow == "'":
                    flush(i)
                    nodes.append(("quoted", i, i + 2))
                    i = start = i + 2
                elif follow and (follow in "{}" or follow == "#" and in_plural):
                    flush(i)
                    j = i + 1
                    while True:
                        j = text.find("'", j)
                        if j < 0:
                            j = end - 1
                            break
                        if text[j + 1:j + 2] != "'":
                            break
                        j += 2
                    nodes.append(("quoted", i, j + 1))
                    i = start = j + 1
                else:
                    i += 1
            elif c == "{":
                flush(i)
                node = argument(i, depth, in_plural or below_plural)
                nodes.append(node)
                i = start = node[2]
            elif c == "}":
                flush(i)
                if depth:
                    return nodes, i
                nodes.append(("stray", i, i + 1))       # legal, printed as is
                i = start = i + 1
            elif c == "#" and (in_plural or below_plural):
                flush(i)
                nodes.append(("pound" if in_plural else "hash", i, i + 1))
                i = start = i + 1
            else:
                i += 1
        if depth:
            raise IcuError(end, "a '{' is never closed")
        flush(end)
        return nodes, end

    def argument(i, depth, below_plural):
        at = i
        i = ws(i + 1)
        name, i = word(i)
        if not name:
            raise IcuError(at, "'{' is not followed by an argument name")
        i = ws(i)
        if text[i:i + 1] == "}":
            return ("arg", at, i + 1, name, "", "")
        if text[i:i + 1] != ",":
            raise IcuError(at, "malformed argument {%s" % name if i < end else "a '{' is never closed")
        kind, i = word(ws(i + 1))
        i = ws(i)
        if kind not in ("plural", "select", "selectordinal"):
            if kind not in ("number", "date", "time", "spellout", "ordinal", "duration", "list", "relativetime"):
                raise IcuError(at, "unknown argument type %r in {%s}" % (kind, name))
            style = ""
            if text[i:i + 1] == ",":
                j, level = i + 1, 0
                while j < end and (text[j] != "}" or level):
                    if text[j] == "'":
                        close = text.find("'", j + 1)
                        if close < 0:
                            raise IcuError(j, "a quote in {%s, %s, ...} is never closed" % (name, kind))
                        j = close
                    level += (text[j] == "{") - (text[j] == "}")
                    j += 1
                style, i = text[i + 1:j].strip(), j
            if text[i:i + 1] != "}":
                raise IcuError(at, "malformed argument {%s" % name)
            return ("arg", at, i + 1, name, kind, style)
        if text[i:i + 1] != ",":
            raise IcuError(at, "{%s, %s} has no choices" % (name, kind))
        i = ws(i + 1)
        if kind != "select" and text.startswith("offset:", i):
            m = re.compile(r"offset:\s*\d+").match(text, i)
            if not m:
                raise IcuError(i, "offset needs a number")
            i = ws(m.end())
        choices = {}
        while i < end and text[i] != "}":
            if text[i] == "=":
                m = re.compile(r"=\d{1,18}").match(text, i)
                if not m or kind == "select":
                    raise IcuError(i, "bad selector")
                sel, j = m.group(), m.end()
            else:
                sel, j = word(i)
            j = ws(j)
            if not sel or text[j:j + 1] != "{":
                raise IcuError(i, "expected 'selector {text}' in {%s, %s, ...}" % (name, kind))
            if sel in choices:
                raise IcuError(i, "selector %r appears twice" % sel)
            if kind != "select" and sel[0] != "=" and sel not in _PLURAL_KEYS:
                raise IcuError(i, "%r is not a plural category (zero, one, two, few, many, other); category names are never translated" % sel)
            choices[sel], j = message(j + 1, depth + 1, kind != "select", below_plural)
            i = ws(j + 1)
        if i >= end:
            raise IcuError(at, "a '{' is never closed")
        if "other" not in choices:
            raise IcuError(at, "{%s, %s} has no 'other' choice, which is required" % (name, kind))
        return (kind, at, i + 1, name, choices)

    return message(0, 0, False, False)[0]


LEAVES = ("text", "quoted", "pound", "hash", "stray")


def icu_args(nodes, out=None):
    out = {} if out is None else out
    for node in nodes:
        if node[0] == "arg":
            out.setdefault(node[3], node[4])
        elif node[0] not in LEAVES:
            if out.get(node[3], "") in ("", "number"):
                out[node[3]] = node[0]
            for sub in node[4].values():
                icu_args(sub, out)
    return out


def icu_choices(nodes, out=None):
    """Every plural/select node, outermost first."""
    out = [] if out is None else out
    for node in nodes:
        if node[0] in ("plural", "select", "selectordinal"):
            out.append(node)
            for sub in node[4].values():
                icu_choices(sub, out)
    return out


def icu_hashes(nodes, select=None, number=None):
    """[(select argument, plural argument)] for every '#' that a select separates from its plural."""
    out = []
    for node in nodes:
        if node[0] == "hash":
            out.append((select, number))
        elif node[0] not in LEAVES and node[0] != "arg":
            inner = (node[3], number) if node[0] == "select" else (None, node[3])
            for sub in node[4].values():
                out += icu_hashes(sub, *inner)
    return out


# ---------------------------------------------------------------- common entry points

def parse(fmt, text, strict=False):
    """(arguments, spans). arguments maps a name or position to a comparable type."""
    if fmt in ("c", "php", "python"):
        return _printf(text, fmt)
    if fmt == "python-brace":
        return _python_brace(text)
    if fmt == "i18next":
        return _i18next(text)
    if fmt == "brace":
        return _regex(_BRACE, text, 1)
    if fmt == "drupal":
        return _regex(_DRUPAL, text)
    if fmt == "icu":
        return {k: (v, "") for k, v in icu_args(icu(text)).items()}, None
    if fmt == "auto":
        return _auto(text, strict)
    return {}, []


def show(fmt, key, kind=None):
    if fmt == "auto" and re.match(r"%\d+\$$", key):
        key, fmt = int(key[1:-1]), "c"
    if isinstance(key, int):
        conv = {"int": "d", "uint": "u", "float": "f", "char": "c", "object": "@", "pointer": "p"}.get(kind and kind[0], "s")
        return "%%%s%s%s" % ("" if fmt == "python" else "%d$" % key, kind[1] if kind and kind[1].isalpha() else "", conv)
    if fmt == "python":
        return "%%(%s)%s" % (key, {"int": "d", "float": "f"}.get(kind and kind[0], "s"))
    if fmt == "i18next" and not key.startswith("$t("):
        return "{{%s}}" % key
    if fmt in ("icu", "brace", "python-brace"):
        return "{%s}" % key
    return key


_COUNTER = re.compile(r"count|num|total|amount|quantity|qty|size|length|^n$|^nr$", re.I)


def is_counter(key, kind=None):
    """Probably the number itself, which 'one file' may leave out. Other values may not disappear."""
    return bool(kind and kind[0] in ("int", "uint")) or isinstance(key, str) and bool(_COUNTER.search(key))


_PROSE = re.compile(r"(?<!%)(?:%%)*% [a-zA-Z]\w+")
_LOOKALIKE = re.compile(u"[\uff05\u066a\ufe6a][\\w(]|[\uff5b\uff5d]")


def omitted(usage, text):
    """(severity, message) when a form for few numbers leaves the number out. msgfmt accepts all of these."""
    if usage == "zero-one":
        return "info", "leaves out %s, so 0 will read as 'one'" % text
    return "warning", "leaves out %s, though this form covers more than one number" % text


def compare(fmt, source, target, form=None, usage="often"):
    """Yield (code, severity, message).

    For a plural form, source is the general plural text, form the source's own text for this form if it has one,
    and usage how many numbers the form covers ('zero-one' is French 'un fichier' for 0 and 1). A form for a 'single' number may write it out ('one file') and may
    leave out whatever the source's form leaves out."""
    try:
        want, want_at = parse(fmt, source, strict=True)
    except FormatError as e:
        yield "SOURCE_FORMAT", "info", "the source itself is not valid %s, so placeholders were not compared: %s" % (fmt, e)
        return
    if fmt == "auto" and not want:
        return
    hint = ""
    if _LOOKALIKE.search(target) and not _LOOKALIKE.search(source):
        hint = "; the translation has a full-width or Arabic look-alike of % { or }"
    try:
        have, have_at = parse(fmt, target)
    except FormatError as e:
        yield "PLACEHOLDER_SYNTAX", "error", str(e) + hint
        return
    loud = "warning" if fmt == "auto" else "error"

    def names(keys, args, text, spans):       # quote each placeholder as the file writes it
        written = {k: text[a:b] for a, b, k in reversed(spans or [])}
        return ", ".join(written.get(k) or show(fmt, k, args[k]) for k in keys)
    missing = [k for k in want if k not in have]
    if fmt == "auto":
        extra = [k for k in parse(fmt, target, strict=True)[0] if k not in want and k not in parse(fmt, source)[0]]
    else:
        extra = [k for k in have if k not in want]
    if fmt == "icu" and missing and not hint and re.search(r"'\{\s*(?:%s)\b" % "|".join(map(re.escape, missing)), target):
        hint = "; an apostrophe right before '{' turns the placeholder into plain text, write '' instead"
    own = {}
    if form:
        try:
            own = parse(fmt, form)[0]
        except FormatError:
            pass
    extra = [k for k in extra if k not in own]
    # with one value in the message, that value is the number whatever its type ('%s items' in PHP)
    numbers = [k for k in missing if len(want) == 1 or is_counter(k, want[k])]
    if usage in ("single", "unused"):
        numbers, missing, loud_missing = [], [k for k in missing if k in own and k not in numbers], loud
    elif usage == "zero-one":       # like 'single' for other values
        loud_missing, missing = loud, [k for k in missing if k in own and k not in numbers]
    else:
        loud_missing = loud
        if usage == "few":
            missing = [k for k in missing if k not in numbers]
        else:
            numbers = []
    if missing:
        yield "PLACEHOLDER_MISSING", loud_missing, "lost %s%s" % (names(missing, want, source, want_at), hint)
    if numbers:
        text = names(numbers, want, source, want_at) + hint
        yield ("NUMBER_OMITTED",) + omitted(usage, text)
    if extra:
        yield ("PLACEHOLDER_EXTRA", loud, "has %s, which the source does not supply"
               % names(extra, have, target, have_at))
    if fmt in ("c", "php", "python") and not extra:
        prose = _PROSE.search(target)
        if prose and not _PROSE.search(source):
            yield ("PLACEHOLDER_SYNTAX", "error", "'%s' reads as a placeholder with a space flag, not as a percent sign; write %%%%"
                   % prose.group())
    clash = [k for k in want if k in have and want[k] != have[k]]
    if fmt in ("c", "php", "python", "auto") and clash:
        hard = [k for k in clash if _severity(fmt, want[k], have[k]) == "error"]
        swapped = set(want) == set(have) and sorted(want.values()) == sorted(have.values())
        if swapped and hard:
            fix = "Python cannot reorder unnamed placeholders; the source needs %(name)s" if fmt == "python" else \
                "number them, for example " + " ".join(show("c", k if isinstance(k, int) else int(k[1:-1]), want[k]) for k in want)
            yield "PLACEHOLDER_ORDER", loud, "placeholders are in a different order, so values land in the wrong ones; " + fix
        else:
            for k in clash:
                sev = _severity(fmt, want[k], have[k])
                yield ("PLACEHOLDER_TYPE", sev if loud == "error" else "warning", "argument %s changed type from %s to %s" % (
                    k, "".join(reversed(want[k])).strip(), "".join(reversed(have[k])).strip()))
    elif fmt == "i18next" and clash:
        for k in clash:
            if want[k][0] != have[k][0]:
                yield "PLACEHOLDER_TYPE", "warning", "%s changed between {{x}} (escaped) and {{- x}} (not escaped)" % k
            else:
                yield "PLACEHOLDER_TYPE", "info", "{{%s}} uses format %r instead of %r" % (k, have[k][1], want[k][1])
    elif fmt == "python-brace" and clash:
        for k in clash:
            yield "PLACEHOLDER_TYPE", "warning", "{%s} changed its format from %r to %r" % (k, ":".join(want[k]), ":".join(have[k]))
    elif fmt == "icu" and clash:
        for k in clash:
            a, b = want[k][0], have[k][0]
            if {a, b} <= {"", "number", "plural", "selectordinal"} or a == "":
                continue            # a plain number may become a plural, or the reverse
            sev = "warning" if b == "" else "error"
            yield "PLACEHOLDER_TYPE", sev, "{%s} changed from %s to %s" % (k, a, b or "plain text")


def _severity(fmt, a, b):
    """Crash or wrong value: error. Same kind of value printed differently: warning."""
    if fmt == "python" and b[0] == "str":
        return "warning"
    if fmt == "php" and (b[0] == "str" or a[0] != "str"):
        return "warning"
    ints = {"int", "uint", "char"}
    if a[0] == b[0] or (a[0] in ints and b[0] in ints) or (fmt == "python" and {a[0], b[0]} <= {"int", "float"}):
        return "warning"
    return "error"


_TAG = re.compile(r"</?([A-Za-z][\w:.-]*|\d+)(?:\s[^<>]*)?/?>")


def tags(text):
    return [(m.group(1), "close" if m.group()[1] == "/" else "void" if m.group()[-2] == "/" else "open", m.start(), m.end())
            for m in _TAG.finditer(text)]


def protected(fmt, text):
    """Spans a pseudo-locale (or any mechanical edit) must leave alone."""
    spans = [(s, e) for _, _, s, e in tags(text)]
    spans += [m.span() for m in re.finditer(r"&(?:#\d+|#x[0-9a-fA-F]+|[A-Za-z]\w*);|https?://[^\s<>\"']+", text)]
    if fmt == "icu":
        def walk(nodes, whole):
            for node in nodes:
                if node[0] in ("arg", "quoted", "pound", "hash", "stray"):
                    spans.append((node[1], node[2]))
                elif node[0] != "text":
                    pos = node[1]
                    for sub in node[4].values():     # protect the syntax between the choices
                        if sub:
                            spans.append((pos, sub[0][1]))
                            pos = sub[-1][2]
                    spans.append((pos, node[2]))
                    for sub in node[4].values():
                        walk(sub, whole)
        walk(icu(text), text)
    elif fmt == "python-brace":
        _python_brace(text)
        depth, start = 0, 0
        for m in re.finditer(r"\{\{|\}\}|\{|\}", text):
            if depth == 0 and len(m.group()) == 2:
                spans.append(m.span())
            elif m.group()[0] == "{":
                start = start if depth else m.start()
                depth += len(m.group())
            else:
                depth -= len(m.group())
                if depth <= 0:
                    spans.append((start, m.end()))
                    depth = 0
    else:
        try:
            spans += [(s, e) for s, e, _ in parse(fmt, text)[1]]
        except FormatError:
            spans.append((0, len(text)))
    if fmt == "auto":
        spans += [m.span() for m in re.finditer(r"%%|\$t\([^()]*\)", text)]
    merged = []
    for s, e in sorted(spans):
        if merged and s <= merged[-1][1]:
            merged[-1][1] = max(e, merged[-1][1])
        else:
            merged.append([s, e])
    return merged
