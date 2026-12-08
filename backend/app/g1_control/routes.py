from fastapi import APIRouter, HTTPException

from .models import CommandRequest, SessionRequest, StopRequest, TakeoverRequest
from .service import G1ControlError, G1ControlService


def g1_control_router(service: G1ControlService):
    router = APIRouter(prefix='/api/v1/g1')

    def run(work, *args):
        try:
            return work(*args)
        except G1ControlError as exc:
            raise HTTPException(exc.status_code, exc.detail) from exc

    @router.get('/robots/{robot_id}/control')
    def status(robot_id: str):
        return run(service.status, robot_id)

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

    @router.get('/robots/{robot_id}/control/acks/{sequence}')
    def acknowledgement(robot_id: str, sequence: int, session_id: str):
        if sequence < 0 or not 1 <= len(session_id) <= 128:
            raise HTTPException(422, '无效的 ACK 查询参数')
        return run(service.acknowledgement, robot_id, session_id, sequence)

    return router
