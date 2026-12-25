"""Lossless readers for PO and JSON catalogs. Every entry remembers its exact place in the text, so an
edit replaces only that span and everything else is copied through unchanged."""
import codecs
import json
import os
import re
import tempfile
import unicodedata

MAX_BYTES = 50 * 1024 * 1024
MAX_DEPTH = 100
MAX_DIGITS = 500       # below any limit Python can have (640 or more, none before 3.9.14), so every version agrees


class CatalogError(Exception):
    """The file cannot be read at all."""


def read_bytes(path):
    try:
        if os.path.getsize(path) > MAX_BYTES:
            raise CatalogError("%s is larger than %d MB" % (path, MAX_BYTES // 2 ** 20))
        with open(path, "rb") as f:
            return f.read()
    except OSError as e:
        raise CatalogError("cannot read %s: %s" % (path, e.strerror or e))


def _parse_int(digits):
    if len(digits.lstrip("-")) > MAX_DIGITS:
        raise ValueError("number is too long")
    return int(digits)


# Use this for every JSON text from outside: converting a huge integer is slow, and only newer Pythons refuse it.
load_json = json.JSONDecoder(parse_int=_parse_int).decode


def write_atomic(path, data):
    folder = os.path.dirname(os.path.abspath(path))
    fd, tmp = tempfile.mkstemp(prefix=".po-guard-", dir=folder)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        if os.path.exists(path):
            os.chmod(tmp, os.stat(path).st_mode & 0o777)
        else:
            umask = os.umask(0)
            os.umask(umask)
            os.chmod(tmp, 0o666 & ~umask)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def splice(text, edits):
    """Apply non-overlapping (start, end, new) edits."""
    out, pos = [], 0
    for start, end, new in sorted(edits, key=lambda e: e[:2]):
        if start < pos:
            raise CatalogError("internal error: overlapping edits")
        out += [text[pos:start], new]
        pos = end
    return "".join(out) + text[pos:]


# ---------------------------------------------------------------- PO

_ESC = {"n": "\n", "t": "\t", "r": "\r", '"': '"', "\\": "\\", "a": "\a", "b": "\b", "f": "\f", "v": "\v"}
_ESC_RE = re.compile(r"(?:\\(?:x[0-9a-fA-F]+|[0-7]{1,3}))+|\\(.)", re.S)
_BYTE_RE = re.compile(r"\\(?:x([0-9a-fA-F]+)|([0-7]{1,3}))")
_SURROGATE = re.compile("[\ud800-\udfff]")
_UNESC = {v: "\\" + k for k, v in _ESC.items()}
_KEYWORD = re.compile(r'(msgctxt|msgid_plural|msgid|msgstr)(?:\[(\d{1,3})\])?[ \t]*(?=")')


def json_text(value, **kw):
    """json.dumps that keeps text readable but can always be encoded: a lone surrogate stays an escape."""
    return _SURROGATE.sub(lambda m: "\\u%04x" % ord(m.group()), json.dumps(value, **kw))


def po_escape(text):
    return re.sub(r'[\x00-\x1f"\\\x7f]', lambda m: _UNESC.get(m.group(), "\\%03o" % ord(m.group())), text)


class Entry:
    def __init__(self):
        self.ctxt = self.msgid = self.plural = None
        self.msgstr = {}
        self.flags = []
        self.comments = []        # translator and extracted comments, without '#'
        self.refs = []
        self.obsolete = False
        self.line = 0             # line of msgid
        self.start = self.end = None        # whole entry, comments included
        self.str_start = self.str_end = None
        self.body_start = None    # first msgctxt/msgid line
        self.flag_lines = []      # (start, end, text)
        self.prev_lines = []      # '#|' lines (start, end)
        self.previous = None      # previous msgid from '#| msgid'

    @property
    def fuzzy(self):
        return "fuzzy" in self.flags

    @property
    def is_header(self):
        return self.msgid == "" and self.ctxt is None and not self.obsolete

    @property
    def key(self):
        return (self.ctxt, self.msgid)

    def texts(self):
        return [self.msgstr[i] for i in sorted(self.msgstr)]

    @property
    def translated(self):
        return any(self.texts())


class PoFile:
    def __init__(self, path, data=None):
        self.path = path
        self.data = read_bytes(path) if data is None else data
        self.problems = []        # (line, code, message)
        self.charset = None
        self._decode()
        self.newline = "\r\n" if self.text.count("\r\n") * 2 > self.text.count("\n") else "\n"
        self.entries = []
        self._parse()
        self.header_entry = next((e for e in self.entries if e.is_header), None)
        self.header = {}
        if self.header_entry:
            for line in self.header_entry.msgstr.get(0, "").split("\n"):
                name, sep, value = line.partition(":")
                if sep:
                    self.header.setdefault(name.strip().lower(), value.strip())

    @property
    def is_template(self):
        return self.path.lower().endswith(".pot")

    @property
    def messages(self):
        return [e for e in self.entries if not e.obsolete and not e.is_header and e.msgid is not None]

    def _decode(self):
        data = self.data
        self.bom = b""
        if data[:3] == codecs.BOM_UTF8:
            self.bom, data = data[:3], data[3:]
        elif data[:2] in (codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE):
            raise CatalogError("%s is UTF-16; gettext needs an ASCII-compatible charset such as UTF-8" % self.path)
        m = re.search(rb'"Content-Type:[^"]*?charset=([^\s"\\;]+)', data, re.I)
        self.charset = m.group(1).decode("ascii", "replace") if m else None
        codec = "utf-8"
        if self.charset and self.charset.upper() != "CHARSET":
            try:
                codec = codecs.lookup(self.charset).name
                b"msgid".decode(codec).encode(codec)
                if codecs.lookup(codec)._is_text_encoding is False or b"msgid".decode(codec) != "msgid":
                    raise LookupError
            except (LookupError, UnicodeError, AttributeError):
                self.problems.append((1, "HEADER_CHARSET", "unknown charset %r; read as UTF-8" % self.charset))
                codec = "utf-8"
        self.codec = codec
        self.lossless = True
        try:
            self.text = data.decode(codec)
            self.lossless = self.text.encode(codec) == data
        except UnicodeError as e:
            self.lossless = False
            self.text = data.decode(codec, "replace")
            line = data[:getattr(e, "start", 0)].count(b"\n") + 1
            self.problems.append((line, "BAD_ENCODING", "bytes are not valid %s" % (self.charset or "UTF-8")))

    def encode(self, text):
        return self.bom + text.encode(self.codec)

    def _string(self, raw, line):
        raw = raw.strip(" \t\r\f\v")
        end = 1
        while end < len(raw) and raw[end] != '"':
            end += 2 if raw[end] == "\\" else 1
        if len(raw) < 2 or raw[0] != '"' or end >= len(raw):
            self.problems.append((line, "PO_SYNTAX", "string is not closed with a double quote"))
            body = raw[1:]
        else:
            body = raw[1:end]
            if raw[end + 1:].strip():
                self.problems.append((line, "PO_SYNTAX", 'text after the closing quote; write \\" for a quote inside a string'))

        def sub(m):
            s = m.group(1)
            if s is None:           # numeric escapes are bytes in the file's charset
                raw_bytes = bytes(int(h[-2:], 16) if h else int(o, 8) & 255 for h, o in _BYTE_RE.findall(m.group()))
                try:
                    return raw_bytes.decode(self.codec)
                except UnicodeError:
                    self.problems.append((line, "BAD_ENCODING", "escaped bytes %s are not valid %s" % (m.group()[:40], self.charset or "UTF-8")))
                    return raw_bytes.decode("latin-1")
            if s in _ESC:
                return _ESC[s]
            self.problems.append((line, "PO_SYNTAX", "invalid escape \\%s" % s))
            return m.group()
        return _ESC_RE.sub(sub, body)

    def _parse(self):
        cur, field, stage = None, None, 0
        pos = 0
        more = []           # continuation lines of the current string, joined once

        def flush():
            if more:
                text = "".join(more)
                del more[:]
                if field in ("ctxt", "msgid", "plural"):
                    setattr(cur, field, getattr(cur, field) + text)
                else:
                    cur.msgstr[field] += text

        def finish():
            if cur is None:
                return
            if cur.msgid is None:
                if stage:
                    self.problems.append((cur.line, "PO_SYNTAX", "entry has no msgid"))
                return
            if not cur.msgstr:
                self.problems.append((cur.line, "PO_SYNTAX", "entry has no msgstr"))
            self.entries.append(cur)

        # Only '\n' ends a line. str.splitlines() would also split on U+2028, form feed and others.
        for number, raw in enumerate(re.findall(r"[^\n]*\n|[^\n]+", self.text), 1):
            start, pos = pos, pos + len(raw)
            line = raw.strip(" \t\r\n\f\v")
            if not line:
                continue
            if not line.startswith('"') and not line.startswith("#~"):
                flush()
            body, obsolete = line, False
            if line.startswith("#~"):
                body, obsolete = line[2:].strip(), True
                if body.startswith(("|", "#")) or not body:
                    line, body = "#" + body.lstrip("#"), ""
            if line.startswith("#") and not (obsolete and body):
                if cur is None or stage == 3:
                    finish()
                    cur, stage = Entry(), 0
                    cur.start = start
                    cur.line = number
                field = None
                kind = line[1:2]
                if kind in (",", "="):
                    cur.flags += [f.strip() for f in line[2:].split(",") if f.strip()]
                    cur.flag_lines.append((start, pos, raw))
                elif kind == ":":
                    cur.refs += line[2:].split()
                elif kind == "|":
                    cur.prev_lines.append((start, pos))
                    m = re.match(r'#\|\s*(msgid\s+)?(".*")', line)
                    if m and (m.group(1) or cur.previous is not None):
                        saved = len(self.problems)
                        cur.previous = (cur.previous or "") + self._string(m.group(2), number)
                        del self.problems[saved:]
                    elif m is None:
                        pass
                elif line[1:].strip(" ."):
                    cur.comments.append(line[2:].strip() if kind == "." else line[1:].strip())
                cur.end = pos
                continue
            m = _KEYWORD.match(body)
            if m:
                flush()
                word, index = m.group(1), m.group(2)
                begins = word == "msgctxt" or (word == "msgid" and not (stage == 1 and cur.msgid is None))
                if cur is None or (begins and stage):
                    finish()
                    cur, stage = Entry(), 0
                    cur.start, cur.line = start, number
                if cur.body_start is None:
                    cur.body_start = start
                cur.obsolete = obsolete
                value = self._string(body[m.end():], number)
                if word == "msgctxt":
                    cur.ctxt, stage, field = value, 1, "ctxt"
                    cur.line = number
                elif word == "msgid":
                    cur.msgid, stage, field = value, 2, "msgid"
                    cur.line = number
                elif word == "msgid_plural":
                    if stage != 2:
                        self.problems.append((number, "PO_SYNTAX", "msgid_plural without msgid"))
                    cur.plural, stage, field = value, max(stage, 2), "plural"
                else:
                    if cur.msgid is None:
                        self.problems.append((number, "PO_SYNTAX", "msgstr without msgid"))
                    i = int(index or 0)
                    if i in cur.msgstr:
                        self.problems.append((number, "PO_SYNTAX", "msgstr given twice in one entry"))
                    if cur.msgid is not None and (index is None) != (cur.plural is None):
                        self.problems.append((number, "PO_SYNTAX", "msgstr[N] is used only with msgid_plural, and msgid_plural only with it"))
                    cur.msgstr[i], stage, field = value, 3, i
                    if cur.str_start is None:
                        cur.str_start = start
                    cur.str_end = pos
                cur.end = pos
            elif body.startswith('"') and cur is not None and field is not None:
                value = self._string(body, number)
                more.append(value)
                if field not in ("ctxt", "msgid", "plural"):
                    cur.str_end = pos
                cur.end = pos
            else:
                self.problems.append((number, "PO_SYNTAX", "cannot understand this line: %s" % body[:60]))
        flush()
        finish()

    # ------------------------------------------------------------ writing

    def _wraps(self):
        """Follow the file: msgcat --no-wrap style files keep one long line."""
        return max((len(m) for m in re.findall(r'^(?:msg\S+ )?"[^\n]*', self.text, re.M)), default=0) <= 100

    def format_msgstr(self, values, plural):
        lines, wrap = [], self._wraps()
        for i, value in enumerate(values):
            word = "msgstr[%d]" % i if plural else "msgstr"
            esc = po_escape(value)
            inner = re.search(r"\n(?!$)", value)
            if not inner and (not wrap or _width(esc) + len(word) + 3 <= 79):
                lines.append('%s "%s"' % (word, esc))
                continue
            lines.append(word + ' ""')
            for part in re.findall(r"[^\n]*\n|[^\n]+", value):
                lines += ['"%s"' % c for c in (_wrap(po_escape(part)) if wrap else [po_escape(part)])]
        return "".join(line + self.newline for line in lines)

    def edits_for(self, entry, values, fuzzy=False):
        """Edits that set msgstr and the fuzzy flag of one entry and touch nothing else."""
        new = self.format_msgstr(values, entry.plural is not None)
        if not self.text[:entry.str_end].endswith("\n"):
            new = new[:-len(self.newline)]      # the file had no final newline; keep it that way
        edits = [(entry.str_start, entry.str_end, new)]
        edits += [(s, e, "") for s, e in entry.prev_lines]
        if entry.fuzzy and not fuzzy:
            for start, end, raw in entry.flag_lines:
                mark = re.match(r"\s*#[,=]", raw).group()
                flags = [f.strip() for f in raw.strip()[2:].split(",")]
                if "fuzzy" in flags:
                    flags = [f for f in flags if f and f != "fuzzy"]
                    eol = raw[len(raw.rstrip("\r\n")):]
                    edits.append((start, end, "%s %s%s" % (mark, ", ".join(flags), eol) if flags else ""))
        elif fuzzy and not entry.fuzzy:
            if entry.flag_lines:
                start, end, raw = entry.flag_lines[0]
                at = start + raw.index("#") + 2
                edits.append((at, at, " fuzzy,"))
            else:
                at = entry.prev_lines[0][0] if entry.prev_lines else entry.body_start
                if entry.prev_lines:
                    s, e = entry.prev_lines[0]
                    edits.remove((s, e, ""))
                    edits.append((s, e, "#, fuzzy" + self.newline))
                else:
                    edits.append((at, at, "#, fuzzy" + self.newline))
        return edits


def _width(text):
    return sum(2 if unicodedata.east_asian_width(c) in "WF" else 0 if unicodedata.combining(c) else 1 for c in text)


def _wrap(esc, limit=77):
    """Break at spaces (or between wide characters) without splitting an escape sequence."""
    units = re.findall(r"\\(?:[0-7]{3}|.)|.", esc, re.S)
    out, line, width, brk = [], [], 0, 0
    for u in units:
        w = 2 if u[0] == "\\" and len(u) == 2 else _width(u)
        if width + w > limit and brk:
            out.append("".join(line[:brk]))
            line = line[brk:]
            width, brk = _width("".join(line)), 0
        line.append(u)
        width += w
        if u == " " or (len(u) == 1 and unicodedata.east_asian_width(u) == "W"):
            brk = len(line)
    out.append("".join(line))
    return [x for x in out if x]


# ---------------------------------------------------------------- JSON

_WS = re.compile(r"[ \t\r\n]*")
_NUM = re.compile(r"-?(?:0|[1-9]\d*)(?:\.\d+)?(?:[eE][-+]?\d+)?|true|false|null")
_STR = re.compile(r'"(?:[^"\\\x00-\x1f]|\\(?:["\\/bfnrt]|u[0-9a-fA-F]{4}))*"')


def _indent_before(text, pos):
    start = pos
    while start and text[start - 1] in " \t":
        start -= 1
    return text[start:pos]


class Node:
    __slots__ = ("kind", "start", "end", "value", "line")

    def __init__(self, kind, start, end, value, line):
        self.kind, self.start, self.end, self.value, self.line = kind, start, end, value, line


class JsonFile:
    """A JSON locale file: self.leaves maps a path tuple to a scalar node."""

    def __init__(self, path, data=None):
        self.path = path
        self.data = read_bytes(path) if data is None else data
        self.bom = codecs.BOM_UTF8 if self.data.startswith(codecs.BOM_UTF8) else b""
        try:
            self.text = self.data[len(self.bom):].decode("utf-8")
        except UnicodeError:
            raise CatalogError("%s is not valid UTF-8, which JSON requires" % path)
        self.problems = []
        self.leaves, self.objects = {}, {}
        self._breaks = [m.start() for m in re.finditer("\n", self.text)]
        pos = _WS.match(self.text, 0).end()
        self.root = self._value(pos, (), 0)
        if _WS.match(self.text, self.root.end).end() != len(self.text):
            self._fail(self.root.end, "text after the end of the document")
        if self.root.kind != "object":
            raise CatalogError("%s: a locale file must be a JSON object" % path)
        self.newline = "\r\n" if "\r\n" in self.text else "\n"
        self.ascii = bool(re.search(r"\\u[0-9a-fA-F]{4}", self.text)) and self.text.isascii()

    def encode(self, text):
        return self.bom + text.encode("utf-8")

    def line(self, pos):
        import bisect
        return bisect.bisect_left(self._breaks, pos) + 1

    def _fail(self, pos, why):
        raise CatalogError("%s line %d: invalid JSON: %s" % (self.path, self.line(pos), why))

    def _value(self, pos, path, depth):
        t = self.text
        if depth > MAX_DEPTH:
            self._fail(pos, "nested too deeply")
        c = t[pos:pos + 1]
        line = self.line(pos)
        if c == '"':
            m = _STR.match(t, pos)
            if not m:
                self._fail(pos, "bad string")
            node = Node("string", pos, m.end(), json.loads(m.group()), line)
            self.leaves[path] = node
            return node
        if c in ("{", "["):
            is_obj = c == "{"
            close = "}" if is_obj else "]"
            node = Node("object" if is_obj else "array", pos, None, [], line)
            self.objects[path] = node
            seen, latest = {}, {}
            pos = _WS.match(t, pos + 1).end()
            while t[pos:pos + 1] != close:
                if node.value:
                    if t[pos:pos + 1] != ",":
                        self._fail(pos, "expected ',' or '%s'" % close)
                    pos = _WS.match(t, pos + 1).end()
                key, key_start = len(node.value), pos
                if is_obj:
                    m = _STR.match(t, pos)
                    if not m:
                        self._fail(pos, "expected a double-quoted key (comments and trailing commas are not JSON)")
                    key = json.loads(m.group())
                    if key in seen:
                        self.problems.append((self.line(pos), "DUPLICATE_KEY", path + (key,),
                                              "key is also on line %d; only the last one is used" % seen[key]))
                        self._forget(path + (key,), latest[key])
                    seen[key] = self.line(pos)
                    pos = _WS.match(t, m.end()).end()
                    if t[pos:pos + 1] != ":":
                        self._fail(pos, "expected ':'")
                    pos = _WS.match(t, pos + 1).end()
                child = self._value(pos, path + (key,), depth + 1)
                node.value.append((key, key_start, child))
                latest[key] = child
                pos = _WS.match(t, child.end).end()
            node.end = pos + 1
            return node
        m = _NUM.match(t, pos)
        if not m:
            self._fail(pos, "unexpected %r" % t[pos:pos + 10])
        try:
            number = load_json(m.group())
        except ValueError:
            self._fail(pos, "number is too long")
        node = Node("scalar", pos, m.end(), number, line)
        self.leaves[path] = node
        return node

    def _forget(self, path, node):
        self.leaves.pop(path, None)
        self.objects.pop(path, None)
        for key, _, child in node.value if node.kind in ("object", "array") else ():
            self._forget(path + (key,), child)

    def dump(self, value):
        return json_text(value, ensure_ascii=self.ascii)

    def insert_edit(self, path, items, order):
        """One edit adding {key: string} items to the object at path.

        order is the preferred key order: new keys go after the nearest earlier key that exists."""
        node = self.objects[path]
        t = self.text
        members = {k: (s, n) for k, s, n in node.value}
        by_anchor = {}
        placed = dict((k, k) for k in members)
        previous = None
        for key in order:
            if key in items:
                by_anchor.setdefault(previous, []).append(key)
            elif key in placed:
                previous = key
        multi = "\n" in t[node.start:node.end] or not node.value and len(path) == 0
        if node.value:
            first = node.value[0][1]
            indent = _indent_before(t, first) if multi else ""
        else:
            indent = "  " * (len(path) + 1)
        sep = self.newline + indent if multi else " "
        edits = []
        for anchor, keys in by_anchor.items():
            text = [self.dump(k) + ": " + self._block(items[k], indent, multi) for k in keys]
            if anchor is not None:
                end = members[anchor][1].end
                edits.append((end, end, "".join("," + sep + x for x in text)))
            elif node.value:
                edits.append((first, first, "".join(x + "," + sep for x in text)))
            else:
                body = ("," + sep).join(text)
                tail = self.newline + "  " * len(path) if multi else ""
                edits.append((node.start + 1, node.end - 1, (sep if multi else "") + body + tail))
        return edits

    def _block(self, value, indent, multi):
        if isinstance(value, str) or not multi:
            return self.dump(value)
        first = self.root.value[0][1] if self.root.value else 0
        step = _indent_before(self.text, first) or "  "
        text = json_text(value, ensure_ascii=self.ascii, indent=step)
        return text.replace("\n", self.newline + indent)
