"""独立面板：在同一个事件循环内处理扫码、状态和有限时长的反馈。"""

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

import qrcode
from pydglab_ws import Channel, DGLabWSServer, RetCode


def local_ip():
    """优先列出本机的局域网地址。"""
    return [ip for ip in socket.gethostbyname_ex(socket.gethostname())[2]
            if ipaddress.ip_address(ip).is_private and not ip.startswith("127.")]


def pulse(hp, cap, full):
    """按伤害线性缩放单帧波形，不更改手机的通道强度。"""
    level = min(cap, max(1, round(hp * cap / full)))
    return (20,) * 4, (level, level, level // 2, 0)


class Panel:
    """连接和输出均为本次会话有效，断开后必须重新确认。"""

    def __init__(self):
        self.root = tk.Tk()
        self.root.title("罪人共感  ·  郊狼 3.0")
        self.root.protocol("WM_DELETE_WINDOW", self.close)
        self.running = True
        self.task = self.client = None
        self.active = self.ready = False
        self.pending = None
        self.last = 0
        self.messages = queue.SimpleQueue()
        gold = "#ffeba1"
        self.logo = tk.PhotoImage(file=str(Path(__file__).with_name("icon.png")))
        self.root.iconphoto(True, self.logo)
        self.badge = self.logo.subsample(10)
        style = ttk.Style(self.root)
        style.theme_use("clam")
        style.configure(".", background="#101010", foreground="#eeeeea",
                        font=("Microsoft YaHei UI", 10))
        style.configure("TCombobox", fieldbackground="#242424", background="#333333",
                        arrowcolor=gold, bordercolor="#484848", padding=5)
        style.map("TCombobox", fieldbackground=[("disabled", "#202020")],
                  foreground=[("disabled", "#bbbbbb")])
        style.configure("TButton", background=gold, foreground="black", padding=8,
                        borderwidth=0, font=("Microsoft YaHei UI", 10, "bold"))
        style.map("TButton", background=[("disabled", "#303030"), ("active", "#fff5ce")],
                  foreground=[("disabled", "#aaaaaa")])
        style.configure("Stop.TButton", background="#352222", foreground="#ffb3a8")
        style.map("Stop.TButton", background=[("active", "#542e2e")])
        box = ttk.Frame(self.root, padding=20)
        box.pack()
        ttk.Label(box, image=self.badge, compound="left", text="   罪人共感",
                  foreground=gold, font=("Microsoft YaHei UI", 17, "bold")).grid(
                      row=0, columnspan=2, sticky="w", pady=(0, 12))
        self.options = []
        ips = local_ip()
        for row, (title, values) in enumerate([
            ("电脑局域网地址", ips or [""]), ("监听端口", ["9999"]),
            ("反馈通道", ["A", "B"]), ("波形幅度上限（%）", ["10"]),
            ("达到上限的生命伤害", ["50"]), ("冷却时间（秒）", ["2"]),
        ], start=1):
            ttk.Label(box, text=title).grid(row=row, column=0, sticky="w")
            field = ttk.Combobox(box, values=values, width=19)
            field.current(0)
            field.grid(row=row, column=1, pady=3)
            self.options.append(field)
        self.connect = ttk.Button(box, text="生成连接码", command=self.toggle)
        self.connect.grid(row=7, column=0, pady=12, sticky="ew", padx=(0, 6))
        self.arm = ttk.Button(box, text="开启联动", command=self.switch, state="disabled")
        self.arm.grid(row=7, column=1, sticky="ew")
        self.canvas = tk.Canvas(box, width=290, height=290, bg="#101010", highlightthickness=0)
        self.canvas.grid(row=8, columnspan=2)
        self.preview = self.logo.subsample(3)
        self.reset_canvas()
        self.status = ttk.Label(box, text="先用手机蓝牙连接设备，再生成二维码。", wraplength=300, foreground=gold)
        self.status.grid(row=9, columnspan=2, pady=8)
        ttk.Button(box, text="立即停止并断开", command=self.stop, style="Stop.TButton").grid(
            row=10, columnspan=2, sticky="ew")
        self.root.bind("<Escape>", self.stop)

    def reset_canvas(self):
        """未扫码时展示共感徽标。"""
        self.canvas.delete("all")
        self.canvas.configure(bg="#101010")
        self.canvas.create_image(145, 145, image=self.preview)

    def draw(self, url):
        """直接绘制二维码，保留四周静区。"""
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
        if self.task:
            self.stop()
            return
        try:
            ip, port, channel, cap, full, cooldown = [f.get().strip() for f in self.options]
            addr = ipaddress.IPv4Address(ip)
            if not addr.is_private or addr.is_unspecified or addr.is_loopback:
                raise ValueError("请选择局域网地址")
            port = int(port)
            self.channel = Channel[channel]
            self.cap, self.full, self.cooldown = int(cap), int(full), float(cooldown)
            if not (1024 <= port <= 65535 and 1 <= self.cap <= 100
                    and 1 <= self.full <= 9999 and 1 <= self.cooldown <= 60):
                raise ValueError("端口 1024–65535，幅度 1–100，伤害 1–9999，冷却 1–60 秒")
        except (KeyError, ValueError) as exc:
            self.status.configure(text=f"设置无效：{exc}")
            return
        for field in self.options:
            field.configure(state="disabled")
        self.connect.configure(text="断开连接")
        self.task = asyncio.create_task(self.session(ip, port))

    async def session(self, ip, port):
        """仅绑定所选网卡，持续监听手机断开通知。"""
        try:
            async with DGLabWSServer(ip, port, heartbeat_interval=20) as server:
                client = server.new_local_client()
                self.draw(client.get_qrcode(f"ws://{ip}:{port}"))
                self.status.configure(text="等待郊狼 App 扫码")
                if await client.bind() != RetCode.SUCCESS:
                    raise RuntimeError("绑定失败")
                self.client = client
                self.reset_canvas()
                self.arm.configure(state="normal")
                self.status.configure(text="手机已绑定，联动未开启")
                async for data in client.data_generator():
                    if data == RetCode.CLIENT_DISCONNECTED:
                        self.disarm()
                        break
            self.status.configure(text="手机已断开")
        except Exception as exc:
            self.status.configure(text=f"连接失败：{exc}")
        finally:
            self.disarm()
            self.client = self.task = None
            self.reset_canvas()
            self.arm.configure(state="disabled")
            self.connect.configure(text="生成连接码")
            for field in self.options:
                field.configure(state="normal")

    def disarm(self):
        if self.active:
            print("off", flush=True)
        self.active = self.ready = False
        self.arm.configure(text="开启联动")

    def switch(self):
        if self.active:
            self.disarm()
            self.status.configure(text="联动已暂停")
        elif self.client and self.pending is None:
            self.active = True
            self.arm.configure(text="暂停联动")
            self.status.configure(text="正在检查游戏宿主")
            self.request("on")

    def request(self, command):
        self.pending = time.monotonic()
        print(command, flush=True)

    def stop(self, *_):
        self.disarm()
        if self.task:
            self.task.cancel()
        self.status.configure(text="已停止")

    def close(self):
        self.stop()
        self.running = False

    def listen(self):
        """父进程退出时，管道关闭也会结束面板。"""
        for line in sys.stdin:
            self.messages.put(line.strip())
        self.messages.put("close")

    async def handle(self, message):
        if message == "close":
            self.close()
            return
        if message == "show":
            self.root.deiconify()
            self.root.lift()
            return
        started, self.pending = self.pending, None
        if not self.active or started is None:
            return
        if message == "waiting":
            self.disarm()
            self.status.configure(text="游戏未就绪，请进入游戏后重新开启")
        elif message == "ready":
            self.ready = True
            self.status.configure(text="联动中 · 等待罪人受伤")
        elif message.isdecimal() and int(message):
            now = time.monotonic()
            hp = int(message)
            if now - started > 1 or now - self.last < self.cooldown:
                return
            frame = pulse(hp, self.cap, self.full)
            self.last = now
            try:
                await asyncio.wait_for(self.client.add_pulses(self.channel, frame), 0.5)
                self.status.configure(text=f"生命伤害 {hp} · 波形幅度 {frame[1][0]}%")
            except Exception as exc:
                self.stop()
                self.status.configure(text=f"发送失败：{exc}")

    async def run(self):
        threading.Thread(target=self.listen, daemon=True).start()
        while self.running:
            self.root.update()
            while not self.messages.empty():
                await self.handle(self.messages.get())
            if self.ready and self.pending is None:
                self.request("poll")
            await asyncio.sleep(0.08)
        if self.task:
            await asyncio.gather(self.task, return_exceptions=True)
        self.root.destroy()


if __name__ == "__main__":
    asyncio.run(Panel().run())
