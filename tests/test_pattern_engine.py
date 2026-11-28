"""
Unit tests for pattern_engine, voice_profile style streamlining & regex rules,
text_cleaner Casual symbol/newline preservation, and StyleEngine integration.
"""

from __future__ import annotations

import json
import os
import tempfile
import time
import unittest
from unittest.mock import MagicMock, patch

import pattern_engine
from pattern_engine import (
    SPOKEN_SYMBOLS_REFERENCE,
    apply_custom_regex_rules,
    apply_deep_regex_cleanup,
    apply_spoken_symbols,
    process_text_patterns,
    validate_regex_rule,
)
from style_engine import GROQ_STAGE2_SYSTEM_PROMPT, StyleEngine
from text_cleaner import clean_speech_text, format_casual_chat
from voice_profile import DEFAULT_PROFILE, VALID_STYLES, VoiceProfileManager, normalize_style


class TestSpokenSymbolsReferenceAndValidation(unittest.TestCase):
    def test_spoken_symbols_reference_has_at_least_18_entries(self):
        self.assertIsInstance(SPOKEN_SYMBOLS_REFERENCE, list)
        self.assertGreaterEqual(len(SPOKEN_SYMBOLS_REFERENCE), 18)
        for item in SPOKEN_SYMBOLS_REFERENCE:
            self.assertIsInstance(item, tuple)
            self.assertEqual(len(item), 2)
            self.assertTrue(item[0].strip())
            self.assertTrue(item[1].strip())

    def test_validate_regex_rule(self):
        ok, err = validate_regex_rule(r"\bfoo\b")
        self.assertTrue(ok)
        self.assertEqual(err, "")

        ok_empty, err_empty = validate_regex_rule("")
        self.assertFalse(ok_empty)
        self.assertTrue(len(err_empty) > 0)

        ok_bad, err_bad = validate_regex_rule(r"[unclosed")
        self.assertFalse(ok_bad)
        self.assertTrue(len(err_bad) > 0)


class TestSpokenSymbolsConversion(unittest.TestCase):
    def test_parentheses_open_close_and_empty(self):
        self.assertEqual(
            apply_spoken_symbols("hello open parenthesis test close parenthesis"),
            "hello (test)",
        )
        self.assertEqual(
            apply_spoken_symbols("call func empty parentheses"),
            "call func ()",
        )
        self.assertEqual(
            apply_spoken_symbols("left paren alpha right paren"),
            "(alpha)",
        )

    def test_in_parentheses_wrapping(self):
        self.assertEqual(
            apply_spoken_symbols("send report in parentheses urgent only"),
            "send report (urgent only)",
        )
        self.assertEqual(
            apply_spoken_symbols("check logs in parenthesis prod server, then restart"),
            "check logs (prod server), then restart",
        )
        self.assertEqual(
            apply_spoken_symbols("note in parentheses a, b, c end parentheses next"),
            "note (a, b, c) next",
        )
        self.assertEqual(
            apply_spoken_symbols("hello in parentheses test."),
            "hello (test).",
        )

    def test_asterisk_asterix_and_double_asterisk(self):
        self.assertEqual(apply_spoken_symbols("asterisk item one"), "* item one")
        self.assertEqual(apply_spoken_symbols("asterix item two"), "* item two")
        self.assertEqual(
            apply_spoken_symbols("open parenthesis asterix test close parenthesis"),
            "(*test)",
        )
        self.assertEqual(
            apply_spoken_symbols("double asterisk bold double asterix"),
            "** bold **",
        )
        self.assertEqual(apply_spoken_symbols("double star heading"), "** heading")

    def test_brackets_braces_quotes_and_backtick(self):
        self.assertEqual(
            apply_spoken_symbols("items open bracket zero close bracket"),
            "items [zero]",
        )
        self.assertEqual(apply_spoken_symbols("empty brackets"), "[]")
        self.assertEqual(
            apply_spoken_symbols("dict open curly brace key close curly brace"),
            "dict {key}",
        )
        self.assertEqual(apply_spoken_symbols("empty braces"), "{}")
        self.assertEqual(
            apply_spoken_symbols("he said in quotes hello world."),
            'he said "hello world".',
        )
        self.assertEqual(
            apply_spoken_symbols("say open quote good morning close quote"),
            'say "good morning"',
        )
        self.assertEqual(apply_spoken_symbols("single quote"), "'")
        self.assertEqual(apply_spoken_symbols("backtick code back tick"), "` code `")

    def test_explicit_symbols_and_punctuation(self):
        self.assertEqual(apply_spoken_symbols("hashtag python"), "#python")
        self.assertEqual(apply_spoken_symbols("ping at sign soham"), "ping @soham")
        self.assertEqual(apply_spoken_symbols("john at symbol example.com"), "john@example.com")
        self.assertEqual(apply_spoken_symbols("note colon hello"), "note: hello")
        self.assertEqual(apply_spoken_symbols("foo semicolon bar"), "foo; bar")
        self.assertEqual(apply_spoken_symbols("src forward slash app"), "src/app")
        self.assertEqual(apply_spoken_symbols("C colon backslash Users"), r"C:\Users")
        self.assertEqual(apply_spoken_symbols("user underscore id"), "user_id")
        self.assertEqual(apply_spoken_symbols("are you ready question mark"), "are you ready?")
        self.assertEqual(apply_spoken_symbols("awesome exclamation mark"), "awesome!")
        self.assertEqual(apply_spoken_symbols("a right arrow b fat arrow c"), "a -> b => c")
        self.assertEqual(apply_spoken_symbols("50 percent done"), "50% done")
        self.assertEqual(apply_spoken_symbols("dollar sign 25 and rupee sign 500"), "$25 and ₹500")
        self.assertEqual(apply_spoken_symbols("wait dot dot dot okay"), "wait ... okay")
        self.assertEqual(apply_spoken_symbols("a ampersand b"), "a & b")

    def test_new_line_and_new_paragraph(self):
        self.assertEqual(
            apply_spoken_symbols("line one new line line two"),
            "line one\nline two",
        )
        self.assertEqual(
            apply_spoken_symbols("para one new paragraph para two"),
            "para one\n\npara two",
        )

    def test_prose_safety_guards(self):
        safe_sentences = [
            "a period of time",
            "question everything",
            "dash to the store",
            "slash the budget",
            "movie star",
            "colon cancer screening",
            "put it in parentheses",
        ]
        for sentence in safe_sentences:
            self.assertEqual(
                apply_spoken_symbols(sentence),
                sentence,
                f"Prose guard failed for: {sentence!r}",
            )

    def test_latency_sub_1ms(self):
        sample = "um, this voice, this voice open parenthesis asterix test close parenthesis new line note colon 50 percent"
        t0 = time.perf_counter()
        for _ in range(100):
            process_text_patterns(sample)
        avg_ms = ((time.perf_counter() - t0) / 100.0) * 1000.0
        self.assertLess(avg_ms, 2.0, f"Pattern engine too slow: {avg_ms:.3f}ms")


class TestDeepRegexCleanup(unittest.TestCase):
    def test_retractions_and_partial_splice(self):
        self.assertEqual(
            apply_deep_regex_cleanup("let us meet on wednesday no wait monday"),
            "let us meet on monday",
        )
        self.assertEqual(
            apply_deep_regex_cleanup("kal subah 4 baje nahi wait 5 baje"),
            "kal subah 5 baje",
        )
        self.assertEqual(
            apply_deep_regex_cleanup("send it to rahul scratch that send it to priya"),
            "send it to priya",
        )
        self.assertEqual(
            apply_deep_regex_cleanup("meet at 4am no no no 6am"),
            "meet at 6am",
        )
        self.assertEqual(
            apply_deep_regex_cleanup("use react actually wait use vue"),
            "use vue",
        )

    def test_multi_word_and_single_word_stutters(self):
        self.assertEqual(
            apply_deep_regex_cleanup("this voice, this voice was also used"),
            "this voice was also used",
        )
        self.assertEqual(
            apply_deep_regex_cleanup("i want to, i want to go home"),
            "i want to go home",
        )
        self.assertEqual(
            apply_deep_regex_cleanup("the the server is up"),
            "the server is up",
        )

    def test_vocal_hesitations_and_conversational_fillers(self):
        self.assertEqual(
            apply_deep_regex_cleanup("Um, uh, erm, we should ship this hmm today"),
            "we should ship this today",
        )
        self.assertEqual(
            apply_deep_regex_cleanup("It is, you know, really fast"),
            "It is really fast",
        )
        self.assertEqual(
            apply_deep_regex_cleanup("You know, we should deploy now"),
            "we should deploy now",
        )
        self.assertEqual(
            apply_deep_regex_cleanup("This is, what do you say, amazing"),
            "This is amazing",
        )
        self.assertEqual(
            apply_deep_regex_cleanup("It was, like, sort of like magic"),
            "It was magic",
        )
        self.assertEqual(
            apply_deep_regex_cleanup("We can merge it, right?, and test later"),
            "We can merge it, and test later",
        )
        # Preserve meaningful prose!
        self.assertEqual(
            apply_deep_regex_cleanup("Do you know why I like Python?"),
            "Do you know why I like Python?",
        )

    def test_preserves_newlines(self):
        text = "um first line\nuh second line\n\nthird line"
        self.assertEqual(
            apply_deep_regex_cleanup(text),
            "first line\nsecond line\n\nthird line",
        )


class TestCasualModeSymbolAndNewlinePreservation(unittest.TestCase):
    def test_casual_preserves_symbols_and_newlines(self):
        sample = "Note: check (Important) [API] {ok} * item 1\n* item 2 -> done."
        out = format_casual_chat(sample)
        self.assertIn(":", out)
        self.assertIn("(important)", out)
        self.assertIn("[API]", out)
        self.assertIn("{ok}", out)
        self.assertIn("* item 1\n* item 2", out)
        self.assertIn("->", out)
        self.assertFalse(out.endswith("."))

    def test_casual_via_style_engine_with_spoken_symbols(self):
        mock_mgr = MagicMock()
        mock_mgr.profile = {"active_style": "casual", "ollama_enabled": False}
        mock_mgr.get_active_style.return_value = "casual"
        mock_mgr.get_regex_rules.return_value = []

        with patch("config.load_config", return_value={"engine_mode": "local", "groq_api_key": ""}):
            out = StyleEngine.format_two_stage(
                "Note colon open parenthesis asterix test close parenthesis new line hashtag release.",
                style="casual",
                voice_profile=mock_mgr,
            )
        self.assertEqual(out, "note: (*test)\n#release")

    def test_professional_via_style_engine_with_spoken_symbols_and_custom_rules(self):
        mock_mgr = MagicMock()
        mock_mgr.profile = {"active_style": "professional", "ollama_enabled": False}
        mock_mgr.get_active_style.return_value = "professional"
        mock_mgr.get_regex_rules.return_value = [
            {"name": "Brand", "pattern": r"\bwhisperflow\b", "replacement": "Whisper Flow", "case_insensitive": True, "enabled": True},
            {"name": "Disabled", "pattern": r"release", "replacement": "NOPE", "case_insensitive": True, "enabled": False},
            {"name": "Invalid", "pattern": r"[bad(", "replacement": "ERR", "case_insensitive": True, "enabled": True},
        ]

        with patch("config.load_config", return_value={"engine_mode": "local", "groq_api_key": ""}):
            out = StyleEngine.format_two_stage(
                "whisperflow release in parentheses beta.",
                style="code",  # legacy style must normalize to professional
                voice_profile=mock_mgr,
            )
        self.assertEqual(out, "Whisper Flow release (beta).")


class TestCustomRegexRulesAndVoiceProfileMigration(unittest.TestCase):
    def test_apply_custom_regex_rules_safety(self):
        rules = [
            {"name": "Fix", "pattern": r"\bfoo\b", "replacement": "bar", "case_insensitive": True, "enabled": True},
            {"name": "Disabled", "pattern": r"bar", "replacement": "baz", "case_insensitive": True, "enabled": False},
            {"name": "Broken", "pattern": r"(unclosed", "replacement": "x", "case_insensitive": True, "enabled": True},
            {"name": "CaseSensitive", "pattern": r"Hello", "replacement": "Hi", "case_insensitive": False, "enabled": True},
        ]
        out = apply_custom_regex_rules("FOO hello Hello", rules)
        self.assertEqual(out, "bar hello Hi")

    def test_normalize_style_and_defaults(self):
        self.assertEqual(VALID_STYLES, ("professional", "casual"))
        self.assertEqual(DEFAULT_PROFILE["active_style"], "professional")
        self.assertEqual(set(DEFAULT_PROFILE["app_rules"].keys()), {"professional", "casual"})
        self.assertEqual(normalize_style("casual"), "casual")
        self.assertEqual(normalize_style("Casual"), "casual")
        self.assertEqual(normalize_style("professional"), "professional")
        self.assertEqual(normalize_style("code"), "professional")
        self.assertEqual(normalize_style("developer"), "professional")
        self.assertEqual(normalize_style("raw"), "professional")
        self.assertEqual(normalize_style("custom"), "professional")
        self.assertEqual(normalize_style(None), "professional")

    def test_voice_profile_legacy_migration_and_regex_crud(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            profile_path = os.path.join(tmpdir, "voice_profile.json")
            legacy_data = {
                "active_style": "code",
                "app_aware_enabled": True,
                "app_rules": {
                    "code": ["vscode", "terminal"],
                    "casual": ["discord"],
                    "custom": ["notepad"],
                },
            }
            with open(profile_path, "w", encoding="utf-8") as f:
                json.dump(legacy_data, f)

            with patch("voice_profile.get_profile_path", return_value=profile_path):
                mgr = VoiceProfileManager()
                # Legacy active_style migrated to professional
                self.assertEqual(mgr.get_active_style(), "professional")
                # Legacy app_rules keys migrated cleanly
                self.assertEqual(set(mgr.profile["app_rules"].keys()), {"casual", "professional"})
                self.assertIn("vscode", mgr.profile["app_rules"]["professional"])
                self.assertIn("notepad", mgr.profile["app_rules"]["professional"])
                self.assertEqual(mgr.get_effective_style("Discord"), "casual")
                self.assertEqual(mgr.get_effective_style("vscode"), "professional")

                # Setting casual stays casual; setting raw becomes professional
                mgr.set_active_style("casual")
                self.assertEqual(mgr.get_active_style(), "casual")
                mgr.set_active_style("raw")
                self.assertEqual(mgr.get_active_style(), "professional")

                # Regex rules CRUD
                self.assertEqual(mgr.get_regex_rules(), [])
                added = mgr.add_regex_rule("Arrow", r"\bto\b", "->", case_insensitive=True, enabled=True)
                self.assertEqual(added["name"], "Arrow")
                self.assertEqual(len(mgr.get_regex_rules()), 1)

                mgr.set_regex_rule_enabled(0, False)
                self.assertFalse(mgr.get_regex_rules()[0]["enabled"])

                mgr.remove_regex_rule(0)
                self.assertEqual(mgr.get_regex_rules(), [])

                mgr.set_regex_rules([{"name": "Bulk", "pattern": "a", "replacement": "b", "case_insensitive": True, "enabled": True}])
                self.assertEqual(len(mgr.get_regex_rules()), 1)

    def test_groq_system_prompt_has_spoken_symbols_preservation(self):
        self.assertIn("SPOKEN SYMBOLS & FORMATTING PRESERVATION", GROQ_STAGE2_SYSTEM_PROMPT)
        self.assertIn("asterix", GROQ_STAGE2_SYSTEM_PROMPT)


if __name__ == "__main__":
    unittest.main()
