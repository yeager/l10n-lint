# Changelog

- Keep the reviewed `fjärrresurs` word family out of the generic triple-consonant typo warning.

## [Unreleased]

- Recognize Qt positional arguments followed by abbreviated duration units such as `%1d` and `%1s`, including the spaced Swedish forms `%1 d` and `%1 s`; keep explicit C format flags strict.
- Preserve URLs in `[[URL| label]]` links when the source includes a space after the separator, and avoid treating a quoted dialog-title question mark as sentence-final when the UI noun follows it in the source.
- Accept identical Swedish plural forms for `klipp`, as the noun is invariant in singular and plural.
- Accept identical Swedish plural forms for `år`, as the noun is invariant in singular and plural.
- Skip length and boundary-punctuation comparisons for iD synonym-field instruction placeholders; their source is editor guidance, not user-facing text.
- Avoid treating placeholders after alphanumeric identifiers such as `md5` as prose percentages.
- Accept the approved `example.com` to `exempel.se` substitution and preserve ETSI technical identifiers such as `TS 119 472-3` in number typography checks.

- Recognize numeric Java MessageFormat `choice` placeholders in placeholder checks.

- Apply XLIFF flow-text line-wrapping rules consistently in newline parity warnings.
- Preserve source-matched dotted numeric identifiers in Swedish number checks (for example TLS versions and LDAP OIDs).
- Ignore XLIFF flow-text line wrapping in newline parity checks unless `xml:space="preserve"` is set or content is preformatted.
- Require matching terminal punctuation between source and translation, including punctuation kind and ellipses; treat `...` and `…` as equivalent and retain abbreviation and quote-placement exceptions.
- Ignore Markdown headings and HTML table cell boundaries in duplicate-word checks, and strip HTML entities from cross-line duplicate checks.
- Ignore Markdown pipe-table rows alongside headings and HTML table cells when detecting adjacent duplicate words.

- Exclude URLs, ISBNs and bibliography citation lines from numeric-range typography checks; their hyphens are identifiers or source metadata.
- Recognize dotted groups of three digits as Swedish thousands-separator errors, not decimal-separator errors.
- Accept the reviewed `dörrregel` compound family in the generic triple-consonant heuristic.
- Stop URL-preservation matching at a Markdown link's closing parenthesis, including when source text runs directly into the next word.
- Ignore paired Markdown underscores when checking keyboard accelerators, so italicized Swedish words beginning with å, ä or ö are not reported as mnemonics.
- Limit content-based domain terminology heuristics to short strings; long descriptions can mention several fields and otherwise produce unrelated warnings.
- Apply the `redaktör` → `redigerare` preference only when the source explicitly refers to a software editing tool, not a person's editorial profession.
- Preserve unchanged quoted source syntax examples in Swedish numeric-range checks.
- Preserve the official `OAuth 2.0` protocol name in Swedish decimal-separator checks.
- Ignore the terminal period of a single-letter abbreviation in an all-caps UI label, such as `BASE N.`, so expanded Swedish labels do not receive a false end-stop warning.
- Do not flag alphanumeric character ranges such as `(0-9)` as Swedish numeric ranges.
- Avoid classifying generic policy and civic uses of “measure” as music terminology unless the source contains other musical context.
- Recognize Qt positional placeholders joined to literal words (for example `%2Enter`) when the target preserves the same placeholder, avoiding false printf-format errors.
- Flag `plugin`, `plugins`, `plug-in`, `plug-ins` and Swedish compounds containing these forms in Swedish prose; preserve CamelCase API names, code, paths and link targets.
- Add `--allow-translated-varnames` for manually reviewed DocBook metavariables; other protected markup stays checked.
- Match false friends as complete words, recognize common forms of `aktuell`, and avoid warning when `aktuell` correctly translates `current` alongside `actual`.

## [1.23.35] - 2026-11-19

- Add a GTK app icon and use the same app ID in the launcher and About dialog.
- Accept all supported catalog types across desktop file entry points.
- Prevent overlapping GTK lint runs and stale report export.
- Escape catalog text in HTML reports.

## [1.23.34] - 2026-11-16

### Fixed

- Ignore IEC/ISO standard identifiers such as `IEC 61966-2-1` in Swedish number-range checks.


## [1.23.33] - 2026-11-14

### Added

- Support TOML localization catalogs, including nested tables and string lists.
  TOML target-only catalogs receive the same missing-translation and Swedish
  quality checks as other target-only formats, and TOML references can be
  compared by key path.

## [1.23.32] - 2026-11-04

### Fixed

- Preserve literal PO byte-escape notation such as `\\xC2\\xB0` instead of
  mistaking it for an invalid UTF-8 sequence. Consecutive real UTF-8 byte
  escapes remain decoded as one Unicode character.

## [1.23.31] - 2026-10-29

### Fixed

- Accept Swedish comma use before *och* when sentence structure calls for it.
- Accept tankstreck and properly spaced hyphens in numeric ranges; flag only malformed hyphen ranges.
- Treat the single-character ellipsis as an optional typographic alternative to three dots.
- Stop treating em dashes as errors in Swedish text.

## [1.23.30] - 2026-10-26

### Fixed

- Flag three identical consonants in Swedish compounds, including processstatus and adressspecifika.
- Keep hyphenated compounds and technical tokens exempt.

## [1.23.29] - 2026-10-25

### Packaging

- Include the Swedish gettext catalog and localized man pages in PyPI wheels.
- Load the installed catalog from the active Python environment.


## [1.23.27] - 2026-10-24

### Fixed

- Distinguish nested JSON keys named `string` from Transifex plural entries.


## [1.23.26] - 2026-10-24

### Fixed

- Support nested JSON string lists and optional null metadata without masking translation checks.


## [1.23.24] - 2026-10-23

### Fixed

- Recognize the invariant Swedish plural `översättare`.

## [1.23.23] - 2026-10-23

### Fixed

- Honor translator comments that guarantee an unreachable singular plural form.

## [1.23.22] - 2026-10-23

### Fixed

- Recognize the invariant Swedish plural `tillägg` and ISO encoding identifiers such as `ISO-8859-1`.

## [1.23.21] - 2026-10-23

### Fixed

- Recognize invariant Swedish plurals ending in `språk`, including compounds such as `aviseringsspråk`.

## [1.23.20] - 2026-10-23

### Fixed

- Recognize the invariant Swedish plurals `fel` and `språk`.

## [1.23.19] - 2026-10-23

### Fixed

- Recognize the invariant Swedish plural `förslag`.

## [1.23.18] - 2026-10-23

### Fixed

- Recognize Swedish invariant plurals `ord` and `tecken`.

## [1.23.17] - 2026-10-23

### Fixed

- Recognize common Swedish invariant plural nouns such as `projekt` and `användare`.

## [1.23.16] - 2026-10-23

### Fixed

- Preserve source-defined PPD `REF:` page references, including their numeric range punctuation.

## [1.23.15] - 2026-10-23

### Fixed

- Do not turn Fluent runtime placeholders into synthetic repeated words during target-only checks.

## [1.23.14] - 2026-10-23

### Added

- Add Fluent (`.ftl`) catalog support with target-only checks for localized message values and attributes.

## [1.23.13] - 2026-10-21

### Fixed

- Do not report intentionally empty `read-only` PO entries as missing translations.

## [Unreleased]

## [1.23.12] - 2026-10-20

- Add Microsoft ResX support for target-only Swedish checks, including empty values and line-accurate diagnostics.

## [1.23.11] - 2026-10-19

- Enforce PHP printf placeholder contracts, including escaped literal percent signs.


## [1.23.10] - 2026-10-19

- Keep singular and plural format contracts separate when they use different numbers of placeholders.

## [1.23.9] - 2026-10-19

- Use the plural source format contract when an upstream PO entry has incompatible singular and plural printf conversions.

## [1.23.8] - 2026-10-18

- Add regression coverage for CLI handling of connection reset errors.

## [1.23.7] - 2026-10-14

- Preserve a standalone CLI `?` metavariable when the source uses the same syntax.


## [1.23.6] - 2026-10-14

- Accept Swedish `strftime` time punctuation such as `%H.%M.%S,%f` for an English `%H:%M:%S.%f` source.

## [1.23.5] - 2026-10-14

- Do not mistake ISO 8601 dates such as `1970-01-01` for Swedish numeric ranges.

- Do not flag Swedish dashes that must be preserved because the source uses the
  same character as syntax or layout.

## [1.23.3] - 2026-10-14

- Preserve an ASCII ellipsis when the source string uses one, avoiding a false Swedish typography warning for source-constrained UI labels.

## [1.23.2] - 2026-10-08

- Accept the established Swedish compound `processstatus` without a typo warning.

- Avoid Swedish false positives for generic UI notes, symbolic runtime keys and
  terminal punctuation enclosed by closing XML/HTML tags.
- Treat equivalent CRLF and LF line endings as the same escaped newline shape.

## [1.23.0] - 2026-10-04

- Add Dart/Flutter ARB catalog support and document it in the README.
- Improve XLIFF context checks and recognize relocated import mnemonics.
- Avoid false URL preservation warnings.
- Protect additional DocBook function and identifier content, detect changes to protected markup, and allow reordered protected values in Swedish sentences.
- Recognize single-digit Swedish times and equivalent 12-hour and 24-hour clock notation, including Swedish dot punctuation.

## [1.22.6] - 2026-10-03

- Recognize Swedish `tupplur` as the idiomatic equivalent of “forty winks”.

## [1.22.5] - 2026-10-03

- Treat English comma-grouped and Swedish space-grouped thousands as the same number.

## [1.22.4] - 2026-10-03

- Do not flag a repeated word when it appears on opposite sides of a sentence boundary.

## [1.22.3] - 2026-10-03

- Preserve intentional repeated song text when source punctuation separates repeated words.

## [1.22.2] - 2026-10-03

- Keep intentional translated sound-effect repetitions when the source repeats a sound effect.

## [1.22.1] - 2026-10-03

- Accept Swedish cardinal words through twelve in number checks.

## [1.22.0] - 2026-10-03

- Add Swedish quote, number-grouping, percent-spacing and range-dash checks.
- Flag spaces before Swedish punctuation.
- Avoid treating personnel `staff` as a music-staff context.

## [1.21.8] - 2026-10-03

- Flag commas immediately before `och` in Swedish translations.

## [1.21.7] - 2026-09-28

- Preserve nested Texinfo markup while checking Python-format fields.
- Accept translated command metavariables enclosed in angle brackets.
- Remove Crowdin and XLIFF context prefixes before linguistic checks, while reporting prefixes that leak into visible translations.

## [1.21.6] - 2026-09-21

- Keep boundary-character checks accurate when runtime placeholders move or are adjacent to punctuation.
- Accept Swedish words for single-digit source numbers in numeric checks.

## [1.21.5] - 2026-09-21

- Report source/translation boundary-character mismatches for manual review, preserving quote-style and ellipsis equivalents. This catches missing or extra layout punctuation without making intentional list formatting an error.

## [1.21.4] - 2026-09-19

- Fix CI coverage for JSON placeholder checks and Swedish compound spelling.
- Add triple-consonant typo checks for Swedish compounds.

## [1.21.3] - 2026-09-19

- Recognize attached integer time units and ignore prose percentages even when marked as `c-format`.
- Skip placeholder comparison against standalone JSON key names, while still validating explicit source/translation entries.
- Preserve Patron subscription tier names without domain-terminology warnings.

- Require a plural header only when a catalog has plural entries; continue checking malformed headers that are present.
- Recognize matching printf argument contracts with attached literal suffixes in catalogs decompiled by `msgunfmt`, while preserving type, count and prose-percentage checks.
- Avoid treating hyphenated prose and numeric ranges as command-line options.
- Exclude unchanged source tokens such as IEEE, PPP, pppd and III from the Swedish triple-letter heuristic; keep explicit spelling corrections active.

## [1.21.2] - 2026-09-19

- Flag three identical consecutive letters in Swedish text as a likely spelling error; Swedish compound spelling normally reduces the sequence to two, for example `process + status` → `processtatus`.
- Document Computer Swedens IT-ord as the first terminology source for IT terms, with Svenska Akademiens ordböcker, TEPA, IATE, Rikstermbanken and ISOF as supporting sources.

## [1.21.1] - 2026-09-19

- Add incremental pull-request linting, translation memory and project terminology policies.
- Report bidi controls and Unicode normalization issues, validate CLDR JSON plural categories, and require the XLIFF 2.x namespace.
- Complete Swedish PO metadata headers.

## [1.21.0] - 2026-09-19

- Add XLIFF 1.2/2.x and JSON catalog parsing to the CLI, GTK interface, catalog comparison, URL and GitHub inputs.
- Validate JSON plural forms, report JSON source lines, and support `json-format` project policies.
- Recognize ICU MessageFormat plural/select variables without misparsing them as Python braces (#9).
- Recognize gettext portable integer placeholders such as `%<PRIu64>`.

## [1.20.3] - 2026-09-17

- Ignore intentionally empty Qt TS source/translation keys instead of reporting missing translations (#8).
- Require an explicit menu context before requiring `File` → `Arkiv`; preserve valid labels and command categories translated as `Fil` (#8).
- Add Qt TS and contextual-terminology regressions for the FreeCAD reports.

## [1.20.2] - 2026-09-17

- Exclude the `yyyy` year token from typo warnings without hiding spelling mistakes or changing date/placeholder validation (#6).
- Require an explicit menu context before recommending `Visa` for `View` (#7).
- Restrict `linje` → `rad` recommendations to command-line and code/text-line contexts; preserve geometric terminology and unrelated compounds (#7).
- Add PO/Qt TS regressions and installed-package checks for both reports.

## [1.20.1] - 2026-09-17

- Fix false printf mismatches for prose percentages without format flags (#3, #5).
- Preserve full printf checks for explicitly flagged entries and infer unambiguous conversions in unflagged entries.
- Exclude reST math roles and inline literal brace delimiters from Python-format parsing, while still checking real fields inside code spans and beside markup (#4).
- Replace the missing APT key URL with the current key and a scoped signed-by source, including migration instructions (#2).
- Add documentation-format regressions and gettext validation to the Python test matrix.

## [1.20.0] - 2026-09-17

- Reject invalid PO/TS syntax and missing inputs; never silently pass incomplete scans.
- Parse PO escapes strictly and validate each plural/Qt translation variant.
- Compare typed printf arguments, Python fields and Qt placeholders; handle positional reordering.
- Share rule IDs and input handling across CLI/GTK; fix URL and GitHub desktop scans.
- Implement actual rule selection, validated TSV glossaries and TOML project configuration.
- Add baseline filtering, source catalog comparison, SARIF reports and reviewable PO fixes.
- Discover GitHub default branches and pin file downloads to the scanned revision.
- Add end-to-end regression tests, clean wheel checks and pull-request CI.
- Align runtime/package versions and ship the new project module in package builders.


## [1.19.0] - 2026-03-07

### Added
- **Weblate-inspired quality checks** — 10 new checks based on Weblate's quality framework:
  - `zero-width-space` — Detects invisible Unicode characters (zero-width space, LTR/RTL marks, BOM) added in translation
  - `end-stop-mismatch` — Ensures period punctuation matches between source and translation (with abbreviation exceptions)
  - `ellipsis` — Suggests typographic ellipsis (…) instead of three dots (...) 
  - `xml-tags-mismatch` — Verifies XML/HTML tags match between source and translation
  - `duplicate-words` — Enhanced duplicate detection with Swedish exceptions ("i i", "på på") and triple-word detection
  - `same-plurals` — Warns when all plural forms are identical but source forms differ
  - `punctuation-mismatch` — Extended punctuation matching for :, ;, !, ? characters
  - `url-preservation` — Ensures URLs from source are preserved in translation
  - `escaped-newline-count` — Validates \\n count matches between source and translation
  - `max-length-ratio` — Warns when translation exceeds 3x source length (excluding short strings)

## [1.16.0] - 2026-02-19

### Fixed
- **duplicate** rule now respects `msgctxt` — entries with same msgid but different msgctxt are no longer flagged as duplicates (reported by Anders Jonsson)
- **mixed-quotes** no longer triggers on strings with HTML attributes (`href="..."`) where straight quotes inside tags are expected alongside typographic quotes in text
- **keyboard-shortcut-missing** no longer treats HTML entities (`&amp;`, `&lt;`, etc.) as keyboard accelerators

## [1.15.6] - 2026-02-15

### Changed
- Untranslated numbers (`numeric-mismatch`) downgraded from WARNING to INFO
- Number localization (`number-localization`) downgraded from WARNING to INFO

### Fixed
- Printf positional args (`%1$s`, `%2$d`) no longer trigger false currency warnings — `$` in format specifiers is not currency

## [1.15.5] - 2026-02-15

### Added
- New `--format gnu` / `-f gnu` output format — Emacs compilation-mode compatible (`file:line: severity: message`)

### Fixed
- Double-spaces check now only flags double spaces between words, ignoring leading indentation (e.g. man page formatting like `"  -a, --multiple\n"`)

## [1.15.4] - 2026-02-15

### Fixed
- Fixed false trailing-whitespace warnings on strings ending with `\n` (now only flags actual spaces/tabs)
- Fixed CLI translations not loading on Fedora/RPM installs (added `/usr/share/locale` to search paths)
- Removed stray `.po` and `.po~` files from locale directory — only `.mo` files are now shipped in packages

## [1.14.9] - 2026-02-07

### Fixed
- **l10n-lint-gtk 1.2.9** - Metadata parsing fix
  - Last-Translator and PO-Revision-Date now display correctly in the GTK interface

## [1.14.8] - 2026-02-06

### Fixed
- **l10n-lint-gtk 1.2.8** - Menu and translation improvements
  - Set menu button as primary for better popover behavior
  - Keep menu button reference to prevent GC issues
  - Translated missing "HTML tags mismatch" string to Swedish

## [1.14.7] - 2026-02-06

### Fixed
- **l10n-lint-gtk 1.2.7** - Critical fixes
  - Fixed "L10nLinter has no attribute 'lint'" - method is lint_file()
  - Fixed ampersand markup error in Swedish translation
  - About dialog already exists with full project info and copyright

## [1.14.6] - 2026-02-06

### Fixed
- **l10n-lint-gtk 1.2.6** - Fix gettext function shadowing
  - Fixed "UnboundLocalError: cannot access local variable '_'" in PreferencesWindow
  - Variable `_` used to ignore tuple values was shadowing gettext function

## [1.14.5] - 2026-02-06

### Fixed
- **l10n-lint-gtk 1.2.5** - Module import fix
  - Fixed "ModuleNotFoundError: No module named 'l10n_lint'" when installed via deb package
  - l10n-lint now also installed as Python module in /usr/share/l10n-lint/
  - Added /usr/share/l10n-lint to module search path

## [1.14.4] - 2026-02-06

### Fixed
- **l10n-lint-gtk 1.2.4** - Complete Swedish translation
  - All menu items translated (Preferences, About, Quit, Keyboard Shortcuts)
  - All GTK interface strings translated (170+ strings)
  - All lint rule names and descriptions translated
  - All error messages and status texts translated

## [1.14.3] - 2026-02-06

### Added
- **l10n-lint-gtk 1.2.3** - Major feature update:
  - **Lint rule preferences** - Choose which checks to run (Preferences → Lint Rules)
  - **File metadata panel** - Shows language, last translator, revision date, project info
  - **Statistics display** - Entries, translated, untranslated, fuzzy counts
  - **Rule filter dropdown** - Filter issues by specific rule type
  - **Quick actions** - Enable all / Disable all / Reset defaults buttons
  - **Better file type detection** - Distinguishes between .po and .ts files
  - **Settings persistence** - Saves configuration to ~/.config/l10n-lint/settings.json
  - **Improved drag & drop** - Shows metadata immediately when file is dropped

### Changed
- Preferences window redesigned with grouped lint rule toggles
- File filter in open dialog now defaults to localization files (*.po, *.ts)

## [1.14.2] - 2026-02-06

### Added
- **l10n-lint-gtk 1.2.2** - Drag and drop support
  - Drop .po or .ts files directly onto window to lint them
  - Auto-starts linting when file is dropped
  - Visual feedback during drag operation
  - Also accepts directories

## [1.14.1] - 2026-02-06

### Fixed
- **l10n-lint-gtk 1.2.1** - Fixed ModuleNotFoundError when running installed package
  - GTK interface now searches multiple paths for l10n_lint module
  - Works with both system packages and local development installs

## [1.14.0] - 2026-02-05

### Added
- **l10n-lint-gtk 1.2.0** - Major GTK interface improvements:
  - Sidebar with recent files history
  - Filter bar (filter by severity, search issues)
  - Statistics panel (files, entries, translated, untranslated, fuzzy)
  - Export reports (HTML, JSON, plain text)
  - Preferences dialog
  - Keyboard shortcuts (Ctrl+O, Ctrl+Return, Ctrl+E, Ctrl+Q)
  - Clickable issues with copy-to-clipboard
  - Progress indicator with file names
  - GitHub repository support directly in GUI
  - Full i18n support (47 languages)

### Changed
- GTK interface now available as separate `l10n-lint-gtk` package

## [1.13.1] - 2026-02-05

### Fixed
- Fixed xgettext warning about embedded URL in translatable string
- Epilog examples are now properly separated from translatable text

## [1.13.0] - 2026-02-05

### Added
- **GTK launch flag** (`-G/--gtk`): Launch graphical interface from CLI
  - `l10n-lint -G` starts the GTK interface
  - `l10n-lint -G file.po` starts GTK with file pre-loaded
  - Works with both local dev and system-installed versions

## [1.12.0] - 2026-02-05

### Added
- **GTK translations** – Full i18n support for GTK interface
  - 47 languages supported (same as CLI)
  - Gettext integration with shared .po/.mo files

### Changed
- GTK version bumped to 1.1.0

## [1.11.0] - 2026-02-05

### Added
- **GTK graphical interface** (`l10n-lint-gtk`):
  - Modern GTK4/libadwaita interface
  - File browser for selecting files/directories
  - Real-time linting with progress indicator
  - Color-coded issue display (errors, warnings, info)
  - Summary statistics
  - About dialog with version info
  - Run with: `python3 l10n_lint_gtk.py`

## [1.10.0] - 2026-02-05

### Added
- **URL support**: Lint files directly from HTTP(S) URLs
  - Auto-detects URLs in path arguments
  - Supports both `.po` and `.ts` files
  - Example: `l10n-lint https://example.com/locale/sv.po`
- Verbose mode shows fetch timing for URL files

## [1.9.0] - 2026-02-05

### Added
- **Enhanced verbose mode** (`-V/--verbose`):
  - Entry count per file
  - Issue breakdown by rule (top 10)
  - Processing speed (files/sec, entries/sec)
  - Info-level issue count
- `entries_checked` tracking in LintResult
- `issues_by_rule()` method for rule statistics
- `info_count` property in LintResult

## [1.8.0] - 2026-02-04

### Added
- Test suite with test files for all 22 lint rules
- tests/test_all_rules.po - PO file testing all rules
- tests/test_vanished.ts - TS file testing vanished rule

### Fixed
- escaped-chars-mismatch now counts actual newlines/tabs after parsing
- Expanded COMMON_ENGLISH with UI words (click, button, save, etc.)

### Changed
- escape-chars check now reports count differences (e.g., "\n: 2→1")

## [1.7.0] - 2026-02-04

### Added
- HTML report output (`-f html`)
- JSON report output (`-f json`)
- Output to file (`-o/--output FILE`)
- 45 language translations

### Changed
- Improved Swedish translations

## [1.6.0] - 2026-02-04

### Added
- 16 new lint rules including:
  - inconsistent-punctuation
  - inconsistent-capitalization
  - trailing-whitespace
  - double-spaces
  - mixed-quotes
  - html-tag-mismatch
  - escaped-chars-mismatch
  - keyboard-shortcut-missing
  - nordic-accelerator
  - numeric-mismatch
  - untranslated-words
  - repeated-words
  - source-equals-translation
  - option-value-missing
