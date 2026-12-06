"""Controllerul porților: OCR -> decizie -> scriere în Excel.

Porțile, după tipul locației (depozit = originea unei curse):
- Depozit IN:  se scrie ora intrării (Curse.depot_arrival), fără calcul de ETA.
- Depozit OUT: plecarea cursei + calculul tuturor ETA-urilor.
- Magazin IN:  se confirmă sosirea față de ETA, fără recalcul.
- Magazin OUT: se scrie ora ieșirii (Opriri.actual_departure) și se recalculează ETA-urile rămase.
Fără direcție (scan(...) fără direction) rămâne fluxul standard: plecare sau sosire, după traseu.
"""
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path

import cv2
from openpyxl import load_workbook

from clock import SimClock
from excel_io import (confirm_arrival, confirm_exit, initialize_trip, load_locations, record_depot_arrival,
                      set_departure_time)
from plate_recog import gate, storage
from plate_recog.config import EXCEL_PATH, PERMIS, OPERATOR, REFUZAT, DUPLICAT, DUPLICATE_WINDOW_MIN
from plate_recog.plate import normalize
from plate_recog.scan import recognize

STANDARD, DEPOT_ENTRY, STORE_EXIT = "standard", "depot_entry", "store_exit"


@dataclass
class Scanare:
    scan_id: int
    time: datetime
    location: str
    decision: gate.Decision
    flow: str = STANDARD  # ce regulă de decizie se reaplică la override


class FleetGateController:
    def __init__(self, excel_path=EXCEL_PATH, clock: SimClock | None = None, travel_minutes: dict | None = None):
        self.excel_path = Path(excel_path)
        self.clock = clock or SimClock()
        self.travel_minutes = travel_minutes
        self.scans: list[Scanare] = []

    def locations(self) -> dict:
        wb = load_workbook(self.excel_path, read_only=True, data_only=True)
        try:
            return load_locations(wb["Locatii"])
        finally:
            wb.close()

    def resolve_location(self, raw: str) -> str:
        cleaned = str(raw).strip().lower()
        locations = self.locations()
        if cleaned in locations:
            return cleaned
        for code, loc in locations.items():
            if loc.address and loc.address.strip().lower() == cleaned:
                return code
        raise ValueError(f"Locația {raw!r} nu există în foaia Locatii.")

    def data(self) -> dict:
        return storage.load_data(self.excel_path)

    def pending(self) -> list[Scanare]:
        return [s for s in self.scans if s.decision.result == OPERATOR]

    def scan(self, paths, location: str, now: datetime | None = None, direction: str | None = None) -> Scanare:
        now = now or self.clock.now()
        location = self.resolve_location(location)
        data = self.data()
        flow = self._flow(location, direction, data)
        images = [img for img in (cv2.imread(str(Path(p))) for p in paths) if img is not None]

        if not images:
            d = gate.Decision(REFUZAT, ["fișier invalid / nu e imagine"])
        else:
            # la ieșire contează și cursele încheiate: camionul iese de la ultima oprire
            known = {t["plate"] for t in data["trips"]} if flow == STORE_EXIT else gate.active_plates(data)
            rec = recognize(images, known)
            if rec.result:
                d = gate.Decision(rec.result, rec.problems, plate=rec.plate)
            elif self._duplicate(rec.plate, location, flow, now):
                d = gate.Decision(DUPLICAT, [f"scanare repetată la {location}"], plate=rec.plate)
            else:
                d = gate.downgrade(self._decide(flow, rec.plate, location, now, data), rec.problems)

        if d.result == PERMIS:
            self._apply(d, now)
        s = Scanare(len(self.scans) + 1, now, location, d, flow)
        self.scans.append(s)
        return s

    def approve(self, scan_id: int, plate: str | None = None) -> gate.Decision:
        s = self._waiting(scan_id)
        plate = normalize(plate or s.decision.plate or "")
        if not plate:
            raise ValueError("Introdu numărul de înmatriculare.")

        d = self._decide(s.flow, plate, s.location, s.time, self.data())
        # fluxul standard lasă operatorul să treacă peste ETA; intrarea/ieșirea cer o situație validă
        if d.result == REFUZAT or (s.flow != STANDARD and d.result != PERMIS):
            raise ValueError(d.reason)
        if d.write and not self._apply(d, s.time):
            raise ValueError(d.reasons[-1])
        d.result = PERMIS
        d.reasons = ["aprobat de operator" if d.write else "aprobat de operator, fără scriere în Excel"] + d.reasons
        s.decision = d
        return d

    def reject(self, scan_id: int, reason: str = "respins de operator") -> gate.Decision:
        s = self._waiting(scan_id)
        s.decision = gate.Decision(REFUZAT, [reason] + s.decision.reasons, s.decision.trip_id,
                                   s.decision.stop_index, plate=s.decision.plate)
        return s.decision

    def _flow(self, location: str, direction: str | None, data) -> str:
        depot = any(t["origin"] == location for t in data["trips"])
        if depot and direction == "IN":
            return DEPOT_ENTRY
        if not depot and direction == "OUT":
            return STORE_EXIT
        return STANDARD

    @staticmethod
    def _decide(flow: str, plate: str, location: str, now: datetime, data) -> gate.Decision:
        if flow == DEPOT_ENTRY:
            return gate.decide_depot_entry(plate, location, data)
        if flow == STORE_EXIT:
            return gate.decide_exit(plate, location, data)
        return gate.decide(plate, location, now, data)

    def _waiting(self, scan_id: int) -> Scanare:
        s = next((s for s in self.scans if s.scan_id == scan_id), None)
        if s is None:
            raise ValueError(f"Scanarea {scan_id} nu există.")
        if s.decision.result != OPERATOR:
            raise ValueError(f"Scanarea {scan_id} nu așteaptă operator ({s.decision.result}).")
        return s

    def _duplicate(self, plate: str, location: str, flow: str, now: datetime) -> bool:
        """Aceeași poartă (locație + flux), trecere permisă în ultimele minute; intrarea și ieșirea sunt porți diferite."""
        window = timedelta(minutes=DUPLICATE_WINDOW_MIN)
        return any(s.decision.plate == plate and s.location == location and s.flow == flow and s.decision.result == PERMIS
                   and timedelta(0) <= now - s.time < window for s in self.scans)

    def _apply(self, d: gate.Decision, when: datetime) -> bool:
        try:
            if d.write == gate.WRITE_DEPARTURE:
                set_departure_time(self.excel_path, d.trip_id, when)
                try:
                    initialize_trip(self.excel_path, d.trip_id, self.travel_minutes)
                except (OSError, ValueError):
                    set_departure_time(self.excel_path, d.trip_id, None)
                    raise
            elif d.write == gate.WRITE_ARRIVAL:
                confirm_arrival(self.excel_path, d.trip_id, d.stop_index, when, self.travel_minutes)
            elif d.write == gate.WRITE_DEPOT_ENTRY:
                record_depot_arrival(self.excel_path, d.trip_id, when)
            elif d.write == gate.WRITE_EXIT:
                schedule = confirm_exit(self.excel_path, d.trip_id, d.stop_index, when, self.travel_minutes)
                if schedule:
                    _, code, eta = schedule[0]
                    d.eta = eta
                    d.reasons.append(f"ETA recalculat pentru {code}: {eta:%H:%M}")
        except (OSError, ValueError) as error:
            d.result = OPERATOR
            d.finished = False
            d.reasons.append(f"nu s-a putut salva în Excel: {error}")
            return False
        return True
