import time
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field, field_validator, model_validator


class Fault(BaseModel):
    code: str = Field(max_length=80)
    message: str = Field(max_length=300)
    severity: Literal['warning', 'fault'] = 'warning'
    source: str | None = Field(default=None, max_length=120)
    raw_value: int | None = Field(default=None, ge=0, le=4294967295)


class BatteryPack(BaseModel):
    """单块电池的读数；智元 A3 是双电池，桥按 battery_1/battery_2 分别上报。"""

    connected: bool | None = None
    charge_percent: float | None = Field(default=None, ge=0, le=100)
    temperature_c: float | None = Field(default=None, ge=-50, le=200)


class ArmReading(BaseModel):
    """单条臂的姿态读数；关节角与夹爪都是弧度（xarm_teleop 的 Float64MultiArray 原值）。"""

    joints: list[float] = Field(default_factory=list, max_length=16)
    gripper: float | None = None
    fresh: bool | None = None


class ArmPair(BaseModel):
    leader: ArmReading | None = None
    follower: ArmReading | None = None


class ArmsSnapshot(BaseModel):
    """未来动力 Vlai X1：左右臂 × 主臂/从臂 四组读数。"""

    left: ArmPair | None = None
    right: ArmPair | None = None


class Snapshot(BaseModel):
    observed_at: datetime
    battery_percent: float | None = Field(default=None, ge=0, le=100)
    health_status: Literal['normal', 'warning', 'fault', 'unknown'] = 'unknown'
    operating_state: str = Field(default='unknown', max_length=80)
    temperature: float | None = Field(default=None, ge=-50, le=200)
    faults: list[Fault] = Field(default_factory=list, max_length=100)
    diagnostic_scope: str = Field(default='尚未确认诊断覆盖范围', max_length=300)
    mode_machine: int | None = Field(default=None, ge=0, le=255)
    fsm_id: int | None = Field(default=None, ge=0, le=4294967295)
    fsm_mode: int | None = Field(default=None, ge=0, le=4294967295)
    task_id: int | None = Field(default=None, ge=0, le=4294967295)
    task_time: float | None = Field(default=None, allow_inf_nan=False)
    motion_observed_at: datetime | None = None
    motion_state_status: Literal['fresh', 'timeout', 'unavailable'] = 'unavailable'
    # 智元 X2 的桥直接用温度本身作来源标记（battery_temperature），其余品牌用
    # motor_max / battery_or_bms_max；三种写法都接受，前端只区分是否电机温度。
    # 高擎 Mini Pi 的新版桥（robot_mqtt_ws）把同一含义写成 "battery"，入口归一化后再校验。
    temperature_source: Literal['motor_max', 'battery_or_bms_max', 'battery_temperature'] | None = None
    battery_current: float | None = None
    battery_voltage: float | None = None
    battery_temperature: float | None = None
    battery_bms_temperature: float | None = None
    bms_error_raw: int | None = Field(default=None, ge=-128, le=127)
    selftest_raw: str | None = Field(default=None, max_length=1000)
    battery_alarm_raw: str | None = Field(default=None, max_length=1000)
    mainboard_state_raw: list[int] = Field(default_factory=list, max_length=6)
    # 未来动力 Vlai X1 只有臂部读数，没有电池/温度；其它品牌不填这个字段。
    arms: ArmsSnapshot | None = None
    # 众擎 ZQ 的桥从 /motion/motion_state 读取的任务信息；其它品牌不填。
    current_motion_task: str | None = Field(default=None, max_length=80)
    available_transition_motions: list[str] = Field(default_factory=list, max_length=32)
    # 智元 A3 的桥（zhiyuan）只报双电池、机器人状态和故障汇总，没有顶层电量/温度。
    battery_1: BatteryPack | None = None
    battery_2: BatteryPack | None = None
    robot_state: str | None = Field(default=None, max_length=80)
    has_fault: bool | None = None
    active_fault_count: int | None = Field(default=None, ge=0, le=10000)

    @model_validator(mode='after')
    def fill_canonical_fields(self):
        """把 A3 的双电池 / 状态汇总折算成平台通用字段，其它品牌的报文不受影响。"""
        packs = [p for p in (self.battery_1, self.battery_2) if p is not None and p.connected is not False]
        if packs:
            charges = [p.charge_percent for p in packs if p.charge_percent is not None]
            # 双电池取较低的一块做展示，避免一块掉电时界面还显示满电。
            if self.battery_percent is None and charges:
                self.battery_percent = min(charges)
            temperatures = [p.temperature_c for p in packs if p.temperature_c is not None]
            if self.temperature is None and temperatures:
                self.temperature = max(temperatures)
                self.temperature_source = 'battery_or_bms_max'
        if self.robot_state and self.operating_state == 'unknown':
            self.operating_state = self.robot_state
        if self.has_fault is not None:
            if self.has_fault:
                self.health_status = 'fault'
                if not self.faults:
                    count = self.active_fault_count or 0
                    message = f'机器人上报 {count} 项活动故障' if count else '机器人上报存在故障'
                    self.faults = [Fault(code='A3_ACTIVE_FAULT', message=message,
                                         severity='fault', source='智元 A3 状态上报')]
            elif self.health_status == 'unknown':
                self.health_status = 'normal'
        return self

    @field_validator('temperature_source', mode='before')
    @classmethod
    def normalize_temperature_source(cls, value):
        # 高擎 Mini Pi 的新桥把电池温度标成 "battery"，与平台约定的
        # battery_temperature 同义；统一归一化，避免整条报文因 Literal 校验被拒。
        return 'battery_temperature' if value == 'battery' else value

    @field_validator('observed_at')
    @classmethod
    def valid_time(cls, value):
        if value.tzinfo is None:
            raise ValueError('采集时间必须包含时区')
        age = time.time() - value.timestamp()
        if age < -15 or age > 30:
            raise ValueError('采集时间超时，请检查机器人与电脑时钟')
        return value

    def effective_health(self):
        if any(f.severity == 'fault' for f in self.faults):
            return 'fault'
        if self.faults and self.health_status in ('normal', 'unknown'):
            return 'warning'
        return self.health_status
