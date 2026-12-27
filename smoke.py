"""使用模拟战场和本机虚拟手机验证独立 Tk 线程面板，不连接真实设备。"""

import asyncio
import json
import runpy
import socket
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))


class FakeHost:
    """模拟 WarpHook 宿主的钩子与事件队列。"""

    def __init__(self, game):
        self.game = game
        self.owner = None
        self.hook_list = []
        self.queued = []

    def bind_owner(self, owner):
        self.owner = owner

    def hook(self, target, method, **options):
        event = options.pop("event", None)
        self.hook_list.append(
            {"target": target, "method": method, "event_id": event, **options}
        )

    def configure(self, hooks=None):
        if hooks is not None:
            self.hook_list = hooks

    def hooks(self):
        return list(self.hook_list)

    def push(self, enabled=None):
        if enabled is True and self.game.fail_install:
            self.game.fail_install = False
            return "未生效"
        self.game.pushes += 1
        return "已生效"

    def events(self):
        if self.game.fail_events:
            self.game.fail_events = False
            raise RuntimeError("读取事件失败")
        events, self.queued = self.queued, []
        return events

    def push_event(self, event):
        self.queued.append(event)


class FakeGame:
    """模拟 GAME.wait_ready/live().host()。"""

    def __init__(self):
        self.ready = False
        self.fail_install = False
        self.fail_events = False
        self.pushes = 0
        self.host = FakeHost(self)

    def wait_ready(self, timeout):
        return self.ready

    def live(self):
        if not self.ready:
            raise RuntimeError("宿主未就绪")
        return SimpleNamespace(host=lambda: self.host)


class Manager:
    def __init__(self):
        self.gamestart_funcs = []
        self.registered = []

    def register_run_func(self, name, func, label):
        self.registered.append((name, func, label))


def free_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def check_functions(plugin):
    """验证伤害过滤、死亡判定和反馈曲线。"""
    dead = dict(a=1, b=0, c=10101, d=1, e=0, f=0)
    assert plugin["sinner_died"](dead)
    for field in (dict(b=1), dict(c=800123), dict(d=0), dict(e=1), dict(f=256)):
        assert not plugin["sinner_died"]({**dead, **field})
    feedback, fading = plugin["feedback"], plugin["fading_level"]
    assert feedback(0, 50, 1) == 50
    assert feedback(50, 50, 1) == feedback(0, 50, 2) == 75
    assert 100 - fading(100, 1, 1) > 20 - fading(20, 1, 1)
    assert fading(60, 1, 2) < fading(60, 1, 1) < fading(60, 1, .1)
    assert fading(100, 1.5, 1) == 45
    assert fading(45, 1.5, 1) == fading(100, 3, 1)
    assert fading(100, 10, .1) == 0
    enemy = dict(id=761, a=2, b=1, c=200, d=300, e=250)
    assert plugin["damage"]([enemy]) == 0
    records = []
    ally = dict(enemy, a=1, b=0, c=60)
    assert plugin["damage"]([enemy, ally, dict(ally, c=10)], records.append) == 70
    assert plugin["damage"](
        [dict(ally, id=34), dict(ally, c=-1), dict(ally, d=0)]
    ) == 0
    assert any("非玩家" in line for line in records)
    frame = plugin["pulse"](60)
    assert frame == ((20,) * 4, (60, 40, 20, 0))


async def check_app(game, plugin, globals_):
    """通过独立 Tk 线程、真实网络线程和虚拟手机验证完整联动。"""
    import websockets

    panel = globals_["panel_instance"]
    assert panel is not None and globals_["_tk_thread"].is_alive()

    def call_ui(fn, *args, timeout=5):
        done, box = threading.Event(), {}

        def run():
            try:
                box["value"] = fn(*args)
            except BaseException as exc:
                box["error"] = exc
            finally:
                done.set()

        globals_["ui_call"](run)
        if not done.wait(timeout):
            raise TimeoutError("Tk 线程无响应")
        if "error" in box:
            raise box["error"]
        return box.get("value")

    def wait_ui(predicate, timeout=4, message="等待界面状态超时"):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            value = call_ui(predicate)
            if value:
                return value
            time.sleep(.02)
        raise AssertionError(message + f"：{call_ui(lambda: panel.state_text.get())}")

    def log_text():
        return call_ui(lambda: panel.output.get("1.0", "end"))

    def hook_ids():
        return call_ui(
            lambda: [hook["event_id"] for hook in game.host.hook_list]
        )

    # 隐藏后再次点击运行应复用同一面板。
    call_ui(panel.hide)
    assert call_ui(lambda: panel.root.state()) == "withdrawn"
    plugin["open_panel"]()
    wait_ui(lambda: panel.root.state() == "normal", message="面板未能重新显示")

    # 非法局域网地址 / 端口不应启动会话。
    def bad_toggle():
        panel.options[0].delete(0, "end")
        panel.options[0].insert(0, "127.0.0.1")
        panel.toggle()
        return panel.state_text.get()

    assert "设置无效：请选择局域网地址" in call_ui(bad_toggle)
    assert call_ui(lambda: panel.task is None)

    # 调试模式：宿主未就绪时延后重试，就绪后注册双钩子。
    call_ui(lambda: panel.penalty.current(1))
    call_ui(panel.toggle_debug)
    wait_ui(lambda: panel.debug and panel.retry and panel.pending is None,
            message="调试模式未进入等待宿主")
    assert "3 秒后重试" in call_ui(lambda: panel.state_text.get())
    assert hook_ids() == []

    game.ready = True
    call_ui(lambda: setattr(panel, "retry", time.monotonic() - 1))
    wait_ui(lambda: panel.debug and panel.ready, message="调试观察钩未就绪")
    assert call_ui(lambda: panel.state_text.get()) == "模拟连接 · 监听中"
    assert sorted(hook_ids()) == [761, 762]
    assert call_ui(lambda: game.host.owner) == "LCD_lab.view"
    assert call_ui(lambda: game.host.hook_list[0]["method"]) == "OnTakeHPDamageInBattle"

    game.host.push_event(dict(id=761, a=1, b=1, c=999, d=100, e=10))
    game.host.push_event(dict(id=761, a=2, b=0, c=60, d=100, e=50))
    wait_ui(lambda: panel.peak > 55, message="调试模式未处理友方受击")
    logs = log_text()
    assert "命中 761" in logs and "非玩家" in logs and "合计 60" in logs
    assert 55 < call_ui(lambda: panel.peak) < 57
    assert call_ui(lambda: panel.client is None and panel.task is None)

    drawn = []

    def capture_meter():
        original = panel.draw_meter

        def draw(level):
            drawn.append(level)
            original(level)

        panel.draw_meter = draw

    call_ui(capture_meter)
    game.host.push_event(dict(id=762, a=2, b=0, c=10101, d=1, e=0, f=0))
    wait_ui(lambda: panel.death_time is not None, message="死亡提示未触发")
    assert "命中 762" in log_text() and "罪人死亡" in log_text()
    wait_ui(lambda: any(round(level) == 100 for level in drawn),
            message="死亡时仪表未升至 100%")
    assert 55 < call_ui(lambda: panel.peak) < 57

    call_ui(panel.stop)
    wait_ui(lambda: not panel.debug and not panel.active and panel.pending is None)
    assert hook_ids() == [] and call_ui(lambda: panel.state_text.get()) == "已停止"

    # 真实网络线程 + 虚拟手机：关闭死亡惩罚时只登记 761。
    urls = []

    def install_capture():
        original = panel.draw

        def capture(url):
            urls.append(url)
            original(url)

        panel.draw = capture
        panel.penalty.current(0)
        panel.options[5].delete(0, "end")
        panel.options[5].insert(0, "2")
        panel.read_params()

    call_ui(install_capture)
    game.ready = False
    port = free_port()
    call_ui(panel._start_session, "127.0.0.1", port)
    wait_ui(lambda: bool(urls), message="未生成二维码链接")
    url = call_ui(lambda: urls[-1])
    assert url.startswith("https://www.dungeon-lab.com/app-download.php#DGLAB-SOCKET#ws://127.0.0.1:")
    assert call_ui(lambda: panel.connect.cget("text")) == "断开连接"
    assert call_ui(lambda: panel.debug_button.instate(["disabled"]))
    assert call_ui(lambda: panel.reverse.instate(["disabled"]))

    async with websockets.connect(f"ws://127.0.0.1:{port}") as phone:
        hello = json.loads(await asyncio.wait_for(phone.recv(), 3))
        assert hello["type"] == "bind" and hello["message"] == "targetId"
        await phone.send(json.dumps(dict(
            type="bind", clientId=url.rsplit("/", 1)[-1],
            targetId=hello["clientId"], message="DGLAB", lcdSimulator=True,
        )))
        reply = json.loads(await asyncio.wait_for(phone.recv(), 3))
        assert reply["type"] == "bind" and reply["message"] == "200"
        assert reply["lcdRecovery"] == 1
        wait_ui(lambda: panel.client is not None, message="面板未记录已绑定手机")
        wait_ui(lambda: panel.active and panel.retry and panel.pending is None,
                message="绑定后未自动开启联动并等待游戏")
        assert "游戏未就绪，3 秒后重试" in call_ui(lambda: panel.state_text.get())
        assert call_ui(lambda: panel.arm.cget("text")) == "暂停联动"
        assert hook_ids() == []

        # 游戏就绪后自动重试，无需点击按钮。
        game.ready = True
        call_ui(lambda: setattr(panel, "retry", time.monotonic() - 1))
        wait_ui(lambda: panel.active and panel.ready, message="自动联动观察钩未就绪")
        assert hook_ids() == [761]
        assert call_ui(lambda: panel.state_text.get()) == "联动中 · 等待友方受击"

        game.host.push_event(dict(id=761, a=2, b=0, c=60, d=100, e=50))
        wait_ui(lambda: panel.peak > 55, message="联动未处理受击事件")
        packet = json.loads(await asyncio.wait_for(phone.recv(), 3))
        assert packet["type"] == "msg" and "pulse-A" in packet["message"]
        from simulator import coefficient

        peak = call_ui(lambda: panel.peak)
        assert list(coefficient(packet["message"])) == [("A", round(peak))]
        assert "表现伤害 60 · 已发送至 A 通道" in log_text()

        game.host.push_event(dict(id=761, a=2, b=0, c=60, d=100, e=50))
        wait_ui(lambda: "冷却剩余" in panel.output.get("1.0", "end"),
                message="冷却未生效")
        try:
            await asyncio.wait_for(phone.recv(), .25)
            raise AssertionError("冷却期间重复发送")
        except asyncio.TimeoutError:
            pass

        # 未开启死亡惩罚时，即使收到死亡事件也只忽略，不显示满值。
        game.host.push_event(dict(id=762, a=2, b=0, c=10101, d=1, e=0, f=0))
        time.sleep(.15)
        assert call_ui(lambda: panel.death_time is None)
        assert hook_ids() == [761]

    call_ui(panel.stop)
    wait_ui(lambda: panel.task is None and panel.client is None and
            panel._session_token is None, message="断开后界面未复位")
    assert call_ui(lambda: panel.state_text.get()) in ("已停止", "手机已断开")
    assert hook_ids() == []
    assert not call_ui(lambda: panel.connect.instate(["disabled"]))
    assert not call_ui(lambda: panel.reverse.instate(["disabled"]))
    assert not call_ui(lambda: panel.debug_button.instate(["disabled"]))

    # 第二次会话：开启死亡惩罚，模拟器收到 lcdDeath 且不发送满幅波形。
    def enable_death():
        panel.penalty.current(1)
        panel.options[5].delete(0, "end")
        panel.options[5].insert(0, "0")
        panel.read_params()

    call_ui(enable_death)
    port = free_port()
    call_ui(panel._start_session, "127.0.0.1", port)
    wait_ui(lambda: len(urls) >= 2, message="第二次会话未生成二维码")
    url = call_ui(lambda: urls[-1])
    async with websockets.connect(f"ws://127.0.0.1:{port}") as phone:
        hello = json.loads(await asyncio.wait_for(phone.recv(), 3))
        await phone.send(json.dumps(dict(
            type="bind", clientId=url.rsplit("/", 1)[-1],
            targetId=hello["clientId"], message="DGLAB", lcdSimulator=True,
        )))
        reply = json.loads(await asyncio.wait_for(phone.recv(), 3))
        assert reply["message"] == "200" and reply["lcdRecovery"] == 1
        wait_ui(lambda: panel.client is not None and panel.active and panel.ready,
                message="第二次绑定后未自动开启联动")
        assert call_ui(lambda: panel.arm.cget("text")) == "暂停联动"
        assert sorted(hook_ids()) == [761, 762]

        call_ui(drawn.clear)
        game.host.push_event(dict(id=762, a=2, b=0, c=10101, d=1, e=0, f=0))
        wait_ui(lambda: panel.death_time is not None, message="联动死亡提示未触发")
        death = json.loads(await asyncio.wait_for(phone.recv(), 3))
        assert death == {"type": "lcdDeath"}, death
        assert call_ui(lambda: panel.peak) == 0
        wait_ui(lambda: any(round(level) == 100 for level in drawn),
                message="联动死亡时仪表未升至 100%")
        assert "罪人死亡" in log_text()
        try:
            await asyncio.wait_for(phone.recv(), .15)
            raise AssertionError("死亡提示不应发送设备波形")
        except asyncio.TimeoutError:
            pass

    call_ui(panel.stop)
    wait_ui(lambda: panel.task is None and panel.client is None and
            panel._session_token is None, message="第二次断开后界面未复位")
    assert hook_ids() == []

    # 观察钩注册失败和池异常均能回滚，不残留钩子。
    game.fail_install = True
    call_ui(panel.toggle_debug)
    wait_ui(lambda: panel.state_text.get() == "观察钩注册失败",
            message="注册失败未正确提示")
    assert hook_ids() == [] and not call_ui(lambda: panel.debug)
    assert not call_ui(lambda: panel.debug_button.instate(["disabled"]))
    assert call_ui(lambda: panel.arm.cget("text")) == "开启联动"


async def main():
    game = FakeGame()
    manager = Manager()
    args = dict(
        Namespaces=SimpleNamespace(space=lambda name: SimpleNamespace(game=game)),
        AddonName="LCD_lab",
        AddonManager=manager,
    )
    plugin = runpy.run_path(str(ROOT / "scr.py"), init_globals={"ADDON_ARG": args})
    open_panel = plugin["open_panel"]
    assert manager.registered == [("LCD_lab", open_panel, "打开郊狼实验室")]
    assert manager.gamestart_funcs == [open_panel]
    check_functions(plugin)

    globals_ = open_panel.__globals__
    open_panel()
    deadline = time.monotonic() + 5
    while globals_["panel_instance"] is None and time.monotonic() < deadline:
        time.sleep(.02)
    assert globals_["panel_instance"] is not None
    try:
        await check_app(game, plugin, globals_)
    finally:
        tk_thread = globals_["_tk_thread"]
        plugin["on_unload"]()
        if tk_thread is not None:
            tk_thread.join(4)
            assert not tk_thread.is_alive(), "Tk 线程未退出"
        assert globals_["panel_instance"] is None
        plugin["open_panel"]()
        time.sleep(.1)
        assert globals_["panel_instance"] is None and globals_["_tk_thread"] is None
    print("smoke ok")


if __name__ == "__main__":
    asyncio.run(asyncio.wait_for(main(), 20))
