# Plural forms

## Two systems

**gettext** numbers its forms. The header gives how many there are and a C expression that picks one:

```
Plural-Forms: nplurals=3; plural=(n==1 ? 0 : n%10>=2 && n%10<=4 && (n%100<10 || n%100>=20) ? 1 : 2);
```

`msgstr[1]` means whatever the header of *that file* says. Two catalogs for one language can use different orders.

**CLDR** names them: zero, one, two, few, many, other. ICU MessageFormat, `Intl.PluralRules`, i18next v4 and FormatJS use these names.
They are keywords and are never translated. `one` means "the category that 1 belongs to", not "exactly 1".

po-guard ships the CLDR 48 rules. `plurals <lang>` prints the categories, sample numbers and a matching gettext header.

## Whole numbers by language (CLDR 48)

| Language | Forms | Which numbers |
|---|---|---|
| Japanese, Chinese, Korean, Vietnamese, Thai, Indonesian | 1 | all numbers |
| English, German, Dutch, Swedish, Italian, Spanish, Turkish | 2 | 1; the rest |
| French, Brazilian Portuguese | 2 | 0 and 1; the rest |
| Russian, Ukrainian | 3 | 1, 21, 31...; 2-4, 22-24...; 0, 5-20, 25-30... |
| Polish | 3 | 1 only; 2-4, 22-24...; 0, 5-21, 25-31... |
| Czech, Slovak | 3 | 1; 2-4; the rest |
| Lithuanian | 3 | 1, 21...; 2-9, 22-29...; 0, 10-20... |
| Slovenian | 4 | 1, 101...; 2, 102...; 3-4, 103-104...; the rest |
| Arabic | 6 | 0; 1; 2; 3-10, 103-110...; 11-99, 111-199...; 100-102, 200-202... |

## Traps

- **Russian and Polish differ at 21.** Russian uses the first form again, Polish does not. Hence "one file" without a number is fine in
  Polish and wrong in Russian.
- **French and Brazilian Portuguese `one` covers 0 and 1.** "Un fichier" without the number is common and accepted style, though 0 then reads
  as "one". po-guard notes it. It warns when a form for 2 to 4 numbers, or for decimals and millions, leaves the number out, and
  reports an error when the form covers many numbers. `msgfmt -c` accepts an omission in any form used for fewer than 5 of 0 to 1000.
- **Categories used only for decimals or very large numbers.** Polish and Russian `other` covers decimals (1.5), Czech `many` too.
  French, Spanish, Italian and Portuguese `many` covers exact millions ("1 000 000 de fichiers"). po-guard reports these as notes. gettext
  headers normally leave them out, because `ngettext` takes whole numbers only.
- **European and Brazilian Portuguese differ at 0.** CLDR has a separate `pt_PT` rule.
- **Hebrew:** CLDR 48 has three categories (1; 2; the rest). The gettext manual lists two forms, and older catalogs have four.
- **Latvian order.** The gettext manual puts numbers ending in 1 first and zero last, and groups 10-20, 30, 40...
  differently from CLDR.
- **`_zero` in i18next** is honoured for exactly 0 in every language, although few languages have the CLDR category. In ICU, write `=0`.
- **Changing nplurals** alone makes every existing plural entry invalid (msgfmt: wrong number of plural forms). Expect to edit every plural entry.
- **i18next v3** used `key_plural` and `key_0`, `key_1`. po-guard does not verify completeness for those.

## Sources

- Categories and rules: Unicode CLDR release 48, `common/supplemental/plurals.xml` and `ordinals.xml`,
  https://github.com/unicode-org/cldr/tree/release-48/common/supplemental
- Meaning of the rules: UTS #35 part 3, Language Plural Rules,
  https://www.unicode.org/reports/tr35/tr35-numbers.html#Language_Plural_Rules
- gettext header and its table of languages: https://www.gnu.org/software/gettext/manual/html_node/Plural-forms.html
