import asyncio
import json

import httpx

from ..brands import adapter_supported
from ..robots.store import RobotNotFound, RobotStore
from ..snapshots import Snapshot


class LegacyPoller:
    def __init__(self, robots: RobotStore, mqtt_enabled: bool, transport: httpx.AsyncBaseTransport | None = None):
        self.robots = robots
        self.mqtt_enabled = mqtt_enabled
        self.transport = transport

    async def refresh(self, robot_id: str):
        row = self.robots.get(robot_id)
        supported = adapter_supported(row['brand'], row['model'])
        if row['source'] == 'demo' or (self.mqtt_enabled and supported):
            return row
        if not supported:
            self.robots.record_error(robot_id, '该品牌 / 型号的状态适配器尚未接入')
            return self.robots.get(robot_id)
        try:
            snapshot = await self.fetch_snapshot(row)
            self.robots.save_snapshot(robot_id, snapshot)
        except Exception as exc:
            reason = str(exc).strip() or type(exc).__name__
            self.robots.record_error(robot_id, ('未取得有效状态：' + reason)[:500])
        return self.robots.get(robot_id)

    async def fetch_snapshot(self, row):
        async with httpx.AsyncClient(
            timeout=2.0, trust_env=False, follow_redirects=False, transport=self.transport
        ) as client:
            async with client.stream('GET', f"http://{row['ip']}:{row['port']}/v1/state") as response:
                response.raise_for_status()
                raw = bytearray()
                async for chunk in response.aiter_bytes():
                    raw.extend(chunk)
                    if len(raw) > 65536:
                        raise ValueError('采集服务响应过大')
        result = json.loads(raw)
        if result.get('schema') != 'wondermeet.g1.v1' or result.get('device_number') != row['number']:
            raise ValueError('采集服务设备编号或协议不匹配')
        if result.get('brand') != 'unitree' or result.get('model') != 'G1':
            raise ValueError('采集服务品牌或型号不匹配')
        return Snapshot.model_validate(result['state'])

    async def poll_once(self):
        semaphore = asyncio.Semaphore(8)

        async def poll_one(robot_id):
            async with semaphore:
                try:
                    await self.refresh(robot_id)
                except RobotNotFound:
                    pass

        await asyncio.gather(*(poll_one(robot_id) for robot_id in self.robots.real_ids_for_model('unitree', 'G1')))
