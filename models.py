from dataclasses import dataclass, field
from datetime import datetime


@dataclass
class Locatie:
    location: str
    address: str | None = None
    latitude: float | None = None
    longitude: float | None = None


@dataclass
class Oprire:
    stop_index: int
    location: Locatie
    eta: datetime | None = None
    actual_arrival: datetime | None = None
    status: str = "pending"
    updated_at: datetime | None = None
    error_margin: float | None = None


@dataclass
class Cursa:
    trip_id: str
    plate: str
    origin: Locatie
    departure_time: datetime | None = None
    opriri: list[Oprire] = field(default_factory=list)

    def urmatoarea_oprire(self) -> Oprire | None:
        return next(
            (oprire for oprire in self.opriri if oprire.status == "pending"),
            None,
        )