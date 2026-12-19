from l10n_lint import L10nLinter, TBXParser


def tbx(body):
    return f'''<?xml version="1.0" encoding="UTF-8"?>
<martif type="TBX" xml:lang="en"><text><body>{body}</body></text></martif>'''


def test_tbx_parser_reads_bilingual_terms_and_context():
    content = tbx('''<termEntry id="storage">
      <langSet xml:lang="en"><tig><term>Storage layout</term></tig></langSet>
      <langSet xml:lang="sv"><tig><term>Lagringslayout</term></tig></langSet>
    </termEntry>''')
    parser = TBXParser(content, 'sv.tbx')
    assert parser.entries == [{
        '_line': 1, '_context': 'storage', 'source': 'Storage layout',
        'translation': 'Lagringslayout', '_translations': ['Lagringslayout'], '_type': '',
    }]


def test_tbx_reports_empty_swedish_term_as_missing_translation():
    content = tbx('''<termEntry>
      <langSet xml:lang="en"><tig><term>Fedora Media Writer</term></tig></langSet>
      <langSet xml:lang="sv"><tig><term/></tig></langSet>
    </termEntry>''')
    result = L10nLinter().lint_file('sv.tbx', content)
    assert any(issue.rule == 'missing-translation' for issue in result.issues)


def test_tbx_symbolic_angle_marker_can_move_without_boundary_noise():
    content = tbx('''<termEntry>
      <langSet xml:lang="en"><tig><term>Fedora &lt;version&gt; Installation Guide</term></tig></langSet>
      <langSet xml:lang="sv"><tig><term>Installationsguide för Fedora &lt;version&gt;</term></tig></langSet>
    </termEntry>''')
    result = L10nLinter().lint_file('sv.tbx', content)
    assert not any(issue.rule == 'boundary-character-mismatch' for issue in result.issues)


def test_tbx_reports_malformed_xml_as_syntax_error():
    result = L10nLinter().lint_file('sv.tbx', '<martif><termEntry>')
    assert any(issue.rule == 'syntax-error' for issue in result.issues)


def test_tbx_accepts_namespaced_tbx_basic_terms():
    content = '''<tbx xmlns="urn:iso:std:iso:30042:ed-2" xml:lang="en"><text><body>
      <termEntry id="network"><langSec xml:lang="en"><termSec><term>Network</term></termSec></langSec>
      <langSec xml:lang="sv"><termSec><term>Nätverk</term></termSec></langSec></termEntry>
    </body></text></tbx>'''
    parser = TBXParser(content, 'sv.tbx')
    assert [(entry['source'], entry['translation']) for entry in parser.entries] == [('Network', 'Nätverk')]


def test_tbx_reference_comparison_uses_term_entry_identifier(tmp_path):
    reference = tmp_path / 'en.tbx'
    target = tmp_path / 'sv.tbx'
    reference.write_text(tbx('''<termEntry id="network">
      <langSet xml:lang="en"><tig><term>Network</term></tig></langSet>
      <langSet xml:lang="sv"><tig><term>Nätverk</term></tig></langSet>
    </termEntry><termEntry id="storage">
      <langSet xml:lang="en"><tig><term>Storage</term></tig></langSet>
      <langSet xml:lang="sv"><tig><term>Lagring</term></tig></langSet>
    </termEntry>'''), encoding='utf-8')
    target.write_text(tbx('''<termEntry id="network">
      <langSet xml:lang="en"><tig><term>Network</term></tig></langSet>
      <langSet xml:lang="sv"><tig><term>Nätverk</term></tig></langSet>
    </termEntry>'''), encoding='utf-8')
    result = L10nLinter({'reference': str(reference)}).lint_file(str(target))
    assert any(issue.rule == 'catalog-missing' for issue in result.issues)
