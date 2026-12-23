from __future__ import annotations

import json
import os
import uuid
from datetime import datetime
from typing import Any, Protocol

from google.oauth2 import service_account
from googleapiclient.discovery import build

SCOPES = ["https://www.googleapis.com/auth/calendar"]
TIMEZONE = "America/Guatemala"


class CalendarClient(Protocol):
    def get_busy_slots(
        self, sucursal_id: int, inicio: datetime, fin: datetime
    ) -> list[tuple[datetime, datetime]]: ...
    def create_event(
        self,
        sucursal_id: int,
        summary: str,
        inicio: datetime,
        fin: datetime,
        cita_id: int,
    ) -> str: ...
    def delete_event(self, sucursal_id: int, event_id: str) -> None: ...
    def mark_attendance(
        self, sucursal_id: int, event_id: str, asistio: bool
    ) -> None: ...


class GoogleCalendarClient:
    def __init__(self, credentials_path: str, calendar_ids: dict[int, str]):
        creds = service_account.Credentials.from_service_account_file(
            credentials_path, scopes=SCOPES
        )
        self.service = build("calendar", "v3", credentials=creds, cache_discovery=False)
        self.calendar_ids = calendar_ids

    def _cal_id(self, sucursal_id: int) -> str:
        if sucursal_id not in self.calendar_ids:
            raise ValueError(
                f"No hay calendario configurado para la sucursal {sucursal_id}"
            )
        return self.calendar_ids[sucursal_id]

    def get_busy_slots(
        self, sucursal_id: int, inicio: datetime, fin: datetime
    ) -> list[tuple[datetime, datetime]]:
        cal_id = self._cal_id(sucursal_id)
        body = {
            "timeMin": inicio.isoformat(),
            "timeMax": fin.isoformat(),
            "timeZone": TIMEZONE,
            "items": [{"id": cal_id}],
        }
        res = self.service.freebusy().query(body=body).execute()
        busy = res.get("calendars", {}).get(cal_id, {}).get("busy", [])
        return [
            (datetime.fromisoformat(b["start"]), datetime.fromisoformat(b["end"]))
            for b in busy
        ]

    def create_event(
        self,
        sucursal_id: int,
        summary: str,
        inicio: datetime,
        fin: datetime,
        cita_id: int,
    ) -> str:
        cal_id = self._cal_id(sucursal_id)
        event = {
            "summary": summary,
            "start": {"dateTime": inicio.isoformat(), "timeZone": TIMEZONE},
            "end": {"dateTime": fin.isoformat(), "timeZone": TIMEZONE},
            "extendedProperties": {"private": {"cita_id": str(cita_id)}},
        }
        created = self.service.events().insert(calendarId=cal_id, body=event).execute()
        return created["id"]

    def delete_event(self, sucursal_id: int, event_id: str) -> None:
        cal_id = self._cal_id(sucursal_id)
        self.service.events().delete(calendarId=cal_id, eventId=event_id).execute()

    def mark_attendance(self, sucursal_id: int, event_id: str, asistio: bool) -> None:
        cal_id = self._cal_id(sucursal_id)
        estado = "ASISTIÓ" if asistio else "NO ASISTIÓ"
        ev = self.service.events().get(calendarId=cal_id, eventId=event_id).execute()
        ev["description"] = f"Asistencia registrada: {estado}"
        ev.setdefault("extendedProperties", {}).setdefault("private", {})["asistio"] = (
            str(asistio).lower()
        )
        self.service.events().update(
            calendarId=cal_id, eventId=event_id, body=ev
        ).execute()


class MockCalendarClient:
    """Cliente simulado para pruebas unitarias y CI sin credenciales de Google."""

    def __init__(self, fail_on_create: bool = False):
        self.fail_on_create = fail_on_create
        self.events: dict[str, dict[str, Any]] = {}

    def get_busy_slots(
        self, sucursal_id: int, inicio: datetime, fin: datetime
    ) -> list[tuple[datetime, datetime]]:
        slots = []
        for ev in self.events.values():
            if (
                ev["sucursal_id"] == sucursal_id
                and ev["inicio"] < fin
                and ev["fin"] > inicio
            ):
                slots.append((ev["inicio"], ev["fin"]))
        return slots

    def create_event(
        self,
        sucursal_id: int,
        summary: str,
        inicio: datetime,
        fin: datetime,
        cita_id: int,
    ) -> str:
        if self.fail_on_create:
            raise RuntimeError("Error simulado de Google Calendar API")
        ev_id = f"mock_{uuid.uuid4().hex[:10]}"
        self.events[ev_id] = {
            "sucursal_id": sucursal_id,
            "summary": summary,
            "inicio": inicio,
            "fin": fin,
            "cita_id": cita_id,
            "asistio": None,
        }
        return ev_id

    def delete_event(self, sucursal_id: int, event_id: str) -> None:
        self.events.pop(event_id, None)

    def mark_attendance(self, sucursal_id: int, event_id: str, asistio: bool) -> None:
        if event_id in self.events:
            self.events[event_id]["asistio"] = asistio


def build_calendar_client() -> CalendarClient:
    if os.getenv("USE_MOCK_CALENDAR", "false").lower() == "true":
        return MockCalendarClient()
    creds_path = os.getenv("GOOGLE_CREDENTIALS_PATH", "./credentials.json")
    raw_ids = os.getenv("GOOGLE_CALENDAR_IDS", "{}")
    cal_ids = {int(k): v for k, v in json.loads(raw_ids).items()}
    return GoogleCalendarClient(creds_path, cal_ids)
