"""浮士德启动器入口：管理唯一面板及受伤观察钩。"""

import subprocess
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parent
GAME = ADDON_ARG["Namespaces"].space("warp").game
LOCK = threading.Lock()
STOP = threading.Event()
panel = None


def damage(events):
    """按战斗实例查找罪人人格，同批命中只取最大生命伤害。"""
    hits = {}
    for event in events:
        if event["id"] == 34 and event["c"] > 0:
            uid = event["a"]
            hits[uid] = max(hits.get(uid, 0), event["c"])
    battle = GAME.battle() if hits else None
    best = 0
    for unit in battle or ():
        uid = unit.id
        if hits.get(uid, 0) <= best:
            continue
        sinner, number = divmod(unit.identity or 0, 100)
        if 101 <= sinner <= 112 and number and unit.id == uid:
            best = hits[uid]
            if best == max(hits.values()):
                break
    return best


def observe(proc):
    """只在用户明确开启后读取共享队列，停止时撤钩。"""
    active = False
    try:
        for line in proc.stdout:
            if STOP.is_set():
                break
            if line.strip() == "off":
                if active:
                    GAME.clear_take_hp_damage()
                    active = False
            elif line.strip() == "on" and not active:
                if not GAME.wait_ready(1):
                    proc.stdin.write("waiting\n")
                else:
                    host = GAME.live().host()
                    GAME.watch_take_hp_damage()
                    active = True
                    host.events()
                    proc.stdin.write("ready\n")
            elif line.strip() == "poll" and active:
                proc.stdin.write(f"{damage(host.events())}\n")
            proc.stdin.flush()
    except Exception as exc:
        print(f"[罪人共感] 观察结束：{exc}")
    finally:
        if proc.poll() is None:
            proc.stdin.close()
        if active:
            GAME.clear_take_hp_damage()


def open_panel(*_):
    """复用已打开的窗口，依赖由插件自己的虚拟环境提供。"""
    global panel
    with LOCK:
        if STOP.is_set():
            return
        if panel and panel.poll() is None:
            panel.stdin.write("show\n")
            panel.stdin.flush()
            return
        python = ROOT / ".venv/Scripts/python.exe"
        if not python.exists():
            import ctypes
            ctypes.windll.user32.MessageBoxW(0, "请按 README 安装面板依赖。", "罪人共感", 0)
            return
        panel = subprocess.Popen(
            [str(python), "-u", str(ROOT / "panel.py")],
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
    ADDON_ARG["AddonName"], open_panel, "打开罪人共感连接与设置"
)
