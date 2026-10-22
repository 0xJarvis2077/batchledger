"""Safe pattern automata support useful validation without backtracking."""

import unittest
import itertools
import re

from batchledger.errors import ValidationError
from batchledger.quality.pattern import Pattern


class PatternTests(unittest.TestCase):
    def test_literals_and_fullmatch(self):
        pattern = Pattern("abc")
        self.assertTrue(pattern.fullmatch("abc"))
        for value in ("", "ab", "abcd", "xabc"):
            self.assertFalse(pattern.fullmatch(value))

    def test_optional_and_unbounded_repetition(self):
        for source, valid, invalid in (
            ("ab?c", ["ac", "abc"], ["abbc"]),
            ("ab*c", ["ac", "abc", "abbbc"], ["ab"]),
            ("ab+c", ["abc", "abbbc"], ["ac"]),
        ):
            pattern = Pattern(source)
            for value in valid:
                self.assertTrue(pattern.fullmatch(value), (source, value))
            for value in invalid:
                self.assertFalse(pattern.fullmatch(value), (source, value))

    def test_bounded_repetition(self):
        pattern = Pattern("x{2,4}")
        for length in range(7):
            self.assertEqual(pattern.fullmatch("x" * length), 2 <= length <= 4)
        self.assertTrue(Pattern("x{0}").fullmatch(""))

    def test_classes_ranges_and_negation(self):
        self.assertTrue(Pattern("[A-C0-9_-]+").fullmatch("AB_09-"))
        self.assertFalse(Pattern("[A-C0-9_-]+").fullmatch("D"))
        self.assertTrue(Pattern("[^0-9]+").fullmatch("abc"))
        self.assertFalse(Pattern("[^0-9]+").fullmatch("a1"))

    def test_escapes_inside_and_outside_class(self):
        self.assertTrue(Pattern(r"\d+\s\w+").fullmatch("１２ name_1"))
        self.assertTrue(Pattern(r"[\d_]+").fullmatch("1_2"))
        self.assertTrue(Pattern(r"a\+b\$\.").fullmatch("a+b$."))
        self.assertTrue(Pattern(r"[a\-]+").fullmatch("a-a"))
        self.assertTrue(Pattern(r"\t\n\r").fullmatch("\t\n\r"))

    def test_anchors_and_dot_semantics(self):
        self.assertTrue(Pattern("^abc$").fullmatch("abc"))
        self.assertTrue(Pattern("^$").fullmatch(""))
        self.assertTrue(Pattern("a.c").fullmatch("abc"))
        self.assertFalse(Pattern("a.c").fullmatch("a\nc"))
        self.assertTrue(Pattern(r"a\$").fullmatch("a$"))

    def test_case_insensitive_literals_and_ranges(self):
        self.assertTrue(Pattern("[A-Z]+", True).fullmatch("Abc"))
        self.assertTrue(Pattern("hello", True).fullmatch("HELLO"))
        self.assertFalse(Pattern("[A-Z]+").fullmatch("abc"))

    def test_empty_and_malformed_patterns_rejected(self):
        malformed = [
            "",
            "[",
            "[]",
            "[^]",
            "[z-a]",
            r"[a-\d]",
            "a{",
            "a{1,}",
            "a{2,1}",
            "a{65}",
            "a{1,2,3}",
            "a{q}",
            "a??",
            "a**",
            "a+?",
            "a{2}?",
            "\\",
            r"\1",
            r"\b",
            "(a)",
            "a|b",
            "a^b",
            "a$b",
            "]",
            "a" * 257,
        ]
        for source in malformed:
            with self.subTest(source=source), self.assertRaises(ValidationError):
                Pattern(source)

    def test_state_limit_is_enforced_before_matching(self):
        with self.assertRaisesRegex(ValidationError, "2048"):
            Pattern("a{64}" * 33)

    def test_adjacent_stars_have_bounded_state_growth(self):
        pattern = Pattern("a*" * 60 + "b")
        self.assertFalse(pattern.fullmatch("a" * 500))
        self.assertTrue(pattern.fullmatch("a" * 500 + "b"))

    def test_shared_prefix_ambiguity_does_not_lose_match(self):
        self.assertTrue(Pattern("a*a").fullmatch("a"))
        self.assertTrue(Pattern("a?a").fullmatch("a"))
        self.assertTrue(Pattern("a{0,3}ab*").fullmatch("aabbb"))

    def test_adjacent_repetitions_preserve_order(self):
        self.assertTrue(Pattern("a*b*").fullmatch("aaabbb"))
        self.assertFalse(Pattern("a*b*").fullmatch("ba"))
        self.assertFalse(Pattern("a+b+").fullmatch("abab"))

    def test_supported_subset_agrees_with_reference_for_short_strings(self):
        patterns = [
            "a*b*",
            "a?b+a",
            "[ab]{0,3}a",
            "[^a]*a?",
            "a.*b",
            "[a-c]+[0-2]?",
            r"\d{1,2}a*",
            "^a{0}b?$",
        ]
        values = [
            "".join(chars)
            for size in range(5)
            for chars in itertools.product("ab12", repeat=size)
        ]
        for source in patterns:
            compiled = Pattern(source)
            for value in values:
                self.assertEqual(
                    compiled.fullmatch(value),
                    re.fullmatch(source, value) is not None,
                    (source, value),
                )


class UnicodeExpansionRegressionTests(unittest.TestCase):
    def test_case_expansion_cannot_satisfy_one_character_range(self):
        pattern = Pattern("[A-Z]{2}", ignore_case=True)
        self.assertTrue(pattern.fullmatch("aZ"))
        self.assertFalse(pattern.fullmatch("ßﬀ"))
        self.assertFalse(pattern.fullmatch("İA"))
