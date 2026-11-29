from datetime import datetime
from pathlib import Path

import cv2

import gate
import plate as plates
import storage
import vision
from config import (MIN_OCR_CONFIDENCE, MIN_AGREEMENT, AUTO_FUZZY_SUPPORT, AUTO_FUZZY_COST,
                    PERMIS, OPERATOR, REFUZAT)

recent_scans = {}


def scan(path, location):
    return scan_many([path], location)


def scan_many(paths, location):
    now = datetime.now()
    images = [img for img in (cv2.imread(str(Path(p))) for p in paths) if img is not None]
    if not images:
        return gate.Decision(REFUZAT, ["fișier invalid / nu e imagine"])

    reports = [vision.check_image(img) for img in images]
    candidates = vision.read_frames(images)
    data = storage.load_data()
    found, ambiguous = plates.find_known(candidates, gate.active_plates(data))

    weak = [f for f in found if not f.confirmed]
    found = [f for f in found if f.confirmed]

    if not found:
        if weak:
            return gate.Decision(OPERATOR, ["citire nesigură, posibil: " + ", ".join(f.plate for f in weak)])
        if ambiguous:
            return gate.Decision(OPERATOR, ["plăcuță ambiguă: " + " / ".join(ambiguous)])
        seen = sorted(plates.read_all(candidates))
        if seen:
            return gate.Decision(REFUZAT, ["nicio plăcuță din poze nu are cursă activă: " + ", ".join(seen)])
        problems = [p for r in reports for p in r.problems]
        return gate.Decision(OPERATOR, problems + ["nicio plăcuță citită în poze"])

    if len(found) > 1:
        return gate.Decision(OPERATOR, ["mai multe vehicule cu cursă în poze: "
                                        + ", ".join(f.plate for f in found)])

    f = found[0]
    best = f.best
    frame = int(best.variant.split(":")[0])
    problems = list(reports[frame].problems) + vision.check_plate_crop(images[frame], best.bbox)
    agreement = f.support / (vision.N_VARIANTS * len(images))
    if agreement < MIN_AGREEMENT and len(images) == 1:
        problems.append(f"variantele nu se pun de acord ({agreement:.0%})")
    if best.confidence < MIN_OCR_CONFIDENCE:
        problems.append(f"încredere OCR mică ({best.confidence:.2f})")
    if f.kind == plates.FUZZY and not (f.support >= AUTO_FUZZY_SUPPORT and f.cost <= AUTO_FUZZY_COST):
        problems.append(f"potrivire aproximativă (cost {f.cost}): "
                        f"citit {best.raw}, în Excel {f.plate}")

    d = gate.downgrade(gate.decide(f.plate, location, now, data, recent_scans), problems)

    if d.write == gate.WRITE_DEPARTURE:
        storage.write_departure(d.trip_id, now)
    elif d.write == gate.WRITE_ARRIVAL:
        storage.write_arrival(d.trip_id, d.stop_index, now, d.result)

    if d.result in (PERMIS, OPERATOR):
        recent_scans[(f.plate, location)] = now
    return d
