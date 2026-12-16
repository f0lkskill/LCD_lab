"""使用模拟战场和本机虚拟手机验证联动，不连接真实设备。"""

import asyncio
import json
import runpy
from unittest.mock import Mock

from panel import Panel
from simulator import coefficient
import websockets


async def test():
    """验证敌方过滤、扫码绑定、波形上限、冷却及断开。"""
    namespaces = Mock()
    game = namespaces.space.return_value.game
    args = dict(Namespaces=namespaces, AddonName="LCD_lab", AddonManager=Mock())
    damage = runpy.run_path("scr.py", init_globals={"ADDON_ARG": args})["damage"]
    enemy = dict(id=761, a=2, b=1, c=200, d=300, e=250)
    assert damage([enemy]) == 0
    records = []
    ally = dict(enemy, a=1, b=0, c=60)
    assert damage([enemy, ally, dict(ally, c=10)], records.append) == 70
    assert damage([dict(ally, id=34), dict(ally, c=-1), dict(ally, d=0)]) == 0
    assert any("非玩家" in line for line in records)
    game.battle.assert_not_called()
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
    assert panel.debug and panel.ready and panel.page == 0
    assert panel.cooldown == 0 and panel.cap == panel.full == 100 and panel.peak == 35
    await asyncio.sleep(.2)
    panel.root.update()
    assert 0 < panel.display_level < 35
    panel.request("poll")
    await panel.handle("15")
    assert 35 < panel.peak <= 50
    panel.peak_time -= 6
    panel.request("poll")
    await panel.handle("15")
    assert panel.peak == 15
    assert not panel.client and not panel.task
    panel.stop()
    urls = []
    draw = panel.draw
    def capture(url):
        draw(url)
        urls.append(url)
    panel.draw = capture
    panel.channel = "A"
    panel.cap, panel.full, panel.cooldown = 10, 50, 2
    task = panel.task = asyncio.create_task(panel.session("127.0.0.1", 19876))
    while not urls:
        if task.done():
            raise RuntimeError(panel.state_text.get())
        await asyncio.sleep(.02)
    async with websockets.connect("ws://127.0.0.1:19876") as phone:
        target = json.loads(await phone.recv())["clientId"]
        await phone.send(json.dumps(dict(type="bind", clientId=urls[0].split("/")[-1],
                                         targetId=target, message="DGLAB")))
        await phone.recv()
        while not panel.client:
            await asyncio.sleep(.02)
        panel.switch()
        await panel.handle('log "命中 761"')
        assert panel.pending and "命中 761" in panel.output.get("1.0", "end")
        await panel.handle("ready")
        panel.request("poll")
        await panel.handle("60")
        message = json.loads(await phone.recv())["message"]
        assert panel.peak == 10
        assert "pulse-A" in message and "0a070300" in message.lower(), message
        assert list(coefficient(message)) == [("A", 10)]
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
