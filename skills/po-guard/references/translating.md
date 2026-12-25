# Translating interface text with context

## Before the first string

1. Run `glossary <file>` and read 20 or so finished translations. Note formal or informal address (Sie/du, vous/tu, Pan/ty),
   the words used for account, settings, sign in, and whether buttons use infinitives or imperatives. Match them, even if you would choose
   otherwise; a mixed interface reads worse than a consistent one.
2. If the catalog is empty, ask the user for the tone of address and for names that stay in English, or state what you assumed.
3. Use the batch's `context`, `notes` and `used_in`. If a string is still ambiguous, open the file named in `used_in`.

## Where short strings mislead

| Source | Ask |
|---|---|
| Open, Close, Order, Report, Post, Archive | verb on a button, noun, or state ("Open" as in not closed)? |
| New, All, None, Selected | what does it describe? Gender and number depend on the noun |
| May, Mar | month or word? |
| From, To | sender, date range or language? |
| %s, {name} at the start | person, file or product? It may need another case; rephrase so the name stays uninflected ("File: {name}") |

If the same English text needs two translations, the source needs a `msgctxt` or a second key. Tell the user; you cannot solve
that in the translation file.

## Placeholders

- Copy them exactly, including case, format (`%.2f`, `{price:.2f}`) and spaces. Never translate a name inside braces.
- Numbered placeholders let you change the order: `%2$s ... %1$s` in C and PHP, `{1} ... {0}` in str.format. Python's `%s` cannot be
  reordered; ask for `%(name)s` in the source.
- In a format string a percent sign is `%%`. "100 % de" unescaped is read as the placeholder `% d`.
- In ICU, an apostrophe directly before `{` turns the placeholder into plain text. French and Italian hit this often: write `l''{name}`
  or the typographic `l’{name}`.
- Full-width `％ ｛ ｝` and Arabic `٪` are not placeholder characters.

## ICU messages

Translate only the text in the innermost braces:

```
{count, plural, one {# file} other {# files}}              source
{count, plural, one {# plik} few {# pliki} many {# plików} other {# pliku}}   Polish
```

Add the categories your language needs and drop those it never uses. In `select`, keep the selector words exactly (`female {...}`) and
always keep `other`.

## Text details

- Keep leading and trailing spaces and newlines. They join strings together or shape terminal output.
- Keep tags and nest them the same way. `<0>...</0>` or `<link>...</link>` wraps a component: put it around the matching words.
- Use the language's own quotation marks and spacing („…“, « … », 「…」), unless existing translations do otherwise.
- Do not translate file names, commands, environment variables or code in backticks.
- Aim for a similar length on buttons and menus. `check --max-ratio 2` lists the long ones.
