from fastapi import APIRouter, HTTPException

from .models import (
    CommandRequest, GroupCommandRequest, GroupCommandResult, GroupControlStatus,
    SessionRequest, StopRequest, TakeoverRequest,
)
from .service import ControlError, ControlService


def control_router(service: ControlService, zq_events=None):
    router = APIRouter(prefix='/api/v1')

    def run(work, *args, **kwargs):
        try:
            return work(*args, **kwargs)
        except ControlError as exc:
            raise HTTPException(exc.status_code, exc.detail) from exc

    @router.get('/control/group', response_model=GroupControlStatus)
    def group_status(brand: str = 'hightorque'):
        return run(service.group_status, brand)

    @router.post('/control/group/commands', response_model=GroupCommandResult)
    def group_command(data: GroupCommandRequest):
        return run(service.group_command, data)

    @router.get('/robots/{robot_id}/control')
    def control_status(robot_id: str):
        return run(service.status, robot_id)

    if zq_events is not None:
        @router.get('/robots/{robot_id}/control/combo-status')
        def combo_status(robot_id: str):
            try:
                return zq_events.status(robot_id)
            except ValueError as exc:
                raise HTTPException(404, str(exc)) from exc

    @router.post('/robots/{robot_id}/control/takeover')
    def takeover(robot_id: str, data: TakeoverRequest | None = None):
        return run(service.takeover, robot_id, data.operator if data else None)

    @router.post('/robots/{robot_id}/control/heartbeat')
    def heartbeat(robot_id: str, data: SessionRequest):
        return run(service.heartbeat, robot_id, data.session_id)

    @router.post('/robots/{robot_id}/control/commands')
    def command(robot_id: str, data: CommandRequest):
        return run(service.command, robot_id, data)

    @router.post('/robots/{robot_id}/control/stop')
    def stop(robot_id: str, data: StopRequest | None = None):
        return run(service.stop, robot_id, data.session_id if data else None)

    @router.post('/robots/{robot_id}/control/release', status_code=204)
    def release(robot_id: str, data: SessionRequest):
        run(service.release, robot_id, data.session_id)
        return None

    return router
