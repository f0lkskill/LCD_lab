"""郊狼单手机会话：分配标识、校验扫码绑定、维持心跳及发送波形。"""

import asyncio
import json
from uuid import uuid4

from websockets.legacy.server import serve
from websockets.exceptions import ConnectionClosed


def fading_level(peak, elapsed, sensitivity):
    """平移指数衰减：高位下降更快，低位缓降并在有限时间内归零。"""
    exponent = -max(0, elapsed) * (1 + sensitivity) / 3
    return max(0.0, (peak + 10) * 2 ** exponent - 10)


def packet(kind, client, target, message):
    """编码手机协议的四个字段。"""
    return json.dumps(dict(type=kind, clientId=client, targetId=target, message=message),
                      separators=(",", ":"))


class Session:
    """每次监听生成独立二维码，仅接受一个匹配的手机连接。"""

    def __init__(self, ip, port, recovery):
        self.recovery = recovery
        self.client = str(uuid4())
        self.phone = None
        self.simulator = False
        self.bound = asyncio.Event()
        self.closed = asyncio.Event()
        self.url = ("https://www.dungeon-lab.com/app-download.php#DGLAB-SOCKET#"
                    f"ws://{ip}:{port}/{self.client}")
        self.server = serve(self.receive, ip, port, max_size=8192, max_queue=8,
                            compression=None, close_timeout=1, origins=[None])

    async def receive(self, ws):
        """只在握手成功后通知面板；取消或掉线时释放等待者。"""
        target = str(uuid4())
        try:
            await ws.send(packet("bind", target, "", "targetId"))
            request = json.loads(await asyncio.wait_for(ws.recv(), 15))
            if (not isinstance(request, dict) or request.get("type") != "bind"
                    or request.get("message") != "DGLAB"
                    or request.get("clientId") != self.client
                    or request.get("targetId") != target or self.phone is not None):
                await ws.close(1008, "绑定信息无效")
                return
            self.phone, self.target = ws, target
            reply = packet("bind", self.client, target, "200")
            if request.get("lcdSimulator") is True:
                self.simulator = True
                reply = json.dumps({**json.loads(reply), "lcdRecovery": self.recovery})
            await ws.send(reply)
            self.bound.set()
            loop = asyncio.get_running_loop()
            heartbeat = loop.time() + 20
            while True:
                if loop.time() >= heartbeat:
                    await ws.send(packet("heartbeat", target, "", "200"))
                    heartbeat = loop.time() + 20
                try:
                    message = json.loads(await asyncio.wait_for(ws.recv(), heartbeat - loop.time()))
                except asyncio.TimeoutError:
                    continue
                if isinstance(message, dict) and message.get("type") == "break":
                    return
        except (ConnectionClosed, ValueError, asyncio.TimeoutError):
            pass
        finally:
            if self.phone is ws:
                self.closed.set()
                self.bound.set()

    async def preview_death(self):
        """死亡提示仅发给模拟器，使用独立于设备波形的消息。"""
        if self.simulator and not self.closed.is_set():
            try:
                await asyncio.wait_for(self.phone.send('{"type":"lcdDeath"}'), .5)
            except (ConnectionClosed, asyncio.TimeoutError):
                return

    async def send_frame(self, channel, frame):
        """发送单帧频率及幅度，不写入手机通道强度。"""
        if self.closed.is_set() or not self.bound.is_set():
            raise ConnectionError("手机未绑定")
        data = bytes(frame[0] + frame[1]).hex()
        message = f'pulse-{channel}:["{data}"]'
        await self.phone.send(packet("msg", self.client, self.target, message))
