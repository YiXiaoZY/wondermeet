import asyncio
import logging
from contextlib import AsyncExitStack, asynccontextmanager, suppress

from .config import Settings
from .control.publisher import MQTTControlPublisher
from .telemetry.transport import CppMQTTSubscriber, MQTTSubscriber


logger = logging.getLogger(__name__)


def create_subscriber(settings: Settings, ingest):
    transports = {'python': MQTTSubscriber, 'cpp_ros2': CppMQTTSubscriber}
    try:
        transport = transports[settings.mqtt_transport]
    except KeyError as exc:
        raise ValueError('WONDERMEET_MQTT_TRANSPORT must be python or cpp_ros2') from exc
    return transport(settings.mqtt_host, int(settings.mqtt_port), settings.mqtt_prefix, ingest)


async def run_periodically(work):
    while True:
        try:
            await work()
        except Exception as exc:
            logger.warning('Periodic job %s failed (%s)', work.__qualname__, type(exc).__name__)
        await asyncio.sleep(3)


async def cancel_task(task):
    task.cancel()
    with suppress(asyncio.CancelledError):
        await task


def application_lifespan(settings, *, initialize, ingest, subscriber_factory, demo, poller, control=None):
    @asynccontextmanager
    async def lifespan(app):
        initialize()
        app.state.mqtt = None
        app.state.control_publisher = None
        async with AsyncExitStack() as stack:
            if settings.mqtt_enabled:
                subscriber = subscriber_factory(settings, ingest)
                stack.push_async_callback(asyncio.to_thread, subscriber.stop)
                subscriber.start()
                app.state.mqtt = subscriber
            if control is not None and settings.control_enabled:
                if control.publisher is None and settings.mqtt_enabled:
                    publisher = MQTTControlPublisher(
                        settings.mqtt_host, int(settings.mqtt_port), settings.mqtt_prefix
                    )
                    publisher.start()
                    control.attach_publisher(publisher)
                    app.state.control_publisher = publisher
                    stack.push_async_callback(asyncio.to_thread, publisher.stop)

                async def sweep():
                    await asyncio.to_thread(control.sweep)

                stack.push_async_callback(cancel_task, asyncio.create_task(run_periodically(sweep)))
            if settings.poll:
                async def update_demo():
                    refresh = asyncio.create_task(asyncio.to_thread(demo.update))
                    try:
                        await asyncio.shield(refresh)
                    except asyncio.CancelledError:
                        await refresh
                        raise

                stack.push_async_callback(cancel_task, asyncio.create_task(run_periodically(update_demo)))
                if not settings.mqtt_enabled:
                    stack.push_async_callback(cancel_task, asyncio.create_task(run_periodically(poller.poll_once)))
            yield

    return lifespan
