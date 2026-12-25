# Changelog

## 1.0.1 - 2026-12-25

- JSON integers of more than 500 digits are refused on every Python version. Before 3.9.14, Python has no limit of its
  own, so such a file was read instead of being reported as unreadable.

## 1.0.0 - 2026-12-24

First release.

- `check`: placeholders (C, Objective-C, PHP, Python, str.format, JavaScript, Drupal, i18next, ICU), plural forms against
  the header and CLDR 48, tags, newlines, spaces, encoding, duplicates, missing and leftover keys.
- `diff`: missing, stale and edited source strings.
- `export` and `merge`: a batch of only the strings needing work, merged back with everything else byte-identical.
  Translations that break placeholders are rejected, and a batch fits only the catalog it was exported from.
- `glossary`, `pseudo`, `compile` (.mo) and `plurals`.
- References on plural forms and on translating with context.
