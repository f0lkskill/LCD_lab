"""浮士德启动器入口：管理唯一面板及受伤观察钩。"""

import json
import subprocess
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parent
GAME = ADDON_ARG["Namespaces"].space("warp").game
LOCK = threading.Lock()
STOP = threading.Event()
panel = None


def damage(events, log=lambda text: None):
    """按战斗实例查找罪人人格，同批命中只取最大生命伤害。"""
    hits = {}
    for event in events:
        if event["id"] != 34:
            continue
        log(f"命中 34｜实例={event.get('a')} 最终伤害={event.get('b')} "
            f"生命伤害={event.get('c')} 来源={event.get('d')} 动作={event.get('e')} "
            f"攻击者={event.get('f')} 时机={event.get('g')} 时钟={event.get('tick')}")
        if event["c"] > 0:
            uid = event["a"]
            hits[uid] = max(hits.get(uid, 0), event["c"])
        else:
            log("跳过：生命伤害非正")
    battle = GAME.battle() if hits else None
    best = 0
    for unit in battle or ():
        uid = unit.id
        if uid not in hits:
            continue
        hp = hits.pop(uid)
        identity = unit.identity or 0
        sinner, number = divmod(identity, 100)
        if 101 <= sinner <= 112 and number and unit.id == uid:
            best = max(best, hp)
            log(f"通过：实例 {uid} 人格 {identity}，该单位最大伤害 {hp}")
        else:
            log(f"跳过：实例 {uid} 人格 {identity} 不匹配或实例已变化")
        if not hits:
            break
    for uid in hits:
        log(f"跳过：战场未找到实例 {uid}")
    if best:
        log(f"本批选取最大生命伤害 {best}")
    return best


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
                    result = GAME.clear_take_hp_damage()
                    active = False
                    log(f"撤销观察钩：{result}")
            elif line.strip() == "on" and not active:
                log("检查 WarpHook 注入宿主就绪状态")
                if not GAME.wait_ready(1):
                    proc.stdin.write("waiting\n")
                else:
                    host = GAME.live().host()
                    log("宿主已就绪，注册 OnTryTakeHpDamage")
                    result = GAME.watch_take_hp_damage()
                    log(f"观察钩注册返回：{result}")
                    if not result.get("ok"):
                        proc.stdin.write("failed\n")
                        proc.stdin.flush()
                        continue
                    active = True
                    log(f"清理历史事件 {len(host.events())} 条，开始监听事件 34")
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
            ctypes.windll.user32.MessageBoxW(0, "请按 README 安装面板依赖。", "郊狼实验室", 0)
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
    ADDON_ARG["AddonName"], open_panel, "打开郊狼实验室"
)
