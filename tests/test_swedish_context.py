"""Regressions for Swedish checks, including Qt keys and menu context."""
import json
from pathlib import Path
import subprocess
import sys
from xml.sax.saxutils import escape

import pytest

from l10n_lint import L10nLinter, LintResult, RULES, resolve_rules


def catalog(source, translation, context='', kind='po'):
    if kind == 'ts':
        return ('<TS language="sv"><context><name>App</name><message><comment>'
                + escape(context) + '</comment><source>' + escape(source)
                + '</source><translation>' + escape(translation)
                + '</translation></message></context></TS>')
    return ('msgid ""\nmsgstr "Language: sv\\n"\n\n'
            + ('msgctxt ' + json.dumps(context, ensure_ascii=False) + '\n' if context else '')
            + 'msgid ' + json.dumps(source, ensure_ascii=False) + '\nmsgstr '
            + json.dumps(translation, ensure_ascii=False) + '\n')


def lint(source, translation, context='', kind='po', checks=('typo', 'terminology')):
    return L10nLinter(disabled_rules=set(RULES) - resolve_rules(checks)).lint_file(
        'sv.' + kind, catalog(source, translation, context, kind))


@pytest.mark.parametrize('fmt', [
    'dd/mm/yyyy', 'yyyy-mm-dd', 'dd.mm.yyyy', 'mm/dd/yyyy',
    'yyyy/mm/dd', 'dd/mm/yy', 'yy-mm-dd', 'YYYY-MM-DD',
    'åååå-mm-dd', 'dddd mmmm yyyy',
])
@pytest.mark.parametrize('kind', ['po', 'ts'])
def test_date_tokens_are_not_typos(fmt, kind):
    assert not lint('Date: ' + fmt, 'Datum: ' + fmt, kind=kind).issues


@pytest.mark.parametrize('word', ['kommmando', 'feltttaktig'])
def test_date_exception_does_not_hide_real_typos(word):
    result = lint('Date: yyyy-mm-dd', word + ' yyyy-mm-dd')
    assert [i.rule for i in result.issues] == ['typo']
    assert word in result.issues[0].message


def test_date_and_placeholder_validation_remains_active():
    assert any(i.rule == 'date-format' for i in lint(
        'Date: 09/17/2026', 'Datum: 09/17/2026', checks=('date-format',)).issues)
    assert any(i.rule == 'placeholder-mismatch' for i in lint(
        'Date: yyyy-mm-dd %s', 'Datum: yyyy-mm-dd %d', checks=('typo', 'placeholders')).issues)


@pytest.mark.parametrize('source,translation,context,warning', [
    ('View', 'Vy', 'Color Management', False),
    ('View', 'Vy', '', False),
    ('View', 'Vy', '3D View', False),
    ('View', 'Vy', 'menu', True),
    ('View', 'Vy', 'main_menu', True),
    ('View', 'Vy', 'Menu bar', True),
    ('View', 'Visa', 'menu', False),
    ('File', 'Fil', '', False),
    ('File', 'Fil', 'command category', False),
    ('File', 'Fil', 'menu', True),
    ('File', 'Fil', 'main_menu', True),
    ('File', 'Arkiv', 'menu', False),
    ('sweep-line solver', 'sveplinjelösaren', '', False),
    ('sweep-line solver', 'lösaren för svepande linjer', '', False),
    ('Draw lines', 'Rita linjer', '', False),
    ('Line number', 'Linjenummer', 'Geometry', False),
    ('A point on line A', 'En punkt på linje A', '', False),
    ('Command line', 'Kommandolinje', '', True),
    ('Command-line options', 'Alternativ för kommandolinjen', '', True),
    ('Lines of source code', 'Linjer med källkod', '', True),
    ('Source code line', 'Källkodslinje', '', True),
    ('Line', 'Linje', 'Code editor', True),
    ('Lines', 'Linjer', 'source_code', True),
    ('Insert a line', 'Infoga en linje', 'CLI', True),
    ('Syntax error on line 5', 'Syntaxfel på linje 5', '', True),
    ('Command line', 'Kommandorad', '', False),
    ('Command line guidelines', 'Riktlinjer för kommandoraden', '', False),
])
@pytest.mark.parametrize('kind', ['po', 'ts'])
def test_terminology_requires_relevant_context(source, translation, context, warning, kind):
    result = lint(source, translation, context, kind)
    assert [i.rule for i in result.issues] == (['terminology'] if warning else [])


def test_context_does_not_leak_between_entries():
    first = catalog('View', 'Vy', 'menu')
    second = 'msgid "View"\nmsgstr "Vy"\n'
    result = L10nLinter(disabled_rules=set(RULES) - {'terminology'}).lint_file(
        'sv.po', first + '\n' + second)
    assert len(result.issues) == 1


def test_vertical_guide_line_does_not_trigger_code_row_terminology():
    source = ('If a line of code is long enough, the text editor will display a '
              'vertical line that can be used as a soft guideline.')
    target = ('Om en kodrad är tillräckligt lång visar textredigeraren en lodrät '
              'linje som mjuk riktlinje.')
    assert not [issue for issue in lint(source, target).issues if issue.rule == 'terminology']


def test_empty_ts_key_is_not_a_missing_translation():
    text = ('<TS language="sv"><context><name>FreeCAD</name><message>'
            '<source></source><translation></translation></message></context></TS>')
    result = L10nLinter().lint_file('FreeCAD_sv.ts', text)
    assert result.entries_checked == 0
    assert not result.issues


def test_empty_ts_translation_for_real_source_is_still_reported():
    text = ('<TS language="sv"><context><name>FreeCAD</name><message>'
            '<source>File</source><translation></translation></message></context></TS>')
    result = L10nLinter().lint_file('FreeCAD_sv.ts', text)
    assert result.entries_checked == 1
    assert [issue.rule for issue in result.issues] == ['missing-translation']


def test_ts_context_name_identifies_a_file_menu():
    text = ('<TS language="sv"><context><name>Main Menu</name><message>'
            '<source>File</source><translation>Fil</translation>'
            '</message></context></TS>')
    result = L10nLinter(disabled_rules=set(RULES) - {'terminology'}).lint_file('FreeCAD_sv.ts', text)
    assert [issue.rule for issue in result.issues] == ['terminology']


def test_reported_examples_pass_strict_cli(tmp_path):
    for index, (source, translation, context) in enumerate([
        ('Date: dd/mm/yyyy', 'Datum: dd/mm/yyyy', ''),
        ('View', 'Vy', 'Color Management'),
        ('sweep-line solver', 'sveplinjelösaren', ''),
    ]):
        (tmp_path / f'sv-{index}.po').write_text(catalog(source, translation, context), encoding='utf-8')
    result = subprocess.run([
        sys.executable, str(Path(__file__).resolve().parents[1] / 'l10n_lint.py'),
        '--checks', 'typo,terminology', '--strict', '--check', str(tmp_path),
    ], cwd=tmp_path, text=True, capture_output=True)
    assert result.returncode == 0, result.stderr


def test_other_swedish_terminology_is_preserved():
    assert any(i.rule == 'terminology' for i in lint('Text editor', 'Redaktör').issues)
    assert not any(i.rule == 'terminology' for i in lint('Editor', 'Redaktör').issues)

def test_technical_url_with_www_is_not_a_triple_consonant_compound():
    result = lint('https://www.example.org', 'https://www.example.org')
    assert not any(issue.rule == 'typo' for issue in result.issues)

@pytest.mark.parametrize('word,warning', [
    ('processstatus', True),
    ('Processstatus', True),
    ('adressspecifika', True),
    ('adresspecifika', False),
    ('upppil', True),
    ('glass-skål', False),
    ('neeej', False),
    ('processtatus', False),
    ('fjärresurser', False),
    ('fjärrresurser', True),
])
def test_triple_letters_in_swedish_compounds_are_typos(word, warning):
    result = lint('Process status', word)
    assert any(issue.rule == 'typo' for issue in result.issues) is warning

def test_datetime_format_token_case_does_not_trigger_capitalization():
    result = lint('MM/dd/yy hh:mm:ss AP', 'dd/MM/yy HH:mm:ss', checks=('inconsistent-capitalization',))
    assert not result.issues

def test_contextual_year_label_is_not_suspiciously_short():
    result = lint('in the year', 'år', 'object narration', checks=('suspicious-length',))
    assert not result.issues

def test_leading_runtime_placeholder_does_not_trigger_capitalization():
    result = lint('Down %{change} from %{value}', '%{change} lägre än %{value}', checks=('inconsistent-capitalization',))
    assert not result.issues


@pytest.mark.parametrize('source,translation', [
    ('April', 'april'), ('September', 'september'),
    ('November', 'november'), ('December', 'december'),
    ('Jan', 'jan'), ('Feb', 'feb'), ('Apr', 'apr'), ('Jun', 'jun'),
    ('Jul', 'jul'), ('Aug', 'aug'), ('Sep', 'sep'), ('Nov', 'nov'),
    ('Dec', 'dec'),
])
def test_swedish_month_labels_use_lowercase(source, translation):
    result = lint(source, translation, checks=('inconsistent-capitalization',))
    assert not result.issues


def test_comma_before_och_is_not_a_context_free_error():
    # Isof recommends commas between coordinated main clauses; this surface
    # pattern needs syntax and discourse context to judge safely.
    assert not lint("The tourists visited Denmark, and Sweden saw the fewest.",
                    "Turisterna besökte Danmark, och Sverige hade det lägsta antalet.",
                    checks=("punctuation",)).issues


def test_personal_is_not_music_terminology_for_staff_meetings():
    result = lint('Big staff meeting in a few minutes.', 'Stort personalmöte om några minuter.', checks=('domain-terminology',))
    assert not result.issues


def test_space_before_swedish_punctuation_is_reported():
    result = lint('Hello!', 'Hej !', checks=('space-before-punctuation',))
    assert [issue.rule for issue in result.issues] == ['space-before-punctuation']
    assert not lint('Hello!', 'Hej!', checks=('space-before-punctuation',)).issues


def test_source_preserved_cli_spacing_is_not_swedish_punctuation_error():
    result = lint('--exec utility [argument ...] ;', '--exec utility [argument ...] ;',
                  checks=('space-before-punctuation',))
    assert not result.issues

def test_source_preserved_cli_question_metavariable_is_not_punctuation_error():
    result = lint('Use ? for MIME types.', 'Använd ? för MIME-typer.',
                  checks=('space-before-punctuation',))
    assert not result.issues


def test_symbolic_ipp_keys_are_context_not_english_source_prose():
    content = ('msgid ""\nmsgstr "Language: sv\\n"\n\n'
               'msgid "transmission-status.3"\nmsgstr "Klar"\n')
    result = L10nLinter().lint_file('sv.po', content)
    assert not any(issue.rule in {'numeric-mismatch', 'suspicious-length', 'boundary-character-mismatch'}
                   for issue in result.issues)


def test_swedish_quote_number_percent_and_range_forms_are_reported():
    result = lint('Example', '“Exempel” 1.000.000, 8,65% och 11-12.', checks='quote-style,large-number-grouping,percent-spacing,number-range-dash')
    assert {issue.rule for issue in result.issues} == {
        'quote-style', 'large-number-grouping', 'percent-spacing', 'number-range-dash',
    }
    assert not lint('Example', '”Exempel” 1 000 000, 8,65 % och 11 till 12.', checks='quote-style,large-number-grouping,percent-spacing,number-range-dash').issues
    assert not lint('Example', 'Gäller 11–12 och 13 - 14.', checks='number-range-dash').issues


def test_iec_standard_identifier_is_not_a_swedish_number_range():
    result = lint(
        'sRGB IEC 61966-2-1 compound (piece-wise) encoding',
        'sRGB IEC 61966-2-1-kodning (styckvis)',
        checks='number-range-dash',
    )
    assert not result.issues


def test_real_range_after_standard_identifier_is_still_reported():
    result = lint(
        'IEC standard and range',
        'IEC 61966-2-1 gäller för värden 11-12.',
        checks='number-range-dash',
    )
    assert [issue.rule for issue in result.issues] == ['number-range-dash']


def test_swedish_dash_is_allowed_as_contextual_punctuation():
    assert not lint("A pause — here.", "En paus — här.", checks="punctuation").issues


def test_ipv4_addresses_are_not_swedish_thousands_grouping():
    result = lint('Network range', 'Använd 192.168.1.0/255.255.255.0.', checks='large-number-grouping')
    assert not result.issues


def test_php_percent_of_literal_is_not_rewritten_to_invalid_swedish_format():
    content = ('msgid ""\nmsgstr "Language: sv\\n"\n\n'
               '#, php-format\nmsgid "Keep below 80% of memory."\n'
               'msgstr "Håll under 80% of minnet."\n')
    result = L10nLinter(disabled_rules=set(RULES) - resolve_rules(('percent-spacing',))).lint_file('sv.po', content)
    assert not result.issues


def test_math_subtraction_is_not_a_swedish_number_range():
    result = lint('Formula', 'R * (2/√2 - 1)', checks='number-range-dash')
    assert not result.issues


def test_regular_expression_class_is_not_a_swedish_number_range():
    result = lint('Mode syntax', 'Ange ett intervall som [0-7]+.', checks='number-range-dash')
    assert not result.issues


def test_preserved_quoted_source_syntax_is_not_a_swedish_number_range():
    result = lint(
        'For example "1-9;15-17;19,19A"',
        'Till exempel "1-9;15-17;19,19A"',
        checks='number-range-dash',
    )
    assert not result.issues


def test_number_ranges_outside_preserved_quoted_syntax_are_still_reported():
    result = lint(
        'Example "1-9;15-17;19,19A" then 21-22',
        'Till exempel "1-9;15-17;19,19A" och sedan 21-22',
        checks='number-range-dash',
    )
    assert [issue.rule for issue in result.issues] == ['number-range-dash']


def test_html_entity_apostrophe_is_not_terminal_punctuation():
    result = lint('Mode &apos;custom&apos;', 'Läge ”custom”', checks='inconsistent-punctuation')
    assert not result.issues


def test_fullwidth_source_question_mark_matches_swedish_ascii_question_mark():
    result = lint(
        'Do you want to delete this shortcut？',
        'Vill du ta bort den här genvägen?',
        checks='inconsistent-punctuation',
    )
    assert not result.issues


def test_slash_separated_ui_actions_are_not_duplicate_words():
    result = lint('Lock/Unlock View', 'Lås/lås upp vy', checks='duplicate-words')
    assert not result.issues

def test_generic_note_is_not_classified_as_music():
    result = lint('Note: motion input may require configuration.',
                  'Obs: rörelseinmatning kan kräva konfiguration.',
                  checks=('domain-terminology',))
    assert not result.issues


def test_symbolic_runtime_key_is_not_suspiciously_short():
    result = lint('QT_LAYOUT_DIRECTION', 'LTR', checks=('suspicious-length',))
    assert not result.issues


def test_end_stop_inside_matching_markup_is_preserved():
    result = lint('Choose <em>Default.</em>', 'Välj <em>Standard.</em>',
                  checks=('end-stop-mismatch',))
    assert not result.issues


def test_end_stop_inside_source_quotes_matches_swedish_punctuation_outside_quote():
    result = lint('Indonesian word for “beautiful.”',
                  'Indonesiska för ”vacker”.', checks=('end-stop-mismatch',))
    assert not result.issues


def test_punctuation_checks_allow_swedish_period_outside_source_quote():
    result = lint('Indonesian word for “beautiful.”',
                  'Indonesiskt ord för ”vacker”.', checks=('punctuation',))
    assert not result.issues


def test_crlf_and_lf_have_equivalent_escape_counts():
    result = lint('First line\r\nSecond line', 'Första raden\nAndra raden',
                  checks=('escaped-chars-mismatch',))
    assert not result.issues


def test_same_plural_forms_allow_unreachable_singular_with_translator_comment():
    text = (
        'msgid ""\nmsgstr "Language: sv\\n"\n\n'
        '#. Translators: the count will be always at least 100\n'
        'msgid "Only some of the %(count)s occurrence is shown."\n'
        'msgid_plural "Only some of the %(count)s occurrences are shown."\n'
        'msgstr[0] "Endast några av de %(count)s förekomsterna visas."\n'
        'msgstr[1] "Endast några av de %(count)s förekomsterna visas."\n'
    )
    result = L10nLinter().lint_file('sv.po', text)
    assert not any(issue.rule == 'same-plurals' for issue in result.issues)


def test_same_plural_forms_allow_invariant_swedish_trad():
    result = LintResult()
    L10nLinter()._check_same_plurals(
        'test.po', 1, 'Tree', 'Trees',
        {'msgstr[0]': 'Ta bort träd', 'msgstr[1]': 'Ta bort träd'}, result)
    assert not any(issue.rule == 'same-plurals' for issue in result.issues)


def test_same_plural_forms_allow_invariant_swedish_project_and_user():
    for text in ('1 projekt', '1 användare', '1 underhållare'):
        result = LintResult()
        L10nLinter()._check_same_plurals('test.po', 1, 'One', 'Many', {'msgstr[0]': text, 'msgstr[1]': text}, result)
        assert not any(issue.rule == 'same-plurals' for issue in result.issues)


def test_same_plural_forms_allow_invariant_swedish_fel_and_sprak():
    for text in ('1 fel', '2 fel', '1 språk', '2 språk', '1 aviseringsspråk', '2 aviseringsspråk', '1 tillägg', '2 tillägg', '1 översättare', '2 översättare'):
        result = LintResult()
        L10nLinter()._check_same_plurals(
            'test.po', 1, 'One', 'Many',
            {'msgstr[0]': text, 'msgstr[1]': text}, result)
        assert not any(issue.rule == 'same-plurals' for issue in result.issues)


def test_same_plural_forms_allow_invariant_swedish_resultat():
    result = LintResult()
    L10nLinter()._check_same_plurals(
        'test.po', 1, 'Result', 'Results',
        {'msgstr[0]': 'Visa 1 resultat', 'msgstr[1]': 'Visa 2 resultat'}, result)
    assert not any(issue.rule == 'same-plurals' for issue in result.issues)


def test_source_equals_translation_allows_platform_shortcut():
    result = lint('⌘ + Backspace', '⌘ + Backspace',
                  checks=('source-equals-translation',))
    assert not any(issue.rule == 'source-equals-translation' for issue in result.issues)


def test_source_equals_translation_allows_ctrl_shortcut():
    result = lint('Ctrl + V', 'Ctrl + V', checks=('source-equals-translation',))
    assert not any(issue.rule == 'source-equals-translation' for issue in result.issues)


def test_same_plural_forms_allow_invariant_swedish_objekt():
    result = LintResult()
    L10nLinter()._check_same_plurals(
        'test.po', 1, 'Object', 'Objects',
        {'msgstr[0]': '1 objekt', 'msgstr[1]': '2 objekt'}, result)
    assert not any(issue.rule == 'same-plurals' for issue in result.issues)


def test_punctuation_allows_note_colon_to_obs_exclamation():
    result = lint('Note: No files will be deleted.',
                  'Obs! Inga filer raderas.', checks=('punctuation-mismatch',))
    assert not any(issue.rule == 'punctuation-mismatch' for issue in result.issues)


def test_iso_dates_are_not_swedish_number_ranges():
    result = lint('Date', 'Gäller från 1970-01-01 till 2026-10-14.', checks='number-range-dash')
    assert not result.issues


def test_iso_encoding_identifier_is_not_a_swedish_number_range():
    result = lint('Encoding', 'ISO-8859-1', checks='number-range-dash')
    assert not result.issues


def test_ppd_reference_ranges_are_not_swedish_number_ranges():
    result = lint(
        '        REF: Pages 16-17, section 3.2.',
        '        REF: Sidor 16-17, avsnitt 3.2.',
        checks='number-range-dash',
    )
    assert not result.issues


def test_numeric_version_list_v_dot_one_two_is_not_decimal():
    result = lint(
        'Prepare SNMP v.1,2 or v3 credential first.',
        'Förbered först en SNMP v1-, v2- eller v3-inloggningsuppgift.',
        checks=('numeric-mismatch',),
    )
    assert not result.issues


def test_read_only_po_key_is_not_reported_as_missing_translation():
    text = ('msgid ""\nmsgstr "Language: sv\\n"\n\n'
            '#, read-only\n'
            'msgid "workflow.yml"\n'
            'msgstr ""\n')
    result = L10nLinter().lint_file('sv.po', text)
    assert result.entries_checked == 1
    assert 'missing-translation' not in [issue.rule for issue in result.issues]


def test_preserved_ipv4_last_octet_range_is_not_prose():
    result = lint(
        'Targets can be 192.168.1.0-32.',
        'Mål kan anges som 192.168.1.0-32.',
        checks='number-range-dash',
    )
    assert not result.issues


def test_ipv4_range_does_not_hide_unrelated_number_ranges():
    result = lint(
        'Use 192.168.1.0-32 for 11-12 scans.',
        'Använd 192.168.1.0-32 för 11-12 skanningar.',
        checks='number-range-dash',
    )
    assert [issue.rule for issue in result.issues] == ['number-range-dash']


def test_changed_ipv4_range_is_not_exempt_from_style_check():
    result = lint(
        'Use 192.168.1.0-32.',
        'Använd 192.168.1.0-33.',
        checks='number-range-dash',
    )
    assert [issue.rule for issue in result.issues] == ['number-range-dash']
