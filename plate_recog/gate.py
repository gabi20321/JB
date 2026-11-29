from dataclasses import dataclass, field
from datetime import timedelta

from config import (PERMIS, OPERATOR, REFUZAT, DUPLICAT, WAITING_VALUES,
                    DEFAULT_MARGIN_MIN, DUPLICATE_WINDOW_MIN)

WRITE_NONE = None
WRITE_DEPARTURE = "departure"
WRITE_ARRIVAL = "arrival"


@dataclass
class Decision:
    result: str
    reasons: list = field(default_factory=list)
    trip_id: str | None = None
    stop_index: int | None = None
    write: str | None = WRITE_NONE
    finished: bool = False

    @property
    def reason(self) -> str:
        return "; ".join(self.reasons)


def is_waiting(stop) -> bool:
    return stop["status"] in WAITING_VALUES


def trip_stops(trip_id, data):
    return sorted((s for s in data["stops"] if s["trip_id"] == trip_id),
                  key=lambda s: s["stop_index"])


def is_active(trip, data) -> bool:
    stops = trip_stops(trip["trip_id"], data)
    return trip["departure_time"] is None or any(is_waiting(s) for s in stops)


def active_plates(data):
    return {t["plate"] for t in data["trips"] if is_active(t, data)}


def decide(plate: str, location: str, now, data, recent_scans: dict) -> Decision:
    last = recent_scans.get((plate, location))
    if last and now - last < timedelta(minutes=DUPLICATE_WINDOW_MIN):
        return Decision(DUPLICAT, [f"scanare repetată la {location}"])

    trips = [t for t in data["trips"] if t["plate"] == plate]
    if not trips:
        return Decision(REFUZAT, ["vehicul fără cursă"])
    active = [t for t in trips if is_active(t, data)]
    if not active:
        return Decision(REFUZAT, ["cursă deja încheiată"])

    active.sort(key=lambda t: t["departure_time"] is None)
    trip = active[0]
    tid = trip["trip_id"]
    stops = trip_stops(tid, data)
    waiting = [s for s in stops if is_waiting(s)]
    departed = trip["departure_time"] is not None

    if not departed:
        if location == trip["origin"]:
            return Decision(PERMIS, ["plecare de la origine"], tid, write=WRITE_DEPARTURE)
        if any(s["location"] == location for s in stops):
            return Decision(OPERATOR, ["lipsește plecarea de la origine"], tid)
        return Decision(REFUZAT, [f"locația {location} nu e pe traseul cursei {tid}"], tid)

    nxt = waiting[0]
    if location == nxt["location"]:
        d = Decision(PERMIS, [], tid, nxt["stop_index"], WRITE_ARRIVAL)
        if nxt["eta"]:
            margin = nxt["error_margin"] if nxt["error_margin"] is not None else DEFAULT_MARGIN_MIN
            diff = (now - nxt["eta"]).total_seconds() / 60
            if abs(diff) > margin:
                d.result = OPERATOR
                when = "întârziere" if diff > 0 else "mai devreme"
                d.reasons.append(f"în afara ETA: {when} {abs(diff):.0f} min (marjă {margin} min)")
        else:
            d.result = OPERATOR
            d.reasons.append("oprirea nu are ETA")
        if d.result == PERMIS:
            d.reasons.append(f"în marja ETA la oprirea {nxt['stop_index']}")
            d.finished = len(waiting) == 1
            if d.finished:
                d.reasons.append("cursă finalizată")
        return d

    if any(s["location"] == location for s in waiting[1:]):
        return Decision(OPERATOR, [f"oprire sărită: se aștepta {nxt['location']} "
                                   f"(oprirea {nxt['stop_index']})"], tid)
    if location == trip["origin"]:
        return Decision(OPERATOR, ["camionul e din nou la origine, plecarea e deja înregistrată"], tid)
    return Decision(REFUZAT, [f"locația {location} nu e pe traseul cursei {tid}"], tid)


def downgrade(decision: Decision, problems: list) -> Decision:
    if problems and decision.result == PERMIS:
        decision.result = OPERATOR
        decision.finished = False
        decision.reasons = problems + [r for r in decision.reasons if r != "cursă finalizată"]
        if decision.write == WRITE_DEPARTURE:
            decision.write = WRITE_NONE
    return decision
