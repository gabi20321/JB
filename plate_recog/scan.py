from dataclasses import dataclass, field

from . import plate as plates
from . import vision
from .config import MIN_OCR_CONFIDENCE, MIN_AGREEMENT, AUTO_FUZZY_SUPPORT, AUTO_FUZZY_COST, OPERATOR, REFUZAT


@dataclass
class Recognition:
    plate: str | None
    problems: list = field(default_factory=list)
    result: str | None = None


def recognize(images, known_plates) -> Recognition:
    reports = [vision.check_image(img) for img in images]
    candidates = vision.read_frames(images)
    found, ambiguous = plates.find_known(candidates, known_plates)

    weak = [f for f in found if not f.confirmed] # citite de prea putine variante
    found = [f for f in found if f.confirmed]

    if not found:
        if weak:
            guess = weak[0].plate if len(weak) == 1 else None
            return Recognition(guess, ["citire nesigură, posibil: " + ", ".join(f.plate for f in weak)], OPERATOR)
        if ambiguous:
            return Recognition(None, ["plăcuță ambiguă: " + " / ".join(ambiguous)], OPERATOR)
        seen = sorted(plates.read_all(candidates)) # citite dar nu au cursă activă
        if seen:
            return Recognition(seen[0], ["nicio plăcuță din poze nu are cursă activă: " + ", ".join(seen)], REFUZAT)
        problems = [p for r in reports for p in r.problems]
        return Recognition(None, problems + ["nicio plăcuță citită în poze"], OPERATOR)

    if len(found) > 1:
        return Recognition(None, ["mai multe vehicule cu cursă în poze: " + ", ".join(f.plate for f in found)],
                           OPERATOR)

    f = found[0]
    best = f.best
    frame = int(best.variant.split(":")[0]) # cea mai buna citire provine din care imagine
    problems = list(reports[frame].problems) + vision.check_plate_crop(images[frame], best.bbox)
    agreement = f.support / (vision.N_VARIANTS * len(images)) # fractia de variante care au citit aceeasi plăcuță
    if agreement < MIN_AGREEMENT and len(images) == 1:
        problems.append(f"variantele nu se pun de acord ({agreement:.0%})")
    if best.confidence < MIN_OCR_CONFIDENCE:
        problems.append(f"încredere OCR mică ({best.confidence:.2f})")
    if f.kind == plates.FUZZY and not (f.support >= AUTO_FUZZY_SUPPORT and f.cost <= AUTO_FUZZY_COST): #potrivirea aproximativa trece automat daca e citita des si e foarte apropiata
        problems.append(f"potrivire aproximativă (cost {f.cost}): citit {best.raw}, în Excel {f.plate}")
    return Recognition(f.plate, problems)
