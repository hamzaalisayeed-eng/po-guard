import gettext
import json
import os
import subprocess
import sys
import unittest

from helper import Case, PL, SCRIPTS, po
import po_guard
from pog_catalog import PoFile

MESSY = po('''# Translator note   with  odd   spacing
#. extracted
#: a.py:1 b.py:22
#, python-format
msgid "Hello %(name)s"
msgstr   "Cześć %(name)s"

#, fuzzy, python-format
#| msgid "Old %(n)d"
msgid ""
"%(n)d file "
"left"
msgid_plural "%(n)d files left"
msgstr[0] "stary"
msgstr[1] ""
msgstr[2] ""
#, fuzzy
msgctxt "menu"
msgid "Open"
msgstr "Otworz"


msgid "Weird   wrap"
msgstr ""
"kept"
" as"   \t
" is"

msgid "New\\n"
"text\\n"
msgstr ""

#~ msgid "gone"
#~ msgstr "nie ma"
#~| msgid "x"
''', PL, "pl")


class Batch(Case):
    def export(self, target, *argv):
        code, _ = self.run_cli("export", target, "-o", self.path("batch.json"), "--overwrite", *argv)
        self.assertEqual(code, 0)
        self.batch = json.loads(self.read("batch.json").decode("utf-8"))
        return self.batch["items"]

    def fill(self, **by_source):
        for item in self.batch["items"]:
            text = by_source.get(item["source"].split()[0] if "key" not in item else item["key"].replace(".", "_"))
            if text is not None:
                item["translation"] = text
        self.write("batch.json", self.batch)

    def merge(self, target, *argv):
        code, out = self.run_cli("merge", target, self.path("batch.json"), "--json", *argv)
        self.result = json.loads(out) if out else None
        return code

    def test_po_round_trip(self):
        for eol in ("\n", "\r\n"):
            for tail in ("", "strip"):
                raw = MESSY.replace("\n", eol)
                raw = raw.rstrip() if tail else raw
                p = self.write("pl.po", b"\xef\xbb\xbf" + raw.encode("utf-8"))
                items = self.export(p)
                self.assertEqual([i["why"] for i in items], ["fuzzy", "fuzzy", "untranslated"])
                self.assertEqual(items[0]["keep"], ["%(n)d"])
                self.assertEqual(items[0]["translation"], ["", "", ""])
                self.assertEqual(items[1]["context"], "menu")
                self.assertIn("22", self.batch["plural_forms"]["1"])
                self.fill(**{"%(n)d": ["Został %(n)d plik", "Zostały %(n)d pliki", "Zostało %(n)d plików"], "Open": "Otwórz", "New": 'Nowy\n"tekst"\\\n'})
                before = self.read("pl.po")
                self.assertEqual(self.merge(p), 0)
                self.assertEqual(self.read("pl.po"), before, "dry run must not write")
                self.assertEqual(self.merge(p, "--write"), 0)
                expected = raw.replace("#, fuzzy, python-format", "#, python-format").replace('#| msgid "Old %(n)d"' + eol, "").replace(
                    "#, fuzzy" + eol, "").replace('msgstr[0] "stary"%smsgstr[1] ""%smsgstr[2] ""' % (eol, eol),
                    eol.join('msgstr[%d] "%s"' % x for x in enumerate(self.batch["items"][0]["translation"]))).replace(
                    '"Otworz"', '"Otwórz"').replace('text\\n"%smsgstr ""' % eol, 'text\\n"%smsgstr ""%s"Nowy\\n"%s"\\"tekst\\"\\\\\\n"' % (eol, eol, eol))
                self.assertEqual(self.read("pl.po").decode("utf-8-sig"), expected)
                self.assertEqual(self.read(os.path.basename(self.result["backup"])), before)
                self.assertEqual((self.result["changed"], self.result["unchanged_identical"]), (3, 4))

    def test_rejects_broken_placeholders_as_a_whole(self):
        p = self.write("pl.po", MESSY)
        self.export(p)
        self.fill(**{"%(n)d": ["plik %(n)d", "pliki", "%(m)d plików"], "Open": "Otwórz"})
        self.assertEqual(self.merge(p, "--write"), 1)
        self.assertIn("PLACEHOLDER_MISSING", self.result["rejected"][0]["why"])
        self.assertEqual(self.read("pl.po"), MESSY.encode("utf-8"))
        self.assertEqual(self.merge(p, "--partial", "--fuzzy", "-o", self.path("out.po")), 1)
        out = PoFile(self.path("out.po"))
        done = [e for e in out.messages if e.msgid == "Open"][0]
        self.assertEqual((done.msgstr[0], done.fuzzy), ("Otwórz", True))
        self.assertEqual(self.read("pl.po"), MESSY.encode("utf-8"))

    def test_rejects_conflicts_and_nonsense(self):
        p = self.write("pl.po", MESSY)
        self.export(p)
        self.fill(**{"Open": "Otwórz", "New": 5, "%(n)d": ["a"]})
        self.write("pl.po", MESSY.replace("Otworz", "Rozewrzyj"))
        self.assertEqual(self.merge(p, "--write"), 1)
        self.assertEqual(len(self.result["rejected"]), 3)
        self.batch["items"][1]["id"] = "0000000000"
        self.write("batch.json", self.batch)
        self.merge(p)
        self.assertIn("not in the file", self.result["rejected"][1]["why"])
        for bad in ("[]", "{", '{"items": 3}', '{"po_guard_batch": 1, "items": [1]}'):
            self.write("batch.json", bad)
            self.assertEqual(self.merge(p), 2)
        self.assertEqual(self.run_cli("merge", p, self.path("nope.json"))[0], 2)

    def test_damaged_catalog_is_not_edited(self):
        p = self.write("pl.po", MESSY + 'msgid "x"\nmsgstr "a "b""\n')
        self.assertEqual(self.run_cli("export", p)[0], 2)

    def test_export_does_not_overwrite_work(self):
        p = self.write("pl.po", MESSY)
        self.export(p)
        self.assertEqual(self.run_cli("export", p, "-o", self.path("batch.json"))[0], 2)
        self.assertEqual(self.run_cli("export", p, "-o", p, "--overwrite")[0], 2)

    def test_broken_entries_are_exported(self):
        p = self.write("pl.po", po('#, c-format\nmsgid "%s x"\nmsgstr "x"\n'))
        self.assertTrue(self.export(p)[0]["why"].startswith("broken: PLACEHOLDER_MISSING"))

    def test_json_round_trip(self):
        en = {"a": {"one": "One {{x}}", "two": "Two", "deep": {"k": "Key"}}, "n_one": "{{count}} day", "n_other": "{{count}} days", "z": "Last"}
        self.write("en.json", en)
        original = '{\r\n\t"a": { "one":"Jeden {{x}}" },\r\n\t"n_one": "{{count}} dzie\\u0144",\r\n\t"n_other" : "{{count}} dnia",\r\n\t"extra": 1.50\r\n}'
        p = self.write("pl.json", original)
        items = self.export(p, "--source", self.path("en.json"))
        self.assertEqual([i["key"] for i in items], ["a.two", "a.deep.k", "n_few", "n_many", "z"])
        self.fill(a_two="Dwa", a_deep_k="Klucz", n_few="{{count}} dni", n_many="{{count}} dni", z="Ostatni ż")
        self.assertEqual(self.merge(p, "--source", self.path("en.json"), "--write"), 0, self.result)
        text = self.read("pl.json").decode("utf-8")
        self.assertEqual(text, '{\r\n\t"a": { "one":"Jeden {{x}}", "two": "Dwa", "deep": {"k": "Klucz"} },\r\n\t"n_one": "{{count}} dzie\\u0144",'
                         '\r\n\t"n_few": "{{count}} dni",\r\n\t"n_many": "{{count}} dni",'
                         '\r\n\t"n_other" : "{{count}} dnia",\r\n\t"z": "Ostatni \\u017c",\r\n\t"extra": 1.50\r\n}')
        self.assertEqual([k for k, _ in self.check("--source", self.path("en.json"), p)], ["EXTRA_KEY"])

    def test_json_new_language_and_reject(self):
        self.write("en.json", {"a": {"b": "x {{y}}", "c": "Save"}})
        p = self.write("de.json", "{}\n")
        self.export(p, "--source", self.path("en.json"))
        self.fill(a_b="kein", a_c="Sichern")
        self.assertEqual(self.merge(p, "--source", self.path("en.json"), "--write"), 1)
        self.assertEqual(self.read("de.json"), b"{}\n")
        self.fill(a_b="ein {{y}}")
        self.assertEqual(self.merge(p, "--source", self.path("en.json"), "--write"), 0)
        self.assertEqual(self.read("de.json").decode(), '{\n  "a": {\n    "b": "ein {{y}}",\n    "c": "Sichern"\n  }\n}\n')

    def test_changed_source(self):
        self.write("old.json", {"a": "Delete {{x}}", "b": "Same"})
        self.write("en.json", {"a": "Archive {{x}}", "b": "Same"})
        p = self.write("de.json", {"a": "{{x}} l\u00f6schen", "b": "Gleich"})
        self.assertEqual(self.export(p, "--source", self.path("en.json")), [])
        self.assertEqual([i["key"] for i in self.export(p, "--source", self.path("en.json"), "--old-source", self.path("old.json"))], ["a"])
        code, out = self.run_cli("diff", self.path("en.json"), p, "--old-source", self.path("old.json"), "--json")
        self.assertEqual((code, json.loads(out)["changed"]), (1, [{"key": "a", "old": "Delete {{x}}", "new": "Archive {{x}}"}]))


class Others(Case):
    def test_diff_po(self):
        a = self.write("x.pot", po('msgid "Save the file"\nmsgstr ""\n\nmsgid "Brand new"\nmsgstr ""\n\nmsgid "Same"\nmsgstr ""\n'))
        b = self.write("de.po", po('msgid "Save the files"\nmsgstr "s"\n\nmsgid "Zebra"\nmsgstr "z"\n\nmsgid "Same"\nmsgstr "Gleich"\n'))
        code, out = self.run_cli("diff", a, b, "--json")
        d = json.loads(out)
        self.assertEqual((code, d["missing"], d["stale"], d["changed"][0]["new"]), (1, ["Brand new"], ["Zebra"], "Save the file"))
        self.assertEqual(self.run_cli("diff", b, b)[0], 0)

    def test_compile_with_python_gettext(self):
        body = ('msgid "a"\nmsgstr "\u00e4"\n\nmsgctxt "menu"\nmsgid "a"\nmsgstr "Men\u00fc-a"\n\nmsgid "%d f"\nmsgid_plural "%d fs"\n'
                'msgstr[0] "%d plik"\nmsgstr[1] "%d pliki"\nmsgstr[2] "%d plik\u00f3w"\n\n#, fuzzy\nmsgid "z"\nmsgstr "nope"\n\nmsgid "u"\nmsgstr ""\n\n#~ msgid "o"\n#~ msgstr "p"\n')
        p = self.write("pl.po", po(body, PL, "pl"))
        self.assertEqual(self.run_cli("compile", p)[0], 0)
        with open(self.path("pl.mo"), "rb") as f:
            t = gettext.GNUTranslations(f)
        self.assertEqual([t.gettext(x) for x in ("a", "z", "u", "o")], ["\u00e4", "z", "u", "o"])
        self.assertEqual(t.pgettext("menu", "a"), "Men\u00fc-a")
        self.assertEqual([t.ngettext("%d f", "%d fs", n) for n in (1, 3, 5, 22, 112)], ["%d plik", "%d pliki", "%d plik\u00f3w", "%d pliki", "%d plik\u00f3w"])
        self.assertEqual(self.run_cli("compile", p)[0], 2, "must not overwrite silently")
        bad = self.write("bad.po", po('#, c-format\nmsgid "%s"\nmsgstr "x"\n'))
        self.assertEqual(self.run_cli("compile", bad)[0], 1)
        self.assertFalse(os.path.exists(self.path("bad.mo")))

    def test_pseudo(self):
        p = self.write("m.pot", po('#, python-format\nmsgid "Hi <b>%(name)s</b> &amp; all\\n"\nmsgstr ""\n\n#, c-format\nmsgid "%d file"\nmsgid_plural "%d files"\n'
                                  'msgstr[0] ""\nmsgstr[1] ""\n\n#, python-brace-format\nmsgid "{a:>{w}} x {{y}} {b}"\nmsgstr ""\n'))
        self.assertEqual(self.run_cli("pseudo", p, "-o", self.path("xa.po"))[0], 0)
        out = PoFile(self.path("xa.po"))
        first = out.messages[0].msgstr[0]
        self.assertTrue(first.startswith("[\u0124\u00ee <b>%(name)s</b> &amp; ") and first.endswith("]\n"), first)
        self.assertEqual(len(out.messages[1].msgstr), 2)
        self.assertEqual(out.messages[2].msgstr[0].format(a=1, w=3, b="B")[:5], "[  1 ")
        en = {"a": "{n, plural, one {# file} other {# files {x}}} it''s", "b": "plain", "n": 3}
        self.assertEqual(self.run_cli("pseudo", self.write("en.json", en), "-o", self.path("xa.json"))[0], 0)
        got = json.loads(self.read("xa.json").decode("utf-8"))
        self.assertTrue(got["a"].startswith("[{n, plural, one {# \u0192\u00ee\u013c\u00e9} other {# \u0192\u00ee\u013c\u00e9\u0161 {x}}} "), got["a"])
        self.assertEqual(got["n"], 3)
        self.assertEqual(self.run_cli("pseudo", self.path("en.json"), "-o", self.path("en.json"))[0], 2)

    def test_glossary(self):
        p = self.write("de.po", po('msgid "Delete account"\nmsgstr "Konto l\u00f6schen"\n\nmsgid "Your account {account}"\nmsgstr "Ihr Zugang"\n\nmsgid "Save"\nmsgstr "Sichern"\n\n'
                                  'msgctxt "x"\nmsgid "Save"\nmsgstr "Speichern"\n\nmsgid "{account} x"\nmsgstr "y"\n'))
        code, out = self.run_cli("glossary", p, "--terms", self.write("t.csv", "source,target\naccount,Konto|Kont*\n"), "--json")
        self.assertEqual((code, [f["key"] for f in json.loads(out)["findings"]]), (1, ["Your account {account}"]))
        code, out = self.run_cli("glossary", p, "--json")
        self.assertEqual([f["code"] for f in json.loads(out)["findings"]], ["INCONSISTENT"])

    def test_plurals_and_tips(self):
        code, out = self.run_cli("plurals", "ar", "--json")
        self.assertEqual((code, json.loads(out)["header_order"]), (0, ["zero", "one", "two", "few", "many", "other"]))
        self.assertEqual(self.run_cli("plurals", "tlh")[0], 2)
        self.assertEqual(self.run_cli("tips")[0], 0)

    def test_real_process_with_narrow_console_and_isolated_mode(self):
        p = self.write("ja.po", po('#, c-format\nmsgid "%s"\nmsgstr "日本"\n', "nplurals=1; plural=0;", "ja"))
        env = dict(os.environ, PYTHONIOENCODING="ascii")
        r = subprocess.run([sys.executable, "-I", os.path.join(SCRIPTS, "po_guard.py"), "check", p], stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env, timeout=60)
        self.assertEqual((r.returncode, r.stderr), (1, b""))
        self.assertIn(b"PLACEHOLDER_MISSING", r.stdout)


if __name__ == "__main__":
    unittest.main()
