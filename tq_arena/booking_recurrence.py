"""Generate a bounded series in the selected calendar's local time."""
from datetime import datetime, timedelta
from typing import Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import BaseModel, ConfigDict, Field


class RepeatBooking(BaseModel):
    model_config = ConfigDict(extra="forbid")
    frequency: Literal["daily", "weekdays", "weekly"]
    count: int = Field(ge=2, le=24, strict=True)
    timezone: str = Field(min_length=1, max_length=80)

    def later_windows(self, starts, ends):
        try:
            zone = ZoneInfo(self.timezone)
            first = datetime.fromtimestamp(starts, zone).replace(tzinfo=None)
            last = datetime.fromtimestamp(ends, zone).replace(tzinfo=None)
            if self.frequency == "weekdays" and first.weekday() >= 5:
                raise ValueError("Choose a weekday for the first booking")
            windows = []
            days = 0
            while len(windows) < self.count - 1:
                days += 7 if self.frequency == "weekly" else 1
                shift = timedelta(days=days)
                local = first + shift
                if self.frequency == "weekdays" and local.weekday() >= 5:
                    continue
                windows.append((local_epoch(local, zone), local_epoch(last + shift, zone)))
            return windows
        except (ZoneInfoNotFoundError, OSError, OverflowError) as exc:
            raise ValueError("Choose a supported time zone and booking dates") from exc


def local_epoch(value, zone):
    epoch = value.replace(tzinfo=zone).timestamp()
    if datetime.fromtimestamp(epoch, zone).replace(tzinfo=None) != value:
        raise ValueError(f"{value:%b %d %H:%M} does not exist in this time zone. Choose another booking time.")
    return epoch
