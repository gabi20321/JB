import json
from math import isfinite
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen
import ssl
import certifi


TABLE_URL = "https://routing.openstreetmap.de/routed-car/table/v1/driving"
def osrm_travel_minutes(locations, origin, destinations):
    """Returnează duratele în minute pentru segmentele din ordinea dată."""
    route = [origin, *destinations]
    segments = {
        (start, end)
        for start, end in zip(route, route[1:])
        if start != end
    }
    if not segments:
        return {}

    codes = list(dict.fromkeys(route))
    coordinates = []
    for code in codes:
        location = locations.get(code)
        if location is None:
            raise ValueError(f"Codul {code!r} lipsește din Locatii.")
        lat, lon = location.latitude, location.longitude
        if lat is None or lon is None or not (-90 <= lat <= 90 and -180 <= lon <= 180):
            raise ValueError(f"Completează coordonatele valide pentru {code!r} în Locatii.")
        coordinates.append(f"{lon:.7f},{lat:.7f}")

    url = f"{TABLE_URL}/{';'.join(coordinates)}?annotations=duration"
    request = Request(url, headers={"User-Agent": "TruckETA-student-project/1.0"})
    try:
        context = ssl.create_default_context(cafile=certifi.where())
        with urlopen(request, timeout=15, context=context) as response:
            data = json.load(response)
    except HTTPError as error:
        raise ValueError(f"OSRM a răspuns cu HTTP {error.code}.") from error
    except (OSError, URLError) as error:
        raise ValueError(f"Conexiunea cu OSRM a eșuat: {error}") from error
    except ValueError as error:
        raise ValueError("OSRM a trimis un răspuns JSON invalid.") from error

    if not isinstance(data, dict) or data.get("code") != "Ok":
        code = data.get("code", "necunoscut") if isinstance(data, dict) else "necunoscut"
        raise ValueError(f"OSRM nu a returnat timpii de drum ({code}).")

    index = {code: i for i, code in enumerate(codes)}
    minutes = {}
    for start, end in segments:
        try:
            seconds = data["durations"][index[start]][index[end]]
        except (KeyError, IndexError, TypeError) as error:
            raise ValueError("Matricea de durate OSRM este incompletă.") from error
        if type(seconds) not in (int, float) or not isfinite(seconds) or seconds < 0:
            raise ValueError(f"OSRM nu a găsit un traseu valid pentru {start} → {end}.")
        minutes[start, end] = seconds / 60
    return minutes