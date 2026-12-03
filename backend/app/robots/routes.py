from collections.abc import Awaitable, Callable

from fastapi import APIRouter, HTTPException

from .models import RobotCreate, RobotUpdate
from .store import RobotConflict, RobotStore


def robot_router(
    store: RobotStore,
    view: Callable[[dict], dict],
    refresh_robot: Callable[[str], Awaitable[dict]],
    update_demo: Callable[[], None],
):
    router = APIRouter(prefix='/api/v1')

    @router.get('/robots')
    def robots(brand: str | None = None):
        return [view(row) for row in store.list(brand)]

    @router.post('/robots', status_code=201)
    async def create_robot(data: RobotCreate):
        try:
            robot_id = store.create(data)
        except RobotConflict as exc:
            raise HTTPException(409, str(exc)) from exc
        if data.source == 'demo':
            update_demo()
        return view(store.get(robot_id))

    @router.get('/robots/{robot_id}')
    def robot(robot_id: str):
        return view(store.get(robot_id))

    @router.post('/robots/{robot_id}/refresh')
    async def refresh(robot_id: str):
        return view(await refresh_robot(robot_id))

    @router.patch('/robots/{robot_id}')
    def update_robot(robot_id: str, data: RobotUpdate):
        store.update(robot_id, data)
        return view(store.get(robot_id))

    @router.delete('/robots/{robot_id}', status_code=204)
    def delete_robot(robot_id: str):
        store.delete(robot_id)

    return router
