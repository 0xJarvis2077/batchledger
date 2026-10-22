"""A bounded-state full-match pattern language without backtracking."""

from dataclasses import dataclass

from batchledger.errors import ValidationError


@dataclass(frozen=True)
class Atom:
    """One character predicate in a nondeterministic finite automaton."""

    literals: frozenset[str] = frozenset()
    ranges: tuple[tuple[str, str], ...] = ()
    classes: tuple[str, ...] = ()
    negate: bool = False
    dot: bool = False
    ignore_case: bool = False

    def matches(self, char: str) -> bool:
        if self.dot:
            return char != "\n"
        variants = {char}
        if self.ignore_case:
            variants |= {
                value for value in (char.lower(), char.upper()) if len(value) == 1
            }
        hit = any(item in self.literals for item in variants)
        hit = hit or any(
            lo <= item <= hi for item in variants for lo, hi in self.ranges
        )
        for name in self.classes:
            if name == "d":
                hit = hit or char.isdecimal()
            elif name == "w":
                hit = hit or char.isalnum() or char == "_"
            elif name == "s":
                hit = hit or char.isspace()
        return not hit if self.negate else hit


class Pattern:
    r"""Compile a safe regex subset into a finite automaton.

    Syntax: literal, dot, escaped punctuation, \d/\w/\s, character classes,
    optional leading ^ and trailing $, and ?, *, +, {n}, {n,m}. Groups,
    alternation, assertions, backreferences and lazy quantifiers are unsupported.
    Matching is bounded by input length times the number of compiled states.
    """

    def __init__(self, pattern: str, ignore_case: bool = False):
        if not isinstance(pattern, str) or not pattern or len(pattern) > 256:
            raise ValidationError("Pattern must contain 1..256 characters")
        if type(ignore_case) is not bool:
            raise ValidationError("ignore_case must be boolean")
        self.transitions: list[list[tuple[Atom, int]]] = [[]]
        self.epsilon: list[set[int]] = [set()]
        self.ignore_case = ignore_case
        source = pattern[1:] if pattern.startswith("^") else pattern
        # A final escaped dollar remains a literal; anchors only delimit a whole
        # input match and are never interpreted as a multiline option.
        if source.endswith("$"):
            slashes = len(source[:-1]) - len(source[:-1].rstrip("\\"))
            if slashes % 2 == 0:
                source = source[:-1]
        position = 0
        state = 0
        while position < len(source):
            atom, position = self._atom(source, position)
            minimum, maximum, position = self._repeat(source, position)
            for _ in range(minimum):
                following = self._state()
                self.transitions[state].append((atom, following))
                state = following
            if maximum is None:
                self.transitions[state].append((atom, state))
                following = self._state()
                self.epsilon[state].add(following)
                state = following
            else:
                for _ in range(maximum - minimum):
                    following = self._state()
                    self.epsilon[state].add(following)
                    self.transitions[state].append((atom, following))
                    state = following
        self.accept = state
        self.initial = self._closure({0})

    def _state(self) -> int:
        if len(self.transitions) >= 2048:
            raise ValidationError("Pattern exceeds 2048 compiled states")
        self.transitions.append([])
        self.epsilon.append(set())
        return len(self.transitions) - 1

    def _escape(self, source: str, pos: int) -> tuple[str, bool, int]:
        if pos >= len(source):
            raise ValidationError("Dangling pattern escape")
        char = source[pos]
        if char in "dws":
            return char, True, pos + 1
        if char.isalnum():
            escapes = {"t": "\t", "r": "\r", "n": "\n"}
            if char not in escapes:
                raise ValidationError(f"Unsupported pattern escape: \\{char}")
            return escapes[char], False, pos + 1
        return char, False, pos + 1

    def _atom(self, source: str, pos: int) -> tuple[Atom, int]:
        char = source[pos]
        if char == "[":
            return self._class(source, pos + 1)
        if char == "\\":
            value, is_class, end = self._escape(source, pos + 1)
            if is_class:
                return Atom(classes=(value,), ignore_case=self.ignore_case), end
            return Atom(literals=frozenset({value}), ignore_case=self.ignore_case), end
        if char == ".":
            return Atom(dot=True), pos + 1
        if char in "()|*+?{}^$]":
            raise ValidationError(f"Unsupported or misplaced pattern syntax: {char}")
        return Atom(literals=frozenset({char}), ignore_case=self.ignore_case), pos + 1

    def _class(self, source: str, pos: int) -> tuple[Atom, int]:
        negate = pos < len(source) and source[pos] == "^"
        if negate:
            pos += 1
        literals: set[str] = set()
        ranges: list[tuple[str, str]] = []
        classes: list[str] = []
        while pos < len(source) and source[pos] != "]":
            char = source[pos]
            pos += 1
            is_class = False
            if char == "\\":
                char, is_class, pos = self._escape(source, pos)
            if is_class:
                classes.append(char)
                continue
            if pos + 1 < len(source) and source[pos] == "-" and source[pos + 1] != "]":
                pos += 1
                end = source[pos]
                pos += 1
                end_class = False
                if end == "\\":
                    end, end_class, pos = self._escape(source, pos)
                if end_class or ord(char) > ord(end):
                    raise ValidationError("Invalid character-class range")
                ranges.append((char, end))
            else:
                literals.add(char)
        if pos == len(source) or not (literals or ranges or classes):
            raise ValidationError("Unclosed or empty character class")
        return Atom(
            frozenset(literals),
            tuple(ranges),
            tuple(classes),
            negate,
            ignore_case=self.ignore_case,
        ), pos + 1

    def _repeat(self, source: str, pos: int) -> tuple[int, int | None, int]:
        if pos == len(source):
            return 1, 1, pos
        quantifier = source[pos]
        if quantifier == "?":
            return 0, 1, pos + 1
        if quantifier == "*":
            return 0, None, pos + 1
        if quantifier == "+":
            return 1, None, pos + 1
        if quantifier != "{":
            return 1, 1, pos
        end = source.find("}", pos + 1)
        if end == -1:
            raise ValidationError("Unclosed repetition")
        bounds = source[pos + 1 : end].split(",")
        if len(bounds) not in (1, 2) or any(
            not x.isascii() or not x.isdigit() for x in bounds
        ):
            raise ValidationError("Repetition needs {n} or {n,m}")
        minimum = int(bounds[0])
        maximum = int(bounds[-1])
        if minimum > maximum or maximum > 64:
            raise ValidationError("Repetition requires 0 <= min <= max <= 64")
        return minimum, maximum, end + 1

    def _closure(self, states: set[int]) -> set[int]:
        result = set(states)
        pending = list(states)
        while pending:
            for following in self.epsilon[pending.pop()]:
                if following not in result:
                    result.add(following)
                    pending.append(following)
        return result

    def fullmatch(self, value: str) -> bool:
        """Match the complete string; never run recursive backtracking."""
        states = set(self.initial)
        for char in value:
            following: set[int] = set()
            for state in states:
                for atom, target in self.transitions[state]:
                    if atom.matches(char):
                        following.add(target)
            if not following:
                return False
            states = self._closure(following)
        return self.accept in states
