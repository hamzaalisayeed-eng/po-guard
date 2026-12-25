#!/usr/bin/env python3
"""po-guard: find and repair translation files that break software. Run with --help."""
import argparse
import csv
import difflib
import glob
import hashlib
import io
import json
import os
import re
import struct
import sys
from collections import Counter

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))      # python -I leaves it out

import pog_checks as checks
import pog_formats as formats
import pog_plurals as plurals
from pog_catalog import MAX_BYTES, CatalogError, JsonFile, PoFile, json_text, load_json, read_bytes, splice, write_atomic

VERSION = "1.0.1"
TIPS = """po-guard tips
- Give the source file for JSON: check --source locales/en.json locales/*.json
- For vue-i18n, Drupal or unflagged PHP strings say so: --format brace | drupal | php
- export writes only the strings needing work; merge shows what would change and writes only with --write or -o
- po-guard checks what a machine can check. A fluent reader should still read new translations; merge --fuzzy marks them"""


class Usage(Exception):
    pass


def clean(text, limit=0):
    """Catalog text for the terminal: one line, no control or bidi characters."""
    text = text.replace("\n", "\\n").replace("\t", "\\t")
    text = "".join(c if c.isprintable() and c not in "\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069" else "?" for c in text)
    return text[:limit - 3] + "..." if limit and len(text) > limit else text


def out_json(data):
    print(json.dumps(data, ensure_ascii=False, indent=1))


def is_po(path):
    return path.lower().endswith((".po", ".pot"))


def expand(paths):
    files = []
    for p in paths:
        if os.path.isdir(p):
            for root, dirs, names in os.walk(p):
                dirs[:] = sorted(d for d in dirs if d not in ("node_modules", ".git", ".venv", "venv"))
                files += [os.path.join(root, n) for n in sorted(names) if is_po(n) or n.lower().endswith(".json")]
        elif os.path.exists(p):
            files.append(p)
        else:
            hits = sorted(glob.glob(p, recursive=True))
            if not hits:
                raise Usage("no such file: %s" % p)
            files += [h for h in hits if os.path.isfile(h)]
    return list(dict.fromkeys(files))


def same_file(a, b):
    return os.path.normcase(os.path.abspath(a)) == os.path.normcase(os.path.abspath(b))


def options(args):
    return checks.Options(fmt=getattr(args, "format", None), lang=getattr(args, "lang", None),
                          accel=getattr(args, "accel", None), max_ratio=getattr(args, "max_ratio", None),
                          use_fuzzy=getattr(args, "use_fuzzy", False))


# ---------------------------------------------------------------- check

def plural(n, word):
    return "%d %s%s" % (n, word, "" if n == 1 else "s")


def print_report(report, limit):
    used = []
    files = report.files
    if len(files) > 20 and limit:
        broken = {f["file"] for f in report.findings if f["severity"] == "error"}
        print("%d files checked: %s, %s, %s. Files with errors:" % (len(files), plural(report.count("error"), "error"),
              plural(report.count("warning"), "warning"), plural(report.count("info"), "note")))
        files = [i for i in files if i["file"] in broken]
        if len(files) > 20:
            files = files[:20]
            print("(first 20 of %d)" % len(broken))
    counts = {}
    for f in report.findings:
        counts.setdefault(f["file"], Counter())[f["severity"]] += 1
    for info in files:
        n = counts.get(info["file"], Counter())
        print("%s  [%s, %s]" % (info["file"], info["language"] or "language unknown", info["format"]))
        done = info.get("translated", 0)
        print("  %s, %d translated%s; %s, %s, %s" % (
            plural(info["messages"], "message"), done, "".join(", %d %s" % (info[k], k) for k in ("fuzzy", "untranslated", "missing", "extra") if info.get(k)),
            plural(n["error"], "error"), plural(n["warning"], "warning"), plural(n["info"], "note")))
        if info.get("format_from") and info["format_from"] != "--format":
            print("  placeholder format: %s (%s)" % (info["format"], info["format_from"]))
    order = {s: i for i, s in enumerate(checks.SEVERITIES)}
    shown, hidden, per_code = 0, Counter(), Counter()
    for f in sorted(report.findings, key=lambda f: order[f["severity"]]):
        per_code[(f["file"], f["code"])] += 1
        if limit and (shown >= limit or per_code[(f["file"], f["code"])] > (3 if f["severity"] == "info" else 10)):
            hidden[(f["severity"], f["code"])] += 1
            continue
        shown += 1
        if f["code"] not in used:
            used.append(f["code"])
        print("%s:%d: %s %s: %s%s" % (f["file"], f["line"], f["severity"], f["code"],
                                      "[%s] " % clean(f["key"], 60) if f["key"] else "", clean(f["message"])))
    if hidden:
        print("not shown: " + ", ".join("%d %s %s" % (n, s, c) for (s, c), n in hidden.items()) + " (--max 0 shows all)")
    if used:
        print("\nWhat to do:")
        for code in used:
            print("  %s: %s %s" % (code, *checks.CODES[code]))


def cmd_check(args):
    report, opts = checks.Report(), options(args)
    unreadable = []
    if opts.lang and not plurals.language(opts.lang):
        print("note: %r is not a CLDR language; plural rules are not checked" % opts.lang, file=sys.stderr)
    pairs = []
    if args.source and os.path.isdir(args.source):
        for target in args.files:
            if not os.path.isdir(target):
                raise Usage("--source is a folder, so give target folders too")
            for src in expand([args.source]):
                if src.lower().endswith(".json"):
                    dst = os.path.join(target, os.path.relpath(src, args.source))
                    if os.path.exists(dst):
                        pairs.append((src, dst))
                    else:
                        report.add("MISSING_KEY", "error", dst, 1, "", "the whole file is missing")
                        report.files.append({"file": dst, "kind": "json", "language": opts.lang or checks.language_from_path(dst),
                                             "messages": 0, "format": "missing file"})
    else:
        files = expand(args.files)
        if not files:
            raise Usage("no .po, .pot or .json files found")
        for f in files:
            if is_po(f):
                pairs.append((None, f))
            elif not args.source:
                raise Usage("%s: JSON files need --source <source-language file>" % f)
            elif not same_file(f, args.source):
                pairs.append((args.source, f))
        if not pairs:
            pairs.append((args.source, args.source))
    for src, dst in pairs:
        try:
            if src is None:
                checks.check_po(dst, report, opts)
            else:
                checks.check_json(src, dst, report, opts)
        except CatalogError as e:
            unreadable.append(str(e))
    if args.json:
        out_json({"files": report.files, "unreadable": unreadable, "findings": [
            dict(f, why=checks.CODES[f["code"]][0], fix=checks.CODES[f["code"]][1]) for f in report.findings]})
    else:
        print_report(report, args.max)
        for u in unreadable:
            print("NOT CHECKED: %s" % u)
        if not unreadable and not report.findings:
            print("No findings. This covers structure only, not whether the wording is right.")
    if unreadable:
        return 2
    return int(bool(report.count("error") or args.strict and report.count("warning")))


# ---------------------------------------------------------------- diff

def similar(old, new):
    """Pair strings that were probably edited, best matches first. None when there are too many to compare."""
    if len(old) * len(new) > 40000 or sum(len(x[1]) for x in old) * sum(len(x[1]) for x in new) > 10 ** 8:
        return None
    scored = []
    for a in old:
        sm = difflib.SequenceMatcher(None, "", a[1], autojunk=False)
        for b in new:
            sm.set_seq1(b[1])
            if a[0] == b[0] and sm.real_quick_ratio() >= 0.6 and sm.quick_ratio() >= 0.6:
                r = sm.ratio()
                if r >= 0.6:
                    scored.append((r, a, b))
    out, seen = [], set()
    for r, a, b in sorted(scored, key=lambda x: -x[0]):
        if ("o", a) not in seen and ("n", b) not in seen:
            seen |= {("o", a), ("n", b)}
            out.append((a, b, round(r, 2)))
    return out


def cmd_diff(args):
    if is_po(args.source) != is_po(args.target):
        raise Usage("both files must be the same kind")
    result = {"source": args.source, "target": args.target, "missing": [], "stale": [], "changed": []}
    if is_po(args.source):
        src, dst = PoFile(args.source), PoFile(args.target)
        for po in (src, dst):
            for line, code, msg in po.problems:
                raise CatalogError("%s:%d: %s: %s (fix this first)" % (po.path, line, code, msg))
        a, b = {e.key: e for e in src.messages}, {e.key: e for e in dst.messages}
        new = [(k[0] or "", k[1]) for k in a if k not in b]
        old = [(k[0] or "", k[1]) for k in b if k not in a]
        pairs = similar(old, new)
        if pairs is None:
            pairs = []
            result["note"] = "too many differences to pair up edited strings; they are listed as missing and stale"
        for o, n, r in pairs:
            result["changed"].append({"context": o[0], "old": o[1], "new": n[1], "similarity": r})
        gone, come = {p[0] for p in pairs}, {p[1] for p in pairs}
        result["missing"] = [checks.po_key(a[k]) for k in a if k not in b and (k[0] or "", k[1]) not in come]
        result["stale"] = [checks.po_key(b[k]) for k in b if k not in a and (k[0] or "", k[1]) not in gone]
        for k in a:
            if k in b and a[k].plural != b[k].plural:
                result["changed"].append({"context": k[0] or "", "old": b[k].plural or "(no plural)", "new": a[k].plural or "(no plural)",
                                          "similarity": 1.0})
        advice = "Update the catalog from the template first: msgmerge, pybabel update, manage.py makemessages or wp i18n update-po."
    else:
        report = checks.Report()
        pair, target = checks.check_json(args.source, args.target, report, options(args))
        result["missing"] = [f["key"] for f in report.findings if f["code"] in ("MISSING_KEY", "PLURAL_MISSING") and f["severity"] == "error"]
        result["stale"] = [f["key"] for f in report.findings if f["code"] == "EXTRA_KEY"]
        if args.old_source:
            result["changed"] = [{"key": checks.dotted(p), "old": o, "new": n} for p, o, n in changed_source(args.old_source, pair, target)]
        advice = "Run export, translate the batch, then merge." if args.old_source else \
            "Edited source texts are only found with --old-source <earlier version of the source file>."
    if args.json:
        out_json(result)
    else:
        for name in ("missing", "stale", "changed"):
            print("%s: %d" % (name, len(result[name])))
            for x in result[name][:args.max or None]:
                if isinstance(x, dict):
                    print("  - %s\n    + %s" % (clean((x.get("key", "") + ": " if "key" in x else "") + str(x["old"]), 150), clean(str(x["new"]), 150)))
                else:
                    print("  " + clean(x, 150))
            if args.max and len(result[name]) > args.max:
                print("  ... %d more (--max 0 shows all)" % (len(result[name]) - args.max))
        if "note" in result:
            print("note: " + result["note"])
        print(advice)
    return int(any(result[k] for k in ("missing", "stale", "changed")))


def changed_source(old_path, pair, target):
    old = checks.JsonPair(JsonFile(old_path), target.path, target, checks.Options(fmt=pair.format, lang=pair.lang)).expected
    return [(p, old[p].text, v.text) for p, v in pair.expected.items()
            if p in old and v.text and old[p].text != v.text and p in target.leaves]


# ---------------------------------------------------------------- export / merge

def digest(*parts):
    return hashlib.sha256("\x1f".join("\x00" if p is None else str(p) for p in parts).encode("utf-8", "surrogatepass")).hexdigest()[:10]


def json_id(path, want):
    return digest(json.dumps(path), want.text, want.general)


def identity(path, language):
    """Which catalog a batch belongs to. The full path is only stored hashed, since batches get shared."""
    full = os.path.realpath(path)
    home = os.path.join(os.path.realpath(os.path.expanduser("~")), "")
    shown = full[len(home):] if os.path.normcase(full).startswith(os.path.normcase(home)) else full
    return {"id": digest(os.path.normcase(full)), "name": "/".join(shown.replace("\\", "/").split("/")[-4:]), "language": language}


def own_language(path, po=None):
    return (po.header.get("language") if po else None) or checks.language_from_path(path)


def same_language(a, b):
    norm = lambda x: re.sub(r"[-_@.]+", "_", x or "").lower()
    return norm(a) == norm(b)


def keep_list(styles, *texts):
    out = []
    for style in styles:
        for t in texts:
            try:
                args, spans = formats.parse(style, t or "", strict=True)
            except formats.FormatError:
                continue
            for s in ([t[a:b] for a, b, _ in spans] if spans is not None else [formats.show(style, k) for k in args]):
                if s not in out:
                    out.append(s)
    return out


def po_work(po, opts, include):
    """Entries needing work: [(id, entry, reason)], and counts of what was skipped and why."""
    forms, _ = checks.load_plural_forms(po)
    lang = opts.lang or po.header.get("language") or checks.language_from_path(po.path)
    dup = Counter(e.key for e in po.messages)
    work, skipped = [], Counter()
    for e in po.messages:
        why = None
        if not e.translated:
            why = "untranslated"
        elif e.fuzzy:
            why = "fuzzy"
        else:
            bad = ["%s: %s" % (c, m) for c, s, m in checks.check_entry(e, e.texts(), forms, opts, lang) if s == "error" or c.startswith("PLACEHOLDER") and s == "warning"]
            if bad:
                why = "broken: " + "; ".join(bad)
        if not why or why.split(":")[0] not in include:
            continue
        if dup[e.key] > 1:
            skipped["duplicate entries (fix by hand)"] += 1
        elif e.plural is not None and not forms:
            skipped["plural entries (no usable Plural-Forms header)"] += 1
        else:
            work.append((digest(e.ctxt, e.msgid, e.plural), e, why))
    return work, skipped, forms, lang


def json_work(pair, target, opts, include, old_source=None):
    have = checks.json_messages(target)
    changed = {p for p, _, _ in changed_source(old_source, pair, target)} if old_source else set()
    work, skipped = [], Counter()
    for path, want in pair.expected.items():
        if not want.text:
            continue
        why = None
        if path not in have or not have[path][0]:
            why = "untranslated"
            if path in target.objects or path in have and have[path][1].value not in (None, ""):
                skipped["keys with a different structure (fix by hand)"] += 1
                continue
            if path not in have and (not all(isinstance(p, str) for p in path) or any(path[:i] in target.leaves for i in range(1, len(path)))
                                     or any(path[:i] in target.objects and target.objects[path[:i]].kind == "array" for i in range(len(path)))):
                skipped["missing list items (add by hand)"] += 1
                continue
        elif path in changed:
            why = "changed: the source text was edited after this was translated"
        else:
            bad = ["%s: %s" % (c, m) for c, s, m in checks.check_json_value(pair, want, have[path][0], opts)
                   if s == "error" or c.startswith("PLACEHOLDER") and s == "warning"]
            if bad:
                why = "broken: " + "; ".join(bad)
        if why and why.split(":")[0] in include:
            work.append((json_id(path, want), path, why))
    return work, skipped


def cmd_export(args):
    opts = options(args)
    include = set(args.include.split(","))
    if include - {"untranslated", "fuzzy", "broken", "changed"}:
        raise Usage("--include takes untranslated, fuzzy, broken, changed")
    items = []
    batch = {"po_guard_batch": 1, "file": os.path.basename(args.target)}
    if is_po(args.target):
        po = PoFile(args.target)
        refuse_damaged(po)
        if po.is_template:
            raise Usage("export needs a language catalog (.po), not a template; create it with msginit or your framework first")
        work, skipped, forms, lang = po_work(po, opts, include)
        batch["language"] = lang
        batch["catalog"] = identity(args.target, own_language(args.target, po))
        if forms:
            batch["plural_forms"] = {str(i): "n = " + checks.describe(forms.samples(i)) for i in range(forms.nplurals)}
        for ident, e, why in work:
            styles = checks.entry_formats(e, opts)[0]
            item = {"id": ident, "why": why}
            if e.ctxt is not None:
                item["context"] = e.ctxt
            if e.comments:
                item["notes"] = " ".join(e.comments)[:600]
            if e.refs:
                item["used_in"] = " ".join(e.refs[:2])
            if e.previous and e.previous != e.msgid:
                item["previous_source"] = e.previous
            item["source"] = e.msgid
            if e.plural is not None:
                item["source_plural"] = e.plural
            keep = keep_list(styles, e.msgid, e.plural)
            if keep:
                item["keep"] = keep
            current = e.texts() if e.plural is not None else e.msgstr.get(0, "")
            if e.translated:
                item["current"] = current
            item["was"] = digest(*e.texts())
            item["translation"] = [""] * forms.nplurals if e.plural is not None else ""
            items.append(item)
    else:
        if not args.source:
            raise Usage("JSON files need --source <source-language file>")
        target = JsonFile(args.target)
        pair = checks.JsonPair(JsonFile(args.source), args.target, target, opts)
        work, skipped = json_work(pair, target, opts, include, args.old_source)
        batch["language"], batch["format"] = pair.lang, pair.format
        batch["catalog"] = identity(args.target, own_language(args.target))
        if pair.known:
            batch["plural_categories"] = {c: "n = " + checks.describe(ns) for c, ns in plurals.categories(pair.known).items()}
        notes = {p[:-1]: n.value for p, n in pair.source.leaves.items() if p[-1:] == ("description",)}
        for ident, path, why in work:
            want = pair.expected[path]
            item = {"id": ident, "why": why, "key": checks.dotted(path)}
            if isinstance(notes.get(path[:-1]), str) and path[-1] == "defaultMessage":
                item["notes"] = notes[path[:-1]][:600]
            if want.category:
                item["plural_category"] = want.category
            item["source"] = want.text
            if want.general != want.text:
                item["source_other"] = want.general
            keep = keep_list([pair.format], want.text, want.general)
            if keep:
                item["keep"] = keep
            now = target.leaves[path].value if path in target.leaves else None
            if now:
                item["current"] = now
            item["was"] = digest(now or "")
            item["translation"] = ""
            items.append(item)
    total = len(items)
    items = items[:args.limit] if args.limit else items
    batch["left_after_this_batch"] = total - len(items)
    head = json_text(batch, ensure_ascii=False, indent=1)[:-2]
    text = head + ',\n "items": [\n' + ",\n".join("  " + json_text(i, ensure_ascii=False) for i in items) + "\n ]\n}\n"
    if args.output:
        if any(same_file(args.output, p) for p in (args.target, args.source) if p):
            raise Usage("-o would overwrite an input file")
        if os.path.exists(args.output) and not args.overwrite:
            raise Usage("%s exists and may hold translations; choose another name or pass --overwrite" % args.output)
        write_atomic(args.output, text.encode("utf-8"))
        print("%d of %d strings needing work written to %s" % (len(items), total, args.output))
    else:
        sys.stdout.write(text)
    for reason, n in skipped.items():
        print("skipped %d %s" % (n, reason), file=sys.stderr)
    return 0


def refuse_damaged(po):
    if po.problems or not po.lossless:
        line, code, msg = po.problems[0] if po.problems else (1, "BAD_ENCODING", "bytes do not survive a round trip")
        raise CatalogError("%s:%d: %s: %s (fix this first; a damaged file cannot be edited safely)" % (po.path, line, code, msg))


def load_batch(path):
    try:
        batch = load_json(read_bytes(path).decode("utf-8-sig"))
        items = batch["items"]
        if batch.get("po_guard_batch") != 1 or not isinstance(items, list) or not all(isinstance(i, dict) and isinstance(i.get("id"), str) for i in items):
            raise KeyError
    except (ValueError, RecursionError) as e:
        raise CatalogError("%s is not valid JSON: %s" % (path, e))
    except (KeyError, TypeError, AttributeError):
        raise CatalogError("%s is not a po-guard batch" % path)
    return batch, items


SERIOUS = ("PLACEHOLDER_MISSING", "PLACEHOLDER_EXTRA", "PLACEHOLDER_ORDER", "PLACEHOLDER_SYNTAX", "ICU_SELECT")


def cmd_merge(args):
    opts = options(args)
    batch, items = load_batch(args.batch)
    po = PoFile(args.target) if is_po(args.target) else None
    here = identity(args.target, own_language(args.target, po))
    origin = batch.get("catalog")
    if not isinstance(origin, dict) or not all(isinstance(origin.get(k), str) for k in ("id", "name")) \
            or not isinstance(origin.get("language"), (str, type(None))) or not isinstance(batch.get("language"), (str, type(None))):
        raise CatalogError("%s does not say which catalog it came from; export again" % args.batch)
    same = same_language(origin["language"], here["language"])
    if not same and not args.change_language:
        raise Usage("this batch is for language %s, but %s is %s. Only if the translations really fit, pass --change-language"
                    % (origin["language"] or "unknown", args.target, here["language"] or "unknown"))
    if origin["id"] != here["id"] and not args.from_other_file:
        raise Usage("this batch was exported from another file, .../%s, not %s. If the file was moved or copied on purpose, "
                    "pass --from-other-file" % (origin["name"], args.target))
    opts.lang = opts.lang or (None if same else here["language"]) or batch.get("language")
    if not opts.fmt and batch.get("format") in formats.STYLES:
        opts.fmt = batch["format"]
    accept = set(filter(None, (args.accept or "").split(",")))
    rejected, notes, good, blank, seen = [], [], [], 0, set()

    def reject(item, why):
        rejected.append({"id": item["id"], "source": str(item.get("key") or item.get("source", "")), "why": why})

    if po is not None:
        refuse_damaged(po)
        forms, _ = checks.load_plural_forms(po)
        known = {}
        for e in po.messages:
            known.setdefault(digest(e.ctxt, e.msgid, e.plural), []).append(e)
    else:
        if not args.source:
            raise Usage("JSON files need --source <source-language file>")
        target = JsonFile(args.target)
        if target.problems:
            raise CatalogError("%s has duplicate keys; fix them first" % args.target)
        pair = checks.JsonPair(JsonFile(args.source), args.target, target, opts)
        known = {json_id(p, v): [p] for p, v in pair.expected.items() if v.text}
    for item in items:
        new = item.get("translation")
        if new in ("", None) or isinstance(new, list) and not any(new):
            blank += 1
            continue
        if item["id"] in seen:
            reject(item, "the id appears twice in the batch")
            continue
        seen.add(item["id"])
        hits = known.get(item["id"], [])
        if len(hits) != 1:
            reject(item, "duplicate entry in the catalog" if hits else "not in the file any more, or its source text changed since export")
            continue
        entry = hits[0]
        is_plural = po is not None and entry.plural is not None
        values = new if is_plural else [new]
        if not isinstance(values, list) or not all(isinstance(v, str) for v in values):
            reject(item, "translation must be a list of texts, one per plural form" if is_plural else "translation must be text")
            continue
        try:
            "".join(values).encode("utf-8")
        except UnicodeError:
            reject(item, "contains an unpaired surrogate")
            continue
        now = entry.texts() if po is not None else [(target.leaves[entry].value if entry in target.leaves else None) or ""]
        if digest(*now) != item.get("was"):
            reject(item, "the catalog's translation changed since export; export again")
            continue
        if po is not None:
            if is_plural and not forms:
                reject(item, "the catalog has no usable Plural-Forms header")
                continue
            found = list(checks.check_entry(entry, values, forms, opts, opts.lang))
            try:
                "".join(values).encode(po.codec)
            except UnicodeError:
                reject(item, "has characters that the file's charset %s cannot store" % po.charset)
                continue
        else:
            found = list(checks.check_json_value(pair, pair.expected[entry], new, opts))
        bad = ["%s: %s" % (c, m) for c, s, m in found if s == "error" or c in SERIOUS]
        if bad and item["id"] not in accept:
            reject(item, "; ".join(bad))
            continue
        notes += ["%s %s: %s" % (item["id"], c, m) for c, s, m in found]
        good.append((entry, values))
    blocked = bool(rejected) and not args.partial
    changed = 0
    if good and not blocked:
        new_text, changed, same = apply_po(po, good, args.fuzzy) if po is not None else apply_json(pair, target, good)
        data = (po or target).encode(new_text)
    result = {"file": args.target, "accepted": len(good), "blank": blank, "rejected": rejected, "notes": notes, "written_to": None, "backup": None}
    lines = []
    if good and not blocked:
        result["changed"], result["unchanged_identical"] = changed, same
        lines.append("%s changed; all other entries (%d) were compared with the original and are byte-identical" % (plural(changed, "string"), same))
        if args.write or args.output:
            dest = args.output or args.target
            if args.output and not same_file(args.output, args.target) and os.path.exists(args.output) and not args.overwrite:
                raise Usage("%s exists; pass --overwrite to replace it" % args.output)
            if same_file(dest, args.target):
                if read_bytes(args.target) != (po or target).data:
                    raise CatalogError("%s changed while merging; nothing was written" % args.target)
                backup, i = args.target + ".bak", 1
                while os.path.exists(backup):
                    backup, i = "%s.bak%d" % (args.target, i), i + 1
                write_atomic(backup, (po or target).data)
                result["backup"] = backup
            write_atomic(dest, data)
            result["written_to"] = dest
            lines.append("written to %s%s" % (dest, "; original kept as %s" % result["backup"] if result["backup"] else ""))
        else:
            lines.append("DRY RUN, nothing written. Add --write to update the file (a .bak is kept) or -o FILE.")
    elif blocked:
        lines.append("NOTHING WRITTEN: fix the rejected items in the batch, or pass --partial to merge only the good ones.")
    elif not good:
        lines.append("Nothing to merge: no filled-in translations.")
    if args.json:
        out_json(result)
    else:
        for r in rejected:
            print("REJECTED %s [%s]: %s" % (r["id"], clean(r["source"], 60), clean(r["why"])))
        for n in notes:
            print("note %s" % clean(n))
        print("%d accepted, %d rejected, %d left blank" % (len(good), len(rejected), blank))
        print("\n".join(lines))
    return int(bool(rejected))


def apply_po(po, good, fuzzy):
    edits, touched = [], {}
    for entry, values in good:
        edits += po.edits_for(entry, values, fuzzy)
        touched[entry.key] = values
    text = splice(po.text, edits)
    # Independent check: read the result back and compare every entry with the original.
    new = PoFile(po.path, po.encode(text))

    def rest(p):
        out, pos = [], 0
        for e in p.entries:
            if not e.obsolete and e.key in touched:
                out.append(p.text[pos:e.start])
                pos = e.end
        return "".join(out) + p.text[pos:]
    ok = not new.problems and len(new.entries) == len(po.entries) and rest(new) == rest(po)
    for a, b in zip(po.entries, new.entries) if ok else ():
        ok = ok and (a.key, a.plural, a.comments, a.refs, a.obsolete) == (b.key, b.plural, b.comments, b.refs, b.obsolete)
        if a.key in touched and not a.obsolete:
            ok = ok and b.texts() == touched[a.key] and b.fuzzy == bool(fuzzy) and \
                [f for f in a.flags if f != "fuzzy"] == [f for f in b.flags if f != "fuzzy"]
    if not ok:
        raise CatalogError("internal check failed: the merged file did not match what was asked; nothing was written")
    return text, len(touched), len(po.entries) - len(touched)


def apply_json(pair, target, good):
    edits, inserts, expected = [], {}, {p: n.value for p, n in target.leaves.items()}
    for path, (value,) in good:
        expected[path] = value
        if path in target.leaves:
            node = target.leaves[path]
            edits.append((node.start, node.end, target.dump(value)))
            continue
        depth = len(path) - 1
        while path[:depth] not in target.objects:
            depth -= 1
        items = inserts.setdefault(path[:depth], {})
        for part in path[depth:-1]:
            items = items.setdefault(part, {})
        items[path[-1]] = value
    order = {base: {} for base in inserts}
    for p in pair.expected if inserts else ():
        for i in range(len(p)):
            if p[:i] in order:
                order[p[:i]][p[i]] = None
    for base, items in inserts.items():
        edits += target.insert_edit(base, items, list(order[base]))
    text = splice(target.text, edits)
    new = JsonFile(target.path, target.encode(text))
    changed = {p for p, _ in good}
    ok = {p: n.value for p, n in new.leaves.items()} == expected and not new.problems
    kept = [p for p in target.leaves if p not in changed]
    ok = ok and all(target.text[target.leaves[p].start:target.leaves[p].end] == new.text[new.leaves[p].start:new.leaves[p].end] for p in kept)
    ok = ok and [p for p in new.leaves if p not in changed] == kept
    if not ok:
        raise CatalogError("internal check failed: the merged file did not match what was asked; nothing was written")
    return text, len(changed), len(kept)


# ---------------------------------------------------------------- glossary

def load_pairs(args):
    """[(line, key, source, [translations])] for a PO file, or a JSON file with --source."""
    if is_po(args.target):
        po = PoFile(args.target)
        return [(e.line, checks.po_key(e), e.msgid + ("\n" + e.plural if e.plural else ""), e.texts())
                for e in po.messages if e.translated and not e.fuzzy]
    if not args.source:
        raise Usage("JSON files need --source <source-language file>")
    target = JsonFile(args.target)
    pair = checks.JsonPair(JsonFile(args.source), args.target, target, options(args))
    have = checks.json_messages(target)
    return [(have[p][1].line, checks.dotted(p), v.text, [have[p][0]]) for p, v in pair.expected.items() if v.text and p in have and have[p][0]]


def visible(text):
    """Text without placeholders and tags, so that {file} is not taken for the word 'file'."""
    return formats._AUTO_LOOSE.sub(" ", formats._I18N.sub(" ", formats._TAG.sub(" ", text)))


def cmd_glossary(args):
    pairs, findings = load_pairs(args), []
    if args.terms:
        csv.field_size_limit(MAX_BYTES)
        try:
            rows = list(csv.reader(io.StringIO(read_bytes(args.terms).decode("utf-8-sig", "replace"))))
        except csv.Error as e:
            raise CatalogError("%s is not a usable CSV file: %s" % (args.terms, e))
        terms = [(r[0].strip(), [t.strip() for t in r[1].split("|") if t.strip()]) for r in rows if len(r) > 1 and r[0].strip() and r[1].strip()]
        if terms and terms[0][0].lower() in ("source", "term"):
            terms = terms[1:]
        if not terms:
            raise Usage("%s has no 'source term,translation' rows" % args.terms)
        plain = [visible(p[2]) for p in pairs]
        for term, wanted in terms:
            rx = re.compile(r"(?<!\w)%s(?:s|es)?(?!\w)" % re.escape(term), 0 if term.isupper() else re.I)
            tests = [re.compile(r"(?<!\w)" + re.escape(w[:-1]) if w.endswith("*") else re.escape(w), re.I) for w in wanted]
            for seen, (line, key, source, texts) in zip(plain, pairs):
                if rx.search(seen) and not all(any(t.search(x) for t in tests) for x in texts if x):
                    findings.append({"code": "TERM", "line": line, "key": key,
                                     "message": "source has %r; expected %s in: %s" % (term, " or ".join(wanted), " / ".join(texts))})
    else:
        groups = {}
        for line, key, source, texts in pairs:
            groups.setdefault(" ".join(source.lower().split()).rstrip(".:!"), {}).setdefault(
                " / ".join(" ".join(t.lower().split()).rstrip(".:!") for t in texts), []).append((line, key, texts))
        for source, versions in groups.items():
            if len(versions) > 1:
                findings.append({"code": "INCONSISTENT", "line": min(v[0][0] for v in versions.values()), "key": source, "message":
                                 "translated in %d ways: " % len(versions) + "; ".join("%s (line %d)" % (" / ".join(v[0][2]), v[0][0]) for v in versions.values())})
    if args.json:
        out_json({"file": args.target, "checked": len(pairs), "findings": findings})
    else:
        for f in findings:
            print("%s:%d: %s [%s] %s" % (args.target, f["line"], f["code"], clean(f["key"], 60), clean(f["message"], 400)))
        print("%d strings checked, %d findings. Inflected forms can be right: use 'stem*' or 'one|two' in the terms file."
              % (len(pairs), len(findings)))
    return int(bool(findings))


# ---------------------------------------------------------------- pseudo

_ACCENT = dict(zip("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz",
                   "\u00c5\u0181\u00c7\u00d0\u00c9\u0191\u011c\u0124\u00ce\u0134\u0136\u013b\u1e40\u00d1\u00d6\u00de\u01ea\u0154\u0160\u0162\u00db\u1e7c\u0174\u1e8a\u00dd\u017d"
                   "\u00e5\u0180\u00e7\u00f0\u00e9\u0192\u011d\u0125\u00ee\u0135\u0137\u013c\u1e41\u00f1\u00f6\u00fe\u01eb\u0155\u0161\u0163\u00fb\u1e7d\u0175\u1e8b\u00fd\u017e"))


def pseudo_text(text, styles, expand):
    spans = []
    for style in styles or ["none"]:
        spans += formats.protected(style, text)
    lead = len(text) - len(text.lstrip())
    tail = len(text.rstrip())
    if lead >= tail:
        return text
    out, pos, letters = [], lead, 0
    for s, e in sorted(spans) + [(tail, tail)]:
        s = max(s, pos)
        for c in text[pos:s]:
            letters += c.isalpha()
            out.append(_ACCENT.get(c, c))
        out.append(text[s:e] if e > s else "")
        pos = max(pos, e)
    pad = int(letters * expand / 100.0 + 0.999)
    filler = "".join(" " if i % 8 == 0 else "~" for i in range(pad + 1)) if pad else ""
    return text[:lead] + "[" + "".join(out) + filler + "]" + text[tail:]


def cmd_pseudo(args):
    if not 0 <= args.expand <= 300:
        raise Usage("--expand takes 0 to 300")
    opts = options(args)
    if same_file(args.file, args.output):
        raise Usage("-o would overwrite the source")
    if os.path.exists(args.output) and not args.overwrite:
        raise Usage("%s exists; pass --overwrite to replace it" % args.output)
    left = 0
    report = checks.Report()
    if is_po(args.file):
        po = PoFile(args.file)
        refuse_damaged(po)
        if not po.header_entry:
            raise CatalogError("%s has no header entry" % args.file)
        edits = []
        for e in po.messages:
            styles = checks.entry_formats(e, opts)[0]
            unsupported = checks.entry_formats(e, opts)[1]
            texts = [e.msgid] + ([e.plural] if e.plural is not None else [])
            try:
                values = texts if unsupported else [pseudo_text(t, styles, args.expand) for t in texts]
            except formats.FormatError:
                values = texts
            left += values == texts
            edits += po.edits_for(e, values)
        fields = [("Language", args.locale), ("MIME-Version", "1.0"), ("Content-Type", "text/plain; charset=UTF-8"),
                  ("Content-Transfer-Encoding", "8bit"), ("Plural-Forms", "nplurals=2; plural=n != 1;")]
        names = {k.lower() for k, _ in fields}
        head = [x for x in po.header_entry.msgstr.get(0, "").split("\n") if x and x.split(":")[0].strip().lower() not in names]
        edits += po.edits_for(po.header_entry, ["".join(x + "\n" for x in head + ["%s: %s" % kv for kv in fields])])
        data = splice(po.text, edits).encode("utf-8")
        checks.check_po(args.output, report, checks.Options(fmt=opts.fmt, lang="en"), PoFile("pseudo.po", data))
    else:
        doc = JsonFile(args.file)
        texts = [n.value for n in doc.leaves.values() if isinstance(n.value, str)]
        opts.fmt = opts.fmt or checks.detect_json_format(args.file, texts)[0]
        opts.lang = "en"
        edits = []
        for path, (text, node) in checks.json_messages(doc).items():
            if text:
                try:
                    new = pseudo_text(text, [opts.fmt], args.expand)
                except formats.FormatError:
                    new = text
                left += new == text
                edits.append((node.start, node.end, doc.dump(new)))
        data = doc.encode(splice(doc.text, edits))
        checks.check_json(args.file, args.output, report, opts, JsonFile(args.output, data))
    bad = [f for f in report.findings if f["code"].startswith(("PLACEHOLDER", "TAG", "ICU", "NEWLINE", "PO_SYNTAX"))]
    if bad:
        raise CatalogError("internal check failed, nothing written: %s [%s]" % (bad[0]["message"], bad[0]["key"][:80]))
    write_atomic(args.output, data)
    print("wrote %s: accented, about %d%% longer, in [brackets]%s" % (
        args.output, args.expand, "; %d strings left as they were" % left if left else ""))
    print("In the app: plain ASCII text was never extracted, and a missing ] means the text is cut off.")
    return 0


# ---------------------------------------------------------------- compile

def mo_bytes(po, use_fuzzy=False):
    rows = {}
    for e in po.entries:
        if e.obsolete or e.msgid is None or not e.translated or e.fuzzy and not use_fuzzy and not e.is_header:
            continue
        key = e.msgid if e.ctxt is None else e.ctxt + "\x04" + e.msgid
        if e.plural is not None:
            key += "\0" + e.plural
        rows[key.encode(po.codec)] = "\0".join(e.texts()).encode(po.codec)
    keys = sorted(rows, key=lambda k: k.split(b"\0")[0])
    n = len(keys)
    offset = 28 + 16 * n
    tables, blobs = [], []
    for strings in (keys, [rows[k] for k in keys]):
        for s in strings:
            tables.append(struct.pack("<II", len(s), offset))
            blobs.append(s + b"\0")
            offset += len(s) + 1
    return struct.pack("<7I", 0x950412DE, 0, n, 28, 28 + 8 * n, 0, 28 + 16 * n) + b"".join(tables + blobs), n


def cmd_compile(args):
    po = PoFile(args.file)
    if po.is_template:
        raise Usage("a .pot template is not compiled")
    report = checks.Report()
    checks.check_po(args.file, report, options(args), po)
    errors = [f for f in report.findings if f["severity"] == "error"]
    if errors:
        print_report(report, 20)
        print("\nNOT COMPILED: %s" % plural(len(errors), "error"))
        return 1
    dest = args.output or os.path.splitext(args.file)[0] + ".mo"
    if same_file(dest, args.file):
        raise Usage("-o would overwrite the source")
    if os.path.exists(dest) and not args.overwrite:
        raise Usage("%s exists; pass --overwrite to replace it" % dest)
    try:
        data, n = mo_bytes(po, args.use_fuzzy)
    except UnicodeError:
        raise CatalogError("%s has escaped characters that its charset %s cannot store" % (args.file, po.charset))
    write_atomic(dest, data)
    stats = report.files[0]
    print("wrote %s: %d messages plus the header; left out %d untranslated%s" % (
        dest, n - 1, stats.get("untranslated", 0), "" if args.use_fuzzy else ", %d fuzzy" % stats.get("fuzzy", 0)))
    return 0


# ---------------------------------------------------------------- plurals

def cmd_plurals(args):
    known = plurals.language(args.language)
    if not known:
        print("%s: not in the CLDR plural data, so the rule is unknown" % clean(args.language))
        return 2
    header, order = plurals.suggest(known)
    info = {"language": args.language, "cldr_locale": known, "plural_forms_header": header, "header_order": order,
            "categories": {c: ns[:8] for c, ns in plurals.categories(known).items()}}
    ordinal = plurals.language(args.language, "ordinal")
    info["ordinal_categories"] = {c: ns[:8] for c, ns in plurals.categories(ordinal, "ordinal").items()} if ordinal else None
    if args.json:
        out_json(info)
        return 0
    print("%s (CLDR locale %s)" % (clean(args.language), known))
    for c, ns in plurals.categories(known).items():
        print("  %-5s n = %s" % (c, checks.describe(plurals.categories(known)[c]) if ns else "decimals or very large numbers only"))
    print("Plural-Forms: %s" % header)
    print("  msgstr order: %s" % ", ".join("[%d] %s" % x for x in enumerate(order)))
    print("  For a new catalog. In an existing one keep its own header: another order would shuffle the translated forms.")
    if ordinal and len(plurals.categories(ordinal, "ordinal")) > 1:
        print("  ordinals: " + "; ".join("%s n = %s" % (c, checks.describe(ns)) for c, ns in plurals.categories(ordinal, "ordinal").items()))
    return 0


def cmd_tips(args):
    print(TIPS)
    return 0


def build_parser():
    p = argparse.ArgumentParser(prog="po_guard.py", description="Find and repair translation files that break software.",
                                epilog="exit codes: 0 fine, 1 problems found or items rejected, 2 bad usage or a file could not be read")
    p.add_argument("--version", action="version", version=VERSION)
    sub = p.add_subparsers(dest="command", required=True)

    def common(q, source=True, lang=True):
        if lang:
            q.add_argument("--lang", help="language code, when neither header nor path gives it")
        q.add_argument("--format", choices=formats.STYLES, help="placeholder style for JSON files and for PO entries without a format flag")
        if source:
            q.add_argument("--source", help="source-language JSON file (or folder, for check)")

    q = sub.add_parser("check", help="report what is broken or missing")
    q.add_argument("files", nargs="+")
    common(q)
    q.add_argument("--accel", metavar="CHAR", help="accelerator marker to verify, such as & or _")
    q.add_argument("--max-ratio", type=float, metavar="X", help="warn when a translation is X times longer than the source")
    q.add_argument("--max", type=int, default=60, help="findings to print, 0 for all (default 60; --json always has all)")
    q.add_argument("--strict", action="store_true", help="exit 1 on warnings too")
    q.add_argument("--json", action="store_true")
    q.set_defaults(func=cmd_check)
    q = sub.add_parser("diff", help="compare a source file or .pot with a translation")
    q.add_argument("source")
    q.add_argument("target")
    common(q, source=False)
    q.add_argument("--old-source", help="earlier version of the JSON source, to find edited texts")
    q.add_argument("--max", type=int, default=30)
    q.add_argument("--json", action="store_true")
    q.set_defaults(func=cmd_diff)
    q = sub.add_parser("export", help="write only the strings needing work as a batch to translate")
    q.add_argument("target")
    common(q)
    q.add_argument("--old-source", help="earlier version of the JSON source; adds edited texts to the batch")
    q.add_argument("--include", default="untranslated,fuzzy,broken,changed")
    q.add_argument("--limit", type=int, default=50, help="strings per batch, 0 for all (default 50)")
    q.add_argument("-o", "--output")
    q.add_argument("--overwrite", action="store_true")
    q.set_defaults(func=cmd_export)
    q = sub.add_parser("merge", help="put a translated batch back (dry run unless --write or -o)")
    q.add_argument("target")
    q.add_argument("batch")
    common(q)
    q.add_argument("--write", action="store_true", help="update the file in place and keep a .bak")
    q.add_argument("-o", "--output")
    q.add_argument("--overwrite", action="store_true")
    q.add_argument("--from-other-file", action="store_true", help="merge a batch exported from another file of the same language")
    q.add_argument("--change-language", action="store_true", help="merge a batch exported for another language, such as pt into pt_BR")
    q.add_argument("--partial", action="store_true", help="merge the good items even if others are rejected")
    q.add_argument("--accept", metavar="ID,ID", help="accept these items in spite of their findings")
    q.add_argument("--fuzzy", action="store_true", help="PO: mark merged entries fuzzy for human review")
    q.add_argument("--json", action="store_true")
    q.set_defaults(func=cmd_merge)
    q = sub.add_parser("glossary", help="check terms, or without --terms list sources translated in different ways")
    q.add_argument("target")
    common(q)
    q.add_argument("--terms", help="CSV: source term,translation (stem* and a|b allowed)")
    q.add_argument("--json", action="store_true")
    q.set_defaults(func=cmd_glossary)
    q = sub.add_parser("pseudo", help="make a pseudo-locale for layout testing")
    q.add_argument("file")
    q.add_argument("-o", "--output", required=True)
    common(q, source=False, lang=False)
    q.add_argument("--expand", type=int, default=40, metavar="PERCENT")
    q.add_argument("--locale", default="en_XA")
    q.add_argument("--overwrite", action="store_true")
    q.set_defaults(func=cmd_pseudo)
    q = sub.add_parser("compile", help="check a .po and write its .mo")
    q.add_argument("file")
    q.add_argument("-o", "--output")
    common(q, source=False)
    q.add_argument("--use-fuzzy", action="store_true")
    q.add_argument("--overwrite", action="store_true")
    q.set_defaults(func=cmd_compile)
    q = sub.add_parser("plurals", help="plural categories and Plural-Forms for a language")
    q.add_argument("language")
    q.add_argument("--json", action="store_true")
    q.set_defaults(func=cmd_plurals)
    sub.add_parser("tips", help="short usage tips").set_defaults(func=cmd_tips)
    return p


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace", newline="\n")
        except (AttributeError, ValueError):
            pass
    args = build_parser().parse_args(argv)
    if getattr(args, "accel", None) and len(args.accel) != 1:
        print("po-guard: --accel takes one character", file=sys.stderr)
        return 2
    try:
        return args.func(args)
    except (Usage, CatalogError) as e:
        print("po-guard: %s" % clean(str(e)), file=sys.stderr)
        return 2
    except BrokenPipeError:
        sys.stderr.close()
        return 0
    except OSError as e:
        print("po-guard: %s" % clean(str(e)), file=sys.stderr)
        return 2
    except Exception as e:          # a traceback would exit 1, which means "findings"
        print("po-guard: internal error, nothing was checked or written: %s: %s" % (type(e).__name__, clean(str(e), 200)), file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
