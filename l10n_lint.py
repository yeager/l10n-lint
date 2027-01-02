#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# SPDX-License-Identifier: GPL-3.0-or-later
# l10n-lint - Linter for localization files
# Copyright (C) 2026 Daniel Nylander <daniel@danielnylander.se>
"""
l10n-lint - Linter for localization files (.po, .ts, .xlf/.xliff, .json/.arb, .toml)

Checks for:
- Missing translations (empty msgstr)
- Fuzzy entries
- Placeholder mismatches (%s, %d, {0}, {1}, etc.)
- String length issues
- Duplicate entries
- Invalid syntax
"""

import argparse
import gettext
from html import escape, unescape
import json
import locale
import os
import re
from collections import Counter
import sys
import tempfile
import time
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Generator, Optional
from urllib.parse import urlparse

# Keep shared data classes identical when invoked as a script.
if __name__ == '__main__':
    sys.modules.setdefault('l10n_lint', sys.modules[__name__])

__version__ = "1.23.39"
# ARB is Dart's Application Resource Bundle format.  It is JSON with
# ``@key`` metadata members, which JSONParser already understands.
L10N_EXTENSIONS = frozenset({'.po', '.ts', '.xlf', '.xliff', '.json', '.arb', '.toml', '.ftl', '.rc', '.properties', '.xml', '.strings', '.resx', '.tbx'})
# Project manifests are TOML, but they are configuration rather than locale
# catalogs.  Avoid treating them as translations during directory and GitHub
# discovery; callers can still lint an explicit TOML file when appropriate.
NON_L10N_TOML_FILENAMES = frozenset({'pyproject.toml', 'cargo.toml'})


def is_l10n_path(path) -> bool:
    path = Path(path)
    return (path.suffix.lower() in L10N_EXTENSIONS
            and not (path.suffix.lower() == '.toml' and path.name.lower() in NON_L10N_TOML_FILENAMES))

# IPP/CUPS catalogs use technical identifiers (for example
# ``transmission-status.3``) as msgids and store the human-readable English
# label separately.  Those identifiers are context, not source prose.
SYMBOLIC_MESSAGE_KEY = re.compile(r'^[a-z][a-z0-9]*(?:[._-][a-z0-9]+)+$')

# Translation setup
DOMAIN = "l10n-lint"

# Look for locale in multiple places
_possible_locale_dirs = [
    Path(__file__).parent / "locale",  # Development / pip install -e
    Path(sys.prefix) / "share/l10n-lint/locale",  # pip data-files install
    Path("/usr/share/l10n-lint/locale"),  # System install (Debian)
    Path("/usr/share/locale"),  # Standard system locale (RPM/Fedora)
]
LOCALE_DIR = None
for _dir in _possible_locale_dirs:
    # Check it's a real locale dir (has LC_MESSAGES subdir or .pot file)
    if _dir.is_dir() and (list(_dir.glob("*/LC_MESSAGES")) or list(_dir.glob("*.pot"))):
        LOCALE_DIR = _dir
        break

# Initialize gettext - detect language
# Priority: LANGUAGE > LC_ALL > LC_MESSAGES > LANG > locale.getlocale()
_system_lang = (
    os.environ.get("LANGUAGE", "").split(":")[0] or
    os.environ.get("LC_ALL", "") or
    os.environ.get("LC_MESSAGES", "") or
    os.environ.get("LANG", "") or
    locale.getlocale()[0] or
    "en"
)
_lang_code = _system_lang.split("_")[0].split(".")[0] if _system_lang else "en"

try:
    if LOCALE_DIR:
        translation = gettext.translation(DOMAIN, LOCALE_DIR, languages=[_lang_code], fallback=True)
    else:
        translation = gettext.NullTranslations()
    _ = translation.gettext
except Exception:
    def _(s): return s


class Severity(Enum):
    ERROR = "error"
    WARNING = "warning"
    INFO = "info"


@dataclass
class LintIssue:
    file: str
    line: int
    severity: Severity
    rule: str
    message: str
    context: str = ""
    
    def to_dict(self):
        return {
            "file": self.file,
            "line": self.line,
            "severity": self.severity.value,
            "rule": self.rule,
            "message": self.message,
            "context": self.context,
        }


@dataclass
class LintResult:
    issues: list = field(default_factory=list)
    files_checked: int = 0
    entries_checked: int = 0
    disabled_rules: set = field(default_factory=set)
    severity_overrides: dict = field(default_factory=dict)
    
    @property
    def error_count(self):
        return sum(1 for i in self.issues if i.severity == Severity.ERROR)
    
    @property
    def warning_count(self):
        return sum(1 for i in self.issues if i.severity == Severity.WARNING)
    
    @property
    def info_count(self):
        return sum(1 for i in self.issues if i.severity == Severity.INFO)
    
    def issues_by_rule(self) -> dict:
        """Group issues by rule name."""
        by_rule = {}
        for issue in self.issues:
            by_rule[issue.rule] = by_rule.get(issue.rule, 0) + 1
        return dict(sorted(by_rule.items(), key=lambda x: -x[1]))
    
    def add(self, issue: LintIssue):
        if issue.rule in self.disabled_rules and issue.rule not in OPERATIONAL_RULES:
            return
        if issue.rule not in OPERATIONAL_RULES and issue.rule in self.severity_overrides:
            issue.severity = Severity(self.severity_overrides[issue.rule])
        self.issues.append(issue)




@dataclass(frozen=True)
class RuleSpec:
    method: str
    severity: str
    language: str = ""
    description: str = ""
    default: bool = True


RULES = {
    'placeholder-mismatch': RuleSpec('_check_placeholders', 'error', '', 'Placeholder mismatch'),
    'too-long': RuleSpec('_check_length', 'warning', '', 'Too long'),
    'length-ratio': RuleSpec('_check_length', 'info', '', 'Length ratio'),
    'suspicious-length': RuleSpec('_check_length', 'warning', '', 'Suspicious length'),
    'inconsistent-punctuation': RuleSpec('_check_punctuation', 'info', '', 'Inconsistent punctuation'),
    'boundary-character-mismatch': RuleSpec('_check_punctuation', 'info', '', 'Boundary character mismatch'),
    'inconsistent-capitalization': RuleSpec('_check_capitalization', 'warning', '', 'Inconsistent capitalization'),
    'trailing-whitespace': RuleSpec('_check_whitespace', 'warning', '', 'Trailing whitespace'),
    'missing-trailing-space': RuleSpec('_check_whitespace', 'warning', '', 'Missing trailing space'),
    'missing-leading-space': RuleSpec('_check_whitespace', 'warning', '', 'Missing leading space'),
    'double-spaces': RuleSpec('_check_whitespace', 'info', '', 'Double spaces'),
    'mixed-quotes': RuleSpec('_check_quotes', 'info', '', 'Mixed quotes'),
    'html-tag-mismatch': RuleSpec('_check_html_tags', 'error', '', 'Html tag mismatch'),
    'escaped-chars-mismatch': RuleSpec('_check_escapes', 'error', '', 'Escaped chars mismatch'),
    'keyboard-shortcut-missing': RuleSpec('_check_accelerators', 'warning', '', 'Keyboard shortcut missing'),
    'nordic-accelerator': RuleSpec('_check_accelerators', 'error', '', 'Nordic accelerator'),
    'numeric-mismatch': RuleSpec('_check_numerics', 'info', '', 'Numeric mismatch'),
    'untranslated-words': RuleSpec('_check_untranslated', 'warning', '', 'Untranslated words'),
    'repeated-words': RuleSpec('_check_repeated_words', 'warning', '', 'Repeated words'),
    'cross-newline-duplicate': RuleSpec('_check_cross_newline_duplicates', 'warning', '', 'Cross newline duplicate'),
    'source-equals-translation': RuleSpec('_check_source_equals_translation', 'warning', '', 'Source equals translation'),
    'context-prefix-leak': RuleSpec('_check_context_prefix_leak', 'warning', '', 'Context prefix leaked into translation'),
    'option-value-missing': RuleSpec('_check_option_values', 'warning', '', 'Option value missing'),
    'metavariable-translation': RuleSpec('_check_metavariables', 'warning', 'sv', 'Translatable metavariable left in English'),
    'number-localization': RuleSpec('_check_number_localization', 'info', 'sv', 'Number localization'),
    'decimal-separator': RuleSpec('_check_decimal_separator', 'warning', 'sv', 'Decimal separator'),
    'space-before-punctuation': RuleSpec('_check_swedish_punctuation_spacing', 'warning', 'sv', 'Punctuation spacing'),
    'quote-style': RuleSpec('_check_swedish_style_forms', 'warning', 'sv', 'Swedish quote style'),
    'large-number-grouping': RuleSpec('_check_swedish_style_forms', 'warning', 'sv', 'Large number grouping'),
    'percent-spacing': RuleSpec('_check_swedish_style_forms', 'warning', 'sv', 'Percent spacing'),
    'number-range-dash': RuleSpec('_check_swedish_style_forms', 'warning', 'sv', 'Number range separator'),
    'currency-localization': RuleSpec('_check_currency_localization', 'info', 'sv', 'Currency localization'),
    'date-format': RuleSpec('_check_date_format', 'warning', 'sv', 'Date format'),
    'newline-mismatch': RuleSpec('_check_newline_mismatch', 'warning', '', 'Newline mismatch'),
    'python-format': RuleSpec('_check_placeholders', 'error', '', 'Python format'),
    'terminology': RuleSpec('_check_terminology', 'warning', 'sv', 'Terminology'),
    'domain-terminology': RuleSpec('_check_domain_terminology', 'warning', 'sv', 'Domain terminology'),
    'false-friends': RuleSpec('_check_false_friends', 'warning', 'sv', 'False friends'),
    'consistency': RuleSpec('_check_consistency', 'info', '', 'Consistency'),
    'typo': RuleSpec('_check_typos', 'warning', 'sv', 'Typo'),
    'plural-header-missing': RuleSpec('_check_plural_forms', 'error', '', 'Plural header missing'),
    'plural-header-wrong': RuleSpec('_check_plural_forms', 'error', '', 'Plural header wrong'),
    'plural-forms-missing': RuleSpec('_check_plural_forms', 'error', '', 'Plural forms missing'),
    'plural-form-empty': RuleSpec('_check_plural_forms', 'error', '', 'Plural form empty'),
    'plural-formula-suspicious': RuleSpec('_check_plural_forms', 'warning', '', 'Plural formula suspicious'),
    'plural-forms-extra': RuleSpec('_check_plural_forms', 'warning', '', 'Plural forms extra'),
    'zero-width-space': RuleSpec('_check_zero_width_space', 'warning', '', 'Zero width space'),
    'end-stop-mismatch': RuleSpec('_check_end_stop_mismatch', 'warning', '', 'End stop mismatch'),
    'ellipsis': RuleSpec('_check_ellipsis', 'info', '', 'Ellipsis'),
    'xml-tags-mismatch': RuleSpec('_check_xml_tags_mismatch', 'warning', '', 'Xml tags mismatch'),
    'protected-markup-content': RuleSpec('_check_protected_markup_content', 'warning', '', 'Protected markup content changed'),
    'duplicate-words': RuleSpec('_check_duplicate_words', 'warning', '', 'Duplicate words'),
    'same-plurals': RuleSpec('_check_same_plurals', 'warning', '', 'Same plurals'),
    'punctuation-mismatch': RuleSpec('_check_punctuation_mismatch', 'warning', '', 'Punctuation mismatch'),
    'url-preservation': RuleSpec('_check_url_preservation', 'warning', '', 'Url preservation'),
    'escaped-newline-count': RuleSpec('_check_escaped_newline_count', 'warning', '', 'Escaped newline count'),
    'max-length-ratio': RuleSpec('_check_max_length_ratio', 'warning', '', 'Max length ratio'),
    'bidi-control': RuleSpec('_check_unicode_integrity', 'warning', '', 'Bidirectional control character'),
    'unicode-normalization': RuleSpec('_check_unicode_integrity', 'warning', '', 'Unicode normalization'),
    'required-term-missing': RuleSpec('_check_project_terms', 'error', '', 'Required term missing'),
    'forbidden-term': RuleSpec('_check_project_terms', 'warning', '', 'Forbidden term'),
    'cldr-plural-missing': RuleSpec('', 'error', '', 'CLDR plural form missing'),
    'missing-translation': RuleSpec('', 'error', '', 'Missing translation'),
    'fuzzy': RuleSpec('', 'warning', '', 'Fuzzy'),
    'duplicate': RuleSpec('', 'warning', '', 'Duplicate'),
    'vanished': RuleSpec('', 'info', '', 'Vanished'),
    'glossary': RuleSpec('', 'warning', '', 'Glossary'),
    'catalog-missing': RuleSpec('', 'error', '', 'Catalog missing'),
    'catalog-obsolete': RuleSpec('', 'warning', '', 'Catalog obsolete'),
    'catalog-plural-changed': RuleSpec('', 'error', '', 'Catalog plural changed'),
}
# Failures to inspect input cannot be hidden by rule selection or baselines.
OPERATIONAL_RULES = {"syntax-error", "file-read-error", "path-error", "no-files",
                     "url-fetch-error", "github-fetch-error", "reference-error", "unknown-format"}
RULE_ALIASES = {}
for _rule_id, _spec in RULES.items():
    if _spec.method:
        RULE_ALIASES.setdefault(_spec.method.removeprefix("_check_").replace("_", "-"), set()).add(_rule_id)
RULE_ALIASES["placeholder"] = RULE_ALIASES["placeholders"]
RULE_ALIASES["plural-placeholder-mismatch"] = {"placeholder-mismatch"}
RULE_ALIASES["plural-forms"].add("same-plurals")
RULE_ALIASES["metavariables"] = {"metavariable-translation"}


def resolve_rules(names):
    if isinstance(names, str):
        names = names.split(",")
    resolved = set()
    for name in names:
        name = name.strip()
        if name in RULE_ALIASES:
            resolved.update(RULE_ALIASES[name])
        elif name in RULES:
            resolved.add(name)
        elif name:
            raise ValueError(f"Unknown rule: {name}")
    return resolved


class POParser:
    """Parse .po (gettext) files."""
    
    def __init__(self, content: str, filename: str = "<unknown>"):
        self.content = content
        self.filename = filename
        self.entries = []
        self._parse()
    
    def _parse(self):
        """Parse PO directives strictly, preserving physical spans for edits."""
        current, key = {}, None
        token = re.compile(r'(msgctxt|msgid_plural|msgid|msgstr(?:\[\d+\])?)\s+("(?:[^"\\]|\\.)*")\s*\Z')
        quoted = re.compile(r'"(?:[^"\\]|\\.)*"\s*\Z')

        def finish():
            nonlocal current, key
            if 'msgid' in current:
                plural = 'msgid_plural' in current
                translations = [k for k in current if k.startswith('msgstr')]
                if not translations or (plural and 'msgstr' in current) or (not plural and 'msgstr' not in current):
                    raise ValueError(f"Line {current['_line']}: invalid or missing msgstr directive")
                self.entries.append(current)
            elif any(not k.startswith('_') for k in current):
                raise ValueError(f"Line {current['_line']}: missing msgid")
            current, key = {}, None

        for number, raw in enumerate(self.content.lstrip('\ufeff').splitlines(), 1):
            line = raw.strip()
            if not line:
                finish()
                continue
            if line.startswith('#'):
                if any(k.startswith('msgstr') for k in current):
                    finish()
                if line.startswith('#,'):
                    current.setdefault('_flags', []).extend(f.strip() for f in line[2:].split(','))
                elif line.startswith('#.'):
                    current.setdefault('_translator_comments', []).append(line[2:].strip())
                continue
            match = token.fullmatch(line)
            if match:
                name, value = match.groups()
                if name in ('msgctxt', 'msgid') and 'msgid' in current:
                    finish()
                if name in current:
                    raise ValueError(f"Line {number}: duplicate {name}")
                if name == 'msgid_plural' and ('msgid' not in current or any(k.startswith('msgstr') for k in current)):
                    raise ValueError(f"Line {number}: misplaced msgid_plural")
                if name.startswith('msgstr') and 'msgid' not in current:
                    raise ValueError(f"Line {number}: msgstr before msgid")
                current.setdefault('_line', number)
                current[name] = self._unescape(value[1:-1])
                current.setdefault('_spans', {})[name] = [number - 1, number]
                key = name
            elif quoted.fullmatch(line) and key:
                current[key] += self._unescape(line[1:-1])
                current['_spans'][key][1] = number
            else:
                raise ValueError(f"Line {number}: invalid PO syntax")
        finish()
        if not self.entries:
            raise ValueError("No PO entries found")

    def _unescape(self, s: str) -> str:
        # gettext also permits byte escapes.  Some established catalogs use
        # consecutive UTF-8 byte escapes (for example ``\\xC2\\xB0`` for
        # the degree sign), which must be decoded as one byte sequence rather
        # than as separate Unicode code points.
        def decode_hex(match):
            raw = bytes(int(part, 16) for part in re.findall(r'\\x([0-9A-Fa-f]{2})', match.group(0)))
            try:
                return raw.decode('utf-8')
            except UnicodeDecodeError as exc:
                raise ValueError(f"Invalid UTF-8 PO hex escape: {match.group(0)}") from exc
        # Do not decode a hex-looking sequence whose backslash is itself
        # escaped in the PO source.  Blender, for example, documents literal
        # ``\\xC2\\xB0`` bytes in source strings; in a PO literal those appear
        # as ``\\\\xC2\\\\xB0`` and must remain literal after unescaping.
        s = re.sub(r'(?<!\\)(?:\\x[0-9A-Fa-f]{2})+', decode_hex, s)
        escapes = {'n': '\n', 't': '\t', 'r': '\r', 'b': '\b', 'f': '\f',
                   'v': '\v', 'a': '\a', '"': '"', '\\': '\\'}
        def decode(match):
            code = match.group(1)
            if code not in escapes:
                raise ValueError(f"Invalid PO escape: \\{code}")
            return escapes[code]
        return re.sub(r'\\(.)', decode, s)


class TBXParser:
    """Extract bilingual terminology pairs from TBX 2 and TBX Basic files.

    TBX is XML-based and permits both ``tig/term`` and ``ntig/termGrp/term``
    structures.  A terminology entry can have several terms per language; all
    nonempty English/Swedish combinations are retained so normal source/target
    checks can be applied.  Empty Swedish terms are preserved as an empty
    target, which lets the regular missing-translation rule report them.
    """

    XML_LANG = '{http://www.w3.org/XML/1998/namespace}lang'

    def __init__(self, content: str, filename: str = '<unknown>'):
        self.content = content
        self.filename = filename
        self.language = 'sv'
        self.entries = []
        self._parse()

    @staticmethod
    def _local_name(tag: str) -> str:
        return tag.rsplit('}', 1)[-1]

    def _parse(self):
        import xml.etree.ElementTree as ET
        try:
            root = ET.fromstring(self.content)
        except ET.ParseError as exc:
            raise ValueError(f'TBX XML syntax error: {exc}') from exc
        if self._local_name(root.tag) not in {'martif', 'tbx'}:
            raise ValueError('Expected TBX martif or tbx root element')

        for line, term_entry in enumerate(
                (node for node in root.iter() if self._local_name(node.tag) == 'termEntry'), 1):
            terms = {'en': [], 'sv': []}
            for lang_set in term_entry:
                if self._local_name(lang_set.tag) not in {'langSet', 'langSec'}:
                    continue
                language = (lang_set.get(self.XML_LANG) or lang_set.get('lang') or '').lower()
                language = language.split('-', 1)[0].split('_', 1)[0]
                if language not in terms:
                    continue
                values = [
                    ''.join(node.itertext()).strip()
                    for node in lang_set.iter()
                    if self._local_name(node.tag) == 'term'
                ]
                terms[language].extend(values or [''])
            if not terms['en']:
                continue
            targets = terms['sv'] or ['']
            context = term_entry.get('id', '')
            for source in terms['en']:
                for target in targets:
                    self.entries.append({
                        '_line': line,
                        '_context': context,
                        'source': source,
                        'translation': target,
                        '_translations': [target],
                        '_type': '',
                    })
        if not self.entries:
            raise ValueError('No English TBX terminology entries found')


class RCParser:
    """Extract user-visible strings from Windows resource scripts.

    A localized ``.rc`` file carries target text only, so source-dependent
    checks intentionally receive an empty source.  This still lets the linter
    catch malformed quoting, Swedish spelling, ellipses, invisible controls,
    and duplicated words without pretending that the target is its source.
    """

    _STRING_CONTROLS = frozenset({
        'CAPTION', 'LTEXT', 'RTEXT', 'CTEXT', 'PUSHBUTTON', 'DEFPUSHBUTTON',
        'CHECKBOX', 'AUTOCHECKBOX', 'RADIOBUTTON', 'AUTORADIOBUTTON',
        'GROUPBOX', 'MENUITEM', 'POPUP', 'CONTROL',
    })
    _QUOTED = re.compile(r'^(?P<control>[A-Z]+)\s+"(?P<text>(?:[^"\\\\]|\\\\.)*)"')

    def __init__(self, content: str, filename: str = '<unknown>'):
        self.content = content
        self.filename = filename
        self.language = 'sv' if re.search(r'[-_.]s(?:v|e)(?:[-_.]|$)', filename, re.IGNORECASE) else ''
        self.entries = []
        self._parse()

    def _parse(self):
        for line_number, raw in enumerate(self.content.splitlines(), 1):
            match = self._QUOTED.match(raw.lstrip())
            if not match or match.group('control') not in self._STRING_CONTROLS:
                continue
            text = match.group('text')
            # RC uses C-style escaping in quoted resource values.
            text = re.sub(r'\\\\([\\\\"nrt])', lambda item: {
                '\\\\': '\\\\', '"': '"', 'n': '\\n', 'r': '\\r', 't': '\\t',
            }[item.group(1)], text)
            self.entries.append({
                '_line': line_number,
                '_context': match.group('control'),
                'source': '',
                'translation': text,
                '_translations': [text],
                '_type': '',
            })
        if not self.entries:
            raise ValueError('No Windows RC UI strings found')


class AndroidXMLParser:
    """Extract target-only strings from an Android ``res/values`` XML file.

    Android resource files do not include English source text.  Treat their
    resource names as context and deliberately restrict source-dependent
    checks, just as the RC and properties parsers do.  ``string`` values and
    all plural ``item`` values are user-facing; ``translatable=false`` values
    are intentionally excluded.
    """

    def __init__(self, content: str, filename: str = '<unknown>'):
        self.content = content
        self.filename = filename
        self.language = 'sv' if re.search(r'[-_.]s(?:v|e)(?:[-_.]|$)', filename, re.IGNORECASE) else ''
        self.entries = []
        self._parse()

    def _parse(self):
        import xml.etree.ElementTree as ET
        from xml.parsers import expat
        root = ET.fromstring(self.content)
        if root.tag != 'resources':
            raise ValueError('Expected an Android resources document')
        lines = []
        parser = expat.ParserCreate()
        def start(name, attrs):
            if name in ('string', 'plurals'):
                lines.append(parser.CurrentLineNumber)
        parser.StartElementHandler = start
        parser.Parse(self.content, True)
        line_iter = iter(lines)
        for node in root:
            if node.tag not in ('string', 'plurals'):
                continue
            line = next(line_iter, 1)
            if node.get('translatable') == 'false':
                continue
            name = node.get('name')
            if not name:
                raise ValueError(f'Line {line}: Android resource without name')
            values = ([''.join(node.itertext())] if node.tag == 'string'
                      else [''.join(item.itertext()) for item in node.findall('item')])
            self.entries.append({
                '_context': name,
                '_id': name,
                '_line': line,
                'source': '',
                'translation': values[0] if values else '',
                '_translations': values or [''],
                '_source_is_key': True,
                '_type': '',
            })
        if not self.entries:
            raise ValueError('No Android UI strings found')


class TSParser:
    """Parse Qt .ts (XML) files."""
    
    def __init__(self, content: str, filename: str = "<unknown>"):
        self.content = content
        self.filename = filename
        self.entries = []
        self._parse()
    
    def _parse(self):
        """Read Qt plural/length variants and actual XML line numbers."""
        import xml.etree.ElementTree as ET
        from xml.parsers import expat
        root = ET.fromstring(self.content)
        if root.tag != 'TS':
            raise ValueError("Expected a Qt TS document")
        self.language = root.get('language', '')
        lines = []
        xml_parser = expat.ParserCreate()
        def start(name, attrs):
            if name == 'message':
                lines.append(xml_parser.CurrentLineNumber)
        xml_parser.StartElementHandler = start
        xml_parser.Parse(self.content, True)
        line_iter = iter(lines)
        for context in root.findall('context'):
            for message in context.findall('message'):
                source = message.find('source')
                if source is None:
                    raise ValueError("TS message is missing its source")
                translation = message.find('translation')
                forms = []
                if translation is not None:
                    nodes = translation.findall('numerusform') if message.get('numerus') == 'yes' else [translation]
                    for node in nodes:
                        variants = node.findall('lengthvariant')
                        forms.extend(''.join(v.itertext()) for v in (variants or [node]))
                self.entries.append({
                    '_context': context.findtext('name', '') + '\x04' + message.findtext('comment', ''),
                    '_id': message.get('id', ''),
                    '_line': next(line_iter, 1),
                    'source': ''.join(source.itertext()),
                    'translation': forms[0] if forms else '',
                    '_translations': forms or [''],
                    '_numerus': message.get('numerus') == 'yes',
                    '_type': translation.get('type', '') if translation is not None else 'unfinished',
                })


class XLIFFParser:
    """Parse translatable units from XLIFF 1.2 and 2.x documents."""

    _INLINE_CODES = frozenset({'ph', 'x', 'bx', 'ex', 'bpt', 'ept', 'it', 'sc', 'ec', 'cp'})
    _XML_SPACE = '{http://www.w3.org/XML/1998/namespace}space'

    def __init__(self, content: str, filename: str = '<unknown>'):
        self.content = content
        self.filename = filename
        self.entries = []
        self.language = ''
        self._parse()

    @staticmethod
    def _name(tag):
        return tag.rsplit('}', 1)[-1].rsplit(':', 1)[-1]

    @classmethod
    def _child(cls, element, name):
        return next((child for child in element if cls._name(child.tag) == name), None)

    @classmethod
    def _text(cls, element):
        """Keep visible text and an inline code's explicit equivalent text."""
        if element is None:
            return ''
        parts = []

        def visit(node):
            if node.text:
                parts.append(node.text)
            for child in node:
                name = cls._name(child.tag)
                equivalent = child.get('equiv-text') or child.get('equiv')
                if name in cls._INLINE_CODES and equivalent:
                    parts.append(equivalent)
                else:
                    visit(child)
                if child.tail:
                    parts.append(child.tail)

        visit(element)
        return ''.join(parts)

    @classmethod
    def _preserves_space(cls, *elements):
        """Whether an XLIFF source inherits ``xml:space=preserve``."""
        return any(element is not None and element.get(cls._XML_SPACE) == 'preserve'
                   for element in elements)

    def _parse(self):
        import xml.etree.ElementTree as ET
        from xml.parsers import expat
        try:
            root = ET.fromstring(self.content)
        except ET.ParseError as exc:
            raise ValueError(f'Line {exc.position[0]}: invalid XLIFF XML: {exc}') from exc
        if self._name(root.tag) != 'xliff':
            raise ValueError('Expected an XLIFF document')
        version = root.get('version', '')
        if version.startswith('1.'):
            self._parse_12(root)
        elif version.startswith('2.'):
            if not root.tag.startswith('{urn:oasis:names:tc:xliff:document:2.0}'):
                raise ValueError('XLIFF 2.x documents must use the official 2.0 namespace')
            self._parse_2(root)
        else:
            raise ValueError(f'Unsupported XLIFF version: {version or "missing"}')

    def _element_lines(self, names):
        from xml.parsers import expat
        lines = []
        parser = expat.ParserCreate(namespace_separator=' ')

        def start(name, attrs):
            if name.rsplit(' ', 1)[-1].rsplit(':', 1)[-1] in names:
                lines.append(parser.CurrentLineNumber)

        parser.StartElementHandler = start
        parser.Parse(self.content, True)
        return iter(lines)

    def _parse_12(self, root):
        lines = self._element_lines({'trans-unit'})
        units = [element for element in root.iter() if self._name(element.tag) == 'trans-unit']
        unit_lines = {id(unit): next(lines, 1) for unit in units}
        for file_element in (element for element in root.iter() if self._name(element.tag) == 'file'):
            if file_element.get('translate', '').lower() == 'no':
                continue
            language = file_element.get('target-language', '') or root.get('target-language', '')
            self.language = self.language or language
            for unit in (element for element in file_element.iter() if self._name(element.tag) == 'trans-unit'):
                line = unit_lines[id(unit)]
                if unit.get('translate', '').lower() == 'no':
                    continue
                source = self._child(unit, 'source')
                if source is None:
                    raise ValueError(f'Line {line}: XLIFF trans-unit is missing source')
                target = self._child(unit, 'target')
                context = unit.get('resname', '') or unit.get('id', '')
                self.entries.append({
                    '_id': unit.get('id', ''), '_context': context, '_line': line,
                    '_language': language, 'source': self._text(source),
                    'translation': self._text(target),
                    '_translations': [self._text(target)], '_type': unit.get('state', ''),
                    '_preserve_space': self._preserves_space(root, file_element, unit, source),
                })

    def _parse_2(self, root):
        lines = self._element_lines({'segment'})
        segment_lines = {}
        for segment in (element for element in root.iter() if self._name(element.tag) == 'segment'):
            segment_lines[id(segment)] = next(lines, 1)
        language = root.get('trgLang', '')
        self.language = language
        for unit in (element for element in root.iter() if self._name(element.tag) == 'unit'):
            if unit.get('translate', '').lower() == 'no':
                continue
            context = unit.get('name', '') or unit.get('id', '')
            for segment in (element for element in unit if self._name(element.tag) == 'segment'):
                line = segment_lines[id(segment)]
                source = self._child(segment, 'source')
                if source is None:
                    raise ValueError(f'Line {line}: XLIFF segment is missing source')
                target = self._child(segment, 'target')
                segment_id = segment.get('id', '')
                unit_id = unit.get('id', '')
                self.entries.append({
                    '_id': f'{unit_id}:{segment_id}' if segment_id else unit_id,
                    '_context': context, '_line': line, '_language': language,
                    'source': self._text(source), 'translation': self._text(target),
                    '_translations': [self._text(target)], '_type': segment.get('state', ''),
                    '_preserve_space': self._preserves_space(root, unit, segment, source),
                })


class ResxParser:
    """Extract target-only strings from Microsoft .resx resource files.

    Localized ResX files normally contain only translated ``data/value``
    values. Resource names are context, not English source text, so the parser
    runs target-only checks just like Android XML and properties files.
    Non-string resources use ``type`` or ``mimetype`` and are excluded.
    """

    def __init__(self, content: str, filename: str = '<unknown>'):
        self.content = content
        self.filename = filename
        self.language = 'sv' if re.search(r'[-_.]s(?:v|e)(?:[-_.]|$)', filename, re.IGNORECASE) else ''
        self.entries = []
        self._parse()

    def _parse(self):
        import xml.etree.ElementTree as ET
        from xml.parsers import expat
        root = ET.fromstring(self.content)
        if root.tag.rsplit('}', 1)[-1] != 'root':
            raise ValueError('Expected a ResX resources document')
        lines = []
        parser = expat.ParserCreate()

        def start(name, attrs):
            if name == 'data':
                lines.append(parser.CurrentLineNumber)

        parser.StartElementHandler = start
        parser.Parse(self.content, True)
        line_iter = iter(lines)
        for node in root:
            if node.tag.rsplit('}', 1)[-1] != 'data':
                continue
            line = next(line_iter, 1)
            if node.get('type') or node.get('mimetype'):
                continue
            name = node.get('name')
            value = next((child for child in node if child.tag.rsplit('}', 1)[-1] == 'value'), None)
            if not name or value is None:
                continue
            text = ''.join(value.itertext())
            self.entries.append({
                '_context': name, '_id': name, '_line': line,
                '_language': self.language, '_source_is_key': True,
                'source': name, 'translation': text, '_translations': [text],
                '_type': '',
            })
        if not self.entries:
            raise ValueError('ResX catalog contains no translatable string entries')


class StringsParser:
    """Parse CUPS ``.strings`` catalogs.

    CUPS uses a compact C-style format where the English source is the key and
    the translated text is the value.  Keeping both sides lets the ordinary
    placeholder and Swedish-style checks apply to libcups catalogs as well.
    """

    _ENTRY = re.compile(r'^\s*("(?:\\.|[^"\\])*")\s*=\s*("(?:\\.|[^"\\])*");\s*$')
    # Xcode can export opaque six-character string identifiers such as
    # ``0jWfGg``.  They are context keys, not English source text.
    _OPAQUE_XCODE_ID = re.compile(r'^(?:(?=.*\d)|(?=(?:.*[A-Z]){2})|(?=[a-z])(?=.*[A-Z]))[A-Za-z0-9]{6}$')

    def __init__(self, content: str, filename: str = '<unknown>'):
        self.entries = []
        self.language = 'sv' if re.search(r'(?:^|[_-])sv(?:[_-]|\.)', Path(filename).name, re.IGNORECASE) else ''
        for line_number, line in enumerate(content.splitlines(), 1):
            stripped = line.strip()
            if not stripped or stripped.startswith(('/*', '//', '#')):
                continue
            match = self._ENTRY.match(line)
            if not match:
                raise ValueError(f'Line {line_number}: invalid .strings entry')
            try:
                source, translation = (json.loads(value) for value in match.groups())
            except json.JSONDecodeError as exc:
                raise ValueError(f'Line {line_number}: invalid .strings escape: {exc.msg}') from exc
            source_is_key = bool(SYMBOLIC_MESSAGE_KEY.fullmatch(source) or self._OPAQUE_XCODE_ID.fullmatch(source))
            self.entries.append({
                '_id': source, '_context': '', '_line': line_number,
                '_language': self.language, 'source': source,
                '_source_is_key': source_is_key,
                'translation': translation, '_translations': [translation],
                '_plural_categories': (), '_type': '',
            })
        if not self.entries:
            raise ValueError('.strings catalog contains no translation entries')


class PropertiesParser:
    """Parse Java ``.properties`` localization exports.

    Hosted Weblate can export a translated Java-properties catalog without the
    English source catalog.  In that form the key is useful as context, but
    must never be treated as source text for placeholder or terminology
    comparisons.  This parser deliberately validates the portable, one-line
    key/value subset used by Weblate exports and preserves line numbers for
    useful diagnostics.
    """

    def __init__(self, content: str, filename: str = '<unknown>'):
        self.entries = []
        self.language = ''
        for line_number, line in enumerate(content.splitlines(), 1):
            stripped = line.lstrip()
            if not stripped or stripped.startswith(('#', '!')):
                continue
            separator = next((index for index, char in enumerate(line)
                              if char in '=:'), None)
            if separator is None:
                raise ValueError(f'Line {line_number}: expected key/value separator')
            key, value = line[:separator].strip(), line[separator + 1:]
            if not key:
                raise ValueError(f'Line {line_number}: empty properties key')
            self.entries.append({
                '_id': key, '_context': key, '_line': line_number,
                '_language': '', '_source_is_key': True,
                'source': key, 'translation': value, '_translations': [value],
                '_plural_categories': (), '_type': '',
            })
        if not self.entries:
            raise ValueError('Properties catalog contains no translation entries')


class JSONParser:
    """Parse common JSON localization catalogs without third-party dependencies."""

    _METADATA = frozenset({'locale', 'language', 'targetlanguage', 'target_language', '$schema'})
    _PLURAL_FORMS = frozenset({'zero', 'one', 'two', 'few', 'many', 'other'})

    def __init__(self, content: str, filename: str = '<unknown>', format_: str = 'auto'):
        self.content = content
        self.filename = filename
        if format_ not in ('auto', 'nested', 'entries'):
            raise ValueError('JSON format must be auto, nested, or entries')
        self.format = format_
        self.entries = []
        self.language = ''
        self._parse()

    def _parse(self):
        try:
            document = json.loads(self.content)
        except json.JSONDecodeError as exc:
            raise ValueError(f'Line {exc.lineno}: invalid JSON: {exc.msg}') from exc
        if not isinstance(document, (dict, list)) or not document:
            raise ValueError('JSON catalog must contain an object or non-empty entry list')
        if isinstance(document, dict):
            self.language = str(document.get('@locale') or document.get('locale') or
                                document.get('targetLanguage') or document.get('target_language') or '')
        self._line_map = self._locations()
        self._walk(document, ())
        if not self.entries:
            raise ValueError('JSON catalog contains no translation entries')

    def _locations(self):
        """Map JSON member paths to source lines without another dependency."""
        positions, length = {}, len(self.content)

        def skip(index):
            while index < length and self.content[index].isspace():
                index += 1
            return index

        def string(index):
            start = index
            index += 1
            while index < length:
                if self.content[index] == '\\':
                    index += 2
                elif self.content[index] == '"':
                    return json.loads(self.content[start:index + 1]), index + 1
                else:
                    index += 1
            raise ValueError('invalid JSON string')

        def value(index, path):
            index = skip(index)
            if self.content[index] == '{':
                index = skip(index + 1)
                while self.content[index] != '}':
                    key_line = self.content.count('\n', 0, index) + 1
                    key, index = string(index)
                    child = path + (key,)
                    positions[child] = key_line
                    index = skip(index)
                    index = value(skip(index + 1), child)
                    index = skip(index)
                    if self.content[index] == ',':
                        index = skip(index + 1)
                    else:
                        break
                return index + 1
            if self.content[index] == '[':
                index = skip(index + 1)
                item = 0
                while self.content[index] != ']':
                    child = path + (str(item),)
                    positions[child] = self.content.count('\n', 0, index) + 1
                    index = value(index, child)
                    item += 1
                    index = skip(index)
                    if self.content[index] == ',':
                        index = skip(index + 1)
                    else:
                        break
                return index + 1
            if self.content[index] == '"':
                return string(index)[1]
            match = re.match(r'(?:true|false|null|-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?)', self.content[index:])
            return index + len(match.group())

        value(skip(0), ())
        return positions

    def _append(self, source, translation, path, item=None, translations=None, plural_categories=(), source_is_key=False):
        item = item or {}
        translations = list(translations) if translations is not None else [translation]
        if not isinstance(source, str) or not all(isinstance(value, str) for value in translations):
            raise ValueError(f'JSON translation at {".".join(path) or "root"} must use string source and target values')
        if item.get('translate') is False or item.get('translatable') is False:
            return
        entry_id = str(item.get('id') or '.'.join(path))
        context = str(item.get('context') or '.'.join(path[:-1]))
        self.entries.append({
            '_id': entry_id, '_context': context,
            '_line': self._line_map.get(path + ('source',), self._line_map.get(path, 1)),
            '_language': str(item.get('targetLanguage') or item.get('target_language') or self.language),
            'source': source, 'translation': translations[0],
            '_source_is_key': source_is_key, '_translations': translations, '_plural_categories': tuple(plural_categories),
            '_type': str(item.get('state', '')),
        })

    def _walk(self, value, path):
        if isinstance(value, list):
            for index, item in enumerate(value):
                item_path = path + (str(index),)
                if isinstance(item, (dict, list)):
                    self._walk(item, item_path)
                elif isinstance(item, str):
                    # Nested UI catalogs can use string lists for suggestions,
                    # examples, or explanatory text. Treat each member as a
                    # target-only entry so language checks still apply.
                    self._append(item_path[-1], item, item_path, source_is_key=True)
                elif item is not None:
                    raise ValueError(f'JSON catalog entry {index} must be an object, string, or null')
            return
        if not isinstance(value, dict):
            raise ValueError('JSON catalog root must be an object or entry list')
        # Transifex JSON exports use a message id as the key and store the
        # translated value in ``string`` alongside context, comments, and nullable
        # metadata such as ``character_limit``.  Treat the object as one entry;
        # metadata must not be interpreted as catalog strings.
        transifex_string = value.get('string')
        transifex_plural = (isinstance(transifex_string, dict)
                             and (not transifex_string
                                  or all(str(key).isdigit() for key in transifex_string)
                                  or set(transifex_string) <= self._PLURAL_FORMS))
        if ('string' in value and (isinstance(transifex_string, str) or transifex_plural)
                and set(value) <= {'string', 'context', 'developer_comment', 'character_limit',
                                   'comment', 'notes', 'pluralized', 'tags'}):
            if self.format == 'entries':
                raise ValueError('JSON format policy only allows explicit entries')
            key = path[-1] if path else 'string'
            translation = value['string']
            if isinstance(translation, dict):
                categories = () if all(str(key).isdigit() for key in translation) else translation.keys()
                self._append(key, '', path, value, translations=list(translation.values()),
                             plural_categories=categories, source_is_key=True)
            else:
                self._append(key, translation, path, value, source_is_key=True)
            return
        # Chromium/WebExtension locale bundles use an object per message, with
        # a translated ``message`` plus optional non-translatable metadata such
        # as ``description`` and ``placeholders``.  Do not mistake an empty
        # description for an unfinished translation.
        if ('message' in value and isinstance(value.get('message'), str)
                and set(value) <= {'message', 'description', 'placeholders'}):
            if self.format == 'entries':
                raise ValueError('JSON format policy only allows explicit entries')
            key = path[-1] if path else 'message'
            self._append(key, value['message'], path, value, source_is_key=True)
            return
        # A nested catalog can legitimately have a translated key named
        # ``source`` (for example a UI label "Source" alongside other fields).
        # It is an explicit source/target entry only when it also declares a
        # recognized target member.
        if ('source' in value and any(key in value for key in ('target', 'translation', 'value'))
                and set(value) <= {'@locale', 'locale', 'language', '$schema', 'id', 'context', 'source', 'target',
                                   'translation', 'value', 'targetLanguage', 'target_language', 'state', 'translate',
                                   'translatable', 'flags', 'note',
                                   # Crowdin API exports retain numeric catalog
                                   # identifiers alongside each explicit unit.
                                   'stringId', 'fileId', 'projectId', 'branchId'}):
            if self.format == 'nested':
                raise ValueError('JSON format policy only allows nested catalogs')
            target_key = next((key for key in ('target', 'translation', 'value') if key in value), None)
            target = value.get(target_key, '')
            source = value['source']
            # Weblate's API export represents plural source and target strings as
            # parallel arrays.  Treat these as an explicit plural catalog rather
            # than rejecting a valid API response as malformed JSON.
            if isinstance(source, list) or isinstance(target, list):
                if not isinstance(source, list) or not isinstance(target, list):
                    raise ValueError(f'JSON translation at {".".join(path) or "root"} must use matching source and target arrays')
                if not source or len(source) != len(target):
                    raise ValueError(f'JSON translation at {".".join(path) or "root"} must use non-empty source and target arrays of equal length')
                self._append(source[0], '', path, value,
                             ['' if form is None else form for form in target])
            elif isinstance(target, dict) and target and set(target) <= self._PLURAL_FORMS:
                self._append(source, '', path, value,
                             ['' if form is None else form for form in target.values()], target.keys())
            else:
                self._append(source, '' if target is None else target, path, value)
            return
        for key, child in value.items():
            if key.startswith('@') or key.lower() in self._METADATA:
                continue
            child_path = path + (key,)
            if isinstance(child, str):
                if self.format == 'entries':
                    raise ValueError('JSON format policy only allows explicit entries')
                self._append(key, child, child_path, source_is_key=True)
            elif child is None:
                # In nested JSON, null commonly represents optional schema
                # metadata rather than an untranslated UI string. Explicit
                # source/target entries above still treat null targets as empty.
                continue
            elif isinstance(child, dict) and child and set(child) <= self._PLURAL_FORMS:
                if self.format == 'entries':
                    raise ValueError('JSON format policy only allows explicit entries')
                self._append(key, '', child_path, translations=['' if form is None else form for form in child.values()],
                             plural_categories=child.keys(), source_is_key=True)
            elif isinstance(child, (dict, list)):
                self._walk(child, child_path)
            else:
                raise ValueError(f'JSON translation at {".".join(child_path)} must be a string, object, or entry list')


class TOMLParser:
    """Extract target-only strings from TOML localization catalogs.

    TOML locale files normally contain only translated values, so table and
    key names are context rather than English source text.  This intentionally
    mirrors the target-only handling used for Fluent, Android XML and nested
    JSON catalogs.  Strings in arrays are included because they commonly hold
    translated choice labels or examples; numeric and boolean settings are
    configuration, not translatable text.
    """

    _METADATA = frozenset({'locale', 'language', 'targetlanguage', 'target_language', 'version'})

    def __init__(self, content: str, filename: str = '<unknown>'):
        self.content = content
        self.filename = filename
        self.entries = []
        self.language = self._language_from_filename(filename)
        self._parse()

    @staticmethod
    def _language_from_filename(filename: str) -> str:
        stem = Path(filename).stem.lower()
        match = re.search(r'(?:^|[-_.])(sv(?:[-_][a-z]{2})?)(?:$|[-_.])', stem)
        if not match:
            return ''
        language = match.group(1).replace('-', '_')
        return language[:2] + language[2:].upper()

    def _locations(self):
        """Return the declaration line for ordinary TOML key paths.

        Parsing remains delegated to ``tomllib``; this small scanner only
        keeps diagnostics on the key declaration rather than line one.
        Complex keys that cannot be mapped still receive a safe line-one
        diagnostic.
        """
        locations, table = {}, ()
        for number, raw in enumerate(self.content.splitlines(), 1):
            line = raw.strip()
            if not line or line.startswith('#'):
                continue
            section = re.fullmatch(r'\[([A-Za-z0-9_.-]+)\]', line)
            if section:
                table = tuple(section.group(1).split('.'))
                continue
            key = re.match(r'([A-Za-z0-9_-]+(?:\.[A-Za-z0-9_-]+)*)\s*=', line)
            if key:
                locations[table + tuple(key.group(1).split('.'))] = number
        return locations

    def _append(self, path, value):
        entry_id = '.'.join(path)
        self.entries.append({
            '_id': entry_id,
            '_context': '.'.join(path[:-1]),
            '_line': self._line_map.get(path, self._line_map.get(path[:-1], 1)),
            '_language': self.language,
            '_source_is_key': True,
            'source': path[-1],
            'translation': value,
            '_translations': [value],
            '_type': '',
        })

    def _walk(self, value, path=()):
        if isinstance(value, dict):
            for key, child in value.items():
                key = str(key)
                if not path and key.lower() in self._METADATA:
                    if key.lower() in ('locale', 'language', 'targetlanguage', 'target_language') and not self.language:
                        self.language = str(child).replace('-', '_')
                    continue
                self._walk(child, path + (key,))
        elif isinstance(value, str):
            self._append(path, value)
        elif isinstance(value, list):
            for index, child in enumerate(value):
                if isinstance(child, str):
                    self._append(path + (str(index),), child)
                elif isinstance(child, dict):
                    self._walk(child, path + (str(index),))

    def _parse(self):
        try:
            import tomllib
        except ImportError:  # Python 3.9 and 3.10
            import tomli as tomllib
        try:
            document = tomllib.loads(self.content)
        except tomllib.TOMLDecodeError as exc:
            match = re.search(r'(?:line|at)\s+(\d+)', str(exc), re.IGNORECASE)
            line = f'Line {match.group(1)}: ' if match else ''
            raise ValueError(f'{line}invalid TOML: {exc}') from exc
        if not isinstance(document, dict) or not document:
            raise ValueError('TOML catalog must contain a non-empty table')
        self._line_map = self._locations()
        self._walk(document)
        if not self.entries:
            raise ValueError('TOML catalog contains no translation strings')


class FluentCatalogParser:
    """Parse target strings from Fluent (.ftl) localization catalogs.

    Fluent target catalogs normally contain message identifiers and translated
    patterns only. The identifiers are context, not English source prose, so
    source-dependent checks are intentionally skipped while target-only checks
    still cover untranslated messages, whitespace, punctuation and Swedish
    language rules.
    """

    def __init__(self, content: str, filename: str = '<unknown>'):
        self.content = content
        self.filename = filename
        self.entries = []
        self.language = self._language_from_filename(filename)
        self._parse()

    @staticmethod
    def _language_from_filename(filename: str) -> str:
        stem = Path(filename).stem.lower()
        match = re.search(r'(?:^|[-_.])(sv(?:[-_][a-z]{2})?)(?:$|[-_.])', stem)
        return match.group(1).replace('-', '_') if match else ''

    @staticmethod
    def _line(content: str, offset: int) -> int:
        return content.count('\\n', 0, offset) + 1

    @staticmethod
    def _pattern_text(pattern, ast) -> str:
        if pattern is None:
            return ''
        parts = []
        for element in pattern.elements:
            if isinstance(element, ast.TextElement):
                parts.append(element.value)
            elif isinstance(element, ast.Placeable):
                # Fluent variables and references are runtime syntax. The
                # linter treats Fluent identifiers as source keys, so it runs
                # only target-only checks and does not need a prose stand-in.
                # Keeping a repeated synthetic word here made messages with
                # multiple placeholders look like a Swedish repeated-word bug.
                if isinstance(element.expression, ast.StringLiteral):
                    parts.append(element.expression.value)
        return ''.join(parts)

    def _append(self, identifier: str, pattern, ast, span) -> None:
        text = self._pattern_text(pattern, ast)
        line = self._line(self.content, getattr(span, 'start', 0))
        self.entries.append({
            '_id': identifier,
            '_context': identifier,
            '_line': line,
            '_language': self.language,
            '_source_is_key': True,
            'source': identifier,
            'translation': text,
            '_translations': [text],
            '_type': '',
        })

    def _parse(self):
        try:
            from fluent.syntax import FluentParser, ast
        except ImportError as exc:
            raise ValueError('Fluent support requires the fluent.syntax package') from exc
        resource = FluentParser(with_spans=True).parse(self.content)
        for entry in resource.body:
            if isinstance(entry, ast.Junk):
                annotation = entry.annotations[0] if entry.annotations else None
                offset = getattr(getattr(annotation, 'span', None), 'start', 0)
                message = getattr(annotation, 'message', 'invalid Fluent syntax')
                raise ValueError(f'Line {self._line(self.content, offset)}: {message}')
            if isinstance(entry, ast.Message):
                if entry.value is not None:
                    self._append(entry.id.name, entry.value, ast, entry.span)
                for attribute in entry.attributes:
                    self._append(f'{entry.id.name}.{attribute.id.name}', attribute.value, ast, attribute.span)
            elif isinstance(entry, ast.Term):
                if entry.value is not None:
                    self._append(f'-{entry.id.name}', entry.value, ast, entry.span)
                for attribute in entry.attributes:
                    self._append(f'-{entry.id.name}.{attribute.id.name}', attribute.value, ast, attribute.span)
        if not self.entries:
            raise ValueError('No Fluent messages found')


class L10nLinter:
    """Main linter class."""
    
    # Regex patterns for placeholder detection
    PRINTF_PATTERN = re.compile(r'%[-+0 #]*\d*\.?\d*[hlL]?[diouxXeEfFgGaAcspn%]')
    PYTHON_FORMAT = re.compile(r'\{(\d+|[a-zA-Z_][a-zA-Z0-9_]*)?(?:![rsa])?(?::[^}]*)?\}')
    PYTHON_NAMED = re.compile(r'%\([a-zA-Z_][a-zA-Z0-9_]*\)[sdfgiou]')  # %(name)s %(hotkey)s
    QT_PATTERN = re.compile(r'%\d+')
    
    # HTML tag pattern
    HTML_TAG_PATTERN = re.compile(r'<[^>]+>')
    
    # Keyboard accelerator patterns (&File, _File) - include unicode letters
    # ``_File`` is a GTK-style accelerator; underscores inside identifiers
    # such as ``Today_and_Now`` are ordinary text, not shortcuts.
    # An underscore may follow Å/Ä/Ö in Swedish (for example Å_terställ).
    # Only ASCII letters and digits make it part of an identifier.
    ACCELERATOR_PATTERN = re.compile(r'&(\w)|(?<![A-Za-z0-9])_(\w)', re.UNICODE)
    
    # Escaped characters
    ESCAPE_PATTERN = re.compile(r'\\[nrt\\"]')
    
    # Common English words (for untranslated detection)
    COMMON_ENGLISH = {
        # Articles and prepositions
        'the', 'a', 'an', 'and', 'or', 'of', 'to', 'in', 'on', 'at', 'by', 'for',
        'with', 'from', 'into', 'over', 'after', 'before', 'between', 'under',
        # Pronouns
        'you', 'your', 'they', 'their', 'there', 'here', 'this', 'that', 'these', 'those',
        'it', 'its', 'we', 'our', 'he', 'she', 'him', 'her', 'them',
        # Verbs (common)
        'is', 'are', 'was', 'were', 'be', 'been', 'being', 'have', 'has', 'had',
        'do', 'does', 'did', 'will', 'would', 'could', 'should', 'can', 'may', 'might',
        # Question words
        'when', 'where', 'what', 'which', 'who', 'how', 'why',
        # Adjectives/Adverbs
        'all', 'each', 'every', 'both', 'few', 'more', 'most', 'other', 'some',
        'such', 'than', 'too', 'very', 'just', 'also', 'only', 'not', 'no', 'yes',
        # Common UI words (often left untranslated by mistake)
        'click', 'button', 'file', 'open', 'save', 'close', 'new', 'edit', 'view',
        'help', 'window', 'menu', 'options', 'settings', 'please', 'continue',
        'cancel', 'ok', 'error', 'warning', 'select', 'selected', 'delete',
        'remove', 'add', 'create', 'update', 'enable', 'disable', 'loading',
        'failed', 'success', 'download', 'upload', 'search', 'find', 'copy', 'paste',
        'undo', 'redo', 'print', 'exit', 'quit', 'about', 'preferences',
    }
    
    # Swedish special characters that shouldn't be accelerators
    NORDIC_CHARS = set('åäöÅÄÖæøÆØ')
    
    # Option value pattern (--option=VALUE or --option VALUE)
    OPTION_VALUE_PATTERN = re.compile(r'(?<![\w-])--?[A-Za-z][\w-]*(?:=|\s+)([A-Z][A-Z0-9_]+)')
    # Swedish equivalents for common CLI metavariables. Keep this deliberately
    # limited to descriptive argument names; protocol names, format tokens,
    # environment variables and established acronyms are not listed here.
    SV_METAVARIABLES = {
        'ACTION': 'ÅTGÄRD', 'ACTION_ID': 'ÅTGÄRDS-ID',
        'ALIAS_ID': 'ALIAS-ID', 'ARGUMENTS': 'ARGUMENT',
        'BUS_NAME': 'BUSSNAMN', 'CERT_FILE': 'CERTIFIKATFIL',
        'CERT': 'CERTIFIKAT', 'CERTIFICATE': 'CERTIFIKAT', 'CHECKSUM': 'KONTROLLSUMMA',
        'COMMAND': 'KOMMANDO',
        'COMMAND_LINE': 'KOMMANDORAD', 'CONFIG': 'KONFIGURATION',
        'CONFIGURATION': 'KONFIGURATION', 'DESTINATION': 'MÅL',
        'DEVICE': 'ENHET', 'DEVICE_ID': 'ENHETS-ID', 'DIRECTORY': 'KATALOG',
        'DIR': 'KATALOG', 'FILE': 'FIL', 'FILES': 'FILER',
        'FILENAME': 'FILNAMN', 'GROUP': 'GRUPP', 'HOST': 'VÄRD',
        'HOSTNAME': 'VÄRDNAMN', 'INPUT': 'INDATA',
        'INPUT_FILE': 'INDATAFIL', 'INPUT_FILE1': 'INDATAFIL1',
        'INPUT_FILE2': 'INDATAFIL2', 'KEY': 'NYCKEL',
        'MSI_FILE': 'MSI-FIL',
        'INPUT_FILES': 'INDATAFILER', 'KEY_FILE': 'NYCKELFIL', 'KIND': 'TYP',
        'LANGUAGE': 'SPRÅK', 'LOCALE': 'SPRÅKVARIANT',
        'METAINFO': 'METADATA',
        'NAME': 'NAMN', 'OPTION': 'FLAGGA', 'OPTIONS': 'FLAGGOR',
        'OUTPUT': 'UTDATA', 'OUTPUT_FILE': 'UTDATAFIL', 'PACKAGE': 'PAKET',
        'PASSWORD': 'LÖSENORD', 'PATH': 'SÖKVÄG', 'PROCESS_ID': 'PROCESS-ID',
        'PRIVKEY': 'PRIVATNYCKEL', 'PROFILE': 'PROFIL', 'REASON': 'ORSAK', 'SOURCE': 'KÄLLA',
        'START_TIME': 'STARTTID', 'SUBJECT': 'SUBJEKT', 'TARGET': 'MÅL',
        'TIMEOUT': 'TIDSGRÄNS', 'USER': 'ANVÄNDARE',
        'USERNAME': 'ANVÄNDARNAMN', 'VALUE': 'VÄRDE',
    }
    METAVARIABLE_PATTERN = re.compile(r'(?<![A-Za-z0-9_-])([A-Z][A-Z0-9]*(?:[_-][A-Z0-9]+)*)(?![A-Za-z0-9_-])')
    
    # Number patterns for localization checks
    NUMBER_WITH_COMMAS = re.compile(r'\b\d{1,3}(,\d{3})+\b')  # e.g. 1,000 or 1,000,000
    
    # Currency patterns
    CURRENCY_PATTERN = re.compile(r'[\$€£¥]\s?\d|USD|EUR|GBP|JPY')
    # Pattern to strip printf positional args (%1$s, %2$d etc.) before currency check
    PRINTF_POSITIONAL = re.compile(r'%\d+\$[a-zA-Z]')
    
    # Date format patterns (common English formats)
    DATE_PATTERNS = [
        re.compile(r'\b(?:January|February|March|April|May|June|July|August|September|October|November|December)\s+\d{1,2},?\s+\d{4}\b'),
        re.compile(r'\b\d{1,2}/\d{1,2}/\d{2,4}\b'),  # MM/DD/YYYY
        re.compile(r'\b\d{4}-\d{2}-\d{2}\b'),  # ISO format (usually OK)
    ]
    
    # Python brace format
    PYTHON_BRACE_FORMAT = re.compile(r'\{(\w*(?:\.\w+)*(?:\[[\w"\']+\])*)?(?:![rsa])?(?::[^}]*)?\}')
    
    # Newline pattern (literal \n in raw text before unescape)
    NEWLINE_LITERAL = re.compile(r'\\n')
    
    def __init__(self, config: Optional[dict] = None, disabled_rules: Optional[set] = None):
        self.config = config or {}
        self.disabled_rules = resolve_rules(disabled_rules or set())
        self.max_length = self.config.get('max_length', 500)
        self.length_ratio = self.config.get('length_ratio', 3.0)  # Translation shouldn't be 3x longer
        self.translation_memory = self.config.get('translation_memory', {})
        self._use_translation_memory = 'translation_memory' in self.config
    
    def lint_file(self, filepath: str, content: Optional[str] = None) -> LintResult:
        """Lint a single file."""
        result = LintResult(disabled_rules=self.disabled_rules, severity_overrides=self.config.get('severity', {}))
        result.files_checked = 1
        
        if content is None:
            try:
                with open(filepath, 'r', encoding='utf-8') as f:
                    content = f.read()
            except Exception as e:
                result.add(LintIssue(
                    file=filepath,
                    line=0,
                    severity=Severity.ERROR,
                    rule="file-read-error",
                    message=_("Could not read file: {error}").format(error=e)
                ))
                return result
        
        # Determine file type
        ext = Path(filepath).suffix.lower()
        
        if ext in L10N_EXTENSIONS:
            try:
                if ext == '.po':
                    self._lint_po(filepath, content, result)
                elif ext == '.ts':
                    self._lint_ts(filepath, content, result)
                elif ext == '.ftl':
                    self._lint_fluent(filepath, content, result)
                elif ext == '.xml':
                    self._lint_android_xml(filepath, content, result)
                elif ext in ('.xlf', '.xliff'):
                    self._lint_xliff(filepath, content, result)
                elif ext == '.rc':
                    self._lint_rc(filepath, content, result)
                elif ext == '.properties':
                    self._lint_properties(filepath, content, result)
                elif ext == '.strings':
                    self._lint_strings(filepath, content, result)
                elif ext == '.resx':
                    self._lint_resx(filepath, content, result)
                elif ext == '.toml':
                    self._lint_toml(filepath, content, result)
                elif ext == '.tbx':
                    self._lint_tbx(filepath, content, result)
                else:
                    self._lint_json(filepath, content, result)
            except (ValueError, SyntaxError) as exc:
                match = re.search(r'[Ll]ine (\d+)', str(exc))
                result.add(LintIssue(filepath, int(match.group(1)) if match else 1,
                                     Severity.ERROR, 'syntax-error', str(exc)))
        else:
            result.add(LintIssue(
                file=filepath,
                line=0,
                severity=Severity.ERROR,
                rule="unknown-format",
                message=_("Unknown file format: {ext}").format(ext=ext)
            ))
        
        if self.config.get('reference') and not any(i.rule == 'syntax-error' for i in result.issues):
            from l10n_project import compare_catalog
            try:
                compare_catalog(filepath, content, self.config['reference'], result)
            except (OSError, ValueError, SyntaxError) as exc:
                result.add(LintIssue(filepath, 1, Severity.ERROR, 'reference-error', str(exc)))
        return result
    
    def _lint_po(self, filepath: str, content: str, result: LintResult):
        """Lint a .po file."""
        parser = POParser(content, filepath)
        self.po_parser = parser  # Store for access in check methods
        seen_msgids = {}
        entries_count = 0
        # Initialize consistency map for this file
        self.consistency_map = {}
        # Detect language for locale-specific checks
        self._current_lang = self.config.get('language') or self._detect_language_from_po(filepath, parser)
        
        for entry in parser.entries:
            line = entry.get('_line', 0)
            msgid = entry.get('msgid', '')
            msgid_plural = entry.get('msgid_plural', '')
            msgstr = entry.get('msgstr', '')
            flags = entry.get('_flags', [])
            
            # Skip header entry
            if not msgid:
                continue
            
            entries_count += 1
            
            # Weblate and gettext catalogs can carry read-only source keys
            # whose empty target is intentional. They are not missing work.
            read_only = 'read-only' in flags

            # Check: Missing translation (handle plural forms)
            if msgid_plural:
                # Plural form: check msgstr[0], msgstr[1], etc.
                has_translation = False
                for key in entry:
                    if key.startswith('msgstr[') and entry[key]:
                        has_translation = True
                        break
                if not has_translation and not read_only:
                    result.add(LintIssue(
                        file=filepath,
                        line=line,
                        severity=Severity.ERROR,
                        rule="missing-translation",
                        message=_("Missing translation (empty msgstr)"),
                        context=msgid[:50]
                    ))
                # Use msgstr[0] for further checks
                msgstr = entry.get('msgstr[0]', '')
                
                # Check: Same plurals
                self._check_same_plurals(filepath, line, msgid, msgid_plural, entry, result)
            elif not msgstr and not read_only:
                result.add(LintIssue(
                    file=filepath,
                    line=line,
                    severity=Severity.ERROR,
                    rule="missing-translation",
                    message=_("Missing translation (empty msgstr)"),
                    context=msgid[:50]
                ))
            
            # Check: Fuzzy
            if 'fuzzy' in flags:
                result.add(LintIssue(
                    file=filepath,
                    line=line,
                    severity=Severity.WARNING,
                    rule="fuzzy",
                    message=_("Fuzzy translation needs review"),
                    context=msgid[:50]
                ))
            
            self._format_flags = set(flags)
            self._message_context = entry.get('msgctxt', '')
            forms = [(key, value) for key, value in entry.items() if key.startswith('msgstr[')] if msgid_plural else [('msgstr', msgstr)]
            previous_source_is_key = getattr(self, '_source_is_key', False)
            self._source_is_key = bool(SYMBOLIC_MESSAGE_KEY.fullmatch(msgid))
            try:
                for key, value in forms:
                    if value:
                        source = msgid if key in ('msgstr', 'msgstr[0]') else msgid_plural
                        # gettext validates every translated plural form against
                        # msgid_plural. A few upstream catalogs use incompatible
                        # printf conversions in msgid and msgid_plural, such as
                        # %i versus %u. When both forms consume the same number of
                        # arguments, matching msgstr[0] to the singular source
                        # produces a false positive and an output that msgfmt
                        # rejects. Use the plural contract in that narrow case;
                        # different argument counts are ordinary plural syntax.
                        if (key.startswith('msgstr[') and msgid_plural
                                and set(flags) & {'c-format', 'python-format'}):
                            from l10n_project import placeholder_signature
                            try:
                                singular = placeholder_signature(msgid, 'printf', explicit=True)
                                plural = placeholder_signature(msgid_plural, 'printf', explicit=True)
                            except ValueError:
                                singular = plural = ()
                            if singular and plural and len(singular) == len(plural) and singular != plural:
                                source = msgid_plural
                        self._check_translation(filepath, line, source, value, result)
            finally:
                self._source_is_key = previous_source_is_key

            # Check: Duplicates (use msgctxt+msgid as key to avoid false positives)
            msgctxt = entry.get('msgctxt', '')
            dup_key = (msgctxt, msgid)
            if dup_key in seen_msgids:
                result.add(LintIssue(
                    file=filepath,
                    line=line,
                    severity=Severity.WARNING,
                    rule="duplicate",
                    message=_("Duplicate msgid (first seen at line {line})").format(line=seen_msgids[dup_key]),
                    context=msgid[:50]
                ))
            else:
                seen_msgids[dup_key] = line
        
        # Check plural forms in header and entries
        self._check_plural_forms(filepath, parser, result)
        
        result.entries_checked += entries_count
    
    def _check_translation(self, filepath, line, source, translation, result):
        seen = set()
        # Target-only formats (nested JSON and Java properties exports) do not
        # carry English source text.  Their identifiers are context only, so
        # source/target comparisons would be fabricated diagnostics.
        target_only_methods = {
            '_check_typos', '_check_repeated_words', '_check_zero_width_space',
            '_check_unicode_integrity',
        }
        # CrowdIn exports sometimes encode a context key as ``key|Text``.
        # Run the leak detector on the full source, then use only the visible
        # text for every source-dependent quality check.
        original_source = source
        if '|' in source:
            # Only an identifier-like first segment is an internal context.
            # Ordinary prose may itself contain a vertical bar or placeholder.
            context_key = source.split('|', 1)[0]
            if context_key and len(context_key) <= 64 and re.fullmatch(r'[\w.-]+', context_key):
                # Some catalogs layer several context keys; only text after
                # the final separator is user-visible.
                _prefix, visible_text = source.split('|', 1)
                if 'context-prefix-leak' not in self.disabled_rules:
                    self._check_context_prefix_leak(filepath, line, original_source, translation, result)
                source = visible_text
        for rule, spec in RULES.items():
            if not spec.method or spec.method in ('_check_plural_forms', '_check_same_plurals'):
                continue
            if getattr(self, '_source_is_key', False) and spec.method not in target_only_methods:
                continue
            if rule in self.disabled_rules or spec.method in seen:
                continue
            if spec.method == '_check_context_prefix_leak':
                continue
            if spec.language and getattr(self, '_current_lang', '').split('_')[0].split('-')[0] != spec.language:
                continue
            seen.add(spec.method)
            getattr(self, spec.method)(filepath, line, source, translation, result)
        glossary_text = self._glossary_visible_text(translation)
        # “plugin” is English in Swedish prose. Keep API identifiers and code
        # intact by checking only the prose extracted above.
        if (getattr(self, '_current_lang', '').split('_')[0].split('-')[0] == 'sv'
                and self._find_forbidden_plugin(glossary_text)):
            result.add(LintIssue(filepath, line, Severity.WARNING, 'forbidden-term',
                "Use 'insticksmodul' instead of the English word 'plugin'", source))
        for wrong, correct, context in self.config.get('glossary_terms', []):
            if re.search(r'(?<!\w)' + re.escape(wrong) + r'(?!\w)', glossary_text, re.IGNORECASE):
                result.add(LintIssue(filepath, line, Severity.WARNING, 'glossary',
                    f"Prefer '{correct}' over '{wrong}'" + (f" ({context})" if context else ''), source))

    @staticmethod
    def _glossary_visible_text(translation):
        """Return prose for glossary checks, excluding URLs and protected code.

        RST link labels remain visible and are retained, while their destinations
        are removed. Inline literals, API roles, Godot code blocks, and bracketed
        class references are implementation tokens rather than prose.
        """
        text = translation
        # Preserve link labels but discard Godot's URL target, where English
        # API and documentation paths (for example ``tutorials/plugins/...``)
        # are not translated UI prose.
        text = re.sub(r'\[url=[^\]]+\](.*?)\[/url\]', r'\1', text,
                      flags=re.IGNORECASE | re.DOTALL)
        # Preserve the human-readable label of an RST external link and discard
        # its destination before the general URL pass.
        text = re.sub(r'`([^`<>]+?)\s*<https?://[^>]+>`_+', r'\1', text)
        text = re.sub(r'\[codeblocks\].*?\[/codeblocks\]', ' ', text,
                      flags=re.IGNORECASE | re.DOTALL)
        # Godot uses pipe-delimited icon substitutions such as ``|editor|``.
        # These are build tokens, not Swedish words, and must remain unchanged
        # so the rendered documentation can display the corresponding icons.
        text = re.sub(r'\|[A-Za-z_][A-Za-z0-9_]*\|', ' ', text)
        for tag in ('code', 'codeblock', 'gdscript', 'csharp'):
            text = re.sub(r'\[' + tag + r'\].*?\[/'+tag+r'\]', ' ', text,
                          flags=re.IGNORECASE | re.DOTALL)
        # Sphinx roles such as :ref:`class_Resource` and inline code literals.
        text = re.sub(r':[a-zA-Z0-9_-]+:`[^`]*`', ' ', text)
        text = re.sub(r'``.*?``', ' ', text, flags=re.DOTALL)
        text = re.sub(r'`[^`]*`', ' ', text)
        # Godot's bracket syntax marks API names and code, for example
        # [Resource], [param shader], [code]true[/code].
        text = re.sub(r'\[(?:class|method|member|param|signal|constant|enum|operator|annotation|theme_item)\s+[^\]]+\]', ' ', text,
                      flags=re.IGNORECASE)
        text = re.sub(r'\[[A-Z][A-Za-z0-9_]*\]', ' ', text)
        text = re.sub(r'\[(?:code|gdscript|csharp)\].*?\[/[^\]]+\]', ' ', text,
                      flags=re.IGNORECASE | re.DOTALL)
        text = re.sub(r'(?i)(?:https?://|www\.)[^\s<>\])]+', ' ', text)
        text = re.sub(r'<[^>]+>', ' ', text)
        # Keep implementation paths and built-in shader/API identifiers out of
        # prose terminology checks. ``Tween`` and ``VERTEX`` are Godot tokens;
        # lowercase prose ``tween`` and ``vertex`` must still be checked.
        text = re.sub(r'(?<![\w.-])(?:[\w.-]+/)+[\w.-]*(?![\w.-])', ' ', text)
        text = re.sub(r'(?<!\w)(?:Tween|VERTEX)(?!\w)', ' ', text)
        text = re.sub(r'\{[^}]*\}|%\([^)]+\)[a-zA-Z]|%[0-9+.# -]*[a-zA-Z]', ' ', text)
        return text

    @staticmethod
    def _find_forbidden_plugin(text):
        """Find plugin anglicisms but leave Godot API/file identifiers intact."""
        pattern = re.compile(r'(?<!\w)[\w-]*(?:plug[ -]?ins?)[\w-]*(?!\w)', re.IGNORECASE)
        for match in pattern.finditer(text):
            word = match.group(0)
            # CamelCase API names (EditorPlugin), snake_case identifiers, and
            # source paths are not Swedish prose and must remain unchanged.
            if '_' in word or '/' in word or '.' in word:
                continue
            if re.search(r'[a-z][A-Z]', word) or re.match(r'^[A-Z]{2}[a-z]', word):
                continue
            return word
        return None

    def _check_project_terms(self, filepath, line, source, translation, result):
        """Apply project-specific required and forbidden terminology."""
        context = getattr(self, '_message_context', '')
        for item in self.config.get('required_terms', []):
            if not isinstance(item, dict) or not item.get('source') or not item.get('target'):
                continue
            if item['source'].casefold() in source.casefold() and item['target'].casefold() not in translation.casefold():
                scope = item.get('context', '')
                if not scope or scope == context:
                    result.add(LintIssue(filepath, line, Severity.ERROR, 'required-term-missing',
                        f"Required term '{item['target']}' is missing", source))
        for term in self.config.get('forbidden_terms', []):
            if isinstance(term, str) and re.search(r'(?<!\w)' + re.escape(term) + r'(?!\w)', translation, re.IGNORECASE):
                result.add(LintIssue(filepath, line, Severity.WARNING, 'forbidden-term',
                    f"Forbidden term '{term}'", source))

    def _check_swedish_style_forms(self, filepath, line, source, translation, result):
        """Check unambiguous Swedish typography forms from the style guide."""
        checks = (
            (r'“', 'quote-style', 'Use Swedish quotation marks ”…”'),
            (r'\b\d{1,3}(?:\.\d{3})+\b', 'large-number-grouping', 'Group large Swedish numbers with spaces, not periods'),
            (r'\b\d+(?:,\d+)?%(?!\w)', 'percent-spacing', 'Insert a space before the percent sign in Swedish'),
            # Swedish uses an unspaced en dash in ranges (11–12). If a plain
            # hyphen has to stand in for a dash, Svenska skrivregler says to
            # put spaces around it (11 - 12). Catch ASCII hyphens without
            # spaces on both sides; allow valid en-dash ranges and the spaced
            # hyphen fallback.
            (r'(?<![*/√])\b\d+(?:-\d+|-[ \t]+\d+|[ \t]+-\d+)\b', 'number-range-dash', 'Use tankstreck (11–12) or a spaced hyphen in a Swedish number range'),
        )
        # C printf uses %% for a literal percent; it is not Swedish prose.
        # IPv4 addresses use periods as structural separators, not thousands grouping.
        style_text = re.sub(r'%%', '', translation)
        ipv4_spans = [match.span() for match in re.finditer(r'\b(?:\d{1,3}\.){3}\d{1,3}\b', style_text)]
        # Nmap accepts last-octet ranges such as 192.168.1.0-32. Preserve
        # source-matched address syntax instead of treating its hyphen as prose.
        ipv4_range_pattern = r'\b(?:\d{1,3}\.){3}\d{1,3}-\d{1,3}\b'
        source_ipv4_ranges = {m.group(0) for m in re.finditer(ipv4_range_pattern, source)}
        ipv4_range_spans = [
            m.span() for m in re.finditer(ipv4_range_pattern, style_text)
            if m.group(0) in source_ipv4_ranges
        ]
        iso_date_spans = [match.span() for match in re.finditer(r'\b\d{4}-\d{2}-\d{2}\b', style_text)]
        # Hyphens in URLs, DOIs, ISBNs and similar bibliography identifiers
        # are structural and must not be changed into Swedish range dashes.
        url_spans = [match.span() for match in re.finditer(r'https?://[^\s)>]+', style_text, re.IGNORECASE)]
        isbn_spans = [match.span() for match in re.finditer(r'\bISBN(?:-1[03])?\s*:?[ \t]*[0-9Xx][0-9Xx -]{6,}[0-9Xx]', style_text, re.IGNORECASE)]
        regex_class_spans = [match.span() for match in re.finditer(r'\[(?:\\.|[^]\\])*\]', style_text)]
        # Numeric hyphens in bibliography entries (years, page ranges, catalogue
        # references) are source metadata, not Swedish running prose. Preserve
        # complete lines that explicitly identify a citation or ISBN.
        bibliography_line_spans = [
            match.span() for match in re.finditer(
                r'(?m)^.*(?:\[#\d+\]|\bISBN(?:-1[03])?\b|\bdoi\s*:).*$',
                style_text, re.IGNORECASE
            )
        ]
        # Literal character ranges in prose/code examples, such as ``(a-z)``,
        # ``(A-Z)`` and ``(0-9)``, describe allowed characters rather than a
        # Swedish numeric interval.
        character_range_spans = [
            match.span() for match in re.finditer(r'\b[A-Za-z0-9]-[A-Za-z0-9]\b', style_text)
        ]
        # Preserve source-matched arithmetic expressions (for example
        # ``248-236=?``); their minus signs are operators, not range dashes.
        math_expression_pattern = r'\b\d+(?:[ \t]*[-+*/][ \t]*\d+)+[ \t]*=[ \t]*(?:\d+|\?)'
        source_math_expressions = {
            match.group(0) for match in re.finditer(math_expression_pattern, source)
        }
        arithmetic_expression_spans = [
            match.span() for match in re.finditer(math_expression_pattern, style_text)
            if match.group(0) in source_math_expressions
        ]
        # Preserve numeric ranges inside quoted source examples when the
        # translation keeps the complete quoted literal unchanged. These are
        # format examples (for example "1-9;15-17;19,19A"), not Swedish prose.
        source_quoted_literals = {
            match.group(0) for match in re.finditer(r'"(?:\\.|[^"\\])*"', source)
        }
        preserved_quoted_literal_spans = [
            match.span() for match in re.finditer(r'"(?:\\.|[^"\\])*"', style_text)
            if match.group(0) in source_quoted_literals
        ]
        # Encoding names such as ISO-8859-1 are identifiers. Their hyphens are
        # structural syntax, not Swedish prose number ranges.
        encoding_identifier_spans = [
            match.span() for match in re.finditer(
                r'\b(?:ISO|IEC|UTF)-\d+(?:-\d+)+(?:[-+][A-Za-z0-9.]+)?\b',
                style_text, re.IGNORECASE
            )
        ]
        # IEC standard identifiers may put the first number before the first
        # hyphen (for example IEC 61966-2-1). Protect the complete
        # identifier so its suffix cannot be mistaken for a number range.
        standard_identifier_spans = [
            match.span() for match in re.finditer(
                r'\b(?:(?:IEC|ISO)\s+\d+(?:-\d+)+|ETSI\s+TS\s+\d+\s+\d+(?:-\d+)+)\b',
                style_text, re.IGNORECASE
            )
        ]
        # CUPS PPD diagnostics end with a source-defined ``REF: Pages 16-17``
        # reference line. The range is part of the diagnostic format and must
        # remain a page citation, rather than Swedish running prose.
        ppd_reference_spans = []
        for reference in re.finditer(
                r'(?m)^[ \t]*REF:[ \t]+(?:Sida|Sidor)[ \t]+(\d+(?:[ \t]*[-–][ \t]*\d+)+),[ \t]+avsnitt[ \t]+\d+(?:\.\d+)*\.[ \t]*$',
                style_text):
            page_range = reference.group(1)
            source_reference = (
                r'(?m)^[ \t]*REF:[ \t]+Pages?[ \t]+'
                + re.escape(page_range)
                + r',[ \t]+section[ \t]+\d+(?:\.\d+)*\.[ \t]*$'
            )
            if re.search(source_reference, source):
                ppd_reference_spans.append(reference.span(1))
        for pattern, rule, message in checks:
            matches = re.finditer(pattern, style_text)
            if rule == 'large-number-grouping':
                # Preserve dotted numeric identifiers (for example LDAP OIDs)
                # when the exact digit sequence is unchanged from the source.
                source_dotted_numbers = set(re.findall(r'\b\d{1,3}(?:\.\d{3})+\b', source))
                matches = (match for match in matches if match.group(0) not in source_dotted_numbers and not any(
                    start <= match.start() and match.end() <= end
                    for start, end in ipv4_spans + url_spans + isbn_spans + bibliography_line_spans
                ))
            # ISO 8601 dates use hyphens structurally. A submatch such as
            # ``1970-01`` is not a Swedish numeric range and must be kept.
            if rule == 'number-range-dash':
                matches = (match for match in matches if not any(
                    start <= match.start() and match.end() <= end
                    for start, end in iso_date_spans + ipv4_range_spans + url_spans + isbn_spans + encoding_identifier_spans + standard_identifier_spans + ppd_reference_spans + character_range_spans + arithmetic_expression_spans + preserved_quoted_literal_spans + bibliography_line_spans
                ))
                # Character classes such as ``[0-7]`` describe command syntax,
                # not a Swedish numeric range.
                matches = (match for match in matches if not any(
                    start <= match.start() and match.end() <= end
                    for start, end in regex_class_spans
                ))
            # Some legacy PHP catalogs encode a literal percentage as ``% of``.
            # PHP's format parser treats the `o` as a conversion specifier, so
            # rewriting it to Swedish `% av` makes msgfmt reject the catalog.
            if rule == 'percent-spacing' and 'php-format' in getattr(self, '_format_flags', set()):
                matches = (match for match in matches if not re.match(
                    r'\d+(?:,\d+)?% of\b', style_text[match.start():]
                ))
            if next(matches, None):
                result.add(LintIssue(filepath, line, Severity.WARNING, rule, message, source))

    def _check_swedish_punctuation_spacing(self, filepath, line, source, translation, result):
        """Flag whitespace before ordinary Swedish punctuation."""
        # `...%40s` is a printf diagnostic fragment, not prose punctuation.
        # A literal `: ?` mirrors an intentionally spaced unknown-value label.
        # Emoticons such as `:-)` use a colon as part of the face, not as
        # sentence punctuation; do not report the space before the face.
        spacing_matches = re.finditer(r'\S[ \t]+(?:[.,?;:]|!(?!=))(?!\w)', translation)
        has_spacing_error = any(
            not re.match(r'[:;]-?[)\]D](?!\w)', translation[match.end() - 1:], re.IGNORECASE)
            and not (match.group().endswith('.') and translation[match.end():match.end() + 2] == '..')
            # Command grammars deliberately align punctuation, for example
            # ``[argument ...] ;``.  Preserve it when the exact structural
            # fragment is present in the source as well.
            and match.group() not in source
            # A standalone question mark can be a CLI metavariable. Preserve
            # it only when the source uses the same space-delimited syntax.
            and not (match.group().endswith('?') and ' ? ' in source)
            for match in spacing_matches
        )
        if (has_spacing_error
                and '?:' not in translation
                and '...%' not in translation
                and not (': ?' in translation and ': ?' in source)):
            result.add(LintIssue(
                filepath, line, Severity.WARNING, 'space-before-punctuation',
                'Remove the space before Swedish punctuation', source,
            ))

    def _check_unicode_integrity(self, filepath, line, source, translation, result):
        """Expose invisible direction controls and non-normalized text to reviewers."""
        import unicodedata
        controls = set('\u061c\u200e\u200f\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069')
        introduced = sorted(set(translation) - set(source))
        found = [f'U+{ord(char):04X}' for char in introduced if char in controls]
        if found:
            result.add(LintIssue(filepath, line, Severity.WARNING, 'bidi-control',
                'Translation introduces bidirectional control character(s): ' + ', '.join(found), source))
        if translation != unicodedata.normalize('NFC', translation):
            result.add(LintIssue(filepath, line, Severity.WARNING, 'unicode-normalization',
                'Translation is not normalized as Unicode NFC', source))

    def _lint_ts(self, filepath: str, content: str, result: LintResult):
        parser = TSParser(content, filepath)
        self._current_lang = self.config.get('language') or parser.language
        self.po_parser = None
        self.consistency_map = {}
        self._format_flags = {'qt-format'}
        for entry in parser.entries:
            line, source = entry['_line'], entry['source']
            if entry['_type'] in ('vanished', 'obsolete'):
                result.add(LintIssue(filepath, line, Severity.INFO, 'vanished',
                                     'Translation source was removed', source))
                continue
            # Qt catalogs can contain structural keys with no source or target
            # text. They are not translatable messages and must not be reported
            # as missing translations.
            if not source.strip() and all(not value.strip() for value in entry['_translations']):
                continue
            result.entries_checked += 1
            self._message_context = entry['_context']
            if entry['_type'] == 'unfinished' or any(not value.strip() for value in entry['_translations']):
                result.add(LintIssue(filepath, line, Severity.ERROR, 'missing-translation',
                                     'Unfinished/missing translation', source))
            for value in entry['_translations']:
                if value.strip():
                    self._check_translation(filepath, line, source, value, result)

    def _lint_android_xml(self, filepath: str, content: str, result: LintResult):
        self._lint_external_entries(filepath, AndroidXMLParser(content, filepath), result)

    def _lint_fluent(self, filepath: str, content: str, result: LintResult):
        self._lint_external_entries(filepath, FluentCatalogParser(content, filepath), result)

    def _lint_xliff(self, filepath: str, content: str, result: LintResult):
        self._lint_external_entries(filepath, XLIFFParser(content, filepath), result)

    def _lint_json(self, filepath: str, content: str, result: LintResult):
        self._lint_external_entries(filepath, JSONParser(content, filepath, self.config.get('json_format', 'auto')), result)

    def _lint_toml(self, filepath: str, content: str, result: LintResult):
        self._lint_external_entries(filepath, TOMLParser(content, filepath), result)

    def _lint_tbx(self, filepath: str, content: str, result: LintResult):
        self._lint_external_entries(filepath, TBXParser(content, filepath), result)

    def _lint_rc(self, filepath: str, content: str, result: LintResult):
        self._lint_external_entries(filepath, RCParser(content, filepath), result)

    def _lint_properties(self, filepath: str, content: str, result: LintResult):
        self._lint_external_entries(filepath, PropertiesParser(content, filepath), result)

    def _lint_strings(self, filepath: str, content: str, result: LintResult):
        self._lint_external_entries(filepath, StringsParser(content, filepath), result)

    def _lint_resx(self, filepath: str, content: str, result: LintResult):
        self._lint_external_entries(filepath, ResxParser(content, filepath), result)

    def _lint_external_entries(self, filepath, parser, result):
        """Run the shared checks for XLIFF and JSON source/target entries."""
        self.po_parser = None
        self.consistency_map = {}
        self._format_flags = set()
        self._is_xliff = isinstance(parser, XLIFFParser)
        default_language = self.config.get('language') or parser.language
        for entry in parser.entries:
            source = entry['source']
            # Several UI catalogs encode an internal context before `|`.  The
            # displayable source is the suffix; an empty suffix is intentional.
            source_for_checks = source.rsplit('|', 1)[-1] if '|' in source else source
            translations = entry['_translations']
            if (not entry.get('_source_is_key', False)
                    and not source.strip()
                    and all(not value.strip() for value in translations)):
                continue
            # A nested JSON catalog can include an intentionally blank key as
            # a category or sentinel.  With no source text and no target text
            # there is nothing for a translator to supply.
            if (isinstance(parser, JSONParser)
                    and entry.get('_source_is_key', False)
                    and not source.strip()
                    and all(not value.strip() for value in translations)):
                continue
            result.entries_checked += 1
            self._current_lang = self.config.get('language') or entry.get('_language') or default_language
            self._message_context = entry.get('_context', '')
            self._preserve_space = entry.get('_preserve_space', False)
            line = entry['_line']
            previous_source_is_key = getattr(self, '_source_is_key', False)
            self._source_is_key = entry.get('_source_is_key', False)
            self._check_cldr_plural_categories(filepath, line, entry, result)
            context_only_entry = '|' in source and not source_for_checks.strip()
            if any(not value.strip() for value in translations) and not context_only_entry:
                result.add(LintIssue(filepath, line, Severity.ERROR, 'missing-translation',
                                     'Unfinished/missing translation', source))
            # Plural variants are alternative forms of one entry, so they must
            # not be compared with each other by the cross-entry consistency rule.
            previous_skip = getattr(self, '_skip_consistency', False)
            self._skip_consistency = len(translations) > 1
            try:
                for value in translations:
                    if value.strip():
                        self._check_translation(filepath, line, source, value, result)
            finally:
                self._skip_consistency = previous_skip
                self._source_is_key = previous_source_is_key

    def _check_cldr_plural_categories(self, filepath, line, entry, result):
        """Require the core CLDR categories for JSON plural objects when known."""
        categories = set(entry.get('_plural_categories', ()))
        if not categories:
            return
        language = (self._current_lang or '').replace('_', '-').split('-')[0]
        expected = {
            'ar': {'zero', 'one', 'two', 'few', 'many', 'other'},
            'ru': {'one', 'few', 'many', 'other'},
            'pl': {'one', 'few', 'many', 'other'},
            'cs': {'one', 'few', 'many', 'other'},
            'ja': {'other'}, 'ko': {'other'}, 'zh': {'other'},
        }.get(language, {'one', 'other'})
        missing = expected - categories
        if missing:
            result.add(LintIssue(filepath, line, Severity.ERROR, 'cldr-plural-missing',
                'Missing CLDR plural form(s): ' + ', '.join(sorted(missing)), entry['source']))

    def _check_placeholders(self, filepath, line, source, translation, result):
        # Nested JSON exports contain only target strings. Their dotted key is
        # useful context, but is not source text and cannot define placeholders.
        if getattr(self, '_source_is_key', False):
            return
        from l10n_project import icu_signature, placeholder_signature, python_format_text
        python_source = python_format_text(source)
        python_translation = python_format_text(translation)
        flags = getattr(self, '_format_flags', set())
        icu_before = icu_signature(source)
        icu_after = icu_signature(translation)
        if icu_before or icu_after:
            if icu_before != icu_after:
                result.add(LintIssue(filepath, line, Severity.ERROR, 'placeholder-mismatch',
                    f"Placeholder mismatch (icu): source has {icu_before}, translation has {icu_after}", source))
        if 'qt-format' in flags:
            kinds = ['qt']
        elif 'c-format' in flags or 'python-format' in flags:
            kinds = ['printf']
        elif 'python-brace-format' in flags:
            kinds = ['python']
        else:
            kinds = ['printf']
            # Qt positional placeholders may be concatenated with a literal
            # word, e.g. ``%2Enter``.  The adjacent uppercase letter makes
            # this look like a C printf ``%2E`` conversion, even though Qt
            # substitutes ``%2`` and leaves ``Enter`` as UI text.  Infer Qt
            # only when source and target preserve the same such argument
            # identity, so ordinary printf diagnostics remain checked.
            qt_suffix = re.compile(r'%(L?[1-9]\d?)(?=[A-Z][a-z])')
            source_qt_suffixes = Counter(qt_suffix.findall(source))
            target_qt_suffixes = Counter(qt_suffix.findall(translation))
            if source_qt_suffixes and source_qt_suffixes == target_qt_suffixes:
                kinds = ['qt']
            # In Qt, a positional argument may be followed directly by an
            # abbreviated duration unit (``%1d`` / ``%1s``). A translator may
            # insert a separating space (``%1 d`` / ``%1 s``); that makes the
            # source look like a printf conversion to automatic detection.
            # Treat this narrow, source/target-matched unit pattern as Qt. The
            # explicit c-format flag above still takes precedence.
            qt_duration_source = Counter(re.findall(r'%(L?[1-9]\d?)([dhms])(?=\W|$)', source))
            qt_duration_target = Counter(re.findall(r'%(L?[1-9]\d?)\s+([dhms])(?=\W|$)', translation))
            if qt_duration_source and qt_duration_source == qt_duration_target:
                kinds = ['qt']
            # A lone braced UI label such as ``{All}`` is common in font and
            # layout tools. Without an explicit python-brace-format flag it
            # is literal notation, not a runtime placeholder. Keep automatic
            # detection for actual format-bearing prose while avoiding that
            # false positive.
            lone_braced_label = re.fullmatch(r'\{[A-Za-z][A-Za-z0-9 _-]*\}', python_source.strip())
            if ((self.PYTHON_BRACE_FORMAT.search(python_source) or self.PYTHON_BRACE_FORMAT.search(python_translation))
                    and not lone_braced_label):
                kinds.append('python')
            if re.search(r'%L?(?:[1-9]\d?|n)(?![\w.$])', source + ' ' + translation):
                kinds.append('qt')
        if ('no-c-format' in flags or 'no-python-format' in flags) and 'printf' in kinds:
            kinds.remove('printf')
        if 'no-python-brace-format' in flags and 'python' in kinds:
            kinds.remove('python')
        for kind in kinds:
            rule = 'python-format' if kind == 'python' else 'placeholder-mismatch'
            try:
                explicit = bool(flags & {'c-format', 'python-format', 'php-format'})
                source_for_signature = python_source if kind == 'python' else source
                translation_for_signature = python_translation if kind == 'python' else translation
                # Swedish dates use a 24-hour clock.  A source pattern such as
                # ``%-I:%M %p`` therefore correctly becomes ``%H.%M``: %I and
                # %H refer to the same time argument, while %p has no Swedish
                # equivalent.  Compare the remaining contract after normalizing
                # that locale-specific representation.
                if (kind == 'printf' and self._current_lang.lower().startswith('sv')
                        and re.search(r'%(?:-)?I', source_for_signature)
                        and re.search(r'%(?:-)?H', translation_for_signature)):
                    source_for_signature = re.sub(r'%(?:-)?I', '%H', source_for_signature)
                    source_for_signature = re.sub(r'\s*%p', '', source_for_signature)
                before = placeholder_signature(source_for_signature, kind, explicit=explicit)
                after = placeholder_signature(translation_for_signature, kind, explicit=explicit)
                if kind == 'printf' and not explicit and before != after:
                    # msgunfmt usually loses format flags. Literal suffixes
                    # such as %iHz, %uth and Swedish %ss (genitive) can then
                    # hide one side of an otherwise identical contract. Only
                    # suppress the mismatch when BOTH complete signatures
                    # agree; retain the safeguards for prose percentages and
                    # whitespace after %. Explicit format checks stay strict.
                    suffixed_before = placeholder_signature(source, kind, explicit=False, allow_suffix=True)
                    suffixed_after = placeholder_signature(translation, kind, explicit=False, allow_suffix=True)
                    if suffixed_before and suffixed_before == suffixed_after:
                        before, after = suffixed_before, suffixed_after
            except ValueError as exc:
                # PO files without an explicit python-brace-format flag often
                # contain literal braces in package descriptions and examples.
                # Only report an invalid Python format when the catalog marks
                # the entry as such; otherwise it is not evidence of a format
                # contract.
                if kind == 'python' and 'python-brace-format' not in flags:
                    continue
                result.add(LintIssue(filepath, line, Severity.ERROR, rule,
                                     f"Invalid {kind} format: {exc}", source))
                continue
            if before != after:
                result.add(LintIssue(filepath, line, Severity.ERROR, rule,
                    f"Placeholder mismatch ({kind}): source has {before}, translation has {after}", source))

    # Msgids where length checks are meaningless (translators put their own info)
    LENGTH_SKIP_MSGIDS = frozenset([
        'translator-credits', 'translator_credits',
        'translation-credits', 'translation_credits',
    ])

    @staticmethod
    def _is_synonym_instruction(source: str) -> bool:
        """Return true for iD's instruction text used as a synonym-field source."""
        return bool(re.fullmatch(
            r'<translate with synonyms or related terms for .+, separated by commas>',
            source.strip(),
            flags=re.IGNORECASE,
        ))

    def _check_length(self, filepath: str, line: int, source: str, translation: str, result: LintResult):
        """Check for length issues."""
        # iD uses this instruction as the source for fields that accept a
        # comma-separated list of translated synonyms. Its length is not
        # comparable to the target, which contains only the chosen terms.
        if self._is_synonym_instruction(source):
            return
        # Skip meta-strings where translators write their own content
        if source.strip() in self.LENGTH_SKIP_MSGIDS:
            return
        # A compact compositional label such as "in the year" -> "år" can
        # be a complete Swedish translation in a date/narration context.
        if source.strip().casefold() == 'in the year' and translation.strip().casefold() == 'år':
            return
        
        # Only warn about too-long if translation is significantly longer than source
        if len(translation) > self.max_length and len(translation) > len(source) * 1.5:
            result.add(LintIssue(
                file=filepath,
                line=line,
                severity=Severity.WARNING,
                rule="too-long",
                message=_("Translation is very long ({length} chars, max {max})").format(
                    length=len(translation), max=self.max_length
                ),
                context=source[:50]
            ))
        
        if source and len(translation) > len(source) * self.length_ratio:
            result.add(LintIssue(
                file=filepath,
                line=line,
                severity=Severity.INFO,
                rule="length-ratio",
                message=_("Translation is {ratio:.1f}x longer than source").format(
                    ratio=len(translation)/len(source)
                ),
                context=source[:50]
            ))
        
        # Check for suspiciously short translation. Symbolic runtime keys such
        # as QT_LAYOUT_DIRECTION are identifiers rather than prose.
        symbolic_key = bool(re.fullmatch(r'[A-Z][A-Z0-9_]+', source.strip()))
        if source and not symbolic_key and len(source) > 10 and len(translation) < len(source) * 0.2:
            result.add(LintIssue(
                file=filepath,
                line=line,
                severity=Severity.WARNING,
                rule="suspicious-length",
                message=_("Translation is suspiciously short ({ratio:.1f}x of source)").format(
                    ratio=len(translation)/len(source)
                ),
                context=source[:50]
            ))
    
    @staticmethod
    def _quoted_terminal_question_is_title(source: str, translation: str) -> bool:
        """Allow a quoted question title at the end of a translated UI label."""
        source_title = re.search(r"['‘“”\"]([^'’”\"]*[?!…])['’”\"]\s+\w", source)
        target_title = re.search(r"['‘“”\"]([^'’”\"]*[?!…])['’”\"]\s*$", translation)
        return bool(source_title and target_title and source_title.group(1)[-1] == target_title.group(1)[-1])

    def _check_punctuation(self, filepath: str, line: int, source: str, translation: str, result: LintResult):
        """Check for punctuation mismatches."""
        if not source or not translation:
            return
        # This is an instruction placeholder, not display text. A synonym
        # list is expected to omit its angle brackets and trailing period.
        if self._is_synonym_instruction(source):
            return
        
        # Treat '...' and '…' (U+2026) as equivalent
        # XLIFF catalogs may contain one level of HTML entities inside a
        # string (for example ``&apos;custom&apos;``).  Decode it for punctuation
        # comparison so the entity's terminating semicolon is not treated as
        # sentence punctuation.
        punctuation_map = str.maketrans({'。': '.', '！': '!', '？': '?', '：': ':', '；': ';'})
        source_stripped = self._strip_matching_terminal_quotes(unescape(source).translate(punctuation_map).rstrip())
        trans_stripped = self._strip_matching_terminal_quotes(unescape(translation).translate(punctuation_map).rstrip())
        # A terminal single-letter abbreviation in an all-caps UI label (e.g.
        # “BASE N.”) is not sentence punctuation. A full Swedish expansion can
        # correctly omit that period.
        if source_stripped.isupper() and re.search(r'\s[A-Z]\.$', source_stripped):
            return

        # Standard abbreviations used as fixed-width Swedish column headings
        # carry a period as part of the abbreviation.
        if trans_stripped in frozenset({'Inloggn.'}) or re.search(r'\b\d+\s+[A-Z]\.[A-Z]\.$', trans_stripped):
            return
        if (source_stripped.endswith('...') and trans_stripped.endswith('\u2026')) or \
           (source_stripped.endswith('\u2026') and trans_stripped.endswith('...')):
            return
        
        # Compare the terminal punctuation itself, not just whether either
        # string happens to end in some punctuation.  A source question mark
        # changed to a period (or an added ellipsis) can change the intent of
        # a UI string just as much as a missing full stop.
        trailing_tags = re.compile(r'(?:</[A-Za-z][A-Za-z0-9:_-]*>\s*)+$')

        def terminal_punctuation(text: str) -> str:
            text = trailing_tags.sub('', text).rstrip()
            text = self._strip_matching_terminal_quotes(text)
            match = re.search(r'(?:\.{2,}|[.!?:;…]+)$', text)
            if not match:
                return ''
            punctuation = match.group(0)
            # A three-dot ellipsis and the single U+2026 character are
            # typographic variants of the same terminal mark.
            return '…' if punctuation in ('...', '…') else punctuation

        source_end = terminal_punctuation(source_stripped)
        trans_end = terminal_punctuation(trans_stripped)
        if not source_end and trans_end in {'?', '!', '…'} and self._quoted_terminal_question_is_title(source, translation):
            trans_end = ''

        if source_end != trans_end:
            result.add(LintIssue(
                file=filepath,
                line=line,
                severity=Severity.WARNING,
                rule="inconsistent-punctuation",
                message=_("Terminal punctuation differs (source {source!r}, translation {translation!r})").format(
                    source=source_end, translation=trans_end),
                context=source[:50]
            ))

        # Leading and trailing non-alphanumeric characters often carry layout
        # or syntax meaning: a fragment may begin with a blank, a value may be
        # enclosed in brackets, or a message may deliberately end in a newline.
        # They are not always required to be identical in translation (notably
        # typographic quote styles and ellipses), so report a reviewable note.
        # Whitespace gets its more specific diagnostics in _check_whitespace.
        quote_chars = frozenset('"\'`“”‘’«»')

        def equivalent_boundary(left: str, right: str) -> bool:
            if left == right:
                return True
            fullwidth = {'。': '.', '！': '!', '？': '?', '：': ':', '；': ';'}
            if fullwidth.get(left, left) == fullwidth.get(right, right):
                return True
            if left in quote_chars and right in quote_chars:
                return True
            return {left, right} == {'…', '.'}

        # Runtime placeholders can move naturally in Swedish word order. Do
        # not treat their braces or symbolic angle-bracket markers (such as
        # <version> in TBX terms), or whitespace exposed by removing one at an
        # edge, as meaningful boundaries. Preserve ordinary leading/trailing
        # whitespace so it remains reviewable.
        def boundary_text(text: str) -> str:
            without_placeholders = re.sub(r'%\{[^}]+\}|<[A-Za-z_][\w.-]*>', '', text)
            if not without_placeholders.strip():
                return text
            if re.match(r'^\s*(?:%\{[^}]+\}|<[A-Za-z_][\w.-]*>)', text):
                without_placeholders = without_placeholders.lstrip()
            if re.search(r'(?:%\{[^}]+\}|<[A-Za-z_][\w.-]*>)\s*$', text):
                without_placeholders = without_placeholders.rstrip()
            return without_placeholders

        source_boundary = self._strip_matching_terminal_quotes(boundary_text(source))
        translation_boundary = self._strip_matching_terminal_quotes(boundary_text(translation))
        for position, left, right in (
            ('start', source_boundary[0], translation_boundary[0]),
            ('end', source_boundary[-1], translation_boundary[-1]),
        ):
            if (not left.isalnum() or not right.isalnum()) and not equivalent_boundary(left, right):
                result.add(LintIssue(
                    file=filepath,
                    line=line,
                    severity=Severity.INFO,
                    rule='boundary-character-mismatch',
                    message=_("Source and translation differ at {position} boundary ({source_char!r} / {translation_char!r})").format(
                        position=position, source_char=left, translation_char=right),
                    context=source[:50],
                ))

    @staticmethod
    def _strip_matching_terminal_quotes(text: str) -> str:
        """Normalize paired terminal quotes so punctuation may move outside them.

        Swedish places sentence punctuation after a closing quote even when
        English source punctuation is inside it (``“beautiful.”`` →
        ``”vacker”.``). A trailing quote should not hide or invent the final
        punctuation mark during consistency checks.
        """
        pairs = {'”': ('“', '”'), '»': ('«',), '’': ('‘', '’'), '"': ('"',), "'": ("'",)}
        while text and text[-1] in pairs:
            closer = text[-1]
            if not any(opener in text[:-1] for opener in pairs[closer]):
                break
            text = text[:-1].rstrip()
        return text
    
    def _check_capitalization(self, filepath: str, line: int, source: str, translation: str, result: LintResult):
        """Check for capitalization mismatches."""
        if not source or not translation:
            return
        # Date/time format tokens use case for token semantics, not sentence
        # capitalization (for example MM/dd/yy → dd/MM/yy).
        if re.fullmatch(r'[dMyhHmsAP/:.\- ]+', source) and re.fullmatch(r'[dMyhHmsAP/:.\- ]+', translation):
            return
        
        # A translation may intentionally begin with a runtime placeholder where
        # the source starts with ordinary text.  Comparing the identifier inside
        # `%{change}` (or an equivalent template placeholder) to source case is
        # meaningless and caused false capitalization warnings.
        if re.match(r'^\s*(?:%\{[^}]+\}|%\d*\$?[A-Za-z]|\{\{[^}]+\}\})', translation):
            return

        # Compare sentence capitalization only.  Labels that begin with a
        # number (for example code pages) do not inherit English title case.
        source_trimmed = source.lstrip()
        trans_trimmed = translation.lstrip()
        if not source_trimmed or not trans_trimmed or not source_trimmed[0].isalpha() or not trans_trimmed[0].isalpha():
            return
        source_first = source_trimmed[0]
        trans_first = trans_trimmed[0]

        # Swedish month names use lowercase even when English calendar labels
        # use title case.  They are labels, not sentence openings.
        swedish_months = {
            'January': 'januari', 'February': 'februari', 'March': 'mars',
            'April': 'april', 'May': 'maj', 'June': 'juni', 'July': 'juli',
            'August': 'augusti', 'September': 'september',
            'October': 'oktober', 'November': 'november', 'December': 'december',
            # Calendar widgets often use title-cased English abbreviations.
            # Swedish abbreviations remain lowercase when displayed as labels.
            'Jan': 'jan', 'Feb': 'feb', 'Mar': 'mar', 'Apr': 'apr',
            'May': 'maj', 'Jun': 'jun', 'Jul': 'jul', 'Aug': 'aug',
            'Sep': 'sep', 'Oct': 'okt', 'Nov': 'nov', 'Dec': 'dec',
        }
        if source_trimmed == source and translation.strip() == swedish_months.get(source_trimmed):
            return
        
        if source_first and trans_first:
            if source_first.isupper() and trans_first.islower():
                result.add(LintIssue(
                    file=filepath,
                    line=line,
                    severity=Severity.WARNING,
                    rule="inconsistent-capitalization",
                    message=_("Source starts with uppercase, translation with lowercase"),
                    context=source[:50]
                ))
    
    def _check_whitespace(self, filepath: str, line: int, source: str, translation: str, result: LintResult):
        """Check for whitespace issues."""
        # Trailing whitespace (only spaces/tabs, not newlines)
        # Don't flag if source also has trailing whitespace
        if translation != translation.rstrip(' \t') and source == source.rstrip(' \t'):
            result.add(LintIssue(
                file=filepath,
                line=line,
                severity=Severity.WARNING,
                rule="trailing-whitespace",
                message=_("Translation has trailing whitespace"),
                context=source[:50]
            ))
        
        # Missing trailing space: source ends with space but translation doesn't
        if source.endswith(' ') and not translation.endswith(' ') and translation:
            result.add(LintIssue(
                file=filepath,
                line=line,
                severity=Severity.WARNING,
                rule="missing-trailing-space",
                message=_("Source ends with space but translation does not"),
                context=translation[-50:]
            ))
        
        # Missing leading space: source starts with space but translation doesn't
        if source.startswith(' ') and not translation.startswith(' ') and translation:
            result.add(LintIssue(
                file=filepath,
                line=line,
                severity=Severity.WARNING,
                rule="missing-leading-space",
                message=_("Source starts with space but translation does not"),
                context=translation[:50]
            ))
        
        # Double spaces — only between words (not leading indentation)
        # Skip when source also has double spaces (intentional formatting)
        has_double = False
        if '  ' not in source:
            for tline in translation.split('\n'):
                stripped = tline.lstrip()
                if '  ' in stripped:
                    if re.search(r'\w  +\w', stripped):
                        has_double = True
                        break
        if has_double:
            result.add(LintIssue(
                file=filepath,
                line=line,
                severity=Severity.INFO,
                rule="double-spaces",
                message=_("Translation contains double spaces between words"),
                context=source[:50]
            ))
    
    def _check_quotes(self, filepath: str, line: int, source: str, translation: str, result: LintResult):
        """Check for quote consistency."""
        # Skip strings containing HTML attributes (href="...", src="...", etc.)
        # where straight quotes inside tags are expected alongside typographic quotes in text
        if re.search(r'<[^>]+="[^"]*"', translation):
            return
        
        # Programming examples such as Texture("name", index) must retain
        # straight quotes even when surrounding Swedish prose uses ”…”.
        prose = re.sub(r'\b[A-Za-z_]\w*\([^\n]*?"[^\n]*?"[^\n]*?\)', '', translation)
        # Detect mixed quote styles in prose.
        straight_quotes = prose.count('"') + prose.count("'")
        curly_quotes = prose.count('\u201c') + prose.count('\u201d') + prose.count('\u2018') + prose.count('\u2019')
        german_quotes = translation.count('\u201e')  # Only „ (U+201E), don't re-count chars in curly_quotes
        
        quote_styles = sum(1 for c in [straight_quotes, curly_quotes, german_quotes] if c > 0)
        if quote_styles > 1:
            result.add(LintIssue(
                file=filepath,
                line=line,
                severity=Severity.INFO,
                rule="mixed-quotes",
                message=_("Translation has mixed quote styles"),
                context=source[:50]
            ))
    
    # Real HTML tags only (exclude man page B<>, I<>, shell redirects, math comparisons)
    _REAL_HTML_TAG = re.compile(
        r'</?(?:a|b|i|u|p|br|hr|em|tt|li|ul|ol|dl|dt|dd|td|th|tr|div|span|pre|code|strong|'
        r'table|thead|tbody|img|font|center|blockquote|h[1-6]|sup|sub|small|big|'
        r'input|select|option|form|label|textarea|button)(?:\s[^>]*)?>',
        re.IGNORECASE
    )

    def _check_html_tags(self, filepath: str, line: int, source: str, translation: str, result: LintResult):
        """Check for HTML tag mismatches.
        
        Only flags when both source and translation contain HTML-like tags,
        to avoid false positives where <option> in source is descriptive
        text translated to <flagga> in Swedish (not actual HTML).
        """
        # Attributes may be serialized with different quote styles by Qt/PO
        # tooling (for example href='…' becomes href="…").  Structural tag
        # comparison must not report that benign normalization as an error.
        canonical = lambda value: re.sub(r'\s+[^>]*', '', value).lower()
        source_tags = sorted(canonical(tag) for tag in self._REAL_HTML_TAG.findall(source))
        trans_tags = sorted(canonical(tag) for tag in self._REAL_HTML_TAG.findall(translation))
        
        # Skip if translation has no HTML tags at all — source tags are likely
        # descriptive terms (e.g., <option> → <flagga>) not actual markup
        if source_tags != trans_tags and source_tags and trans_tags:
            result.add(LintIssue(
                file=filepath,
                line=line,
                severity=Severity.ERROR,
                rule="html-tag-mismatch",
                message=_("HTML tags mismatch: source has {source}, translation has {trans}").format(
                    source=source_tags, trans=trans_tags
                ),
                context=source[:50]
            ))
    
    def _check_escapes(self, filepath: str, line: int, source: str, translation: str, result: LintResult):
        """Check for escaped character mismatches (newlines, tabs, etc.)."""
        # PO imports can normalize Windows CRLF line endings to LF. They carry
        # the same line structure and must not be treated as a missing escape.
        source = source.replace('\r\n', '\n')
        translation = translation.replace('\r\n', '\n')
        # XLIFF UI prose is often line-wrapped in XML for readability. In
        # normal flow text, those source newlines collapse to spaces when
        # rendered. Only enforce newline parity when XLIFF explicitly marks
        # whitespace as preserved or the text is preformatted.
        if (getattr(self, '_is_xliff', False)
                and not getattr(self, '_preserve_space', False)
                and not re.search(r'<\s*(?:pre|textarea)\b', source, re.IGNORECASE)):
            source = source.replace('\n', ' ')
            translation = translation.replace('\n', ' ')
        # Count actual escape characters (after unescape has been applied)
        escape_chars = {'\n': '\\n', '\t': '\\t', '\r': '\\r'}
        
        source_counts = {char: source.count(char) for char in escape_chars}
        trans_counts = {char: translation.count(char) for char in escape_chars}
        
        # Find mismatches
        mismatches = []
        for char, name in escape_chars.items():
            src_count = source_counts[char]
            trans_count = trans_counts[char]
            if src_count != trans_count and src_count > 0:
                mismatches.append(f"{name}: {src_count}→{trans_count}")
        
        if mismatches:
            result.add(LintIssue(
                file=filepath,
                line=line,
                severity=Severity.ERROR,
                rule="escaped-chars-mismatch",
                message=_("Escape character count mismatch: {details}").format(
                    details=", ".join(mismatches)
                ),
                context=source[:50].replace('\n', '\\n')
            ))
    
    @staticmethod
    def _strip_html_entities(text: str) -> str:
        """Remove HTML entities like &amp; &lt; &gt; &quot; to avoid false accelerator matches."""
        return re.sub(r'&[a-zA-Z]+;', '', text)

    @staticmethod
    def _strip_markdown_italics(text: str) -> str:
        """Remove paired Markdown underscore emphasis before checking mnemonics.

        A leading underscore in ``_Ödlan_`` is emphasis punctuation, not a
        keyboard accelerator. Unmatched underscores are kept because importers
        can use a single underscore as an accelerator marker.
        """
        text = re.sub(r'(?<!\w)__(?!\s)(.+?)(?<!\s)__(?!\w)', r'\1', text)
        return re.sub(r'(?<!\w)_(?!\s)(.+?)(?<!\s)_(?!\w)', r'\1', text)

    def _check_accelerators(self, filepath: str, line: int, source: str, translation: str, result: LintResult):
        """Check keyboard accelerator consistency."""
        # Strip HTML entities before checking — &amp; is not an accelerator
        source_clean = self._strip_markdown_italics(self._strip_html_entities(source))
        trans_clean = self._strip_markdown_italics(self._strip_html_entities(translation))
        source_accels = [match.group(1) or match.group(2)
                         for match in self.ACCELERATOR_PATTERN.finditer(source_clean)]
        trans_accels = [match.group(1) or match.group(2)
                        for match in self.ACCELERATOR_PATTERN.finditer(trans_clean)]
        
        # Some importers need a mnemonic marker placed after the first
        # character to distinguish a valid Swedish translation from source
        # text (for example `_OK` → `O_K`).  Treat that single marker as an
        # accelerator only when the source already has one.
        if source_accels and not trans_accels and translation.count('_') == 1:
            fallback = re.search(r'_(\w)', trans_clean)
            trailing = re.search(r'(\w)_', trans_clean)
            if fallback:
                trans_accels = [fallback.group(1)]
            elif trailing:
                trans_accels = [trailing.group(1)]
        # Check if accelerator exists in source but not translation
        if source_accels and not trans_accels:
            result.add(LintIssue(
                file=filepath,
                line=line,
                severity=Severity.WARNING,
                rule="keyboard-shortcut-missing",
                message=_("Keyboard accelerator missing in translation"),
                context=source[:50]
            ))
        
        # Check for Nordic chars as accelerators
        for accel in trans_accels:
            if accel in self.NORDIC_CHARS:
                result.add(LintIssue(
                    file=filepath,
                    line=line,
                    severity=Severity.ERROR,
                    rule="nordic-accelerator",
                    message=_("Nordic character '{char}' used as keyboard accelerator").format(char=accel),
                    context=source[:50]
                ))
    
    def _check_numerics(self, filepath: str, line: int, source: str, translation: str, result: LintResult):
        """Check that numbers in source appear in translation."""
        # Find all numbers in source
        # Swedish decimal separators normally use a comma, while source text
        # commonly uses a decimal point.  Compare a normalized representation
        # so that 0.5 → 0,5 does not become a false positive.
        def localized_numbers(text: str) -> set[str]:
            """Return numeric values while preserving grouped thousands and clocks."""
            # Normalize English 12-hour times before extracting individual
            # numbers. Swedish commonly uses a 24-hour clock with a dot, for
            # example ``4:30 pm`` → ``16.30`` and ``9:00 am`` → ``9.00``.
            clock_pattern = r'\b(\d{1,2}):(\d{2})\s*([AaPp][Mm])\b'
            clock_values: set[str] = set()

            def clock(match: re.Match) -> str:
                hour, minute, suffix = int(match.group(1)), match.group(2), match.group(3).lower()
                if suffix == 'pm' and hour < 12:
                    hour += 12
                elif suffix == 'am' and hour == 12:
                    hour = 0
                clock_values.add(f"{hour}.{minute}")
                return ' '

            text = re.sub(clock_pattern, clock, text)
            # Some technical sources list protocol versions as ``v.1,2``.
            # This is a version list, not the decimal value 1,2; Swedish
            # naturally writes it as ``v1, v2``. Split the source form before
            # extracting numbers so equivalent version lists compare equal.
            text = re.sub(
                r'\bv\.(\d+(?:,\d+)+)',
                lambda match: ' '.join(f"v{part}" for part in match.group(1).split(',')),
                text,
            )
            grouped_pattern = r'\b\d{1,3}(?:[ ,]\d{3})+\b'
            grouped = re.findall(grouped_pattern, text)
            values = clock_values | {number.replace(',', '').replace(' ', '') for number in grouped}
            # Mask grouped values so ``1 400`` is compared as 1400, rather
            # than as two independent values.
            remainder = re.sub(grouped_pattern, ' ', text)
            values |= {
                number.replace(',', '.')
                for number in re.findall(r'\b\d+(?:[.,]\d+)?\b', remainder)
            }
            return values

        source_nums = localized_numbers(source)
        trans_nums = localized_numbers(translation)
        
        # Numbers in source but not in translation
        missing = source_nums - trans_nums
        # Swedish UI copy commonly spells small cardinal numbers out.  A
        # source requirement such as "at least 1 project" is fully retained
        # by "minst ett projekt" and must not be reported as a mismatch.
        swedish_cardinals = {
            '0': {'noll'}, '1': {'en', 'ett'}, '2': {'två'}, '3': {'tre'},
            '4': {'fyra'}, '5': {'fem'}, '6': {'sex'}, '7': {'sju'},
            '8': {'åtta'}, '9': {'nio'}, '10': {'tio'},
            '11': {'elva'}, '12': {'tolv'},
        }
        translation_words = set(re.findall(r'\b[\wåäöÅÄÖ]+\b', translation.lower()))
        missing = {
            number for number in missing
            if not (number in swedish_cardinals and translation_words & swedish_cardinals[number])
        }
        # Some fixed idioms carry a literal source number that Swedish renders
        # naturally without it: “forty winks” is a “tupplur”.
        if ('forty winks' in source.lower() or '40 winks' in source.lower()) and 'tupplur' in translation_words:
            missing.discard('40')
        if missing and len(source_nums) <= 3:  # Only inform for few numbers
            result.add(LintIssue(
                file=filepath,
                line=line,
                severity=Severity.INFO,
                rule="numeric-mismatch",
                message=_("Numbers {nums} from source missing in translation").format(nums=missing),
                context=source[:50]
            ))
    
    def _check_context_prefix_leak(self, filepath: str, line: int, source: str, translation: str, result: LintResult):
        """Detect XLIFF/CrowdIn context keys accidentally shown to users."""
        if '|' not in source:
            return
        prefix, text = source.split('|', 1)
        if not prefix or not text or len(prefix) > 64 or not re.fullmatch(r'[\w.-]+', prefix):
            return
        if translation.startswith(prefix + '|'):
            result.add(LintIssue(filepath, line, Severity.WARNING, 'context-prefix-leak',
                _("Translation starts with the source context key '{prefix}|' ").format(prefix=prefix), source[:50]))

    def _check_untranslated(self, filepath: str, line: int, source: str, translation: str, result: LintResult):
        """Check for common English words left in translation."""
        # Only check if source looks English
        if not any(w in source.lower() for w in ['the', 'and', 'is', 'are']):
            return
        
        trans_words = set(re.findall(r'\b[a-zA-Z]+\b', translation.lower()))
        found_english = trans_words & self.COMMON_ENGLISH
        
        # Remove words that also appear in source (might be intentional)
        source_words = set(re.findall(r'\b[a-zA-Z]+\b', source.lower()))
        suspicious = found_english - source_words
        
        # Also check if translation contains source words
        if len(suspicious) >= 3:  # Only warn if multiple common words
            result.add(LintIssue(
                file=filepath,
                line=line,
                severity=Severity.WARNING,
                rule="untranslated-words",
                message=_("Translation may contain untranslated English: {words}").format(
                    words=list(suspicious)[:5]
                ),
                context=source[:50]
            ))
    
    def _check_repeated_words(self, filepath: str, line: int, source: str, translation: str, result: LintResult):
        """Check for repeated words."""
        # Swedish “är det det” is a grammatical demonstrative construction.
        # Markup names such as <varname> are syntax, not repeated prose.
        strip_markup = lambda text: re.sub(r'</?[A-Za-z][\w:.-]*(?:\s[^>]*)?>', '', text)
        translation_for_repeat = strip_markup(translation)
        source_for_repeat = strip_markup(source)
        # Headings and HTML table cells are structural labels.  Counting them
        # with adjacent prose can manufacture duplicate-word warnings.
        def prose_lines(text):
            return '\n'.join(
                ' ' if re.match(r'\s*#{1,6}\s', line)
                or re.search(r'<\s*/?\s*(?:table|tr|td|th)\b', line, re.IGNORECASE)
                else line
                for line in text.split('\n')
            )
        translation_for_repeat = prose_lines(translation_for_repeat)
        source_for_repeat = prose_lines(source_for_repeat)
        # Slash-separated abbreviations such as I/O contain separate tokens.
        # In a phrase like "i I/O-graf" the first acronym token falsely looks
        # like a duplicated Swedish preposition.
        slash_abbreviation = r'\b[\w]+(?:/[\w]+)+\b'
        translation_for_repeat = re.sub(slash_abbreviation, ' ', translation_for_repeat)
        source_for_repeat = re.sub(slash_abbreviation, ' ', source_for_repeat)
        translation_for_repeat = re.sub(r'\bär det det\b', 'är det', translation_for_repeat, flags=re.IGNORECASE)
        words = re.findall(r'\b(\w+)\s+\1\b', translation_for_repeat, re.IGNORECASE)
        source_words = re.findall(r'\b(\w+)\s+\1\b', source_for_repeat, re.IGNORECASE)
        # A translated sound effect can use a different word (COUGH → HOST),
        # while retaining the intentional repetition from the source.
        # A repeated digit group in a formatted number (1,000,000) is not a
        # repeated word; the punctuation-stripped representation can otherwise
        # make numeric groups look like duplicated tokens.
        words = [word for word in words if not word.isdigit()]
        unexpected = [] if source_words else words
        if unexpected:
            result.add(LintIssue(
                file=filepath,
                line=line,
                severity=Severity.WARNING,
                rule="repeated-words",
                message=_("Repeated word: '{word}'").format(word=unexpected[0]),
                context=source[:50]
            ))
    
    def _check_cross_newline_duplicates(self, filepath: str, line: int, source: str, translation: str, result: LintResult):
        """Check for words duplicated across newline boundaries (e.g. 'word\\nword')."""
        # HTML table cells can end and begin with the same tag, while encoded
        # entities such as ``&gt;`` are markup rather than repeated words.
        entity_pattern = r'&(?:#\d+|#x[0-9A-Fa-f]+|[A-Za-z][A-Za-z0-9]+);'
        lines = translation.split('\n')
        for i in range(len(lines) - 1):
            adjacent = lines[i] + '\n' + lines[i + 1]
            if (re.match(r'\s*#{1,6}\s', lines[i])
                    or re.match(r'\s*#{1,6}\s', lines[i + 1])
                    or lines[i].lstrip().startswith('|')
                    or lines[i + 1].lstrip().startswith('|')
                    or re.search(r'<\s*/?\s*(?:table|tr|td|th)\b', adjacent, re.IGNORECASE)):
                continue
            left = re.sub(entity_pattern, ' ', lines[i])
            right = re.sub(entity_pattern, ' ', lines[i + 1])
            end_words = left.rstrip().split()
            start_words = right.lstrip().split()
            if not end_words or not start_words:
                continue
            end_word = end_words[-1].strip('.,;:!?"\'()[]{}')
            start_word = start_words[0].strip('.,;:!?"\'()[]{}')
            # Skip short words (prepositions etc.), markdown headers, list markers, digits
            if (len(end_word) < 3 or len(start_word) < 3
                    or end_word.startswith('%') or start_word.startswith('%')
                    or end_word.startswith('#') or end_word.startswith('-')
                    or end_word.startswith('*') or end_word.startswith('>')
                    or end_word.isdigit()):
                continue
            if end_word.lower() == start_word.lower():
                result.add(LintIssue(
                    file=filepath,
                    line=line,
                    severity=Severity.WARNING,
                    rule="cross-newline-duplicate",
                    message=_("Word '{word}' duplicated across line break").format(word=end_word),
                    context=source[:50]
                ))
                break  # One report per entry is enough
    
    # Patterns for false positive detection in source-equals-translation
    _CAMELCASE_RE = re.compile(r'^[A-Z][a-z]+(?:[A-Z][a-z]+)+$')
    _ALLCAPS_RE = re.compile(r'^[A-Z][A-Z0-9_\-./: ]{0,60}$')
    _IDENTIFIER_RE = re.compile(r'^[A-Za-z_][A-Za-z0-9_.\-]+$')
    _FORMAT_ONLY_RE = re.compile(r'^[%\-\d.#+ *]*[sdifcpxXeEgGulLhq]+$')
    _PATH_RE = re.compile(r'^[/~]|^[a-z]+://')
    # Enhanced false positive detection patterns
    _EMAIL_RE = re.compile(r'^[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}$')
    _URL_RE = re.compile(r'^https?://[^\s]+$')
    _FILEPATH_RE = re.compile(r'^[/\\]|^[a-zA-Z]:[/\\]|^\./|^\.\./|^~/')
    _FORMAT_SPECIFIER_RE = re.compile(r'^%[sd%]$|^%\d*\.\d*[sd]$|^%\d+\$[sd]$')
    _PROGRAMMING_KEYWORD_RE = re.compile(r'^(null|true|false|void|int|str|string|bool|boolean|float|double|long|short|char|byte|const|static|public|private|protected|if|else|for|while|switch|case|break|continue|return|import|from|class|def|function|var|let|const)$', re.IGNORECASE)
    _BRAND_WORDS = {
        'canon', 'epson', 'hp', 'nikon', 'sony', 'samsung', 'fuji', 'fujifilm',
        'kodak', 'olympus', 'pentax', 'panasonic', 'leica', 'ricoh', 'sigma',
    }
    _COMMON_ENGLISH_SRC_EQ = {
        'the', 'is', 'are', 'was', 'were', 'been', 'have', 'has', 'had',
        'this', 'that', 'will', 'would', 'could', 'should', 'for', 'with',
        'from', 'into', 'your', 'you', 'can', 'not', 'and', 'but', 'which',
        'when', 'where', 'what', 'how', 'why', 'also', 'only', 'must', 'may',
    }

    def _is_likely_false_positive_src_eq(self, source: str) -> bool:
        """Check if source-equals-translation is likely a false positive."""
        s = source.strip()
        if len(s) <= 3:
            return True
        if not any(c.isalpha() for c in s):
            return True
        # Keyboard shortcuts deliberately retain their platform key labels,
        # for example "⌘ + Backspace".  They are not untranslated prose.
        if '+' in s and (any(key in s for key in '⌘⌥⌃⇧') or re.search(r'\b(?:Ctrl|Alt|Shift)\b', s)):
            return True
        if self._FORMAT_ONLY_RE.match(s):
            return True
        if self._PATH_RE.match(s):
            return True
        if self._CAMELCASE_RE.match(s):
            return True
        if self._ALLCAPS_RE.match(s) and len(s) <= 30:
            return True
        if self._IDENTIFIER_RE.match(s) and ' ' not in s:
            return True
        # Enhanced false positive detection (from task requirements)
        if self._EMAIL_RE.match(s):
            return True
        if self._URL_RE.match(s):
            return True
        if self._FILEPATH_RE.match(s):
            return True
        if self._FORMAT_SPECIFIER_RE.match(s):
            return True
        if self._PROGRAMMING_KEYWORD_RE.match(s):
            return True
        words = s.split()
        if words and words[0].startswith('-'):
            return True
        if len(words) == 1:
            if s[0].isupper():
                return True
            if s.islower() and len(s) <= 15 and s.lower() not in self._COMMON_ENGLISH_SRC_EQ:
                return True
        if len(words) == 2 and all(w[0].isupper() for w in words if w):
            return True
        if any(w.lower() in self._BRAND_WORDS for w in words):
            return True
        special_chars = sum(1 for c in s if c in '=|<>[]{}()@#$')
        if special_chars >= 2:
            return True
        placeholders = self.PRINTF_PATTERN.findall(s)
        alpha_len = sum(1 for c in s if c.isalpha())
        if placeholders and alpha_len < 10:
            return True
        if re.match(r'^[\d.,x\u00d7X\s]+(?:DPI|dpi|mm|cm|in|pt|px|lpi)\b', s):
            return True
        if re.match(r'^[\d.,xX\u00d7\s\-]+(?:\s+(?:in|mm|cm))?\s*(?:label|sheet)?$', s.strip()):
            return True
        paper_keywords = {'iso', 'jis', 'ansi', 'letter', 'legal', 'tabloid', 'executive', 'super', 'folio'}
        if len(words) <= 4 and any(w.lower() in paper_keywords for w in words):
            return True
        if re.search(r'version\s+[\d.]+', s, re.IGNORECASE):
            return True
        if alpha_len < len(s) * 0.3 and len(s) > 3:
            return True
        if '@' in s or '${' in s:
            return True
        if re.match(r'^(?:Extra|Channel|Slot|Tray|Bin|Mode|Type|Level)\s+\d+$', s):
            return True
        return False

    def _check_source_equals_translation(self, filepath: str, line: int, source: str, translation: str, result: LintResult):
        """Check if translation is identical to source."""
        if len(source) < 5 or not any(c.isalpha() for c in source):
            return
        if source == translation:
            if self._is_likely_false_positive_src_eq(source):
                return
            words = set(w.lower() for w in re.findall(r'[a-zA-Z]+', source))
            has_english = bool(words & self._COMMON_ENGLISH_SRC_EQ)
            severity = Severity.WARNING if len(source) > 30 and has_english else Severity.INFO
            result.add(LintIssue(
                file=filepath,
                line=line,
                severity=severity,
                rule="source-equals-translation",
                message=_("Translation is identical to source (possibly untranslated)"),
                context=source[:80]
            ))
    
    def _check_option_values(self, filepath: str, line: int, source: str, translation: str, result: LintResult):
        """Check for inconsistent option value placeholders."""
        # Find option values like --option=VALUE or --option VALUE
        source_values = set(self.OPTION_VALUE_PATTERN.findall(source))
        
        if not source_values:
            return
        
        # Check if these values appear in translation
        for value in source_values:
            # Value should either be kept as-is or translated consistently
            # Check if the value is missing entirely (not even translated)
            value_lower = value.lower()
            trans_lower = translation.lower()
            
            # Look for the value in translation (case-insensitive)
            if value not in translation and value_lower not in trans_lower:
                # Check if there's a similar uppercase word that might be the translation
                trans_upper_words = re.findall(r'\b[A-ZÅÄÖ][A-ZÅÄÖ0-9_]+\b', translation)
                if not trans_upper_words:
                    result.add(LintIssue(
                        file=filepath,
                        line=line,
                        severity=Severity.WARNING,
                        rule="option-value-missing",
                        message=_("Option value '{value}' from source not found in translation").format(value=value),
                        context=source[:50]
                    ))

    def _check_metavariables(self, filepath: str, line: int, source: str, translation: str, result: LintResult):
        """Flag known English CLI metavariables in Swedish translations.

        A curated set of descriptive argument names is checked in ordinary CLI
        syntax and in ``NAME := ...`` usage-grammar declarations. Literal
        command-line options (for example ``--action-id``), format placeholders,
        identifiers and standard acronyms are left untouched.
        """
        tokens = set()
        usage_context = bool(re.search(r'(?im)^\s*(?:usage|användning)\s*:', source))
        for source_line in source.splitlines() or [source]:
            # Usage grammars often define a translatable metavariable on the
            # left of ``:=`` (for example ``ARGUMENTS := [...]``). Check that
            # label independently of its right-hand syntax, which can contain
            # lowercase option names and therefore is not an all-caps line.
            assignment = re.match(r'^\s*([A-Z][A-Z0-9]*(?:[_-][A-Z0-9]+)*)\s*:=', source_line)
            if assignment:
                label = assignment.group(1)
                if label in self.SV_METAVARIABLES:
                    tokens.add(label)
            syntax_only = (bool(source_line.strip()) and not re.search(r'[a-z]', source_line)
                           and ':=' not in source_line
                           and not re.search(r'[^\sA-Z0-9_.,:|<>\[\](){}…/+-]', source_line))
            option_match = re.search(
                r'--?[A-Za-z][\w-]*(?:=|\s+)(?:[A-Z][A-Z0-9_-]*)(?:[\s,]+[A-Z][A-Z0-9_-]*)*',
                source_line)
            option_present = bool(re.search(r'--?[A-Za-z][\w-]*(?:=|\s+)', source_line))
            usage_command = usage_context and bool(re.fullmatch(
                r'\s*[a-z][\w.-]*(?:\s+(?:\[[A-Z][A-Z0-9_-]*(?:…|\.\.\.)?\]|<[A-Z][A-Z0-9_-]*>|[A-Z][A-Z0-9_-]*(?:…|\.\.\.)?))+\s*',
                source_line))
            for match in self.METAVARIABLE_PATTERN.finditer(source_line):
                token = match.group(1)
                if token not in self.SV_METAVARIABLES:
                    continue
                before, after = source_line[:match.start()], source_line[match.end():]
                # Build-system substitutions such as @NAME@ are placeholders, not
                # human-readable metavariables, and must stay byte-for-byte intact.
                if (before.endswith('@') and after.startswith('@')) or before.endswith('$'):
                    continue
                # PATH in “not in PATH” names the process environment variable,
                # while PATH in a usage signature is a translatable argument.
                if token == 'PATH' and re.search(r'(?i)\b(?:in|from)\s+$', before):
                    continue
                compact_usage = bool(re.fullmatch(r'\s*[\[<({]?' + re.escape(token) + r'(?:…|\.\.\.)?[\]>)}]?\s*', source_line))
                command_value = option_match and option_match.start() <= match.start() < option_match.end()
                comma_option_value = option_present and bool(re.search(
                    r'\[[^\]]*' + r'(?<![A-Za-z0-9_-])' + re.escape(token) + r'(?![A-Za-z0-9_-])' + r'[^\]]*\]',
                    source_line))
                prose_argument = bool(re.search(r'(?i)\b(?:about|of|for|in|with|use|using|directory|file|path|device|owner of)\s+$', before))
                if syntax_only or command_value or comma_option_value or compact_usage or usage_command or prose_argument:
                    tokens.add(token)
        for token in sorted(tokens):
            expected = self.SV_METAVARIABLES.get(token)
            if not expected:
                continue
            if not re.search(r'(?<![A-Za-z0-9_-])' + re.escape(token) + r'(?![A-Za-z0-9_-])', translation):
                continue
            message = _("Translate metavariable '{source}' as '{target}'").format(source=token, target=expected)
            result.add(LintIssue(filepath, line, Severity.WARNING, 'metavariable-translation', message, source[:80]))


    def _check_number_localization(self, filepath: str, line: int, source: str, translation: str, result: LintResult):
        """Check that numbers use localized formatting (e.g. 1,000 → 1 000 in Swedish)."""
        # Find comma-separated numbers in translation that look like English formatting
        english_nums = self.NUMBER_WITH_COMMAS.findall(translation)
        if english_nums:
            # Check if source also has them (might be intentional)
            source_nums = self.NUMBER_WITH_COMMAS.findall(source)
            if english_nums and source_nums:
                result.add(LintIssue(
                    file=filepath,
                    line=line,
                    severity=Severity.INFO,
                    rule="number-localization",
                    message=_("Number formatting may not be localized (e.g. 1,000 should be 1 000 in some locales)"),
                    context=source[:50]
                ))

    def _check_decimal_separator(self, filepath: str, line: int, source: str, translation: str, result: LintResult):
        """Check that decimal points in numbers are localized to commas in Swedish.
        
        English: 1.5, 3.14, 0.001
        Swedish: 1,5  3,14  0,001
        
        Skip: version numbers (2.0.1), IP addresses, filenames, format strings,
              numbers identical in source and translation (likely intentional).
        """
        target_lang = getattr(self, '_current_lang', 'sv').split('_')[0].split('-')[0]
        if not target_lang.startswith('sv'):
            return
        
        # Find decimal numbers in translation: digit(s).digit(s)
        # Must be preceded by space/start and followed by space/end/punctuation
        decimal_pattern = re.compile(r'(?:^|(?<=[\s(=:,]))(\d+\.\d+)(?=[\s).,;:!?\n]|$)')
        
        trans_decimals = decimal_pattern.findall(translation)
        if not trans_decimals:
            return

        # OAuth 2.0 is the standardized protocol name; its dot is not a
        # Swedish decimal separator and must remain unchanged in translations.
        oauth_2_0 = re.search(r'\bOAuth\s+(2\.0)\b', translation, re.IGNORECASE)
        
        # Get decimals from source too
        # Preserve dotted numeric versions even when a suffix such as ``+`` means
        # they do not fit the prose-decimal boundary pattern (for example TLS 1.3+).
        source_decimals = set(re.findall(r'\d+\.\d+', source))
        
        for num in trans_decimals:
            # Periods between groups of three digits are sometimes used as a
            # thousands separator in imported text (1.464, 280.000), not a
            # decimal point. Swedish groups large numbers with spaces. The
            # dedicated style rule reports these cases with the right remedy.
            if re.fullmatch(r'\d{1,3}(?:\.\d{3})+', num):
                continue

            # Skip if same number exists in source (likely intentional: version, constant)
            if num in source_decimals:
                continue

            # Preserve the official spelling of OAuth 2.0 when the protocol
            # version is expanded from a compact source such as OAuth2.
            if num == '2.0' and oauth_2_0 and translation.find(num) == oauth_2_0.start(1):
                continue
            
            # Skip time formats: H.MM or HH.MM (for example 9.00, 12.30, 23.59).
            # Swedish uses a dot between hours and minutes.
            parts = num.split('.')
            if len(parts) == 2 and len(parts[0]) in (1, 2) and len(parts[1]) == 2:
                try:
                    h, m = int(parts[0]), int(parts[1])
                    if 0 <= h <= 23 and 0 <= m <= 59:
                        continue
                except ValueError:
                    pass
            
            # Skip version-like numbers (more than one dot: 2.0.1, 3.14.1)
            # Check if this number is part of a longer dotted sequence
            ver_pattern = re.compile(re.escape(num) + r'\.\d')
            if ver_pattern.search(translation):
                continue
            
            # Skip if preceded by a dot (part of version: x.1.5)
            idx = translation.find(num)
            if idx > 0 and translation[idx-1] == '.':
                continue
            
            # Skip format strings (%.2f, %3.1f)
            if idx > 0 and translation[idx-1] == '%':
                continue
            
            # Skip IP-like patterns (four dot-separated groups)
            ip_pattern = re.compile(r'\d+\.\d+\.\d+\.\d+')
            if ip_pattern.search(translation):
                # Check if our number is part of it
                for m in ip_pattern.finditer(translation):
                    if m.start() <= idx < m.end():
                        break
                else:
                    # Not part of IP, flag it
                    result.add(LintIssue(
                        file=filepath,
                        line=line,
                        severity=Severity.WARNING,
                        rule="decimal-separator",
                        message=_("Decimal point «{num}» should use comma in Swedish (e.g. {fix})").format(
                            num=num, fix=num.replace('.', ',')),
                        context=source[:60],
                    ))
                continue
            
            # Skip filenames (word.ext pattern)
            if idx > 0:
                before = translation[:idx]
                if re.search(r'[a-zA-Z]$', before):
                    continue  # looks like filename.ext
            
            result.add(LintIssue(
                file=filepath,
                line=line,
                severity=Severity.WARNING,
                rule="decimal-separator",
                message=_("Decimal point «{num}» should use comma in Swedish (e.g. {fix})").format(
                    num=num, fix=num.replace('.', ',')),
                context=source[:60],
            ))

    def _check_currency_localization(self, filepath: str, line: int, source: str, translation: str, result: LintResult):
        """Check currency format localization."""
        # Strip printf positional args (%1$s) before checking — $ there is not currency
        clean_source = self.PRINTF_POSITIONAL.sub('', source)
        clean_trans = self.PRINTF_POSITIONAL.sub('', translation)
        source_currencies = self.CURRENCY_PATTERN.findall(clean_source)
        if source_currencies:
            trans_currencies = self.CURRENCY_PATTERN.findall(clean_trans)
            # If source has currency symbols and translation has identical ones, might not be localized
            if source_currencies and source_currencies == trans_currencies:
                result.add(LintIssue(
                    file=filepath,
                    line=line,
                    severity=Severity.INFO,
                    rule="currency-localization",
                    message=_("Currency format may need localization"),
                    context=source[:50]
                ))

    def _check_date_format(self, filepath: str, line: int, source: str, translation: str, result: LintResult):
        """Check date format localization."""
        for pattern in self.DATE_PATTERNS[:2]:  # Skip ISO format
            source_dates = pattern.findall(source)
            if source_dates:
                trans_dates = pattern.findall(translation)
                if trans_dates:
                    result.add(LintIssue(
                        file=filepath,
                        line=line,
                        severity=Severity.WARNING,
                        rule="date-format",
                        message=_("Date format may not be localized"),
                        context=source[:50]
                    ))
                    break

    def _check_newline_mismatch(self, filepath: str, line: int, source: str, translation: str, result: LintResult):
        """Check meaningful newline parity, ignoring XLIFF flow-text wrapping."""
        # XLIFF normal-flow text collapses XML line wrapping to spaces. Explicit
        # ``xml:space=preserve`` and preformatted blocks retain significant newlines.
        if (getattr(self, '_is_xliff', False)
                and not getattr(self, '_preserve_space', False)
                and not re.search(r'<\s*(?:pre|textarea)\b', source, re.IGNORECASE)):
            return
        source_newlines = source.count('\n')
        trans_newlines = translation.count('\n')
        if source_newlines != trans_newlines:
            result.add(LintIssue(
                file=filepath,
                line=line,
                severity=Severity.WARNING,
                rule="newline-mismatch",
                message=_("Newline count mismatch: source has {src}, translation has {trans}").format(
                    src=source_newlines, trans=trans_newlines
                ),
                context=source[:50]
            ))

    def _detect_language_from_po(self, filepath: str, po_parser: 'POParser') -> str:
        """Detect target language from PO file header or filename."""
        # Check for Language header in PO file
        for entry in po_parser.entries[:5]:  # Check first few entries for header
            if 'msgid' in entry and entry['msgid'] == '':
                msgstr = entry.get('msgstr', '')
                # Look for Language: sv or similar
                if 'Language:' in msgstr:
                    lang_match = re.search(r'Language:\s*([a-z]{2,3})', msgstr)
                    if lang_match:
                        return lang_match.group(1)
        
        # Fall back to filename detection
        filename = Path(filepath).name.lower()
        if filename == 'sv.po' or '.sv.' in filename or filename.endswith('.sv.po'):
            return 'sv'
        # Add more languages as needed
        return ''

    def _detect_domain_from_content(self, source_text: str) -> str:
        """Detect domain from source text content."""
        # A long description can mention several fields incidentally. Applying
        # a domain-wide glossary to the entire paragraph then creates false
        # positives (for example, musical "movement" rules on astronomical
        # motion). Keep these lexical heuristics for short UI strings only.
        if len(source_text) > 500:
            return ''
        source_lower = source_text.lower()
        
        # Music domain keywords. “Staff” is commonly a personnel word, so
        # only treat it as music when the surrounding source makes that sense.
        # `key` and `scale` are common in font editors; they alone are not
        # sufficient evidence of musical notation.
        music_keywords = {'chord', 'tempo', 'clef', 'bar'}
        music_staff = re.search(r'\b(?:musical|music|notation|five-line) staff\b|\bstaff (?:notation|lines?)\b', source_lower)
        music_keyword = any(re.search(rf'\b{re.escape(keyword)}\b', source_lower) for keyword in music_keywords)
        # "Measure" is also a generic policy/action word in product and civic
        # text. Only use it as music evidence when another musical term is
        # present in the same source string.
        music_measure = bool(re.search(r'\bmeasures?\b', source_lower) and re.search(
            r'\b(?:music|musical|notation|score|melody|rhythm|chord|tempo|clef|bar|note)\b', source_lower))
        # A generic UI note is not a musical note. Require additional musical
        # context before classifying a string containing only “note” as music.
        music_note = bool(re.search(r'\bnote\b', source_lower) and re.search(
            r'\b(?:music|musical|notation|score|melody|rhythm|chord|tempo|clef|measure|bar)\b', source_lower))
        if music_staff or music_keyword or music_note or music_measure:
            return 'music'

        # A hardware tracker (for example PS Move Tracker) is not an issue tracker.
        # Treat tracker as web terminology only when it is explicitly issue-related.
        web_keywords = {'repository', 'commit', 'merge', 'branch', 'pull request', 'issue'}
        issue_tracker = re.search(r'\b(?:issue|bug) tracker\b|\btracker (?:issue|bug)\b', source_lower)
        if issue_tracker or any(keyword in source_lower for keyword in web_keywords):
            return 'web'
        
        # Mail domain keywords
        mail_keywords = {'envelope', 'relay', 'bounce', 'smtp', 'pop3', 'imap', 'mailbox'}
        if any(keyword in source_lower for keyword in mail_keywords):
            return 'mail'
        
        return ''

    def _check_terminology(self, filepath: str, line: int, source: str, translation: str, result: LintResult):
        """Check for common Swedish terminology mistakes."""
        lang = getattr(self, '_current_lang', '').split('_')[0].split('-')[0]
        if lang != 'sv':
            return
        
        # Swedish terminology rules
        terminology_rules = {
            'otydlig': ('luddig', 'fuzzy translation term'),
            'öppen källa': ('öppen källkod', 'open source'),
            'repostera': ('skicka om', 'repost is not a Swedish word'),
            'reposta': ('skicka om', 'repost is not a Swedish word'),
        }
        
        # Check mixed usage of omfång/omfattning for "range/scope"
        if 'omfång' in translation.lower() and 'omfattning' not in translation.lower():
            pass  # OK, using one consistently
        # Flag "repostera/reposta" variants
        for anglicism in ['forwarda', 'patcha', 'committa', 'pusha', 'mergea', 'fetcha', 'brancha', 'deploya']:
            if re.search(rf'\b{re.escape(anglicism)}\b', translation.lower()):
                result.add(LintIssue(
                    file=filepath,
                    line=line,
                    severity=Severity.WARNING,
                    rule="terminology",
                    message=_("Swedish: '{word}' is an anglicism, use Swedish equivalent").format(word=anglicism),
                    context=translation[:80]
                ))
        
        # Other menu term checks
        menu_terms = {
            'Edit': ('Redigera', 'Redigera'),
            'View': ('Visa', 'Visa'),
            'Tools': ('Verktyg', 'Verktyg'),
            'Help': ('Hjälp', 'Hjälp'),
            'Settings': ('Inställningar', 'Inställningar'),
            'Preferences': ('Inställningar', 'Inställningar'),
        }
        src_stripped = source.strip()
        tr_stripped = translation.strip()
        # "View" also names a viewport or color-management transform. Only
        # enforce the menu verb when the catalog explicitly identifies a menu.
        message_context = getattr(self, '_message_context', '').replace('_', ' ')
        menu_context = re.search(r'\b(?:menu|menubar)\b', message_context, re.IGNORECASE)
        # "File" is also a label and a command category. Require the same
        # explicit menu evidence as View before enforcing Arkiv.
        if source.strip() == 'File' and translation.strip() == 'Fil' and menu_context:
            result.add(LintIssue(
                file=filepath,
                line=line,
                severity=Severity.ERROR,
                rule="terminology",
                message=_("Swedish menu: 'File' menu must be 'Arkiv', not 'Fil'"),
                context=translation[:80]
            ))
        if src_stripped in menu_terms and (src_stripped != 'View' or menu_context):
            expected, _desc = menu_terms[src_stripped]
            if tr_stripped and tr_stripped != expected and len(tr_stripped) < 30:
                result.add(LintIssue(
                    file=filepath,
                    line=line,
                    severity=Severity.WARNING,
                    rule="terminology",
                    message=_("Swedish menu: '{src}' should be '{expected}', got '{got}'").format(
                        src=src_stripped, expected=expected, got=tr_stripped),
                    context=translation[:80]
                ))

        # A geometric line is a "linje". Require evidence of a text/code line,
        # and do not mistake compounds such as "riktlinjer" for that term.
        code_line = re.search(
            r'\b(?:command[- ]lines?|lines? of (?:source )?code|(?:source|code)[- ]lines?)\b',
            source, re.IGNORECASE)
        code_context = re.search(
            r'\b(?:cli|terminal|console|shell|source[- ]code|'
            r'(?:code|text|script)[- ]editor|compiler|syntax error)\b',
            source + ' ' + message_context, re.IGNORECASE)
        plain_line = re.search(r'(?<![\w-])lines?(?![\w-])', source, re.IGNORECASE)
        translated_line = re.search(
            r'\b(?:kommando|kod|källkods)?linje(?:n|ns|r|rs|rna|rnas)?\b',
            translation, re.IGNORECASE)
        # A sentence can mention both a source-code row and a visible guide
        # line. Do not treat the correctly translated graphical line ("lodrät
        # linje") as a translation of the code row when that row is already
        # rendered as "kodrad"/"källkodsrad".
        translated_graphical_line = re.search(
            r'\b(?:lodrät|vågrät|vertikal|horisontell)\s+linje\b', translation, re.IGNORECASE)
        translated_code_row = re.search(
            r'\b(?:kod|källkod|text|skript)rad(?:en|ens|er|erna)?\b', translation, re.IGNORECASE)
        geometry_context = re.search(
            r'\b(?:geometry|geometries|polygon|linestring|spatial|buffer(?:ing)?)\b',
            source + ' ' + message_context, re.IGNORECASE)
        if (translated_line and not geometry_context
                and not (translated_graphical_line and translated_code_row)
                and (code_line or (plain_line and code_context))):
            result.add(LintIssue(
                file=filepath,
                line=line,
                severity=Severity.WARNING,
                rule="terminology",
                message=_("Swedish terminology: prefer 'rad' over 'linje' in CLI/programming context"),
                context=translation[:80]
            ))
        
        # Check y/n → j/n
        
        if re.search(r'\by/n\b|\by/N\b|\bY/n\b|\bY/N\b', translation):
            result.add(LintIssue(
                file=filepath,
                line=line,
                severity=Severity.WARNING,
                rule="terminology",
                message=_("Swedish: 'y/n' should be 'j/n' (ja/nej)"),
                context=translation[:80]
            ))
        
        translation_lower = translation.lower()
        # "Editor" can describe a person's profession (for example, a poet
        # and magazine editor) as well as a software tool. Only flag
        # "redaktör" when the source explicitly points to an editing tool.
        editor_context = source + ' ' + getattr(self, '_message_context', '')
        software_editor = re.search(
            r'\b(?:text|image|code|file|document|configuration|translation|html|xml|video|audio|map|graphic)\s+(?:file\s+)?editor\b'
            r'|\beditor\s+(?:window|panel|dialog|toolbar|field|for)\b',
            editor_context, re.IGNORECASE)
        if software_editor and 'redaktör' in translation_lower:
            result.add(LintIssue(
                file=filepath,
                line=line,
                severity=Severity.WARNING,
                rule="terminology",
                message=_("Swedish terminology: prefer 'redigerare' over 'redaktör' (editor in software context)"),
                context=translation[:80]
            ))
        for wrong_term, (correct_term, context_note) in terminology_rules.items():
            if wrong_term in translation_lower:
                result.add(LintIssue(
                    file=filepath,
                    line=line,
                    severity=Severity.WARNING,
                    rule="terminology",
                    message=_("Swedish terminology: prefer '{correct}' over '{wrong}' ({context})").format(
                        correct=correct_term, wrong=wrong_term, context=context_note
                    ),
                    context=translation[:80]
                ))

    def _check_domain_terminology(self, filepath: str, line: int, source: str, translation: str, result: LintResult):
        """Check for domain-specific terminology mistakes."""
        lang = getattr(self, '_current_lang', '').split('_')[0].split('-')[0]
        if lang != 'sv':
            return
        
        domain = self._detect_domain_from_content(source)
        if not domain:
            return
        
        translation_lower = translation.lower()
        
        if domain == 'music':
            music_rules = {
                'personal': ('notsystem/notrad', 'staff (music)'),
                'belopp': ('värde', 'amount (music)'),
                'stoppning': ('utfyllnad', 'padding'),
                'rörelse': ('sats', 'movement (music)'),
                'röst': ('stämma', 'voice (music part)'),
                'slips': ('bindebåge', 'tie (music)'),
            }
            
            for wrong_term, (correct_term, context_note) in music_rules.items():
                if wrong_term in translation_lower:
                    result.add(LintIssue(
                        file=filepath,
                        line=line,
                        severity=Severity.WARNING,
                        rule="domain-terminology",
                        message=_("Music domain terminology: prefer '{correct}' over '{wrong}' ({context})").format(
                            correct=correct_term, wrong=wrong_term, context=context_note
                        ),
                        context=translation[:80]
                    ))
        
        elif domain == 'web':
            web_rules = {
                'spårare': ('ärendehanterare', 'tracker (issue)'),
            }
            
            for wrong_term, (correct_term, context_note) in web_rules.items():
                if wrong_term in translation_lower:
                    result.add(LintIssue(
                        file=filepath,
                        line=line,
                        severity=Severity.WARNING,
                        rule="domain-terminology",
                        message=_("Web platform terminology: prefer '{correct}' over '{wrong}' ({context})").format(
                            correct=correct_term, wrong=wrong_term, context=context_note
                        ),
                        context=translation[:80]
                    ))

    def _check_false_friends(self, filepath: str, line: int, source: str, translation: str, result: LintResult):
        """Check for Swedish-English false friends."""
        lang = getattr(self, '_current_lang', '').split('_')[0].split('-')[0]
        if lang != 'sv':
            return
        
        false_friends = {
            'actual': (('aktuell', 'aktuellt', 'aktuella', 'aktuellare', 'aktuellast'), 'faktisk/verklig'),
            'eventually': ('eventuellt', 'slutligen/till slut'),
            'patron': ('patron', 'kund/beskyddare'),
            'billion': ('biljon', 'miljard'),
            'chef': ('chef', 'kock'),  # Only in cooking context
        }
        
        # Match complete words. Substring matching creates false positives for
        # inflections and for unrelated words (for example "aktualisering").
        source_words = re.findall(r"\b\w+\b", source.casefold(), flags=re.UNICODE)
        translation_words = re.findall(r"\b\w+\b", translation.casefold(), flags=re.UNICODE)
        source_lower = source.casefold()
        translation_lower = translation.casefold()
        
        for english_word, (wrong_swedish_forms, correct_swedish) in false_friends.items():
            if isinstance(wrong_swedish_forms, str):
                wrong_swedish_forms = (wrong_swedish_forms,)
            wrong_form = next((form for form in wrong_swedish_forms
                               if form.casefold() in translation_words), None)
            # "actual" may occur alongside "current" in the same source.
            # In that case "aktuell" can correctly translate "current" while
            # "faktisk" correctly translates "actual".
            if (english_word == 'actual' and wrong_form
                    and re.search(r"\bcurrent\w*\b", source_lower)
                    and re.search(r"\bfaktisk\w*\b|\bverklig\w*\b|\bsjälv\w*\b", translation_lower)):
                wrong_form = None
            if english_word.casefold() in source_words and wrong_form:
                # Special handling for chef - only flag in cooking context.
                if english_word == 'chef' and not any(cook_word in source_lower for cook_word in ['cook', 'kitchen', 'recipe', 'food']):
                    continue
                # Capitalized subscription tiers and other product labels can be
                # intentionally preserved verbatim, e.g. "Patron".
                if english_word == 'patron' and re.search(r'\bPatron\b', source) and re.search(r'\bPatron\b', translation):
                    continue

                result.add(LintIssue(
                    file=filepath,
                    line=line,
                    severity=Severity.WARNING,
                    rule="false-friends",
                    message=_("False friend: '{english}' should be '{correct}', not '{wrong}'").format(
                        english=english_word, correct=correct_swedish, wrong=wrong_form
                    ),
                    context=f"{source[:40]} → {translation[:40]}"
                ))

    def _check_consistency(self, filepath: str, line: int, source: str, translation: str, result: LintResult):
        """Check consistency within a file and against optional project memory."""
        if getattr(self, '_skip_consistency', False):
            return
        if not hasattr(self, 'consistency_map'):
            self.consistency_map = {}
        
        # Skip very short or technical strings
        if len(source) < 10 or not any(c.isalpha() for c in source):
            return
        
        # Use source as key, excluding msgctxt for now (could be enhanced)
        source_key = (getattr(self, '_message_context', ''), source.strip())
        
        if source_key in self.consistency_map:
            existing_translation = self.consistency_map[source_key]
            if existing_translation != translation and translation:
                result.add(LintIssue(
                    file=filepath,
                    line=line,
                    severity=Severity.INFO,
                    rule="consistency",
                    message=_("Inconsistent translation: same source has different translations"),
                    context=f"'{source[:40]}' → '{existing_translation[:30]}' vs '{translation[:30]}'"
                ))
        else:
            if translation:  # Only store non-empty translations
                self.consistency_map[source_key] = translation
        if self._use_translation_memory:
            memory_key = source.strip()
            remembered = self.translation_memory.get(memory_key)
            if remembered and remembered != translation:
                result.add(LintIssue(
                    file=filepath, line=line, severity=Severity.INFO, rule="consistency",
                    message=_('Translation differs from project translation memory'),
                    context=f"'{source[:40]}' → '{remembered[:30]}' vs '{translation[:30]}'"))
            elif translation:
                self.translation_memory[memory_key] = translation


    # Pattern-based typo detection (no external dictionary needed)
    # Swedish spelling reduces three identical consecutive consonants at a
    # compound boundary to two (Språkrådets frågelåda).
    _TYPO_DOUBLED_RE = re.compile(
        r'([a-zåäö])\1{2,}'
        r'|([^lnrstdgk])(\2)'  # Doubled consonants that are rare in Swedish (except l,n,r,s,t,d,g,k)
        , re.IGNORECASE
    )
    # Common Swedish misspelling patterns (curated, low false positive)

    _COMMON_TYPOS = {
        # Doubled characters
        'ogiltligt': 'ogiltigt', 'borttagninngsnivå': 'borttagningsnivå',
        'innget': 'inget', 'inngen': 'ingen', 'meedd': 'med',
        'fölljande': 'följande', 'tilllåta': 'tillåta', 'tilllåt': 'tillåt',
        'annvändare': 'användare', 'annvänds': 'används', 'annvända': 'använda',
        'innstallera': 'installera', 'elller': 'eller',
        # Transpositions / missing chars
        'defintions': 'definitions', 'definiton': 'definition',
        'destintation': 'destination', 'altenativ': 'alternativ',
        'kataolg': 'katalog', 'felakitg': 'felaktig', 'felaktgt': 'felaktigt',
        'tillåttet': 'tillåtet', 'filnamm': 'filnamn',
        'varabel': 'variabel', 'specifercera': 'specificera',
        'konfiguartion': 'konfiguration', 'proccess': 'process',
        'argumnet': 'argument', 'arguement': 'argument',
        'övversätt': 'översätt', 'reedan': 'redan',
        'inställnig': 'inställning', 'inställnignar': 'inställningar',
        'standdard': 'standard', 'verision': 'version',
        'kommmando': 'kommando', 'katalogg': 'katalog',
        'aktvieras': 'aktiveras', 'aktvierad': 'aktiverad',
        'uppkoplling': 'uppkoppling',
        'rättighetter': 'rättigheter', 'utskift': 'utskrift',
    }

    def _check_typos(self, filepath: str, line: int, source: str, translation: str, result: LintResult):
        """Check for typos in translation using pattern-based detection."""
        # Very short labels are normally not useful for typo heuristics, but a
        # three-letter consonant run is significant even in a short compound
        # such as 'upppil' or 'ägggula'.
        if not any(c.isalpha() for c in translation):
            return
        if len(translation) < 8 and not re.search(r'([bcdfghjklmnpqrstvwxz])\1{2,}', translation, re.IGNORECASE):
            return
        
        # Clean the translation
        clean = re.sub(r'%[sd\d$.#+ -]*[sdifcpxXeEgGulLhqn]', ' ', translation)
        clean = re.sub(r'<[^>]+>', ' ', clean)
        clean = re.sub(r'(?:https?://|www\.)\S+', ' ', clean)
        clean = re.sub(r'\\[nt"\\]', ' ', clean)
        clean = re.sub(r'\{[^}]+\}', ' ', clean)
        clean = re.sub(r'&\w+;', ' ', clean)
        
        typos_found = []
        
        # Check for known common typos
        words = re.findall(r'\b(\w+)\b', clean)
        for w in words:
            wl = w.lower()
            if wl in self._COMMON_TYPOS:
                typos_found.append(f"{w} → {self._COMMON_TYPOS[wl]}")
        
        # ISOF FAQ 31080: when three identical consonants meet at a Swedish
        # compound boundary, one is omitted. Flag candidates for review rather
        # than rewriting unknown words; retain scoped exemptions for dialogue
        # and format tokens.
        source_words = {source_word.lower() for source_word in re.findall(r'\b\w+\b', source)}
        triple_consonant_exceptions = {
            # Verified compounds from the hardware and building-services
            # terminology used in Stellarium's planetary-feature descriptions.
            'dörrregel', 'dörrregeln', 'dörrregelns', 'dörrreglar',
            'dörrreglarna', 'dörrreglars',
        }
        for word in re.findall(r'\b[a-zåäö]+\b', clean, re.IGNORECASE):
            if not re.search(r'([bcdfghjklmnpqrstvwxz])\1{2,}', word, re.IGNORECASE):
                continue
            # Retain compounds where simplifying would obscure the intended
            # reading, such as a door bolt versus a door frame.
            if word.lower() in triple_consonant_exceptions:
                continue
            # Unchanged source tokens (IEEE, PPP, pppd, III, www) are
            # technical names, not Swedish compounds. Curated typo checks
            # above still apply, including when the source repeats a typo.
            if word.lower() in source_words:
                continue
            # yyyy is a year token too; keep the exemption at word boundaries
            # so repeated letters inside actual words still receive diagnostics.
            if (word.lower() == 'yyyy'
                    or re.fullmatch(r'[åmdhs]+', word, re.IGNORECASE)):
                continue
            # Skip intentional exclamations in game/dialog text (neeeej, jooooo)
            if re.match(r'^[a-zåäö]{1,3}([a-zåäö])\1{3,}[a-zåäö]?$', word, re.IGNORECASE):
                continue
            # Skip format placeholders (uxxxx, etc.)
            if re.match(r'^[ux]+$', word, re.IGNORECASE):
                continue
            typos_found.append(word)
        
        # Specific doubled-error patterns (NOT valid compound boundaries)
        # "nng" at non-boundary (e.g., "borttagninngsnivå" but NOT "inngång")
        for m in re.finditer(r'\b([a-zåäö]*nng[a-zåäö]*)\b', clean):
            word = m.group(1)
            # Skip known valid: inngång → no, that's also wrong. "nng" is almost always a typo in Swedish
            if len(word) > 5:
                typos_found.append(word)
        
        if typos_found:
            # Deduplicate and report first 3
            unique = list(dict.fromkeys(typos_found))[:3]
            result.add(LintIssue(
                file=filepath,
                line=line,
                severity=Severity.WARNING,
                rule="typo",
                message=_("Possible typo(s): {words}").format(words=', '.join(unique)),
                context=source[:50]
            ))

    def _check_plural_forms(self, filepath: str, parser: 'POParser', result: LintResult):
        """Check plural forms in header and entries."""
        # Known correct plural forms per language
        KNOWN_PLURALS = {
            'sv': {'nplurals': 2, 'formula': '(n != 1)', 'desc': 'Swedish'},
            'da': {'nplurals': 2, 'formula': '(n != 1)', 'desc': 'Danish'},
            'de': {'nplurals': 2, 'formula': '(n != 1)', 'desc': 'German'},
            'en': {'nplurals': 2, 'formula': '(n != 1)', 'desc': 'English'},
            'es': {'nplurals': 2, 'formula': '(n != 1)', 'desc': 'Spanish'},
            'fi': {'nplurals': 2, 'formula': '(n != 1)', 'desc': 'Finnish'},
            'fr': {'nplurals': 2, 'formula': '(n > 1)', 'desc': 'French'},
            'it': {'nplurals': 2, 'formula': '(n != 1)', 'desc': 'Italian'},
            'nb': {'nplurals': 2, 'formula': '(n != 1)', 'desc': 'Norwegian Bokmål'},
            'nb_NO': {'nplurals': 2, 'formula': '(n != 1)', 'desc': 'Norwegian Bokmål'},
            'nl': {'nplurals': 2, 'formula': '(n != 1)', 'desc': 'Dutch'},
            'pt_BR': {'nplurals': 2, 'formula': '(n > 1)', 'desc': 'Brazilian Portuguese'},
            'pt': {'nplurals': 2, 'formula': '(n != 1)', 'desc': 'Portuguese'},
            'pl': {'nplurals': 3, 'formula': '(n==1 ? 0 : n%10>=2 && n%10<=4 && (n%100<10 || n%100>=20) ? 1 : 2)', 'desc': 'Polish'},
            'ru': {'nplurals': 3, 'formula': '(n%10==1 && n%100!=11 ? 0 : n%10>=2 && n%10<=4 && (n%100<10 || n%100>=20) ? 1 : 2)', 'desc': 'Russian'},
            'ja': {'nplurals': 1, 'formula': '0', 'desc': 'Japanese'},
            'ko': {'nplurals': 1, 'formula': '0', 'desc': 'Korean'},
            'zh_CN': {'nplurals': 1, 'formula': '0', 'desc': 'Chinese Simplified'},
            'zh_TW': {'nplurals': 1, 'formula': '0', 'desc': 'Chinese Traditional'},
            'ar': {'nplurals': 6, 'formula': '(n==0 ? 0 : n==1 ? 1 : n==2 ? 2 : n%100>=3 && n%100<=10 ? 3 : n%100>=11 ? 4 : 5)', 'desc': 'Arabic'},
            'cs': {'nplurals': 3, 'formula': '(n==1) ? 0 : (n>=2 && n<=4) ? 1 : 2', 'desc': 'Czech'},
            'hu': {'nplurals': 2, 'formula': '(n != 1)', 'desc': 'Hungarian'},
            'ro': {'nplurals': 3, 'formula': '(n==1 ? 0 : (n==0 || (n%100>0 && n%100<20)) ? 1 : 2)', 'desc': 'Romanian'},
            'tr': {'nplurals': 2, 'formula': '(n > 1)', 'desc': 'Turkish'},
        }

        # Step 1: Parse header for Plural-Forms
        header_nplurals = None
        header_plural_formula = None
        header_lang = None
        has_plural_header = False
        
        for entry in parser.entries[:5]:
            if 'msgid' in entry and entry['msgid'] == '':
                msgstr = entry.get('msgstr', '')
                has_plural_header = bool(re.search(r'^Plural-Forms:', msgstr, re.MULTILINE))
                # Extract Plural-Forms header
                plural_match = re.search(
                    r'Plural-Forms:\s*nplurals\s*=\s*(\d+)\s*;\s*plural\s*=\s*([^;\\]+)',
                    msgstr
                )
                if plural_match:
                    header_nplurals = int(plural_match.group(1))
                    header_plural_formula = plural_match.group(2).strip().rstrip(';').strip()
                
                # Extract Language header
                lang_match = re.search(r'Language:\s*([a-zA-Z_]+)', msgstr)
                if lang_match:
                    header_lang = lang_match.group(1)
                break
        
        # Detect language from filename if not in header
        if not header_lang:
            filename = Path(filepath).name.lower()
            lang_match = re.search(r'\.([a-z]{2}(?:_[A-Z]{2})?)\.po$', filepath)
            if lang_match:
                header_lang = lang_match.group(1)
        
        # Step 2: Validate header Plural-Forms
        if header_lang and header_lang in KNOWN_PLURALS:
            expected = KNOWN_PLURALS[header_lang]
            
            if header_nplurals is None and (has_plural_header or any('msgid_plural' in e for e in parser.entries)):
                result.add(LintIssue(
                    file=filepath,
                    line=1,
                    severity=Severity.ERROR,
                    rule="plural-header-missing",
                    message=_("Missing Plural-Forms header for {lang} (expected nplurals={n})").format(
                        lang=expected['desc'], n=expected['nplurals']
                    ),
                    context="Plural-Forms header"
                ))
            elif header_nplurals is not None and header_nplurals != expected['nplurals']:
                result.add(LintIssue(
                    file=filepath,
                    line=1,
                    severity=Severity.ERROR,
                    rule="plural-header-wrong",
                    message=_("Wrong nplurals={got} for {lang} (expected nplurals={expected})").format(
                        got=header_nplurals, lang=expected['desc'],
                        expected=expected['nplurals']
                    ),
                    context=f"Plural-Forms: nplurals={header_nplurals}"
                ))
            
            # Check formula for common languages
            if header_plural_formula and header_nplurals == expected['nplurals']:
                # Normalize whitespace for comparison
                norm_got = re.sub(r'\s+', '', header_plural_formula)
                norm_exp = re.sub(r'\s+', '', expected['formula'])
                # For simple 2-form languages, check the common patterns
                if expected['nplurals'] == 2:
                    valid_formulas = {
                        '(n!=1)', 'n!=1', '(n>1)', 'n>1',
                        '(n!=1);', 'n!=1;', '(n>1);', 'n>1;'
                    }
                    if header_lang in ('fr', 'pt_BR', 'tr'):
                        valid_formulas = {'(n>1)', 'n>1', '(n>1);', 'n>1;'}
                    else:
                        valid_formulas = {'(n!=1)', 'n!=1', '(n!=1);', 'n!=1;'}
                    
                    if norm_got.rstrip(';') not in {f.rstrip(';') for f in valid_formulas}:
                        result.add(LintIssue(
                            file=filepath,
                            line=1,
                            severity=Severity.WARNING,
                            rule="plural-formula-suspicious",
                            message=_("Suspicious plural formula for {lang}: got '{got}', expected '{exp}'").format(
                                lang=expected['desc'],
                                got=header_plural_formula,
                                exp=expected['formula']
                            ),
                            context="Plural-Forms"
                        ))
        
        # Step 3: Check individual plural entries
        expected_nplurals = header_nplurals or (
            KNOWN_PLURALS.get(header_lang, {}).get('nplurals') if header_lang else None
        )
        
        for entry in parser.entries:
            msgid = entry.get('msgid', '')
            msgid_plural = entry.get('msgid_plural', '')
            line = entry.get('_line', 0)
            flags = entry.get('_flags', [])
            
            if not msgid or not msgid_plural:
                continue
            
            if 'fuzzy' in flags:
                continue
            
            # Count msgstr[N] entries
            plural_forms = {}
            for key in entry:
                m = re.match(r'msgstr\[(\d+)\]', key)
                if m:
                    idx = int(m.group(1))
                    plural_forms[idx] = entry[key]
            
            if not plural_forms:
                continue
            
            # Check: correct number of plural forms
            if expected_nplurals:
                max_idx = max(plural_forms.keys()) + 1
                
                if set(range(expected_nplurals)) - plural_forms.keys():
                    result.add(LintIssue(
                        file=filepath,
                        line=line,
                        severity=Severity.ERROR,
                        rule="plural-forms-missing",
                        message=_("Missing plural forms: got {got}, expected {exp} (nplurals={n})").format(
                            got=len(plural_forms), exp=expected_nplurals, n=expected_nplurals
                        ),
                        context=msgid[:50]
                    ))
                elif max_idx > expected_nplurals:
                    result.add(LintIssue(
                        file=filepath,
                        line=line,
                        severity=Severity.WARNING,
                        rule="plural-forms-extra",
                        message=_("Extra plural forms: got {got}, expected {exp} (nplurals={n})").format(
                            got=len(plural_forms), exp=expected_nplurals, n=expected_nplurals
                        ),
                        context=msgid[:50]
                    ))
            
            # Check: empty plural forms (all should be filled)
            for idx in range(expected_nplurals or max(plural_forms.keys()) + 1):
                if idx in plural_forms and not plural_forms[idx]:
                    result.add(LintIssue(
                        file=filepath,
                        line=line,
                        severity=Severity.ERROR,
                        rule="plural-form-empty",
                        message=_("Empty msgstr[{idx}] in plural entry").format(idx=idx),
                        context=msgid[:50]
                    ))
            
    def _check_zero_width_space(self, filepath: str, line: int, source: str, translation: str, result: LintResult):
        """Check for zero-width Unicode characters in translations."""
        zero_width_chars = {
            '\u200B': 'Zero-width space',
            '\u200C': 'Zero-width non-joiner',
            '\u200D': 'Zero-width joiner',
            '\u200E': 'Left-to-right mark',
            '\u200F': 'Right-to-left mark',
            '\uFEFF': 'Byte order mark',
        }
        
        # Find zero-width characters in source and translation
        source_chars = {char: name for char, name in zero_width_chars.items() if char in source}
        trans_chars = {char: name for char, name in zero_width_chars.items() if char in translation}
        
        # If source doesn't have them but translation does -> warning
        extra_chars = {char: name for char, name in trans_chars.items() if char not in source_chars}
        if extra_chars:
            char_names = ', '.join(extra_chars.values())
            result.add(LintIssue(
                file=filepath,
                line=line,
                severity=Severity.WARNING,
                rule="zero-width-space",
                message=_("Translation contains zero-width characters not in source: {chars}").format(chars=char_names),
                context=translation[:50]
            ))

    def _check_end_stop_mismatch(self, filepath: str, line: int, source: str, translation: str, result: LintResult):
        """Check that source and translation match terminal punctuation."""
        if not source or not translation:
            return

        # Decode entities so the semicolon in a final ``&apos;`` or ``&#39;``
        # is not mistaken for sentence punctuation.
        # Fullwidth punctuation in some catalogs is equivalent to the ASCII
        # punctuation convention used in Swedish. Normalize only for comparison.
        punctuation_map = str.maketrans({'。': '.', '！': '!', '？': '?', '：': ':', '；': ';'})
        source_clean = unescape(source.translate(punctuation_map).strip())
        trans_clean = unescape(translation.translate(punctuation_map).strip())
        # A few conventional short confirmations are labels rather than
        # sentences; retain the historical exemption for ``OK.``.
        if source_clean.casefold() == 'ok.':
            return

        # A terminal full stop inside matching markup is still terminal
        # punctuation, e.g. <em>Sentence.</em>.
        trailing_tags = re.compile(r'(?:</[A-Za-z][A-Za-z0-9:_-]*>\s*)+$')
        closing_quotes = '"\'”’»›'
        source_punctuation = trailing_tags.sub('', source_clean).rstrip().rstrip(closing_quotes).rstrip()
        trans_punctuation = trailing_tags.sub('', trans_clean).rstrip().rstrip(closing_quotes).rstrip()

        # A terminal single-letter abbreviation in an all-caps UI label (e.g.
        # “BASE N.”) is not sentence punctuation. A full Swedish expansion can
        # correctly omit that period.
        if source_clean.isupper() and re.search(r'\s[A-Z]\.$', source_clean):
            return

        # Ignore a final period that belongs to a common abbreviation. An
        # abbreviation earlier in the sentence must not hide a mismatch at
        # the actual end of the string.
        abbrev_patterns = [r'\b(?:Mr|Mrs|Ms|Dr|Prof|etc|vs|e\.g|i\.e)\.$']
        for pattern in abbrev_patterns:
            if re.search(pattern, source_punctuation, re.IGNORECASE):
                return

        # Narrow headings sometimes need a standard Swedish abbreviation to
        # fit a fixed-width terminal column.  The final period belongs to the
        # abbreviation, not to sentence punctuation.
        swedish_column_abbreviations = frozenset({'Inloggn.'})
        if trans_punctuation in swedish_column_abbreviations or re.search(r'\b\d+\s+[A-Z]\.[A-Z]\.$', trans_punctuation):
            return

        def terminal_mark(value: str) -> str:
            match = re.search(r'(\.\.\.|[.!?:;,…])$', value)
            if not match:
                return ''
            mark = match.group(1)
            return '…' if mark == '...' else mark

        source_mark = terminal_mark(source_punctuation)
        trans_mark = terminal_mark(trans_punctuation)
        if not source_mark and trans_mark in {'?', '!', '…'} and self._quoted_terminal_question_is_title(source, translation):
            trans_mark = ''
        if source_mark == trans_mark:
            return
        # Three ASCII dots and the typographic ellipsis are interchangeable.
        # (Both are normalized above.)
        if source_mark == '…' and trans_mark == '…':
            return

        if source_mark or trans_mark:
            result.add(LintIssue(
                file=filepath,
                line=line,
                severity=Severity.WARNING,
                rule="end-stop-mismatch",
                message=_("Terminal punctuation differs (source '{source}', translation '{translation}')").format(
                    source=source_mark or _("none"),
                    translation=trans_mark or _("none"),
                ),
                context=source[:50]
            ))

    def _check_ellipsis(self, filepath: str, line: int, source: str, translation: str, result: LintResult):
        """Offer a typographic ellipsis as an optional style suggestion."""
        # Preserve an ASCII ellipsis when the source uses one.  This is common
        # in fixed UI labels and command output, and agrees with the fixer
        # contract documented in README.md.
        if '...' in translation and '...' not in source:
            result.add(LintIssue(
                file=filepath,
                line=line,
                severity=Severity.INFO,
                rule="ellipsis",
                message=_("A single ellipsis character (…) is an optional typographic alternative to three dots (...)"),
                context=translation[:50]
            ))

    def _check_xml_tags_mismatch(self, filepath: str, line: int, source: str, translation: str, result: LintResult):
        """Check that XML/HTML tags match between source and translation."""
        # Combo-box sentinel values like <None> are visible text, not markup.
        sentinel = r'\s*\(?<[^<>]+>\)?\s*'
        if re.fullmatch(sentinel, source) and re.fullmatch(sentinel, translation):
            return
        # Extract all tags from both strings
        # Require a real tag delimiter after the tag name.  Without this,
        # placeholders such as <your-organization> are incorrectly parsed as
        # an HTML <your> tag.
        tag_pattern = r'<(/?)([a-zA-Z][a-zA-Z0-9]*)(?=[\s/>])[^>]*>'
        source_tags = re.findall(tag_pattern, source)
        trans_tags = re.findall(tag_pattern, translation)

        # Command synopses and visible sentinel values commonly use angle
        # brackets for metavariables (``<file>``, ``<subject>``) rather than
        # markup. Such tokens have no closing tag on either side, so their
        # contents may be translated without changing program syntax.
        # A tag-like token with no closing companion is normally a visible
        # terminal label or a command metavariable, not markup. Keep genuine
        # HTML void elements checkable because they are structural markup.
        html_void_tags = frozenset({'area', 'base', 'br', 'col', 'embed', 'hr', 'img', 'input', 'link', 'meta', 'param', 'source', 'track', 'wbr'})
        if source_tags and not any(slash for slash, _ in source_tags + trans_tags) and not any(tag.lower() in html_void_tags for _, tag in source_tags + trans_tags):
            return
        
        # Convert to sorted lists of (closing_slash, tag_name) pairs - keep case for comparison
        source_tag_list = sorted([(slash, tag) for slash, tag in source_tags])
        trans_tag_list = sorted([(slash, tag) for slash, tag in trans_tags])
        
        if source_tag_list != trans_tag_list:
            source_tag_names = [f"<{slash}{tag}>" for slash, tag in source_tag_list]
            trans_tag_names = [f"<{slash}{tag}>" for slash, tag in trans_tag_list]
            result.add(LintIssue(
                file=filepath,
                line=line,
                severity=Severity.WARNING,
                rule="xml-tags-mismatch",
                message=_("XML/HTML tags mismatch: source has {src}, translation has {trans}").format(
                    src=source_tag_names, trans=trans_tag_names
                ),
                context=source[:50]
            ))

    _PROTECTED_MARKUP_TAGS = ("code", "command", "filename", "programlisting", "function")

    def _check_protected_markup_content(self, filepath: str, line: int, source: str, translation: str, result: LintResult):
        """Warn when executable/document-reference content inside markup changes.

        DocBook catalogs mark command names, function identifiers, file names and runnable
        examples with these tags. Identifier-like <varname> values are checked too;
        localized UI paths in <varname> markup are intentionally excluded. A reviewer
        may opt in to translated <varname> values after confirming they are metavariables;
        this does not relax checks on executable markup such as commands or examples.
        """
        tag_names = "|".join(self._PROTECTED_MARKUP_TAGS)
        pattern = re.compile(r"<(" + tag_names + r")(?:\s[^>]*)?>(.*?)</\1>", re.DOTALL)
        source_content = [(tag, value) for tag, value in pattern.findall(source)]
        translation_content = [(tag, value) for tag, value in pattern.findall(translation)]

        # DocBook also uses <varname> for environment variables, SQL identifiers
        # and placeholders. It is occasionally used for localized UI paths, so only
        # protect identifier-shaped values. Compare corresponding values to retain
        # their order without treating a localized path such as “Control Panel” as
        # executable syntax.
        varname_pattern = re.compile(r"<varname(?:\s[^>]*)?>(.*?)</varname>", re.DOTALL)
        source_varnames = varname_pattern.findall(source)
        translation_varnames = varname_pattern.findall(translation)
        identifier = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*(?:\(\))?$")
        allow_translated_varnames = self.config.get('allow_translated_varnames', False)
        protected_varnames = [] if allow_translated_varnames else [
            value for value in source_varnames if identifier.fullmatch(value)
        ]
        translated_varnames = [] if allow_translated_varnames else [
            target for source_value, target in zip(source_varnames, translation_varnames)
            if identifier.fullmatch(source_value)
        ]

        # Swedish grammar can move a condition earlier in the sentence, so
        # compare markup contents as multisets. This still detects edits,
        # omissions and duplicates without treating a legitimate reordering as
        # a technical change.
        if (Counter(source_content) != Counter(translation_content)
                or Counter(protected_varnames) != Counter(translated_varnames)):
            result.add(LintIssue(
                file=filepath,
                line=line,
                severity=Severity.WARNING,
                rule="protected-markup-content",
                message=_("Content in protected DocBook markup differs from source"),
                context=source[:80],
            ))

    def _check_duplicate_words(self, filepath: str, line: int, source: str, translation: str, result: LintResult):
        """Enhanced check for duplicate words, with Swedish exceptions."""
        # Do not treat DocBook/XML element names as prose tokens.
        markup_pattern = r'</?[A-Za-z][\w:.-]*(?:\s[^>]*)?>'
        translation_for_tokens = re.sub(markup_pattern, ' ', translation)
        source_for_tokens = re.sub(markup_pattern, ' ', source)
        # Skip structural headings and table rows; a section title followed by
        # prose often repeats its first word, while table cells are not a
        # continuous sentence.
        def prose_lines(text):
            return '\n'.join(
                ' ' if re.match(r'\s*#{1,6}\s', line)
                or re.search(r'<\s*/?\s*(?:table|tr|td|th)\b', line, re.IGNORECASE)
                or line.lstrip().startswith('|')
                else line
                for line in text.split('\n')
            )
        translation_for_tokens = prose_lines(translation_for_tokens)
        source_for_tokens = prose_lines(source_for_tokens)
        # HTML entities are punctuation/markup, not prose tokens.  In
        # particular, opening and closing &quot; must not look like a repeated
        # Swedish word.
        entity_pattern = r'&(?:#\d+|#x[0-9A-Fa-f]+|[A-Za-z][A-Za-z0-9]+);'
        translation_for_tokens = re.sub(entity_pattern, ' ', translation_for_tokens)
        source_for_tokens = re.sub(entity_pattern, ' ', source_for_tokens)
        # C/Python printf placeholders such as %d and %1$s are technical
        # tokens, not prose words.  Remove them before detecting accidental
        # repetitions like "ord ord".
        printf_pattern = r'(?<!%)%(?:\d+\$)?[-+ #0]*\d*(?:\.\d+)?[a-zA-Z]'
        translation_for_tokens = re.sub(printf_pattern, ' ', translation_for_tokens)
        source_for_tokens = re.sub(printf_pattern, ' ', source_for_tokens)
        # Slash-separated UI alternatives such as "Lås/lås upp" are two
        # commands, not an accidental doubled word.
        translation_for_tokens = re.sub(r'(?<=\w)/(?=\w)', '.', translation_for_tokens)
        source_for_tokens = re.sub(r'(?<=\w)/(?=\w)', '.', source_for_tokens)
        translation_tokens = list(re.finditer(r'\b\w+\b', translation_for_tokens.lower()))
        words = [token.group() for token in translation_tokens]
        source_words = re.findall(r'\b\w+\b', source_for_tokens.lower())

        def crosses_sentence_boundary(first: int, second: int) -> bool:
            """Do not call a repeated word across sentences a duplicate."""
            return bool(re.search(r'[.!?]', translation_for_tokens[
                translation_tokens[first].end():translation_tokens[second].start()
            ]))

        def repeated_in_source(count: int) -> bool:
            """Keep deliberate repeated sound effects that the source also repeats."""
            return any(
                all(source_words[start + offset] == source_words[start] for offset in range(count))
                for start in range(len(source_words) - count + 1)
            )
        
        # Check for triple words, except deliberate repetitions present in source.
        for i in range(len(words) - 2):
            if (words[i] == words[i + 1] == words[i + 2] and words[i].isalpha()
                    and not crosses_sentence_boundary(i, i + 1)
                    and not crosses_sentence_boundary(i + 1, i + 2)
                    and not repeated_in_source(3)):
                result.add(LintIssue(
                    file=filepath,
                    line=line,
                    severity=Severity.WARNING,
                    rule="duplicate-words",
                    message=_("Triple duplicate word: '{word}'").format(word=words[i]),
                    context=translation[:50]
                ))
        
        # Check for double words with Swedish exceptions
        swedish_ok_doubles = {'i i', 'på på', 'till till', 'om om', 'det det'}
        for i in range(len(words) - 1):
            if (words[i] == words[i + 1] and words[i].isalpha()
                    and not crosses_sentence_boundary(i, i + 1)):
                double_phrase = f"{words[i]} {words[i + 1]}"
                if double_phrase not in swedish_ok_doubles and not repeated_in_source(2):
                    result.add(LintIssue(
                        file=filepath,
                        line=line,
                        severity=Severity.WARNING,
                        rule="duplicate-words",
                        message=_("Duplicate word: '{word}'").format(word=words[i]),
                        context=translation[:50]
                    ))

    def _check_same_plurals(self, filepath: str, line: int, msgid: str, msgid_plural: str, entry: dict, result: LintResult):
        """Check that plural forms are different (not identical)."""
        if not msgid_plural:
            return
        
        # Get all msgstr[n] values
        msgstr_values = []
        for key in sorted(entry.keys()):
            if key.startswith('msgstr[') and entry[key]:
                msgstr_values.append(entry[key])
        
        if len(msgstr_values) < 2:
            return
        
        # Check if all plural forms are identical
        if len(set(msgstr_values)) == 1:
            # A translator comment can explicitly guarantee that the singular
            # runtime form is never used, for example a count that is always
            # at least 100. In that case identical Swedish forms are the
            # deliberate reachable behavior, not a plural defect.
            comments = ' '.join(entry.get('_translator_comments', ()))
            if re.search(r'\b(?:always|never)\b.*\b(?:least|singular)\b', comments, re.IGNORECASE):
                return
            # A few common Swedish nouns retain the same spelling in singular
            # and plural: "1 byte"/"2 byte", "ett träd"/"flera träd",
            # "ett dokument"/"flera dokument", "ett resultat"/"flera
            # resultat", and "ett objekt"/"flera objekt". Do not make those
            # grammatically valid forms look suspicious.
            if re.search(r'\b(?:byte|klipp|träd|dokument|resultat|objekt|projekt|år|användare|underhållare|organisationsägare|klassificerare|tecken|ord|förslag|fel|tillägg|översättare|[\wåäö]*språk)\b', msgstr_values[0], re.IGNORECASE):
                return
            # Exception: if source plural/singular are also identical
            if msgid != msgid_plural:
                result.add(LintIssue(
                    file=filepath,
                    line=line,
                    severity=Severity.WARNING,
                    rule="same-plurals",
                    message=_("All plural forms are identical, but source forms differ"),
                    context=msgid[:50]
                ))

    def _check_punctuation_mismatch(self, filepath: str, line: int, source: str, translation: str, result: LintResult):
        """Enhanced check for punctuation matching."""
        end_punctuation = {':', ';', '!', '?'}
        
        punctuation_map = str.maketrans({'。': '.', '！': '!', '？': '?', '：': ':', '；': ';'})
        source_clean = source.translate(punctuation_map).strip()
        trans_clean = translation.translate(punctuation_map).strip()
        # A terminal full stop inside matching markup is still terminal
        # punctuation, e.g. <em>Sentence.</em>.
        trailing_tags = re.compile(r'(?:</[A-Za-z][A-Za-z0-9:_-]*>\s*)+$')
        source_clean = trailing_tags.sub('', source_clean).rstrip()
        trans_clean = trailing_tags.sub('', trans_clean).rstrip()

        if not source_clean or not trans_clean:
            return

        # DocBook and XML entities end in a semicolon. They are markup, not
        # prose punctuation (for example ``&sqlmm_compliant;`` and ``&#x03C0;``).
        entity_pattern = r'&(?:#x[0-9A-Fa-f]+|#\d+|[A-Za-z][\w.-]*);'
        source_clean = re.sub(entity_pattern, '', source_clean)
        trans_clean = re.sub(entity_pattern, '', trans_clean)

        source_end = source_clean[-1] if source_clean else ''
        trans_end = trans_clean[-1] if trans_clean else ''

        # Swedish technical prose conventionally renders the English cue
        # "Note:" as "Obs!".  The colon-to-exclamation conversion is a
        # deliberate localization, not punctuation loss.
        localized_note_cue = bool(
            re.search(r'\bNote:', source_clean, re.IGNORECASE)
            and re.search(r'\bObs!', trans_clean, re.IGNORECASE)
        )
        
        # Check each type of punctuation (both end and throughout text)
        for punct in end_punctuation:
            source_has_end = source_end == punct
            trans_has_end = trans_end == punct
            source_has_any = punct in source_clean
            trans_has_any = punct in trans_clean
            
            # Check end punctuation first
            if source_has_end and not trans_has_end:
                result.add(LintIssue(
                    file=filepath,
                    line=line,
                    severity=Severity.WARNING,
                    rule="punctuation-mismatch",
                    message=_("Source ends with '{punct}' but translation does not").format(punct=punct),
                    context=source[:50]
                ))
            elif trans_has_end and not source_has_end:
                # Less strict for translation having extra punctuation
                result.add(LintIssue(
                    file=filepath,
                    line=line,
                    severity=Severity.INFO,
                    rule="punctuation-mismatch",
                    message=_("Translation ends with '{punct}' but source does not").format(punct=punct),
                    context=source[:50]
                ))
            # A colon that appears solely as an English clock separator is
            # localized as a dot in Swedish (9:00 am → 9.00). Do not treat
            # that time-format conversion as missing punctuation.
            elif punct == ':' and source_has_any and not trans_has_any:
                if localized_note_cue:
                    continue
                source_times = re.findall(r'\b(\d{1,2}):(\d{2})(?:\s*([AaPp][Mm]))?\b', source_clean)
                source_without_times = re.sub(r'\b\d{1,2}:\d{2}(?:\s*[AaPp][Mm])?\b', '', source_clean)
                def normalized_clock(hour: str, minute: str, suffix: str) -> str:
                    value = int(hour)
                    if suffix.lower() == 'pm' and value < 12:
                        value += 12
                    elif suffix.lower() == 'am' and value == 12:
                        value = 0
                    return f"{value}.{minute}"
                converted = {normalized_clock(*clock) for clock in source_times}
                translated_times = set(re.findall(r'\b\d{1,2}\.\d{2}\b', trans_clean))
                if ':' not in source_without_times and converted <= translated_times:
                    continue
                # strftime patterns are also localized: Swedish commonly uses
                # dots between time fields and a comma before fractional seconds.
                strftime_pattern = r'%[HIlkMSp](?::%[HIlkMSp])+(?:\.%f)?'
                source_strftime = set(re.findall(strftime_pattern, source_clean))
                source_without_strftime = re.sub(strftime_pattern, '', source_clean)
                translated_strftime = set(re.findall(r'%[HIlkMSp](?:\.%[HIlkMSp])+(?:,%f)?', trans_clean))
                localized_strftime = {value.replace(':', '.').replace('.%f', ',%f') for value in source_strftime}
                if ':' not in source_without_strftime and localized_strftime and localized_strftime <= translated_strftime:
                    continue
                result.add(LintIssue(
                    file=filepath,
                    line=line,
                    severity=Severity.WARNING,
                    rule="punctuation-mismatch",
                    message=_("Source contains '{punct}' but translation does not").format(punct=punct),
                    context=source[:50]
                ))
            # Internal semicolons often become commas or a rewritten clause in
            # natural Swedish. Only an ending semicolon is a reliable match.

    def _check_url_preservation(self, filepath: str, line: int, source: str, translation: str, result: LintResult):
        """Check that URLs in source are preserved in translation."""
        # Stop at a Markdown link's closing parenthesis. Some source strings
        # omit a space after the link (``](https://example.test)Page``); the
        # suffix is adjacent prose, not part of the URL.
        url_pattern = r'https?://[^\s<>"\')|]*'

        def urls(text: str) -> set[str]:
            # Sentence punctuation is not normally part of a URL. Treat a
            # trailing punctuation or a closing quotation mark equally on source
            # and target. Swedish typography commonly uses curly quotes.
            return {url.rstrip('.,;:!?)]}\"”’»') for url in re.findall(url_pattern, text)}

        def localized_example_domain(url: str) -> str:
            """Allow the project-approved Swedish replacement for example.com."""
            return re.sub(r'(?<=://)example\.com(?=[:/]|$)', 'exempel.se', url, flags=re.IGNORECASE)

        source_urls = urls(source)
        trans_urls = urls(translation)

        missing_urls = {
            url for url in source_urls
            if url not in trans_urls and localized_example_domain(url) not in trans_urls
        }
        if missing_urls:
            result.add(LintIssue(
                file=filepath,
                line=line,
                severity=Severity.WARNING,
                rule="url-preservation",
                message=_("URLs missing in translation: {urls}").format(urls=list(missing_urls)),
                context=source[:50]
            ))

    def _check_escaped_newline_count(self, filepath: str, line: int, source: str, translation: str, result: LintResult):
        """Check that the number of \\n in source and translation match."""
        source_count = source.count('\\n')
        trans_count = translation.count('\\n')
        
        if source_count != trans_count:
            result.add(LintIssue(
                file=filepath,
                line=line,
                severity=Severity.WARNING,
                rule="escaped-newline-count",
                message=_("Escaped newline count mismatch: source has {src}, translation has {trans}").format(
                    src=source_count, trans=trans_count
                ),
                context=source[:50]
            ))

    def _check_max_length_ratio(self, filepath: str, line: int, source: str, translation: str, result: LintResult):
        """Check that translation is not more than 3x source length."""
        if len(source.strip()) < 10:
            return  # Skip short strings
        
        if len(translation) > len(source) * self.length_ratio:
            ratio = len(translation) / len(source)
            result.add(LintIssue(
                file=filepath,
                line=line,
                severity=Severity.WARNING,
                rule="max-length-ratio",
                message=_("Translation is {ratio:.1f}x longer than source (max {maximum:g}x recommended)").format(ratio=ratio, maximum=self.length_ratio),
                context=source[:50]
            ))


def find_l10n_files(path: str, recursive: bool = True) -> Generator[str, None, None]:
    path = Path(path)
    if not path.exists():
        raise FileNotFoundError(f"Path does not exist: {path}")
    if path.is_file():
        if not is_l10n_path(path):
            raise ValueError(f"Unsupported translation file: {path}")
        yield str(path)
        return
    if not path.is_dir():
        raise ValueError(f"Not a file or directory: {path}")
    files = sorted(p for p in (path.rglob('*') if recursive else path.glob('*'))
                   if p.is_file() and is_l10n_path(p))
    yield from (str(p) for p in files)


def fetch_github_files(repo_url: str, path_filter: str = "") -> Generator[tuple[str, str], None, None]:
    """Fetch one immutable tree from the repository's actual default branch."""
    import urllib.request
    from urllib.parse import quote
    repo = repo_url.removeprefix('https://github.com/').strip('/').removesuffix('.git')
    if not re.fullmatch(r'[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+', repo):
        raise ValueError(f"Invalid GitHub repository: {repo_url}")
    def fetch(url):
        req = urllib.request.Request(url, headers={'User-Agent': 'l10n-lint'})
        with urllib.request.urlopen(req, timeout=30) as response:
            return response.read().decode('utf-8')
    metadata = json.loads(fetch(f'https://api.github.com/repos/{repo}'))
    branch = quote(metadata['default_branch'], safe='')
    data = json.loads(fetch(f'https://api.github.com/repos/{repo}/git/trees/{branch}?recursive=1'))
    if data.get('truncated'):
        raise ValueError('GitHub returned a truncated tree; lint a local checkout instead')
    revision = data['sha']
    for item in data.get('tree', []):
        filepath = item['path']
        if item.get('type') != 'blob' or not is_l10n_path(filepath):
            continue
        if path_filter and not (filepath == path_filter.rstrip('/') or filepath.startswith(path_filter.rstrip('/') + '/')):
            continue
        content = fetch(f'https://raw.githubusercontent.com/{repo}/{revision}/{quote(filepath, safe="/")}')
        yield filepath, content


def lint_inputs(paths=(), github=None, path_filter='', config=None, disabled_rules=None,
                recursive=True, exclude=(), root=None, progress=None):
    """Shared desktop/CLI input pipeline; failures always become diagnostics."""
    from l10n_project import excluded
    config = config or {}
    linter = L10nLinter(config, disabled_rules)
    result = LintResult(disabled_rules=linter.disabled_rules, severity_overrides=config.get('severity', {}))
    seen = set()
    def add_file(path, content=None, identity=None):
        if excluded(path, exclude, root or Path.cwd()):
            return
        key = identity or (path if content is not None else str(Path(path).resolve()))
        if key in seen:
            return
        seen.add(key)
        file_result = linter.lint_file(path, content)
        result.files_checked += file_result.files_checked
        result.entries_checked += file_result.entries_checked
        result.issues.extend(file_result.issues)
        if progress:
            progress(path)
    if github:
        try:
            for filepath, content in fetch_github_files(github, path_filter):
                add_file(filepath, content)
        except Exception as exc:
            result.add(LintIssue(github, 0, Severity.ERROR, 'github-fetch-error', str(exc)))
    for path in paths:
        if is_url(path):
            try:
                filename, content = fetch_url_file(path)
                # Use URL identity for diagnostics but its decoded path for format detection.
                before = len(result.issues)
                add_file(filename, content, identity=path)
                for issue in result.issues[before:]:
                    issue.file = path
            except Exception as exc:
                result.add(LintIssue(path, 0, Severity.ERROR, 'url-fetch-error', str(exc)))
        else:
            try:
                found = list(find_l10n_files(path, recursive))
                if not found:
                    result.add(LintIssue(path, 0, Severity.ERROR, 'no-files', 'No translation files found'))
                for filepath in found:
                    add_file(filepath)
            except (OSError, ValueError) as exc:
                result.add(LintIssue(path, 0, Severity.ERROR, 'path-error', str(exc)))
    if not result.files_checked and not result.issues:
        result.add(LintIssue(str(root or '.'), 0, Severity.ERROR, 'no-files', 'No translation files checked'))
    return result


def lint_github_repo(repo, path_filter="", **kwargs):
    return lint_inputs(github=repo, path_filter=path_filter, **kwargs)


def fetch_url_file(url: str) -> tuple[str, str]:
    """
    Fetch a single l10n file from a URL.
    
    Args:
        url: HTTP(S) URL to a supported localization file
    
    Returns:
        (filename, content) tuple
    """
    import urllib.request
    
    # Validate URL
    parsed = urlparse(url)
    if parsed.scheme not in ('http', 'https'):
        raise ValueError(_("Invalid URL scheme: {scheme}").format(scheme=parsed.scheme))
    
    # Get filename from URL
    filename = Path(parsed.path).name or "remote.po"
    
    # Validate file extension
    ext = Path(filename).suffix.lower()
    if not is_l10n_path(filename):
        raise ValueError(_("URL must point to a supported localization file, got: {ext}").format(ext=ext))
    
    # Fetch content
    req = urllib.request.Request(url, headers={
        'User-Agent': f'l10n-lint/{__version__}',
        'Accept': 'text/plain, application/octet-stream, */*',
    })
    
    with urllib.request.urlopen(req, timeout=30) as response:
        content = response.read().decode('utf-8')
    
    return (filename, content)


def is_url(path: str) -> bool:
    """Check if a path is an HTTP(S) URL."""
    return path.startswith('http://') or path.startswith('https://')


def generate_html_report(result: LintResult, title: str = "l10n-lint Report") -> str:
    """Generate a detailed HTML report."""
    # Count issues by rule
    rule_counts = {}
    for issue in result.issues:
        rule_counts[issue.rule] = rule_counts.get(issue.rule, 0) + 1
    
    # Count issues by file
    file_counts = {}
    for issue in result.issues:
        file_counts[issue.file] = file_counts.get(issue.file, 0) + 1
    
    # Count by severity
    errors = result.error_count
    warnings = result.warning_count
    info = sum(1 for i in result.issues if i.severity == Severity.INFO)
    
    html = f'''<!DOCTYPE html>
<html lang="en">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>{escape(title)}</title>
    <style>
        :root {{
            --bg: #1a1a2e;
            --card: #16213e;
            --text: #eee;
            --error: #e74c3c;
            --warning: #f39c12;
            --info: #3498db;
            --success: #2ecc71;
        }}
        body {{
            font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif;
            background: var(--bg);
            color: var(--text);
            margin: 0;
            padding: 20px;
            line-height: 1.6;
        }}
        .container {{ max-width: 1200px; margin: 0 auto; }}
        h1 {{ color: var(--text); border-bottom: 2px solid var(--info); padding-bottom: 10px; }}
        h2 {{ color: var(--info); margin-top: 30px; }}
        .summary {{
            display: grid;
            grid-template-columns: repeat(auto-fit, minmax(150px, 1fr));
            gap: 15px;
            margin: 20px 0;
        }}
        .stat {{
            background: var(--card);
            padding: 20px;
            border-radius: 10px;
            text-align: center;
        }}
        .stat-value {{ font-size: 2em; font-weight: bold; }}
        .stat-label {{ opacity: 0.8; font-size: 0.9em; }}
        .stat.error .stat-value {{ color: var(--error); }}
        .stat.warning .stat-value {{ color: var(--warning); }}
        .stat.info .stat-value {{ color: var(--info); }}
        .stat.success .stat-value {{ color: var(--success); }}
        table {{
            width: 100%;
            border-collapse: collapse;
            margin: 15px 0;
            background: var(--card);
            border-radius: 10px;
            overflow: hidden;
        }}
        th, td {{ padding: 12px 15px; text-align: left; }}
        th {{ background: rgba(52, 152, 219, 0.2); }}
        tr:nth-child(even) {{ background: rgba(255,255,255,0.05); }}
        .severity-error {{ color: var(--error); }}
        .severity-warning {{ color: var(--warning); }}
        .severity-info {{ color: var(--info); }}
        .issue-context {{
            font-family: monospace;
            background: rgba(0,0,0,0.3);
            padding: 2px 6px;
            border-radius: 3px;
            font-size: 0.9em;
        }}
        .chart {{ margin: 20px 0; }}
        .bar {{
            height: 25px;
            margin: 5px 0;
            border-radius: 5px;
            display: flex;
            align-items: center;
            padding: 0 10px;
            font-size: 0.9em;
        }}
        .bar-error {{ background: var(--error); }}
        .bar-warning {{ background: var(--warning); }}
        .bar-info {{ background: var(--info); }}
    </style>
</head>
<body>
    <div class="container">
        <h1>🔍 {escape(title)}</h1>
        <p>Generated: {time.strftime("%Y-%m-%d %H:%M")}</p>
        
        <div class="summary">
            <div class="stat success">
                <div class="stat-value">{result.files_checked}</div>
                <div class="stat-label">Files checked</div>
            </div>
            <div class="stat error">
                <div class="stat-value">{errors}</div>
                <div class="stat-label">Errors</div>
            </div>
            <div class="stat warning">
                <div class="stat-value">{warnings}</div>
                <div class="stat-label">Warnings</div>
            </div>
            <div class="stat info">
                <div class="stat-value">{info}</div>
                <div class="stat-label">Info</div>
            </div>
        </div>
'''
    
    # Issues by rule
    if rule_counts:
        html += '''
        <h2>📊 Issues by Rule</h2>
        <table>
            <tr><th>Rule</th><th>Count</th><th>%</th></tr>
'''
        total = len(result.issues)
        for rule, count in sorted(rule_counts.items(), key=lambda x: -x[1]):
            pct = (count / total * 100) if total > 0 else 0
            html += f'            <tr><td>{escape(rule)}</td><td>{count}</td><td>{pct:.1f}%</td></tr>\n'
        html += '        </table>\n'
    
    # Issues by file
    if file_counts:
        html += '''
        <h2>📁 Issues by File</h2>
        <table>
            <tr><th>File</th><th>Issues</th></tr>
'''
        for filepath, count in sorted(file_counts.items(), key=lambda x: -x[1])[:20]:
            html += f'            <tr><td>{escape(filepath)}</td><td>{count}</td></tr>\n'
        html += '        </table>\n'
    
    # All issues
    if result.issues:
        html += '''
        <h2>📋 All Issues</h2>
        <table>
            <tr><th>File</th><th>Line</th><th>Severity</th><th>Rule</th><th>Message</th></tr>
'''
        for issue in sorted(result.issues, key=lambda x: (x.file, x.line)):
            sev_class = f"severity-{issue.severity.value}"
            sev_icon = "❌" if issue.severity == Severity.ERROR else "⚠️" if issue.severity == Severity.WARNING else "ℹ️"
            ctx = f'<br><span class="issue-context">{escape(issue.context)}...</span>' if issue.context else ''
            html += f'''            <tr>
                <td>{escape(issue.file)}</td>
                <td>{issue.line}</td>
                <td class="{sev_class}">{sev_icon} {issue.severity.value}</td>
                <td>{escape(issue.rule)}</td>
                <td>{escape(issue.message)}{ctx}</td>
            </tr>
'''
        html += '        </table>\n'
    else:
        html += '<p style="color: var(--success); font-size: 1.2em;">✅ No issues found!</p>\n'
    
    html += '''
    </div>
</body>
</html>'''
    
    return html


def format_output(result: LintResult, format_type: str = "text") -> str:
    """Format lint results."""
    if format_type == 'sarif':
        from l10n_project import sarif_report
        return sarif_report(result)
    if format_type == "json":
        return json.dumps({
            "files_checked": result.files_checked,
            "entries_checked": result.entries_checked,
            "errors": result.error_count,
            "warnings": result.warning_count,
            "issues": [i.to_dict() for i in result.issues]
        }, indent=2)
    
    elif format_type == "html":
        return generate_html_report(result)
    
    elif format_type == "github":
        # GitHub Actions annotation format
        lines = []
        for issue in result.issues:
            level = {Severity.ERROR: 'error', Severity.WARNING: 'warning', Severity.INFO: 'notice'}[issue.severity]
            def escape(value, prop=False):
                value = value.replace('%', '%25').replace('\r', '%0D').replace('\n', '%0A')
                return value.replace(':', '%3A').replace(',', '%2C') if prop else value
            lines.append(f"::{level} file={escape(issue.file, True)},line={max(1, issue.line)}::[{issue.rule}] {escape(issue.message)}")
        return '\n'.join(lines)
    
    elif format_type == "gnu":
        # GNU style — Emacs compilation-mode compatible
        # Format: file:line: severity: [rule] message
        lines = []
        for issue in sorted(result.issues, key=lambda x: (x.file, x.line)):
            severity = "error" if issue.severity == Severity.ERROR else "warning" if issue.severity == Severity.WARNING else "info"
            lines.append(f"{issue.file}:{issue.line}: {severity}: [{issue.rule}] {issue.message}")
        if lines:
            lines.append("")
            lines.append(f"{result.files_checked} file(s), {result.error_count} error(s), {result.warning_count} warning(s)")
        else:
            lines.append(f"{result.files_checked} file(s) checked, no issues found.")
        return '\n'.join(lines)
    
    else:  # text
        if not result.issues:
            return _("✅ {count} file(s) checked, no issues found.").format(count=result.files_checked)
        
        lines = []
        current_file = None
        
        for issue in sorted(result.issues, key=lambda x: (x.file, x.line)):
            if issue.file != current_file:
                current_file = issue.file
                lines.append(f"\n📁 {current_file}")
            
            icon = "❌" if issue.severity == Severity.ERROR else "⚠️" if issue.severity == Severity.WARNING else "ℹ️"
            lines.append(_("  {icon} Line {line}: [{rule}] {message}").format(
                icon=icon, line=issue.line, rule=issue.rule, message=issue.message
            ))
            if issue.context:
                lines.append(_("     Context: \"{context}...\"").format(context=issue.context))
        
        lines.append(_("\n📊 Summary: {files} file(s), {errors} error(s), {warnings} warning(s)").format(
            files=result.files_checked, errors=result.error_count, warnings=result.warning_count
        ))
        return '\n'.join(lines)


class TranslatedHelpFormatter(argparse.RawDescriptionHelpFormatter):
    """Custom formatter that translates argparse default strings."""
    
    def start_section(self, heading):
        # Translate section headings
        translations = {
            'positional arguments': _('positional arguments'),
            'options': _('options'),
            'optional arguments': _('options'),
        }
        heading = translations.get(heading, heading)
        super().start_section(heading)


def main():
    from l10n_project import (load_config, read_glossary, read_translation_memory, filter_baseline, write_baseline,
                              preview_fixes, apply_fixes, excluded)
    preliminary = argparse.ArgumentParser(add_help=False)
    preliminary.add_argument('--config')
    known, _unused = preliminary.parse_known_args()
    parser = argparse.ArgumentParser(description=_('Linter for PO, Qt TS, XLIFF, JSON, and TOML localization files'))
    parser.add_argument('paths', nargs='*')
    parser.add_argument('--config', help='Project TOML file (default: nearest pyproject.toml)')
    parser.add_argument('--github', '-g', metavar='REPO')
    parser.add_argument('--changed', metavar='BASE', help='Lint localization files changed since this Git revision')
    parser.add_argument('--path', '-p', default='', help='GitHub path filter')
    parser.add_argument('--format', '-f', choices=['text', 'json', 'html', 'github', 'gnu', 'sarif'], default='text')
    parser.add_argument('--output', '-o')
    parser.add_argument('--max-length', type=int, default=500)
    parser.add_argument('--length-ratio', type=float, default=3.0)
    parser.add_argument('--language', help='Override target language, e.g. sv or pt_BR')
    parser.add_argument('--json-format', choices=['auto', 'nested', 'entries'],
                        help='Allow automatic, nested-only, or explicit-entry JSON catalogs')
    parser.add_argument('--translation-memory', help='JSON source-to-translation memory for consistency checks')
    parser.add_argument('--no-recursive', action='store_true')
    parser.add_argument('--strict', action='store_true', help='Return error status for warnings over the threshold')
    parser.add_argument('--max-errors', type=int, default=0)
    parser.add_argument('--max-warnings', type=int, default=0)
    parser.add_argument('--quiet', '-q', action='store_true')
    parser.add_argument('--check', action='store_true', help='Exit status only')
    parser.add_argument('--skip-fuzzy', action='store_true', help='Suppress fuzzy warnings')
    parser.add_argument('--disable', default='')
    parser.add_argument('--checks', help='Run only these rules/groups (comma-separated)')
    parser.add_argument('--skip-checks', default='')
    parser.add_argument('--list-rules', action='store_true')
    parser.add_argument('--terminology', action='store_true', default=True)
    parser.add_argument('--no-terminology', action='store_false', dest='terminology')
    parser.add_argument('--glossary', help='TSV: wrong<TAB>correct[<TAB>context]')
    parser.add_argument('--exclude', action='append', default=[], help='Project-relative glob, repeatable')
    parser.add_argument('--baseline', help='Report only findings absent from this baseline')
    parser.add_argument('--write-baseline', metavar='FILE', help='Save current findings before baseline filtering')
    parser.add_argument('--reference', help='Compare with a .pot/.po, .ts, .xlf/.xliff, .json, or .toml source catalog')
    parser.add_argument('--allow-translated-varnames', action='store_true',
                        help='Allow manually reviewed translations inside DocBook <varname> tags')
    parser.add_argument('--fix', metavar='RULES', help='Preview local PO or Qt TS fixes: whitespace,ellipsis (diff on stderr)')
    parser.add_argument('--apply', action='store_true', help='Apply the fixes requested by --fix, then lint again')
    parser.add_argument('--verbose', '-V', action='store_true')
    parser.add_argument('--gtk', '-G', action='store_true')
    parser.add_argument('--version', '-v', action='version', version=f'%(prog)s {__version__}')
    try:
        defaults, root = load_config(known.config)
        severity = defaults.pop('severity', {})
        overrides = {}
        for rule, value in severity.items():
            if value not in ('error', 'warning', 'info'):
                raise ValueError(f'Invalid severity for {rule}: {value}')
            for rule_id in resolve_rules([rule]):
                overrides[rule_id] = value
        parser.set_defaults(**defaults)
        args = parser.parse_args()
        if args.format not in ('text', 'json', 'html', 'github', 'gnu', 'sarif'):
            raise ValueError('Unknown output format')
        if args.max_length <= 0 or args.length_ratio <= 0 or args.max_errors < 0 or args.max_warnings < 0:
            raise ValueError('Invalid length or diagnostic threshold')
        disabled = resolve_rules(args.disable) | resolve_rules(args.skip_checks)
        if args.checks is not None:
            disabled |= set(RULES) - resolve_rules(args.checks)
        if not args.terminology:
            disabled |= resolve_rules(['terminology', 'domain-terminology', 'false-friends', 'consistency'])
        if args.skip_fuzzy:
            disabled.add('fuzzy')
        config = {'max_length': args.max_length, 'length_ratio': args.length_ratio,
                  'language': args.language, 'severity': overrides, 'reference': args.reference,
                  'json_format': args.json_format or 'auto',
                  'required_terms': args.required_terms if hasattr(args, 'required_terms') else [],
                  'forbidden_terms': args.forbidden_terms if hasattr(args, 'forbidden_terms') else [],
                  'glossary_terms': read_glossary(args.glossary) if args.glossary else [],
                  'allow_translated_varnames': args.allow_translated_varnames}
        if args.translation_memory:
            config['translation_memory'] = read_translation_memory(args.translation_memory)
        if args.list_rules:
            for rule, spec in RULES.items():
                print(f'{rule:30} {spec.severity:8} {spec.language or "all":4} {spec.description}')
            return 0
        if args.gtk:
            try:
                from l10n_lint_gtk import main as gtk_main
            except (ImportError, ValueError) as exc:
                raise ValueError(f'GTK interface unavailable: {exc}') from exc
            return gtk_main([sys.argv[0], *args.paths])
        if args.changed:
            import subprocess
            try:
                changed = subprocess.check_output(
                    ['git', 'diff', '--name-only', f'{args.changed}...HEAD'], text=True, cwd=root).splitlines()
            except subprocess.CalledProcessError as exc:
                raise ValueError(f'Cannot determine changed files from {args.changed}: {exc}') from exc
            args.paths.extend(str(root / path) for path in changed if is_l10n_path(path))
            if not args.paths and not args.github:
                return 0
        if not args.paths and not args.github:
            parser.error('Specify translation files, directories or --github')
        if args.apply and not args.fix:
            raise ValueError('--apply requires --fix')
        if args.fix:
            fix_rules = set(args.fix.split(','))
            if not fix_rules or fix_rules - {'whitespace', 'ellipsis'}:
                raise ValueError('--fix accepts whitespace,ellipsis')
            if args.github or any(is_url(p) for p in args.paths):
                raise ValueError('--fix requires local PO or Qt TS files')
            previews = {}
            # Validate every input before applying any changes.
            for path in args.paths:
                for filename in find_l10n_files(path, not args.no_recursive):
                    if not excluded(filename, args.exclude, root):
                        previews[str(Path(filename).resolve())] = preview_fixes(filename, fix_rules)
            for filename, (original, updated, diff) in previews.items():
                if diff and not args.check:
                    print(diff, end='', file=sys.stderr)
            if args.apply:
                for filename, (original, updated, diff) in previews.items():
                    apply_fixes(filename, original, updated)
        start = time.monotonic()
        result = lint_inputs(args.paths, args.github, args.path, config, disabled,
                             not args.no_recursive, args.exclude, root,
                             (lambda path: print(f'Checked {path}', file=sys.stderr)) if args.verbose and not args.check else None)
        if args.write_baseline:
            write_baseline(result, args.write_baseline, root)
        if args.baseline:
            filter_baseline(result, args.baseline, root)
        if not args.check:
            output = (f'{result.files_checked} file(s), {result.error_count} error(s), {result.warning_count} warning(s)'
                      if args.quiet else format_output(result, args.format))
            if args.output:
                Path(args.output).write_text(output + '\n', encoding='utf-8')
            else:
                print(output)
            if args.verbose:
                print(f'{result.entries_checked} entries in {time.monotonic() - start:.2f}s', file=sys.stderr)
        if any(i.rule in OPERATIONAL_RULES for i in result.issues) or result.error_count > args.max_errors:
            return 2
        if result.warning_count > args.max_warnings:
            return 2 if args.strict else 1
        return 0
    except (OSError, ValueError, SyntaxError) as exc:
        print(f'l10n-lint: {exc}', file=sys.stderr)
        return 2


if __name__ == '__main__':
    sys.exit(main())
