"""Validated company business-hour snapshots, evaluated with the trusted cell clock."""
from __future__ import annotations

import re
from datetime import date, datetime, timezone
from typing import Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError, available_timezones

from pydantic import BaseModel, ConfigDict, Field, StrictInt, model_validator

IANA_TIMEZONES = available_timezones()


class TimeWindow(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    start_minute: StrictInt = Field(ge=0, lt=1440)
    end_minute: StrictInt = Field(gt=0, le=1440)

    @model_validator(mode="after")
    def ordered(self) -> TimeWindow:
        if self.start_minute >= self.end_minute:
            raise ValueError("windows must end after they start")
        return self


class WeeklyWindow(TimeWindow):
    day: StrictInt = Field(ge=0, le=6)


def _nonoverlapping(windows: tuple[TimeWindow, ...]) -> None:
    ordered = sorted(windows, key=lambda window: window.start_minute)
    if any(left.end_minute > right.start_minute for left, right in zip(ordered, ordered[1:])):
        raise ValueError("windows overlap")


class HoursException(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    date: str = Field(pattern=r"^\d{4}-\d{2}-\d{2}$")
    windows: tuple[TimeWindow, ...] = Field(max_length=48)

    @model_validator(mode="after")
    def valid_day(self) -> HoursException:
        date.fromisoformat(self.date)
        _nonoverlapping(self.windows)
        return self


class ClosedDestination(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    type: Literal["extension", "queue", "announcement", "hangup"]
    target: str | None

    @model_validator(mode="after")
    def valid_target(self) -> ClosedDestination:
        patterns = {"extension": r"[0-9]{2,10}", "queue": r"[1-9][0-9]{0,9}", "announcement": r"unavailable|try_later|closed"}
        if self.type == "hangup":
            if self.target is not None:
                raise ValueError("hangup takes no target")
        elif self.target is None or re.fullmatch(patterns[self.type], self.target) is None:
            raise ValueError("invalid closed destination")
        return self


class BusinessHoursRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    revision: StrictInt = Field(gt=0)
    database: str = Field(min_length=1, max_length=64)
    timezone: str = Field(min_length=1, max_length=100)
    weekly: tuple[WeeklyWindow, ...] = Field(max_length=336)
    exceptions: tuple[HoursException, ...] = Field(max_length=366)
    closed_destination: ClosedDestination | None

    @model_validator(mode="after")
    def valid_schedule(self) -> BusinessHoursRequest:
        if (self.timezone in {"Factory", "localtime", "posixrules"}
                or re.fullmatch(r"[A-Za-z0-9_+/-]+", self.timezone) is None
                or self.timezone not in IANA_TIMEZONES):
            raise ValueError("unknown IANA timezone")
        try:
            ZoneInfo(self.timezone)
        except (ValueError, ZoneInfoNotFoundError) as error:
            raise ValueError("unknown IANA timezone") from error
        for day in range(7):
            _nonoverlapping(tuple(window for window in self.weekly if window.day == day))
        if len({item.date for item in self.exceptions}) != len(self.exceptions):
            raise ValueError("duplicate exception date")
        return self

    def snapshot(self, tenant_id: str, company_id: int) -> BusinessHoursRow:
        return BusinessHoursRow(tenant_id=tenant_id, company_id=company_id, **self.model_dump())


class BusinessHoursRow(BusinessHoursRequest):
    tenant_id: str
    company_id: StrictInt = Field(gt=0)

    def is_open(self, now: float) -> bool:
        local = datetime.fromtimestamp(now, timezone.utc).astimezone(ZoneInfo(self.timezone))
        exception = next((item for item in self.exceptions if item.date == local.date().isoformat()), None)
        windows = exception.windows if exception is not None else tuple(window for window in self.weekly if window.day == local.weekday())
        minute = local.hour * 60 + local.minute
        return any(window.start_minute <= minute < window.end_minute for window in windows)
