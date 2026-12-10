"""HTTP surface for scheduled action sequences."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Response

from .models import ScheduleCreate, ScheduleStopRequest
from .service import ScheduleError, ScheduleService


def schedule_router(service: ScheduleService) -> APIRouter:
    router = APIRouter(prefix='/api/v1', tags=['schedules'])

    def fail(exc: ScheduleError):
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

    @router.get('/schedules/catalog')
    def catalog():
        return service.catalog()

    @router.get('/schedules')
    def list_schedules():
        return service.list()

    @router.post('/schedules', status_code=201)
    def create_schedule(payload: ScheduleCreate):
        try:
            return service.create(payload)
        except ScheduleError as exc:
            fail(exc)

    @router.get('/schedules/{schedule_id}')
    def get_schedule(schedule_id: str):
        try:
            return service.get(schedule_id)
        except ScheduleError as exc:
            fail(exc)

    @router.put('/schedules/{schedule_id}')
    def update_schedule(schedule_id: str, payload: ScheduleCreate):
        try:
            return service.update(schedule_id, payload)
        except ScheduleError as exc:
            fail(exc)

    @router.delete('/schedules/{schedule_id}', status_code=204)
    def delete_schedule(schedule_id: str):
        try:
            service.delete(schedule_id)
        except ScheduleError as exc:
            fail(exc)
        return Response(status_code=204)

    @router.post('/schedules/{schedule_id}/start')
    def start_schedule(schedule_id: str):
        try:
            return service.start_now(schedule_id)
        except ScheduleError as exc:
            fail(exc)

    @router.post('/schedules/{schedule_id}/stop')
    def stop_schedule(schedule_id: str, payload: ScheduleStopRequest | None = None):
        try:
            return service.stop(
                schedule_id, payload.operator if payload is not None else None
            )
        except ScheduleError as exc:
            fail(exc)

    return router
