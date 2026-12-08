"""Dedicated MQTT subscriber for Unitree G1 control acknowledgements."""

from __future__ import annotations

import logging
import os
import secrets
import threading

import paho.mqtt.client as mqtt


logger = logging.getLogger(__name__)


class G1AckSubscriber:
    def __init__(self, host: str, port: int, topic: str, handler):
        if not host or not 1 <= port <= 65535 or not topic or any(char in topic for char in '+#'):
            raise ValueError('Invalid G1 ACK MQTT configuration')
        self.host, self.port, self.topic, self.handler = host, port, topic, handler
        self.lock = threading.Lock()
        self.state = {'enabled': True, 'connected': False, 'subscribed': False,
                      'accepted': 0, 'rejected': 0}
        self.stopping = False
        self.client = mqtt.Client(
            mqtt.CallbackAPIVersion.VERSION2,
            client_id=f'wondermeet-g1-ack-{os.getpid()}-{secrets.token_hex(4)}',
        )
        self.client.on_connect = self._on_connect
        self.client.on_subscribe = self._on_subscribe
        self.client.on_disconnect = self._on_disconnect
        self.client.on_message = self._on_message
        self.client.reconnect_delay_set(min_delay=1, max_delay=30)

    def start(self):
        self.client.connect_async(self.host, self.port, keepalive=30)
        self.client.loop_start()
        logger.info('G1 ACK MQTT starting: %s:%s, topic %s', self.host, self.port, self.topic)

    def stop(self):
        self.stopping = True
        self.client.disconnect()
        self.client.loop_stop()
        with self.lock:
            self.state.update(connected=False, subscribed=False)

    def status(self) -> dict:
        with self.lock:
            return dict(self.state)

    def _on_connect(self, client, userdata, flags, reason_code, properties):
        if reason_code.is_failure:
            logger.warning('G1 ACK MQTT connection refused: %s', reason_code)
            return
        with self.lock:
            self.state.update(connected=True, subscribed=False)
        client.subscribe(self.topic, qos=1)

    def _on_subscribe(self, client, userdata, mid, reason_codes, properties):
        with self.lock:
            self.state['subscribed'] = bool(reason_codes) and all(not item.is_failure for item in reason_codes)

    def _on_disconnect(self, client, userdata, flags, reason_code, properties):
        with self.lock:
            self.state.update(connected=False, subscribed=False)
        if not self.stopping:
            logger.warning('G1 ACK MQTT disconnected; automatic reconnect enabled')

    def _on_message(self, client, userdata, message):
        try:
            accepted = self.handler(message.topic, message.payload)
            with self.lock:
                self.state['accepted'] += int(bool(accepted))
        except Exception as exc:
            with self.lock:
                self.state['rejected'] += 1
                count = self.state['rejected']
            if count <= 3 or count % 100 == 0:
                logger.warning('Rejected G1 control ACK (%s: %s); count=%s',
                               type(exc).__name__, str(exc)[:200], count)
