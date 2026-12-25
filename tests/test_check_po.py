import unittest

from helper import Case, PL, RU, po


class Placeholders(Case):
    def one(self, flag, msgid, msgstr, *argv):
        head = "#, %s\n" % flag if flag else ""
        esc = lambda s: s.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")
        return self.check_po('%smsgid "%s"\nmsgstr "%s"\n' % (head, esc(msgid), esc(msgstr)), *argv)

    def test_valid_translations_are_silent(self):
        for flag, a, b in [
                ("c-format", "%s has %d files", "%2$d Dateien in %1$s"), ("c-format", "%d%% done", "%d %% fertig"),
                ("c-format", "%-5.2f|%*d", "%-5.2f|%*d"), ("c-format", "%<PRIu64> bytes", "%<PRIu64> Byte"),
                ("php-format", "%1$s by %2$s", "%2$s: %1$s"), ("php-format", "%'.10d", "%'.10d Stück"),
                ("python-format", "%(a)s and %(b)d", "%(b)d und %(a)s"), ("python-format", "100%% of %s", "100 %% von %s"),
                ("python-brace-format", "{} of {}", "{1} von {0}"), ("python-brace-format", "{a.b:>{w}} {{x}}", "{{y}} {a.b:>{w}}"),
                ("no-c-format", "100% sure", "100% sicher"), ("", "100% sure", "100 % der Fälle"), ("", "50% off", "50% descuento"),
                ("", "Hello {name}", "Hallo {name}"), ("", "%s files", "%s-Dateien"), ("", "%s item", "%sa"),
                ("javascript-format", "%(a)s of %(b)s", "%(b)s / %(a)s"), ("", "Usage: tool <file>", "Aufruf: tool <Datei>"),
                ("", "a<br>b", "a<br><br>b"), ("", 'See <a href="/x">docs</a>', 'Siehe <a href="/de/x">Doku</a>')]:
            self.assertEqual(self.one(flag, a, b), set(), (flag, a, b, self.findings))
            self.assertEqual(self.code, 0)

    def test_broken_translations(self):
        for flag, a, b, code, sev in [
                ("c-format", "%s has %d files", "%d Dateien in %s", "PLACEHOLDER_ORDER", "error"),
                ("c-format", "%s", "leer", "PLACEHOLDER_MISSING", "error"), ("c-format", "%s", "%s %s", "PLACEHOLDER_EXTRA", "error"),
                ("c-format", "%d", "%s", "PLACEHOLDER_TYPE", "error"), ("c-format", "%d", "%ld", "PLACEHOLDER_TYPE", "warning"),
                ("c-format", "%d%% done", "%d % fertig", "PLACEHOLDER_EXTRA", "error"),
                ("c-format", "%d%%", "%d%", "PLACEHOLDER_SYNTAX", "error"), ("c-format", "%s %s", "%2$s %s", "PLACEHOLDER_SYNTAX", "error"),
                ("php-format", "Save %d%% now", "Spare % dauerhaft", "PLACEHOLDER_SYNTAX", "error"),
                ("php-format", "%1$s by %2$s", "von %2$s", "PLACEHOLDER_MISSING", "error"),
                ("python-format", "%(name)s", "%(nome)s", "PLACEHOLDER_EXTRA", "error"),
                ("python-format", "%(name)s", "%(name) s", "SAME", None),
                ("python-format", "%(name)s", "%(name)", "PLACEHOLDER_SYNTAX", "error"),
                ("python-format", "%(name)s", "\uff05(name)s", "PLACEHOLDER_MISSING", "error"),
                ("python-brace-format", "{name}", "{Name}", "PLACEHOLDER_MISSING", "error"),
                ("python-brace-format", "{name}", "{name", "PLACEHOLDER_SYNTAX", "error"),
                ("python-brace-format", "{user}", "{user.password}", "PLACEHOLDER_EXTRA", "error"),
                ("", "Hello {name}", "Hallo {nombre}", "PLACEHOLDER_MISSING", "warning"),
                ("", "%s of %d", "%d von %s", "PLACEHOLDER_ORDER", "warning"),
                ("", "a <b>x</b>", "a <b>x<b>", "TAG_UNBALANCED", "error"), ("", "a <b>x</b>", "a x", "TAG_MISMATCH", "warning"),
                ("", "line\n", "Zeile", "NEWLINE", "error"), ("", "Name: ", "Name:", "WHITESPACE", "warning"),
                ("", "caf\u00e9 bar", "caf\u00c3\u00a9-Bar", "MOJIBAKE", "warning"), ("", "Open", "\ufffdffnen", "MOJIBAKE", "error"),
                ("", "Save changes", "Save changes", "SAME_AS_SOURCE", "info"), ("ruby-format", "%s", "x", "FORMAT_NOT_CHECKED", "info"),
                ("c-format", "100% wide", "100% breit", "SOURCE_FORMAT", "info")]:
            got = self.one(flag, a, b)
            if code == "SAME":
                self.assertFalse([f for f in self.findings if f["severity"] == "error"], (b, self.findings))
                continue
            self.assertIn((code, sev), got, (flag, a, b, self.findings))
            self.assertEqual(self.code, int(any(f["severity"] == "error" for f in self.findings)))

    def test_same_type_swap_is_a_known_limit_but_count_is_not(self):
        self.assertEqual(self.one("c-format", "%s %s", "%s, %s"), set())

    def test_drupal(self):
        self.assertEqual(self.one("", "Hi @name, %n", "%n, @name", "--format", "drupal"), set())
        self.assertIn(("PLACEHOLDER_MISSING", "error"), self.one("", "Hi @name", "Hallo @nome", "--format", "drupal"))

    def test_cjk_may_drop_space_after_colon(self):
        self.assertEqual(self.check_po('msgid "Name: "\nmsgstr "名前："\n', plural="nplurals=1; plural=0;", lang="ja"), set())

    def test_options(self):
        self.assertIn(("ACCELERATOR", "warning"), self.one("", "&Open", "Offnen", "--accel", "&"))
        self.assertEqual(self.one("", "&Save && go", "Speichern && los(&S)", "--accel", "&"), set())
        self.assertIn(("LENGTH", "warning"), self.one("", "Settings page", "x" * 60, "--max-ratio", "3"))
        self.one("", "a <b>x</b>", "a x", "--strict")
        self.assertEqual(self.code, 1)


class Plurals(Case):
    BODY = '#, python-format\nmsgid "%%d file"\nmsgid_plural "%%d files"\n%s'

    def forms(self, *texts, **kw):
        return self.check_po(self.BODY % "".join('msgstr[%d] "%s"\n' % x for x in enumerate(texts)), **kw)

    def test_number_may_be_spelled_out_only_when_the_form_means_one_number(self):
        self.assertEqual(self.forms("eine Datei", "%d Dateien"), set())
        self.assertEqual(self.forms("jeden plik", "%d pliki", "%d plików", plural=PL, lang="pl"), set())
        self.assertIn(("PLACEHOLDER_MISSING", "error"), self.forms("один файл", "%d файла", "%d файлов", plural=RU, lang="ru"))
        self.assertIn("21", self.findings[0]["message"])
        php = self.BODY.replace("python", "php").replace("%%d", "%%s") % 'msgstr[0] "ein Artikel"\nmsgstr[1] "%s Artikel"\n'
        self.assertEqual(self.check_po(php), set())
        self.assertIn(("PLACEHOLDER_MISSING", "error"), self.forms("Datei", "Dateien"))

    def test_other_values_may_not_vanish_from_the_singular(self):
        body = '#, python-format\nmsgid "%(n)d file in %(dir)s"\nmsgid_plural "%(n)d files in %(dir)s"\nmsgstr[0] "%s"\nmsgstr[1] "%(n)d in %(dir)s"\n'
        self.assertEqual(self.check_po(body.replace("%s\"\nmsgstr[1]", "eine in %(dir)s\"\nmsgstr[1]")), set())
        self.assertIn(("PLACEHOLDER_MISSING", "error"), self.check_po(body.replace("%s\"\nmsgstr[1]", "%(n)d Datei\"\nmsgstr[1]")))

    def test_counts_and_empty_forms(self):
        self.assertIn(("PLURAL_COUNT", "error"), self.forms("%d plik", "%d pliki", plural=PL, lang="pl"))
        self.assertIn(("PLURAL_EMPTY", "error"), self.forms("%d plik", "", "%d plików", plural=PL, lang="pl"))
        self.assertEqual(self.forms("%d 個", plural="nplurals=1; plural=0;", lang="ja"), set())
        self.assertIn(("PLURAL_COUNT", "error"), self.forms("%d 個", "%d 個", plural="nplurals=1; plural=0;", lang="ja"))

    def test_header(self):
        self.assertIn(("PLURAL_RULE", "warning"), self.forms("%d файл", "%d файлы", lang="ru"))
        self.assertIn(("PLURAL_HEADER", "error"), self.forms("a %d", "%d", plural="nplurals=2; plural=n;"))
        self.assertIn(("PLURAL_HEADER", "error"), self.forms("a %d", "%d", plural=""))
        self.assertIn(("PLURAL_LANGUAGE", "info"), self.forms("%d a", "%d b", lang="tlh"))

    def test_unreachable_fourth_form_may_be_empty(self):
        four = "nplurals=4; plural=(n%10==1 && n%100!=11 ? 0 : n%10>=2 && n%10<=4 && (n%100<12 || n%100>14) ? 1 : n%10==0 || n%10>=5 || n%100>=11 && n%100<=14 ? 2 : 3);"
        self.assertEqual(self.forms("%d файл", "%d файла", "%d файлов", "", plural=four, lang="ru"), set())


class Structure(Case):
    def test_syntax_and_location(self):
        self.assertIn(("PO_SYNTAX", "error"), self.check_po('msgid "a"\nmsgstr "say "hi""\n'))
        self.assertEqual(self.findings[0]["line"], 10)
        for bad in ('msgid "a\nmsgstr "b"\n', 'msgid "a"\n', 'msgid "a"\nmsgstr "\\q"\n', 'msgid "a"\nmsgstr "b"\nmsgstr "c"\n',
                    'msgid "a"\nmsgstr[0] "b"\n', 'garbage\n', 'msgstr "b"\n'):
            self.assertIn(("PO_SYNTAX", "error"), self.check_po(bad), bad)

    def test_duplicates_respect_context(self):
        self.assertEqual(self.check_po('msgctxt "a"\nmsgid "Open"\nmsgstr "Offen"\n\nmsgid "Open"\nmsgstr "Öffnen"\n'), set())
        self.assertIn(("DUPLICATE", "error"), self.check_po('msgid "a"\nmsgstr "b"\n\nmsgid "a"\nmsgstr "c"\n'))

    def test_states(self):
        got = self.check_po('msgid "a"\nmsgstr ""\n\n#, fuzzy, c-format\nmsgid "%s"\nmsgstr "b"\n\n#~ msgid "a"\n#~ msgstr "x"\n')
        self.assertEqual(got, {("UNTRANSLATED", "warning"), ("FUZZY", "warning"), ("OBSOLETE", "info"), ("PLACEHOLDER_MISSING", "warning")})
        self.assertEqual(self.code, 0)

    def test_encoding(self):
        text = po('msgid "a"\nmsgstr "ä"\n')
        self.assertIn(("BAD_ENCODING", "error"), self.check(self.write("x.po", text.encode("latin-1"))))
        latin = text.replace("UTF-8", "ISO-8859-1").encode("latin-1")
        self.assertEqual(self.check(self.write("x.po", latin)), {("HEADER_CHARSET", "warning")})
        self.assertIn(("HEADER_CHARSET", "error"), self.check(self.write("x.po", text.replace("UTF-8", "CHARSET"))))
        self.assertIn(("HEADER_MISSING", "error"), self.check(self.write("x.po", 'msgid "a"\nmsgstr "b"\n')))
        self.assertEqual(self.check(self.write("x.po", text.encode("utf-16"))), set())
        self.assertEqual(self.code, 2)
        self.assertTrue(self.result["unreadable"])

    def test_language_mismatch_from_path(self):
        self.assertIn(("HEADER_LANGUAGE", "warning"), self.check_po('msgid "a"\nmsgstr "b"\n', name="locale/fr/LC_MESSAGES/django.po"))
        self.assertEqual(self.check_po('msgid "a"\nmsgstr "b"\n', name="po/plugin-de_DE.po"), set())

    def test_template_has_no_translation_findings(self):
        t = po('#, c-format\nmsgid "%s"\nmsgstr ""\n').replace("UTF-8", "CHARSET").replace("Language: de", "Language: ")
        self.assertEqual(self.check(self.write("x.pot", t)), {("HEADER_CHARSET", "info")})

    def test_unusual_line_separators_do_not_split_lines(self):
        self.assertEqual(self.check_po('msgid "a\u2028b\x0cc"\nmsgstr "x\u2028y\x0cz"\n'), set())

    def test_output_is_safe_and_limited(self):
        p = self.write("x.po", po("".join('#, c-format\nmsgid "%%s %d \\033[31m\u202e"\nmsgstr "x"\n\n' % i for i in range(30))))
        code, out = self.run_cli("check", "--max", "5", p)
        self.assertEqual(code, 1)
        self.assertNotIn("\x1b", out)
        self.assertNotIn("\u202e", out)
        self.assertIn("not shown: 25 error PLACEHOLDER_MISSING", out)

    def test_usage_errors(self):
        self.assertEqual(self.run_cli("check", self.path("none.po"))[0], 2)
        self.assertEqual(self.run_cli("check", self.write("de.json", {"a": "b"}))[0], 2)


if __name__ == "__main__":
    unittest.main()
