"""Regressions found by an independent review of 1.0.0."""
import gettext
import json
import os
import sys
import time
import unittest

from helper import Case, PL, RU, po
import po_guard
import pog_checks
import pog_plurals as P

AR = "nplurals=6; plural=n==0 ? 0 : n==1 ? 1 : n==2 ? 2 : n%100>=3 && n%100<=10 ? 3 : n%100>=11 ? 4 : 5;"


class BatchCase(Case):
    def batch(self, target, text, *argv):
        self.assertEqual(self.run_cli("export", target, "-o", self.path("b.json"), "--overwrite", *argv)[0], 0)
        d = json.loads(self.read("b.json").decode("utf-8"))
        for i in d["items"]:
            i["translation"] = text
        self.write("b.json", d)
        return d


class BatchIdentity(BatchCase):
    def test_other_language_is_refused(self):
        body = 'msgid "Open"\nmsgstr ""\n'
        pl = self.write("loc/pl/LC_MESSAGES/django.po", po(body, PL, "pl"))
        de = self.write("loc/de/LC_MESSAGES/django.po", po(body))
        self.assertEqual(self.batch(pl, "Otwórz")["language"], "pl")
        before = self.read("loc/de/LC_MESSAGES/django.po")
        self.assertEqual(self.run_cli("merge", de, self.path("b.json"), "--write")[0], 2)
        self.assertIn("language pl", self.err)
        self.assertEqual(self.read("loc/de/LC_MESSAGES/django.po"), before)
        self.assertEqual(self.run_cli("merge", de, self.path("b.json"), "--write", "--from-other-file")[0], 2)
        self.assertIn("--change-language", self.err)
        self.assertEqual(self.read("loc/de/LC_MESSAGES/django.po"), before)
        self.assertEqual(self.run_cli("merge", de, self.path("b.json"), "--write", "--change-language")[0], 2)
        self.assertEqual(self.run_cli("merge", de, self.path("b.json"), "--write", "--from-other-file", "--change-language")[0], 0)

    def test_moved_project_keeps_its_language(self):
        body = po('msgid "Open"\nmsgstr ""\n', PL, "pl")
        self.batch(self.write("old/pl/LC_MESSAGES/django.po", body), "Otwórz")
        moved = self.write("new/pl/LC_MESSAGES/django.po", body)
        self.assertEqual(self.run_cli("merge", moved, self.path("b.json"))[0], 2)
        self.assertEqual(self.run_cli("merge", moved, self.path("b.json"), "--from-other-file")[0], 0)

    def test_same_language_other_catalog_is_refused(self):
        a, b = (self.write("%s/de/LC_MESSAGES/django.po" % x, po('msgid "Open"\nmsgstr ""\n')) for x in ("app1", "app2"))
        d = self.batch(a, "Öffnen")
        self.assertEqual(self.run_cli("merge", b, self.path("b.json"))[0], 2)
        self.assertIn("another file", self.err)
        self.assertEqual(self.run_cli("merge", a, self.path("b.json"))[0], 0)
        self.assertNotIn(os.path.dirname(self.dir), json.dumps(d))
        del d["catalog"]
        self.write("b.json", d)
        self.assertEqual(self.run_cli("merge", a, self.path("b.json"))[0], 2)

    def test_json_folders(self):
        en = self.write("l/en/common.json", {"a": "Save"})
        de, fr = self.write("l/de/common.json", {}), self.write("l/fr/common.json", {})
        self.batch(de, "Sichern", "--source", en)
        self.assertEqual(self.run_cli("merge", fr, self.path("b.json"), "--source", en)[0], 2)
        self.assertEqual(self.run_cli("merge", de, self.path("b.json"), "--source", en)[0], 0)


class SourceForms(BatchCase):
    EN = {"i_one": "One file left", "i_other": "{{count}} files left"}

    def test_matching_form_is_exported_and_tracked(self):
        en = self.write("en.json", self.EN)
        de = self.write("de.json", {"i_other": "{{count}} Dateien übrig"})
        d = self.batch(de, "Eine Datei übrig", "--source", en)
        self.assertEqual([(i["key"], i["source"], i["source_other"]) for i in d["items"]], [("i_one", self.EN["i_one"], self.EN["i_other"])])
        self.write("en.json", dict(self.EN, i_one="One folder left"))
        code, out = self.run_cli("merge", de, self.path("b.json"), "--source", en, "--write")
        self.assertEqual(code, 1)
        self.assertIn("source text changed", out)

    def test_diff_sees_a_changed_singular(self):
        old, new = self.write("old.json", self.EN), self.write("en.json", dict(self.EN, i_one="One folder left"))
        de = self.write("de.json", {"i_one": "Eine Datei übrig", "i_other": "{{count}} Dateien übrig"})
        out = json.loads(self.run_cli("diff", new, de, "--old-source", old, "--json")[1])
        self.assertEqual(out["changed"], [{"key": "i_one", "old": "One file left", "new": "One folder left"}])

    def test_singular_may_use_its_own_values_and_tags(self):
        en = {"i_one": "<b>One</b> file by {{who}}", "i_other": "{{count}} files"}
        self.assertEqual(self.check_json(en, {"i_one": "<b>Eine</b> Datei von {{who}}", "i_other": "{{count}} Dateien"}), set())
        body = 'msgid "<b>One</b> file"\nmsgid_plural "%d files"\nmsgstr[0] "<b>Eine</b> Datei"\nmsgstr[1] "%d Dateien"\n'
        self.assertEqual(self.check_po(body), set())

    def test_flat_and_nested_keys_do_not_collide(self):
        en = self.write("en.json", {"a.b": "Save", "a": {"b": "Save"}})
        de = self.write("de.json", {})
        self.batch(de, "Sichern", "--source", en)
        self.assertEqual(self.run_cli("merge", de, self.path("b.json"), "--source", en, "--write")[0], 0)
        self.assertEqual(json.loads(self.read("de.json").decode()), {"a.b": "Sichern", "a": {"b": "Sichern"}})


class IcuBranches(Case):
    def icu(self, en, de, lang="de"):
        return self.check_json({"a": en}, {"a": de}, lang, "--format", "icu")

    def test_unclosed_tag_that_the_source_closes(self):
        self.assertIn(("TAG_UNBALANCED", "error"), self.icu("Read <terms>the terms</terms>, {name}", "Lies <terms>die AGB, {name}"))
        self.assertEqual(self.icu("Usage: x <file> {name}", "Aufruf: x <datei> {name}"), set())

    def test_value_lost_in_one_select_branch(self):
        en = "{g, select, male {{name} liked his post} other {{name} liked it}}"
        self.assertEqual(self.icu(en, "{g, select, male {mag seinen Beitrag} other {{name} mag es}}"), {("PLACEHOLDER_MISSING", "error")})
        self.assertIn("lost {name} when g = male", self.findings[0]["message"])
        self.assertEqual(self.icu(en, "{name}: {g, select, male {sein Beitrag} other {ihr Beitrag}}"), set())
        own = "{g, select, none {Nobody liked it} other {{name} liked it}}"
        self.assertEqual(self.icu(own, "{g, select, none {Niemand mag es} other {{name} mag es}}"), set())

    def test_value_moved_outside_a_nested_choice(self):
        en = "{n, plural, one {{g, select, male {he and {name}} other {they and {name}}}} other {{g, select, male {# of {name}} other {# with {name}}}}}"
        self.assertEqual(self.icu(en, "{name} {n, plural, one {{g, select, male {er} other {sie}}} other {# {g, select, male {er} other {sie}}}}"), set())
        self.assertIn(("PLACEHOLDER_MISSING", "error"),
                      self.icu(en, "{n, plural, one {{g, select, male {er {name}} other {sie {name}}}} other {# {g, select, male {er} other {sie {name}}}}}"))
        self.assertIn("g = male", self.findings[0]["message"])
        self.assertIn("n = other", self.findings[0]["message"])

    def test_hash_inside_select_inside_plural(self):
        en = "{n, plural, one {{g, select, male {he has {n} file} other {they have {n} file}}} other {{g, select, male {he has {n} files} other {they have {n} files}}}}"
        self.assertEqual(self.icu(en, en.replace("{n}", "#")), {("PLACEHOLDER_SYNTAX", "error")})
        self.assertIn("ICU and FormatJS", self.findings[0]["message"])
        self.assertEqual(self.icu(en.replace("{n}", "#"), en.replace("{n}", "#").replace("he has", "er hat")), {("SOURCE_FORMAT", "info")})
        self.assertEqual(self.icu("{g, select, a {#1 {n}} other {#2 {n}}}", "{g, select, a {Nr. #1 {n}} other {Nr. #2 {n}}}"), set())
        # plural inside select inside plural: '#' belongs to the innermost plural again
        deep = "{g, select, a {{n, plural, one {# x} other {# y}}} other {{n, plural, one {# x} other {# y}}}}"
        self.assertEqual(self.icu(deep, deep.replace("x", "z")), set())

    def test_exact_choice_in_the_source_only(self):
        self.assertEqual(self.icu("{n, plural, =1 {one file} other {# files}}", "{n, plural, one {eine Datei} other {# Dateien}}"), set())
        self.assertEqual(self.icu("{n, plural, one {one file} other {# files}}", "{n, plural, =1 {eine Datei} other {# Dateien}}"), set())

    def test_too_many_combinations_is_not_a_pass(self):
        text = " ".join("{v%d, select, a {x} b {y} other {z}}" % i for i in range(12))
        self.assertIn(("FORMAT_NOT_CHECKED", "info"), self.icu(text, text.replace("x", "q")))


class TagsPerBranch(Case):
    PLURAL = "{n, plural, one {<b>#</b> file} other {<b>#</b> files}}"

    def icu(self, en, target, lang):
        return self.check_json({"a": en}, {"a": target}, lang, "--format", "icu")

    def test_different_number_of_forms(self):
        ru = "{n, plural, one {<b>#</b> a} few {<b>#</b> b} many {<b>#</b> c} other {<b>#</b> d}}"
        self.assertEqual(self.icu(self.PLURAL, ru, "ru"), set(), self.findings)
        self.assertEqual(self.icu(self.PLURAL, "{n, plural, other {<b>#</b> x}}", "ja"), set())
        self.assertEqual(self.icu(self.PLURAL, "<b>{n}</b> x", "ja"), set())
        self.assertEqual(self.icu(self.PLURAL, "<b>{n, plural, one {#</b> a} other {#</b> b}}", "de"), set())

    def test_a_branch_that_loses_or_adds_a_tag(self):
        for bad, sev in (("# b", ("TAG_MISMATCH", "warning")), ("<b># b", ("TAG_UNBALANCED", "error")), ("<b>#</b> <i>b</i>", ("TAG_MISMATCH", "warning"))):
            ru = "{n, plural, one {<b>#</b> a} few {%s} many {<b>#</b> c} other {<b>#</b> d}}" % bad
            self.assertEqual(self.icu(self.PLURAL, ru, "ru"), {sev}, bad)
            self.assertIn("n = few", self.findings[0]["message"])
        self.assertEqual(self.icu(self.PLURAL, "{n, plural, other {# x}}", "ja"), {("TAG_MISMATCH", "warning")})

    def test_opposite_errors_do_not_cancel(self):
        en = "{g, select, a {<b>x</b>} other {y}} {n}"
        self.assertEqual(self.icu(en, "{g, select, a {<b>u</b>} other {v}} {n}", "de"), set())
        self.assertEqual(self.icu(en, "{g, select, a {u} other {<b>v</b>}} {n}", "de"), {("TAG_MISMATCH", "warning")})

    def test_form_for_one_may_follow_the_source_singular_or_plural(self):
        en = "{n, plural, one {One file} other {<b>#</b> files}}"
        for one in ("Eine Datei", "<b>#</b> Datei"):
            self.assertEqual(self.icu(en, "{n, plural, one {%s} other {<b>#</b> Dateien}}" % one, "de"), set())

    def test_i18next_and_gettext(self):
        en = {"i_one": "<b>{{count}}</b> file", "i_other": "{{count}} files"}
        ru = {"i_one": "<b>{{count}}</b> a", "i_few": "{{count}} b", "i_many": "{{count}} c", "i_other": "{{count}} d"}
        self.assertEqual(self.check_json(en, ru, "ru"), set())
        self.assertEqual(self.check_json(en, dict(ru, i_few="<b>{{count}}</b> b"), "ru"), {("TAG_MISMATCH", "warning")})
        body = '#, c-format\nmsgid "<b>%%d</b> file"\nmsgid_plural "%%d files"\nmsgstr[0] "<b>%%d</b> a"\nmsgstr[1] "%s"\nmsgstr[2] "%%d c"\n'
        self.assertEqual(self.check_po(body % "%d b", plural=RU, lang="ru"), set())
        self.assertEqual(self.check_po(body % "<b>%d</b> b", plural=RU, lang="ru"), {("TAG_MISMATCH", "warning")})


class NumberInRareForms(Case):
    EN = {"i_one": "{{count}} item", "i_other": "{{count}} items"}

    def test_i18next(self):
        for lang, bad, sev in (("fr", "many", "warning"), ("pl", "other", "warning"), ("cs", "few", "warning"), ("fr", "one", "info"),
                               ("pt_BR", "one", "info")):
            forms = {"i_" + c: "{{count}} x" for c in P.categories(P.language(lang))}
            self.assertEqual(self.check_json(self.EN, forms, lang), set(), lang)
            forms["i_" + bad] = "text"
            self.assertEqual(self.check_json(self.EN, forms, lang), {("NUMBER_OMITTED", sev)}, (lang, bad))

    def test_icu(self):
        for lang, bad, sev in (("fr", "many", "warning"), ("pl", "other", "warning"), ("cs", "few", "warning"), ("fr", "one", "info")):
            forms = " ".join("%s {%s}" % (c, "text" if c == bad else "# x") for c in P.categories(lang))
            self.assertEqual(self.check_json({"i": "{n, plural, one {# item} other {# items}}"}, {"i": "{n, plural, %s}" % forms}, lang),
                             {("NUMBER_OMITTED", sev)}, lang)

    def test_arabic_zero_one_two_may_spell_the_number(self):
        forms = {"i_" + c: "text" if c in ("zero", "one", "two") else "{{count}} x" for c in P.CATS}
        self.assertEqual(self.check_json(self.EN, forms, "ar"), set())
        icu = " ".join("%s {%s}" % (c, "text" if c in ("zero", "one", "two") else "# x") for c in P.CATS)
        self.assertEqual(self.check_json({"i": "{n, plural, one {# item} other {# items}}"}, {"i": "{n, plural, %s}" % icu}, "ar"), set())
        body = '#, c-format\nmsgid "%d file"\nmsgid_plural "%d files"\n' + "".join('msgstr[%d] "%s"\n' % (i, "x" if i < 3 else "%d x") for i in range(6))
        self.assertEqual(self.check_po(body, plural=AR, lang="ar"), set())

    def test_gettext(self):
        body = '#, c-format\nmsgid "%%d file"\nmsgid_plural "%%d files"\nmsgstr[0] "%s"\nmsgstr[1] "%s"\nmsgstr[2] "%%d c"\n'
        cs = "nplurals=3; plural=(n==1) ? 0 : (n>=2 && n<=4) ? 1 : 2;"
        self.assertEqual(self.check_po(body % ("jeden", "%d b"), plural=cs, lang="cs"), set())
        self.assertEqual(self.check_po(body % ("jeden", "soubory"), plural=cs, lang="cs"), {("NUMBER_OMITTED", "warning")})
        self.assertEqual(self.code, 0)
        self.assertIn(("PLACEHOLDER_MISSING", "error"), self.check_po(body.replace("%%d c", "c") % ("jeden", "%d b"), plural=cs, lang="cs"))

    def test_losing_another_value_is_an_error_in_every_form(self):
        en = {"i_one": "{{count}} item by {{who}}", "i_other": "{{count}} items by {{who}}"}
        for lang, cats in (("fr", ["one"]), ("de", ["one"]), ("cs", ["one", "few"]), ("ar", ["zero", "one", "two", "few"])):
            for bad in cats:
                forms = {"i_" + c: "{{count}} x {{who}}" for c in P.categories(lang)}
                self.assertEqual(self.check_json(en, dict(forms, **{"i_" + bad: "x"}), lang) - {("NUMBER_OMITTED", "info"), ("NUMBER_OMITTED", "warning")},
                                 {("PLACEHOLDER_MISSING", "error")}, (lang, bad))
                self.assertEqual(self.code, 1)

    def test_merge_blocks_only_a_certain_loss(self):
        head = '#, c-format\nmsgid "%d file in %s"\nmsgid_plural "%d files in %s"\n'
        for lang, plural, forms, code, note in [
                ("fr", "nplurals=2; plural=(n > 1);", ["un fichier dans %2$s", "%1$d fichiers dans %2$s"], 0, "0 will read as 'one'"),
                ("pt_BR", "nplurals=2; plural=(n > 1);", ["um arquivo em %2$s", "%1$d arquivos em %2$s"], 0, "0 will read as 'one'"),
                ("cs", "nplurals=3; plural=(n==1) ? 0 : (n>=2 && n<=4) ? 1 : 2;", ["%d x %s", "soubory v %2$s", "%d y %s"], 0, "more than one number"),
                ("fr", "nplurals=2; plural=(n > 1);", ["un fichier", "%1$d fichiers dans %2$s"], 1, None),
                ("ru", RU, ["файл в %2$s", "%d b %s", "%d c %s"], 1, None)]:
            p = self.write("x.po", po(head + "".join('msgstr[%d] ""\n' % i for i in range(len(forms))), plural, lang))
            self.run_cli("export", p, "-o", self.path("b.json"), "--overwrite")
            batch = json.loads(self.read("b.json").decode("utf-8"))
            batch["items"][0]["translation"] = forms
            self.write("b.json", batch)
            got, out = self.run_cli("merge", p, self.path("b.json"))
            self.assertEqual(got, code, (lang, out))
            self.assertIn(note or "REJECTED", out)


class Robust(Case):
    def test_compile_fuzzy_checks_fuzzy(self):
        p = self.write("de.po", po('#, fuzzy, python-format\nmsgid "Hi %(name)s"\nmsgstr "Hallo %(nome)d"\n'))
        self.assertEqual(self.run_cli("compile", p, "--use-fuzzy")[0], 1)
        self.assertFalse(os.path.exists(self.path("de.mo")))
        self.assertEqual(self.run_cli("compile", p)[0], 0)

    def test_hostile_text_stays_fast(self):
        n = 20000
        start = time.time()
        for fmt, text in [("i18next", "{{" + " " * n + "x"), ("i18next", "$t(" + " " * n), ("i18next", "$t(" * n), ("php", "%" + "0" * n + "!"),
                          ("c", "%" + "0" * n + "!"), ("python", "%(" * n), ("auto", "%(a)" + "0" * n), ("auto", "a" * n), ("icu", "{a}" * 3000)]:
            self.check_json({"a": text}, {"a": text}, "de", "--format", fmt)
            self.check_json({"a": "x " + text}, {"a": "b"}, "de", "--format", fmt)
        self.assertLess(time.time() - start, 40)       # each took minutes before; about 6 s in all now

    def test_many_missing_plurals_and_objects(self):
        start = time.time()
        en = {"k%d_%s" % (i, c): "{{count}} " + c for i in range(2000) for c in ("one", "other")}
        self.check_json(en, {}, "ru")
        self.assertEqual(len(self.findings), 2000)
        self.check_json("{%s}" % ",".join('"a":{"x":"%d"}' % i for i in range(4000)), {"a": {"x": "y"}})
        self.assertLess(time.time() - start, 30)

    def test_plural_expressions(self):
        for expr in ("0*(n" + "+n" * 1000 + ")", "0*(n/(10000-n))", "(" * 3000, "!" * 3000 + "n"):
            body = 'msgid "a"\nmsgid_plural "b"\nmsgstr[0] "x"\nmsgstr[1] ""\n'
            self.assertIn(("PLURAL_HEADER", "error"), self.check_po(body, plural="nplurals=2; plural=%s;" % expr), expr[:20])
        long = "||".join("n==%d" % i for i in range(150))
        self.assertEqual(P.PluralForms("nplurals=2; plural=%s;" % long).counts, [851, 150])

    def test_lone_surrogate(self):
        en, de = self.write("en.json", b'{"a": "x \\ud83d y", "b\\udc00": "k"}'), self.write("de.json", {})
        self.assertEqual(self.run_cli("export", de, "--source", en, "-o", self.path("b.json"))[0], 0)
        self.assertEqual(json.loads(self.read("b.json").decode("utf-8"))["items"][0]["source"], "x \ud83d y")
        self.assertEqual(self.run_cli("pseudo", en, "-o", self.path("xa.json"))[0], 0)
        self.assertEqual(self.check_json({"a": "smile"}, '{"a": "l\\ud83d"}'), {("MOJIBAKE", "error")})

    def test_oversized_values(self):
        p = self.write("de.po", po('msgid "a"\nmsgstr "b"\n'))
        self.assertEqual(self.run_cli("glossary", p, "--terms", self.write("t.csv", 'a,"%s"' % ("x" * 140000)))[0], 1)
        self.check_json({"a": "b"}, '{"a": %s}' % ("9" * 6000))
        self.assertEqual((self.code, len(self.result["unreadable"])), (2, 1))
        self.assertIn(("PLACEHOLDER_SYNTAX", "error"), self.check_json({"a": "{n}"}, {"a": "{n, plural, =%s {x} other {#}}" % ("9" * 6000)}))
        self.assertTrue(self.check_po('#, c-format\nmsgid "%%s"\nmsgstr "%%%s$s"\n' % ("9" * 6000)))

    def test_long_numbers_do_not_depend_on_the_python_version(self):
        # Python before 3.9.14 has no limit of its own on integer digits (0 imitates that); 640 is the lowest one allowed.
        nines = "9" * 6000
        source = self.write("app/en.json", {"a": "{{n}} b"})
        batch = self.write("batch.json", '{"po_guard_batch": 1, "items": [], "x": %s}' % nines)
        self.write("app/package.json", '{"dependencies": {"i18next": "1"}, "x": %s}' % nines)
        have = hasattr(sys, "set_int_max_str_digits")
        if have:
            self.addCleanup(sys.set_int_max_str_digits, sys.get_int_max_str_digits())
        for limit in (0, 640, 4300) if have else (None,):
            with self.subTest(limit=limit):
                if have:
                    sys.set_int_max_str_digits(limit)
                for number, want in ((nines, (2, 1)), ("-" + nines, (2, 1)), ("9" * 500, (1, 0))):
                    self.check_json({"a": "b"}, '{"a": %s}' % number)
                    self.assertEqual((self.code, len(self.result["unreadable"])), want)
                self.assertEqual(self.run_cli("merge", source, batch)[0], 2)
                self.assertIn("number is too long", self.err)
                self.assertNotIn("package.json", pog_checks.detect_json_format(source, [])[1])
                self.assertIn(("PLURAL_HEADER", "error"), self.check(self.write("n.po", po("", "nplurals=2; plural=n!=%s;" % nines))))
        self.write("app/package.json", '{"dependencies": {"i18next": "1"}, "x": 1}')
        self.assertIn("package.json", pog_checks.detect_json_format(source, [])[1])

    def test_escaped_bytes_use_the_charset(self):
        p = self.write("de.po", po('msgid "a"\nmsgstr "\\303\\244 \\xc3\\xb6"\n'))
        self.assertEqual(self.run_cli("compile", p)[0], 0)
        with open(self.path("de.mo"), "rb") as f:
            self.assertEqual(gettext.GNUTranslations(f).gettext("a"), "\u00e4 \u00f6")
        self.assertIn(("BAD_ENCODING", "error"), self.check_po('msgid "a"\nmsgstr "\\351"\n'))

    def test_unexpected_failure_is_not_a_finding(self):
        real, po_guard.cmd_tips = po_guard.cmd_tips, lambda args: 1 / 0
        try:
            self.assertEqual(self.run_cli("tips")[0], 2)
        finally:
            po_guard.cmd_tips = real


if __name__ == "__main__":
    unittest.main()
