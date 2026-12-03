"""Dedicated MQTT publisher for control commands.

The telemetry subscriber is intentionally kept read-only. Control messages use a
separate client and a separate topic so a bug in this path can never turn the
telemetry bridge into a command bridge.
"""

from __future__ import annotations

import logging
import os
import secrets
import threading

import paho.mqtt.client as mqtt


logger = logging.getLogger(__name__)


class MQTTControlPublisher:
    def __init__(self, host: str, port: int, prefix: str):
        if not host or not 1 <= port <= 65535 or not prefix or any(char in prefix for char in '+#'):
            raise ValueError('Invalid MQTT host, port or topic prefix')
        self.host, self.port, self.prefix = host, port, prefix.rstrip('/')
        self._connected = threading.Event()
        self._stopping = False
        self.client = mqtt.Client(
            mqtt.CallbackAPIVersion.VERSION2,
            client_id=f'wondermeet-control-{os.getpid()}-{secrets.token_hex(4)}',
        )
        self.client.on_connect = self._on_connect
        self.client.on_disconnect = self._on_disconnect
        self.client.reconnect_delay_set(min_delay=1, max_delay=30)

    def start(self):
        self.client.connect_async(self.host, self.port, keepalive=30)
        self.client.loop_start()
        logger.info('Control MQTT starting: %s:%s, topic %s/+/control', self.host, self.port, self.prefix)

    def stop(self):
        self._stopping = True
        self._connected.clear()
        self.client.disconnect()
        self.client.loop_stop()

    @property
    def connected(self) -> bool:
        return self._connected.is_set()

    def publish(self, topic: str, payload: str) -> bool:
        if not self.connected:
            return False
        info = self.client.publish(topic, payload, qos=1)
        if info.rc != mqtt.MQTT_ERR_SUCCESS:
            logger.warning('Control publish failed with rc=%s', info.rc)
            return False
        return True

    def _on_connect(self, client, userdata, flags, reason_code, properties):
        if reason_code.is_failure:
            logger.warning('Control MQTT connection refused: %s', reason_code)
            return
        self._connected.set()

    def _on_disconnect(self, client, userdata, flags, reason_code, properties):
        self._connected.clear()
        if not self._stopping:
            logger.warning('Control MQTT disconnected; automatic reconnect enabled')
