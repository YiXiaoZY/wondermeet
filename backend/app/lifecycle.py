import asyncio
import logging
from contextlib import AsyncExitStack, asynccontextmanager, suppress

from .config import Settings
from .control.publisher import MQTTControlPublisher
from .g1_control.subscriber import G1AckSubscriber
from .telemetry.transport import CppMQTTSubscriber, MQTTSubscriber


logger = logging.getLogger(__name__)


def create_subscriber(settings: Settings, ingest):
    transports = {'python': MQTTSubscriber, 'cpp_ros2': CppMQTTSubscriber}
    try:
        transport = transports[settings.mqtt_transport]
    except KeyError as exc:
        raise ValueError('WONDERMEET_MQTT_TRANSPORT must be python or cpp_ros2') from exc
    if transport is MQTTSubscriber:
        return transport(settings.mqtt_host, int(settings.mqtt_port), settings.mqtt_prefix,
                         ingest, getattr(ingest, 'event_handler', None))
    return transport(settings.mqtt_host, int(settings.mqtt_port), settings.mqtt_prefix, ingest)


def create_g1_ack_subscriber(settings: Settings, acknowledgements):
    return G1AckSubscriber(
        settings.mqtt_host,
        int(settings.mqtt_port),
        acknowledgements.topic,
        acknowledgements.ingest,
    )


async def run_periodically(work, interval=3):
    while True:
        try:
            await work()
        except Exception as exc:
            logger.warning('Periodic job %s failed (%s)', work.__qualname__, type(exc).__name__)
        await asyncio.sleep(interval)


async def cancel_task(task):
    task.cancel()
    with suppress(asyncio.CancelledError):
        await task


def application_lifespan(
    settings,
    *,
    initialize,
    ingest,
    subscriber_factory,
    demo,
    poller,
    control=None,
    g1_control=None,
    schedules=None,
    g1_ack_subscriber_factory=create_g1_ack_subscriber,
    venue_video=None,
    band=None,
):
    @asynccontextmanager
    async def lifespan(app):
        initialize()
        app.state.mqtt = None
        app.state.control_publisher = None
        app.state.g1_ack = None
        async with AsyncExitStack() as stack:
            if band is not None:
                stack.push_async_callback(asyncio.to_thread, band.shutdown)
            if venue_video is not None:
                # Cameras are registered by initialize(); go2rtc gets the full list.
                stack.push_async_callback(asyncio.to_thread, venue_video.stop)
                await asyncio.to_thread(venue_video.start)
            if settings.mqtt_enabled:
                subscriber = subscriber_factory(settings, ingest)
                stack.push_async_callback(asyncio.to_thread, subscriber.stop)
                subscriber.start()
                app.state.mqtt = subscriber
            control_services = [service for service in (control, g1_control) if service is not None]
            if control_services and settings.control_enabled:
                publisher = next(
                    (service.publisher for service in control_services if service.publisher is not None),
                    None,
                )
                publisher_created = False
                if publisher is None and settings.mqtt_enabled:
                    publisher = MQTTControlPublisher(
                        settings.mqtt_host, int(settings.mqtt_port), settings.mqtt_prefix
                    )
                    publisher.start()
                    publisher_created = True
                if publisher is not None:
                    for service in control_services:
                        service.attach_publisher(publisher)
                    app.state.control_publisher = publisher
                if publisher_created:
                    stack.push_async_callback(asyncio.to_thread, publisher.stop)

                if schedules is not None:
                    schedules.start_scheduler()
                    stack.push_async_callback(asyncio.to_thread, schedules.stop_scheduler)

                if g1_control is not None and settings.mqtt_enabled:
                    ack_subscriber = g1_ack_subscriber_factory(settings, g1_control.acks)
                    ack_subscriber.start()
                    g1_control.attach_ack_subscriber(ack_subscriber)
                    app.state.g1_ack = ack_subscriber
                    stack.push_async_callback(asyncio.to_thread, ack_subscriber.stop)

                for service in control_services:
                    async def sweep(current=service):
                        await asyncio.to_thread(current.sweep)

                    stack.push_async_callback(
                        cancel_task, asyncio.create_task(run_periodically(sweep))
                    )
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

            async def trim_telemetry():
                await asyncio.to_thread(ingest.robots.trim_telemetry_history)

            stack.push_async_callback(
                cancel_task,
                asyncio.create_task(run_periodically(trim_telemetry, interval=15)),
            )
            yield

    return lifespan
