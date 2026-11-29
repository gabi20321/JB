from datetime import datetime

from openpyxl import load_workbook

from config import EXCEL_PATH, SHEET_TRIPS, SHEET_STOPS


def _rows(ws):
    rows = ws.iter_rows(values_only=True)
    header = list(next(rows))
    if "stop_index" not in header and "stop_indx" in header:
        header[header.index("stop_indx")] = "stop_index"
    for row in rows:
        if row and row[0] is not None:
            yield dict(zip(header, row))


def load_data() -> dict:
    wb = load_workbook(EXCEL_PATH, read_only=True, data_only=True)
    try:
        trips = [{"trip_id": str(r["trip_id"]).strip(),
                  "plate": str(r["plate"] or "").replace(" ", "").upper(),
                  "origin": r["origin"],
                  "departure_time": r["departure_time"] if isinstance(r["departure_time"], datetime) else None}
                 for r in _rows(wb[SHEET_TRIPS])]
        stops = [{"trip_id": str(r["trip_id"]).strip(),
                  "stop_index": int(r["stop_index"]),
                  "location": r["location"],
                  "eta": r["eta"],
                  "status": r["status"],
                  "error_margin": r.get("error_margin")}
                 for r in _rows(wb[SHEET_STOPS])]
    finally:
        wb.close()
    return {"trips": trips, "stops": stops}


def _col(ws, name):
    for cell in ws[1]:
        if cell.value == name or (name == "stop_index" and cell.value == "stop_indx"):
            return cell.column
    raise KeyError(f"coloana {name} lipsește din foaia {ws.title}")


def _find_row(ws, **keys):
    cols = {k: _col(ws, k) for k in keys}
    for row in range(2, ws.max_row + 1):
        if all(str(ws.cell(row, c).value).strip() == str(keys[k]) for k, c in cols.items()):
            return row
    raise KeyError(f"rândul {keys} nu există în foaia {ws.title}")


def write_departure(trip_id, time):
    wb = load_workbook(EXCEL_PATH)
    ws = wb[SHEET_TRIPS]
    ws.cell(_find_row(ws, trip_id=trip_id), _col(ws, "departure_time"), time)
    wb.save(EXCEL_PATH)


def write_arrival(trip_id, stop_index, time, status):
    wb = load_workbook(EXCEL_PATH)
    ws = wb[SHEET_STOPS]
    r = _find_row(ws, trip_id=trip_id, stop_index=stop_index)
    ws.cell(r, _col(ws, "actual_arrival"), time)
    ws.cell(r, _col(ws, "status"), status)
    ws.cell(r, _col(ws, "updated_at"), datetime.now())
    wb.save(EXCEL_PATH)
