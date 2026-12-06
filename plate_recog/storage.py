from datetime import datetime

from openpyxl import load_workbook

from .config import EXCEL_PATH, SHEET_TRIPS, SHEET_STOPS
from .plate import normalize


def _rows(ws):
    rows = ws.iter_rows(values_only=True)
    header = list(next(rows, ()))
    if "stop_index" not in header and "stop_indx" in header:
        header[header.index("stop_indx")] = "stop_index"
    for row in rows:
        if row and row[0] is not None:
            yield dict(zip(header, row))


def load_data(path=EXCEL_PATH) -> dict: # incarca in excel datele despre calatorii si opriri
    wb = load_workbook(path, read_only=True, data_only=True)
    try:
        trips = [{"trip_id": str(r["trip_id"]).strip(),
                  "plate": normalize(str(r["plate"] or "")),
                  "origin": r["origin"],
                  "destinations": str(r.get("destinations") or ""),
                  "departure_time": r["departure_time"] if isinstance(r["departure_time"], datetime) else None}
                 for r in _rows(wb[SHEET_TRIPS])]
        stops = [{"trip_id": str(r["trip_id"]).strip(),
                  "stop_index": int(r["stop_index"]),
                  "location": r["location"],
                  "eta": r["eta"],
                  "actual_arrival": r.get("actual_arrival"),
                  "status": r["status"],
                  "error_margin": r.get("error_margin"),
                  "actual_departure": r.get("actual_departure")}
                 for r in _rows(wb[SHEET_STOPS])]
    finally:
        wb.close()
    return {"trips": trips, "stops": stops}
