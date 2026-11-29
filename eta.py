import dataclasses
from datetime import datetime, timedelta
from re import fullmatch

def calculate_etas(origin, departure_time, destinations, travel_minutes,
                   first_stop_index=1):
    if not fullmatch(r"[a-z]{0,15}", destinations):
        raise ValueError("Destinatiile trebuie sa aiba cel mult 15 litere a-z")

    current_location=origin
    current_time=departure_time
    stops=[]

    for stop_index, location in enumerate(destinations,start=first_stop_index):
        if location==current_location:
            minutes=0

        else:
            segment=(current_location, location)
            if segment not in travel_minutes:
                raise ValueError(f"Lipseste timpul pentru{current_location}->{location}.")
            minutes=travel_minutes[segment]

        current_time+=timedelta(minutes=minutes)
        stops.append((stop_index, location, current_time))
        current_location=location
    return stops

if __name__ == "__main__":
    travel_minutes={
        ("c", "a"): 10,
        ("a", "b"): 15,
        ("b", "a"): 20,
    }

    destinations="aba"
    departure_time=datetime(2026, 11, 27, 9, 0)

    initial_stops=calculate_etas("c", departure_time, destinations, travel_minutes)

    for index, location, eta in initial_stops:
        print(index, location, eta.strftime("%H:%M"))

    confirmed_stop_index=2
    actual_arrival=datetime(2026, 11, 27, 9, 32)

    updated_stops=calculate_etas(
        origin=destinations[confirmed_stop_index-1],
        departure_time=actual_arrival,
        destinations=destinations[confirmed_stop_index:],
        travel_minutes=travel_minutes,
        first_stop_index=confirmed_stop_index+1
    )

    assert updated_stops==[(3,"a", datetime(2026, 11, 27, 9, 52))]
    print("test trecut: oprirea 3 la momentul 9:52")