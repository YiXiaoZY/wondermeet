from functools import partial

import httpx
from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from .band.link import SerialLink
from .band.profiles import DEFAULT_BAND
from .band.routes import band_router
from .band.service import BandService
from .brands.routes import router as brand_router
from .cameras import CameraStore, camera_router as venue_camera_router
from .config import Settings
from .control.routes import control_router
from .control.service import ControlService
from .control.zq_events import ZQComboEvents
from .database import Database
from .demo import DemoService, demo_router
from .g1_control.routes import g1_control_router
from .g1_control.service import G1ControlService
from .lifecycle import application_lifespan, create_g1_ack_subscriber, create_subscriber
from .robots.routes import robot_router
from .robots.store import RobotNotFound, RobotStore
from .robots.views import robot_view
from .schedules.routes import schedule_router
from .schedules.service import ScheduleService
from .telemetry.credentials import BridgeCredentials
from .telemetry.legacy_http import LegacyPoller
from .telemetry.mqtt import MQTTIngest
from .telemetry.routes import telemetry_router
from .venue_nvr import NvrClient
from .venue_video import Go2rtcGateway
from .video import FrameStore, camera_router as robot_camera_router
from .web import VERSION, Frontend, health_router


def create_app(
    settings: Settings | None = None,
    *,
    http_transport: httpx.AsyncBaseTransport | None = None,
    subscriber_factory=create_subscriber,
    control_publisher=None,
    g1_ack_subscriber_factory=create_g1_ack_subscriber,
    band_link=None,
) -> FastAPI:
    settings = settings if settings is not None else Settings.from_env()
    database = Database(settings.data_dir)
    robots = RobotStore(database)
    cameras = CameraStore(database)
    venue_video = Go2rtcGateway(settings, cameras, http_transport)
    venue_nvr = NvrClient(settings, http_transport)
    credentials = BridgeCredentials(database, dict(settings.bridge_env))
    demo = DemoService(robots)
    poller = LegacyPoller(robots, settings.mqtt_enabled, http_transport)
    ingest = MQTTIngest(robots, credentials, settings.mqtt_prefix)
    zq_events = ZQComboEvents(robots, credentials, settings.mqtt_prefix)
    ingest.event_handler = zq_events
    frontend = Frontend(settings.frontend_dir)
    view = partial(
        robot_view, mqtt_enabled=settings.mqtt_enabled, control_enabled=settings.control_enabled
    )
    control = ControlService(robots, credentials, settings, view, publisher=control_publisher)
    schedules = ScheduleService(robots, control, settings, view)
    frames = FrameStore()
    band = BandService(
        DEFAULT_BAND, band_link or SerialLink(settings.band_port), settings.data_dir,
        enabled=settings.control_enabled,
    )
    g1_control = G1ControlService(
        robots, credentials, settings, view, publisher=control_publisher
    )

    def initialize():
        database.prepare()
        robots.initialize()
        cameras.initialize()
        credentials.initialize()
        schedules.initialize()
        band.initialize()

    lifespan = application_lifespan(
        settings, initialize=initialize, ingest=ingest, subscriber_factory=subscriber_factory,
        demo=demo, poller=poller, control=control, g1_control=g1_control,
        schedules=schedules, g1_ack_subscriber_factory=g1_ack_subscriber_factory,
        venue_video=venue_video, band=band,
    )
    app = FastAPI(
        title='WonderMeet 本地工作台 API', version=VERSION, lifespan=lifespan
    )
    app.state.mqtt_ingest = ingest
    app.state.control = control
    app.state.schedules = schedules
    app.state.frames = frames
    app.state.band = band
    app.state.venue_video = venue_video
    app.state.venue_nvr = venue_nvr
    app.state.g1_control = g1_control
    app.state.g1_ack_ingest = g1_control.acks.ingest
    if settings.allowed_origins:
        app.add_middleware(
            CORSMiddleware, allow_origins=settings.allowed_origins, allow_methods=['GET', 'POST', 'PUT', 'PATCH', 'DELETE'],
            allow_headers=['Content-Type', 'X-Bridge-Token'],
        )

    @app.exception_handler(RobotNotFound)
    async def robot_not_found(_request: Request, _exc: RobotNotFound):
        return JSONResponse(status_code=404, content={'detail': '设备不存在'})

    app.include_router(health_router(frontend))
    app.include_router(brand_router)
    app.include_router(robot_router(robots, view, poller.refresh, demo.update))
    app.include_router(control_router(control, zq_events))
    app.include_router(schedule_router(schedules))
    app.include_router(band_router(band))
    app.include_router(g1_control_router(g1_control))
    app.include_router(telemetry_router(robots, credentials, view))
    app.include_router(demo_router(demo))
    app.include_router(venue_camera_router(cameras, venue_video, venue_nvr))
    app.include_router(robot_camera_router(frames, robots, credentials))
    frontend.install(app)
    return app
