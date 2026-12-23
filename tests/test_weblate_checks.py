#!/usr/bin/env python3
"""
Tests for Weblate-inspired quality checks added in v1.19.0.
"""

import sys
import os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from l10n_lint import L10nLinter, LintResult, Severity

def check_cases(check_method, test_cases, expected_rule):
    """Helper to test a check method with multiple test cases."""
    linter = L10nLinter()
    
    for i, (source, translation, should_trigger) in enumerate(test_cases):
        result = LintResult()
        check_method(linter, 'test.po', i+1, source, translation, result)
        
        issues = [issue for issue in result.issues if issue.rule == expected_rule]
        if should_trigger and not issues:
            print(f"❌ FAIL: {expected_rule} should trigger for: {repr(source)} -> {repr(translation)}")
            raise AssertionError("Lint check returned unexpected results")
        elif not should_trigger and issues:
            print(f"❌ FAIL: {expected_rule} should NOT trigger for: {repr(source)} -> {repr(translation)}")
            raise AssertionError("Lint check returned unexpected results")
        elif should_trigger:
            print(f"✅ PASS: {expected_rule} correctly triggered for: {repr(source)} -> {repr(translation)}")
        else:
            print(f"✅ PASS: {expected_rule} correctly did not trigger for: {repr(source)} -> {repr(translation)}")
    
    return None

def test_zero_width_space():
    """Test zero-width space detection."""
    test_cases = [
        # (source, translation, should_trigger)
        ("Normal text", "Normal text med\u200Bosynligt tecken", True),  # Zero-width space
        ("Text", "Text med\u200E\u200FLTR/RTL marks", True),  # LTR/RTL marks  
        ("Test", "\uFEFFText med BOM", True),  # BOM
        ("Normal text", "Normal text", False),  # No zero-width chars
        ("Text\u200B", "Text\u200B", False),  # Both have same zero-width char
    ]
    
    return check_cases(L10nLinter._check_zero_width_space, test_cases, "zero-width-space")

def test_end_stop_mismatch():
    """Test end stop mismatch detection."""
    test_cases = [
        # (source, translation, should_trigger)
        ("Save the document.", "Spara dokumentet", True),  # Missing period
        ("Close window", "Stäng fönster.", True),  # Extra period
        ("Are you sure?", "Är du säker.", True),  # Punctuation kind differs
        ("Stop!", "Stopp?", True),  # Exclamation and question differ
        ("Name:", "Namn", True),  # Missing colon
        ("Name", "Namn;", True),  # Extra semicolon
        ("A,", "En", True),  # Missing comma at a clause boundary
        ("OK.", "OK", False),  # Conventional short confirmation
        ("Contact Mr. Johnson for details.", "Kontakta herr Johnson för detaljer", True),  # Internal abbreviation does not exempt final stop
        ("Dr.", "Doktor", False),  # Terminal abbreviation expanded in translation
        ("See Mr. Johnson.", "Se herr Johnson", True),  # Earlier abbreviation must not hide a missing stop
        ("Use &apos;", "Använd ’", False),  # Entity semicolon is not terminal punctuation
        ("Loading...", "Laddar…", False),  # Ellipsis mapping allowed
        ("Loading…", "Laddar...", False),  # Reverse ellipsis mapping allowed
        ("Wait...", "Vänta.", True),  # Ellipsis is not a full stop
        ("Login", "Inloggn.", False),  # Swedish fixed-width column abbreviation
        ("Save file.", "Spara fil.", False),  # Both have period
        ("Do you want to delete this shortcut？", "Vill du ta bort den här genvägen?", False),  # Fullwidth source question mark
    ]
    
    return check_cases(L10nLinter._check_end_stop_mismatch, test_cases, "end-stop-mismatch")

def test_ellipsis():
    """Test ellipsis style check."""
    test_cases = [
        # (source, translation, should_trigger)
        ("Please wait", "Vänta...", True),  # Three dots should be ellipsis
        ("Loading...", "Laddar...", False),  # Preserve source ASCII ellipsis
        ("Loading", "Laddar…", False),  # Already ellipsis
        ("Normal text", "Normal text", False),  # No ellipsis
    ]
    
    return check_cases(L10nLinter._check_ellipsis, test_cases, "ellipsis")

def test_xml_tags_mismatch():
    """Test XML/HTML tags mismatch detection."""
    test_cases = [
        # (source, translation, should_trigger)
        ("This is <b>bold</b> text", "Detta är <b>fet text", True),  # Missing closing tag
        ("Simple text", "Enkel <b>text</b>", True),  # Extra tags
        ("<b>Bold</b> and <i>italic</i>", "<b>Fet</b> och <i>kursiv</i>", False),  # Perfect match
        ("%*s<not executed on terminal>", "%*s<kördes inte i terminal>", False),  # Visible terminal label
        ("Text with <B>bold</B>", "Text med <b>fet</b>", True),  # Case mismatch
    ]
    
    return check_cases(L10nLinter._check_xml_tags_mismatch, test_cases, "xml-tags-mismatch")

def test_duplicate_words():
    """Test enhanced duplicate word detection."""
    test_cases = [
        # (source, translation, should_trigger)
        ("Single word", "samma samma samma ord", True),  # Triple words (always bad)
        ("The message", "ett ett meddelande", True),  # Regular duplicates
        ("Preposition test", "text med i i början", False),  # Swedish exception
        ("Another preposition", "text med på på slutet", False),  # Swedish exception
        ("COUGH COUGH COUGH COUGH", "HOST HOST HOST HOST", False),  # Source sound effect
        ("La la la, la la la", "La la la, la la la", False),  # Punctuated source song
        ("Sure we are. We have to be.", "Visst är vi det. Det måste vi vara.", False),  # Sentence boundary
        ("Normal text", "normal text", False),  # No duplicates
        ("%d x %d mm", "%d × %d mm", False),  # Format placeholders are not words
        ("Quoted value", "&quot;värde&quot;", False),  # HTML entities are not words
    ]
    
    return check_cases(L10nLinter._check_duplicate_words, test_cases, "duplicate-words")

def test_punctuation_mismatch():
    """Test punctuation mismatch detection."""
    test_cases = [
        # (source, translation, should_trigger)
        ("Select option:", "Välj alternativ", True),  # Missing colon
        ("Error!", "Fel", True),  # Missing exclamation
        ("Are you sure?", "Är du säker", True),  # Missing question mark
        ("First; second", "Första, andra", False),  # Internal semicolon may be localized
        ("First;", "Först", True),  # Missing ending semicolon
        ("Normal text", "Normal text", False),  # No punctuation
        ("Do you want to delete this shortcut？", "Vill du ta bort den här genvägen?", False),  # Fullwidth source question mark
    ]
    
    return check_cases(L10nLinter._check_punctuation_mismatch, test_cases, "punctuation-mismatch")

def test_url_preservation():
    """Test URL preservation check."""
    test_cases = [
        # (source, translation, should_trigger)
        ("Visit https://example.com for info", "Besök vår webbplats för info", True),  # Missing URL
        ("Download from https://original.com/file", "Ladda ner från https://different.com/file", True),  # Changed URL  
        ("Visit https://example.com", "Besök https://example.com", False),  # URL preserved
        ("Visit https://example.com.", "Besök https://example.com.", False),  # Sentence punctuation is not URL content
        ('Open "https://vault.passky.org"', 'Öppna ”https://vault.passky.org”', False),  # Swedish quotation marks are not URL content
        ('Use https://, http://, or androidapp://', 'Använd https://, http:// eller androidapp://', False),  # Bare protocols are preserved
        ("No URLs here", "Inga URLer här", False),  # No URLs
    ]
    
    return check_cases(L10nLinter._check_url_preservation, test_cases, "url-preservation")

def test_escaped_newline_count():
    """Test escaped newline count check."""
    test_cases = [
        # (source, translation, should_trigger)
        ("line1\\nline2\\nline3", "rad1\\nrad2", True),  # Different counts
        ("no newlines", "inga radbrytningar\\nmen här", True),  # Added newlines
        ("line1\\nline2", "rad1\\nrad2", False),  # Same counts
        ("no escapes", "inga escapes", False),  # No newlines
    ]
    
    return check_cases(L10nLinter._check_escaped_newline_count, test_cases, "escaped-newline-count")

def test_max_length_ratio():
    """Test max length ratio check."""
    test_cases = [
        # (source, translation, should_trigger)
        ("Short text", "Detta är en mycket lång svensk översättning som är mer än tre gånger längre än källtexten", True),  # Too long
        ("Hi", "Hej då kompis", False),  # Short source ignored
        ("Reasonable length source", "Rimlig längd på måltext", False),  # Good ratio
    ]
    
    return check_cases(L10nLinter._check_max_length_ratio, test_cases, "max-length-ratio")

def test_same_plurals():
    """Test same plurals check."""
    linter = L10nLinter()
    
    # Test case 1: Different source plurals, same translation plurals (should trigger)
    entry1 = {
        'msgstr[0]': 'Fil',
        'msgstr[1]': 'Fil'
    }
    result1 = LintResult()
    linter._check_same_plurals('test.po', 1, 'File', 'Files', entry1, result1)
    
    if not any(issue.rule == 'same-plurals' for issue in result1.issues):
        print("❌ FAIL: same-plurals should trigger when source plurals differ but translation plurals are identical")
        raise AssertionError("Lint check returned unexpected results")
    else:
        print("✅ PASS: same-plurals correctly triggered for different source, same translation")
    
    # Test case 2: Swedish "byte" has the same singular and plural form.
    entry_byte = {
        'msgstr[0]': '%d byte',
        'msgstr[1]': '%d byte'
    }
    result_byte = LintResult()
    linter._check_same_plurals('test.po', 2, '%d byte', '%d bytes', entry_byte, result_byte)
    if any(issue.rule == 'same-plurals' for issue in result_byte.issues):
        print("❌ FAIL: same-plurals should allow Swedish byte")
        raise AssertionError("Lint check returned unexpected results")

    # Test case 3: Same source plurals, same translation plurals (should NOT trigger)
    entry2 = {
        'msgstr[0]': 'Får', 
        'msgstr[1]': 'Får'
    }
    result2 = LintResult()
    linter._check_same_plurals('test.po', 2, 'Sheep', 'Sheep', entry2, result2)
    
    if any(issue.rule == 'same-plurals' for issue in result2.issues):
        print("❌ FAIL: same-plurals should NOT trigger when both source and translation plurals are identical")
        raise AssertionError("Lint check returned unexpected results")
    else:
        print("✅ PASS: same-plurals correctly did not trigger for same source, same translation")
    
    return None

def run_all_tests():
    """Run all tests and report results."""
    print("🧪 Testing Weblate-inspired quality checks\n")
    
    tests = [
        ("Zero-width space detection", test_zero_width_space),
        ("End stop mismatch detection", test_end_stop_mismatch),
        ("Ellipsis style check", test_ellipsis),
        ("XML tags mismatch detection", test_xml_tags_mismatch),
        ("Duplicate words detection", test_duplicate_words),
        ("Punctuation mismatch detection", test_punctuation_mismatch),
        ("URL preservation check", test_url_preservation),
        ("Escaped newline count check", test_escaped_newline_count),
        ("Max length ratio check", test_max_length_ratio),
        ("Same plurals check", test_same_plurals),
    ]
    
    passed = 0
    total = len(tests)
    
    for test_name, test_func in tests:
        print(f"\n📋 {test_name}:")
        try:
            test_func()
            passed += 1
            print(f"   ✅ PASSED\n")
        except AssertionError:
            print(f"   ❌ FAILED\n")
    
    print(f"🏁 Results: {passed}/{total} tests passed")
    return passed == total

if __name__ == '__main__':
    success = run_all_tests()
    sys.exit(0 if success else 1)


def test_protected_markup_content():
    """Command and filename tags keep their literal content."""
    test_cases = [
        ("Run <command>make check</command>.", "Kör <command>make check</command>.", False),
        ("Use <filename>postgis.sql</filename>.", "Använd <filename>postgis.sq</filename>l.", True),
        ("Call <code>ST_Foo(1)</code>.", "Anropa <code>ST_Foo(1).</code>", True),
        ("Use <function>ST_Buffer</function> with <varname>radius</varname>.",
         "Använd <function>ST_Buf</function> med <varname>radie</varname>.", True),
        ("Set <varname>work_mem</varname>.", "Ange <varname>arbetsminne</varname>.", True),
        ("Open <varname>Control Panel\\System</varname>.",
         "Öppna <varname>Kontrollpanelen\\System</varname>.", False),
        ("If <varname>torast</varname> is NULL, use <varname>fromband</varname>.",
         "Använd <varname>fromband</varname> om <varname>torast</varname> är NULL.", False),
    ]
    return check_cases(
        L10nLinter._check_protected_markup_content,
        test_cases,
        "protected-markup-content",
    )
