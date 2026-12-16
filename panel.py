"""独立面板：在同一个事件循环内处理扫码、状态和有限时长的反馈。"""

import asyncio
import json
import ipaddress
import queue
import socket
import sys
import threading
import time
from pathlib import Path
import tkinter as tk
from tkinter import ttk

sys.path.insert(0, str(Path(__file__).with_name("vendor.zip")))
import qrcode
from transport import Session, fading_level


def local_ip():
    """优先列出本机的局域网地址。"""
    return [ip for ip in socket.gethostbyname_ex(socket.gethostname())[2]
            if ipaddress.ip_address(ip).is_private and not ip.startswith("127.")]


def pulse(level):
    """将当前系数编码为单帧递减波形。"""
    return (20,) * 4, (level, round(level * 2 / 3), round(level / 3), 0)


def feedback(remaining, damage, sensitivity):
    """按剩余空间逐渐饱和，默认每五十点伤害填充一半余量。"""
    return 100 - (100 - remaining) * 2 ** (-damage * sensitivity / 50)


class Panel:
    """连接和输出均为本次会话有效，断开后必须重新确认。"""

    def __init__(self):
        if sys.platform == "win32":
            import ctypes
            try:
                user32 = ctypes.windll.user32
                if not user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4)):
                    user32.SetThreadDpiAwarenessContext(ctypes.c_void_p(-4))
            except AttributeError:
                ctypes.windll.user32.SetProcessDPIAware()
        self.root = tk.Tk()
        # 按实际屏幕密度取整到物理像素，标签与输入值共用同一字体。
        pixels = round(self.root.winfo_fpixels("1i") * 15 / 96)
        body = ("Microsoft YaHei UI", -pixels)
        self.root.option_add("*Font", body)
        self.root.option_add("*TCombobox*Listbox.font", body)
        self.root.option_add("*TCombobox*Listbox.background", "#242424")
        self.root.option_add("*TCombobox*Listbox.foreground", "#eeeeea")
        self.root.option_add("*TCombobox*Listbox.selectBackground", "#ffeba1")
        self.root.option_add("*TCombobox*Listbox.selectForeground", "#101010")
        self.root.option_add("*highlightThickness", 0)
        self.root.title("郊狼实验室")
        self.root.protocol("WM_DELETE_WINDOW", self.close)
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
        gold = "#ffeba1"
        self.logo = tk.PhotoImage(file=str(Path(__file__).with_name("icon.png")))
        self.root.iconphoto(True, self.logo)
        style = ttk.Style(self.root)
        style.theme_use("clam")
        style.configure(".", background="#101010", foreground="#eeeeea",
                        font=body)
        style.configure("TCombobox", fieldbackground="#242424", background="#333333",
                        arrowcolor=gold, bordercolor="#484848", padding=5)
        style.map("TCombobox", fieldbackground=[("disabled", "#202020"), ("readonly", "#242424")],
                  selectbackground=[("readonly", "#242424")],
                  selectforeground=[("readonly", "#eeeeea")],
                  foreground=[("disabled", "#bbbbbb")])
        style.configure("TButton", background=gold, foreground="black", padding=8,
                        borderwidth=0, font=("Microsoft YaHei UI", 10, "bold"))
        style.map("TButton", background=[("disabled", "#303030"), ("active", "#fff5ce")],
                  foreground=[("disabled", "#aaaaaa")])
        style.configure("Stop.TButton", background="#352222", foreground="#ffb3a8")
        style.map("Stop.TButton", background=[("active", "#542e2e")])
        self.debug = False
        self.retry = 0
        self.root.configure(bg="#101010")
        style.configure("Card.TFrame", background="#1c1c1e")
        style.configure("Card.TLabel", background="#1c1c1e", foreground="#eeeeea", font=body)
        style.configure("Head.TLabel", background="#1c1c1e", foreground=gold,
                        font=("Microsoft YaHei UI", 11, "bold"))
        style.configure("TCombobox", borderwidth=0, padding=8, bordercolor="#353538")
        style.configure("TEntry", fieldbackground="#242424", foreground="white",
                        insertcolor=gold, bordercolor="#353538", padding=8)
        style.layout("TButton", [("Button.padding", {"sticky": "nswe", "children": [
            ("Button.label", {"sticky": "nswe"})]})])
        for name in ("TCombobox", "TEntry"):
            style.configure(name, lightcolor="#242424", darkcolor="#242424",
                            bordercolor="#242424", relief="flat", borderwidth=0)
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
                button.configure(bg=gold if n == index else "#202022",
                                 fg="#101010" if n == index else "#bcbcc2")
        for index, (page, title) in enumerate([(box, "主页"), (logs, "运行日志"), (settings, "设置")]):
            page.grid(row=0, column=0, sticky="nsew")
            nav.columnconfigure(index, weight=1, uniform="页签")
            button = tk.Button(nav, text=title, command=lambda i=index: select(i),
                               font=("Microsoft YaHei UI", 10, "bold"), relief="flat",
                               bd=0, pady=9, cursor="hand2", activebackground=gold)
            button.grid(row=0, column=index, sticky="ew")
            button.bind("<Enter>", lambda e, i=index: i != self.page and
                        e.widget.configure(bg="#3b382e", fg=gold))
            button.bind("<Leave>", lambda e, i=index: i != self.page and
                        e.widget.configure(bg="#202022", fg="#bcbcc2"))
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
        self.debug_button = ttk.Button(debug_card, text="开启调试", command=self.toggle_debug)
        self.debug_button.pack(side="right", padx=(10, 0))
        ttk.Label(debug_card, text="调试模式", style="Head.TLabel").pack(anchor="w")
        params = ttk.Frame(settings, style="Card.TFrame", padding=16)
        params.pack(fill="x")
        params.columnconfigure(1, weight=1)
        ttk.Label(params, text="反馈参数", style="Head.TLabel").grid(row=0, columnspan=2, sticky="w", pady=(0, 10))
        self.output = tk.Text(logs, width=44, height=12, wrap="char", state="disabled",
                              bg="#191919", fg="#eeeeea", font=("Microsoft YaHei UI", 10),
                              borderwidth=0, padx=10, pady=8, spacing3=5)
        self.output.tag_configure("time", foreground=gold)
        style.layout("Log.Vertical.TScrollbar", [
            ("Vertical.Scrollbar.trough", {"sticky": "ns", "children": [
                ("Vertical.Scrollbar.thumb", {"expand": True, "sticky": "nswe"})
            ]})
        ])
        style.configure("Log.Vertical.TScrollbar", width=7, arrowsize=7, gripcount=0,
                        troughcolor="#191919", background="#655f4d", borderwidth=0,
                        bordercolor="#191919", lightcolor="#655f4d", darkcolor="#655f4d")
        thumb = [("pressed", "#ffeba1"), ("active", "#bca976")]
        style.map("Log.Vertical.TScrollbar", background=thumb, lightcolor=thumb, darkcolor=thumb)
        scroll = ttk.Scrollbar(logs, command=self.output.yview, style="Log.Vertical.TScrollbar")
        self.output.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        self.output.pack(fill="both", expand=True)
        self.options = []
        ips = local_ip()
        for row, (title, values) in enumerate([
            ("电脑局域网地址", ips or [""]), ("监听端口", ["9999"]),
            ("反馈通道", ["A", "B"]), ("电击敏感度", ["1"]),
            ("恢复敏感度", ["1"]), ("冷却时间（秒）", ["0"]),
        ], start=1):
            parent = network if row <= 2 else params
            ttk.Label(parent, text=title, style="Card.TLabel").grid(row=row, column=0, sticky="w", padx=(0, 18))
            if row in (1, 3):
                field = ttk.Combobox(parent, values=values, width=19, font=body,
                                     state="readonly" if row == 3 else "normal")
                field.current(0)
            else:
                field = ttk.Entry(parent, width=18, font=body)
                field.insert(0, values[0])
            field.grid(row=row, column=1, pady=5, sticky="ew")
            self.options.append(field)
        ttk.Label(params, text="取反恢复敏感度", style="Card.TLabel").grid(
            row=7, column=0, sticky="w", padx=(0, 18))
        self.reverse = ttk.Combobox(params, values=("关闭", "开启"), width=19,
                                    font=body, state="readonly")
        self.reverse.current(0)
        self.reverse.grid(row=7, column=1, pady=5, sticky="ew")
        ttk.Label(params, text="死亡惩罚", style="Card.TLabel").grid(
            row=8, column=0, sticky="w", padx=(0, 18))
        self.penalty = ttk.Combobox(params, values=("关闭", "开启"), width=19,
                                   font=body, state="readonly")
        self.penalty.current(0)
        self.penalty.grid(row=8, column=1, pady=5, sticky="ew")
        ttk.Label(params, text="窗口置顶", style="Card.TLabel").grid(
            row=9, column=0, sticky="w", padx=(0, 18))
        self.topmost = ttk.Combobox(params, values=("关闭", "开启"), width=19,
                                    font=body, state="readonly")
        self.topmost.current(1)
        self.topmost.grid(row=9, column=1, pady=5, sticky="ew")
        self.root.attributes("-topmost", True)
        self.topmost.bind("<<ComboboxSelected>>", lambda _: self.root.attributes(
            "-topmost", self.topmost.current() == 1))
        self.controls = [*self.options, self.reverse, self.penalty]
        self.death_time = None
        self.connect = ttk.Button(box, text="生成连接码", command=self.toggle)
        self.connect.grid(row=7, column=0, pady=12, sticky="ew", padx=(0, 6))
        self.arm = ttk.Button(box, text="开启联动", command=self.switch, state="disabled")
        self.arm.grid(row=7, column=1, sticky="ew")
        self.canvas = tk.Canvas(box, width=290, height=290, bg="#101010", bd=0, highlightthickness=0)
        self.canvas.grid(row=8, columnspan=2)
        self.preview = self.logo.subsample(5)
        self.reset_canvas()
        self.state_text = tk.StringVar(value="先用手机蓝牙连接设备，再生成二维码。")
        self.state_text.trace_add("write", lambda *_: self.log(self.state_text.get()))
        ttk.Button(self.root, text="立即停止并断开", command=self.stop, style="Stop.TButton").pack(
            fill="x", padx=16, pady=(0, 12))
        self.root.bind("<Escape>", self.stop)

    def log(self, text):
        """限制日志长度，用户回看时不抢滚动位置。"""
        out = self.output
        follow = out.yview()[1] >= .999
        out.configure(state="normal")
        out.insert("end", time.strftime("%H:%M:%S  "), "time")
        out.insert("end", str(text).replace("\n", " ") + "\n")
        if int(out.index("end-1c").split(".")[0]) > 1001:
            out.delete("1.0", "2.0")
        if follow:
            out.see("end")
        out.configure(state="disabled")

    def reset_canvas(self):
        """未扫码时展示共感徽标。"""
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
        self.canvas.create_text(145, 195, text="等待生成连接码", fill="#ffeba1",
                                font=("Microsoft YaHei UI", 11, "bold"))
        self.canvas.create_text(145, 222, text="手机与电脑需在同一局域网", fill="#aaaab2",
                                font=("Microsoft YaHei UI", 9))

    def cancel_fade(self):
        """取消上一次受击的回落动画。"""
        if self.fade_job is not None:
            self.root.after_cancel(self.fade_job)
            self.fade_job = None

    def meter(self, level, started=None):
        """保留小数余量，只在显示和发送时取整。"""
        self.cancel_fade()
        self.peak = level
        self.peak_time = time.monotonic() if started is None else started
        initial = self.display_level
        rise = min(.55, level / 25)
        def update():
            elapsed = time.monotonic() - self.peak_time
            value = fading_level(level, elapsed, self.recovery)
            # 仅对显示做缓出插值，计算与发送始终使用真实累计值。
            progress = min(1, elapsed / rise) if rise else 1
            smooth = progress * progress * (3 - 2 * progress)
            self.display_level = initial + (value - initial) * smooth
            if self.death_time is not None:
                overlay = fading_level(100, time.monotonic() - self.death_time, self.recovery)
                self.display_level = max(self.display_level, overlay)
                if not overlay:
                    self.death_time = None
            self.draw_meter(self.display_level)
            self.fade_job = self.root.after(15, update) if value or self.death_time is not None else None
        update()

    def draw_meter(self, level):
        """系数与刻度使用固定百分制。"""
        c = self.canvas
        c.delete("all")
        c.create_text(145, 117, text=f"{round(level)}%", fill="#ffeba1",
                      font=("Segoe UI", -104, "bold"), tags="level")
        for i in range(32):
            x = 18 + i * 8
            fill = min(1, max(0, level * 32 / 100 - i))
            color = "#" + "".join(f"{round(a + (b-a)*fill):02x}"
                                 for a, b in zip((48, 48, 52), (255, 235, 161)))
            c.create_rectangle(x, 216, x+5, 234, width=0, fill=color)

    def read_params(self):
        """调试和实际连接共用同一套映射参数。"""
        channel, sensitivity, recovery, cooldown = [f.get().strip() for f in self.options[2:]]
        if channel not in ("A", "B"):
            raise ValueError("通道请选择 A 或 B")
        self.channel = channel
        self.sensitivity, recovery, self.cooldown = map(float, (sensitivity, recovery, cooldown))
        if not (0.1 <= self.sensitivity <= 2 and 0.1 <= recovery <= 2 and 0 <= self.cooldown <= 60):
            raise ValueError("电击和恢复敏感度 0.1–2，冷却 0–60 秒")
        self.recovery = 2 - recovery if self.reverse.current() == 1 else recovery
        self.last = 0

    def draw(self, url):
        """直接绘制二维码，保留四周静区。"""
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
                    self.canvas.create_rectangle(a, b, a + size, b + size, fill="black", width=0)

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
        for field in self.controls:
            field.state(["disabled"])
        self.connect.configure(text="断开连接")
        self.debug_button.configure(state="disabled")
        self.task = asyncio.create_task(self.session(ip, port))

    async def session(self, ip, port):
        """仅绑定所选网卡，持续监听手机断开通知。"""
        try:
            client = Session(ip, port, self.recovery)
            async with client.server:
                self.draw(client.url)
                self.log(f"监听 {ip}:{port}，通道 {self.channel}，电击敏感度 {self.sensitivity}，有效恢复参数 {self.recovery:g}，冷却 {self.cooldown} 秒")
                self.state_text.set("等待郊狼 App 扫码 · 点击二维码复制链接")
                await client.bound.wait()
                if client.closed.is_set():
                    raise RuntimeError("绑定失败")
                self.client = client
                self.reset_canvas()
                self.arm.configure(state="normal")
                self.state_text.set("手机已绑定，联动未开启")
                await client.closed.wait()
                self.disarm()
            self.state_text.set("手机已断开")
        except Exception as exc:
            self.state_text.set(f"连接失败：{exc}")
        finally:
            self.disarm()
            self.client = self.task = None
            self.debug_button.configure(state="disabled" if self.failed else "normal")
            self.reset_canvas()
            self.arm.configure(state="disabled")
            self.connect.configure(text="生成连接码")
            for field in self.controls:
                field.state(["!disabled"])

    def toggle_debug(self):
        """调试与手机连接互斥，单独申请游戏观察钩。"""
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
        if self.debug:
            self.last = 0
            self.debug = False
            self.retry = 0
            self.debug_button.configure(text="开启调试")
            self.connect.configure(text="生成连接码", command=self.toggle)
            for field in self.controls:
                field.state(["!disabled"])
            self.reset_canvas()
        if self.active:
            print("off", flush=True)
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

    def request(self, command):
        if command == "on" and self.penalty.current() == 1:
            command = "on-death"
        self.pending = time.monotonic()
        print(command, flush=True)

    def stop(self, *_):
        self.disarm()
        if self.task:
            self.task.cancel()
        self.state_text.set("已停止")

    def close(self):
        self.stop()
        self.running = False

    def listen(self):
        """父进程退出时，管道关闭也会结束面板。"""
        for line in sys.stdin:
            self.messages.put(line.strip())
        self.messages.put("close")

    async def handle(self, message):
        if message.startswith("log "):
            self.log(json.loads(message[4:]))
            return
        if message == "error":
            self.active = False
            self.stop()
            self.state_text.set("观察异常，请查看日志并重新打开面板")
            self.connect.configure(state="disabled")
            self.debug_button.configure(state="disabled")
            self.failed = True
            return
        if message == "close":
            if not self.failed:
                self.close()
            return
        if message == "show":
            self.root.deiconify()
            self.root.lift()
            return
        started, self.pending = self.pending, None
        if not self.active or started is None:
            return
        if message.startswith("death:"):
            message = message[6:]
            if self.penalty.current() == 1 and time.monotonic() - started <= 1:
                self.death_time = time.monotonic()
                self.meter(self.peak, self.peak_time)
                self.log("罪人死亡 · 仪表升至 100%")
                if self.client:
                    await self.client.preview_death()
        if self.debug and message == "waiting":
            self.retry = time.monotonic() + 3
            self.state_text.set("调试模式 · 宿主未就绪，3 秒后重试")
        elif message in ("waiting", "failed"):
            self.disarm()
            self.state_text.set("观察钩注册失败" if message == "failed" else "游戏未就绪，请进入游戏后重新开启")
        elif message == "ready":
            self.ready = True
            self.state_text.set("模拟连接 · 监听中" if self.debug else "联动中 · 等待友方受击")
        elif message.isdecimal() and int(message):
            now = time.monotonic()
            hp = int(message)
            if now - started > 1:
                self.log(f"跳过伤害 {hp}：查询耗时 {now-started:.2f} 秒，已过期")
                return
            if now - self.last < self.cooldown:
                self.log(f"跳过伤害 {hp}：冷却剩余 {self.cooldown-now+self.last:.2f} 秒")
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
                await asyncio.wait_for(self.client.send_frame(self.channel, frame), 0.5)
                if self.active:
                    self.meter(total, now)
                    self.log(f"表现伤害 {hp} · 已发送至 {self.channel} 通道 · 幅度 {level}%")
            except Exception as exc:
                self.stop()
                self.state_text.set(f"发送失败：{exc}")

    async def run(self):
        threading.Thread(target=self.listen, daemon=True).start()
        while self.running:
            self.root.update()
            while not self.messages.empty():
                await self.handle(self.messages.get())
            if self.debug and self.retry and time.monotonic() >= self.retry:
                self.retry = 0
                self.request("on")
            if self.ready and self.pending is None:
                self.request("poll")
            await asyncio.sleep(0.016 if self.ready else 0.08)
        if self.task:
            await asyncio.gather(self.task, return_exceptions=True)
        self.root.destroy()


if __name__ == "__main__":
    asyncio.run(Panel().run())
