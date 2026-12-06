import re
import string
from dataclasses import dataclass

import cv2
import numpy as np

from .config import (MAX_CORRECTIONS, PLATE_PATTERNS, TEMP_PATTERNS,
                    COUNTIES, FORBIDDEN_LETTERS, FORBIDDEN_FIRST_LETTER, SIMILARITY_COST,
                    POSITION_MIN_SIMILARITY,
                    MIN_SUPPORT, INDEL_COST,
                    MATCH_MAX_COST, MATCH_MARGIN, MAX_INDELS, MIN_TEXT_LENGTH, MIN_EXACT_SHARE)


def _glyph(ch): #deseneaza caracterul intr-o matrice 32x32, il centerizeaza si aplica Gaussian blur
    img = np.zeros((60, 40), np.uint8)
    (w, h), _ = cv2.getTextSize(ch, cv2.FONT_HERSHEY_DUPLEX, 1.6, 4)
    cv2.putText(img, ch, ((40 - w) // 2, (60 + h) // 2), cv2.FONT_HERSHEY_DUPLEX, 1.6, 255, 4)
    ys, xs = np.nonzero(img)
    crop = img[ys.min():ys.max() + 1, xs.min():xs.max() + 1]
    side = max(crop.shape)
    square = np.zeros((side, side), np.uint8)
    y0, x0 = (side - crop.shape[0]) // 2, (side - crop.shape[1]) // 2
    square[y0:y0 + crop.shape[0], x0:x0 + crop.shape[1]] = crop
    g = cv2.GaussianBlur(cv2.resize(square, (32, 32), interpolation=cv2.INTER_AREA), (7, 7), 0)
    g = g.astype(np.float32)
    return (g - g.mean()) / (g.std() + 1e-6)


_LETTERS, _DIGITS = string.ascii_uppercase, string.digits
_GLYPHS = {ch: _glyph(ch) for ch in _LETTERS + _DIGITS}
_SIMILARITY = {(a, b): float((_GLYPHS[a] * _GLYPHS[b]).mean()) for a in _GLYPHS for b in _GLYPHS} #similaritatea dintre caractere, 1.0 pentru identice, 0.0 pentru complet diferite


def similarity(a: str, b: str) -> float:
    return 1.0 if a == b else _SIMILARITY.get((a, b), 0.0)


def _closest(ch, pool):
    best = max(pool, key=lambda other: similarity(ch, other))
    return best if similarity(ch, best) >= POSITION_MIN_SIMILARITY else None


TO_DIGIT = {l: d for l in _LETTERS if (d := _closest(l, _DIGITS))}
TO_LETTER = {d: l for d in _DIGITS if (l := _closest(d, _LETTERS))}


@dataclass
class PlateReading:
    plate: str
    raw: str
    corrections: int
    confidence: float
    bbox: tuple = None
    variant: str = ""


def normalize(text: str) -> str:
    return re.sub(r"[^A-Z0-9]", "", text.upper())


def strip_ro_prefix(text: str) -> str: #scoate RO
    if text.startswith("RO") and len(text) >= 8:
        return text[2:]
    return text


def text_variants(raw: str) -> list: #cateva variante de text pentru o citire, cu cate caractere eliminate de la inceput si sfarsit
    t = strip_ro_prefix(normalize(raw))
    out = [(t, 0)]
    if len(t) > 6:
        out += [(t[1:], 1), (t[:-1], 1)]
    if len(t) > 7:
        out += [(t[1:-1], 2), (t[2:], 2)]
    return out


def fit_to_pattern(text: str, pattern: str): #incadrarea textului in patternul de tip LLDDLLL, LDDLLL, LDDDLLL, returneaza None daca nu se potriveste
    if len(text) != len(pattern):
        return None
    result = []
    corrections = 0
    for ch, kind in zip(text, pattern):
        if kind == "L":
            if ch.isalpha():
                result.append(ch)
            elif ch in TO_LETTER:
                result.append(TO_LETTER[ch])
                corrections += 1
            else:
                return None
        else:
            if ch.isdigit():
                result.append(ch)
            elif ch in TO_DIGIT:
                result.append(TO_DIGIT[ch])
                corrections += 1
            else:
                return None
    return "".join(result), corrections


def check_rules(plate: str, pattern: str) -> bool: #verifica regulile pt plate
    county_len = len(pattern) - len(pattern.lstrip("L"))
    digits_len = pattern.count("D")
    county = plate[:county_len]
    digits = plate[county_len:county_len + digits_len]
    letters = plate[county_len + digits_len:]

    if county not in COUNTIES:
        return False
    number = int(digits)
    if number == 0:
        return False
    if not letters:
        return True
    if digits_len == 3 and number < 100:
        return False
    if any(ch in FORBIDDEN_LETTERS for ch in letters):
        return False
    if letters[0] in FORBIDDEN_FIRST_LETTER:
        return False
    return True


def validate(raw: str, confidence: float = 1.0, bbox=None, variant: str = ""): #cea mai buna interpretare valida a plate-ului, din cat mai putine corectii, caractere taiate
    candidates = []
    for text, trimmed in text_variants(raw):
        for pattern in PLATE_PATTERNS + TEMP_PATTERNS:
            fitted = fit_to_pattern(text, pattern)
            if fitted is None:
                continue
            plate, corrections = fitted
            if pattern in TEMP_PATTERNS and corrections: # daca e numar provizoriu, nu acceptam corectii
                continue
            if check_rules(plate, pattern):
                candidates.append((corrections, trimmed, plate))

    if not candidates:
        return None
    corrections, _, plate = min(candidates)
    if corrections > MAX_CORRECTIONS:
        return None
    return PlateReading(plate, raw, corrections, confidence, bbox, variant)


EXACT, FUZZY, AMBIGUU, NECUNOSCUT = "EXACT", "FUZZY", "AMBIGUU", "NECUNOSCUT"



@dataclass
class MatchResult:
    kind: str
    plate: str | None
    distance: int       #costul potrivirii -1 daca nu s-a putut potrivi
    alternatives: list  #plate alternative cand rezultatul e ambiguu


def plate_distance(a: str, b: str) -> float: #costul potrivirii a doua plate-uri, cu corectii si caractere eliminate de la inceput si sfarsit
    inf = float("inf")
    levels = MAX_INDELS + 1
    prev = [[inf] * levels for _ in range(len(b) + 1)]
    prev[0][0] = 0.0
    for j in range(1, len(b) + 1):
        if j < levels:
            prev[j][j] = j * INDEL_COST 
    for i, ca in enumerate(a, 1):
        cur = [[inf] * levels for _ in range(len(b) + 1)]
        if i < levels:
            cur[0][i] = i * INDEL_COST
        for j, cb in enumerate(b, 1):
            sub = SIMILARITY_COST * max(0.0, 1.0 - similarity(ca, cb)) #costul substitutiei, 0 daca sunt identice, 1 daca sunt complet diferite
            for k in range(levels):
                best = prev[j - 1][k] + sub
                if k:
                    best = min(best, prev[j][k - 1] + INDEL_COST, cur[j - 1][k - 1] + INDEL_COST)
                cur[j][k] = best
        prev = cur
    return min(prev[-1])


def _common(a: str, b: str) -> int: #numarul de caractere comune dintre doua stringuri
    prev = [0] * (len(b) + 1)
    for ca in a:
        cur = [0]
        for j, cb in enumerate(b, 1):
            cur.append(prev[j - 1] + 1 if ca == cb else max(prev[j], cur[j - 1]))
        prev = cur
    return prev[-1]


def match(text: str, known_plates) -> MatchResult: #return cea mai buna potrivire a textului cu plate-urile cunoscute, returneaza exact, fuzzy, ambiguu sau necunoscut
    known = set(known_plates)
    if text in known:
        return MatchResult(EXACT, text, 0, [])
    scored = sorted((plate_distance(text, k), k) for k in known)
    if not scored or scored[0][0] > MATCH_MAX_COST:
        return MatchResult(NECUNOSCUT, None, -1, [])
    best_cost = scored[0][0]
    close = [k for d, k in scored if d - best_cost < MATCH_MARGIN]
    if len(close) > 1:
        return MatchResult(AMBIGUU, None, best_cost, close)
    if _common(text, scored[0][1]) < MIN_EXACT_SHARE * len(scored[0][1]): #un cost mic nu inseamna neaparat o potrivire buna daca caracterele comune sunt putine
        return MatchResult(NECUNOSCUT, None, -1, [])
    return MatchResult(FUZZY, scored[0][1], best_cost, [])


def consensus(texts: list): #returneaza cea mai buna citire a unui set de citiri, cu cat mai putine corectii si caractere eliminate de la inceput si sfarsit
    by_len = {}
    for text, conf in texts:
        t = strip_ro_prefix(normalize(text))
        if len(t) >= MIN_TEXT_LENGTH:
            by_len.setdefault(len(t), []).append((t, conf))

    options = []
    for group in by_len.values():
        chars = []
        for pos in range(len(group[0][0])):
            votes = {}
            for t, conf in group:
                votes[t[pos]] = votes.get(t[pos], 0.0) + conf
            chars.append(max(votes, key=votes.get))
        voted = "".join(chars)
        conf = sum(c for _, c in group) / len(group)
        r = validate(voted)
        exact = r is not None and len(r.plate) == len(voted)
        options.append((exact, r is not None, len(group), conf, voted))

    options = [o for o in options if o[0] or o[2] >= 2] # o singura citire nu e suficienta pentru a fi considerata o citire corecta, decat daca e exacta
    if not options:
        return None
    _, _, _, conf, voted = max(options)
    r = validate(voted)
    return (r.plate if r else voted), conf


@dataclass
class Found:
    plate: str
    kind: str
    readings: list
    cost: float = 0.0

    @property
    def best(self):
        return max(self.readings, key=lambda r: (r.confidence, -r.corrections))

    @property
    def support(self) -> int:
        return _support(self.readings)

    @property
    def confirmed(self) -> bool:
        return self.support >= MIN_SUPPORT


def read_all(candidates) -> dict: #rezultatul nu se numara ca citire independenta
    groups = {}
    for c in candidates:
        r = validate(c.text, c.confidence, c.bbox, c.variant)
        if r:
            groups.setdefault(r.plate, []).append(r)
    return groups


def _support(readings) -> int:
    return len({r.variant for r in readings if not r.variant.endswith("consens")})


def find_known(candidates, known_plates): # potriveste citirile cu plate-urile cunoscute, returneaza lista de potriviri si lista de plate ambigue
    known = set(known_plates)
    found = {}
    ambiguous = set()

    for c in candidates:
        r = validate(c.text, c.confidence, c.bbox, c.variant)
        texts = ([r.plate] if r else []) + [t for t, _ in text_variants(c.text) if len(t) >= MIN_TEXT_LENGTH] # se incearca atat placuta valida cat si textul brut
        results = [match(t, known) for t in dict.fromkeys(texts)]
        hits = [m for m in results if m.kind in (EXACT, FUZZY)]
        if hits:
            m = min(hits, key=lambda m: m.distance)
            f = found.setdefault(m.plate, Found(m.plate, m.kind, [], m.distance))
            if m.kind == EXACT:
                f.kind = EXACT
            f.cost = min(f.cost, m.distance)
            f.readings.append(r if r and r.plate == m.plate else
                              PlateReading(m.plate, c.text, 0, c.confidence, c.bbox, c.variant)) # daca potrivirea vine din text brut, citirea se salveaza cu plate din Excel
        else:
            for m in results:
                if m.kind == AMBIGUU:
                    ambiguous.update(m.alternatives)

    return list(found.values()), sorted(ambiguous - set(found))
