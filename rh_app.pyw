# -*- coding: utf-8 -*-
"""RunningHub 提示词工具 · 桌面版（个人使用）

中文描述 -> H3 六段式英文视频提示词。直连 llm.runninghub.ai，没有 60 秒节点超时。
打包：PyInstaller --onefile --windowed
"""
import base64
import ctypes
import io
import json
import os
import queue
import re
import sys
import threading
import time
import urllib.error
import urllib.request

import tkinter as tk
from tkinter import filedialog, messagebox, ttk

APP_NAME = "RunningHub 提示词工具"
VERSION = "1.1.2"
CONFIG_NAME = "config.json"
try:
    from PIL import Image, ImageTk
    PIL_OK = True
except Exception:
    Image = None
    ImageTk = None
    PIL_OK = False

IMAGE_MAX_EDGE = 1568      # 送模型前把图片长边压到这个尺寸，省 token 又不糊
IMAGE_MAX_COUNT = 6        # 参考图上限 6 张，缩略图排成一排
THUMB = 56                 # 缩略图边长
KEY_NAME = "key.txt"
OUT_DIR_NAME = "输出"

# ---------------------------------------------------------------- 基础路径
def base_dir() -> str:
    if getattr(sys, "frozen", False):
        return os.path.dirname(os.path.abspath(sys.executable))
    return os.path.dirname(os.path.abspath(__file__))


HERE = base_dir()
CONFIG_PATH = os.path.join(HERE, CONFIG_NAME)
KEY_PATH = os.path.join(HERE, KEY_NAME)
OUT_DIR = os.path.join(HERE, OUT_DIR_NAME)

sys.path.insert(0, HERE)
try:
    import rh_prompt as core  # 单一来源：H3/普通两套系统提示词
except Exception as exc:  # pragma: no cover - 打包缺文件时给个明确提示
    core = None
    _core_err = exc

FORMATS = {"h3": "H3 六段式", "plain": "普通英文"}
MODEL_CHOICES = ["xai/grok-4.7", "xai/grok-4.6", "xai/grok-4.5", "xai/grok-4.3",
                 "openai/gpt-5.4", "openai/gpt-5.4-mini", "glm/glm-5.3-flash",
                 "bytedance/doubao-seed-2.1-turbo",
                 "google/gemini-3.7-flash", "deepseek/deepseek-v4.1-flash"]

# 读图名单实测（2026-12-06，图里写 SECRET CODE 7391 的红图）：
# 能读：grok-4.7 / grok-4.6 / grok-4.3 / gpt-5.4 / gpt-5.4-mini /
#       doubao-seed-2.1-turbo / glm-5.3-flash
# 读不了：grok-4.5（图确实传进去了 +311 token，但它外层套了约 3000 token 的
#         验证码/审核式系统提示，会把图当点选验证码乱答，或判为有害内容拒答）
#         gemini-3.7-flash / gemini-3.5-flash / qwen3.8-flash（返回瞎编）
VISION_MODELS = {"xai/grok-4.7", "xai/grok-4.6", "xai/grok-4.3",
                 "openai/gpt-5.4", "openai/gpt-5.4-mini",
                 "bytedance/doubao-seed-2.1-turbo", "glm/glm-5.3-flash"}
VISION_FALLBACK = "xai/grok-4.7"

MIN_SECONDS = 5
MAX_SECONDS = 15
DEFAULT_SECONDS = 10

DURATION_NOTE = (
    "[时长约束] 整段视频总时长必须正好 {n} 秒。\n"
    "- 所有镜头的时间戳必须落在 00:00.000 到 00:{n2}.000 之间，绝对不要超过 {n} 秒；\n"
    "- 最后一个镜头的动作在 00:{n2}.000 处结束，并写明结尾定帧；\n"
    "- summary 里必须写明总时长为 {n} 秒；\n"
    "- 如果我上面的描述里写了别的时间点，按总时长 {n} 秒等比换算后再写。"
)

DEFAULTS = {
    "base": "https://llm.runninghub.ai/v1",
    "model": "xai/grok-4.5",
    "max_tokens": 4000,
    "temperature": 0.9,
    "timeout": 900,
    "format": "h3",
    "seconds": DEFAULT_SECONDS,
}


def apply_duration(text: str, seconds: int) -> str:
    """把时长约束接到用户描述后面，让模型把镜头时间轴卡在指定秒数内。"""
    return text.rstrip() + "\n\n" + DURATION_NOTE.format(n=seconds, n2="%02d" % seconds)

COL = {
    "bg": "#15121b", "panel": "#211c2b", "panel2": "#2a2336",
    "accent": "#d9508f", "accent_dim": "#8d3560",
    "text": "#eee7f5", "muted": "#9d93ae", "ok": "#6fd08c", "warn": "#f0b45c",
}
FONT = ("Microsoft YaHei UI", 10)
FONT_S = ("Microsoft YaHei UI", 9)
FONT_TITLE = ("Microsoft YaHei UI", 15, "bold")


def load_config() -> dict:
    cfg = dict(DEFAULTS)
    try:
        with open(CONFIG_PATH, encoding="utf-8") as f:
            cfg.update({k: v for k, v in json.load(f).items() if k in DEFAULTS})
    except Exception:
        pass
    return cfg


def save_config(cfg: dict) -> None:
    try:
        with open(CONFIG_PATH, "w", encoding="utf-8") as f:
            json.dump(cfg, f, ensure_ascii=False, indent=2)
    except Exception:
        pass


def load_key() -> str:
    home = os.path.expanduser("~")
    cands = [KEY_PATH,
             os.path.join(os.path.dirname(HERE), "rh_key.txt"),
             os.path.join(os.environ.get("APPDATA", home), "RunningHubPromptTool", KEY_NAME),
             os.path.join(home, "Desktop", "RunningHub提示词工具", KEY_NAME)]
    for p in cands:
        try:
            with open(p, encoding="utf-8-sig") as f:
                k = f.read().strip()
            if k:
                return k
        except Exception:
            continue
    return ""


def save_key(key: str) -> None:
    with open(KEY_PATH, "w", encoding="utf-8") as f:
        f.write(key.strip())


# ---------------------------------------------------------------- 调 API（流式）
class ApiError(Exception):
    pass


def _explain_http(code: int, raw: str) -> str:
    """把网关的英文原始错误翻成能照着做的一句话。"""
    hint = {
        400: "请求参数被拒（可能是图片太大或格式不对）。",
        401: "key 不对或已失效，去「设置」里换一个。",
        403: "这个 key 没有该模型的权限，或所在地区受限。",
        404: "接口地址或模型名写错了，检查「设置」里的 base 与自己填的模型。",
        413: "内容太大（图片太多或太大），减少几张再试。",
        429: "请求太频繁被限流，等 10 秒再点「运行」。",
        500: "服务端内部错误，等几秒再试一次。",
        502: "模型服务暂时不可用（网关上游失败）。等 20~30 秒再点「运行」，"
             "或换 grok-4.3 / grok-4.6 / gpt-5.4-mini。",
        503: "模型服务正忙或在维护。等一会儿，或换一个模型。",
        504: "网关等待超时（通常被 60 秒左右的限制截断）。把描述缩短，"
             "或换更快的 grok-4.3。",
    }.get(code, "请求失败，稍后再试。")
    tail = ""
    if code in (400, 401, 403, 404, 413):
        short = " ".join(raw.split())[:160]
        if short:
            tail = "\n\n原始信息：" + short
    return "%s（HTTP %d）%s" % (hint, code, tail)


def stream_chat(cfg: dict, key: str, prompt: str, fmt: str, on_chunk,
                images=None) -> str:
    if core is None:
        raise ApiError("缺少 rh_prompt.py，请把工具文件夹完整拷贝再运行。")
    sys_txt = core.read_optional(core.SYSTEM_FILE) or core.FORMATS.get(fmt) or core.FORMATS["h3"]
    if images:
        # OpenAI 视觉格式：文本 + 若干 image_url（data:base64）
        user_content = [{"type": "text", "text": prompt}]
        for mime, b64 in images:
            user_content.append({"type": "image_url",
                                 "image_url": {"url": "data:%s;base64,%s" % (mime, b64)}})
    else:
        user_content = prompt
    body = {
        "model": cfg["model"],
        "messages": [{"role": "system", "content": sys_txt},
                     {"role": "user", "content": user_content}],
        "max_tokens": int(cfg["max_tokens"]),
        "temperature": float(cfg["temperature"]),
        "stream": True,
    }
    payload = json.dumps(body, ensure_ascii=False).encode("utf-8")
    url = cfg["base"].rstrip("/") + "/chat/completions"
    last = None
    for attempt in range(3):
        req = urllib.request.Request(url, data=payload, headers={
            "Authorization": "Bearer " + key,
            "Content-Type": "application/json",
        })
        try:
            resp = urllib.request.urlopen(req, timeout=int(cfg["timeout"]))
            parts = []
            for raw in resp:
                line = raw.decode("utf-8", "replace").strip()
                if not line.startswith("data:"):
                    continue
                data = line[5:].strip()
                if data == "[DONE]":
                    break
                try:
                    obj = json.loads(data)
                except json.JSONDecodeError:
                    continue
                choices = obj.get("choices") or []
                if not choices:
                    continue
                delta = choices[0].get("delta") or {}
                piece = delta.get("content")
                if not piece:
                    piece = (choices[0].get("message") or {}).get("content")
                if piece:
                    parts.append(piece)
                    on_chunk(piece)
            text = "".join(parts).strip()
            if not text:
                raise ApiError("模型返回了空内容（多半是这个模型在这条线路上不稳），换个模型再试。")
            return text
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", "replace")[:400]
            last = ApiError(_explain_http(exc.code, detail))
            if exc.code in (429, 500, 502, 503, 504) and attempt < 2:
                time.sleep(2.0 * (attempt + 1))
                continue
            raise last
        except ApiError:
            raise
        except Exception as exc:
            last = ApiError("%s: %s" % (type(exc).__name__, exc))
            if attempt < 2:
                time.sleep(1.5 * (attempt + 1))
                continue
            raise last
    raise last or ApiError("请求失败")


# ---------------------------------------------------------------- GUI
class App:
    def __init__(self, root: tk.Tk, selftest: bool = False):
        self.root = root
        self.cfg = load_config()
        self.key = load_key()
        self.q = queue.Queue()
        self.busy = False
        self.t0 = 0.0
        self.result_text = ""
        self.images = []          # [{"name","b64","mime","size"}]

        root.title("%s v%s" % (APP_NAME, VERSION))
        root.configure(bg=COL["bg"])
        root.geometry("1080x760")
        root.minsize(900, 620)
        try:
            st = ttk.Style()
            st.theme_use("clam")
            st.configure("TCombobox", fieldbackground=COL["panel2"], background=COL["panel2"],
                         foreground=COL["text"], arrowcolor=COL["muted"],
                         bordercolor=COL["panel2"], lightcolor=COL["panel2"],
                         darkcolor=COL["panel2"], selectbackground=COL["accent_dim"],
                         selectforeground="#ffffff")
            st.map("TCombobox", fieldbackground=[("readonly", COL["panel2"])],
                   foreground=[("readonly", COL["text"])])
            root.option_add("*TCombobox*Listbox.background", COL["panel2"])
            root.option_add("*TCombobox*Listbox.foreground", COL["text"])
        except Exception:
            pass
        self._build()
        root.after(80, self._pump)
        if not self.key and not selftest:
            root.after(300, self.open_settings)

    # ---------- 布局
    def _build(self):
        r = self.root
        head = tk.Frame(r, bg=COL["bg"])
        head.pack(fill="x", padx=16, pady=(12, 4))
        tk.Label(head, text=APP_NAME, font=FONT_TITLE, bg=COL["bg"],
                 fg=COL["text"]).pack(side="left")
        tk.Label(head, text="  中文进 · H3 六段式英文出 · 无 60 秒限制", font=FONT_S,
                 bg=COL["bg"], fg=COL["muted"]).pack(side="left", pady=(6, 0))

        bar = tk.Frame(r, bg=COL["bg"])
        bar.pack(fill="x", padx=16, pady=(2, 8))
        # 右侧先 pack，保证窗口再窄也不会把「运行 / 设置 / key 状态」挤出可视区
        self.btn_run = tk.Button(bar, text="▶ 运行", command=self.generate,
                                 bg=COL["accent"], fg="#fff",
                                 font=("Microsoft YaHei UI", 10, "bold"),
                                 relief="flat", bd=0, padx=16, pady=4,
                                 activebackground="#e9619c", activeforeground="#fff",
                                 cursor="hand2")
        self.btn_run.pack(side="right", padx=(8, 0))
        self.btn_set = tk.Button(bar, text="设置", command=self.open_settings,
                                 bg=COL["panel2"], fg=COL["text"], font=FONT_S,
                                 relief="flat", bd=0, padx=12, pady=4,
                                 activebackground=COL["accent_dim"], activeforeground="#fff")
        self.btn_set.pack(side="right")
        self.key_state = tk.Label(bar, text="", bg=COL["bg"], fg=COL["muted"], font=FONT_S)
        self.key_state.pack(side="right", padx=(0, 10))
        tk.Label(bar, text="格式", bg=COL["bg"], fg=COL["muted"], font=FONT_S).pack(side="left")
        self.fmt_var = tk.StringVar(value=FORMATS.get(self.cfg["format"], FORMATS["h3"]))
        self.fmt_box = ttk.Combobox(bar, textvariable=self.fmt_var, state="readonly", width=11,
                                    values=list(FORMATS.values()), font=FONT_S)
        self.fmt_box.pack(side="left", padx=(4, 14))
        self.fmt_box.bind("<<ComboboxSelected>>", lambda e: self._sync_fmt())

        tk.Label(bar, text="模型", bg=COL["bg"], fg=COL["muted"], font=FONT_S).pack(side="left")
        self.model_var = tk.StringVar(value=self.cfg["model"])
        self.model_box = ttk.Combobox(bar, textvariable=self.model_var, width=22,
                                      values=MODEL_CHOICES, font=FONT_S)
        self.model_box.pack(side="left", padx=(4, 14))

        tk.Label(bar, text="时长", bg=COL["bg"], fg=COL["muted"], font=FONT_S).pack(side="left")
        self.sec_var = tk.StringVar(value=str(int(self.cfg.get("seconds") or DEFAULT_SECONDS)))
        self.sec_box = tk.Spinbox(bar, from_=MIN_SECONDS, to=MAX_SECONDS, increment=1,
                                  width=3, textvariable=self.sec_var, justify="center",
                                  bg=COL["panel2"], fg=COL["text"], font=FONT_S,
                                  relief="flat", bd=0, highlightthickness=0,
                                  buttonbackground=COL["panel2"],
                                  insertbackground=COL["accent"], cursor="hand2")
        self.sec_box.pack(side="left", padx=(4, 2))
        self.sec_box.bind("<<Increment>>", lambda e: self._persist_seconds())
        self.sec_box.bind("<<Decrement>>", lambda e: self._persist_seconds())
        self.sec_box.bind("<FocusOut>", lambda e: self._persist_seconds())
        tk.Label(bar, text="秒", bg=COL["bg"], fg=COL["muted"], font=FONT_S).pack(
            side="left", padx=(0, 14))

        body = tk.PanedWindow(r, orient="vertical", bg=COL["bg"], sashwidth=6,
                              sashrelief="flat", bd=0)
        body.pack(fill="both", expand=True, padx=16, pady=(0, 6))

        top = tk.Frame(body, bg=COL["panel"])
        body.add(top, minsize=180, stretch="always")
        tk.Label(top, text="① 你的中文描述（多段场景 / 台词 / 参考图说明都可以写）",
                 bg=COL["panel"], fg=COL["muted"], font=FONT_S, anchor="w").pack(
            fill="x", padx=10, pady=(8, 4))
        # 参考图区：先于文本框 pack 到 top 底部，否则会被 expand 的文本框吞掉空间
        self.thumbs = tk.Frame(top, bg=COL["panel"])
        self.thumbs.pack(side="bottom", fill="x", padx=10, pady=(2, 6))
        imgrow = tk.Frame(top, bg=COL["panel"])
        imgrow.pack(side="bottom", fill="x", padx=10, pady=(0, 2))
        self.btn_img = tk.Button(imgrow, text="＋ 添加参考图", command=self.add_images,
                                 bg=COL["panel2"], fg=COL["text"], font=FONT_S,
                                 relief="flat", bd=0, padx=10, pady=3,
                                 activebackground=COL["accent_dim"], activeforeground="#fff",
                                 cursor="hand2")
        self.btn_img.pack(side="left")
        self.img_hint = tk.Label(imgrow, text="", bg=COL["panel"], fg=COL["muted"], font=FONT_S)
        self.img_hint.pack(side="left", padx=(10, 0))

        self.inp = tk.Text(top, wrap="word", bg=COL["panel"], fg=COL["text"],
                           insertbackground=COL["accent"], font=FONT, relief="flat",
                           padx=10, pady=8, undo=True)
        self.inp.pack(fill="both", expand=True, padx=10)
        self.inp.bind("<Control-Return>", lambda e: (self.generate(), "break")[1])

        btns = tk.Frame(r, bg=COL["bg"])
        btns.pack(fill="x", padx=16, pady=(2, 8))
        self.btn_go = tk.Button(btns, text="② 生成提示词  (Ctrl+Enter)", command=self.generate,
                                bg=COL["accent"], fg="#fff", font=("Microsoft YaHei UI", 10, "bold"),
                                relief="flat", bd=0, padx=18, pady=7,
                                activebackground="#e9619c", activeforeground="#fff",
                                cursor="hand2")
        self.btn_go.pack(side="left")
        for text, cmd in (("复制结果", self.copy_result), ("保存为 TXT", self.save_result),
                          ("清空", self.clear_all), ("打开输出文件夹", self.open_out_dir)):
            b = tk.Button(btns, text=text, command=cmd, bg=COL["panel2"], fg=COL["text"],
                          font=FONT_S, relief="flat", bd=0, padx=12, pady=7,
                          activebackground=COL["accent_dim"], activeforeground="#fff",
                          cursor="hand2")
            b.pack(side="left", padx=(8, 0))
        self.status = tk.Label(btns, text="", bg=COL["bg"], fg=COL["muted"], font=FONT_S)
        self.status.pack(side="right")

        bot = tk.Frame(body, bg=COL["panel"])
        body.add(bot, minsize=200, stretch="always")
        tk.Label(bot, text="③ 生成结果（点「复制结果」直接粘进 RunningHub 节点）",
                 bg=COL["panel"], fg=COL["muted"], font=FONT_S, anchor="w").pack(
            fill="x", padx=10, pady=(8, 4))
        self.out = tk.Text(bot, wrap="word", bg=COL["panel"], fg=COL["text"], font=FONT,
                           relief="flat", padx=10, pady=8)
        self.out.pack(fill="both", expand=True, padx=10, pady=(0, 10))

        self._refresh_key_state()

    # ---------- 小工具
    def _sync_fmt(self):
        for code, label in FORMATS.items():
            if label == self.fmt_var.get():
                self.cfg["format"] = code
        save_config(self.cfg)

    def _read_seconds(self):
        try:
            n = int(str(self.sec_var.get()).strip())
        except Exception:
            n = DEFAULT_SECONDS
        n = max(MIN_SECONDS, min(MAX_SECONDS, n))
        self.sec_var.set(str(n))
        return n

    def _persist_seconds(self):
        try:
            self.cfg["seconds"] = self._read_seconds()
            save_config(self.cfg)
        except Exception:
            pass

    def _refresh_key_state(self):
        if self.key:
            self.key_state.config(text="key 就绪", fg=COL["ok"])
        else:
            self.key_state.config(text="未设 key", fg=COL["warn"])

    # ---------- 参考图
    def _ingest_image(self, path):
        if not PIL_OK or len(self.images) >= IMAGE_MAX_COUNT:
            return False
        try:
            im = Image.open(path).convert("RGB")
            im.thumbnail((IMAGE_MAX_EDGE, IMAGE_MAX_EDGE))
            buf = io.BytesIO()
            im.save(buf, format="JPEG", quality=88, optimize=True)
            self.images.append({
                "name": os.path.basename(path),
                "b64": base64.b64encode(buf.getvalue()).decode("ascii"),
                "mime": "image/jpeg",
                "size": im.size,
            })
            return True
        except Exception as exc:
            try:
                messagebox.showwarning(APP_NAME, "这张读不了：%s\n%s"
                                       % (os.path.basename(path), exc), parent=self.root)
            except Exception:
                pass
            return False

    def add_images(self):
        if self.busy:
            return
        if not PIL_OK:
            messagebox.showerror(APP_NAME, "缺少 Pillow 组件，没法处理图片。", parent=self.root)
            return
        paths = filedialog.askopenfilenames(
            parent=self.root, title="选择参考图（可多选，最多 %d 张）" % IMAGE_MAX_COUNT,
            filetypes=[("图片", "*.png *.jpg *.jpeg *.webp *.bmp"), ("所有文件", "*.*")])
        if not paths:
            return
        skipped = 0
        for p in paths:
            if len(self.images) >= IMAGE_MAX_COUNT:
                skipped += 1
                continue
            self._ingest_image(p)
        self._render_images()
        if skipped:
            self._set_status("最多 %d 张，多出来的 %d 张没加" % (IMAGE_MAX_COUNT, skipped), COL["warn"])
        if self.images and self.model_var.get().strip() not in VISION_MODELS:
            self.model_var.set(VISION_FALLBACK)
            self.cfg["model"] = VISION_FALLBACK
            save_config(self.cfg)
            self._set_status("加了参考图 → 模型自动切到 %s（当前模型这条线路不读图）"
                             % VISION_FALLBACK, COL["warn"])

    def remove_image(self, idx):
        if 0 <= idx < len(self.images):
            self.images.pop(idx)
            self._render_images()

    def _render_images(self):
        for child in self.thumbs.winfo_children():
            child.destroy()
        for i, item in enumerate(self.images):
            photo = None
            try:
                im = Image.open(io.BytesIO(base64.b64decode(item["b64"])))
                im.thumbnail((THUMB, THUMB))
                photo = ImageTk.PhotoImage(im)
            except Exception:
                pass
            box = tk.Frame(self.thumbs, bg=COL["panel"])
            box.pack(side="left", padx=(0, 8))
            btn = tk.Button(box, command=lambda i=i: self.remove_image(i),
                            bg=COL["panel2"], relief="flat", bd=0, padx=2, pady=2,
                            activebackground=COL["accent_dim"], cursor="hand2")
            if photo is not None:
                btn.config(image=photo)
                btn.image = photo
            else:
                btn.config(text="?", width=4, height=2)
            btn.pack()
            tk.Label(box, text="%d" % (i + 1), bg=COL["panel"], fg=COL["accent"],
                     font=FONT_S).pack()
        if self.images:
            self.img_hint.config(text="已加 %d/%d 张 · 点图删除 · 顺序即 <Picture 1..%d>"
                                 % (len(self.images), IMAGE_MAX_COUNT, len(self.images)),
                                 fg=COL["ok"])
        else:
            self.img_hint.config(text="未加参考图（可选，最多 %d 张，排一排）" % IMAGE_MAX_COUNT,
                                 fg=COL["muted"])

    def _set_status(self, text, color=None):
        self.status.config(text=text, fg=color or COL["muted"])

    def _chunk(self, text):
        self.q.put(("chunk", text))

    def _pump(self):
        try:
            while True:
                kind, payload = self.q.get_nowait()
                if kind == "chunk":
                    self.out.insert("end", payload)
                    self.out.see("end")
                elif kind == "done":
                    self.busy = False
                    self.btn_go.config(state="normal", bg=COL["accent"])
                    self.btn_run.config(state="normal", bg=COL["accent"])
                    self.result_text = payload["text"]
                    self._set_status("完成 · %.1fs · %d 字符 · %s" % (
                        payload["secs"], len(payload["text"]), payload["file"]),
                        COL["ok"])
                elif kind == "error":
                    self.busy = False
                    self.btn_go.config(state="normal", bg=COL["accent"])
                    self.btn_run.config(state="normal", bg=COL["accent"])
                    self._set_status("失败：%s" % payload, COL["warn"])
                    if "HTTP 502" in payload and str(self.cfg.get("model", "")).startswith("xai/"):
                        # xAI 通道整体抖动时，给一次换模型重跑的机会，别让人干等
                        if messagebox.askyesno(
                                APP_NAME,
                                payload + "\n\n是不是改用 openai/gpt-5.4-mini 立刻重跑一次？",
                                parent=self.root):
                            self.model_var.set("openai/gpt-5.4-mini")
                            self.cfg["model"] = "openai/gpt-5.4-mini"
                            save_config(self.cfg)
                            self.generate()
                            return
                    else:
                        messagebox.showerror(APP_NAME, payload, parent=self.root)
                elif kind == "tick":
                    self._set_status("生成中… %.0fs（模型 4.5 较慢，别关窗口）" % payload)
        except queue.Empty:
            pass
        self.root.after(80, self._pump)

    def _ticker(self):
        while self.busy:
            self.q.put(("tick", time.time() - self.t0))
            time.sleep(0.5)

    # ---------- 动作
    def generate(self):
        if self.busy:
            return
        text = self.inp.get("1.0", "end").strip()
        imgs = [(it["mime"], it["b64"]) for it in self.images]
        if not text and not imgs:
            messagebox.showinfo(APP_NAME, "先在①里写点中文描述，或者加参考图。", parent=self.root)
            return
        if not self.key:
            self.open_settings()
            if not self.key:
                return
        self.cfg["model"] = self.model_var.get().strip() or DEFAULTS["model"]
        if imgs and self.cfg["model"] not in VISION_MODELS:
            self.cfg["model"] = VISION_FALLBACK
            self.model_var.set(VISION_FALLBACK)
            self._set_status("有参考图 → 已切到 %s（当前模型不读图）" % VISION_FALLBACK, COL["warn"])
        sec = self._read_seconds()
        self.cfg["seconds"] = sec
        save_config(self.cfg)
        self.busy = True
        self.t0 = time.time()
        self.result_text = ""
        self.out.delete("1.0", "end")
        self.btn_go.config(state="disabled", bg=COL["accent_dim"])
        self.btn_run.config(state="disabled", bg=COL["accent_dim"])
        self._set_status("生成中…（%d 秒版 · %d 张参考图）" % (sec, len(imgs)))
        threading.Thread(target=self._ticker, daemon=True).start()
        threading.Thread(target=self._worker, args=(text, self.cfg["format"], sec, imgs),
                         daemon=True).start()

    def _worker(self, text, fmt, sec, imgs):
        try:
            result = stream_chat(self.cfg, self.key, apply_duration(text, sec), fmt,
                                 self._chunk, images=imgs)
            os.makedirs(OUT_DIR, exist_ok=True)
            name = "prompt_%s.txt" % time.strftime("%Y%m%d_%H%M%S")
            path = os.path.join(OUT_DIR, name)
            with open(path, "w", encoding="utf-8") as f:
                f.write(result)
            self.q.put(("done", {"text": result, "secs": time.time() - self.t0, "file": name}))
        except Exception as exc:
            self.q.put(("error", str(exc)))

    def copy_result(self):
        text = self.out.get("1.0", "end").strip()
        if not text:
            return
        self.root.clipboard_clear()
        self.root.clipboard_append(text)
        self._set_status("已复制到剪贴板，去节点里 Ctrl+V", COL["ok"])

    def save_result(self):
        text = self.out.get("1.0", "end").strip()
        if not text:
            return
        p = filedialog.asksaveasfilename(parent=self.root, defaultextension=".txt",
                                         filetypes=[("文本", "*.txt")],
                                         initialfile="prompt_%s.txt" % time.strftime("%H%M%S"))
        if p:
            with open(p, "w", encoding="utf-8") as f:
                f.write(text)
            self._set_status("已保存到 %s" % p, COL["ok"])

    def clear_all(self):
        if self.busy:
            return
        self.inp.delete("1.0", "end")
        self.out.delete("1.0", "end")
        self._set_status("已清空")

    def open_out_dir(self):
        os.makedirs(OUT_DIR, exist_ok=True)
        os.startfile(OUT_DIR)

    # ---------- 设置窗口
    def open_settings(self):
        win = tk.Toplevel(self.root)
        win.title("设置")
        win.configure(bg=COL["panel"])
        win.geometry("560x330")
        win.transient(self.root)
        win.resizable(False, False)

        def row(y, label, value, show=None, width=44):
            tk.Label(win, text=label, bg=COL["panel"], fg=COL["muted"], font=FONT_S,
                     anchor="w").place(x=18, y=y, width=110)
            ent = tk.Entry(win, bg=COL["panel2"], fg=COL["text"], insertbackground=COL["accent"],
                           relief="flat", font=FONT_S, width=width, show=show)
            ent.place(x=132, y=y - 2, width=400, height=26)
            ent.insert(0, value)
            return ent

        tk.Label(win, text="连接与模型", bg=COL["panel"], fg=COL["text"],
                 font=("Microsoft YaHei UI", 11, "bold")).place(x=18, y=14)
        e_key = row(52, "API Key", self.key, show="•")
        e_base = row(90, "Base URL", self.cfg["base"])
        e_model = row(128, "模型", self.cfg["model"])
        e_tok = row(166, "max_tokens", str(self.cfg["max_tokens"]))
        e_to = row(204, "超时(秒)", str(self.cfg["timeout"]))
        tk.Label(win, text="提示：key 存在本文件夹 key.txt；换个模型就改上面这一格。",
                 bg=COL["panel"], fg=COL["muted"], font=FONT_S).place(x=18, y=242)

        def ok():
            k = e_key.get().strip()
            if k:
                save_key(k)
            self.key = load_key()
            self.cfg["base"] = e_base.get().strip() or DEFAULTS["base"]
            self.cfg["model"] = e_model.get().strip() or DEFAULTS["model"]
            try:
                self.cfg["max_tokens"] = int(e_tok.get().strip() or DEFAULTS["max_tokens"])
                self.cfg["timeout"] = int(e_to.get().strip() or DEFAULTS["timeout"])
            except ValueError:
                pass
            save_config(self.cfg)
            self.model_var.set(self.cfg["model"])
            self._refresh_key_state()
            win.destroy()

        for text, cmd, color in (("保存", ok, COL["accent"]), ("取消", win.destroy, COL["panel2"])):
            tk.Button(win, text=text, command=cmd, bg=color, fg="#fff", font=FONT_S,
                      relief="flat", bd=0, padx=20, pady=6,
                      activebackground=COL["accent_dim"], activeforeground="#fff").place(
                x=352 if text == "保存" else 436, y=278, width=80, height=30)
        win.grab_set()


def trace(msg: str) -> None:
    if os.environ.get("RH_TRACE") != "1":
        return
    try:
        with open(os.path.join(HERE, "trace.log"), "a", encoding="utf-8") as f:
            f.write("%.2f %s\n" % (time.time(), msg))
            f.flush()
    except Exception:
        pass


def selftest() -> int:
    trace("selftest: enter")
    root = tk.Tk()
    trace("selftest: tk created")
    root.withdraw()
    app = App(root, selftest=True)
    trace("selftest: app built")
    sample = apply_duration("测试", 12)
    out = {
        "ok": True,
        "version": VERSION,
        "core_loaded": core is not None,
        "h3_prompt_chars": len(core.H3_SYSTEM) if core else 0,
        "key_present": bool(app.key),
        "key_len": len(app.key),
        "model": app.cfg["model"],
        "fmt": app.cfg["format"],
        "base": app.cfg["base"],
        "seconds": app._read_seconds(),
        "duration_note_ok": ("00:12.000" in sample and "12 秒" in sample),
        "run_button": str(app.btn_run.cget("text")),
        "run_button_mapped": bool(app.btn_run.winfo_ismapped()),
        "pillow": PIL_OK,
        "max_images": IMAGE_MAX_COUNT,
        "widgets": str(len(root.winfo_children())) + " top-level frames",
    }
    trace("selftest: dict ok")
    try:
        print("SELFTEST " + json.dumps(out, ensure_ascii=False))
    except Exception:
        pass
    try:
        with open(os.path.join(HERE, "selftest.json"), "w", encoding="utf-8") as f:
            json.dump(out, f, ensure_ascii=False, indent=2)
        trace("selftest: json written")
    except Exception as exc:
        trace("selftest: json failed %s" % exc)
    root.destroy()
    trace("selftest: done")
    return 0


def main() -> int:
    trace("main: start argv=%s" % (sys.argv,))
    if "--selftest" in sys.argv:
        rc = selftest()
        trace("main: selftest rc=%s" % rc)
        return rc
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        pass
    try:
        root = tk.Tk()
        app = App(root)
        # 调试/截图用：--images a.jpg;b.jpg 预加载参考图
        for tok in sys.argv:
            if tok.startswith("--images="):
                for one in tok.split("=", 1)[1].split(";"):
                    if one.strip():
                        app._ingest_image(one.strip())
        app._render_images()
        if app.images and app.model_var.get().strip() not in VISION_MODELS:
            app.model_var.set(VISION_FALLBACK)
            app.cfg["model"] = VISION_FALLBACK
            save_config(app.cfg)
        root.mainloop()
    except Exception:
        import traceback
        tb = traceback.format_exc()
        try:
            with open(os.path.join(HERE, "error.log"), "w", encoding="utf-8") as f:
                f.write(tb)
        except Exception:
            pass
        try:
            messagebox.showerror(APP_NAME, "程序出错，详情见 error.log：\n\n" + tb[-800:])
        except Exception:
            pass
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
