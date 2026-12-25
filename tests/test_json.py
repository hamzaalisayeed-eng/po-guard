import unittest

from helper import Case


class I18next(Case):
    EN = {"hi": "Hello {{name}}", "item_one": "{{count}} item", "item_other": "{{count}} items"}

    def test_valid(self):
        self.assertEqual(self.check_json(self.EN, {"hi": "Hallo {{ name }}", "item_one": "ein Artikel", "item_other": "{{count}} Artikel"}), set())
        self.assertEqual(self.check_json(self.EN, {"hi": "{{name}}さん", "item_other": "{{count}}個"}, "ja"), set())
        self.assertEqual(self.check_json(self.EN, dict({"hi": "{{name}}"}, **{"item_" + c: "{{count}} x" for c in "zero one two few many other".split()}), "ar"), set())
        self.assertEqual(self.check_json(self.EN, {"hi": "{{name}}", "item_zero": "nichts", "item_one": "{{count}} A", "item_other": "{{count}} B"}), set())

    def test_missing_categories(self):
        got = self.check_json(self.EN, {"hi": "{{name}}", "item_one": "{{count}} f", "item_other": "{{count}} g"}, "ru")
        self.assertEqual(got, {("PLURAL_MISSING", "error")})
        self.assertIn("_few, _many", self.findings[0]["message"])
        self.assertEqual(self.check_json(self.EN, {"hi": "{{name}}", "item_one": "{{count}} f", "item_other": "{{count}} g"}, "fr"), {("PLURAL_MISSING", "info")})

    def test_hardcoded_one(self):
        t = {"hi": "{{name}}", "item_one": "один файл", "item_few": "{{count}} b", "item_many": "{{count}} c", "item_other": "{{count}} d"}
        self.assertIn(("PLACEHOLDER_MISSING", "error"), self.check_json(self.EN, t, "ru"))

    def test_broken(self):
        base = {"item_one": "{{count}} a", "item_other": "{{count}} b"}
        for text, code in [("Hallo {{nome}}", "PLACEHOLDER_MISSING"), ("Hallo {name}", "PLACEHOLDER_MISSING"), ("Hallo {{name}", "PLACEHOLDER_SYNTAX")]:
            self.assertIn((code, "error"), self.check_json(self.EN, dict(base, hi=text)), text)
        self.assertEqual(self.check_json(self.EN, dict(base, hi="{{- name}}")), {("PLACEHOLDER_TYPE", "warning")})
        self.assertIn(("MISSING_KEY", "error"), self.check_json(self.EN, base))
        self.assertEqual(self.check_json(self.EN, dict(base, hi="{{name}}", old="x")), {("EXTRA_KEY", "warning")})
        self.assertIn(("KEY_TYPE", "error"), self.check_json(self.EN, dict(base, hi={"x": "y"})))
        self.assertIn(("UNTRANSLATED", "warning"), self.check_json(self.EN, dict(base, hi="")))

    def test_suffix_that_is_not_a_plural(self):
        en = {"hi": "{{x}}", "reason_spam": "Spam", "reason_other": "Something else"}
        self.assertEqual(self.check_json(en, {"hi": "{{x}}", "reason_spam": "\u0421\u043f\u0430\u043c", "reason_other": "\u0414\u0440\u0443\u0433\u043e\u0435"}, "ru"), set())

    def test_nested_tags_and_duplicates(self):
        en = {"a": {"b": "See <1>docs</1> $t(x.y) {{z}}"}}
        self.assertEqual(self.check_json(en, {"a": {"b": "$t(x.y) <1>Doku</1> {{z}}"}}), set())
        self.assertIn(("TAG_UNBALANCED", "error"), self.check_json(en, {"a": {"b": "$t(x.y) <1>Doku</2> {{z}}"}}))
        self.assertIn(("DUPLICATE_KEY", "error"), self.check_json({"a": "x"}, '{"a": "1", "a": "2"}'))

    def test_folders(self):
        self.write("locales/en/common.json", {"a": "Save {{x}}"})
        self.write("locales/en/more.json", {"a": "b"})
        self.write("locales/de/common.json", {"a": "Sichern"})
        got = self.check("--source", self.path("locales/en"), self.path("locales/de"))
        self.assertEqual(got, {("PLACEHOLDER_MISSING", "error"), ("MISSING_KEY", "error")})


class Icu(Case):
    EN = {"p": "{n, plural, =0 {No files} one {# file} other {# files}} in {dir}", "g": "{who, select, male {He} female {She} other {They}} left"}

    def icu(self, p=None, g=None, lang="de"):
        return self.check_json(self.EN, {"p": p or "{dir}: {n, plural, other {# x}}", "g": g or "{who, select, male {Er} female {Sie} other {Sie}} ging"}, lang)

    def test_valid(self):
        self.assertEqual(self.icu("{dir}: {n, plural, =0 {nichts} one {eine Datei} other {# Dateien}}"), set())
        self.assertEqual(self.icu("{dir}に{n}件", lang="ja"), set())
        self.assertEqual(self.icu("{dir} {n, plural, one {# \u0444} few {# \u0444} many {# \u0444} other {# \u0444}}", lang="ru"), set())
        self.assertEqual(self.icu("{dir} l''ami {n, plural, one {{n} f} other {{n, number} fs}}", lang="de"), set())

    def test_broken(self):
        for p, code, sev in [
                ("{n, plural, one {#} other {#}}", "PLACEHOLDER_MISSING", "error"), ("{dir} {n, plural, one {#}}", "PLACEHOLDER_SYNTAX", "error"),
                ("{dir} {n, plural, eins {#} other {#}}", "PLACEHOLDER_SYNTAX", "error"), ("{dir} {n, plural, one {#} other {#}", "PLACEHOLDER_SYNTAX", "error"),
                ("{dir} {n, Plural, one {#} other {#}}", "PLACEHOLDER_SYNTAX", "error"), ("{dir} {n, plural, one {#} other {viele}}", "PLACEHOLDER_MISSING", "error"),
                ("l'{dir} {n, plural, one {#} other {#}}", "PLACEHOLDER_MISSING", "error"), ("{dir} {n}", "PLURAL_MISSING", "warning"),
                ("{dir}} {n, plural, one {#} other {#}}", "PLACEHOLDER_SYNTAX", "warning")]:
            self.assertIn((code, sev), self.icu(p), (p, self.findings))
        self.icu("l'{dir}' {n, plural, one {#} other {#}}")
        self.assertIn("apostrophe", self.findings[0]["message"])

    def test_russian_one_needs_the_number(self):
        self.assertIn(("PLACEHOLDER_MISSING", "error"), self.icu("{dir} {n, plural, one {файл} few {#} many {#} other {#}}", lang="ru"))
        self.assertIn(("PLURAL_MISSING", "warning"), self.icu("{dir} {n, plural, one {#} other {#}}", lang="ru"))

    def test_translated_selector(self):
        self.assertIn(("ICU_SELECT", "error"), self.icu(g="{who, select, mann {Er} female {Sie} other {Sie}} ging"))

    def test_format_choice(self):
        en = {"a": "l {count} b"}
        self.assertIn(("PLACEHOLDER_MISSING", "error"), self.check_json(en, {"a": "l'{count} b"}))
        self.assertEqual(self.check_json(en, {"a": "l'{count} b"}, "de", "--format", "brace"), set())
        self.write("package.json", {"dependencies": {"vue-i18n": "9"}})
        self.assertEqual(self.check_json(en, {"a": "l'{count} b"}), set())

    def test_formatjs_extraction_and_double_brace(self):
        en = {"x": {"defaultMessage": "{n, plural, one {{c} post} other {{c} posts}}", "description": "count"}}
        de = {"x": {"defaultMessage": "{n, plural, one {{c} Beitrag} other {{c} Beitr\u00e4ge}}", "description": "count"}}
        self.assertEqual(self.check_json(en, de), set())
        self.assertEqual(self.result["files"][0]["format"], "icu")


class Reader(Case):
    def test_rejects_non_json(self):
        for bad in ['{"a": 1,}', "[1]", '{"a": "b"} x', "{'a': 1}", '{"a": "x\ny"}', '{"a": NaN}', "[" * 5000, '{"a":' * 3000, "", '{"a" 1}', b'{"a": "\xff"}']:
            self.check("--source", self.write("en.json", {"a": "b"}), self.write("de.json", bad))
            self.assertEqual((self.code, len(self.result["unreadable"])), (2, 1), bad[:20])

    def test_agrees_with_stdlib(self):
        import json
        import po_guard
        doc = {"a": {"b": ["x", {"c": "\u00e9\"\\\n\u2028\U0001f600"}], "": "e"}, "n": [1, -2.5e3, True, None], "o": {}, "l": []}
        for text in (json.dumps(doc), json.dumps(doc, ensure_ascii=False, indent="\t").replace("\n", "\r\n")):
            j = po_guard.JsonFile("x.json", text.encode("utf-8"))

            def back(node):
                if node.kind == "object":
                    return {k: back(c) for k, _, c in node.value}
                return [back(c) for _, _, c in node.value] if node.kind == "array" else node.value
            self.assertEqual(back(j.root), doc)


if __name__ == "__main__":
    unittest.main()
