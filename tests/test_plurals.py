import gettext
import json
import os
import unittest

from helper import DE, HERE, PL, RU
import pog_plurals as P

# From the GNU gettext manual, "Plural forms" (forms per language are the manual's, not computed here)
MANUAL = {
    "ja": ("nplurals=1; plural=0;", {0: 0, 1: 0, 2: 0, 100: 0}),
    "de": (DE, {0: 1, 1: 0, 2: 1, 21: 1}),
    "fr": ("nplurals=2; plural=n>1;", {0: 0, 1: 0, 2: 1}),
    "ru": (RU, {0: 2, 1: 0, 2: 1, 4: 1, 5: 2, 11: 2, 12: 2, 21: 0, 22: 1, 25: 2, 101: 0, 111: 2, 112: 2, 122: 1}),
    "pl": (PL, {0: 2, 1: 0, 2: 1, 5: 2, 12: 2, 21: 2, 22: 1, 101: 2, 102: 1, 112: 2}),
    "sl": ("nplurals=4; plural=n%100==1 ? 0 : n%100==2 ? 1 : n%100==3 || n%100==4 ? 2 : 3;", {1: 0, 2: 1, 3: 2, 4: 2, 5: 3, 101: 0, 111: 3}),
    "ar": ("nplurals=6; plural=n==0 ? 0 : n==1 ? 1 : n==2 ? 2 : n%100>=3 && n%100<=10 ? 3 : n%100>=11 ? 4 : 5;",
           {0: 0, 1: 1, 2: 2, 3: 3, 10: 3, 11: 4, 99: 4, 100: 5, 102: 5, 103: 3, 111: 4}),
}


class Expressions(unittest.TestCase):
    def test_manual_examples(self):
        for lang, (header, expected) in MANUAL.items():
            forms = P.PluralForms(header)
            self.assertEqual({n: forms.form(n) for n in expected}, expected, lang)
            self.assertEqual(P.compare_with_cldr(forms, lang)[0], "same", lang)

    def test_against_python_gettext(self):
        for expr in [h.split("plural=", 1)[1].rstrip(";") for h, _ in MANUAL.values()] + [
                "n%10==1 && n%100!=11 ? 0 : n != 0 ? 1 : 2", "n==1 ? 0 : (n==0 || (n%100 > 0 && n%100 < 20)) ? 1 : 2",
                "n == 1 || n % 10 == 3 && !(n > 20)", "(n+2)*3/2 % 4", "1 ? 0 : 1 ? 2 : 3", "n < 5 == 1", "10-3-2"]:
            other, tree = gettext.c2py(expr), P.parse_expression(expr)
            for n in list(range(300)) + [1000, 1000000]:
                self.assertEqual(P.evaluate(tree, n), int(other(n)), (expr, n))

    def test_rejects_anything_else(self):
        for bad in ["", "n ==", "n = 1", "__import__('os')", "n ? 1", "(n", "n)", "m", "1.5", "n; n", "n**2", "9" * 40, "(" * 500 + "n" + ")" * 500, "!" * 1000 + "n"]:
            with self.assertRaises(P.PluralError, msg=bad):
                P.parse_expression(bad)

    def test_header_errors(self):
        for bad in ["nplurals=2; plural=n;", "nplurals=0; plural=0;", "plural=0;", "nplurals=2;", "nplurals=2; plural=1/(n-1);"]:
            with self.assertRaises(P.PluralError, msg=bad):
                P.PluralForms(bad)


class Cldr(unittest.TestCase):
    def test_against_intl_pluralrules(self):
        """The snapshot was produced by ICU through Node's Intl.PluralRules, a separate implementation."""
        with open(os.path.join(HERE, "data", "intl_plurals.json"), encoding="utf-8") as f:
            snap = json.load(f)
        letters = {"zero": "z", "one": "1", "two": "2", "few": "f", "many": "m", "other": "o"}
        numbers, seen = snap["numbers"].split(), 0
        for kind in ("cardinal", "ordinal"):
            for locales, expected in snap[kind].items():
                for loc in locales.split():
                    got = "".join(letters[P.category(P.language(loc, kind), n, kind)] for n in numbers)
                    self.assertEqual(got, expected, (kind, loc))
                    seen += 1
        self.assertGreater(seen, 250)

    def test_suggested_headers_match_cldr_everywhere(self):
        for lang in P._load()["cardinal"]:
            header, order = P.suggest(lang)
            forms = P.PluralForms(header)
            other = gettext.c2py(header.split("plural=")[1].rstrip(";"))
            wanted = {n: cat for cat, ns in P.categories(lang).items() for n in ns}
            self.assertEqual([order[i] for i in forms.table], [wanted[n] for n in range(1001)], lang)
            self.assertEqual(forms.form(121), int(other(121)))

    def test_form_counts(self):
        used = {lang: sum(map(bool, P.categories(lang).values())) for lang in ("ar", "cy", "sl", "pl", "ru", "uk", "cs", "lt", "lv", "ro", "he", "de", "fr", "ja", "zh", "ko", "th", "vi")}
        self.assertEqual(used, dict(ar=6, cy=6, sl=4, pl=3, ru=3, uk=3, cs=3, lt=3, lv=3, ro=3, he=3, de=2, fr=2, ja=1, zh=1, ko=1, th=1, vi=1))

    def test_rare_categories(self):
        self.assertEqual(P.category("fr", 1000000), "many")
        self.assertEqual(P.categories("fr")["many"], [])
        self.assertEqual(P.category("cs", "1.5"), "many")
        self.assertEqual(P.category("en", "1.0"), "other")

    def test_language_tags(self):
        self.assertEqual([P.language(x) for x in ("pt_BR", "pt-PT", "sr@latin", "zh_Hans_CN", "iw", "in", "tlh", "", None)],
                         ["pt", "pt_PT", "sr", "zh", "iw", "in", None, None, None])


if __name__ == "__main__":
    unittest.main()
