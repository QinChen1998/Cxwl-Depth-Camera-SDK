"""Resizable views sharing one acquisition session. Geometry never starts or stops a sensor."""
import tkinter as tk
from tkinter import ttk

from theme import COLORS

NAMES = {"tof": "ToF", "rgb": "RGB", "imu": "IMU"}
TITLES = {"tof": "ToF   /   SPI0", "rgb": "RGB   /   H.265", "imu": "IMU   /   IIC3"}
MODES = ("自动", "左右并排", "上下排列", "上二下一", "左一右二")
GAP = 9


def geometry(keys, width, height, mode, ratios):
    """Return non-overlapping module rectangles and draggable dividers in client pixels."""
    boxes, handles = {}, []
    if not keys or min(width, height) < 36:
        return boxes, handles
    frame = (0, 0, width, height)

    def cut(rect, horizontal, default):
        x, y, w, h = rect
        extent = (w if horizontal else h) - GAP
        margin = min(210 if horizontal else 122, extent // 3)
        fraction = ratios.get((len(handles), horizontal), default)
        split = max(margin, min(extent - margin, round(extent * fraction)))
        pos = (x if horizontal else y) + split
        handle = (pos, y, GAP, h) if horizontal else (x, pos, w, GAP)
        handles.append((handle, horizontal, x if horizontal else y, extent))
        if horizontal:
            return (x, y, split, h), (pos + GAP, y, extent - split, h)
        return (x, y, w, split), (x, pos + GAP, w, extent - split)

    if len(keys) == 1:
        boxes[keys[0]] = frame
    elif len(keys) == 2:
        across = mode in ("左右并排", "左一右二") or (
            mode == "自动" and (width >= 1.12 * height) and ("imu" not in keys or width >= 2.45 * height))
        first = .5
        if mode == "自动" and not across and keys[-1] == "imu":
            first = .65
        boxes[keys[0]], boxes[keys[1]] = cut(frame, across, first)
    else:
        if mode == "自动":
            mode = "上下排列" if height > width * 1.3 else "上二下一"
        if mode == "上二下一":
            top, boxes[keys[2]] = cut(frame, False, 1 - min(.4, max(.26, 210 / height)))
            boxes[keys[0]], boxes[keys[1]] = cut(top, True, .5)
        elif mode == "左一右二":
            boxes[keys[0]], right = cut(frame, True, .5)
            boxes[keys[1]], boxes[keys[2]] = cut(right, False, .55)
        else:
            across = mode == "左右并排"
            boxes[keys[0]], pair = cut(frame, across, 1/3)
            boxes[keys[1]], boxes[keys[2]] = cut(pair, across, .5)
    return boxes, handles


class ModuleWindow(tk.Frame, tk.Wm):
    """A native Tk frame can be managed as a real top-level on Windows without cloning widgets."""

    def __init__(self, owner, key):
        super().__init__(owner.area, background=COLORS["surface"], highlightthickness=1,
                         highlightbackground=COLORS["border"], takefocus=False)
        self.owner, self.key, self.note = owner, key, ""
        self.rate = self.live_rate = ""
        self.rate_color = "#255276"
        self.header = ttk.Frame(self, style="Card.TFrame", padding=(6, 2))
        self.header.pack(fill="x")
        self.title_bar = tk.Label(self.header, text="⋮  " + TITLES[key], anchor="w", cursor="fleur",
                                  background="white", foreground="#255276", font=("Segoe UI", 10, "bold"))
        self.title_bar.bind("<ButtonPress-1>", lambda e: owner.press(key, e))
        self.title_bar.bind("<B1-Motion>", owner.motion)
        self.title_bar.bind("<ButtonRelease-1>", owner.drop)
        self.title_bar.bind("<Double-Button-1>", lambda _: owner.maximize(key))
        self.buttons = {}
        for name, title, action in (("float", "浮窗", owner.toggle_float),
                                    ("max", "最大化", owner.maximize), ("min", "最小化", owner.minimize)):
            button = ttk.Button(self.header, text=title, style="Pane.TButton", width=len(title) + 2,
                                command=lambda f=action: f(key))
            button.pack(side="right", padx=(3, 0))
            self.buttons[name] = button
        self.title_bar.pack(side="left", fill="x", expand=True)
        self.bind("<Configure>", lambda e: self.update_title() if e.widget is self else None)
        self.close_action = self.register(lambda: owner.dock(key))

    def update_title(self):
        floating = self.key in self.owner.floating
        full = self.wm_state() == "zoomed" if floating else self.owner.focus == self.key
        small = self.winfo_width() < self.owner.bar_limit
        narrow = self.winfo_width() < self.owner.bar_limit * 0.72
        title = NAMES[self.key] if small else TITLES[self.key]
        if self.note:
            title = NAMES[self.key] + " · " + self.note
        if self.rate or self.live_rate:
            title = NAMES[self.key] + "  ·  " + (self.rate or self.live_rate)
        self.title_bar.configure(text=("" if floating or small else "⋮  ") + title,
                                 foreground=self.rate_color if self.rate else "#255276",
                                 cursor="arrow" if floating else "fleur")
        self.buttons["float"].configure(text="停靠" if floating else "浮窗", width=4)
        self.buttons["max"].configure(text=("还原" if full else "最大化") if not narrow else ("↙" if full else "□"),
                                      width=2 if narrow else 5)
        self.buttons["min"].configure(text="－" if narrow else "最小化", width=2 if narrow else 5)

    def annotate(self, text):
        if self.note != text:
            self.note = text
            self.update_title()

    def show_rate(self, text="", color="#255276", *, live=False):
        if live:
            if text == self.live_rate:
                return
            self.live_rate = text
            if self.rate:
                return
        else:
            self.rate, self.rate_color = text, color
        self.update_title()


class SensorLayout:
    def __init__(self, area, toolbar, changed):
        self.area, self.changed = area, changed
        self.order, self.enabled, self.floating, self.hidden = list(NAMES), set(), set(), set()
        self.focus = self.drag = self.target = None
        self.ratios, self.boxes, self.specs = {}, {}, []
        self.mode = tk.StringVar(value=MODES[0])
        self.bar_limit = int(300 * float(area.tk.call("tk", "scaling")) / (96 / 72))
        self.windows = {key: ModuleWindow(self, key) for key in NAMES}
        self.controls = ttk.Frame(toolbar)
        self.reset = ttk.Button(self.controls, text="自动布局", style="Layout.TButton", command=self.auto)
        self.reset.pack(side="left", padx=(3, 0))
        self.chooser = ttk.Menubutton(self.controls, text="排列", width=4, style="Layout.TMenubutton")
        self.chooser.pack(side="left", padx=(3, 0))
        menu = tk.Menu(self.chooser, tearoff=False)
        self.chooser.configure(menu=menu)
        for option in MODES[1:]:
            menu.add_radiobutton(label=option, variable=self.mode, value=option, command=self.arrange)
        menu.add_separator()
        menu.add_command(label="所有浮窗回到主窗口", command=self.dock_all)
        menu.add_command(label="恢复默认布局", command=self.auto)
        self.tray = ttk.Frame(area)
        self.restore_buttons = {key: ttk.Button(self.tray, style="Layout.TButton", command=lambda k=key: self.restore(k))
                                for key in NAMES}
        self.empty = ttk.Label(area, text="模块已收起或浮出，点击下方按钮恢复显示。", anchor="center", style="Muted.TLabel")
        self.dividers = []
        for i in range(2):
            handle = tk.Frame(area, bg="#e4ebf5", bd=0)
            grip = tk.Frame(handle, bg="#92aaca", bd=0)
            for child in (handle, grip):
                child.bind("<B1-Motion>", lambda e, index=i: self.move_split(index, e.x_root, e.y_root))
                child.bind("<Double-1>", lambda _: self.arrange())
                child.bind("<Enter>", lambda _, h=handle: h.configure(bg="#bfd9fb"))
                child.bind("<Leave>", lambda _, h=handle: h.configure(bg="#e4ebf5"))
            self.dividers.append((handle, grip))
        area.bind("<Configure>", lambda _: self.render())
        area.winfo_toplevel().bind("<Escape>", self.exit_focus, add="+")

    def select(self, keys, v11):
        self.enabled = set(keys)
        self.v11 = v11
        self.focus = None
        self.ratios.clear()
        for key in self.floating.copy():
            if key not in self.enabled or not v11:
                self.dock(key, render=False)
        self.hidden.intersection_update(keys)
        if self.hidden == self.enabled:
            self.hidden.clear()
        if not v11:
            self.hidden.clear()
            self.order = list(NAMES)
            self.mode.set(MODES[0])
        for key, window in self.windows.items():
            if not v11:
                window.header.pack_forget()
            elif not window.header.winfo_manager():
                window.header.pack(before=window.pack_slaves()[0], fill="x")
        self.refresh()

    def auto(self):
        self.mode.set(MODES[0])
        self.order = list(NAMES)
        self.dock_all()

    def dock_all(self):
        for key in self.floating.copy():
            self.dock(key, render=False)
        self.hidden.clear()
        self.arrange()

    def arrange(self):
        self.ratios.clear()
        self.focus = None
        self.refresh()

    def refresh(self):
        for key, button in self.restore_buttons.items():
            button.pack_forget()
            if key in self.hidden or key in self.floating:
                button.configure(text=NAMES[key] + (" · 显示浮窗" if key in self.floating else " · 还原"))
                button.pack(side="left", padx=(0, 5))
            self.windows[key].update_title()
        self.changed()
        self.render()

    def render(self):
        w, h = self.area.winfo_width(), self.area.winfo_height()
        if w < 36 or h < 36:
            return
        if self.hidden or self.floating:
            th = max(31, self.tray.winfo_reqheight() + 2)
            self.tray.place(x=0, y=h - th, width=w, height=th)
            h -= th + 3
        else:
            self.tray.place_forget()
        keys = [k for k in self.order if k in self.enabled and k not in self.floating and k not in self.hidden
                and (not self.focus or self.focus == k)]
        mode = self.mode.get() if getattr(self, "v11", True) else "左右并排"
        self.boxes, self.specs = geometry(keys, w, h, mode, self.ratios)
        self.empty.place_forget()
        if not keys:
            self.empty.place(x=0, y=0, width=w, height=h)
        for key, window in self.windows.items():
            if key in self.floating:
                continue
            if key in self.boxes:
                x, y, pw, ph = self.boxes[key]
                window.place(x=x, y=y, width=pw, height=ph)
            else:
                window.place_forget()
        for i, (handle, grip) in enumerate(self.dividers):
            if i >= len(self.specs):
                handle.place_forget()
                continue
            (x, y, gw, gh), across, _, _ = self.specs[i]
            handle.configure(cursor="sb_h_double_arrow" if across else "sb_v_double_arrow")
            handle.place(x=x, y=y, width=gw, height=gh)
            grip.place(relx=.5, rely=.5, anchor="center", width=3 if across else 38, height=38 if across else 3)

    def move_split(self, index, rx, ry):
        if index < len(self.specs):
            _, across, origin, extent = self.specs[index]
            delta = rx - self.area.winfo_rootx() if across else ry - self.area.winfo_rooty()
            self.ratios[index, across] = max(.08, min(.92, (delta - origin - GAP / 2) / extent))
            self.render()

    def maximize(self, key):
        if key in self.floating:
            win = self.windows[key]
            win.wm_state("normal" if win.wm_state() == "zoomed" else "zoomed")
            win.update_title()
        else:
            self.focus = None if self.focus == key else key
            self.refresh()

    def exit_focus(self, event):
        if self.focus and event.widget.winfo_toplevel() is self.area.winfo_toplevel():
            self.focus = None
            self.refresh()

    def minimize(self, key):
        if key in self.floating:
            self.windows[key].wm_iconify()
        else:
            self.hidden.add(key)
            self.focus = None
            self.refresh()

    def restore(self, key):
        if key in self.floating:
            win = self.windows[key]
            if win.wm_state() == "iconic":
                win.wm_deiconify()
            win.lift()
        else:
            self.hidden.discard(key)
            self.focus = None
            self.refresh()

    def toggle_float(self, key):
        if key in self.floating:
            self.dock(key)
            return
        win = self.windows[key]
        self.focus = None
        self.hidden.discard(key)
        sw, sh = win.winfo_screenwidth(), win.winfo_screenheight()
        w = min(max(740, win.winfo_width()), max(420, sw - 80))
        h = min(max(520, win.winfo_height()), max(260, sh - 120))
        x = max(0, min(win.winfo_rootx(), sw - w - 24))
        y = max(30, min(win.winfo_rooty(), sh - h - 85))
        win.place_forget()
        self.floating.add(key)
        win.tk.call("wm", "manage", win)
        win.wm_title("RV1103   ·   " + NAMES[key])
        win.wm_minsize(360, 240)
        win.wm_geometry(f"{w}x{h}+{x}+{y}")
        win.wm_protocol("WM_DELETE_WINDOW", win.close_action)
        win.wm_deiconify()
        win.lift()
        self.refresh()

    def dock(self, key, render=True):
        if key not in self.floating:
            return
        win = self.windows[key]
        win.wm_withdraw()
        self.floating.remove(key)
        win.tk.call("wm", "forget", win)
        self.focus = None
        if render:
            self.refresh()

    def press(self, key, event):
        if key not in self.floating:
            self.drag = key, event.x_root, event.y_root

    def motion(self, event):
        if self.drag is None:
            return
        key, _, _ = self.drag
        x, y = event.x_root - self.area.winfo_rootx(), event.y_root - self.area.winfo_rooty()
        self.target = next((k for k, (l, t, w, h) in self.boxes.items()
                            if k != key and l <= x < l + w and t <= y < t + h), None)
        for k, win in self.windows.items():
            win.configure(highlightbackground=COLORS["accent"] if k == self.target else COLORS["border"])

    def drop(self, event):
        if self.drag is None:
            return
        key, x, y = self.drag
        self.motion(event)
        target, self.drag, self.target = self.target, None, None
        for win in self.windows.values():
            win.configure(highlightbackground=COLORS["border"])
        if max(abs(x - event.x_root), abs(y - event.y_root)) < 6:
            return
        if target:
            i, j = self.order.index(key), self.order.index(target)
            self.order[i], self.order[j] = target, key
            self.render()
        elif not (0 <= event.x_root - self.area.winfo_rootx() < self.area.winfo_width()
                  and 0 <= event.y_root - self.area.winfo_rooty() < self.area.winfo_height()):
            self.toggle_float(key)
