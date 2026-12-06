from argparse import ArgumentParser
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from re import fullmatch
from tempfile import NamedTemporaryFile

from openpyxl import load_workbook
from openpyxl.utils import get_column_letter

from eta import calculate_etas
from models import Cursa, Locatie, Oprire
from osrm import osrm_travel_minutes


ETA_MARGIN_RATE = 0.15
DATETIME_FORMAT = "yyyy-mm-dd hh:mm"
DATETIME_WIDTH = 18

STOP_FIELDS = (
    "trip_id", "stop_index", "location", "eta",
    "actual_arrival", "status", "updated_at",
)


# --- Infrastructură: salvare sigură și formatare ----------------------------------------


def format_datetimes(workbook):
    """Ore lizibile în Excel: format fix și coloane destul de late, altfel Excel afișează #####."""
    for sheet in workbook.worksheets:
        for column in sheet.iter_cols(min_row=2):
            cells = [c for c in column if isinstance(c.value, datetime)]
            for cell in cells:
                cell.number_format = DATETIME_FORMAT
            if cells:
                dim = sheet.column_dimensions[get_column_letter(cells[0].column)]
                dim.width = max(dim.width or 0, DATETIME_WIDTH)


@contextmanager
def edit_workbook(path):
    path = Path(path)
    lock = path.with_suffix(path.suffix + ".lock")

    try:
        lock.touch(exist_ok=False)
    except FileExistsError as error:
        raise ValueError("Există deja o actualizare pentru acest fișier Excel.") from error

    try:
        workbook = load_workbook(path)
        try:
            yield workbook
            format_datetimes(workbook)

            with NamedTemporaryFile(suffix=".xlsx", dir=path.parent, delete=False) as file:
                temp_path = Path(file.name)

            try:
                workbook.save(temp_path)
                temp_path.replace(path)
            finally:
                temp_path.unlink(missing_ok=True)
        finally:
            workbook.close()
    finally:
        lock.unlink()


# --- Coloane și celule ------------------------------------------------------------------


def columns(sheet, required):
    headers = next(sheet.values, ())
    positions = {name: index for index, name in enumerate(headers) if name}

    if sheet.title == "Opriri" and "stop_index" not in positions:
        if "stop_indx" in positions:
            positions["stop_index"] = positions["stop_indx"]

    missing = set(required) - positions.keys()
    if missing:
        raise ValueError(f"În {sheet.title} lipsesc coloanele: {', '.join(sorted(missing))}")

    return positions


def optional_column(sheet, positions, name):
    """Coloană opțională: o adaugă la final dacă lipsește (fișierele mai vechi nu o au)."""
    if name not in positions:
        index = sheet.max_column
        sheet.cell(row=1, column=index + 1, value=name)
        positions[name] = index
    return positions[name]


def margin_column(stops, positions):
    return optional_column(stops, positions, "error_margin")


def write_eta_margin(stops, row_number, column_index, eta, reference_time):
    if not isinstance(eta, datetime) or not isinstance(reference_time, datetime):
        raise ValueError("Marja ETA necesită o dată de referință și un ETA valid.")

    remaining_minutes = (eta - reference_time).total_seconds() / 60
    if remaining_minutes < 0:
        raise ValueError("ETA-ul nu poate preceda ora de referință pentru marjă.")

    cell = stops.cell(row_number, column_index + 1)
    cell.value = round(remaining_minutes * ETA_MARGIN_RATE, 2)
    cell.number_format = "0.00"


# --- Citire -----------------------------------------------------------------------------


def load_locations(sheet):
    positions = columns(sheet, ("location",))
    locations = {}

    for row in sheet.iter_rows(min_row=2, values_only=True):
        data = {name: row[index] for name, index in positions.items()}
        code = data["location"]

        if code is None:
            continue
        if not isinstance(code, str) or not fullmatch(r"[a-z]", code):
            raise ValueError(f"Cod invalid în Locatii: {code!r}. Folosește o literă a–z.")
        if code in locations:
            raise ValueError(f"Codul {code!r} apare de mai multe ori în Locatii.")

        latitude, longitude = data.get("latitude"), data.get("longitude")
        locations[code] = Locatie(
            location=code,
            address=data.get("address"),
            latitude=float(latitude) if latitude not in (None, "") else None,
            longitude=float(longitude) if longitude not in (None, "") else None,
        )

    return locations


def trip_data(workbook, trip_id):
    if "Curse" not in workbook.sheetnames:
        raise ValueError("Lipsește foaia Curse.")

    trips = workbook["Curse"]
    positions = columns(trips, ("trip_id",))
    matches = [
        row for row in trips.iter_rows(min_row=2, values_only=True)
        if row[positions["trip_id"]] is not None
        and str(row[positions["trip_id"]]).strip() == str(trip_id).strip()
    ]

    if len(matches) != 1:
        raise ValueError(f"Pentru trip_id={trip_id} am găsit {len(matches)} curse.")

    return {name: matches[0][index] for name, index in positions.items()}


def load_trip(workbook, trip_id):
    if "Locatii" not in workbook.sheetnames:
        raise ValueError("Lipsește foaia Locatii.")

    data = trip_data(workbook, trip_id)
    required = ("origin", "departure_time", "destinations")
    missing = [field for field in required if field not in data]

    if missing:
        raise ValueError(f"În Curse lipsesc coloanele: {', '.join(missing)}")

    destinations = data["destinations"]
    if not isinstance(destinations, str) or not fullmatch(r"[a-z]{1,15}", destinations):
        raise ValueError("destinations trebuie să conțină 1–15 litere a–z.")

    departure = data["departure_time"]
    if departure is not None and not isinstance(departure, datetime):
        raise ValueError("departure_time trebuie să fie o celulă Excel cu dată și oră.")

    locations = load_locations(workbook["Locatii"])
    origin = data["origin"]
    for code in [origin, *destinations]:
        if code not in locations:
            raise ValueError(f"Codul {code!r} lipsește din Locatii.")

    trip = Cursa(
        trip_id=str(data["trip_id"]).strip(),
        plate=str(data.get("plate") or "").strip(),
        origin=locations[origin],
        departure_time=departure,
        opriri=[
            Oprire(stop_index=index, location=locations[code])
            for index, code in enumerate(destinations, start=1)
        ],
    )

    return trip, data


def stored_stop_rows(stops, positions, trip_id):
    rows = {}

    for row in stops.iter_rows(min_row=2):
        value = row[positions["trip_id"]].value
        if value is None or str(value).strip() != str(trip_id).strip():
            continue

        index = row[positions["stop_index"]].value
        if type(index) is not int or index < 1 or index in rows:
            raise ValueError(f"Index de oprire invalid sau duplicat pentru cursa {trip_id}.")

        rows[index] = row

    return rows


# --- Scriere: evenimentele cursei -------------------------------------------------------


def record_depot_arrival(path, trip_id, arrival):
    """Intrarea camionului în depozitul de plecare (coloana depot_arrival din Curse)."""
    with edit_workbook(path) as workbook:
        if "Curse" not in workbook.sheetnames:
            raise ValueError("Lipsește foaia Curse.")
        ws = workbook["Curse"]
        pos = columns(ws, ("trip_id",))
        column = optional_column(ws, pos, "depot_arrival") + 1
        for row_idx in range(2, ws.max_row + 1):
            val = ws.cell(row_idx, pos["trip_id"] + 1).value
            if val is not None and str(val).strip() == str(trip_id).strip():
                ws.cell(row_idx, column).value = arrival
                return
        raise ValueError(f"Nu am găsit cursa {trip_id} în foaia Curse.")


def set_departure_time(path, trip_id, departure_time):
    if departure_time is not None and not isinstance(departure_time, datetime):
        raise ValueError("departure_time trebuie să fie un obiect datetime sau None.")
    with edit_workbook(path) as workbook:
        if "Curse" not in workbook.sheetnames:
            raise ValueError("Lipsește foaia Curse.")
        ws = workbook["Curse"]
        pos = columns(ws, ("trip_id", "departure_time"))
        for row_idx in range(2, ws.max_row + 1):
            val = ws.cell(row_idx, pos["trip_id"] + 1).value
            if val is not None and str(val).strip() == str(trip_id).strip():
                ws.cell(row_idx, pos["departure_time"] + 1).value = departure_time
                return
        raise ValueError(f"Nu am găsit cursa {trip_id} în foaia Curse.")


def initialize_trip(path, trip_id, travel_minutes=None):
    """Generează din nou opririle doar pentru cursa indicată."""
    with edit_workbook(path) as workbook:
        if "Opriri" not in workbook.sheetnames:
            raise ValueError("Lipsește foaia Opriri.")

        trip, data = load_trip(workbook, trip_id)
        if trip.departure_time is None:
            raise ValueError("departure_time trebuie să fie o celulă Excel cu dată și oră.")

        stops = workbook["Opriri"]
        positions = columns(stops, STOP_FIELDS)
        destinations = "".join(stop.location.location for stop in trip.opriri)

        if travel_minutes is None:
            locations = {stop.location.location: stop.location for stop in trip.opriri}
            locations[trip.origin.location] = trip.origin
            travel_minutes = osrm_travel_minutes(
                locations, trip.origin.location, destinations
            )

        schedule = calculate_etas(
            trip.origin.location, trip.departure_time, destinations, travel_minutes
        )

        id_column = positions["trip_id"] + 1
        previous_rows = [
            cell.row for (cell,) in stops.iter_rows(
                min_row=2, min_col=id_column, max_col=id_column
            )
            if cell.value is not None and str(cell.value).strip() == trip.trip_id
        ]

        margin_index = margin_column(stops, positions)
        last_column = stops.max_column

        for row_number in previous_rows:
            for column_number in range(1, last_column + 1):
                stops.cell(row_number, column_number).value = None

        updated_at = datetime.now()
        for index, _, eta in schedule:
            stop = trip.opriri[index - 1]
            stop.eta = eta
            stop.updated_at = updated_at

            values = (
                data["trip_id"], index, stop.location.location, stop.eta,
                stop.actual_arrival, stop.status, stop.updated_at,
            )
            row_number = (
                previous_rows[index - 1] if index <= len(previous_rows)
                else stops.max_row + 1
            )

            for field, value in zip(STOP_FIELDS, values):
                stops.cell(row_number, positions[field] + 1).value = value

            write_eta_margin(stops, row_number, margin_index, eta, trip.departure_time)

        return schedule


def confirm_arrival(path, trip_id, stop_index, actual_arrival, travel_minutes=None):
    """Sosirea doar se înregistrează; ETA-urile următoare se recalculează abia la ieșire (confirm_exit).

    travel_minutes rămâne în semnătură pentru apelurile existente din controller.
    """
    if not isinstance(actual_arrival, datetime) or actual_arrival.tzinfo is not None:
        raise ValueError("Introdu data și ora locală a sosirii, fără fus orar.")

    with edit_workbook(path) as workbook:
        if "Opriri" not in workbook.sheetnames:
            raise ValueError("Lipsește foaia Opriri.")

        stops = workbook["Opriri"]
        positions = columns(stops, STOP_FIELDS)
        trip_rows = stored_stop_rows(stops, positions, trip_id)

        if stop_index not in trip_rows:
            raise ValueError(f"Oprirea {stop_index} nu există pentru cursa {trip_id}.")
        if sorted(trip_rows) != list(range(1, len(trip_rows) + 1)):
            raise ValueError(f"Indicii opririlor nu sunt consecutivi pentru cursa {trip_id}.")

        current = trip_rows[stop_index]
        status = current[positions["status"]].value
        if status == "arrived":
            raise ValueError(f"Oprirea {stop_index} a fost deja confirmată.")

        earlier = [trip_rows[index] for index in range(1, stop_index)]
        if any(row[positions["status"]].value != "arrived" for row in earlier):
            raise ValueError("Confirmă întâi opririle anterioare, în ordinea din cursă.")

        if earlier:
            previous_arrival = earlier[-1][positions["actual_arrival"]].value
            if not isinstance(previous_arrival, datetime) or actual_arrival < previous_arrival:
                raise ValueError("Ora sosirii trebuie să fie cel puțin ora confirmării anterioare.")

        later = [trip_rows[index] for index in range(stop_index + 1, len(trip_rows) + 1)]
        if status != "pending" or any(row[positions["status"]].value != "pending" for row in later):
            raise ValueError(f"Status inconsistent pentru opririle cursei {trip_id}.")

        current[positions["actual_arrival"]].value = actual_arrival
        current[positions["status"]].value = "arrived"
        current[positions["updated_at"]].value = datetime.now()
        return []


def confirm_exit(path, trip_id, stop_index, departure, travel_minutes=None):
    """Ieșirea de la o oprire: recalculează ETA-urile opririlor următoare pornind de la ora ieșirii."""
    if not isinstance(departure, datetime) or departure.tzinfo is not None:
        raise ValueError("Introdu data și ora locală a ieșirii, fără fus orar.")

    with edit_workbook(path) as workbook:
        if "Opriri" not in workbook.sheetnames:
            raise ValueError("Lipsește foaia Opriri.")

        stops = workbook["Opriri"]
        positions = columns(stops, STOP_FIELDS)
        trip_rows = stored_stop_rows(stops, positions, trip_id)

        current = trip_rows.get(stop_index)
        if current is None or current[positions["status"]].value != "arrived":
            raise ValueError(f"Oprirea {stop_index} a cursei {trip_id} nu are sosirea confirmată.")
        arrival = current[positions["actual_arrival"]].value
        if isinstance(arrival, datetime) and departure < arrival:
            raise ValueError("Ora ieșirii nu poate fi înaintea orei de sosire.")
        later = range(stop_index + 1, len(trip_rows) + 1)
        if any(trip_rows[index][positions["status"]].value != "pending" for index in later):
            raise ValueError(f"Status inconsistent pentru opririle cursei {trip_id}.")
        departed = stops.cell(current[0].row, optional_column(stops, positions, "actual_departure") + 1)
        if departed.value is not None:
            raise ValueError(f"Ieșirea de la oprirea {stop_index} a fost deja înregistrată.")
        departed.value = departure

        return reschedule_after(workbook, stops, positions, trip_rows, stop_index, departure, travel_minutes)


def reschedule_after(workbook, stops, positions, trip_rows, stop_index, start_time, travel_minutes=None):
    """Recalculează ETA-urile și marjele opririlor de după stop_index, plecând de acolo la start_time."""
    later = [trip_rows[index] for index in range(stop_index + 1, len(trip_rows) + 1)]
    location = trip_rows[stop_index][positions["location"]].value
    remaining = "".join(row[positions["location"]].value for row in later)

    if travel_minutes is None and remaining:
        if "Locatii" not in workbook.sheetnames:
            raise ValueError("Lipsește foaia Locatii.")

        locations = load_locations(workbook["Locatii"])
        travel_minutes = osrm_travel_minutes(locations, location, remaining)

    schedule = calculate_etas(
        location, start_time, remaining, travel_minutes,
        first_stop_index=stop_index + 1,
    )

    if schedule:
        updated_at = datetime.now()
        margin_index = margin_column(stops, positions)
        for index, _, eta in schedule:
            eta_cell = trip_rows[index][positions["eta"]]
            eta_cell.value = eta
            trip_rows[index][positions["updated_at"]].value = updated_at
            write_eta_margin(stops, eta_cell.row, margin_index, eta, start_time)

    return schedule


def fill_eta_margins(path, trip_id):
    """Completează marjele din ETA-urile deja salvate, fără apel OSRM."""
    with edit_workbook(path) as workbook:
        data = trip_data(workbook, trip_id)
        reference_time = data.get("departure_time")

        if "Opriri" not in workbook.sheetnames:
            raise ValueError("Lipsește foaia Opriri.")

        stops = workbook["Opriri"]
        positions = columns(stops, STOP_FIELDS)
        rows = stored_stop_rows(stops, positions, trip_id)

        if not rows:
            raise ValueError(f"Cursa {trip_id} nu are opriri inițializate.")

        margin_index = margin_column(stops, positions)

        for index in sorted(rows):
            row = rows[index]
            eta_cell = row[positions["eta"]]
            write_eta_margin(stops, eta_cell.row, margin_index, eta_cell.value, reference_time)

            if row[positions["status"]].value == "arrived":
                reference_time = row[positions["actual_arrival"]].value

        return len(rows)


if __name__ == "__main__":
    parser = ArgumentParser(
        description="Regenerează opririle unei curse sau confirmă o sosire."
    )
    parser.add_argument("trip_id")
    actions = parser.add_mutually_exclusive_group()
    actions.add_argument("--arrive", type=int, metavar="STOP_INDEX")
    actions.add_argument(
        "--fill-margins", action="store_true",
        help="Completează marja pentru ETA-urile deja salvate.",
    )
    parser.add_argument("--at", metavar="YYYY-MM-DD HH:MM")
    parser.add_argument("--fixed", action="store_true", help="Folosește timpii ficși de test.")
    args = parser.parse_args()

    if (args.arrive is None) != (args.at is None):
        parser.error("--arrive și --at se folosesc împreună.")

    travel_minutes = {("c", "a"): 10, ("a", "b"): 15, ("b", "a"): 20} if args.fixed else None
    path = Path(__file__).with_name("Curse.xlsx")

    try:
        if args.fill_margins:
            count = fill_eta_margins(path, args.trip_id)
            print(f"Marja de 15% a fost salvată pentru {count} opriri din {args.trip_id}.")
            parser.exit()

        if args.arrive is None:
            schedule = initialize_trip(path, args.trip_id, travel_minutes)
        else:
            arrival = datetime.strptime(args.at, "%Y-%m-%d %H:%M")
            schedule = confirm_arrival(
                path, args.trip_id, args.arrive, arrival, travel_minutes
            )
            print(f"Sosire confirmată pentru {args.trip_id}, oprirea {args.arrive}. ETA-urile se recalculează la ieșire.")

    except (OSError, ValueError) as error:
        parser.exit(1, f"{error}\n")

    for index, location, eta in schedule:
        print(index, location, eta.strftime("%Y-%m-%d %H:%M"))
