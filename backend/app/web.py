import re
from pathlib import Path

from fastapi import APIRouter, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from .common import now
from .config import ROOT


VERSION = '0.1.0'


class Frontend:
    def __init__(self, directory: Path):
        self.directory = directory
        self.index = directory / 'index.html'

    def build_id(self):
        try:
            stat = self.index.stat()
            key = (stat.st_mtime_ns, stat.st_size)
            cached = getattr(self, '_build', None)
            if cached and cached[0] == key:
                return cached[1]
            text = self.index.read_text(encoding='utf-8')
        except OSError:
            return None
        match = re.search(r'/assets/([^"\']+\.js)', text)
        value = match.group(1) if match else str(stat.st_mtime_ns)
        self._build = (key, value)
        return value

    def install(self, app: FastAPI):
        assets = self.directory / 'assets'
        if assets.is_dir():
            app.mount('/assets', StaticFiles(directory=assets), name='assets')

        @app.get('/{path:path}', include_in_schema=False)
        def spa(path: str):
            if path.startswith('api/'):
                raise HTTPException(404, '接口不存在')
            if path == 'favicon.svg':
                icon = self.directory / 'favicon.svg'
                if not icon.is_file():
                    raise HTTPException(404, '图标文件不存在')
                return FileResponse(icon)
            if not self.index.is_file():
                raise HTTPException(503, '前端文件不存在；如果移动过项目目录，请在新目录重启服务。')
            return FileResponse(self.index, headers={'Cache-Control': 'no-store'})


def health_router(frontend: Frontend):
    router = APIRouter(prefix='/api/v1')

    @router.get('/health')
    def health(request: Request):
        subscriber = getattr(request.app.state, 'mqtt', None)
        return {
            'status': 'ok', 'name': 'WonderMeet', 'version': VERSION, 'mode': 'local', 'time': now(),
            'project_root': str(ROOT), 'frontend_ready': frontend.index.is_file(),
            'frontend_build': frontend.build_id(),
            'mqtt': subscriber.status() if subscriber else {'enabled': False},
        }

    return router
