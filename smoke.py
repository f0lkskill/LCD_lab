"""使用模拟战场和本机虚拟手机验证联动，不连接真实设备。"""

import asyncio
import json
import runpy
from unittest.mock import Mock

from panel import Panel, feedback
from transport import fading_level
from simulator import coefficient
import websockets


async def test():
    """验证敌方过滤、扫码绑定、波形上限、冷却及断开。"""
    namespaces = Mock()
    game = namespaces.space.return_value.game
    manager = Mock(gamestart_funcs=[])
    args = dict(Namespaces=namespaces, AddonName="LCD_lab", AddonManager=manager)
    plugin = runpy.run_path("scr.py", init_globals={"ADDON_ARG": args})
    assert manager.gamestart_funcs == [manager.register_run_func.call_args.args[1]]
    damage = plugin["damage"]
    dead = dict(a=1, b=0, c=10101, d=1, e=0, f=0)
    assert plugin["sinner_died"](dead)
    for field in (dict(b=1), dict(c=800123), dict(d=0), dict(e=1), dict(f=256)):
        assert not plugin["sinner_died"]({**dead, **field})
    assert feedback(0, 50, 1) == 50
    assert feedback(50, 50, 1) == feedback(0, 50, 2) == 75
    assert 100 - fading_level(100, 1, 1) > 20 - fading_level(20, 1, 1)
    assert fading_level(60, 1, 2) < fading_level(60, 1, 1) < fading_level(60, 1, .1)
    assert fading_level(100, 1.5, 1) == 45
    assert fading_level(45, 1.5, 1) == fading_level(100, 3, 1)
    assert fading_level(100, 10, .1) == 0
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
    assert panel.penalty.current() == 0
    panel.penalty.current(1)
    panel.toggle_debug()
    await panel.handle("waiting")
    assert panel.retry and panel.debug
    panel.stop()
    assert not panel.retry
    panel.toggle_debug()
    await panel.handle("ready")
    panel.request("poll")
    await panel.handle("death:0")
    assert panel.canvas.itemcget("level", "text") == "100%" and panel.peak == 0
    panel.death_time = None
    panel.meter(0)
    panel.request("poll")
    await panel.handle("35")
    assert panel.debug and panel.ready and panel.page == 0
    assert panel.cooldown == 0 and panel.recovery == panel.sensitivity == 1
    assert panel.reverse.instate(["disabled"])
    assert 38 < panel.peak < 39
    await asyncio.sleep(.2)
    panel.root.update()
    assert 0 < panel.display_level < 35
    panel.request("poll")
    await panel.handle("15")
    assert 35 < panel.peak <= 50
    panel.peak_time -= 6
    panel.request("poll")
    await panel.handle("15")
    assert 18 < panel.peak < 19
    assert not panel.client and not panel.task
    panel.stop()
    urls = []
    draw = panel.draw
    def capture(url):
        draw(url)
        urls.append(url)
    panel.draw = capture
    panel.channel = "A"
    panel.options[4].delete(0, "end")
    panel.options[4].insert(0, "1.5")
    assert panel.reverse.instate(["readonly", "!disabled"])
    panel.reverse.current(1)
    panel.read_params()
    assert panel.recovery == .5 and panel.sensitivity == 1
    panel.cooldown = 2
    task = panel.task = asyncio.create_task(panel.session("127.0.0.1", 19876))
    while not urls:
        if task.done():
            raise RuntimeError(panel.state_text.get())
        await asyncio.sleep(.02)
    async with websockets.connect("ws://127.0.0.1:19876") as phone:
        target = json.loads(await phone.recv())["clientId"]
        await phone.send(json.dumps(dict(type="bind", clientId=urls[0].split("/")[-1],
                                         targetId=target, message="DGLAB")))
        assert "lcdRecovery" not in json.loads(await phone.recv())
        while not panel.client:
            await asyncio.sleep(.02)
        panel.switch()
        await panel.handle('log "命中 761"')
        assert panel.pending and "命中 761" in panel.output.get("1.0", "end")
        await panel.handle("ready")
        panel.request("poll")
        await panel.handle("60")
        message = json.loads(await phone.recv())["message"]
        assert 56 < panel.peak < 57
        assert "pulse-A" in message and "38251300" in message.lower(), message
        assert list(coefficient(message)) == [("A", 56)]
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
