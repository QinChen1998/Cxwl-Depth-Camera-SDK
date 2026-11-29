"""Desktop theme: light instrument panels with a dark data workspace."""
from tkinter import ttk

COLORS = dict(background="#f3f6fb", surface="#ffffff", text="#172b46",
              muted="#718198", border="#dce4ef", accent="#2476ee",
              success="#138976", danger="#c54a58", plot="#101c30")


def apply_theme(root):
    root.configure(background=COLORS["background"])
    style = ttk.Style(root)
    style.theme_use("clam")
    font = ("Microsoft YaHei UI", 10)
    style.configure(".", font=font, background=COLORS["background"], foreground=COLORS["text"])
    style.configure("TFrame", background=COLORS["background"])
    style.configure("Card.TFrame", background=COLORS["surface"], relief="flat")
    style.configure("TLabel", background=COLORS["background"], foreground=COLORS["text"])
    style.configure("Card.TLabel", background=COLORS["surface"])
    style.configure("Muted.TLabel", foreground=COLORS["muted"])
    style.configure("MetricCaption.TLabel", background=COLORS["surface"], foreground=COLORS["muted"],
                    font=("Microsoft YaHei UI", 9))
    style.configure("MetricValue.TLabel", background=COLORS["surface"], font=("Segoe UI", 21, "bold"))
    style.configure("Title.TLabel", font=("Microsoft YaHei UI", 20, "bold"))
    style.configure("Badge.TLabel", background="#e5edf9", foreground=COLORS["accent"], padding=(12, 7),
                    font=("Microsoft YaHei UI", 9, "bold"))
    style.configure("TLabelframe", background=COLORS["surface"], bordercolor=COLORS["border"],
                    lightcolor=COLORS["surface"], darkcolor=COLORS["surface"], relief="solid", borderwidth=1)
    style.configure("TLabelframe.Label", background=COLORS["surface"], foreground=COLORS["text"],
                    font=("Microsoft YaHei UI", 10, "bold"))
    style.configure("TButton", background="#eaf0f8", foreground=COLORS["text"], borderwidth=0,
                    padding=(12, 8), focuscolor="none", font=font)
    style.map("TButton", background=[("disabled", "#f0f3f7"), ("pressed", "#d3e0f1"), ("active", "#dde8f7")],
              foreground=[("disabled", "#9aa8ba")])
    for name, normal, hover, text in (
            ("Primary.TButton", COLORS["accent"], "#1766d8", "#ffffff"),
            ("Success.TButton", COLORS["success"], "#087764", "#ffffff"),
            ("Danger.TButton", "#fff0f1", "#fbe0e4", COLORS["danger"])):
        style.configure(name, background=normal, foreground=text)
        style.map(name, background=[("disabled", "#e9edf3"), ("pressed", hover), ("active", hover)],
                  foreground=[("disabled", "#98a7ba"), ("!disabled", text)])
    style.configure("TEntry", fieldbackground="#ffffff", foreground=COLORS["text"], borderwidth=1,
                    bordercolor=COLORS["border"], lightcolor=COLORS["border"], darkcolor=COLORS["border"],
                    padding=(9, 7), insertcolor=COLORS["text"])
    style.map("TEntry", bordercolor=[("focus", COLORS["accent"])])
    style.configure("TCombobox", fieldbackground="#ffffff", background="#edf2f9", borderwidth=1,
                    bordercolor=COLORS["border"], padding=(8, 6), arrowcolor=COLORS["muted"])
    style.map("TCombobox", fieldbackground=[("readonly", "#ffffff")],
              foreground=[("readonly", COLORS["text"])], bordercolor=[("focus", COLORS["accent"])])
    style.configure("TNotebook", background=COLORS["background"], borderwidth=0, tabmargins=(0, 0, 0, 5))
    style.configure("TNotebook.Tab", background="#e9eef6", padding=(15, 9), borderwidth=0,
                    foreground=COLORS["muted"])
    style.map("TNotebook.Tab", background=[("selected", "#ffffff"), ("active", "#e0e9f7")],
              foreground=[("selected", COLORS["accent"])])
    style.configure("TCheckbutton", background=COLORS["surface"], foreground=COLORS["text"])
    style.map("TCheckbutton", background=[("active", COLORS["surface"])])
    style.configure("Horizontal.TProgressbar", background=COLORS["accent"], troughcolor="#e8eef7",
                    borderwidth=0, lightcolor=COLORS["accent"], darkcolor=COLORS["accent"])
    root.option_add("*TCombobox*Listbox.background", "#ffffff")
    root.option_add("*TCombobox*Listbox.foreground", COLORS["text"])
    root.option_add("*TCombobox*Listbox.selectBackground", "#e4edfc")
    root.option_add("*TCombobox*Listbox.selectForeground", COLORS["accent"])
    return style
