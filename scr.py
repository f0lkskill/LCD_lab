"""浮士德启动器入口：独立 Tk 线程面板 + 受伤/死亡观察钩（全线程安全）。"""

import asyncio
import ipaddress
import queue
import socket
import sys
import threading
import time
from pathlib import Path
import tkinter as tk
from tkinter import ttk

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "vendor.zip"))
import qrcode
from transport import Session, fading_level

ADDON_NAME = ADDON_ARG["AddonName"]
METHOD = "OnTakeHPDamageInBattle"
EVENT = 761
DEATH = 762
GAME = ADDON_ARG["Namespaces"].space("warp").game
LOCK = threading.Lock()
STOP = threading.Event()

panel_instance = None
_tk_thread = None
_tk_ready = threading.Event()
_ui_queue = queue.SimpleQueue()


def local_ip():
    return [
        ip
        for ip in socket.gethostbyname_ex(socket.gethostname())[2]
        if ipaddress.ip_address(ip).is_private and not ip.startswith("127.")
    ]


def pulse(level):
    return (20,) * 4, (level, round(level * 2 / 3), round(level / 3), 0)


def feedback(remaining, damage, sensitivity):
    return 100 - (100 - remaining) * 2 ** (-damage * sensitivity / 50)


def install(host, deaths=False):
    host.bind_owner(ADDON_NAME + ".view")
    state = {"off": 0xD8, "deref": True}
    host.hook(
        "BattleUnitView",
        METHOD,
        argc=9,
        event=EVENT,
        actions=0,
        reads=[
            {"arg": 0, "kind": "int", "off": [{"off": 0x120, "deref": False}], "out": 0},
            {"arg": 0, "kind": "int", "off": [state, {"off": 0x54, "deref": False}], "out": 1},
            {"arg": 3, "kind": "int", "out": 2},
            {"arg": 0, "kind": "int", "off": [state, {"off": 0x30, "deref": False}], "out": 3},
            {"arg": 0, "kind": "int", "off": [state, {"off": 0x3C, "deref": False}], "out": 4},
        ],
    )
    if deaths:
        view = {"off": 0x28, "deref": True}
        model = {"off": 0x98, "deref": True}
        paths = [
            [view, 0x120],
            [view, state, 0x54],
            [view, model, 0x74],
            [view, state, 0x10],
            [view, state, 0x1F],
            [view, state, 0x22],
        ]
        host.hook(
            "BattleUnitViewAura",
            "OnDieView",
            argc=0,
            event=DEATH,
            actions=0,
            reads=[
                {
                    "arg": 0,
                    "kind": "int",
                    "out": i,
                    "off": [*path[:-1], {"off": path[-1], "deref": False}],
                }
                for i, path in enumerate(paths)
            ],
        )
    return host.push(enabled=True)


def uninstall(host):
    host.configure(
        hooks=[h for h in host.hooks() if h.get("event_id") not in (EVENT, DEATH)]
    )
    return host.push()


def sinner_died(event):
    group, number = divmod(event["c"], 100)
    return (
        event["a"] > 0
        and event["b"] == 0
        and 101 <= group <= 112
        and number > 0
        and event["d"] & 255 == 1
        and not event["e"] & 255
        and not event["f"] & 65535
    )


def damage(events, log=lambda text: None):
    total = 0
    for event in events:
        if event["id"] != EVENT:
            continue
        uid, faction, hp = event["a"], event["b"], event["c"]
        log(
            f"命中 {EVENT}｜实例={uid} 阵营={faction} 表现伤害={hp} "
            f"视图生命={event['e']}/{event['d']} 时钟={event.get('tick')}"
        )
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


def ui_call(fn, *args, **kwargs):
    """任何线程都可调用，回调会在 Tk 线程执行。"""
    _ui_queue.put((fn, args, kwargs))


def _run_on_tk_thread():
    """唯一创建并运行 Tk 的线程。"""
    global panel_instance, _tk_thread
    try:
        panel_instance = Panel()
        _tk_ready.set()
        panel_instance.run_main_thread()
    except Exception as exc:
        print(f"[郊狼实验室] Tk 线程异常：{exc}")
        _tk_ready.set()
    finally:
        panel_instance = None
        _tk_thread = None


def _ensure_tk_thread():
    global _tk_thread
    if _tk_thread and _tk_thread.is_alive():
        return
    _tk_ready.clear()
    _tk_thread = threading.Thread(target=_run_on_tk_thread, daemon=True, name="CoyoteTk")
    _tk_thread.start()
    _tk_ready.wait(timeout=5)


class Panel:
    """只在 Tk 线程创建和操作；网络和游戏观察分别使用后台线程。"""

    def __init__(self):
        if sys.platform == "win32":
            import ctypes
            try:
                user32 = ctypes.windll.user32
                if not user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4)):
                    user32.SetThreadDpiAwarenessContext(ctypes.c_void_p(-4))
            except Exception:
                try:
                    ctypes.windll.user32.SetProcessDPIAware()
                except Exception:
                    pass

        self.root = tk.Tk()
        self.root.title("郊狼实验室")
        self.root.protocol("WM_DELETE_WINDOW", self.hide)

        pixels = round(self.root.winfo_fpixels("1i") * 15 / 96)
        body = ("Microsoft YaHei UI", -pixels)
        self.root.option_add("*Font", body)
        self.root.option_add("*TCombobox*Listbox.font", body)
        self.root.option_add("*TCombobox*Listbox.background", "#242424")
        self.root.option_add("*TCombobox*Listbox.foreground", "#eeeeea")
        self.root.option_add("*TCombobox*Listbox.selectBackground", "#ffeba1")
        self.root.option_add("*TCombobox*Listbox.selectForeground", "#101010")
        self.root.option_add("*highlightThickness", 0)

        self.running = True
        self.failed = False
        self.task = self.client = None
        self.active = self.ready = False
        self.pending = None
        self.last = 0
        self.fade_job = None
        self.peak = self.peak_time = 0
        self.display_level = 0
        self.messages = queue.SimpleQueue()
        self._host = None
        self._host_gen = 0
        self._active = False
        self._desired = 0
        self._game_gen = 0
        self._request_seq = 0
        self._poll_lock = threading.Lock()
        self._session_seq = 0
        self._session_token = None

        self._net_loop = None
        self._net_thread = None

        gold = "#ffeba1"
        self.logo = tk.PhotoImage(file=str(ROOT / "icon.png"))
        self.root.iconphoto(True, self.logo)

        style = ttk.Style(self.root)
        style.theme_use("clam")
        style.configure(".", background="#101010", foreground="#eeeeea", font=body)
        style.configure(
            "TCombobox",
            fieldbackground="#242424",
            background="#333333",
            arrowcolor=gold,
            bordercolor="#484848",
            padding=5,
        )
        style.map(
            "TCombobox",
            fieldbackground=[("disabled", "#202020"), ("readonly", "#242424")],
            selectbackground=[("readonly", "#242424")],
            selectforeground=[("readonly", "#eeeeea")],
            foreground=[("disabled", "#bbbbbb")],
        )
        style.configure(
            "TButton",
            background=gold,
            foreground="black",
            padding=8,
            borderwidth=0,
            font=("Microsoft YaHei UI", 10, "bold"),
        )
        style.map(
            "TButton",
            background=[("disabled", "#303030"), ("active", "#fff5ce")],
            foreground=[("disabled", "#aaaaaa")],
        )
        style.configure("Stop.TButton", background="#352222", foreground="#ffb3a8")
        style.map("Stop.TButton", background=[("active", "#542e2e")])

        self.debug = False
        self.retry = 0
        self.root.configure(bg="#101010")
        style.configure("Card.TFrame", background="#1c1c1e")
        style.configure("Card.TLabel", background="#1c1c1e", foreground="#eeeeea", font=body)
        style.configure(
            "Head.TLabel",
            background="#1c1c1e",
            foreground=gold,
            font=("Microsoft YaHei UI", 11, "bold"),
        )
        style.configure("TCombobox", borderwidth=0, padding=8, bordercolor="#353538")
        style.configure(
            "TEntry",
            fieldbackground="#242424",
            foreground="white",
            insertcolor=gold,
            bordercolor="#353538",
            padding=8,
        )
        style.layout(
            "TButton",
            [
                (
                    "Button.padding",
                    {
                        "sticky": "nswe",
                        "children": [("Button.label", {"sticky": "nswe"})],
                    },
                )
            ],
        )
        for name in ("TCombobox", "TEntry"):
            style.configure(
                name,
                lightcolor="#242424",
                darkcolor="#242424",
                bordercolor="#242424",
                relief="flat",
                borderwidth=0,
            )
            style.map(name, bordercolor=[("focus", "#39372e")])

        nav = tk.Frame(self.root, bg="#202022", padx=4, pady=4)
        nav.pack(fill="x", padx=16, pady=(16, 0))
        tabs = tk.Frame(self.root, bg="#101010", bd=0)
        tabs.pack(fill="both", expand=True)
        tabs.columnconfigure(0, weight=1)
        tabs.rowconfigure(0, weight=1)

        box = ttk.Frame(tabs, padding=16)
        box.columnconfigure(1, weight=1)
        logs = ttk.Frame(tabs, padding=16)
        settings = ttk.Frame(tabs, padding=16)
        buttons = []
        pages = (box, logs, settings)

        def select(index):
            self.page = index
            pages[index].tkraise()
            for n, button in enumerate(buttons):
                button.configure(
                    bg=gold if n == index else "#202022",
                    fg="#101010" if n == index else "#bcbcc2",
                )

        for index, (page, title) in enumerate(
            [(box, "主页"), (logs, "运行日志"), (settings, "设置")]
        ):
            page.grid(row=0, column=0, sticky="nsew")
            nav.columnconfigure(index, weight=1, uniform="页签")
            button = tk.Button(
                nav,
                text=title,
                command=lambda i=index: select(i),
                font=("Microsoft YaHei UI", 10, "bold"),
                relief="flat",
                bd=0,
                pady=9,
                cursor="hand2",
                activebackground=gold,
            )
            button.grid(row=0, column=index, sticky="ew")
            button.bind(
                "<Enter>",
                lambda e, i=index: i != self.page
                and e.widget.configure(bg="#3b382e", fg=gold),
            )
            button.bind(
                "<Leave>",
                lambda e, i=index: i != self.page
                and e.widget.configure(bg="#202022", fg="#bcbcc2"),
            )
            buttons.append(button)
        select(0)
        self.select = select

        network = ttk.Frame(box, style="Card.TFrame", padding=16)
        network.grid(row=0, columnspan=2, sticky="ew")
        network.columnconfigure(1, weight=1)
        box.columnconfigure(0, weight=1, uniform="操作")
        box.columnconfigure(1, uniform="操作")

        debug_card = ttk.Frame(settings, style="Card.TFrame", padding=16)
        debug_card.pack(fill="x", pady=(0, 14))
        self.debug_button = ttk.Button(
            debug_card, text="开启调试", command=self.toggle_debug
        )
        self.debug_button.pack(side="right", padx=(10, 0))
        ttk.Label(debug_card, text="调试模式", style="Head.TLabel").pack(anchor="w")

        params = ttk.Frame(settings, style="Card.TFrame", padding=16)
        params.pack(fill="x")
        params.columnconfigure(1, weight=1)
        ttk.Label(params, text="反馈参数", style="Head.TLabel").grid(
            row=0, columnspan=2, sticky="w", pady=(0, 10)
        )

        self.output = tk.Text(
            logs,
            width=44,
            height=12,
            wrap="char",
            state="disabled",
            bg="#191919",
            fg="#eeeeea",
            font=("Microsoft YaHei UI", 10),
            borderwidth=0,
            padx=10,
            pady=8,
            spacing3=5,
        )
        self.output.tag_configure("time", foreground=gold)
        style.layout(
            "Log.Vertical.TScrollbar",
            [
                (
                    "Vertical.Scrollbar.trough",
                    {
                        "sticky": "ns",
                        "children": [
                            (
                                "Vertical.Scrollbar.thumb",
                                {"expand": True, "sticky": "nswe"},
                            )
                        ],
                    },
                )
            ],
        )
        style.configure(
            "Log.Vertical.TScrollbar",
            width=7,
            arrowsize=7,
            gripcount=0,
            troughcolor="#191919",
            background="#655f4d",
            borderwidth=0,
            bordercolor="#191919",
            lightcolor="#655f4d",
            darkcolor="#655f4d",
        )
        thumb = [("pressed", "#ffeba1"), ("active", "#bca976")]
        style.map(
            "Log.Vertical.TScrollbar",
            background=thumb,
            lightcolor=thumb,
            darkcolor=thumb,
        )
        scroll = ttk.Scrollbar(
            logs, command=self.output.yview, style="Log.Vertical.TScrollbar"
        )
        self.output.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        self.output.pack(fill="both", expand=True)

        self.options = []
        ips = local_ip()
        for row, (title, values) in enumerate(
            [
                ("电脑局域网地址", ips or [""]),
                ("监听端口", ["9999"]),
                ("反馈通道", ["A", "B"]),
                ("电击敏感度", ["1"]),
                ("恢复敏感度", ["1"]),
                ("冷却时间（秒）", ["0"]),
            ],
            start=1,
        ):
            parent = network if row <= 2 else params
            ttk.Label(parent, text=title, style="Card.TLabel").grid(
                row=row, column=0, sticky="w", padx=(0, 18)
            )
            if row in (1, 3):
                field = ttk.Combobox(
                    parent,
                    values=values,
                    width=19,
                    font=body,
                    state="readonly" if row == 3 else "normal",
                )
                field.current(0)
            else:
                field = ttk.Entry(parent, width=18, font=body)
                field.insert(0, values[0])
            field.grid(row=row, column=1, pady=5, sticky="ew")
            self.options.append(field)

        ttk.Label(params, text="取反恢复敏感度", style="Card.TLabel").grid(
            row=7, column=0, sticky="w", padx=(0, 18)
        )
        self.reverse = ttk.Combobox(
            params, values=("关闭", "开启"), width=19, font=body, state="readonly"
        )
        self.reverse.current(0)
        self.reverse.grid(row=7, column=1, pady=5, sticky="ew")

        ttk.Label(params, text="死亡惩罚", style="Card.TLabel").grid(
            row=8, column=0, sticky="w", padx=(0, 18)
        )
        self.penalty = ttk.Combobox(
            params, values=("关闭", "开启"), width=19, font=body, state="readonly"
        )
        self.penalty.current(0)
        self.penalty.grid(row=8, column=1, pady=5, sticky="ew")

        ttk.Label(params, text="窗口置顶", style="Card.TLabel").grid(
            row=9, column=0, sticky="w", padx=(0, 18)
        )
        self.topmost = ttk.Combobox(
            params, values=("关闭", "开启"), width=19, font=body, state="readonly"
        )
        self.topmost.current(1)
        self.topmost.grid(row=9, column=1, pady=5, sticky="ew")
        self.root.attributes("-topmost", True)
        self.topmost.bind(
            "<<ComboboxSelected>>",
            lambda _: self.root.attributes("-topmost", self.topmost.current() == 1),
        )

        self.controls = [*self.options, self.reverse, self.penalty]
        self.death_time = None

        self.connect = ttk.Button(box, text="生成连接码", command=self.toggle)
        self.connect.grid(row=7, column=0, pady=12, sticky="ew", padx=(0, 6))
        self.arm = ttk.Button(
            box, text="开启联动", command=self.switch, state="disabled"
        )
        self.arm.grid(row=7, column=1, sticky="ew")

        self.canvas = tk.Canvas(
            box, width=290, height=290, bg="#101010", bd=0, highlightthickness=0
        )
        self.canvas.grid(row=8, columnspan=2)
        self.preview = self.logo.subsample(5)
        self.reset_canvas()

        self.state_text = tk.StringVar(
            value="先用手机蓝牙连接设备，再生成二维码。"
        )
        self.state_text.trace_add("write", lambda *_: self.log(self.state_text.get()))

        ttk.Button(
            self.root,
            text="立即停止并断开",
            command=self.stop,
            style="Stop.TButton",
        ).pack(fill="x", padx=16, pady=(0, 12))
        self.root.bind("<Escape>", self.stop)


    # ---------- 网络线程 ----------

    def _ensure_net_loop(self):
        if self._net_loop is not None:
            return
        loop = asyncio.new_event_loop()
        self._net_loop = loop

        def runner():
            asyncio.set_event_loop(loop)
            loop.run_forever()

        self._net_thread = threading.Thread(target=runner, daemon=True, name="CoyoteNet")
        self._net_thread.start()

    # ---------- UI（仅 Tk 线程） ----------

    def log(self, text):
        out = self.output
        follow = out.yview()[1] >= 0.999
        out.configure(state="normal")
        out.insert("end", time.strftime("%H:%M:%S  "), "time")
        out.insert("end", str(text).replace("\n", " ") + "\n")
        if int(out.index("end-1c").split(".")[0]) > 1001:
            out.delete("1.0", "2.0")
        if follow:
            out.see("end")
        out.configure(state="disabled")

    def reset_canvas(self):
        self.cancel_fade()
        self.canvas.unbind("<Button-1>")
        self.peak = 0
        self.canvas.configure(cursor="")
        self.canvas.delete("all")
        self.canvas.configure(bg="#101010")
        if self.client or self.debug:
            self.meter(0)
            return
        self.canvas.create_image(145, 115, image=self.preview)
        self.canvas.create_text(
            145,
            195,
            text="等待生成连接码",
            fill="#ffeba1",
            font=("Microsoft YaHei UI", 11, "bold"),
        )
        self.canvas.create_text(
            145,
            222,
            text="手机与电脑需在同一局域网",
            fill="#aaaab2",
            font=("Microsoft YaHei UI", 9),
        )

    def cancel_fade(self):
        if self.fade_job is not None:
            self.root.after_cancel(self.fade_job)
            self.fade_job = None

    def meter(self, level, started=None):
        self.cancel_fade()
        self.peak = level
        self.peak_time = time.monotonic() if started is None else started
        initial = self.display_level
        rise = min(0.55, level / 25)

        def update():
            elapsed = time.monotonic() - self.peak_time
            value = fading_level(level, elapsed, self.recovery)
            progress = min(1, elapsed / rise) if rise else 1
            smooth = progress * progress * (3 - 2 * progress)
            self.display_level = initial + (value - initial) * smooth
            if self.death_time is not None:
                overlay = fading_level(
                    100, time.monotonic() - self.death_time, self.recovery
                )
                self.display_level = max(self.display_level, overlay)
                if not overlay:
                    self.death_time = None
            self.draw_meter(self.display_level)
            self.fade_job = (
                self.root.after(15, update)
                if value or self.death_time is not None
                else None
            )

        update()

    def draw_meter(self, level):
        c = self.canvas
        c.delete("all")
        c.create_text(
            145,
            117,
            text=f"{round(level)}%",
            fill="#ffeba1",
            font=("Segoe UI", -104, "bold"),
            tags="level",
        )
        for i in range(32):
            x = 18 + i * 8
            fill = min(1, max(0, level * 32 / 100 - i))
            color = "#" + "".join(
                f"{round(a + (b - a) * fill):02x}"
                for a, b in zip((48, 48, 52), (255, 235, 161))
            )
            c.create_rectangle(x, 216, x + 5, 234, width=0, fill=color)

    def read_params(self):
        channel, sensitivity, recovery, cooldown = [
            f.get().strip() for f in self.options[2:]
        ]
        if channel not in ("A", "B"):
            raise ValueError("通道请选择 A 或 B")
        self.channel = channel
        self.sensitivity, recovery, self.cooldown = map(
            float, (sensitivity, recovery, cooldown)
        )
        if not (
            0.1 <= self.sensitivity <= 2
            and 0.1 <= recovery <= 2
            and 0 <= self.cooldown <= 60
        ):
            raise ValueError("电击和恢复敏感度 0.1–2，冷却 0–60 秒")
        self.recovery = 2 - recovery if self.reverse.current() == 1 else recovery
        self.last = 0

    def draw(self, url):
        def copy_url(_):
            self.root.clipboard_clear()
            self.root.clipboard_append(url)
            self.state_text.set("绑定链接已复制，请勿分享给他人")

        self.canvas.configure(cursor="hand2")
        self.canvas.bind("<Button-1>", copy_url)
        self.canvas.delete("all")
        self.canvas.configure(bg="white")
        code = qrcode.QRCode()
        code.add_data(url)
        matrix = code.get_matrix()
        size = 290 // len(matrix)
        pad = (290 - len(matrix) * size) // 2
        for y, row in enumerate(matrix):
            for x, black in enumerate(row):
                if black:
                    a, b = pad + x * size, pad + y * size
                    self.canvas.create_rectangle(
                        a, b, a + size, b + size, fill="black", width=0
                    )


    # ---------- 游戏钩子后台线程 ----------

    def _discard_host(self, gen):
        """后台线程异常时，只撤销自己这一代已登记的宿主。"""
        host = None
        with self._poll_lock:
            if self._host_gen == gen:
                host, self._host = self._host, None
                self._host_gen = 0
                self._active = False
                if self._desired == gen:
                    self._desired = 0
        if host is not None:
            try:
                uninstall(host)
            except Exception:
                pass

    def _stop_observer(self):
        """只在 Tk 线程调用：让后台启动失效，并撤销已登记的观察钩。"""
        self.pending = None
        host = None
        with self._poll_lock:
            self._desired = 0
            self._game_gen += 1
            self._active = False
            host, self._host = self._host, None
            self._host_gen = 0
        if host is not None:
            try:
                result = uninstall(host)
            except Exception as exc:
                self.log(f"撤销观察钩失败：{exc}")
            else:
                self.log(f"撤销观察钩：{result}")

    def _game_start(self, req, gen, deaths):
        """后台线程：检查宿主并注册观察钩。"""
        try:
            ui_call(self.log, "检查 WarpHook 注入宿主就绪状态")
            if not GAME.wait_ready(1):
                self.messages.put((req, "waiting"))
                return
            with self._poll_lock:
                if self._desired != gen:
                    return
                host = GAME.live().host()
                self._host, self._host_gen = host, gen
                ui_call(self.log, f"宿主已就绪，注册 BattleUnitView.{METHOD}")
                result = install(host, deaths)
                if result != "已生效":
                    try:
                        uninstall(host)
                    except Exception:
                        pass
                    self._host = None
                    self._host_gen = 0
                    self._active = False
                    failed = True
                else:
                    self._active = True
                    history = len(host.events())
                    failed = False
            if failed:
                self.messages.put((req, "failed"))
                return
            ui_call(self.log, f"观察钩注册返回：{result}")
            ui_call(self.log, f"清理历史事件 {history} 条，开始监听事件 {EVENT}")
            self.messages.put((req, "ready"))
        except Exception as exc:
            self._discard_host(gen)
            ui_call(self.log, f"游戏观察异常：{exc}")
            self.messages.put((req, "error"))

    def _game_poll(self, req, gen, deaths_enabled):
        """后台线程：读取新事件并汇总本批友方表现伤害。"""
        try:
            with self._poll_lock:
                if (
                    self._desired != gen
                    or not self._active
                    or self._host_gen != gen
                    or self._host is None
                ):
                    return
                host = self._host
                events = host.events()
            died = False
            if deaths_enabled:
                for event in events:
                    if event["id"] == DEATH:
                        accepted = sinner_died(event)
                        ui_call(
                            self.log,
                            f"命中 762｜实例={event['a']} 人格={event['c']} "
                            f"罪人死亡={accepted}",
                        )
                        died |= accepted
            total = damage(events, lambda text: ui_call(self.log, text))
            self.messages.put((req, f"{'death:' if died else ''}{total}"))
        except Exception as exc:
            self._discard_host(gen)
            ui_call(self.log, f"游戏观察异常：{exc}")
            self.messages.put((req, "error"))

    def request(self, command):
        """只在 Tk 线程调用；结果通过 messages 交回 Tk 线程。"""
        if command == "off":
            self._stop_observer()
            return
        if self.pending is not None:
            return
        if command == "on" and self.penalty.current() == 1:
            command = "on-death"
        self._request_seq += 1
        req = self._request_seq
        if command in ("on", "on-death"):
            with self._poll_lock:
                self._game_gen += 1
                gen = self._game_gen
                self._desired = gen
            self.pending = (time.monotonic(), req)
            threading.Thread(
                target=self._game_start,
                args=(req, gen, command == "on-death"),
                daemon=True,
                name="CoyoteHooks",
            ).start()
        elif command == "poll":
            deaths_enabled = self.penalty.current() == 1
            with self._poll_lock:
                gen = self._game_gen
                valid = (
                    self._desired == gen
                    and self._active
                    and self._host_gen == gen
                )
            if not valid:
                return
            self.pending = (time.monotonic(), req)
            threading.Thread(
                target=self._game_poll,
                args=(req, gen, deaths_enabled),
                daemon=True,
                name="CoyotePoll",
            ).start()

    # ---------- 会话（Tk 线程发起，网络线程执行） ----------

    def _session_ui(self, token, fn, *args):
        def invoke():
            if token == self._session_token:
                fn(*args)

        ui_call(invoke)

    def _session_bound(self, client):
        self.client = client
        self.reset_canvas()
        self.arm.configure(state="normal")
        self.state_text.set("手机已绑定 · 自动开启联动并检查游戏宿主")
        self.switch()

    def _finish_session(self, token):
        if token != self._session_token:
            return
        self.disarm()
        self.client = None
        self.task = None
        self._session_token = None
        self.debug_button.configure(state="disabled" if self.failed else "normal")
        self.reset_canvas()
        self.arm.configure(state="disabled")
        self.connect.configure(text="生成连接码")
        for field in self.controls:
            field.state(["!disabled"])

    def toggle(self):
        if self.debug or self.failed:
            return
        if self.task:
            self.stop()
            return
        try:
            ip, port = [f.get().strip() for f in self.options[:2]]
            addr = ipaddress.IPv4Address(ip)
            if not addr.is_private or addr.is_unspecified or addr.is_loopback:
                raise ValueError("请选择局域网地址")
            port = int(port)
            if not 1024 <= port <= 65535:
                raise ValueError("端口 1024–65535")
            self.read_params()
        except (KeyError, ValueError) as exc:
            self.state_text.set(f"设置无效：{exc}")
            return
        self._start_session(ip, port)

    def _start_session(self, ip, port):
        """在 Tk 线程启动一次网络会话；参数快照传入网络线程。"""
        for field in self.controls:
            field.state(["disabled"])
        self.connect.configure(text="断开连接")
        self.debug_button.configure(state="disabled")
        self._ensure_net_loop()
        self._session_seq += 1
        token = self._session_seq
        self._session_token = token
        self.task = asyncio.run_coroutine_threadsafe(
            self.session(
                ip,
                port,
                self.channel,
                self.sensitivity,
                self.recovery,
                self.cooldown,
                token,
            ),
            self._net_loop,
        )

    async def session(self, ip, port, channel, sensitivity, recovery, cooldown, token):
        """网络线程：仅绑定所选网卡，持续监听手机断开通知。"""
        try:
            client = Session(ip, port, recovery)
            async with client.server:
                self._session_ui(token, self.draw, client.url)
                self._session_ui(
                    token,
                    self.log,
                    f"监听 {ip}:{port}，通道 {channel}，电击敏感度 {sensitivity}，"
                    f"有效恢复参数 {recovery:g}，冷却 {cooldown} 秒",
                )
                self._session_ui(
                    token,
                    self.state_text.set,
                    "等待郊狼 App 扫码 · 点击二维码复制链接",
                )
                await client.bound.wait()
                if client.closed.is_set():
                    raise RuntimeError("绑定失败")
                self._session_ui(token, self._session_bound, client)
                await client.closed.wait()
                self._session_ui(token, self.state_text.set, "手机已断开")
        except Exception as exc:
            self._session_ui(token, self.state_text.set, f"连接失败：{exc}")
        finally:
            ui_call(self._finish_session, token)

    def toggle_debug(self):
        if self.debug:
            self.stop()
            return
        if self.task or self.failed:
            return
        if self.pending is not None:
            self.state_text.set("等待上次查询结束，请稍后再试")
            return
        try:
            self.read_params()
        except (KeyError, ValueError) as exc:
            self.state_text.set(f"设置无效：{exc}")
            return
        self.debug = self.active = True
        for field in self.controls:
            field.state(["disabled"])
        self.debug_button.configure(text="结束调试")
        self.connect.configure(text="结束调试", command=self.toggle_debug)
        self.arm.configure(text="模拟联动中")
        self.reset_canvas()
        self.select(0)
        self.state_text.set("调试模式 · 正在检查游戏宿主")
        self.request("on")


    def disarm(self):
        self.death_time = None
        self.retry = 0
        if self.debug:
            self.last = 0
            self.debug = False
            self.debug_button.configure(text="开启调试")
            self.connect.configure(text="生成连接码", command=self.toggle)
            for field in self.controls:
                field.state(["!disabled"])
            self.reset_canvas()
        self._stop_observer()
        self.active = self.ready = False
        if self.client:
            self.meter(0)
        self.arm.configure(text="开启联动")

    def switch(self):
        if self.active:
            self.disarm()
            self.state_text.set("联动已暂停")
        elif self.client and self.pending is None:
            self.active = True
            self.arm.configure(text="暂停联动")
            self.state_text.set("正在检查游戏宿主")
            self.request("on")

    def stop(self, *_):
        self.disarm()
        if self.task:
            self.task.cancel()
        self.state_text.set("已停止")

    def hide(self):
        try:
            self.root.withdraw()
        except Exception:
            pass

    def show(self):
        try:
            self.root.deiconify()
            self.root.lift()
            self.root.focus_force()
        except Exception:
            pass

    def close(self):
        """只在 Tk 线程执行：停掉游戏钩、网络任务和独立 Tk 主循环。"""
        if not self.running:
            return
        self.stop()
        self.running = False
        task = self.task
        if task is not None:
            try:
                task.result(timeout=1)
            except Exception:
                pass
        loop, thread = self._net_loop, self._net_thread
        if loop is not None:
            try:
                loop.call_soon_threadsafe(loop.stop)
            except Exception:
                pass
        if (
            thread is not None
            and thread is not threading.current_thread()
        ):
            thread.join(timeout=1)
        if loop is not None and (thread is None or not thread.is_alive()):
            try:
                loop.close()
            except Exception:
                pass
        self._net_loop = self._net_thread = None
        self.task = self.client = None
        self._session_token = None
        try:
            self.root.destroy()
        except Exception:
            pass

    # ---------- 消息处理（在 Tk 线程内执行） ----------

    def handle(self, req, message):
        entry = self.pending
        if entry is None or entry[1] != req:
            return
        started = entry[0]
        self.pending = None
        if message == "error":
            self.active = False
            self.stop()
            self.state_text.set("观察异常，请查看日志并重新打开面板")
            self.connect.configure(state="disabled")
            self.debug_button.configure(state="disabled")
            self.failed = True
            return
        if not self.active:
            return

        if message.startswith("death:"):
            message = message[6:]
            if self.penalty.current() == 1 and time.monotonic() - started <= 1:
                self.death_time = time.monotonic()
                self.meter(self.peak, self.peak_time)
                self.log("罪人死亡 · 仪表升至 100%")
                if self.client and self._net_loop:
                    asyncio.run_coroutine_threadsafe(
                        self.client.preview_death(), self._net_loop
                    )

        if message == "waiting" and self.debug:
            self.retry = time.monotonic() + 3
            self.state_text.set("调试模式 · 宿主未就绪，3 秒后重试")
        elif message == "waiting" and self.active and self.client:
            # 扫码绑定后自动联动；游戏尚未就绪时保持联动状态并自动重试。
            self.retry = time.monotonic() + 3
            self.state_text.set("联动中 · 游戏未就绪，3 秒后重试")
        elif message in ("waiting", "failed"):
            self.disarm()
            self.state_text.set(
                "观察钩注册失败"
                if message == "failed"
                else "游戏未就绪，请进入游戏后重新开启"
            )
        elif message == "ready":
            self.ready = True
            self.state_text.set(
                "模拟连接 · 监听中" if self.debug else "联动中 · 等待友方受击"
            )
        elif message.isdecimal() and int(message):
            now = time.monotonic()
            hp = int(message)
            if now - started > 1:
                self.log(f"跳过伤害 {hp}：查询耗时 {now - started:.2f} 秒，已过期")
                return
            if now - self.last < self.cooldown:
                self.log(
                    f"跳过伤害 {hp}：冷却剩余 {self.cooldown - now + self.last:.2f} 秒"
                )
                return
            remaining = fading_level(self.peak, now - self.peak_time, self.recovery)
            total = feedback(remaining, hp, self.sensitivity)
            frame = pulse(round(total))
            self.last = now
            level = frame[1][0]
            if self.debug or not level:
                self.meter(total, now)
                return
            try:
                if self.client and self._net_loop:
                    fut = asyncio.run_coroutine_threadsafe(
                        asyncio.wait_for(
                            self.client.send_frame(self.channel, frame), 0.5
                        ),
                        self._net_loop,
                    )
                    fut.result(timeout=1)
                if self.active:
                    self.meter(total, now)
                    self.log(
                        f"表现伤害 {hp} · 已发送至 {self.channel} 通道 · 幅度 {level}%"
                    )
            except Exception as exc:
                self.stop()
                self.state_text.set(f"发送失败：{exc}")

    # ---------- Tk 主循环（Tk 线程） ----------

    def pump(self):
        if not self.running or STOP.is_set():
            self.close()
            return
        # 1) 跨线程 UI 回调
        while self.running:
            try:
                fn, args, kwargs = _ui_queue.get_nowait()
            except queue.Empty:
                break
            try:
                fn(*args, **kwargs)
            except Exception as exc:
                print(f"[郊狼实验室] UI 回调异常：{exc}")
        if not self.running:
            return
        # 2) 游戏线程消息
        while not self.messages.empty():
            try:
                req, msg = self.messages.get_nowait()
            except queue.Empty:
                break
            try:
                self.handle(req, msg)
            except Exception as exc:
                print(f"[郊狼实验室] 消息处理异常：{exc}")
        if not self.running:
            return
        # 3) 调试重试 / 轮询
        if self.active and self.retry and time.monotonic() >= self.retry:
            self.retry = 0
            self.request("on")
        if self.ready and self.pending is None:
            self.request("poll")
        if STOP.is_set():
            self.close()
            return
        self.root.after(16 if self.ready else 80, self.pump)

    def run_main_thread(self):
        self.root.after(16, self.pump)
        self.root.mainloop()


def open_panel(*_):
    """任何线程都可调用：确保 Tk 线程存在，并显示面板。"""
    with LOCK:
        if STOP.is_set():
            return
        _ensure_tk_thread()
        p = panel_instance
        if p is None:
            return
        if STOP.is_set():
            ui_call(p.close)
        else:
            ui_call(p.show)


def on_unload(*_):
    STOP.set()
    p = panel_instance
    if p is not None:
        ui_call(p.close)


disabled = deleted = on_unload
ADDON_ARG["AddonManager"].register_run_func(
    ADDON_ARG["AddonName"], open_panel, "打开郊狼实验室"
)
ADDON_ARG["AddonManager"].gamestart_funcs.append(open_panel)
