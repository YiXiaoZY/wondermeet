from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from .capabilities import MOVE_DIRECTIONS, ROBOT_STATES


G1Direction = Literal['forward', 'backward', 'left', 'right', 'turn_left', 'turn_right']
G1State = Literal['damp', 'stand_up', 'start', 'squat_up', 'zero_torque']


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
    """G1 command shape; movement supports simultaneous directions."""

    session_id: str = Field(min_length=8, max_length=64)
    action: Literal['move', 'stop', 'state']
    direction: G1Direction | None = None
    directions: list[G1Direction] | None = Field(default=None, min_length=1, max_length=6)
    state: G1State | None = None
    speed: Literal['default'] = 'default'

    @model_validator(mode='after')
    def validate_payload(self):
        if self.action == 'move':
            if (self.direction is None) == (self.directions is None):
                raise ValueError('移动指令必须且只能提供 direction 或 directions')
            if self.state is not None:
                raise ValueError('移动指令不接受状态')
            if self.directions is not None:
                self.directions = list(dict.fromkeys(self.directions))
        elif self.action == 'state':
            if self.state is None:
                raise ValueError('状态指令需要目标状态')
            if self.direction is not None or self.directions is not None:
                raise ValueError('状态指令不接受方向')
        elif any(value is not None for value in (self.direction, self.directions, self.state)):
            raise ValueError('停止指令不接受方向或状态')
        return self

    def movement_directions(self) -> list[str]:
        return list(self.directions or ([self.direction] if self.direction else []))


class AckBody(BaseModel):
    model_config = ConfigDict(extra='allow')

    session_id: str = Field(min_length=1, max_length=128)
    sequence: int = Field(ge=0)
    action: Literal['move', 'state', 'stop']
    status: Literal['succeeded', 'failed', 'rejected', 'stopped']
    code: str = Field(min_length=1, max_length=128)
    message: str = Field(min_length=1, max_length=500)
    processed_at: str = Field(min_length=20, max_length=64)
    return_code: int | None = None
    state: str | None = None
    directions: list[str] | None = None
    details: dict | None = None


__all__ = [
    'AckBody', 'CommandRequest', 'G1Direction', 'G1State', 'MOVE_DIRECTIONS',
    'ROBOT_STATES', 'SessionRequest', 'StopRequest', 'TakeoverRequest',
]
