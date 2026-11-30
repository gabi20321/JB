from dataclasses import dataclass, field
from datetime import datetime

from .config import PERMIS, OPERATOR, REFUZAT, WAITING_VALUES

WRITE_DEPARTURE = "departure"
WRITE_ARRIVAL = "arrival"


@dataclass
class Decision:
    result: str
    reasons: list = field(default_factory=list)
    trip_id: str | None = None
    stop_index: int | None = None
    write: str | None = None
    finished: bool = False
    plate: str | None = None
    eta: datetime | None = None
    margin: float | None = None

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


def decide(plate: str, location: str, now, data) -> Decision:
    trips = [t for t in data["trips"] if t["plate"] == plate]
    if not trips:
        return Decision(REFUZAT, ["vehicul fără cursă"], plate=plate)
    active = [t for t in trips if is_active(t, data)]
    if not active:
        return Decision(REFUZAT, ["cursă deja încheiată"], plate=plate)

    active.sort(key=lambda t: t["departure_time"] is None)
    trip = active[0]
    tid = trip["trip_id"]
    waiting = [s for s in trip_stops(tid, data) if is_waiting(s)]

    if trip["departure_time"] is None:
        if location == trip["origin"]:
            return Decision(PERMIS, ["plecare de la origine"], tid, write=WRITE_DEPARTURE, plate=plate)
        if location in trip["destinations"]:
            return Decision(OPERATOR, ["lipsește plecarea de la origine"], tid, plate=plate)
        return Decision(REFUZAT, [f"locația {location} nu e pe traseul cursei {tid}"], tid, plate=plate)

    nxt = waiting[0]
    if location == nxt["location"]:
        d = Decision(PERMIS, [], tid, nxt["stop_index"], WRITE_ARRIVAL, plate=plate,
                     eta=nxt["eta"], margin=nxt["error_margin"])
        if not isinstance(d.eta, datetime):
            d.result = OPERATOR
            d.reasons.append("oprirea nu are ETA calculat")
        elif not isinstance(d.margin, (int, float)):
            d.result = OPERATOR
            d.reasons.append("oprirea nu are marjă calculată")
        else:
            diff = (now - d.eta).total_seconds() / 60
            if abs(diff) > d.margin:
                d.result = OPERATOR
                when = "întârziere" if diff > 0 else "mai devreme"
                d.reasons.append(f"în afara ETA: {when} {abs(diff):.1f} min (marjă {d.margin} min)")
        if d.result == PERMIS:
            d.reasons.append(f"în marja ETA la oprirea {nxt['stop_index']}")
            d.finished = len(waiting) == 1
            if d.finished:
                d.reasons.append("cursă finalizată")
        return d

    if any(s["location"] == location for s in waiting[1:]):
        return Decision(OPERATOR, [f"oprire sărită: se aștepta {nxt['location']} "
                                   f"(oprirea {nxt['stop_index']})"], tid, plate=plate)
    if location == trip["origin"]:
        return Decision(OPERATOR, ["camionul e din nou la origine, plecarea e deja înregistrată"], tid, plate=plate)
    return Decision(REFUZAT, [f"locația {location} nu e pe traseul cursei {tid}"], tid, plate=plate)


def downgrade(decision: Decision, problems: list) -> Decision:
    if problems and decision.result == PERMIS:
        decision.result = OPERATOR
        decision.finished = False
        decision.reasons = problems + [r for r in decision.reasons if r != "cursă finalizată"]
    return decision
