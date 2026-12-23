"""Dialogs used only on the Tk thread. Neither dialog persists credentials."""
from tkinter import simpledialog, ttk

from theme import COLORS

from . import ssh_credentials as credentials


class LoginDialog(simpledialog.Dialog):
    def __init__(self, parent, action, kind, host, fingerprint, previous, algorithm):
        self.action, self.kind, self.host = action, kind, host
        self.algorithm = algorithm
        self.fingerprint, self.previous = fingerprint, previous
        self.is_password = kind != "fingerprint"
        self.remember = None
        super().__init__(parent, "开发板 SSH 登录" if self.is_password else "确认开发板身份")

    def body(self, master):
        self.resizable(False, False)
        self.configure(background=COLORS["surface"])
        panel = ttk.Frame(master, style="Card.TFrame", padding=(18, 14, 18, 8))
        panel.pack(fill="both")
        if self.is_password:
            title = "已保存的密码未通过认证，请重新输入" if self.kind == "password_rejected" else "请输入开发板的 root 密码"
        else:
            title = "同一地址发现新的开发板指纹" if self.previous else "首次连接这块开发板"
        ttk.Label(panel, text=title, style="Card.TLabel", font=("Microsoft YaHei UI", 13, "bold")).pack(anchor="w")
        ttk.Label(panel, text=f"root@{self.host}   ·   {self.algorithm}   ·   {self.action}", style="Card.TLabel",
                  foreground=COLORS["accent"], wraplength=500).pack(anchor="w", pady=(3, 10))
        if self.previous and not self.is_password:
            self.key_line(panel, "上次部署", self.previous)
        self.key_line(panel, "当前指纹", self.fingerprint)
        if self.is_password:
            self.entry = ttk.Entry(panel, show="●", exportselection=False)
            self.entry.pack(fill="x", pady=(8, 4))
            if credentials.SUPPORTED and self.kind != "password_once":
                self.remember = ttk.Checkbutton(panel, text="在这台电脑上记住此板密码")
                self.remember.state(["!alternate", "selected"])
                self.remember.pack(anchor="w", pady=(5, 2))
                note = "登录成功后保存到当前 Windows 用户的凭据管理器。共用电脑或多块板共用指纹时请取消勾选。"
            else:
                note = "密码仅用于本次认证，关闭连接后需重新输入。"
            self.hint = ttk.Label(panel, style="Card.TLabel", foreground=COLORS["muted"],
                                  text=note, wraplength=480)
            self.hint.pack(anchor="w", pady=(3, 0))
            self.bind("<Return>", self.ok)
            return self.entry
        ttk.Label(panel, text="请通过板端串口或可信记录核对当前指纹。无法确认时请取消。",
                  style="Card.TLabel", foreground="#995000").pack(anchor="w", pady=(8, 2))
        detail = ("仅验证身份并断开，不执行板端命令，不更新指纹记录。" if self.action == "仅验证登录"
                  else "确认后将登录并部署。部署校验成功后才会更新本机记录。")
        ttk.Label(panel, text=detail, style="Card.TLabel").pack(anchor="w")
        self.check = ttk.Checkbutton(panel, text="我已核对当前指纹，确认是目标开发板",
                                     command=self.update_confirm)
        self.check.state(["!alternate", "!selected"])
        self.check.pack(anchor="w", pady=(10, 0))
        return self.check

    @staticmethod
    def key_line(panel, label, value):
        row = ttk.Frame(panel, style="Card.TFrame")
        row.pack(fill="x", pady=2)
        ttk.Label(row, text=label, style="Card.TLabel").pack(side="left", padx=(0, 10))
        field = ttk.Entry(row, font=("Consolas", 10), width=54)
        field.insert(0, value)
        field.configure(state="readonly")
        field.pack(side="left", fill="x", expand=True)

    def buttonbox(self):
        bar = ttk.Frame(self, style="Card.TFrame", padding=(22, 6, 22, 18))
        bar.pack(fill="x")
        text = self.action if self.is_password else "确认并继续"
        self.submit = ttk.Button(bar, text=text, style="Primary.TButton", command=self.ok)
        self.submit.pack(side="right")
        if not self.is_password:
            self.update_confirm()
        ttk.Button(bar, text="取消", command=self.cancel).pack(side="right", padx=8)
        self.bind("<Escape>", self.cancel)

    def update_confirm(self):
        self.submit.configure(state="normal" if self.check.instate(["selected"]) else "disabled")

    def validate(self):
        if not self.is_password:
            return self.check.instate(["selected"])
        if not self.entry.get():
            self.hint.configure(text="请输入 root 登录密码，或点击取消。", foreground=COLORS["danger"])
            return False
        return True

    def apply(self):
        if self.is_password:
            remember = self.remember is not None and self.remember.instate(["selected"])
            self.result = credentials.PasswordReply(self.entry.get(), remember)
        else:
            self.result = True

    def cancel(self, event=None):
        if self.is_password:
            self.entry.delete(0, "end")
        super().cancel(event)


class ForgetPasswordDialog(simpledialog.Dialog):
    """Select a public fingerprint locally. No SSH login and no credential reads."""
    def __init__(self, parent, host, keys):
        self.host, self.keys = host, keys
        super().__init__(parent, "忘记本机保存的密码")

    def body(self, master):
        self.resizable(False, False)
        panel = ttk.Frame(master, style="Card.TFrame", padding=(18, 12))
        panel.pack(fill="both")
        ttk.Label(panel, text=f"选择 root@{self.host} 对应的开发板指纹", style="Card.TLabel").pack(anchor="w")
        self.boards = ttk.Combobox(panel, values=[key.fingerprint for key in self.keys],
                                   width=58, state="readonly", font=("Consolas", 10))
        self.boards.pack(fill="x", pady=8)
        if len(self.keys) == 1:
            self.boards.current(0)
        else:
            self.boards.bind("<<ComboboxSelected>>", lambda _: self.submit.configure(state="normal"))
        ttk.Label(panel, text="只删除当前 Windows 用户保存的这块板的密码。已部署指纹和板端文件会保留。",
                  wraplength=485, foreground=COLORS["muted"], style="Card.TLabel").pack(anchor="w")
        return self.boards

    def buttonbox(self):
        bar = ttk.Frame(self, padding=(12, 4, 12, 10))
        bar.pack(fill="x")
        self.submit = ttk.Button(bar, text="忘记所选密码", command=self.ok,
                                 state="normal" if len(self.keys) == 1 else "disabled")
        self.submit.pack(side="right")
        ttk.Button(bar, text="取消", command=self.cancel).pack(side="right", padx=8)
        self.bind("<Escape>", self.cancel)

    def validate(self):
        return 0 <= self.boards.current() < len(self.keys)

    def apply(self):
        self.result = self.keys[self.boards.current()]
