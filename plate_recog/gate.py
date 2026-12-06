from dataclasses import dataclass, field
from datetime import datetime

from .config import PERMIS, OPERATOR, REFUZAT, WAITING_VALUES

#actualizare in Excel dupa decizie
WRITE_DEPARTURE = "departure"
WRITE_ARRIVAL = "arrival"
WRITE_EXIT = "exit"
WRITE_DEPOT_ENTRY = "depot_entry"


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

    active.sort(key=lambda t: t["departure_time"] is None) # cursele in desfasurare au prioritate
    trip = active[0]
    tid = trip["trip_id"]
    waiting = [s for s in trip_stops(tid, data) if is_waiting(s)]

    if trip["departure_time"] is None: #cursa nu a plecat inca, e permisa trecerea doar pe poarta de la origine
        if location == trip["origin"]:
            return Decision(PERMIS, ["plecare de la origine"], tid, write=WRITE_DEPARTURE, plate=plate)
        if location in trip["destinations"]:
            return Decision(REFUZAT, [f"nu a ieșit pe poarta depozitului {trip['origin']}"], tid, plate=plate)
        return Decision(REFUZAT, [f"locația {location} nu e pe traseul cursei {tid}"], tid, plate=plate)

    nxt = waiting[0] # urmatoarea oprire din Excel
    if location == nxt["location"]:
        previous = [s for s in trip_stops(tid, data) if s["stop_index"] < nxt["stop_index"]]
        if previous and previous[-1]["actual_departure"] is None:  # iesirea pe poarta e obligatorie
            return Decision(REFUZAT, [f"nu a ieșit pe poarta de la {previous[-1]['location']}"], tid, plate=plate)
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

    if any(s["location"] == location for s in waiting[1:]): # e pe traseu dar a sarit o oprire
        return Decision(REFUZAT, [f"ordinea din Excel: următoarea oprire e {nxt['location']} "
                                  f"(oprirea {nxt['stop_index']})"], tid, plate=plate)
    if location == trip["origin"]:
        return Decision(OPERATOR, ["camionul e din nou la origine, plecarea e deja înregistrată"], tid, plate=plate)
    return Decision(REFUZAT, [f"locația {location} nu e pe traseul cursei {tid}"], tid, plate=plate)


def decide_depot_entry(plate: str, location: str, data) -> Decision:
    trips = [t for t in data["trips"] if t["plate"] == plate and t["origin"] == location]
    waiting = next((t for t in trips if t["departure_time"] is None), None)
    if waiting: #cursa nu a plecat inca, e permisa trecerea doar pe poarta de la origine
        return Decision(PERMIS, [f"intrare în depozit pentru cursa {waiting['trip_id']}, ETA se calculează la ieșire"],
                        waiting["trip_id"], write=WRITE_DEPOT_ENTRY, plate=plate)
    if trips: #cursa a plecat deja, dar poate fi inregistrata intrarea in depozit
        return Decision(PERMIS, ["intrare în depozit, fără cursă de pornit"], plate=plate)
    return Decision(REFUZAT, [f"vehiculul nu are curse din {location}"], plate=plate)


def decide_exit(plate: str, location: str, data) -> Decision:
    trips = [t for t in data["trips"] if t["plate"] == plate and t["departure_time"] is not None]
    if not trips:
        return Decision(REFUZAT, ["vehicul fără cursă pornită"], plate=plate)
    trips.sort(key=lambda t: not is_active(t, data))  # cursele in desfasurare au prioritate
    for trip in trips:
        stops = trip_stops(trip["trip_id"], data)
        arrived = [s for s in stops if not is_waiting(s)] # ultima oprire in care a intrat camionul= locatia de la care a iesit
        if arrived and arrived[-1]["location"] == location:
            here, tid = arrived[-1]["stop_index"], trip["trip_id"]
            nxt = next((s for s in stops if is_waiting(s)), None)
            if nxt is None:
                return Decision(PERMIS, ["ieșire de la ultima oprire, cursă finalizată"], tid, here,
                                plate=plate, finished=True)
            return Decision(PERMIS, [f"ieșire spre {nxt['location']}"], tid, here, WRITE_EXIT, plate=plate)
    for trip in trips: #nu se potriveste nicio iesire
        if any(is_waiting(s) and s["location"] == location for s in trip_stops(trip["trip_id"], data)):
            return Decision(REFUZAT, [f"nu a intrat pe poarta de la {location}"],
                            trip["trip_id"], plate=plate)
    return Decision(REFUZAT, [f"vehiculul nu se află la {location}"], plate=plate)


def downgrade(decision: Decision, problems: list) -> Decision:
    if problems and decision.result == PERMIS:
        decision.result = OPERATOR
        decision.finished = False
        decision.reasons = problems + [r for r in decision.reasons if r != "cursă finalizată"]
    return decision
