import json
import secrets
from collections.abc import Callable

from fastapi import APIRouter, Header, HTTPException, Query

from ..brands import snapshot_fields
from ..robots.store import RobotStore
from .credentials import BridgeCredentials
from ..snapshots import Snapshot


def telemetry_router(robots: RobotStore, credentials: BridgeCredentials, view: Callable[[dict], dict]):
    router = APIRouter(prefix='/api/v1')

    @router.get('/robots/{robot_id}/telemetry')
    def telemetry(robot_id: str, limit: int = Query(default=60, ge=1, le=1000)):
        robot, rows = robots.history(robot_id, limit)
        result = []
        for row in rows:
            snapshot = json.loads(row['payload'])
            snapshot.update(snapshot_fields(robot, snapshot, live=False))
            result.append({'received_at': row['received_at'], **snapshot})
        return result

    @router.post('/robots/{robot_id}/telemetry')
    def ingest(robot_id: str, data: Snapshot, x_bridge_token: str = Header(default='')):
        if not secrets.compare_digest(x_bridge_token, credentials.default_token()):
            raise HTTPException(401, '采集服务令牌无效')
        if robots.get(robot_id)['source'] != 'real':
            raise HTTPException(409, '演示设备不接受真实采集数据')
        robots.save_snapshot(robot_id, data)
        return view(robots.get(robot_id))

    return router
