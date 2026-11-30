from datetime import datetime, timedelta

DEFAULT_TIME_SPEED = 30.0


class SimClock:
    def __init__(self, start_time: datetime | None = None, speed: float = DEFAULT_TIME_SPEED):
        self._current = start_time or datetime.now()
        self._last_real = datetime.now()
        self.speed = max(0.0, float(speed))

    def now(self) -> datetime:
        real_now = datetime.now()
        self._current += (real_now - self._last_real) * self.speed
        self._last_real = real_now
        return self._current.replace(microsecond=0)

    def set_time(self, dt: datetime) -> datetime:
        self._current = dt
        self._last_real = datetime.now()
        return self.now()

    def set_speed(self, speed: float) -> float:
        self.now()
        self.speed = max(0.0, float(speed))
        return self.speed

    def advance(self, *, minutes: float = 0, seconds: float = 0, hours: float = 0) -> datetime:
        self.now()
        self._current += timedelta(hours=hours, minutes=minutes, seconds=seconds)
        return self.now()
