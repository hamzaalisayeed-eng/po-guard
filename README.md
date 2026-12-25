# po-guard

A Claude Code skill for software translation files: gettext `.po`/`.pot`, and JSON locale files for i18next, ICU MessageFormat,
FormatJS, next-intl and vue-i18n. It finds the translation mistakes that break the app, and lets Claude add or repair
translations without disturbing the rest of the file.

A translation can read perfectly and still crash the program: `%(name)s` became `%(nome)s`, a Russian plural has two forms instead of
three, an apostrophe before `{count}` turned it into plain text. Those are mechanical errors, so a script checks them. Claude does
the translating.

| Command | What it does |
|---|---|
| `check` | Placeholders, plural forms, tags, newlines and spaces, encoding, duplicates, missing and leftover keys |
| `diff` | Strings that are missing, stale, or whose source text changed |
| `export` / `merge` | Writes a small batch of only the strings needing work, then puts the translations back |
| `glossary` | Checks terms against a CSV, or lists source texts translated in several ways |
| `plurals` | Plural categories of a language, and a matching `Plural-Forms` header |
| `pseudo` | Makes an accented, longer copy of the source for layout testing |
| `compile` | Writes a `.mo`, and refuses while the catalog has errors |

Python 3.9+, standard library only. No network, keys or telemetry.

## What it looks like

```
shop-pl_PL.po:19: error PLACEHOLDER_MISSING: [%s item in your cart] msgstr[2]: lost %s (this form is used for n = 0, 5, 6, 7, ...)
shop-pl_PL.po:27: error PLACEHOLDER_EXTRA: [Save %d%% today] has % d, which the source does not supply
shop-pl_PL.po:31: error TAG_UNBALANCED: [Read our <a href="%s">privacy policy</a>.] <a> is never closed
```

Every finding has a stable code, a line and a severity, followed by why it matters and how to fix it. `--json` gives
the same for scripts and CI.

## Install

```bash
npx skills add hamzaalisayeed-eng/po-guard
```

Or as a plugin, inside Claude Code:

```
/plugin marketplace add hamzaalisayeed-eng/po-guard
/plugin install po-guard@po-guard
```

Or copy `skills/po-guard` into `~/.claude/skills/` (all projects) or `.claude/skills/` (one project).

## Quick start

Ask Claude something like:

- "Check our translation files and tell me what would break."
- "Fill in the missing Polish strings in `locale/pl/LC_MESSAGES/django.po`."
- "Add Arabic to `locales/`, with all plural forms."

Or run it yourself (`python3` on macOS and Linux if `python` is missing):

```bash
python po_guard.py check locale/                                       # every .po in a folder
python po_guard.py check --source locales/en.json locales/de.json locales/ru.json
python po_guard.py export locales/ru.json --source locales/en.json -o batch.json
python po_guard.py merge locales/ru.json batch.json --source locales/en.json            # shows what would change
python po_guard.py merge locales/ru.json batch.json --source locales/en.json --write    # writes, keeps a .bak
```

Exit codes: 0 fine, 1 problems found or items rejected, 2 bad usage or a file that could not be read. In CI, run `check`; add
`--strict` to fail on warnings as well.

## Best practices

**Use it when** you translate, update or review locale files, or when one language crashes or shows raw `{name}`.
**Skip it for** documents, marketing pages and subtitles.

### Prompts that work well

- "Update the German and French catalogs. Use formal address, keep 'Workspace' in English, and mark everything you translate as
  fuzzy so our reviewer sees it."
- "Here is a pull request from our translators. Check it for anything that would crash, and list what is only unfinished."
- "`compilemessages` fails for `he`. Find out why and fix it."
- "I edited some English texts in `en.json` since the last release. Find which translations are now out of date."

### Habits that pay off

1. **Say which library you use** if the project has no `package.json` near the locale files. `{name}` means different things in ICU and vue-i18n.
2. **Update the catalog from the code first** (`makemessages`, `pybabel update`, `msgmerge`, `wp i18n update-po`). po-guard works on
   the strings in the file.
3. **Give a glossary** as a CSV with `source,translation`. Use `stem*` for inflected languages and `one|two` for alternatives.
4. **Try the pseudo-locale before translating.** Text that stays plain was never extracted, and a missing `]` means it is cut off.
5. **Have a fluent speaker read new translations.** No check here judges meaning.

### Common mistakes

- **Treating "no errors" as "good translation".** It means the structure is intact.
- **Leaving out the number in Russian or Ukrainian `one`.** That form is also shown for 21 and 31.
- **Changing `Plural-Forms` alone.** Every plural entry then has the wrong number of forms.
- **Reading `SAME_AS_SOURCE` as an error.** "Status" is also German.

## How merge protects your file

It replaces only the `msgstr` lines (and the fuzzy mark) of the entries in the batch, or the single JSON values. Comments, line wrapping,
key order, line endings and escapes elsewhere are copied as they were. Before writing, it reads the result back and compares
every other entry with the original; if anything differs, it writes nothing. By default it shows the result without writing, and `--write`
keeps a `.bak`.

A batch goes back only into the file and language it was exported from. `--from-other-file` allows a moved or copied catalog of the same language, `--change-language` another language. An item is rejected if it loses a value or breaks a placeholder, tag, newline or plural form, if its source text changed, or if somebody edited the
translation after the export. One rejected item stops the whole batch unless you pass `--partial`.

## Compared with other skills

| | Focus | What po-guard adds |
|---|---|---|
| [localazy/awesome-localization-skills](https://github.com/localazy/awesome-localization-skills) `i18n-lint-catalogs` | Read-only lint for many formats (Android, iOS, XLIFF, ARB and more) | Evaluates the `Plural-Forms` expression, finds plural forms that need the number, and edits files safely |
| [munimtechnologies/l10n-guard](https://github.com/munimtechnologies/l10n-guard) | Checks for many formats, strong on Android and Java | The same, plus batches, glossary and `.mo` |
| [babelize/skills](https://github.com/babelize/skills) `sync-translations` | Fills gaps with a Node command-line tool | No tool to download; lossless merge that refuses broken text |
| [cosmix/loom](https://github.com/cosmix/loom) `loom-i18n` | Advice on designing for translation | Runnable checks |
| [mralaminahamed/wp-dev-skills](https://github.com/mralaminahamed/wp-dev-skills) `wp-i18n-workflow`, [drupaltools/skills](https://github.com/drupaltools/skills) `drupaltools-translations` | WordPress and Drupal workflow | Verification of the resulting `.po` files |

For Android, iOS, XLIFF, Flutter or Java files, use one of the first two. If you have GNU gettext installed, `msgfmt -c` is still
the final word on a `.po`; po-guard explains the problem, covers strings without a format flag, and compares plural rules with CLDR.

## How it was checked

- The tests compare plural rules with `Intl.PluralRules` for the 226 CLDR 48 locales that Node supports, and header expressions with Python's own
  `gettext`.
- During development it read all 1,272 `.po` files in the Django 5.2.8 source package. A sample of 260 files parsed exactly as polib
  parses them (one deliberately invalid test file aside), and 1,916 random edits were confirmed with polib.
- Its ICU parser agreed with FormatJS's parser on 16,020 of 16,024 messages, made from Mastodon's locale files and damaged copies of them.
  The remaining four were damaged copies of one message with a stray brace inside a time style.

## Troubleshooting

| Problem | Fix |
|---|---|
| Many placeholder errors in a vue-i18n project | Pass `--format brace` |
| `SOURCE_FORMAT` notes | The source string is not valid for its format, often a wrong `#, c-format` flag. Those strings are not checked |
| `language is unknown` | Pass `--lang pl` |
| `this batch was exported from another file` or `is for language ...` | Export again from the right file. If you moved or copied the catalog on purpose, add `--from-other-file`; for a different language, such as `pt` into `pt_BR`, `--change-language` as well |
| `fix this first; a damaged file cannot be edited safely` | Correct the syntax or encoding error on the line shown |
| A rejected translation is right | `merge --accept <id>`, after reading the reason |

## Limitations

- It checks structure, not meaning, grammar or tone.
- Two unnumbered placeholders of the same type (`%s ... %s`) swapped in a translation cannot be detected.
- For PO: C, Objective-C, PHP, Python, str.format and JavaScript formats. Entries with other flags are listed as not checked.
- `#` inside a `select` inside a `plural` is reported because ICU and FormatJS print it literally. messageformat.js replaces it by default.
- A very large ICU message (over 3,000 combinations of choices) is reported as not fully checked.
- vue-i18n pipe plurals, i18next v3 plurals and custom i18next prefixes are not checked for completeness. JSON files must be strict JSON; YAML,
  JS and TS locale files are not read.
- Missing list items in JSON are reported but not merged.
- `diff` on `.po` files matches edited strings by similarity, which is a guess.
- `glossary` compares text, not grammar, so inflected words need `stem*`.
- `compile` writes `.mo` files without the optional hash table; loaders then use binary search.
- `merge` does not update `PO-Revision-Date`.
- Developed on Windows 11; see the tests workflow for other platforms.

## Development

```bash
python -m unittest discover -s tests
```

## Uninstall

Delete the `po-guard` skill folder, or run `/plugin uninstall po-guard@po-guard`. It keeps no state elsewhere; `.bak` files next to
your catalogs are yours to delete.

## Credits

Ideas were informed by the skills above and by GNU gettext's `msgfmt -c`, whose tolerance for
plural forms that cover few numbers is followed here, with a note or warning added. Plural data comes from Unicode CLDR under the
[Unicode licence](skills/po-guard/scripts/UNICODE-LICENSE.txt). The code and text here are original. MIT licence.
