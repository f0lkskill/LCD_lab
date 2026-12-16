"""开发用虚拟手机：接收插件波形并显示幅度，不连接蓝牙设备。"""

import asyncio
import json
from pathlib import Path
import sys
from time import strftime
from urllib.parse import urlsplit
from uuid import UUID

sys.path.insert(0, str(Path(__file__).with_name("vendor.zip")))
from websockets.legacy.client import connect
from transport import fading_level


def coefficient(message):
    """从每帧后四个幅度值中取峰值，和面板的系数显示一致。"""
    prefix, _, data = message.partition(":")
    if prefix not in ("pulse-A", "pulse-B"):
        return
    for encoded in json.loads(data):
        frame = bytes.fromhex(encoded)
        if len(frame) != 8:
            raise ValueError("波形长度异常")
        yield prefix[-1], max(frame[4:])


async def simulate(link, report=print, on_recovery=None):
    """按二维码内容完成绑定并持续接收消息。"""
    address = urlsplit(link.split("#DGLAB-SOCKET#")[-1])
    if address.scheme != "ws" or not address.hostname or not address.port:
        raise ValueError("请输入完整的郊狼绑定链接")
    client = str(UUID(address.path.lstrip("/")))
    async with connect(f"ws://{address.hostname}:{address.port}", open_timeout=5) as ws:
        target = json.loads(await asyncio.wait_for(ws.recv(), 5))["clientId"]
        await ws.send(json.dumps(dict(type="bind", clientId=client, targetId=target,
                                      message="DGLAB", lcdSimulator=True)))
        reply = json.loads(await asyncio.wait_for(ws.recv(), 5))
        if reply.get("type") != "bind" or reply.get("message") != "200":
            raise ValueError("绑定失败，请重新生成二维码")
        recovery = reply.get("lcdRecovery")
        if not isinstance(recovery, (float, int)) or not 0 <= recovery <= 2:
            raise ValueError("未收到有效恢复参数，请更新插件后重试")
        if on_recovery:
            on_recovery(recovery)
        report("已绑定 · 当前系数 0% · 请在插件主页开启联动")
        async for raw in ws:
            event = json.loads(raw)
            if event.get("type") == "lcdDeath":
                report(f"{strftime('%H:%M:%S')}  罪人死亡  当前反馈系数 100%")
            if event.get("type") == "msg":
                for channel, level in coefficient(event["message"]):
                    report(f"{strftime('%H:%M:%S')}  {channel} 通道  当前反馈系数 {level}%")


async def main():
    """在同一行刷新模拟系数，新命中会替换上次动画。"""
    current = None
    death_time = None
    recovery = None
    def sync(value):
        nonlocal recovery
        recovery = value

    def display(message):
        nonlocal current, death_time
        if not message.endswith("%"):
            print(message)
            return
        prefix, value = message.rsplit(" ", 1)
        current = prefix, float(value[:-1]), asyncio.get_running_loop().time()
        if "罪人死亡" in prefix:
            death_time = current[2]

    link = input("请粘贴插件二维码链接：").strip()
    task = asyncio.create_task(simulate(link, display, sync))
    while not task.done():
        if current:
            prefix, peak, start = current
            elapsed = asyncio.get_running_loop().time() - start
            level = round(fading_level(peak, elapsed, recovery), 1)
            if death_time is not None:
                level = max(level, round(fading_level(100, asyncio.get_running_loop().time() - death_time, recovery), 1))
            print(f"\r{prefix} {level:g}%      ", end="", flush=True)
            if not level:
                current = None
        await asyncio.sleep(.03)
    print()
    await task


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
    except Exception as exc:
        sys.exit(f"连接结束：{exc}")
