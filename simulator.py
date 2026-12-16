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


async def simulate(link, report=print):
    """按二维码内容完成绑定并持续接收消息。"""
    address = urlsplit(link.split("#DGLAB-SOCKET#")[-1])
    if address.scheme != "ws" or not address.hostname or not address.port:
        raise ValueError("请输入完整的郊狼绑定链接")
    client = str(UUID(address.path.lstrip("/")))
    async with connect(f"ws://{address.hostname}:{address.port}", open_timeout=5) as ws:
        target = json.loads(await asyncio.wait_for(ws.recv(), 5))["clientId"]
        await ws.send(json.dumps(dict(type="bind", clientId=client, targetId=target, message="DGLAB")))
        reply = json.loads(await asyncio.wait_for(ws.recv(), 5))
        if reply.get("type") != "bind" or reply.get("message") != "200":
            raise ValueError("绑定失败，请重新生成二维码")
        report("已绑定 · 当前系数 0% · 请在插件主页开启联动")
        async for raw in ws:
            event = json.loads(raw)
            if event.get("type") == "msg":
                for channel, level in coefficient(event["message"]):
                    report(f"{strftime('%H:%M:%S')}  {channel} 通道  当前反馈系数 {level}%")


async def main():
    """在同一行刷新模拟系数，新命中会替换上次动画。"""
    current = None
    def display(message):
        nonlocal current
        if not message.endswith("%"):
            print(message)
            return
        prefix, value = message.rsplit(" ", 1)
        current = prefix, float(value[:-1]), asyncio.get_running_loop().time()

    link = input("请粘贴插件二维码链接：").strip()
    sensitivity = float(input("插件电击敏感度（回车默认 1）：").strip() or "1")
    if not 0.1 <= sensitivity <= 2:
        raise ValueError("电击敏感度应在 0.1 到 2 之间")
    task = asyncio.create_task(simulate(link, display))
    while not task.done():
        if current:
            prefix, peak, start = current
            elapsed = asyncio.get_running_loop().time() - start
            level = round(fading_level(peak, elapsed, sensitivity), 1)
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
