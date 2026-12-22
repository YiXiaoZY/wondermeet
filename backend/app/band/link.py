"""乐队无线模块（CH340 / WSN-31）的串口链路，只负责连接和发包。

每包前 2 字节是目标地址，后面是文本指令。模块只发不收。
"""

import time


CH340_IDS = {(0x1A86, 0x7523), (0x1A86, 0x5523)}
OPEN_SETTLE_SECONDS = 0.3
WRITE_TIMEOUT_SECONDS = 2


class LinkError(Exception):
    """连接或发送失败，连接本身可能还在。"""


class LinkLost(LinkError):
    """无线模块已经断开。"""


class SerialLink:
    def __init__(self, port: str = ''):
        self.configured_port = port
        self.port = ''
        self._serial = None

    def _find_port(self):
        if self.configured_port:
            return self.configured_port
        from serial.tools import list_ports
        found = sorted(item.device for item in list_ports.comports()
                       if (item.vid, item.pid) in CH340_IDS)
        if not found:
            raise LinkError('系统电脑上没有找到 USB 无线模块（CH340），请检查是否插好、驱动是否已安装')
        if len(found) > 1:
            raise LinkError(f'系统电脑上有多个 CH340 设备（{"、".join(found)}），'
                            '请在 .env 用 WONDERMEET_BAND_PORT 指定其中一个')
        return found[0]

    def open(self, baud: int):
        try:
            import serial
        except ImportError as exc:
            raise LinkError('系统电脑缺少 pyserial 组件，请先安装后端依赖') from exc
        port = self._find_port()
        connection = serial.Serial(baudrate=baud, write_timeout=WRITE_TIMEOUT_SECONDS)
        connection.port = port
        connection.dtr = True
        connection.rts = False
        try:
            connection.open()
        except (serial.SerialException, OSError, ValueError) as exc:
            if isinstance(exc.__cause__ or exc, PermissionError) or 'PermissionError' in str(exc):
                raise LinkError(f'{port} 被其他程序占用，请关闭系统电脑上正在使用它的网页或串口软件') from exc
            raise LinkError(f'打开 {port} 失败：{exc}') from exc
        time.sleep(OPEN_SETTLE_SECONDS)
        self._serial = connection
        self.port = port

    def close(self):
        connection, self._serial = self._serial, None
        if connection is not None:
            try:
                connection.close()
            except OSError:
                pass

    def write(self, address: str, text: str):
        import serial
        connection = self._serial
        if connection is None:
            raise LinkLost('USB 无线模块未连接')
        try:
            connection.write(bytes.fromhex(address) + text.encode())
        except serial.SerialTimeoutException as exc:
            raise LinkError('USB 无线模块发送超时') from exc
        except (serial.SerialException, OSError) as exc:
            raise LinkLost('USB 无线模块意外断开') from exc

    def alive(self) -> bool:
        connection = self._serial
        if connection is None:
            return False
        try:
            connection.in_waiting  # 设备被拔出后这里会报错
        except (OSError, TypeError):  # SerialException 是 OSError 的子类
            return False
        return True
