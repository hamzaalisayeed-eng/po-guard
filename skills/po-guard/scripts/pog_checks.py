"""Everything `check` reports. Each finding has a stable code; CODES says why it matters and how to fix it."""
import json
import os
import re
import itertools
from collections import Counter, namedtuple

import pog_formats as formats
import pog_plurals as plurals
from pog_catalog import JsonFile, PoFile, load_json

CODES = {
    "PO_SYNTAX": ("The file does not parse, so msgfmt and most loaders reject it.", "Correct the quoting or keyword on that line."),
    "BAD_ENCODING": ("Text is damaged or the whole catalog fails to load.", "Re-save in the declared charset, or correct the charset in the header."),
    "HEADER_MISSING": ("Without a header, gettext does not know the charset or the plural rule.", "Add an entry with msgid \"\" holding Content-Type and Plural-Forms."),
    "HEADER_CHARSET": ("Non-ASCII text may be decoded wrongly or refused.", "Declare Content-Type: text/plain; charset=UTF-8 and save as UTF-8."),
    "HEADER_LANGUAGE": ("Tools may load the file for the wrong language.", "Set the Language header, or move the file, so both agree."),
    "PLURAL_HEADER": ("gettext cannot choose a form, and falls back to an English-like rule or fails to load.", "Set Plural-Forms; `plurals <lang>` prints one."),
    "PLURAL_RULE": ("Some numbers get the wrong grammatical form.", "Compare with `plurals <lang>`. Changing the header means rewriting every msgstr[N] to match."),
    "PLURAL_COUNT": ("msgfmt rejects the file, and some numbers have no text.", "Give exactly one msgstr[N] per form in the header."),
    "PLURAL_EMPTY": ("Numbers that use this form show nothing or the source text.", "Translate every form."),
    "PLURAL_MISSING": ("Those numbers fall back to another form, another language or the raw key.", "Add the listed categories."),
    "PLURAL_UNUSED": ("The language never selects this category, so the text is dead.", "Remove it, or check the language of the file."),
    "PLURAL_LANGUAGE": ("Plural rules were not checked for this file.", "Pass --lang with a language code."),
    "PLACEHOLDER_MISSING": ("The value (name, count, price) disappears from the message.", "Put the source's placeholder back exactly. If a plural form is used for 1, 21 and 31, it needs the number."),
    "NUMBER_OMITTED": ("Fine where the number is always the same. Here several numbers share the text, so readers cannot tell which it is.",
                       "Put the number back if the app can show those values. Usual style such as French 'un fichier' (0 and 1) can stay."),
    "PLACEHOLDER_EXTRA": ("The app has no value for it: a crash (KeyError, wrong argument) or raw text on screen.", "Use only the source's placeholders. A literal percent sign in a format string is %%."),
    "PLACEHOLDER_ORDER": ("Values are printed in each other's place, or the program crashes.", "Use numbered placeholders in the translation."),
    "PLACEHOLDER_TYPE": ("The value may print wrongly or crash.", "Copy the placeholder from the source."),
    "PLACEHOLDER_SYNTAX": ("Formatting fails at run time.", "Copy the source's placeholder syntax; only the words around it change."),
    "SOURCE_FORMAT": ("Placeholders in this message were NOT verified.", "Correct the source string or its format flag."),
    "FORMAT_NOT_CHECKED": ("Placeholders in these entries were NOT verified.", "Check them by hand or with msgfmt -c."),
    "ICU_SELECT": ("The app selects by the source's keyword; a translated keyword never matches.", "Keep selector keywords exactly as in the source and translate only the text in braces."),
    "TAG_UNBALANCED": ("Broken markup leaks into the page, or the message fails to render.", "Close every tag in the right order."),
    "TAG_MISMATCH": ("A link, emphasis or component is lost or invented.", "Use the same tags as the source."),
    "NEWLINE": ("msgfmt -c rejects it, and output runs together.", "Start and end with a newline exactly when the source does."),
    "WHITESPACE": ("Joined text runs together or gains a gap.", "Match the source's leading and trailing spaces."),
    "MOJIBAKE": ("Readers see garbage characters.", "Restore the text from a clean copy; it was decoded with the wrong charset."),
    "DUPLICATE": ("msgfmt rejects the file; other loaders silently keep one.", "Keep one entry, or give them different msgctxt."),
    "DUPLICATE_KEY": ("JSON parsers silently keep only the last value.", "Remove one of the two."),
    "UNTRANSLATED": ("Users see the source language.", "Run `export` to get only the strings needing work."),
    "FUZZY": ("Fuzzy entries are left out of the compiled catalog, so users see the source language.", "Review the text, then clear the flag, for example through `export` and `merge`."),
    "OBSOLETE": ("Harmless leftovers from removed strings.", "Leave them, or drop them with msgattrib --no-obsolete."),
    "SAME_AS_SOURCE": ("Often a copied source string. Product names and words like 'Status' can be correct.", "Translate it, or leave it if the word is the same in both languages."),
    "MISSING_KEY": ("Users see the raw key or the fallback language.", "Run `export` and `merge` to add them."),
    "EXTRA_KEY": ("The source no longer has it; usually a leftover or a typo.", "Remove it, or rename it to match the source."),
    "KEY_TYPE": ("The app expects text where the translation has an object, or the reverse.", "Match the source's structure."),
    "ACCELERATOR": ("The keyboard shortcut is lost, or the marker is printed on screen.", "Mark exactly one character with the accelerator."),
    "LENGTH": ("The text may be cut off or break the layout.", "Shorten it, or look at it in the running app."),
}
SEVERITIES = ("error", "warning", "info")


class Report:
    def __init__(self):
        self.findings = []
        self.files = []

    def add(self, code, severity, path, line, key, message):
        assert code in CODES
        self.findings.append({"code": code, "severity": severity, "file": path, "line": line, "key": key, "message": message})

    def count(self, severity):
        return sum(f["severity"] == severity for f in self.findings)


class Options:
    fmt = None
    lang = None
    accel = None
    max_ratio = None
    use_fuzzy = False       # fuzzy entries will be compiled, so their errors count

    def __init__(self, **kw):
        for k, v in kw.items():
            setattr(self, k, v)


# ---------------------------------------------------------------- language

_LANG = re.compile(r"^([A-Za-z]{2,3})(?:[-_@]([A-Za-z0-9]{2,8}))*$")


def language_from_path(path):
    """Language from a file or folder name: pl/LC_MESSAGES/x.po, locales/pt-BR.json, plugin-fr_FR.po."""
    parts = os.path.abspath(path).replace("\\", "/").split("/")
    stem = parts[-1].rsplit(".", 1)[0]
    cands = [stem]
    m = re.search(r"[-_.]([a-z]{2,3}(?:[-_][A-Z][A-Za-z]{1,3})?(?:@\w+)?)$", stem)
    if m and (len(m.group(1)) == 2 or not m.group(1).islower() or "." + m.group(1) in stem):
        cands.append(m.group(1))
    cands += [p for p in reversed(parts[-4:-1]) if p != "LC_MESSAGES"][:2]
    for c in cands:
        if _LANG.match(c) and plurals.language(c):
            return c
    return None


def is_english(lang):
    return bool(lang) and re.split(r"[-_@]", lang)[0].lower() == "en"


# ---------------------------------------------------------------- checks shared by PO and JSON

_CJK_END = "\u3002\uff01\uff1f\uff1a\uff0c\u3001\uff09\u300d\uff1b\u2026"
_MOJI = re.compile("[\u00c2-\u00f4][\u0080-\u00bf\u0152\u0153\u0160\u0161\u0178\u017d\u017e\u0192\u02c6\u02dc\u2013\u2014\u2018-\u201e\u2020-\u2022\u2026\u2030\u2039\u203a\u20ac\u2122]+")
_HTML = set("a abbr b blockquote button code dd del div dl dt em font h1 h2 h3 h4 h5 h6 i input ins kbd label li mark "
            "ol option p pre q s samp select small span strike strong sub sup table tbody td th thead tr tt u ul var".split())
_VOID = {"br", "wbr", "hr", "img", "input", "link", "meta"}


def _tag_info(text, also=()):
    found = formats.tags(text)
    closing = {name for name, kind, _, _ in found if kind == "close"} | set(also)
    counts, stack, broken = Counter(), [], None
    for name, kind, _, _ in found:
        low = name.lower()
        known = low in _HTML or name in closing or name.isdigit() or kind == "void"
        if not known or low in _VOID:
            continue            # <file> in "Usage: tool <file>" is text; <br> may differ freely
        counts[(name, kind == "close")] += 1
        if kind == "open":
            stack.append(name)
        elif kind == "close":
            if stack and stack[-1] == name:
                stack.pop()
            else:
                broken = broken or "</%s> does not close the last open tag" % name
    if stack and not broken:
        broken = "<%s> is never closed" % stack[-1]
    names = Counter()
    for (name, closes), n in counts.items():
        if not closes:
            names[name] += n
    return names, broken, closing


def _tag_problem(sources, target):
    """(code, severity, message) unless the target's tags match one of the source texts."""
    problems = []
    for source in sources:
        want, src_broken, names = _tag_info(source)
        have, broken, _ = _tag_info(target, names)      # a tag the source closes is a tag here too
        if src_broken or not broken and want == have:
            return None
        if broken:
            problems.append(("TAG_UNBALANCED", "error", broken))
            continue
        lost, new = want - have, have - want
        problems.append(("TAG_MISMATCH", "warning", "; ".join(filter(None, [
            lost and "lost " + ", ".join("<%s>" % x for x in lost), new and "added " + ", ".join("<%s>" % x for x in new)]))))
    return problems[0]


def compare_forms(form, general, target, opts, lang):
    """compare_text for a plural form: matching either the source's own form or its general one is enough."""
    found = list(compare_text(form, target, opts, lang))
    if found and general != form:
        other = list(compare_text(general, target, opts, lang))
        if len(other) < len(found):
            return other
    return found


def compare_text(source, target, opts, lang):
    """Checks that need no format knowledge. Yields (code, severity, message)."""
    if source[:1] == "\n" and target[:1] != "\n" or source[:1] != "\n" and target[:1] == "\n":
        yield "NEWLINE", "error", "only one of source and translation begins with a newline"
    if source[-1:] == "\n" and target[-1:] != "\n" or source[-1:] != "\n" and target[-1:] == "\n":
        yield "NEWLINE", "error", "only one of source and translation ends with a newline"
    s, t = source.strip("\r\n"), target.strip("\r\n")
    if s.strip():
        if s[0].isspace() != t[:1].isspace():
            yield ("WHITESPACE", "warning", "leading space lost") if s[0].isspace() else ("WHITESPACE", "info", "leading space added")
        if s[-1].isspace() != t[-1:].isspace() and not (s[-1].isspace() and t[-1:] in tuple(_CJK_END)):
            yield ("WHITESPACE", "warning", "trailing space lost") if s[-1].isspace() else ("WHITESPACE", "info", "trailing space added")
    if re.search("[\ud800-\udfff]", target):
        yield "MOJIBAKE", "error", "contains half of a surrogate pair (\\ud800 to \\udfff alone), which is not a character"
    if "\ufffd" in target and "\ufffd" not in source:
        yield "MOJIBAKE", "error", "contains the replacement character U+FFFD, so text was already lost"
    else:
        for m in _MOJI.finditer(target):
            try:
                good = m.group().encode("cp1252").decode("utf-8")
            except UnicodeError:
                try:
                    good = m.group().encode("latin-1").decode("utf-8")
                except UnicodeError:
                    continue
            if m.group() not in source and good.isprintable():
                yield "MOJIBAKE", "warning", "%r looks like %r decoded with the wrong charset" % (m.group(), good)
                break
    problem = _tag_problem([source], target)
    if problem:
        yield problem
    if opts.accel:
        def marks(x):
            x = re.sub(r"&(?:#\d+|\w+);", "", x.replace(opts.accel * 2, ""))
            return len(re.findall(re.escape(opts.accel) + r"\w", x))
        if marks(source) == 1 and marks(target) != 1:
            yield "ACCELERATOR", "warning", "%s accelerator marks %r in the translation, expected 1" % (marks(target) or "no", opts.accel)
    if opts.max_ratio and len(source) >= 10 and len(target) > opts.max_ratio * len(source):
        yield "LENGTH", "warning", "%d characters for a source of %d (%.1fx)" % (len(target), len(source), len(target) / len(source))


def same_as_source(source, target, lang):
    if is_english(lang) or source != target:
        return False
    bare = formats._AUTO_LOOSE.sub(" ", formats._TAG.sub(" ", source))
    # skip addresses, paths and identifiers: a joining character with a letter or digit after it
    prose = " ".join(w for w in bare.split() if "@" not in w and not re.search(r"[._/\\]\w", w))
    words = re.findall(r"[^\W\d_]{2,}", prose)
    return any(not w.isupper() for w in words)


def usage(ns):
    """How many numbers a CLDR category covers: 'single', 'zero-one', 'few' (also: only decimals or millions), 'often'."""
    if ns == [0, 1]:
        return "zero-one"
    return "single" if len(ns) == 1 else "often" if len(ns) >= plurals.OFTEN else "few"


def describe(ns):
    return ", ".join(map(str, ns[:4])) + (", ..." if len(ns) > 4 else "") if ns else "large numbers or decimals only"


# ---------------------------------------------------------------- PO

_forms = {}


def load_plural_forms(po):
    """(PluralForms or None, reason it is unusable or None)."""
    value = po.header.get("plural-forms")
    if not value or "INTEGER" in value:
        return None, None
    if value not in _forms:
        try:
            _forms[value] = plurals.PluralForms(value), None
        except plurals.PluralError as e:
            _forms[value] = None, str(e)
    return _forms[value]


def entry_formats(entry, opts):
    """(styles to check, unsupported flag or None)."""
    flags = [f for f in entry.flags if f.endswith("-format")]
    styles = [formats.FLAGS[f] for f in flags if f in formats.FLAGS]
    if "javascript-format" in flags:        # sprintf-style; named arguments look like Python's
        styles.append("python" if "%(" in (entry.msgid + (entry.plural or "")) else "c")
    if styles:
        return styles, None
    other = [f for f in flags if not f.startswith(("no-", "possible-", "impossible-"))]
    if other:
        return [], other[0]
    if any(f.startswith(("no-", "impossible-")) for f in flags):
        return [], None
    return ([] if opts.fmt == "none" else [opts.fmt or "auto"]), None


def check_entry(entry, values, forms, opts, lang):
    """Problems of one translated PO entry with msgstr values. Yields (code, severity, message)."""
    styles, _ = entry_formats(entry, opts)
    is_plural = entry.plural is not None
    if is_plural and forms:
        if len(values) != forms.nplurals:
            yield "PLURAL_COUNT", "error", "has %d plural forms but the header says nplurals=%d" % (len(values), forms.nplurals)
    if is_plural and any(values):
        empty = [i for i, v in enumerate(values) if not v and (not forms or forms.reachable(i))]
        if empty:
            yield "PLURAL_EMPTY", "error", "msgstr[%s] %s empty%s" % (
                ", ".join(map(str, empty)), "is" if len(empty) == 1 else "are",
                " (used for n = %s)" % describe(forms.samples(empty[0])) if forms else "")
    seen = set()
    for i, value in enumerate(values):
        if not value:
            continue
        where = "msgstr[%d]: " % i if is_plural else ""
        source, form, use = entry.msgid, None, "often"
        if is_plural:
            source = entry.plural
            use = forms.usage(i) if forms and i < forms.nplurals else "single" if i == 0 and len(values) > 1 else "often"
            form = entry.msgid if use in ("single", "zero-one", "unused") else None
        # the form that holds n=1 may follow the source's singular in tags and spaces
        ones = i == (forms.table[1] if forms else 0)
        found = compare_forms(entry.msgid if ones else form or source, source, value, opts, lang)
        for style in styles:
            found += formats.compare(style, source, value, form, use)
        for code, sev, msg in found:
            if code in ("PLACEHOLDER_MISSING", "NUMBER_OMITTED") and is_plural and forms and i < forms.nplurals:
                msg += " (this form is used for n = %s)" % describe(forms.samples(i))
            if code == "SOURCE_FORMAT" and code in seen:
                continue
            seen.add(code)
            yield code, sev, where + msg


def po_key(entry):
    text = entry.msgid if entry.msgid is not None else ""
    return ("%s | %s" % (entry.ctxt, text)) if entry.ctxt is not None else text


def check_po(path, report, opts, po=None):
    po = po or PoFile(path)
    add = lambda code, sev, line, key, msg: report.add(code, sev, path, line, key, msg)
    for line, code, msg in po.problems:
        add(code, "error", line, "", msg)
    hline = po.header_entry.line if po.header_entry else 1
    by_path = language_from_path(path)
    declared = po.header.get("language") or None
    lang = opts.lang or declared or by_path
    messages = po.messages
    template = po.is_template
    has_plural = any(e.plural is not None for e in messages)
    if not po.header_entry:
        add("HEADER_MISSING", "warning" if template else "error", 1, "", "the file has no header entry")
    else:
        if po.header_entry.fuzzy and not template:
            add("HEADER_MISSING", "warning", hline, "", "the header is marked fuzzy; some tools then ignore it")
        cs = (po.charset or "").upper()
        if not cs or cs == "CHARSET":
            ascii_only = po.text.isascii()
            add("HEADER_CHARSET", "info" if template and ascii_only else "warning" if ascii_only else "error", hline, "",
                "no charset is declared")
        elif cs not in ("UTF-8", "UTF8", "ASCII", "US-ASCII"):
            add("HEADER_CHARSET", "warning", hline, "", "charset is %s; UTF-8 is safer and some tools require it" % po.charset)
    if declared and by_path and not template:
        a, b = plurals.language(declared), plurals.language(by_path)
        if a and b and a.split("_")[0] != b.split("_")[0]:
            add("HEADER_LANGUAGE", "warning", hline, "", "the header says %s but the path says %s" % (declared, by_path))
    known = plurals.language(lang)
    forms, bad = load_plural_forms(po)
    if not template:
        if bad:
            add("PLURAL_HEADER", "error", hline, "", "Plural-Forms is not usable: %s" % bad)
        elif has_plural and not forms:
            add("PLURAL_HEADER", "error", hline, "", "the file has plural entries but no Plural-Forms header")
        if has_plural and not known:
            add("PLURAL_LANGUAGE", "info", hline, "", "language %s; the plural rule was not compared with CLDR"
                % ("%r is not in CLDR" % lang if lang else "is unknown"))
        elif forms and known:
            verdict, ex = plurals.compare_with_cldr(forms, known)
            # GNU gettext documents two forms for Hebrew and three for Irish where CLDR has more
            if verdict == "merges":
                add("PLURAL_RULE", "warning" if has_plural and known not in ("he", "ga") else "info", hline, "",
                    "nplurals=%d uses the same form for n=%d (CLDR %s) and n=%d (CLDR %s) in %s"
                    % ((forms.nplurals,) + ex + (known,)))
            elif verdict == "differs":
                add("PLURAL_RULE", "info", hline, "", "groups n=%d (CLDR %s) with n=%d (CLDR %s) in %s; some projects do this on purpose"
                    % (ex + (known,)))
    seen, unsupported = {}, Counter()
    stats = Counter(messages=len(messages), obsolete=sum(e.obsolete for e in po.entries))
    first_untranslated = first_fuzzy = None
    for e in po.entries:
        if e.obsolete:
            continue
        if e.key in seen:
            add("DUPLICATE", "error", e.line, po_key(e), "already defined on line %d" % seen[e.key])
        seen.setdefault(e.key, e.line)
        if e.is_header:
            continue
        values = e.texts()
        if template:
            continue
        flag = entry_formats(e, opts)[1]
        if flag:
            unsupported[flag] += 1
        if not e.translated:
            stats["untranslated"] += 1
            first_untranslated = first_untranslated or e
            if forms and e.plural is not None and len(values) != forms.nplurals:
                add("PLURAL_COUNT", "error", e.line, po_key(e),
                    "has %d plural forms but the header says nplurals=%d" % (len(values), forms.nplurals))
            continue
        if e.fuzzy:
            stats["fuzzy"] += 1
            first_fuzzy = first_fuzzy or e
        else:
            stats["translated"] += 1
        for code, sev, msg in check_entry(e, values, forms, opts, lang):
            if e.fuzzy and not opts.use_fuzzy and sev == "error" and code != "PLURAL_COUNT":
                sev, msg = "warning", msg + " (entry is fuzzy, so it is not compiled)"
            add(code, sev, e.line, po_key(e), msg)
        if not e.fuzzy and same_as_source(e.msgid, values[0], lang):
            add("SAME_AS_SOURCE", "info", e.line, po_key(e), "the translation is identical to the source")
    if stats["untranslated"]:
        add("UNTRANSLATED", "warning", first_untranslated.line, "", "%d of %d messages not translated (first one here)"
            % (stats["untranslated"], len(messages)))
    if stats["fuzzy"]:
        add("FUZZY", "warning", first_fuzzy.line, "", "%d marked fuzzy (first one here)" % stats["fuzzy"])
    if stats["obsolete"]:
        add("OBSOLETE", "info", next(e.line for e in po.entries if e.obsolete), "", "obsolete entries: %d" % stats["obsolete"])
    for flag, n in unsupported.items():
        add("FORMAT_NOT_CHECKED", "info", hline, "", "%s is not a format po-guard parses (entries using it: %d)" % (flag, n))
    report.files.append(dict(stats, file=path, kind="po", language=lang, format=opts.fmt or "flags"))
    return po


# ---------------------------------------------------------------- JSON

_SUFFIX = re.compile(r"^(.+?)(_ordinal)?_(zero|one|two|few|many|other)$", re.S)


def json_messages(doc):
    """{path: (text or None, node)}. FormatJS extraction objects ({"defaultMessage": ...}) count as one message."""
    out = {}
    for path, node in doc.leaves.items():
        if len(path) > 1 and path[-1] in ("defaultMessage", "description") and path[:-1] + ("defaultMessage",) in doc.leaves:
            if path[-1] == "description":
                continue
        out[path] = (node.value if isinstance(node.value, str) else None, node)
    return out


def dotted(path):
    return ".".join(map(str, path))


def detect_json_format(path, texts):
    """(format, reason). A package.json above the file wins over guessing from the text."""
    folder = os.path.dirname(os.path.abspath(path))
    for _ in range(6):
        pkg = os.path.join(folder, "package.json")
        if os.path.isfile(pkg) and os.path.getsize(pkg) < 2 ** 20:
            try:
                with open(pkg, encoding="utf-8") as f:
                    data = load_json(f.read())
                deps = " ".join(k for part in ("dependencies", "devDependencies", "peerDependencies")
                                for k in (data.get(part) or {}))
            except (ValueError, OSError, AttributeError, TypeError, RecursionError):
                break
            for rx, fmt in ((r"\bvue-i18n\b|@nuxtjs/i18n|@intlify", "brace"), (r"i18next-icu", "icu"), (r"i18next", "i18next"),
                            (r"react-intl|next-intl|formatjs|use-intl|messageformat|@lingui|svelte-i18n", "icu")):
                m = re.search(rx, deps)
                if m:
                    return fmt, "%s in package.json" % m.group()
            break
        parent = os.path.dirname(folder)
        if parent == folder:
            break
        folder = parent
    if any(re.search(r"(?<!\{)\{\s*\w+\s*,\s*(plural|select|selectordinal|number|date|time)\b", t) for t in texts):
        return "icu", "ICU arguments in the source"
    if any(formats._I18N.search(t) for t in texts):
        return "i18next", "{{...}} in the source"
    if any(formats._BRACE.search(t) for t in texts):
        return "icu", "{name} placeholders in the source; pass --format brace for vue-i18n and other simple libraries"
    return "auto", "no placeholders recognised"


Want = namedtuple("Want", "text general use category required")
Want.__doc__ = """What a target key should hold: the source text of the same plural category if there is one, the general
('other') source text, how many numbers the category covers, the category or None, and whether whole numbers need it."""


class JsonPair:
    """What the target file should contain, given the source file, format and target language."""

    def __init__(self, source, target_path, target, opts):
        self.source = source
        self.src = json_messages(source)
        self.lang = opts.lang or language_from_path(target_path)
        self.known = plurals.language(self.lang)
        texts = [t for t, _ in self.src.values() if t]
        self.format, self.reason = (opts.fmt, "--format") if opts.fmt else detect_json_format(source.path, texts)
        self.groups = {}            # (parent, base, ordinal) -> {category: text}
        self.v3 = False
        by_group = {}
        for path, (text, _) in self.src.items():
            m = _SUFFIX.match(path[-1]) if isinstance(path[-1], str) and self.format in ("i18next", "auto") else None
            if m:
                by_group.setdefault((path[:-1], m.group(1), m.group(2) or ""), {})[m.group(3)] = text
        for key, cats in by_group.items():
            # 'reason_other' next to 'reason_spam' is not a plural: ask for a second category or {{count}}
            if "other" in cats and (len(cats) > 1 or "count" in formats_args(cats["other"])):
                self.groups[key] = cats
        if self.format == "i18next":
            names = {p for p in self.src}
            self.v3 = any(isinstance(p[-1], str) and p[-1].endswith("_plural") and p[:-1] + (p[-1][:-7],) in names for p in names)
        self.expected = self._expected()

    def _expected(self):
        """Ordered {target path: Want}."""
        out, done = {}, set()
        for path, (text, _) in self.src.items():
            m = _SUFFIX.match(path[-1]) if isinstance(path[-1], str) else None
            group = m and (path[:-1], m.group(1), m.group(2) or "")
            if group in self.groups:
                if group in done:
                    continue
                done.add(group)
                cats = self.groups[group]
                kind = "ordinal" if group[2] else "cardinal"
                known = plurals.language(self.lang, kind)
                if not known:
                    needed = {c: list(range(50)) if c == "other" else [1] for c in cats}
                else:
                    needed = plurals.categories(known, kind)
                for cat, ns in needed.items():
                    p = group[0] + (group[1] + group[2] + "_" + cat,)
                    out[p] = Want(cats.get(cat) or cats["other"], cats["other"], usage(ns), cat, bool(ns))
                p = group[0] + (group[1] + group[2] + "_zero",)
                if "zero" in cats and p not in out:       # i18next honours _zero in every language
                    out[p] = Want(cats["zero"], cats["other"], "single", "zero", False)
            else:
                out[path] = Want(text, text, "often", None, True)
        return out

    def optional(self, path):
        """Target keys allowed although the source lacks them: _zero, contexts of plurals, v3 plural keys."""
        m = _SUFFIX.match(path[-1]) if isinstance(path[-1], str) else None
        if m and (path[:-1], m.group(1), m.group(2) or "") in self.groups:
            return m.group(3) == "zero"
        return self.v3 and isinstance(path[-1], str) and bool(re.search(r"_(plural|\d+)$", path[-1]))


def formats_args(text):
    try:
        return formats._i18next(text or "")[0]
    except formats.FormatError:
        return {}


def check_json_value(pair, want, target, opts):
    """Yields (code, severity, message) for one JSON string."""
    lang = pair.lang
    texts = compare_forms(want.text, want.general, target, opts, lang)
    if pair.format == "none":
        for x in texts:
            yield x
        return
    found = list(formats.compare(pair.format, want.general, target, want.text, want.use))
    parsed = pair.format == "icu" and not any(c in ("PLACEHOLDER_SYNTAX", "SOURCE_FORMAT") for c, _, _ in found)
    for x in texts + found:
        if not (parsed and x[0].startswith("TAG_")):        # check_icu compares tags branch by branch
            yield x
    if parsed:
        for x in check_icu(want.general, target, lang):
            yield x


def check_icu(source, target, lang):
    src, dst = formats.icu(source), formats.icu(target)
    if any(n[0] == "stray" for n in dst) and not any(n[0] == "stray" for n in src):
        yield "PLACEHOLDER_SYNTAX", "warning", "an extra '}' will be printed on screen"
    hashes = formats.icu_hashes(dst)
    if hashes and not formats.icu_hashes(src):
        yield "PLACEHOLDER_SYNTAX", "error", ("'#' inside {%s, select} is printed as a literal # by ICU and FormatJS, which replace it only directly "
                                              "in a plural choice; write {%s} (messageformat.js replaces both)" % hashes[0])
    elif hashes:
        yield "SOURCE_FORMAT", "info", ("the source also uses '#' inside {%s, select}: right for messageformat.js, but ICU and FormatJS print a literal #; "
                                        "{%s} works in all of them" % hashes[0])
    src_choices = {}
    for node in formats.icu_choices(src):
        src_choices.setdefault((node[0], node[3]), node)
    dst_all = formats.icu_choices(dst)
    names = {(n[0], n[3]) for n in dst_all}
    for kind, name in src_choices:
        if (kind, name) not in names and name in formats.icu_args(dst):
            known = plurals.language(lang)
            if kind == "plural" and known and sum(map(bool, plurals.categories(known).values())) > 1:
                yield "PLURAL_MISSING", "warning", "{%s, plural} became a plain {%s}, though %s has several plural forms" % (name, name, lang)
            elif kind == "select":
                yield "ICU_SELECT", "warning", "{%s, select} became a plain {%s}" % (name, name)
    for node in dst_all:
        kind, name, choices = node[0], node[3], node[4]
        match = src_choices.get((kind, name))
        if kind == "select":
            if match:
                want, have = set(match[4]), set(choices)
                lost, new = sorted(want - have), sorted(have - want)
                if lost and new:
                    yield "ICU_SELECT", "error", "{%s, select}: %s missing, %s not in the source; was a keyword translated?" % (
                        name, ", ".join(lost), ", ".join(new))
                elif lost or new:
                    yield "ICU_SELECT", "warning", "{%s, select}: %s" % (
                        name, "missing " + ", ".join(lost) if lost else ", ".join(new) + " not in the source")
            continue
        rule = "ordinal" if kind == "selectordinal" else "cardinal"
        known = plurals.language(lang, rule)
        cats = plurals.categories(known, rule) if known else None
        if cats:
            exact = {int(k[1:]) for k in choices if k[0] == "="}
            lost = [c for c, ns in cats.items() if c not in choices and set(ns) - exact and ns]
            if lost:
                yield "PLURAL_MISSING", "warning", "{%s, %s} has no %s for %s (n = %s); 'other' is shown instead" % (
                    name, kind, ", ".join(lost), lang, describe(cats[lost[0]]))
            dead = [k for k in choices if k[0] != "=" and k not in cats]
            if dead:
                yield "PLURAL_UNUSED", "info", "{%s, %s}: %s never uses %s" % (name, kind, lang, ", ".join(dead))
    for x in _compare_branches(source, target, src, dst, lang):
        yield x


MAX_COMBINATIONS = 3000


def _compare_branches(source, target, src, dst, lang):
    """Compare what is displayed for every combination of choices, so a value or tag that
    only one branch lost is found, however many plural forms the two languages have."""
    variables = {}
    for node in formats.icu_choices(src) + formats.icu_choices(dst):
        variables.setdefault((node[0], node[3]), set()).update(node[4])
    shown_somewhere = set(formats.icu_args(dst))
    cases, total = [], 1
    for (kind, name), selectors in variables.items():
        cases.append([(kind, name) + c for c in _cases(kind, selectors, lang)])
        total *= len(cases[-1])
    if total > MAX_COMBINATIONS:
        yield "FORMAT_NOT_CHECKED", "info", "%d combinations of choices are too many; tags, and values lost in a single branch, were not compared" % total
        return
    lost, tag_problems = {}, {}
    for combo in itertools.product(*cases):
        want = _displayed(src, {c[:2]: c[3] for c in combo})
        have = _displayed(dst, {c[:2]: c[2] for c in combo})
        plural = {c[1]: c for c in combo if c[0] != "select"}
        sources = [{c[:2]: c[3] for c in combo}, {c[:2]: c[3] if c[0] == "select" else ("other",) for c in combo}]
        problem = _tag_problem([_render(source, src, picks) for picks in (sources if plural else sources[:1])],
                               _render(target, dst, {c[:2]: c[2] for c in combo}))
        if problem:
            tag_problems.setdefault(problem, []).append(combo)
        for x in want - have:
            uses = [plural[x][4]] if x in plural else [c[4] for c in plural.values()] if formats.is_counter(x) else []
            if x in shown_somewhere and "single" not in uses:
                use = next((u for u in ("few", "zero-one") if u in uses), "often")
                lost.setdefault((x, use), []).append(combo)

    def where_of(combos, everywhere):
        when = []
        for i, options in enumerate(cases):
            hit = {c[i] for c in combos}
            if len(hit) < len(options):
                when.append("%s = %s" % (options[0][1], " or ".join("%s%s" % (o[2][0], o[5]) for o in options if o in hit)))
        return " when " + " and ".join(when) if when else everywhere
    for (code, severity, text), combos in tag_problems.items():
        yield code, severity, text + where_of(combos, "")
    for (x, use), combos in sorted(lost.items()):
        name = "{%s}" % x if ("plural", x) not in variables and ("selectordinal", x) not in variables else "# or {%s}" % x
        where = where_of(combos, " in every choice")
        if use == "often":
            yield "PLACEHOLDER_MISSING", "error", "lost %s%s" % (name, where)
        else:
            severity, text = formats.omitted(use, name)
            yield "NUMBER_OMITTED", severity, text + where


def _cases(kind, selectors, lang):
    """(selectors to try in the target, the same in the source, usage, note) for each situation worth comparing."""
    if kind == "select":
        return [((s,), (s,), "often", "") for s in sorted(selectors)]
    known = plurals.language(lang, "ordinal" if kind == "selectordinal" else "cardinal")
    rule = "ordinal" if kind == "selectordinal" else "cardinal"
    out = [((s, plurals.category(known, int(s[1:]), rule) if known else "other"), (s, "one" if s == "=1" else "other"), "single", "")
           for s in sorted(selectors) if s[0] == "="]
    if not known:
        return out + [((s,), (s,), "often" if s == "other" else "single", "") for s in sorted(selectors) if s[0] != "="]
    exact = {int(s[1:]) for s in selectors if s[0] == "="}
    for cat, ns in plurals.categories(known, rule).items():
        use = usage(ns)
        if ns and not set(ns) - exact:
            continue
        # only a single number maps onto the source's own special form; the rest compare with its general text
        source = ("=%d" % ns[0], "one" if ns[0] == 1 else cat) if use == "single" else ("one",) if use == "zero-one" else ("other",)
        out.append(((cat,), source, use, " (n = %s)" % describe(ns)))
    return out


def _render(text, nodes, picks):
    """The message text for one set of choices, placeholders left as written."""
    out = []
    for node in nodes:
        if node[0] in formats.LEAVES or node[0] == "arg":
            out.append(text[node[1]:node[2]])
        else:
            sel = next((s for s in picks[node[0], node[3]] if s in node[4]), "other")
            out.append(_render(text, node[4][sel], picks))
    return "".join(out)


def _displayed(nodes, picks, number=None):
    out = set()
    for node in nodes:
        if node[0] == "arg":
            out.add(node[3])
        elif node[0] in ("pound", "hash"):
            out.add(number)         # a misplaced '#' has its own finding
        elif node[0] not in formats.LEAVES:
            choices = node[4]
            sel = next((s for s in picks[node[0], node[3]] if s in choices), "other")
            out |= _displayed(choices[sel], picks, number if node[0] == "select" else node[3])
    return out


def check_json(source_path, target_path, report, opts, target=None):
    source, target = JsonFile(source_path), target or JsonFile(target_path)
    pair = JsonPair(source, target_path, target, opts)
    have = json_messages(target)
    add = lambda code, sev, line, key, msg: report.add(code, sev, target_path, line, key, msg)
    for line, code, path, msg in target.problems:
        add(code, "error", line, dotted(path), msg)
    for line, code, path, msg in source.problems:
        report.add(code, "error", source_path, line, dotted(path), msg)
    stats = Counter(messages=len(pair.expected))
    if not pair.known and (pair.groups or any(t and ", plural" in t for t, _ in pair.src.values())):
        add("PLURAL_LANGUAGE", "info", 1, "", "language %s; plural categories were not checked"
            % ("%r is not in CLDR" % pair.lang if pair.lang else "is unknown"))
    if pair.v3:
        add("FORMAT_NOT_CHECKED", "info", 1, "", "the source uses i18next v3 plurals (key_plural); plural completeness was not checked")
    lost_groups = {}
    group_size, group_line = Counter(), {}
    for path, want in pair.expected.items():
        if want.category:
            group_size[path[:-1] + (_SUFFIX.sub(r"\1\2", path[-1]),)] += 1
    for path, node in target.leaves.items():
        if isinstance(path[-1], str) and _SUFFIX.match(path[-1]):
            group_line.setdefault(path[:-1] + (_SUFFIX.sub(r"\1\2", path[-1]),), node.line)
    for path, want in pair.expected.items():
        text, cat, required = want.text, want.category, want.required
        if path not in have:
            if path in target.objects or path in source.leaves and any(path[:i] in target.leaves for i in range(1, len(path))):
                add("KEY_TYPE", "error", target.objects[path].line if path in target.objects else 1, dotted(path),
                    "is text in the source but has another structure here")
            elif not (isinstance(text, str) and text):
                continue
            elif cat:
                g = _SUFFIX.match(path[-1])
                lost_groups.setdefault(path[:-1] + (g.group(1) + (g.group(2) or ""),), []).append((cat, required))
            else:
                stats["missing"] += 1
                add("MISSING_KEY", "error", 1, dotted(path), "is not in this file")
            continue
        value, node = have[path]
        if text is None:
            continue
        if value is None and node.value is not None:
            add("KEY_TYPE", "error", node.line, dotted(path), "is text in the source but %s here" % json.dumps(node.value))
            continue
        if not value:
            if text:
                stats["untranslated"] += 1
                add("UNTRANSLATED", "warning", node.line, dotted(path), "is empty")
            continue
        stats["translated"] += 1
        for code, sev, msg in check_json_value(pair, want, value, opts):
            add(code, sev, node.line, dotted(path), msg)
        if source_path != target_path and same_as_source(text, value, pair.lang):
            add("SAME_AS_SOURCE", "info", node.line, dotted(path), "the translation is identical to the source")
    for base, cats in lost_groups.items():
        whole = len(cats) == group_size[base]
        needed = [c for c, req in cats if req]
        if whole and needed:
            stats["missing"] += 1
            add("MISSING_KEY", "error", 1, dotted(base), "plural key is not in this file (needs _%s)" % ", _".join(needed))
            continue
        ordinal = str(base[-1]).endswith("_ordinal")
        known = plurals.language(pair.lang, "ordinal" if ordinal else "cardinal")
        table = plurals.categories(known, "ordinal" if ordinal else "cardinal") if known else {}
        near = group_line.get(base, 1)
        if needed:
            add("PLURAL_MISSING", "error", near, dotted(base), "has no _%s for %s (n = %s)" % (
                ", _".join(needed), pair.lang, describe(table.get(needed[0], []))))
        rare = [c for c, req in cats if not req and c != "zero"]
        if rare:
            add("PLURAL_MISSING", "info", near, dotted(base), "has no _%s for %s, used only for decimals or very large numbers"
                % (", _".join(rare), pair.lang))
    for path, (value, node) in have.items():
        if path in pair.expected or pair.optional(path):
            continue
        m = _SUFFIX.match(path[-1]) if isinstance(path[-1], str) else None
        if m and (path[:-1], m.group(1), m.group(2) or "") in pair.groups:
            if pair.known:
                add("PLURAL_UNUSED", "info", node.line, dotted(path), "%s never uses the category '%s'" % (pair.lang, m.group(3)))
        elif not any(path[:i] in pair.expected for i in range(1, len(path))) and path not in source.objects:
            stats["extra"] += 1
            add("EXTRA_KEY", "warning", node.line, dotted(path), "is not in the source file")
    report.files.append(dict(stats, file=target_path, kind="json", language=pair.lang, format=pair.format, format_from=pair.reason))
    return pair, target
