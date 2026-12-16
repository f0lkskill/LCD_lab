"""浮士德启动器入口：管理唯一面板及受伤观察钩。"""

import json
import subprocess
import shutil
import sys
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parent
ADDON_NAME = ADDON_ARG["AddonName"]
METHOD = "OnTakeHPDamageInBattle"
EVENT = 761
GAME = ADDON_ARG["Namespaces"].space("warp").game
LOCK = threading.Lock()
STOP = threading.Event()
panel = None


def install(host):
    """按 7C072F46 的表现层布局，在命中时一次读取受击者和伤害。"""
    # 独立登记，避免实时门面的后台同步覆盖表现层入口。
    host.bind_owner(ADDON_NAME + ".view")
    state = {"off": 0xD8, "deref": True}
    host.hook("BattleUnitView", METHOD, argc=9, event=EVENT, actions=0, reads=[
        {"arg": 0, "kind": "int", "off": [{"off": 0x120, "deref": False}], "out": 0},
        {"arg": 0, "kind": "int", "off": [state, {"off": 0x54, "deref": False}], "out": 1},
        {"arg": 3, "kind": "int", "out": 2},
        {"arg": 0, "kind": "int", "off": [state, {"off": 0x30, "deref": False}], "out": 3},
        {"arg": 0, "kind": "int", "off": [state, {"off": 0x3C, "deref": False}], "out": 4},
    ])
    return host.push(enabled=True)


def uninstall(host):
    """只撤销本插件登记的表现层入口。"""
    host.configure(hooks=[h for h in host.hooks() if h.get("event_id") != EVENT])
    return host.push()


def damage(events, log=lambda text: None):
    """按画面受击时的阵营判定，不等待模型层战场快照。"""
    total = 0
    for event in events:
        if event["id"] != EVENT:
            continue
        uid, faction, hp = event["a"], event["b"], event["c"]
        log(f"命中 {EVENT}｜实例={uid} 阵营={faction} 表现伤害={hp} "
            f"视图生命={event['e']}/{event['d']} 时钟={event.get('tick')}")
        if uid <= 0 or event["d"] <= 0:
            log("跳过：实例或视图生命上限无效")
        elif faction != 0:
            log("跳过：非玩家阵营")
        elif hp <= 0:
            log("跳过：未提供正伤害")
        else:
            total += hp
    if total:
        log(f"本批友方表现伤害合计 {total}")
    return total


def observe(proc):
    """只在用户明确开启后读取共享队列，停止时撤钩。"""
    active = False
    def log(text):
        proc.stdin.write("log " + json.dumps(text) + "\n")
        proc.stdin.flush()

    try:
        log("启动器入口已加载，WarpHook 命名空间已获取；开启联动后检查宿主")
        for line in proc.stdout:
            if STOP.is_set():
                break
            if line.strip() == "off":
                if active:
                    result = uninstall(host)
                    active = False
                    log(f"撤销观察钩：{result}")
            elif line.strip() == "on" and not active:
                log("检查 WarpHook 注入宿主就绪状态")
                if not GAME.wait_ready(1):
                    proc.stdin.write("waiting\n")
                else:
                    host = GAME.live().host()
                    log(f"宿主已就绪，注册 BattleUnitView.{METHOD}")
                    active = True
                    result = install(host)
                    log(f"观察钩注册返回：{result}")
                    if result != "已生效":
                        uninstall(host)
                        active = False
                        proc.stdin.write("failed\n")
                        proc.stdin.flush()
                        continue
                    log(f"清理历史事件 {len(host.events())} 条，开始监听事件 {EVENT}")
                    proc.stdin.write("ready\n")
            elif line.strip() == "poll" and active:
                proc.stdin.write(f"{damage(host.events(), log)}\n")
            proc.stdin.flush()
    except Exception as exc:
        print(f"[郊狼实验室] 观察结束：{exc}")
        if proc.poll() is None:
            log(f"观察异常：{exc}")
            proc.stdin.write("error\n")
            proc.stdin.flush()
    finally:
        if proc.poll() is None:
            proc.stdin.close()
        if active:
            uninstall(host)


def open_panel(*_):
    """复用窗口，普通启动器直接复用当前解释器。"""
    global panel
    with LOCK:
        if STOP.is_set():
            return
        if panel and panel.poll() is None:
            panel.stdin.write("show\n")
            panel.stdin.flush()
            return
        python = sys.executable
        if getattr(sys, "frozen", False) or "__compiled__" in globals():
            python = shutil.which("python.exe")
        if not python:
            import ctypes
            ctypes.windll.user32.MessageBoxW(0, "需要带 Tk 的 Python 3.10 或以上版本。", "郊狼实验室", 0)
            return
        panel = subprocess.Popen(
            [python, "-E", "-S", "-B", "-u", str(ROOT / "panel.py")],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
        threading.Thread(target=observe, args=(panel,), daemon=True).start()


def on_unload(*_):
    """关闭面板并通知观察线程退出。"""
    STOP.set()
    with LOCK:
        if panel and panel.poll() is None:
            panel.terminate()


disabled = deleted = on_unload
ADDON_ARG["AddonManager"].register_run_func(
    ADDON_ARG["AddonName"], open_panel, "打开郊狼实验室"
)
ADDON_ARG["AddonManager"].gamestart_funcs.append(open_panel)
