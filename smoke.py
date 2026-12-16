"""使用模拟战场和本机虚拟手机验证联动，不连接真实设备。"""

import asyncio
import json
import runpy
from types import SimpleNamespace
from unittest.mock import Mock

import websockets
from pydglab_ws import Channel

from panel import Panel


async def test():
    """验证敌方过滤、扫码绑定、波形上限、冷却及断开。"""
    namespaces = Mock()
    game = namespaces.space.return_value.game
    game.battle.return_value = [SimpleNamespace(id=1, identity=10101),
                                SimpleNamespace(id=2, identity=800123)]
    args = dict(Namespaces=namespaces, AddonName="LCD_lab", AddonManager=Mock())
    damage = runpy.run_path("scr.py", init_globals={"ADDON_ARG": args})["damage"]
    enemy = dict(id=34, a=2, c=200)
    assert damage([enemy]) == 0
    records = []
    assert damage([enemy, dict(id=34, a=1, c=60)], records.append) == 60
    assert any("不匹配" in line for line in records)
    panel = Panel()
    panel.root.withdraw()
    panel.toggle_debug()
    await panel.handle("waiting")
    assert panel.retry and panel.debug
    panel.stop()
    assert not panel.retry
    panel.toggle_debug()
    await panel.handle("ready")
    panel.request("poll")
    await panel.handle("35")
    assert panel.debug and panel.ready and "仅记录" in panel.state_text.get()
    assert not panel.client and not panel.task
    panel.stop()
    urls = []
    panel.draw = urls.append
    panel.channel = Channel.A
    panel.cap, panel.full, panel.cooldown = 10, 50, 2
    task = panel.task = asyncio.create_task(panel.session("127.0.0.1", 19876))
    while not urls:
        await asyncio.sleep(.02)
    async with websockets.connect("ws://127.0.0.1:19876") as phone:
        target = json.loads(await phone.recv())["clientId"]
        await phone.send(json.dumps(dict(type="bind", clientId=urls[0].split("/")[-1],
                                         targetId=target, message="DGLAB")))
        await phone.recv()
        while not panel.client:
            await asyncio.sleep(.02)
        panel.switch()
        await panel.handle('log "命中 34"')
        assert panel.pending and "命中 34" in panel.output.get("1.0", "end")
        await panel.handle("ready")
        panel.request("poll")
        await panel.handle("60")
        message = json.loads(await phone.recv())["message"]
        assert "pulse-A" in message and "0a0a0500" in message.lower(), message
        panel.request("poll")
        await panel.handle("60")
        assert "冷却剩余" in panel.output.get("1.0", "end")
        try:
            await asyncio.wait_for(phone.recv(), .15)
            raise AssertionError("冷却期间重复发送")
        except asyncio.TimeoutError:
            pass
    await task
    assert not panel.active and not panel.client
    panel.root.destroy()


if __name__ == "__main__":
    asyncio.run(asyncio.wait_for(test(), 5))
