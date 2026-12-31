from typing import Annotated, Literal, Union

from pydantic import BaseModel, Field, field_validator, model_validator

from .capabilities import MOVE_DIRECTIONS, ROBOT_STATES


Direction = Literal['forward', 'backward', 'left', 'right', 'turn_left', 'turn_right']
# soccer 目前只有 Booster K1 提供；其它品牌的能力里没有它，服务端会按白名单拒绝。
RobotState = Literal[
    'stand', 'unlock', 'lock', 'crouch', 'soccer', 'lion', 'idle', 'boxing',
    'amp', 'terrain', 'balance',
]


class TakeoverRequest(BaseModel):
    operator: str | None = Field(default=None, max_length=32)

    @field_validator('operator', mode='before')
    @classmethod
    def trim_operator(cls, value):
        if isinstance(value, str):
            value = value.strip()
        return value or None


class SessionRequest(BaseModel):
    session_id: str = Field(min_length=8, max_length=64)


class StopRequest(BaseModel):
    session_id: str | None = Field(default=None, min_length=8, max_length=64)


class CommandRequest(BaseModel):
    """A single command. Movement is always sent at the robot's default speed."""

    session_id: str = Field(min_length=8, max_length=64)
    action: Literal['move', 'stop', 'state', 'action', 'head']
    direction: Direction | None = None
    state: RobotState | None = None
    action_id: str | None = Field(default=None, pattern=r'^[a-z][a-z0-9_-]{0,31}$')
    # 头部俯仰，弧度、绝对角度：负=抬头、正=低头。限位来自 K1 的 robot_config.yaml
    # （Head_pitch），桥端越界会夹紧，平台这层提前拒绝更直白。
    pitch: float | None = None
    speed: Literal['default'] = 'default'

    @model_validator(mode='after')
    def require_payload(self):
        if self.action == 'move' and self.direction is None:
            raise ValueError('移动指令需要方向')
        if self.action == 'state' and self.state is None:
            raise ValueError('状态指令需要目标状态')
        if self.action == 'action':
            if self.action_id is None:
                raise ValueError('动作指令需要 action_id')
            if self.direction is not None or self.state is not None:
                raise ValueError('动作指令不接受方向或状态')
        elif self.action_id is not None:
            raise ValueError('只有动作指令可以带 action_id')
        if self.action == 'stop' and (self.direction is not None or self.state is not None):
            raise ValueError('停止指令不接受方向或状态')
        if self.action == 'head':
            if self.pitch is None:
                raise ValueError('头部指令需要 pitch')
            if not -0.2967 <= self.pitch <= 0.7505:
                raise ValueError('头部角度超出范围')
            if self.direction is not None or self.state is not None:
                raise ValueError('头部指令不接受方向或状态')
        elif self.pitch is not None:
            raise ValueError('只有头部指令可以带 pitch')
        if self.action == 'move' and self.state is not None:
            raise ValueError('移动指令不接受状态')
        if self.action == 'state' and self.direction is not None:
            raise ValueError('状态指令不接受方向')
        return self


class ControlAction(BaseModel):
    id: str
    label: str
    # 动作需要的机器人模式与前端分组（K1 舞狮），与单机控制台读的是同一个白名单。
    mode: str | None = None
    group: str | None = None
    # 自执行动作（舞蹈/起身等）的预计耗时，供定时任务决定何时接下一步；0 表示
    # 瞬时或持续运动。平台没有完成回执，这是经验值，不是机器人 ACK。
    duration: float | None = None


class GroupStateCommand(BaseModel):
    type: Literal['state']
    state: RobotState


class GroupActionCommand(BaseModel):
    type: Literal['action']
    action_id: str = Field(pattern=r'^[a-z][a-z0-9_-]{0,31}$')


class GroupMoveCommand(BaseModel):
    type: Literal['move']
    direction: Literal['turn_left', 'turn_right']


class GroupStopCommand(BaseModel):
    type: Literal['stop']


GroupCommand = Annotated[
    Union[GroupStateCommand, GroupActionCommand, GroupMoveCommand, GroupStopCommand],
    Field(discriminator='type'),
]


class GroupCommandRequest(BaseModel):
    """One command applied to a selected set of same-model robots."""

    brand: str = Field(min_length=1, max_length=40)
    model: str = Field(min_length=1, max_length=40)
    robot_ids: list[str] = Field(min_length=1, max_length=32)
    operator: str | None = Field(default=None, max_length=32)
    command: GroupCommand

    @field_validator('brand', 'model')
    @classmethod
    def trim_text(cls, value: str):
        value = value.strip()
        if not value:
            raise ValueError('不能为空')
        return value

    @field_validator('operator', mode='before')
    @classmethod
    def trim_operator(cls, value):
        if isinstance(value, str):
            value = value.strip()
        return value or None

    @field_validator('robot_ids')
    @classmethod
    def unique_robot_ids(cls, value: list[str]):
        cleaned = [item.strip() for item in value if item.strip()]
        if not cleaned:
            raise ValueError('至少选择一台机器人')
        if len(set(cleaned)) != len(cleaned):
            raise ValueError('机器人不能重复选择')
        return cleaned


class GroupRobotStatus(BaseModel):
    id: str
    name: str
    number: str
    zone: str | None = None
    model: str
    online: bool
    selectable: bool
    reason: str | None = None


class GroupModelStatus(BaseModel):
    model: str
    robots: list[GroupRobotStatus]
    # 型号级动作白名单：Mini Pi 没有动作库，群控台按选中型号隐藏动作按钮。
    actions: list[ControlAction] = []


class GroupControlStatus(BaseModel):
    enabled: bool
    brand: str
    reason: str | None = None
    states: list[str]
    # 品牌级状态中文名（K1 的阻尼/准备/行走/足球/舞狮）；没登记的品牌由前端兜底。
    state_labels: dict[str, str] = {}
    actions: list[ControlAction]
    moves: list[str]
    # 该品牌的群控桥是否支持 command.execute_at 定时同步执行。
    scheduled: bool = False
    models: list[GroupModelStatus]


class GroupAccepted(BaseModel):
    robot_id: str
    sequence: int


class GroupRejected(BaseModel):
    robot_id: str
    reason: str
    code: str | None = None


class GroupCommandResult(BaseModel):
    group_id: str
    command: GroupCommand
    # 同一批群控指令的统一执行时刻（UTC ISO 8601），机器人侧到点再执行。
    execute_at: str | None = None
    accepted: list[GroupAccepted]
    rejected: list[GroupRejected]


__all__ = [
    'CommandRequest', 'ControlAction', 'Direction', 'GroupAccepted', 'GroupActionCommand',
    'GroupCommand', 'GroupCommandRequest', 'GroupCommandResult', 'GroupControlStatus',
    'GroupModelStatus', 'GroupRejected', 'GroupRobotStatus', 'GroupStateCommand',
    'MOVE_DIRECTIONS', 'ROBOT_STATES', 'RobotState', 'SessionRequest', 'StopRequest',
    'TakeoverRequest',
]
