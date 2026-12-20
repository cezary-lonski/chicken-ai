# Chicken AI - (c) 2026 Cezary Lonski - github.com/cezary-lonski/chicken-ai
# Wszelkie prawa zastrzezone (patrz LICENSE). Zakaz kopiowania/rebrandingu bez zgody autora.
"""Chicken AI - Studio: filmy i obrazki klatka po klatce (oś klatek, mazak, gumka, przeróbka AI zamalowanego miejsca)."""
import glob
import os
import random
import shutil
import threading
import time
import tkinter as tk
import winsound
from tkinter import colorchooser, filedialog, messagebox

import customtkinter as ctk
from PIL import Image, ImageDraw, ImageFilter, ImageTk

import local_ai
import media_edit
import audio_ai
import busy_fx

C_BG = "#191619"
C_PANEL = "#2a282b"
C_ACCENT = "#ecc469"
C_ACCENT_HOVER = "#f5d58a"
C_TEXT = "#f1ebe4"
C_MUTED = "#9a9298"
C_SEL = "#403529"
THUMB = 84
MAX_FRAMES = 720
UNDO = 25
FILM_LENGTHS = {"10 s": 10, "20 s": 20, "30 s": 30, "50 s": 50, "1 min": 60, "2 min": 120, "5 min": 300,
                "10 min (max)": 600}


def wf_inpaint(frame_name, mask_name, prompt, seed, steps=25):
    """SD 1.5: przerabia tylko zamalowane miejsce (VAEEncodeForInpaint)."""
    return local_ai.add_hen_ref({
        "1": {"class_type": "CheckpointLoaderSimple", "inputs": {"ckpt_name": local_ai.CHECKPOINT}},
        "2": {"class_type": "CLIPTextEncode", "inputs": {"text": prompt, "clip": ["1", 1]}},
        "3": {"class_type": "CLIPTextEncode", "inputs": {"text": local_ai.NEGATIVE, "clip": ["1", 1]}},
        "4": {"class_type": "LoadImage", "inputs": {"image": frame_name}},
        "5": {"class_type": "LoadImageMask", "inputs": {"image": mask_name, "channel": "red"}},
        "6": {"class_type": "VAEEncodeForInpaint", "inputs": {"pixels": ["4", 0], "vae": ["1", 2], "mask": ["5", 0],
                                                              "grow_mask_by": 8}},
        "7": {"class_type": "KSampler", "inputs": {
            "model": ["1", 0], "positive": ["2", 0], "negative": ["3", 0], "latent_image": ["6", 0],
            "seed": seed, "steps": steps, "cfg": 7.0, "sampler_name": "dpmpp_2m", "scheduler": "karras",
            "denoise": 1.0}},
        "8": {"class_type": "VAEDecode", "inputs": {"samples": ["7", 0], "vae": ["1", 2]}},
        "9": {"class_type": "SaveImage", "inputs": {"images": ["8", 0], "filename_prefix": "chicken_studio_inpaint"}},
    }, prompt)


def sd_size(w, h, longest=768):
    k = min(1.0, longest / max(w, h))
    return max(64, int(w * k) // 8 * 8), max(64, int(h * k) // 8 * 8)


def wf_live(prompt, seed, tag, stages=5, steps=25):
    """Obraz liczony etapami: po każdym etapie zapis podglądu - widać, jak z szumu wyłania się obrazek."""
    wf = local_ai.wf_image(prompt, seed, steps=steps, prefix="chicken_live")
    model = wf["5"]["inputs"]["model"]  # ["1",0] albo ["ipa",0], gdy kurczak dostaje zdjęcie wzorcowe
    for k in ("5", "6", "7"):
        del wf[k]
    per = steps // stages
    for k in range(stages):
        wf[f"5{k}"] = {"class_type": "KSamplerAdvanced", "inputs": {
            "model": model, "positive": ["2", 0], "negative": ["3", 0],
            "latent_image": ["4", 0] if k == 0 else [f"5{k - 1}", 0],
            "add_noise": "enable" if k == 0 else "disable", "noise_seed": seed, "steps": steps, "cfg": 7.0,
            "sampler_name": "dpmpp_2m", "scheduler": "karras", "start_at_step": k * per,
            "end_at_step": steps if k == stages - 1 else (k + 1) * per,
            "return_with_leftover_noise": "disable" if k == stages - 1 else "enable"}}
        wf[f"6{k}"] = {"class_type": "VAEDecode", "inputs": {"samples": [f"5{k}", 0], "vae": ["1", 2]}}
        wf[f"7{k}"] = {"class_type": "SaveImage", "inputs": {"images": [f"6{k}", 0],
                                                             "filename_prefix": f"chicken_live_{tag}_s{k}"}}
    return wf


class FrameEditor(ctk.CTkFrame):
    """Edytor klatka po klatce. mode='film' (oś klatek) albo 'image' (jeden obrazek)."""

    def __init__(self, master, app, mode="film"):
        super().__init__(master, fg_color="transparent")
        self.app = app
        self.mode = mode
        self.frames = []          # ścieżki klatek (kolejność = kolejność w filmie)
        self.idx = 0
        self.fps = 24
        self.work = None
        self.is_image = False
        self.src_name = "projekt"
        self.tool = "brush"       # brush | eraser | mask
        self.color = "#ff3b3b"
        self.size = 12
        self.undo = []
        self.paint = None         # warstwa mazaka (RGBA, w rozmiarze klatki)
        self.mask = None          # maska AI (L)
        self.base = None          # bieżąca klatka (RGB)
        self.thumbs = {}
        self.playing = False
        self.busy = False
        self._last = None
        self._redraw_job = None
        self.grid_columnconfigure(1, weight=1)
        self.grid_rowconfigure(2, weight=1)
        self.build()
        self.build_create()
        if mode == "film":
            self.after(500, self.live_loop)

    # ------------------------------------------------------------------ UI
    def btn(self, parent, text, cmd, accent=False, width=0, **kw):
        return ctk.CTkButton(parent, text=text, command=cmd, height=32, corner_radius=16, width=width or 28,
                             fg_color=C_ACCENT if accent else "#3a363b",
                             hover_color=C_ACCENT_HOVER if accent else "#4a4548",
                             text_color="#2a1f0c" if accent else C_TEXT, font=ctk.CTkFont("Segoe UI", 13), **kw)

    def build(self):
        top = ctk.CTkFrame(self, fg_color="transparent")
        top.grid(row=0, column=0, columnspan=2, sticky="ew", pady=(0, 8))
        film = self.mode == "film"
        self.btn(top, "✨ Nowy film" if film else "✨ Nowy obraz", self.toggle_create, accent=True
                 ).pack(side="left", padx=(0, 6))
        self.btn(top, "📂 Otwórz film" if film else "📂 Otwórz obraz", self.open_file).pack(side="left", padx=6)
        self.btn(top, "💾 Zapisz", self.export).pack(side="left", padx=6)
        self.play_b = self.btn(top, "▶ Odtwórz", self.toggle_play)
        if film:
            self.play_b.pack(side="left", padx=6)
        self.btn(top, "↶ Cofnij", self.do_undo).pack(side="left", padx=6)
        self.info = ctk.CTkLabel(top, text="Otwórz film albo obrazek, żeby zacząć.", text_color=C_MUTED,
                                 font=ctk.CTkFont("Segoe UI", 12))
        self.info.pack(side="left", padx=12)

        # ---- narzędzia (przewijane - sporo sekcji, nie mieszczą się zawsze na mniejszym oknie)
        tools = ctk.CTkScrollableFrame(self, fg_color=C_PANEL, corner_radius=14, width=210)
        tools.grid(row=2, column=0, sticky="ns", padx=(0, 10))
        ctk.CTkLabel(tools, text="Narzędzia", font=ctk.CTkFont("Segoe UI", 15, "bold"),
                     text_color=C_TEXT).pack(anchor="w", padx=14, pady=(12, 6))
        self.tool_btns = {}
        for key, label in (("brush", "🖌 Mazak"), ("eraser", "🧽 Gumka"), ("mask", "✨ Zamaluj dla AI")):
            b = self.btn(tools, label, lambda k=key: self.set_tool(k))
            b.pack(fill="x", padx=12, pady=3)
            self.tool_btns[key] = b
        row = ctk.CTkFrame(tools, fg_color="transparent")
        row.pack(fill="x", padx=12, pady=(8, 2))
        self.color_b = ctk.CTkButton(row, text="", width=32, height=32, corner_radius=16, fg_color=self.color,
                                     hover_color=self.color, command=self.pick_color)
        self.color_b.pack(side="left")
        ctk.CTkLabel(row, text=" kolor mazaka", text_color=C_MUTED, font=ctk.CTkFont("Segoe UI", 12)).pack(side="left")
        self.size_l = ctk.CTkLabel(tools, text=f"Grubość: {self.size}px", text_color=C_MUTED,
                                   font=ctk.CTkFont("Segoe UI", 12))
        self.size_l.pack(anchor="w", padx=14, pady=(8, 0))
        sl = ctk.CTkSlider(tools, from_=2, to=80, number_of_steps=78, command=self.set_size,
                           progress_color=C_ACCENT, button_color=C_TEXT)
        sl.set(self.size)
        sl.pack(fill="x", padx=12, pady=(0, 8))
        self.btn(tools, "🧹 Wyczyść rysunek", self.clear_layers).pack(fill="x", padx=12, pady=3)

        ctk.CTkLabel(tools, text="AI na zamalowanym", font=ctk.CTkFont("Segoe UI", 15, "bold"),
                     text_color=C_TEXT).pack(anchor="w", padx=14, pady=(14, 4))
        self.ai_prompt = ctk.CTkTextbox(tools, height=70, fg_color="#211e21", text_color=C_TEXT, wrap="word",
                                        font=ctk.CTkFont("Segoe UI", 12))
        self.ai_prompt.pack(fill="x", padx=12)
        self.ai_prompt.insert("1.0", "np. złota korona na głowie")
        self.ai_all = ctk.CTkCheckBox(tools, text="na wszystkich klatkach", font=ctk.CTkFont("Segoe UI", 12),
                                      text_color=C_MUTED, fg_color=C_ACCENT, hover_color=C_ACCENT_HOVER)
        if film:
            self.ai_all.pack(anchor="w", padx=12, pady=6)
        self.ai_b = self.btn(tools, "✨ Przerób zamalowane", self.run_ai, accent=True)
        self.ai_b.pack(fill="x", padx=12, pady=3)
        ctk.CTkLabel(tools, text="Zamaluj miejsce narzędziem ✨, opisz po polsku, co ma tam być. "
                     "AI zmieni tylko zamalowany fragment.", text_color=C_MUTED, wraplength=180, justify="left",
                     font=ctk.CTkFont("Segoe UI", 11)).pack(anchor="w", padx=12, pady=(6, 6))
        if not film:
            ctk.CTkLabel(tools, text="Edytuj cały obraz", font=ctk.CTkFont("Segoe UI", 15, "bold"),
                        text_color=C_TEXT).pack(anchor="w", padx=14, pady=(14, 4))
            self.edit_prompt = ctk.CTkTextbox(tools, height=60, fg_color="#211e21", text_color=C_TEXT, wrap="word",
                                              font=ctk.CTkFont("Segoe UI", 12))
            self.edit_prompt.pack(fill="x", padx=12)
            self.edit_prompt.insert("1.0", "np. zmień zbroję na złotą")
            self.edit_b = self.btn(tools, "✨ Edytuj obraz", self.edit_whole, accent=True)
            self.edit_b.pack(fill="x", padx=12, pady=(4, 3))
            ctk.CTkLabel(tools, text="Zmienia cały obrazek wg opisu, bez malowania - np. inny strój, inne tło.",
                        text_color=C_MUTED, wraplength=180, justify="left",
                        font=ctk.CTkFont("Segoe UI", 11)).pack(anchor="w", padx=12, pady=(2, 6))
        if film:
            ctk.CTkLabel(tools, text="Ożyw zdjęcie", font=ctk.CTkFont("Segoe UI", 15, "bold"),
                        text_color=C_TEXT).pack(anchor="w", padx=14, pady=(14, 4))
            self.i2v_src = None
            self.i2v_photo = PhotoAttach(tools, on_change=self.on_i2v_photo, size=64)
            self.i2v_photo.pack(anchor="w", padx=12, pady=(0, 4))
            self.i2v_prompt = ctk.CTkEntry(tools, placeholder_text="ruch, np. powoli faluje na wietrze",
                                          fg_color="#211e21", text_color=C_TEXT, font=ctk.CTkFont("Segoe UI", 12))
            self.i2v_prompt.pack(fill="x", padx=12, pady=(0, 4))
            self.i2v_b = self.btn(tools, "🎬 Ożyw zdjęcie", self.animate_photo, accent=True)
            self.i2v_b.pack(fill="x", padx=12, pady=(0, 3))
            ctk.CTkLabel(tools, text="Dołącz zdjęcie i opisz ruch - AI zrobi z niego krótki film (ok. 2 s), "
                        "od razu otwarty tutaj do dalszej edycji.", text_color=C_MUTED, wraplength=180,
                        justify="left", font=ctk.CTkFont("Segoe UI", 11)).pack(anchor="w", padx=12, pady=(2, 6))
        self.music_e = ctk.CTkEntry(tools, placeholder_text="🎵 muzyka, np. wesoła przygoda", fg_color="#211e21",
                                    text_color=C_TEXT, font=ctk.CTkFont("Segoe UI", 12))
        self.voice_e = ctk.CTkEntry(tools, placeholder_text="🗣 tekst lektora", fg_color="#211e21",
                                    text_color=C_TEXT, font=ctk.CTkFont("Segoe UI", 12))
        if film:
            ctk.CTkLabel(tools, text="Dźwięk przy zapisie", font=ctk.CTkFont("Segoe UI", 15, "bold"),
                         text_color=C_TEXT).pack(anchor="w", padx=14, pady=(8, 4))
            self.music_e.pack(fill="x", padx=12, pady=2)
            self.voice_e.pack(fill="x", padx=12, pady=(2, 10))

        # ---- płótno
        self.canvas = tk.Canvas(self, bg="#110f11", highlightthickness=0, cursor="crosshair")
        self.canvas.grid(row=2, column=1, sticky="nsew")
        self.canvas.bind("<Configure>", lambda e: self.redraw())
        self.canvas.bind("<ButtonPress-1>", self.on_down)
        self.canvas.bind("<B1-Motion>", self.on_drag)
        self.canvas.bind("<ButtonRelease-1>", self.on_up)

        # ---- oś klatek
        bottom = ctk.CTkFrame(self, fg_color=C_PANEL, corner_radius=14)
        bottom.grid(row=3, column=0, columnspan=2, sticky="ew", pady=(10, 0))
        if not film:
            bottom.grid_remove()
        bottom.grid_columnconfigure(0, weight=1)
        bar = ctk.CTkFrame(bottom, fg_color="transparent")
        bar.grid(row=0, column=0, sticky="ew", padx=10, pady=(8, 4))
        for text, cmd in (("⏮", lambda: self.go(0)), ("◀", lambda: self.go(self.idx - 1)),
                          ("▶", lambda: self.go(self.idx + 1)), ("⏭", lambda: self.go(len(self.frames) - 1)),
                          ("⧉ Powiel", self.dup_frame), ("🗑 Usuń", self.del_frame),
                          ("⇦ Przesuń", lambda: self.move_frame(-1)), ("Przesuń ⇨", lambda: self.move_frame(1))):
            self.btn(bar, text, cmd).pack(side="left", padx=3)
        self.pos = ctk.CTkLabel(bar, text="", text_color=C_MUTED, font=ctk.CTkFont("Segoe UI", 12))
        self.pos.pack(side="left", padx=12)
        self.fps_menu = ctk.CTkOptionMenu(bar, values=["8 kl./s", "12 kl./s", "24 kl./s", "30 kl./s"], width=100,
                                          fg_color="#3a363b", button_color="#4a4548", command=self.set_fps)
        self.fps_menu.set("24 kl./s")
        self.fps_menu.pack(side="right", padx=4)
        self.strip = tk.Canvas(bottom, height=THUMB + 16, bg=C_PANEL, highlightthickness=0)
        self.strip.grid(row=1, column=0, sticky="ew", padx=10)
        sb = ctk.CTkScrollbar(bottom, orientation="horizontal", command=self.strip.xview, height=12)
        sb.grid(row=2, column=0, sticky="ew", padx=10, pady=(0, 8))
        self.strip.configure(xscrollcommand=sb.set)
        self.strip.bind("<Button-1>", self.on_strip)
        self.strip.bind("<MouseWheel>", lambda e: self.strip.xview_scroll(-1 if e.delta > 0 else 1, "units"))
        self.set_tool("brush")

    # ------------------------------------------------------------------ narzędzia
    def set_tool(self, key):
        self.tool = key
        for k, b in self.tool_btns.items():
            b.configure(fg_color=C_SEL if k == key else "#3a363b")

    def pick_color(self):
        c = colorchooser.askcolor(self.color, title="Kolor mazaka")[1]
        if c:
            self.color = c
            self.color_b.configure(fg_color=c, hover_color=c)
            self.set_tool("brush")

    def set_size(self, v):
        self.size = int(v)
        self.size_l.configure(text=f"Grubość: {self.size}px")

    def set_fps(self, v):
        self.fps = int(v.split()[0])

    def status(self, text):
        self.info.configure(text=text)

    # ------------------------------------------------------------------ projekt
    def new_work(self):
        root = os.path.join(local_ai.media_dir("studio"), time.strftime("%Y%m%d_%H%M%S"))
        os.makedirs(root, exist_ok=True)
        return root

    def open_file(self, path=None):
        if self.busy:
            return
        path = path or filedialog.askopenfilename(
            title="Otwórz film" if self.mode == "film" else "Otwórz obraz",
            initialdir=local_ai.media_dir("filmy" if self.mode == "film" else "obrazki"),
            filetypes=[("Filmy", "*.mp4 *.webm *.mov *.avi *.mkv *.gif") if self.mode == "film" else
                       ("Obrazki", "*.png *.jpg *.jpeg *.webp *.bmp"), ("Wszystkie pliki", "*.*")])
        if not path:
            return
        self.stop_play()
        self.work = self.new_work()
        self.src_name = os.path.splitext(os.path.basename(path))[0]
        self.is_image = media_edit.kind_of(path) == "image"
        if self.is_image:
            dst = os.path.join(self.work, "f00001.png")
            Image.open(path).convert("RGB").save(dst)
            self.load_frames([dst])
            return
        self.busy = True
        self.status("Rozkładam film na klatki...")
        box = {}

        def work():
            try:
                media_edit.run_ff(self.app.studio, ["-i", path, "-vf", f"fps={self.fps}",
                                                    "-frames:v", str(MAX_FRAMES),
                                                    os.path.join(self.work, "f%05d.png")], "Rozkładanie filmu")
                box["files"] = sorted(glob.glob(os.path.join(self.work, "f*.png")))
            except Exception as e:
                box["err"] = str(e)

        def done():
            if not box:
                return self.after(150, done)
            self.busy = False
            if box.get("err"):
                return self.status("Nie udało się otworzyć filmu: " + box["err"][:200])
            self.load_frames(box["files"])
            if len(box["files"]) >= MAX_FRAMES:
                self.status(self.info.cget("text") + f" (pierwsze {MAX_FRAMES} klatek)")
        threading.Thread(target=work, daemon=True).start()
        done()

    def load_frames(self, files):
        self.frames = list(files)
        self.thumbs = {}
        self.undo = []
        self.idx = 0
        self.load_current()
        self.draw_strip()
        kind = "obrazek" if self.is_image else f"{len(self.frames)} klatek · {len(self.frames) / self.fps:.1f} s"
        self.status(f"{self.src_name}: {kind}")

    # ------------------------------------------------------------------ klatka i rysowanie
    def load_current(self):
        if not self.frames:
            return
        self.base = Image.open(self.frames[self.idx]).convert("RGB")
        self.paint = Image.new("RGBA", self.base.size, (0, 0, 0, 0))
        self.mask = Image.new("L", self.base.size, 0)
        self.redraw()
        self.pos.configure(text=f"klatka {self.idx + 1} / {len(self.frames)}")

    def commit_paint(self):
        """Wtapia mazak w klatkę (przy zmianie klatki, zapisie albo przed AI)."""
        if self.paint is None or not self.paint.getbbox():
            return
        self.push_undo(self.idx)
        out = self.base.convert("RGBA")
        out.alpha_composite(self.paint)
        self.base = out.convert("RGB")
        self.base.save(self.frames[self.idx])
        self.paint = Image.new("RGBA", self.base.size, (0, 0, 0, 0))
        self.thumbs.pop(self.frames[self.idx], None)
        self.draw_strip()

    def push_undo(self, i):
        self.undo.append(("frame", i, self.frames[i], Image.open(self.frames[i]).copy()))
        self.undo = self.undo[-UNDO:]

    def do_undo(self):
        if self.paint is not None and self.paint.getbbox():
            self.paint = Image.new("RGBA", self.base.size, (0, 0, 0, 0))
            return self.redraw()
        if not self.undo:
            return self.status("Nie ma czego cofnąć.")
        kind, *data = self.undo.pop()
        if kind == "frame":
            i, path, img = data
            img.save(path)
            self.thumbs.pop(path, None)
        elif kind == "list":
            self.frames, self.idx = data
        self.load_current()
        self.draw_strip()

    def view_box(self):
        cw, ch = max(1, self.canvas.winfo_width()), max(1, self.canvas.winfo_height())
        w, h = self.base.size
        k = min(cw / w, ch / h)
        vw, vh = max(1, int(w * k)), max(1, int(h * k))
        return (cw - vw) // 2, (ch - vh) // 2, k, vw, vh

    def redraw(self):
        self._redraw_job = None
        self.canvas.delete("all")
        if self.base is None:
            if self.draw_film_live():
                return
            self.canvas.create_text(self.canvas.winfo_width() // 2, self.canvas.winfo_height() // 2,
                                    text="🎬 Studio kurczaka\nOtwórz film albo obrazek", fill=C_MUTED,
                                    font=("Segoe UI", 16), justify="center")
            return
        x0, y0, k, vw, vh = self.view_box()
        img = self.base.convert("RGBA")
        if self.paint is not None:
            img.alpha_composite(self.paint)
        if self.mask is not None and self.mask.getbbox():
            red = Image.new("RGBA", img.size, (255, 60, 60, 0))
            red.putalpha(self.mask.point(lambda v: v * 110 // 255))
            img.alpha_composite(red)
        self._photo = ImageTk.PhotoImage(img.resize((vw, vh), Image.BILINEAR))
        self.canvas.create_image(x0, y0, image=self._photo, anchor="nw")

    def draw_film_live(self):
        """Kręci się film, a w edytorze nic nie ma: pokaż, jak AI tworzy bieżącą scenę (podgląd każdego kroku)."""
        live = local_ai.FILM_LIVE
        if self.mode != "film" or not self.app.film or not live.get("img"):
            return False
        try:
            import io
            im = Image.open(io.BytesIO(live["img"])).convert("RGB")
        except Exception:
            return False
        cw, ch = max(1, self.canvas.winfo_width()), max(1, self.canvas.winfo_height() - 40)
        k = min(cw / im.width, ch / im.height)
        im = im.resize((max(1, int(im.width * k)), max(1, int(im.height * k))), Image.BICUBIC)
        self._live_photo = ImageTk.PhotoImage(im)
        self.canvas.create_image(cw // 2, ch // 2, image=self._live_photo)
        self.canvas.create_text(cw // 2, ch + 20, text=live.get("text", ""), fill=C_TEXT,
                                font=("Segoe UI", 13), justify="center")
        return True

    def live_loop(self):
        """Co 120 ms: nowy krok podglądu filmu -> odśwież płótno (tylko gdy zakładka jest widoczna)."""
        try:
            live = local_ai.FILM_LIVE
            stamp = (live.get("n"), live.get("text"), bool(self.app.film))
            if self.base is None and self.winfo_ismapped() and stamp != getattr(self, "_live_seen", None):
                self._live_seen = stamp
                self.redraw()
        finally:
            self.after(120, self.live_loop)

    def queue_redraw(self):
        if self._redraw_job is None:
            self._redraw_job = self.after(16, self.redraw)

    def to_img(self, e):
        x0, y0, k, _, _ = self.view_box()
        return (e.x - x0) / k, (e.y - y0) / k, k

    def stroke(self, a, b):
        r = max(1, self.size)
        if self.tool == "mask":
            d = ImageDraw.Draw(self.mask)
            d.line([a, b], fill=255, width=r * 2)
            d.ellipse([b[0] - r, b[1] - r, b[0] + r, b[1] + r], fill=255)
        elif self.tool == "eraser":  # gumka zmazuje mazak i maskę (nie samą klatkę - od tego jest Cofnij)
            d = ImageDraw.Draw(self.paint)
            d.line([a, b], fill=(0, 0, 0, 0), width=r * 2)
            d.ellipse([b[0] - r, b[1] - r, b[0] + r, b[1] + r], fill=(0, 0, 0, 0))
            m = ImageDraw.Draw(self.mask)
            m.line([a, b], fill=0, width=r * 2)
            m.ellipse([b[0] - r, b[1] - r, b[0] + r, b[1] + r], fill=0)
        else:
            c = self.color.lstrip("#")
            rgba = tuple(int(c[i:i + 2], 16) for i in (0, 2, 4)) + (255,)
            d = ImageDraw.Draw(self.paint)
            d.line([a, b], fill=rgba, width=r * 2)
            d.ellipse([b[0] - r, b[1] - r, b[0] + r, b[1] + r], fill=rgba)
        self.queue_redraw()

    def on_down(self, e):
        if self.base is None or self.busy:
            return
        self.stop_play()
        x, y, _ = self.to_img(e)
        self._last = (x, y)
        self.stroke(self._last, self._last)

    def on_drag(self, e):
        if self._last is None:
            return
        x, y, _ = self.to_img(e)
        self.stroke(self._last, (x, y))
        self._last = (x, y)

    def on_up(self, e):
        self._last = None

    def clear_layers(self):
        if self.base is not None:
            self.paint = Image.new("RGBA", self.base.size, (0, 0, 0, 0))
            self.mask = Image.new("L", self.base.size, 0)
            self.redraw()

    # ------------------------------------------------------------------ oś klatek
    def thumb(self, path):
        t = self.thumbs.get(path)
        if t is None:
            im = Image.open(path).convert("RGB")
            im.thumbnail((THUMB, THUMB))
            t = self.thumbs[path] = ImageTk.PhotoImage(im)
        return t

    def draw_strip(self):
        s = self.strip
        s.delete("all")
        step = THUMB + 8
        for i, p in enumerate(self.frames):
            x = 4 + i * step
            if i == self.idx:
                s.create_rectangle(x - 3, 3, x + THUMB + 3, THUMB + 13, outline=C_ACCENT, width=3)
            s.create_image(x + THUMB // 2, 8 + THUMB // 2, image=self.thumb(p))
        s.configure(scrollregion=(0, 0, max(1, len(self.frames) * step + 8), THUMB + 16))
        if self.frames:  # bieżąca klatka zawsze widoczna
            total = len(self.frames) * step + 8
            vis = s.winfo_width() or 1
            left = s.canvasx(0)
            x = self.idx * step
            if x < left or x + step > left + vis:
                s.xview_moveto(max(0, (x - vis / 2) / total))

    def on_strip(self, e):
        i = int(self.strip.canvasx(e.x) // (THUMB + 8))
        if 0 <= i < len(self.frames):
            self.go(i)

    def go(self, i):
        if not self.frames or self.busy:
            return
        i = max(0, min(len(self.frames) - 1, i))
        if i == self.idx:
            return
        self.commit_paint()
        self.idx = i
        self.load_current()
        self.draw_strip()

    def list_undo(self):
        self.undo.append(("list", list(self.frames), self.idx))
        self.undo = self.undo[-UNDO:]

    def dup_frame(self):
        if not self.frames or self.busy:
            return
        self.commit_paint()
        self.list_undo()
        src = self.frames[self.idx]
        dst = os.path.join(self.work, f"d{int(time.time() * 1000)}.png")
        shutil.copy(src, dst)
        self.frames.insert(self.idx + 1, dst)
        self.idx += 1
        self.load_current()
        self.draw_strip()

    def del_frame(self):
        if len(self.frames) <= 1 or self.busy:
            return self.status("Film musi mieć przynajmniej jedną klatkę.")
        self.paint = None
        self.list_undo()
        self.frames.pop(self.idx)
        self.idx = min(self.idx, len(self.frames) - 1)
        self.load_current()
        self.draw_strip()

    def move_frame(self, d):
        j = self.idx + d
        if not self.frames or self.busy or not 0 <= j < len(self.frames):
            return
        self.commit_paint()
        self.list_undo()
        self.frames[self.idx], self.frames[j] = self.frames[j], self.frames[self.idx]
        self.idx = j
        self.load_current()
        self.draw_strip()

    # ------------------------------------------------------------------ odtwarzanie
    def toggle_play(self):
        if self.playing:
            return self.stop_play()
        if len(self.frames) < 2 or self.busy:
            return
        self.commit_paint()
        self.playing = True
        self.play_b.configure(text="⏸ Pauza")
        self.t0, self.i0 = time.perf_counter(), self.idx
        self.play_tick()

    def play_tick(self):
        if not self.playing:
            return
        i = (self.i0 + int((time.perf_counter() - self.t0) * self.fps)) % len(self.frames)
        if i != self.idx:
            self.idx = i
            self.base = Image.open(self.frames[i]).convert("RGB")
            self.paint = Image.new("RGBA", self.base.size, (0, 0, 0, 0))
            self.redraw()
            self.pos.configure(text=f"klatka {i + 1} / {len(self.frames)}")
        self.after(max(5, int(500 / self.fps)), self.play_tick)

    def stop_play(self):
        if self.playing:
            self.playing = False
            self.play_b.configure(text="▶ Odtwórz")
            self.load_current()
            self.draw_strip()

    # ------------------------------------------------------------------ AI
    def run_ai(self):
        if self.busy or self.base is None:
            return
        if self.mask is None or not self.mask.getbbox():
            return self.status("Najpierw zamaluj miejsce narzędziem ✨ Zamaluj dla AI.")
        text = self.ai_prompt.get("1.0", "end").strip()
        if not text or text.startswith("np. "):
            return self.status("Napisz, co AI ma namalować w zamalowanym miejscu.")
        if self.app.film:
            return self.status("Studio liczy teraz film w tle - poczekaj, aż skończy.")
        self.stop_play()
        self.commit_paint()
        targets = list(range(len(self.frames))) if self.ai_all.get() else [self.idx]
        mask = self.mask.copy()
        self.busy = True
        self.ai_b.configure(state="disabled", text="AI pracuje...")
        prog = {"t": "Uruchamiam studio...", "done": None}
        studio = self.app.studio

        def work():
            try:
                studio.ensure_running(status=lambda *a: prog.__setitem__("t", "Uruchamiam studio..."))
                prog["t"] = "Tłumaczę opis na prompt..."
                try:
                    prompt = self.app.sd_style(dict(self.app.settings), text, None)
                except Exception:
                    prompt = text
                prompt = f"{prompt}, {local_ai.STYLE}"
                inp = os.path.join(studio.comfy, "input")
                os.makedirs(inp, exist_ok=True)
                seed = random.randint(1, 2 ** 31)
                for n, i in enumerate(targets, 1):
                    prog["t"] = f"AI maluje klatkę {i + 1} ({n} z {len(targets)})..."
                    prog["frac"] = (n - 1) / len(targets)
                    frame = Image.open(self.frames[i]).convert("RGB")
                    w, h = sd_size(*frame.size)
                    frame.resize((w, h), Image.LANCZOS).save(os.path.join(inp, "chicken_studio_frame.png"))
                    m = mask.resize((w, h), Image.NEAREST)
                    Image.merge("RGB", (m, m, m)).save(os.path.join(inp, "chicken_studio_mask.png"))
                    files = studio.run(wf_inpaint("chicken_studio_frame.png", "chicken_studio_mask.png", prompt, seed),
                                       lambda: False, None)
                    if not files:
                        raise local_ai.LocalError("ComfyUI nie zwróciło obrazka.")
                    res = Image.open(files[0]).convert("RGB").resize(frame.size, Image.LANCZOS)
                    soft = mask.resize(frame.size, Image.BILINEAR).filter(ImageFilter.GaussianBlur(4))
                    prog.setdefault("undo", []).append((i, self.frames[i], frame.copy()))
                    Image.composite(res, frame, soft).save(self.frames[i])
                prog["done"] = "ok"
            except Exception as e:
                prog["done"] = str(e)

        def tick():
            self.status(prog["t"])
            if prog["done"] is None:
                return self.after(300, tick)
            self.busy = False
            self.ai_b.configure(state="normal", text="✨ Przerób zamalowane")
            for i, path, img in prog.get("undo", []):
                self.undo.append(("frame", i, path, img))
                self.thumbs.pop(path, None)
            self.undo = self.undo[-UNDO:]
            if prog["done"] == "ok":
                self.mask = Image.new("L", self.base.size, 0)
                self.status(f"Gotowe: AI przerobiło {len(targets)} klatk{'ę' if len(targets) == 1 else 'i'}. "
                            "Nie pasuje? ↶ Cofnij.")
            else:
                self.status("AI nie dało rady: " + prog["done"][:200])
            self.load_current()
            self.draw_strip()
        threading.Thread(target=work, daemon=True).start()
        tick()
        self.busy_anim(prog)

    # ------------------------------------------------------------------ zapis
    def export(self):
        if not self.frames or self.busy:
            return
        self.stop_play()
        self.commit_paint()
        if self.is_image or len(self.frames) == 1:
            dst = filedialog.asksaveasfilename(title="Zapisz obrazek", defaultextension=".png",
                                               initialfile=f"{self.src_name}_studio.png",
                                               filetypes=[("PNG", "*.png"), ("JPG", "*.jpg")])
            if dst:
                Image.open(self.frames[self.idx]).convert("RGB").save(dst)
                self.status("Zapisano: " + dst)
            return
        music_txt, voice_txt = self.music_e.get().strip(), self.voice_e.get().strip()
        dst = filedialog.asksaveasfilename(title="Zapisz film", defaultextension=".mp4",
                                           initialfile=f"{self.src_name}_studio.mp4", filetypes=[("MP4", "*.mp4")])
        if not dst:
            return
        self.busy = True
        self.status("Składam film...")
        box = {}

        def work():
            seq = os.path.join(self.work, "export")
            shutil.rmtree(seq, ignore_errors=True)
            os.makedirs(seq)
            try:
                for n, p in enumerate(self.frames, 1):
                    shutil.copy(p, os.path.join(seq, f"e{n:05d}.png"))
                media_edit.run_ff(self.app.studio, ["-framerate", str(self.fps), "-i", os.path.join(seq, "e%05d.png"),
                                                    "-vf", "pad=ceil(iw/2)*2:ceil(ih/2)*2", "-c:v", "libx264",
                                                    "-pix_fmt", "yuv420p", "-crf", "18", dst], "Składanie filmu")
                if music_txt or voice_txt:  # muzyka i lektor po kolei, potem miks z obrazem
                    studio, secs = self.app.studio, len(self.frames) / self.fps
                    tag = time.strftime("%H%M%S")
                    m = v = None
                    if voice_txt:
                        box["t"] = "🗣 Nagrywam lektora..."
                        v = audio_ai.tts(studio, voice_txt, os.path.join(self.work, f"v{tag}.wav"))
                    if music_txt:
                        box["t"] = "🎵 Wymyślam muzykę..."
                        desc = self.app.llm_text(dict(self.app.settings), (
                            f"Describe in ONE English line background music: {music_txt}. Include genre, mood, "
                            f"instruments and tempo. Reply with the description only.")) or music_txt
                        m = audio_ai.music(studio, desc.splitlines()[0], secs, os.path.join(self.work, f"m{tag}.wav"),
                                           status=lambda t: box.__setitem__("t", "🎵 " + t))
                    box["t"] = "🎚 Miksuję dźwięk..."
                    tmp = dst[:-4] + "_tmp.mp4"
                    os.replace(dst, tmp)
                    audio_ai.mix(studio, tmp, dst, m, v)
                    os.remove(tmp)
                box["ok"] = True
            except Exception as e:
                box["err"] = str(e)
            shutil.rmtree(seq, ignore_errors=True)

        def done():
            if "ok" not in box and "err" not in box:
                if box.get("t"):
                    self.status(box["t"])
                return self.after(200, done)
            self.busy = False
            self.status(("Zapisano film: " + dst) if box.get("ok") else ("Nie udało się: " + box["err"][:200]))
        threading.Thread(target=work, daemon=True).start()
        done()


    # ------------------------------------------------------------------ tworzenie nowego
    def build_create(self):
        box = self.create_box = ctk.CTkFrame(self, fg_color=C_PANEL, corner_radius=14)
        box.grid_columnconfigure(0, weight=1)
        film = self.mode == "film"
        self.new_e = ctk.CTkEntry(box, height=36, fg_color="#211e21", text_color=C_TEXT,
                                  font=ctk.CTkFont("Segoe UI", 13),
                                  placeholder_text=("Opisz film po polsku, np. kurczak leci rakietą nad miastem" if film
                                                    else "Opisz obrazek po polsku, np. zamek z cukierków o zachodzie słońca"))
        self.new_e.grid(row=0, column=0, sticky="ew", padx=12, pady=10)
        self.new_e.bind("<Return>", lambda e: self.create())
        col = 1
        if film:
            self.len_menu = ctk.CTkOptionMenu(box, values=list(FILM_LENGTHS), width=120, fg_color="#3a363b",
                                              button_color="#4a4548", command=self.show_estimate)
            self.len_menu.set("10 s")
            self.len_menu.grid(row=0, column=col, padx=4)
            col += 1
            self.new_music = ctk.CTkCheckBox(box, text="🎵 muzyka", fg_color=C_ACCENT, hover_color=C_ACCENT_HOVER,
                                             text_color=C_TEXT, font=ctk.CTkFont("Segoe UI", 12))
            self.new_music.grid(row=0, column=col, padx=4)
            col += 1
            self.new_voice = ctk.CTkCheckBox(box, text="🗣 lektor", fg_color=C_ACCENT, hover_color=C_ACCENT_HOVER,
                                             text_color=C_TEXT, font=ctk.CTkFont("Segoe UI", 12))
            self.new_voice.grid(row=0, column=col, padx=4)
            col += 1
        self.new_b = self.btn(box, "🎬 Nakręć" if film else "🎨 Narysuj", self.create, accent=True)
        self.new_b.grid(row=0, column=col, padx=(4, 12))
        if film:
            self.est_l = ctk.CTkLabel(box, text="", text_color=C_MUTED, font=ctk.CTkFont("Segoe UI", 12), anchor="w")
            self.est_l.grid(row=1, column=0, columnspan=col + 1, sticky="w", padx=14, pady=(0, 8))
            self.show_estimate()

    def film_scenes(self):
        return max(1, round(FILM_LENGTHS[self.len_menu.get()] / local_ai.SCENE_SECONDS))

    def show_estimate(self, *_):
        n = self.film_scenes()
        est = local_ai.Job(self.app.studio, "film", parts=n).left()
        warn = ""
        if est > 8 * 3600:
            warn = "  ·  ⚠ to liczy się bardzo długo - zostaw komputer włączony (nie zaśnie sam), przerwany film da się dokończyć"
        elif est > 3600:
            warn = "  ·  najlepiej na noc"
        self.est_l.configure(text=f"{n} scen po {local_ai.SCENE_SECONDS:.0f} s  ·  {local_ai.fmt_left(est)} liczenia{warn}")

    def toggle_create(self):
        if self.create_box.winfo_ismapped():
            self.create_box.grid_remove()
        else:
            self.create_box.grid(row=1, column=0, columnspan=2, sticky="ew", pady=(0, 8))
            self.new_e.focus()

    def create(self):
        text = self.new_e.get().strip()
        if not text or self.busy:
            return
        if self.mode == "film":
            n = self.film_scenes()
            audio = {"music": bool(self.new_music.get()), "voice": bool(self.new_voice.get())}
            msg = self.app.studio_new_film(text, n, audio)
            self.status(msg)
            return
        self.draw_live(text)

    BUSY_PHASES = (("Uruchamiam", "Kurczak rozgrzewa studio", "silnik graficzny się budzi"),
                   ("Tłumaczę", "Gemini pisze prompt", "zamieniam Twój opis na język obrazów"),
                   ("✍", "Gemini pisze prompt", "zamieniam Twój opis na język obrazów"))

    def busy_anim(self, prog):
        """Animacja na płótnie podczas uruchamiania studia i pisania promptu: skaczący kurczak, iskry, pasek."""
        import math
        t0 = time.time()
        funs = {}

        def frame():
            self.canvas.delete("busy")
            if prog.get("done") is not None:
                return
            fr = prog.get("frac")
            if fr is not None:  # prawdziwy pasek postępu u dołu płótna
                w, h = max(1, self.canvas.winfo_width()), max(1, self.canvas.winfo_height())
                self.canvas.create_rectangle(0, h - 26, w, h, fill="#141214", outline="", tags="busy")
                self.canvas.create_rectangle(0, h - 26, int(w * min(1.0, fr)), h, fill=C_ACCENT, outline="", tags="busy")
                self.canvas.create_text(w // 2, h - 13, text=f"{int(min(1.0, fr) * 100)}%", fill="#2a1f0c" if fr > 0.5 else C_TEXT,
                                        font=("Segoe UI", 11, "bold"), tags="busy")
            kind = busy_fx.kind_for(prog.get("t", "")) or "generic"
            fun = funs.setdefault(kind, busy_fx.Fun(kind))
            phase = (None, fun.text(), prog.get("t", "")[:60])
            if not prog.get("prev"):
                t = time.time() - t0
                w, h = max(1, self.canvas.winfo_width()), max(1, self.canvas.winfo_height())
                cx, cy = w // 2, h // 2
                self.canvas.create_rectangle(cx - 190, cy - 120, cx + 190, cy + 120, fill=C_PANEL, outline=C_SEL,
                                             width=2, tags="busy")
                bounce = abs(math.sin(t * 5)) * 38
                sq = 1 - 0.12 * (1 - abs(math.sin(t * 5)))  # kurczak się "przykłada" przy lądowaniu
                self.canvas.create_oval(cx - 30 * sq, cy + 8 - 4, cx + 30 * sq, cy + 20, fill="#1b191c", outline="",
                                        tags="busy")
                self.canvas.create_text(cx, cy - 20 - bounce, text="🐔", font=("Segoe UI Emoji", 46), tags="busy")
                for i in range(6):  # iskry krążące wokół
                    a = t * 2.2 + i * math.pi / 3
                    self.canvas.create_text(cx + math.cos(a) * 95, cy - 25 + math.sin(a) * 38, text="✦" if i % 2 else "✧",
                                            fill=C_ACCENT, font=("Segoe UI", 14), tags="busy")
                self.canvas.create_text(cx, cy + 48, text=phase[1], fill=C_TEXT, font=("Segoe UI", 15, "bold"),
                                        tags="busy")
                self.canvas.create_text(cx, cy + 74, text=phase[2], fill=C_MUTED, font=("Segoe UI", 11), tags="busy")
                x0, x1 = cx - 130, cx + 130  # pasek z przesuwającym się blaskiem
                self.canvas.create_rectangle(x0, cy + 96, x1, cy + 102, fill=C_SEL, outline="", tags="busy")
                p = (t * 0.7) % 1.4 - 0.2
                self.canvas.create_rectangle(x0 + max(0, p) * 260, cy + 96, x0 + min(1, p + 0.2) * 260, cy + 102,
                                             fill=C_ACCENT, outline="", tags="busy") if p + 0.2 > 0 else None
            self.after(40, frame)
        frame()

    def draw_live(self, text):
        """Nowy obraz z podglądem na żywo: 5 etapów od szumu do gotowego obrazka."""
        if self.app.film:
            return self.status("Studio kręci teraz film w tle - poczekaj, aż skończy.")
        self.stop_play()
        self.busy = True
        self.new_b.configure(state="disabled", text="AI rysuje...")
        tag = time.strftime("%Y%m%d_%H%M%S")
        studio = self.app.studio
        prog = {"t": "Uruchamiam studio...", "done": None}

        def work():
            try:
                studio.ensure_running(status=lambda *a: prog.__setitem__("t", "Uruchamiam studio..."))
                prog["t"] = "✍ Tłumaczę opis na prompt..."
                st = dict(self.app.settings)
                sd = (self.app.to_sd_prompts(st, local_ai.IMAGE_PROMPT, text, 1) or [text])[0]
                prog["t"] = "🎨 AI zaczyna od szumu i krok po kroku wyłania z niego obrazek..."
                prog["sd"] = sd

                def on_img(b):
                    prog["prev"] = b
                    prog["pn"] = prog.get("pn", 0) + 1

                def on_step(v, mx):
                    prog["t"] = f"🎨 AI rysuje: krok {v} z {mx} - z szumu wyłania się obrazek"
                    prog["frac"] = v / max(1, mx)
                live = local_ai.LivePreview(on_img, on_step)
                live.start()
                try:
                    files = studio.run(wf_live(f"{sd}, {local_ai.STYLE}", random.randint(1, 2 ** 31), tag),
                                       lambda: False, None, preview="latent2rgb")
                finally:
                    live.close()
                if not files:
                    raise local_ai.LocalError("ComfyUI nie zwróciło obrazka.")
                final = sorted(glob.glob(os.path.join(studio.comfy, "output", f"chicken_live_{tag}_s4*.png")))
                dst = os.path.join(local_ai.images_dir(), f"chicken_img_{tag}.png")
                shutil.copy(final[-1] if final else files[-1], dst)
                prog["path"] = dst
                prog["done"] = "ok"
            except Exception as e:
                prog["done"] = str(e)

        shown = {"k": -1, "pn": 0}

        def show_img(im):
            self.base = im
            self.paint = Image.new("RGBA", im.size, (0, 0, 0, 0))
            self.mask = Image.new("L", im.size, 0)
            self.redraw()

        def tick():
            pn = prog.get("pn", 0)
            if pn != shown["pn"] and prog.get("prev"):  # podgląd każdego kroku (mały, więc powiększony)
                shown["pn"] = pn
                try:
                    import io
                    im = Image.open(io.BytesIO(prog["prev"])).convert("RGB")
                    show_img(im.resize((512, 512 * im.height // max(1, im.width)), Image.BICUBIC))
                except Exception:
                    pass
            stages = sorted(glob.glob(os.path.join(studio.comfy, "output", f"chicken_live_{tag}_s*.png")))
            if stages:
                k = int(os.path.basename(stages[-1]).split("_s")[1][0])
                if k != shown["k"]:
                    shown["k"] = k
                    try:
                        if not prog.get("prev"):  # bez podglądu kroków (stare studio) - ostre etapy pośrednie
                            show_img(Image.open(stages[-1]).convert("RGB"))
                        if k >= 4:
                            prog["t"] = "✨ Gotowe, zapisuję..."
                    except OSError:
                        shown["k"] = -1  # plik jeszcze się zapisuje
            self.status(prog["t"])
            if prog["done"] is None:
                return self.after(80, tick)
            self.busy = False
            self.new_b.configure(state="normal", text="🎨 Narysuj")
            if prog["done"] == "ok":
                self.open_file(prog["path"])
                self.status("Gotowe! Możesz go teraz edytować mazakiem albo AI. Prompt: " + prog.get("sd", "")[:120])
            else:
                self.status("Nie udało się narysować: " + prog["done"][:200])
        threading.Thread(target=work, daemon=True).start()
        tick()
        self.busy_anim(prog)

    def edit_whole(self):
        """Zmienia cały otwarty obrazek wg opisu (img2img), z podglądem na żywo jak draw_live."""
        if self.busy:
            return
        if self.base is None:
            return self.status("Najpierw otwórz albo narysuj obrazek.")
        text = self.edit_prompt.get("1.0", "end").strip()
        if not text:
            return self.status("Opisz, co ma się zmienić.")
        if self.app.film:
            return self.status("Studio kręci teraz film w tle - poczekaj, aż skończy.")
        self.commit_paint()
        self.stop_play()
        self.busy = True
        self.edit_b.configure(state="disabled", text="AI edytuje...")
        studio = self.app.studio
        src = self.frames[self.idx]
        prog = {"t": "Uruchamiam studio...", "done": None}

        def work():
            try:
                studio.ensure_running(status=lambda *a: prog.__setitem__("t", "Uruchamiam studio..."))
                prog["t"] = "✍ Tłumaczę opis na prompt..."
                st = dict(self.app.settings)
                sd = (self.app.to_sd_prompts(st, local_ai.IMAGE_PROMPT, text, 1) or [text])[0]
                prog["t"] = "🎨 AI zmienia obrazek - z Twojego zdjęcia, krok po kroku..."

                def on_img(b):
                    prog["prev"] = b
                    prog["pn"] = prog.get("pn", 0) + 1

                def on_step(v, mx):
                    prog["t"] = f"🎨 AI edytuje: krok {v} z {mx}"
                    prog["frac"] = v / max(1, mx)
                live = local_ai.LivePreview(on_img, on_step)
                live.start()
                try:
                    dst = local_ai.make_local_image_edit(studio, src, sd, preview="latent2rgb")
                finally:
                    live.close()
                prog["path"] = dst
                prog["sd"] = sd
                prog["done"] = "ok"
            except Exception as e:
                prog["done"] = str(e)

        shown = {"pn": 0}

        def show_img(im):
            self.base = im
            self.paint = Image.new("RGBA", im.size, (0, 0, 0, 0))
            self.mask = Image.new("L", im.size, 0)
            self.redraw()

        def tick():
            pn = prog.get("pn", 0)
            if pn != shown["pn"] and prog.get("prev"):
                shown["pn"] = pn
                try:
                    import io
                    im = Image.open(io.BytesIO(prog["prev"])).convert("RGB")
                    show_img(im.resize((512, 512 * im.height // max(1, im.width)), Image.BICUBIC))
                except Exception:
                    pass
            self.status(prog["t"])
            if prog["done"] is None:
                return self.after(80, tick)
            self.busy = False
            self.edit_b.configure(state="normal", text="✨ Edytuj obraz")
            if prog["done"] == "ok":
                self.open_file(prog["path"])
                self.status("Gotowe! Prompt: " + prog.get("sd", "")[:120])
            else:
                self.status("Nie udało się edytować: " + prog["done"][:200])
        threading.Thread(target=work, daemon=True).start()
        tick()
        self.busy_anim(prog)

    def on_i2v_photo(self, path):
        self.i2v_src = path

    def animate_photo(self):
        """Ożywia dołączone zdjęcie w krótki film (AnimateDiff) i otwiera wynik od razu w edytorze."""
        if self.busy:
            return
        if not self.i2v_src:
            return self.status("Najpierw dołącz zdjęcie (+ obok).")
        if self.app.film:
            return self.status("Studio kręci teraz film w tle - poczekaj, aż skończy.")
        text = self.i2v_prompt.get().strip() or "slow gentle motion"
        self.stop_play()
        self.busy = True
        self.i2v_b.configure(state="disabled", text="AI ożywia zdjęcie...")
        studio = self.app.studio
        src = self.i2v_src
        box = {"t": "Uruchamiam studio..."}

        def set_status(t):
            box["t"] = t[0] if isinstance(t, tuple) else t

        def work():
            try:
                sd = text if local_ai.is_english_prompt(text) else (
                    self.app.to_sd_prompts(dict(self.app.settings), local_ai.IMAGE_PROMPT, text, 1) or [text])[0]
                box["out"], box["thumb"] = local_ai.make_local_video_from_image(studio, src, sd, status=set_status)
            except Exception as e:
                box["err"] = str(e)

        def tick():
            if "out" not in box and "err" not in box:
                self.status(box["t"])
                return self.after(250, tick)
            self.busy = False
            self.i2v_b.configure(state="normal", text="🎬 Ożyw zdjęcie")
            if "err" in box:
                return self.status("Nie wyszło: " + box["err"][:200])
            self.open_file(box["out"])
            self.status("Gotowe! Możesz teraz dalej edytować ten film.")
        threading.Thread(target=work, daemon=True).start()
        tick()


class AudioPanel(ctk.CTkFrame):
    """Zakładka Muzyka albo Głos: tworzenie nowego, odsłuch, zapis, dodanie do filmu, otwarcie własnego pliku."""

    def __init__(self, master, app, kind="music"):
        super().__init__(master, fg_color="transparent")
        self.app, self.kind = app, kind
        self.wav = None
        self.busy = False
        self.work = os.path.join(local_ai.media_dir("studio"), "audio")
        os.makedirs(self.work, exist_ok=True)
        self.grid_columnconfigure(0, weight=1)
        music = kind == "music"
        card = ctk.CTkFrame(self, fg_color=C_PANEL, corner_radius=14)
        card.grid(row=0, column=0, sticky="ew")
        card.grid_columnconfigure(1, weight=1)
        F = lambda n=13, b="normal": ctk.CTkFont("Segoe UI", n, b)
        ctk.CTkLabel(card, text="🎵 Nowa muzyka" if music else "🗣 Nowy głos (lektor)", font=F(17, "bold"),
                     text_color=C_TEXT).grid(row=0, column=0, columnspan=3, sticky="w", padx=16, pady=(14, 6))
        ctk.CTkLabel(card, text="Opis:" if music else "Tekst:", text_color=C_MUTED, font=F()).grid(
            row=1, column=0, sticky="nw", padx=(16, 8), pady=6)
        self.text = ctk.CTkTextbox(card, height=90 if music else 140, fg_color="#211e21", text_color=C_TEXT,
                                   wrap="word", font=F())
        self.text.grid(row=1, column=1, columnspan=2, sticky="ew", padx=(0, 16), pady=6)
        self.text.insert("1.0", "wesoła przygodowa muzyka z bębnami i fletem, szybkie tempo" if music else
                         "Cześć! Witajcie w świecie Chicken AI. Dziś pokażę wam coś niesamowitego!")
        opt = ctk.CTkFrame(card, fg_color="transparent")
        opt.grid(row=2, column=1, columnspan=2, sticky="w", pady=4)
        if music:
            ctk.CTkLabel(opt, text="Długość:", text_color=C_MUTED, font=F()).pack(side="left")
            self.len_l = ctk.CTkLabel(opt, text="15 s", text_color=C_TEXT, font=F(), width=40)
            self.len_s = ctk.CTkSlider(opt, from_=5, to=audio_ai.MAX_MUSIC, number_of_steps=25, width=200,
                                       progress_color=C_ACCENT, button_color=C_TEXT,
                                       command=lambda v: self.len_l.configure(text=f"{int(v)} s"))
            self.len_s.set(15)
            self.len_s.pack(side="left", padx=6)
            self.len_l.pack(side="left")
            ctk.CTkLabel(opt, text="   Model:", text_color=C_MUTED, font=F()).pack(side="left")
            self.model_m = ctk.CTkOptionMenu(opt, values=["small (szybszy)", "medium (lepszy, wolniejszy)"], width=200,
                                             fg_color="#3a363b", button_color="#4a4548")
            self.model_m.set("medium (lepszy, wolniejszy)" if audio_ai.MUSIC_SIZE == "medium" else "small (szybszy)")
            self.model_m.pack(side="left", padx=6)
        else:
            ctk.CTkLabel(opt, text="Głos:", text_color=C_MUTED, font=F()).pack(side="left")
            self.voice_m = ctk.CTkOptionMenu(opt, values=[v[0] for v in audio_ai.VOICES.values()], width=170,
                                             fg_color="#3a363b", button_color="#4a4548")
            self.voice_m.pack(side="left", padx=6)
            ctk.CTkLabel(opt, text="   Tempo:", text_color=C_MUTED, font=F()).pack(side="left")
            self.speed_l = ctk.CTkLabel(opt, text="1.0×", text_color=C_TEXT, font=F(), width=40)
            self.speed_s = ctk.CTkSlider(opt, from_=0.6, to=1.6, number_of_steps=10, width=160,
                                         progress_color=C_ACCENT, button_color=C_TEXT,
                                         command=lambda v: self.speed_l.configure(text=f"{v:.1f}×"))
            self.speed_s.set(1.0)
            self.speed_s.pack(side="left", padx=6)
            self.speed_l.pack(side="left")
        row = ctk.CTkFrame(card, fg_color="transparent")
        row.grid(row=3, column=1, columnspan=2, sticky="w", pady=(8, 14))
        self.go_b = self._b(row, "🎵 Skomponuj" if music else "🗣 Nagraj", self.create, True)
        self.go_b.pack(side="left", padx=(0, 6))
        self._hyper_box(row, "music" if music else "voice").pack(side="left", padx=(6, 6))
        self._b(row, "📂 Otwórz plik do edycji", self.open_file).pack(side="left", padx=6)
        self.info = ctk.CTkLabel(card, text=("MusicGen liczy na karcie: ok. 2 min na 10 s muzyki (na GTX 1060)."
                                             if music else "Piper mówi po polsku i liczy na procesorze - kilka sekund."),
                                 text_color=C_MUTED, font=F(12), anchor="w", wraplength=700, justify="left")
        self.info.grid(row=4, column=0, columnspan=3, sticky="w", padx=16, pady=(0, 12))
        self._info_default = self.info.cget("text")

        res = self.res = ctk.CTkFrame(self, fg_color=C_PANEL, corner_radius=14)
        self.res_l = ctk.CTkLabel(res, text="", text_color=C_TEXT, font=F(14, "bold"), anchor="w")
        self.res_l.pack(anchor="w", padx=16, pady=(12, 6))
        r2 = ctk.CTkFrame(res, fg_color="transparent")
        r2.pack(anchor="w", padx=12, pady=(0, 14))
        self._b(r2, "▶ Odtwórz", self.play, True).pack(side="left", padx=4)
        self._b(r2, "■ Stop", self.stop).pack(side="left", padx=4)
        self._b(r2, "💾 Zapisz", self.save).pack(side="left", padx=4)
        self._b(r2, "🎬 Dodaj do filmu…", self.add_to_film).pack(side="left", padx=4)
        if music:
            ctk.CTkLabel(r2, text="  głośność w filmie:", text_color=C_MUTED, font=F(12)).pack(side="left")
            self.vol = ctk.CTkSlider(r2, from_=0.1, to=1.0, width=120, progress_color=C_ACCENT, button_color=C_TEXT)
            self.vol.set(0.6)
            self.vol.pack(side="left", padx=6)

    def _b(self, parent, text, cmd, accent=False):
        return ctk.CTkButton(parent, text=text, command=cmd, height=34, corner_radius=17,
                             fg_color=C_ACCENT if accent else "#3a363b",
                             hover_color=C_ACCENT_HOVER if accent else "#4a4548",
                             text_color="#2a1f0c" if accent else C_TEXT, font=ctk.CTkFont("Segoe UI", 13))

    def status(self, t):
        self.info.configure(text=t)

    def _hyper_box(self, parent, kind):
        """Pole 'Hyper quality': najlepszy model, jaki udźwignie komputer; liczy się bardzo długo."""
        self._hyper_kind = kind
        self.hyper = ctk.CTkCheckBox(parent, text="💎 Hyper quality", command=self.hyper_toggled, text_color=C_TEXT,
                                     fg_color=C_ACCENT, hover_color=C_ACCENT_HOVER, checkmark_color="#2a1f0c",
                                     font=ctk.CTkFont("Segoe UI", 13))
        return self.hyper

    def hyper_toggled(self):
        if self.hyper.get():
            self.status(audio_ai.hyper_hint(self._hyper_kind))
        if self.kind == "song":
            self.go_b.configure(state="normal" if self.hyper.get() or audio_ai.song_ready(self.app.studio)
                                else "disabled")
        if not self.hyper.get():
            if self.kind == "song":
                self.refresh_model()
            else:
                self.status(self._info_default)

    def hyper_on(self):
        return bool(self.hyper.get())

    def show_result(self, wav, label):
        self.wav = wav
        self.res_l.configure(text=label)
        self.res.grid(row=1, column=0, sticky="ew", pady=(10, 0))

    def run(self, job, label):
        if self.busy:
            return
        self.busy = True
        self.go_b.configure(state="disabled")
        box = {"t": "Pracuję..."}
        funs = {}
        if getattr(self, "_bar", None) is None:
            self._bar = ctk.CTkProgressBar(self, height=8, progress_color=C_ACCENT, fg_color=C_SEL,
                                           mode="indeterminate")
        self._bar.grid(row=5, column=0, columnspan=3, sticky="ew", padx=16, pady=(0, 10))
        self._bar.start()

        def work():
            try:
                box["wav"] = job(lambda t: box.__setitem__("t", t))
            except Exception as e:
                box["err"] = str(e)

        def tick():
            if "wav" not in box and "err" not in box:
                kind = busy_fx.kind_for(box["t"]) or self.kind
                fun = funs.setdefault(kind, busy_fx.Fun(kind))
                self.status(fun.text() + "   ·   " + box["t"])
                return self.after(250, tick)
            self._bar.stop()
            self._bar.grid_remove()
            self.busy = False
            self.go_b.configure(state="normal")
            if "err" in box:
                return self.status("Nie wyszło: " + box["err"][:250])
            self.status("Gotowe! Odsłuchaj, zapisz albo dodaj do filmu.")
            self.show_result(box["wav"], label)
            self.play()
        threading.Thread(target=work, daemon=True).start()
        tick()

    def create(self):
        text = self.text.get("1.0", "end").strip()
        if not text:
            return
        out = os.path.join(self.work, f"{self.kind}_{time.strftime('%Y%m%d_%H%M%S')}.wav")
        studio = self.app.studio
        hyper = self.hyper_on()
        if self.kind == "music":
            secs = int(self.len_s.get())
            size = audio_ai.best_music_size() if hyper else (
                "medium" if self.model_m.get().startswith("medium") else "small")

            def job(st):
                st("✍ AI zamienia opis na prompt muzyki...")
                desc = self.app.llm_text(dict(self.app.settings), (
                    f"Describe in ONE English line the music: {text}. Include genre, mood, instruments and tempo. "
                    f"Reply with the description only.")) or text
                return audio_ai.music(studio, desc.splitlines()[0], secs, out, size=size, status=lambda t: st("🎵 " + t),
                                      hyper=hyper)
            self.run(job, f"🎵 Muzyka ({secs} s, MusicGen {size}{', 💎 hyper' if hyper else ''})")
        else:
            voice = next(k for k, v in audio_ai.VOICES.items() if v[0] == self.voice_m.get())
            speed = round(self.speed_s.get(), 1)
            if hyper and not audio_ai.xtts_consent(studio):
                if not messagebox.askyesno(
                        "Licencja XTTS v2",
                        "Tryb Hyper dla głosu używa modelu XTTS v2 (Coqui). Jego licencja (Coqui Public Model License) "
                        "pozwala tylko na użytek niekomercyjny.\n\nCzy akceptujesz tę licencję?\n\n"
                        "Nie = odznacz Hyper quality, a głos nagra Piper (bez takiego ograniczenia).", parent=self):
                    return self.status("Bez zgody na licencję użyję zwykłego głosu - odznacz 💎 Hyper quality.")
                audio_ai.xtts_set_consent(studio)
            self.run(lambda st: audio_ai.tts(studio, text, out, voice=voice, status=st, speed=speed, hyper=hyper),
                     f"🗣 {self.voice_m.get()} · tempo {speed}×{' · 💎 XTTS v2' if hyper else ''}")

    def open_file(self):
        p = filedialog.askopenfilename(title="Otwórz dźwięk", filetypes=[("Dźwięk", "*.wav *.mp3 *.ogg *.flac *.m4a"),
                                                                         ("Wszystkie pliki", "*.*")])
        if not p:
            return
        out = os.path.join(self.work, f"open_{time.strftime('%H%M%S')}.wav")
        try:
            media_edit.run_ff(self.app.studio, ["-i", p, "-ac", "2", "-ar", "44100", out], "Wczytywanie dźwięku")
        except Exception as e:
            return self.status("Nie umiem otworzyć: " + str(e)[:200])
        self.show_result(out, "📂 " + os.path.basename(p))
        self.status("Wczytano. Odsłuchaj albo dodaj do filmu.")

    def play(self):
        if self.wav:
            winsound.PlaySound(self.wav, winsound.SND_FILENAME | winsound.SND_ASYNC)

    def stop(self):
        winsound.PlaySound(None, 0)

    def save(self):
        if not self.wav:
            return
        dst = filedialog.asksaveasfilename(title="Zapisz dźwięk", defaultextension=".mp3",
                                           initialfile=os.path.basename(self.wav)[:-4] + ".mp3",
                                           filetypes=[("MP3", "*.mp3"), ("WAV", "*.wav")])
        if not dst:
            return
        if dst.lower().endswith(".wav"):
            shutil.copy(self.wav, dst)
        else:
            media_edit.run_ff(self.app.studio, ["-i", self.wav, "-b:a", "192k", dst], "Zapis mp3")
        self.status("Zapisano: " + dst)

    def add_to_film(self):
        if not self.wav:
            return
        src = filedialog.askopenfilename(title="Do którego filmu dodać?", initialdir=local_ai.media_dir("filmy"),
                                         filetypes=[("Filmy", "*.mp4 *.mov *.webm *.mkv")])
        if not src:
            return
        dst = filedialog.asksaveasfilename(title="Zapisz film z dźwiękiem", defaultextension=".mp4",
                                           initialfile=os.path.splitext(os.path.basename(src))[0] + "_dzwiek.mp4",
                                           filetypes=[("MP4", "*.mp4")])
        if not dst:
            return
        music = self.wav if self.kind in ("music", "song") else None
        voice = self.wav if self.kind == "voice" else None
        vol = round(self.vol.get(), 2) if self.kind in ("music", "song") else None
        self.run(lambda st: (st("🎚 Miksuję..."), audio_ai.mix(self.app.studio, src, dst, music, voice, vol))[1] and
                 self.wav, self.res_l.cget("text"))
        self.status("Miksuję, zapis do: " + dst)


class SongPanel(AudioPanel):
    """Zakładka Piosenka: śpiew w rytmie i tonacji do tekstu (ACE-Step w ComfyUI)."""

    LENGTHS = {"30 s": 30, "1 min": 60, "2 min": 120, "3 min": 180}

    def __init__(self, master, app):
        ctk.CTkFrame.__init__(self, master, fg_color="transparent")
        self.app, self.kind = app, "song"
        self.wav = None
        self.busy = False
        self.work = os.path.join(local_ai.media_dir("studio"), "audio")
        os.makedirs(self.work, exist_ok=True)
        self.grid_columnconfigure(0, weight=1)
        F = lambda n=13, b="normal": ctk.CTkFont("Segoe UI", n, b)
        card = ctk.CTkFrame(self, fg_color=C_PANEL, corner_radius=14)
        card.grid(row=0, column=0, sticky="ew")
        card.grid_columnconfigure(1, weight=1)
        ctk.CTkLabel(card, text="🎤 Nowa piosenka ze śpiewem", font=F(17, "bold"), text_color=C_TEXT
                     ).grid(row=0, column=0, columnspan=3, sticky="w", padx=16, pady=(14, 6))
        ctk.CTkLabel(card, text="O czym:", text_color=C_MUTED, font=F()).grid(row=1, column=0, sticky="w", padx=(16, 8))
        self.ask = ctk.CTkEntry(card, height=34, fg_color="#211e21", text_color=C_TEXT, font=F(),
                                placeholder_text="np. wesoła piosenka o kurczakach na serwerze Minecraft")
        self.ask.grid(row=1, column=1, sticky="ew", pady=4)
        opt = ctk.CTkFrame(card, fg_color="transparent")
        opt.grid(row=1, column=2, padx=(8, 16))
        self.len_m = ctk.CTkOptionMenu(opt, values=list(self.LENGTHS), width=90, fg_color="#3a363b",
                                       button_color="#4a4548")
        self.len_m.set("1 min")
        self.len_m.pack(side="left", padx=2)
        self.lang_m = ctk.CTkOptionMenu(opt, values=["po polsku", "po angielsku"], width=120, fg_color="#3a363b",
                                        button_color="#4a4548")
        self.lang_m.pack(side="left", padx=2)
        self._b(opt, "✍ Napisz tekst", self.write_lyrics).pack(side="left", padx=(6, 0))
        ctk.CTkLabel(card, text="Styl:", text_color=C_MUTED, font=F()).grid(row=2, column=0, sticky="w", padx=(16, 8))
        self.tags = ctk.CTkEntry(card, height=34, fg_color="#211e21", text_color=C_TEXT, font=F())
        self.tags.insert(0, "pop, upbeat, catchy, drums, piano, female vocal, 118 bpm")
        self.tags.grid(row=2, column=1, columnspan=2, sticky="ew", padx=(0, 16), pady=4)
        ctk.CTkLabel(card, text="Tekst:", text_color=C_MUTED, font=F()).grid(row=3, column=0, sticky="nw",
                                                                             padx=(16, 8), pady=6)
        self.lyrics = ctk.CTkTextbox(card, height=190, fg_color="#211e21", text_color=C_TEXT, wrap="word", font=F())
        self.lyrics.grid(row=3, column=1, columnspan=2, sticky="ew", padx=(0, 16), pady=6)
        self.lyrics.insert("1.0", "[verse]\nKurczaki biegną przez zielony świat\nSkrzydła w górę, nikt nie zatrzyma nas\n"
                                  "[chorus]\nKo ko ko, śpiewamy razem dziś\nKo ko ko, do góry, wyżej wznieś")
        row = ctk.CTkFrame(card, fg_color="transparent")
        row.grid(row=4, column=1, columnspan=2, sticky="w", pady=(6, 10))
        self.go_b = self._b(row, "🎤 Zaśpiewaj", self.create, True)
        self.go_b.pack(side="left", padx=(0, 6))
        self._hyper_box(row, "song").pack(side="left", padx=(6, 6))
        self.dl_b = self._b(row, "⬇ Pobierz model ACE-Step (7,7 GB)", self.download)
        self._b(row, "📂 Otwórz plik do edycji", self.open_file).pack(side="left", padx=6)
        self.info = ctk.CTkLabel(card, text="", text_color=C_MUTED, font=F(12), anchor="w", wraplength=760,
                                 justify="left")
        self.info.grid(row=5, column=0, columnspan=3, sticky="w", padx=16, pady=(0, 12))
        self.refresh_model()
        self.build_result()

    def build_result(self):
        F = lambda n=13, b="normal": ctk.CTkFont("Segoe UI", n, b)
        res = self.res = ctk.CTkFrame(self, fg_color=C_PANEL, corner_radius=14)
        self.res_l = ctk.CTkLabel(res, text="", text_color=C_TEXT, font=F(14, "bold"), anchor="w")
        self.res_l.pack(anchor="w", padx=16, pady=(12, 6))
        r2 = ctk.CTkFrame(res, fg_color="transparent")
        r2.pack(anchor="w", padx=12, pady=(0, 14))
        self._b(r2, "▶ Odtwórz", self.play, True).pack(side="left", padx=4)
        self._b(r2, "■ Stop", self.stop).pack(side="left", padx=4)
        self._b(r2, "💾 Zapisz", self.save).pack(side="left", padx=4)
        self._b(r2, "🎬 Dodaj do filmu…", self.add_to_film).pack(side="left", padx=4)
        ctk.CTkLabel(r2, text="  głośność w filmie:", text_color=C_MUTED, font=F(12)).pack(side="left")
        self.vol = ctk.CTkSlider(r2, from_=0.1, to=1.0, width=120, progress_color=C_ACCENT, button_color=C_TEXT)
        self.vol.set(0.9)
        self.vol.pack(side="left", padx=6)

    def refresh_model(self):
        if audio_ai.song_ready(self.app.studio):
            self.dl_b.pack_forget()
            self.go_b.configure(state="normal")
            self.status("ACE-Step śpiewa w rytmie i tonacji do Twojego tekstu. [verse] = zwrotka, [chorus] = refren. "
                        "Na 6 GB VRAM liczy się kilka-kilkanaście minut.")
        else:
            self.dl_b.pack(side="left", padx=6, after=self.go_b)
            self.go_b.configure(state="disabled")
            self.status("Do śpiewu potrzebny jest model ACE-Step (7,7 GB, pobiera się raz do studia).")

    def download(self):
        if self.busy:
            return
        dst = os.path.join(self.app.studio.comfy, "models", "checkpoints", audio_ai.SONG_CKPT)
        self.busy = True
        self.dl_b.configure(state="disabled")
        box = {"t": "Pobieram ACE-Step..."}

        def work():
            try:
                import models
                models.download(audio_ai.SONG_URL, dst,
                                progress=lambda f: box.__setitem__("t", f"Pobieram ACE-Step: {f * 100:.0f}% z 7,7 GB"))
                box["ok"] = True
            except Exception as e:
                box["err"] = str(e)

        def tick():
            if "ok" not in box and "err" not in box:
                self.status(box["t"])
                return self.after(500, tick)
            self.busy = False
            self.dl_b.configure(state="normal")
            if "err" in box:
                self.status("Pobieranie nie wyszło: " + box["err"][:200])
            self.refresh_model()
        threading.Thread(target=work, daemon=True).start()
        tick()

    def write_lyrics(self):
        text = self.ask.get().strip()
        if not text or self.busy:
            return
        secs = self.LENGTHS[self.len_m.get()]
        lang = "polskim" if self.lang_m.get() == "po polsku" else "angielskim"
        self.busy = True
        self.status("✍ AI pisze tekst i dobiera styl...")
        box = {}

        def work():
            try:
                box["raw"] = self.app.llm_text(dict(self.app.settings), audio_ai.song_text_prompt(text, secs, lang))
            except Exception as e:
                box["err"] = str(e)

        def tick():
            if not box:
                return self.after(300, tick)
            self.busy = False
            if box.get("err") or not box.get("raw"):
                return self.status("AI nie napisało tekstu: " + (box.get("err") or "pusta odpowiedź")[:200])
            tags, lyr = audio_ai.parse_song(box["raw"])
            self.tags.delete(0, "end")
            self.tags.insert(0, tags)
            if lyr:
                self.lyrics.delete("1.0", "end")
                self.lyrics.insert("1.0", lyr)
            self.status("Tekst gotowy - popraw, co chcesz, i kliknij 🎤 Zaśpiewaj.")
        threading.Thread(target=work, daemon=True).start()
        tick()

    def create(self):
        tags, lyr = self.tags.get().strip(), self.lyrics.get("1.0", "end").strip()
        if not lyr:
            return self.status("Najpierw tekst piosenki (albo ✍ Napisz tekst).")
        if self.app.film:
            return self.status("Studio kręci teraz film - piosenkę zrobię, jak skończy.")
        secs = self.LENGTHS[self.len_m.get()]
        tag = time.strftime("%Y%m%d_%H%M%S")
        mp3 = os.path.join(self.work, f"song_{tag}.mp3")
        wav = mp3[:-4] + ".wav"
        studio = self.app.studio
        hyper = self.hyper_on()
        if hyper:
            import ace15
            if not ace15.installed(studio) and not messagebox.askyesno(
                    "ACE-Step 1.5", "Tryb Hyper użyje ACE-Step 1.5 - najlepszego otwartego modelu piosenek.\n\n"
                    "Zainstaluję go teraz do studia (ok. 15 GB, kilkanaście minut, raz). Kontynuować?"):
                return
        lang = "pl" if self.lang_m.get() == "po polsku" else "en"

        def job(st):
            audio_ai.free_gpu()
            audio_ai.song(studio, tags, lyr, secs, mp3, status=st, hyper=hyper, lang=lang,
                          tick=lambda *a: st("🎤 ACE-Step śpiewa" + (" 💎 hyper" if hyper else "") +
                                             "... (to trwa kilka-kilkadziesiąt minut)"))
            media_edit.run_ff(studio, ["-i", mp3, wav], "Przygotowanie odsłuchu")
            return wav
        self.run(job, f"🎤 Piosenka{' 💎 hyper' if hyper else ''} ({self.len_m.get()}) · {tags[:60]}")


class PhotoAttach(ctk.CTkFrame):
    """Mała miniaturka załączonego zdjęcia z przyciskiem + (dodaj/zmień) i ✖ (usuń). Używana wszędzie, gdzie
    można dołączyć zdjęcie (model 3D, edycja obrazka, ożywianie zdjęcia w film) - zawsze pokazuje realny
    podgląd zdjęcia, nie samą nazwę pliku."""

    def __init__(self, master, on_change=None, size=84):
        super().__init__(master, fg_color="transparent")
        self.path = None
        self.on_change = on_change
        self.size = size
        self._photo = None
        self.thumb_b = ctk.CTkButton(self, text="+", width=size, height=size, corner_radius=14,
                                     fg_color="#3a363b", hover_color="#4a4548", text_color=C_MUTED,
                                     font=ctk.CTkFont("Segoe UI", 26), command=self.pick)
        self.thumb_b.grid(row=0, column=0)
        self.clear_b = ctk.CTkButton(self, text="✖", width=20, height=20, corner_radius=10,
                                     fg_color="#b14545", hover_color="#c95b5b", text_color="#fff",
                                     font=ctk.CTkFont("Segoe UI", 10), command=self.clear)

    def pick(self):
        p = filedialog.askopenfilename(title="Wybierz zdjęcie",
                                       filetypes=[("Obraz", "*.png *.jpg *.jpeg *.webp *.bmp"),
                                                  ("Wszystkie pliki", "*.*")])
        if p:
            self.set_path(p)

    def set_path(self, p):
        self.path = p
        img = Image.open(p).convert("RGB")
        img.thumbnail((self.size, self.size))
        self._photo = ctk.CTkImage(light_image=img, dark_image=img, size=img.size)
        self.thumb_b.configure(image=self._photo, text="")
        self.clear_b.place(in_=self.thumb_b, relx=1.0, rely=0.0, anchor="ne", x=6, y=-6)
        if self.on_change:
            self.on_change(p)

    def clear(self):
        self.path = None
        self._photo = None
        self.thumb_b.configure(image=None, text="+")
        self.clear_b.place_forget()
        if self.on_change:
            self.on_change(None)


class MeshPanel(ctk.CTkFrame):
    """Zakładka Model 3D: z opisu (najpierw obrazek, potem model) albo z gotowego zdjęcia (Hunyuan3D 2.0)."""

    def __init__(self, master, app):
        super().__init__(master, fg_color="transparent")
        self.app, self.kind = app, "mesh"
        self.busy = False
        self.glb = None
        self.src_image = None
        self.grid_columnconfigure(0, weight=1)
        F = lambda n=13, b="normal": ctk.CTkFont("Segoe UI", n, b)
        card = ctk.CTkFrame(self, fg_color=C_PANEL, corner_radius=14)
        card.grid(row=0, column=0, sticky="ew")
        card.grid_columnconfigure(1, weight=1)
        ctk.CTkLabel(card, text="🧊 Nowy model 3D", font=F(17, "bold"), text_color=C_TEXT
                     ).grid(row=0, column=0, columnspan=3, sticky="w", padx=16, pady=(14, 6))
        ctk.CTkLabel(card, text="Opis (sam, albo razem ze zdjęciem - np. zmiana, którą ma zrobić AI):",
                     text_color=C_MUTED, font=F()).grid(row=1, column=0, columnspan=3, sticky="w", padx=(16, 8))
        row2 = ctk.CTkFrame(card, fg_color="transparent")
        row2.grid(row=2, column=0, columnspan=3, sticky="ew", padx=16, pady=(2, 4))
        row2.grid_columnconfigure(1, weight=1)
        self.photo = PhotoAttach(row2, on_change=self.on_photo_change)
        self.photo.grid(row=0, column=0, padx=(0, 10), pady=(0, 4))
        self.ask = ctk.CTkEntry(row2, height=34, fg_color="#211e21", text_color=C_TEXT, font=F(),
                                placeholder_text="np. kurczak w złotej zbroi, figurka")
        self.ask.grid(row=0, column=1, sticky="ew")
        self.src_l = ctk.CTkLabel(row2, text="+ dodaj zdjęcie (opcjonalnie) - można użyć samego opisu, "
                                  "samego zdjęcia, albo obu naraz (AI najpierw zmieni zdjęcie wg opisu)",
                                  text_color=C_MUTED, font=F(12), anchor="w", wraplength=600, justify="left")
        self.src_l.grid(row=1, column=1, sticky="w", pady=(2, 0))
        ctk.CTkLabel(card, text="Dokładność siatki:", text_color=C_MUTED, font=F()).grid(
            row=3, column=0, sticky="w", padx=(16, 8))
        res_row = ctk.CTkFrame(card, fg_color="transparent")
        res_row.grid(row=3, column=1, columnspan=2, sticky="w", pady=4)
        self.res_l2 = ctk.CTkLabel(res_row, text="1536", text_color=C_TEXT, font=F(), width=50)
        self.res_s = ctk.CTkSlider(res_row, from_=1024, to=3072, number_of_steps=4, width=200,
                                   progress_color=C_ACCENT, button_color=C_TEXT,
                                   command=lambda v: self.res_l2.configure(text=str(round(v / 512) * 512)))
        self.res_s.set(1536)
        self.res_s.pack(side="left", padx=6)
        self.res_l2.pack(side="left")
        ctk.CTkLabel(res_row, text="  (wyżej = dokładniej, dłużej, więcej VRAM)", text_color=C_MUTED,
                     font=F(12)).pack(side="left")
        row = ctk.CTkFrame(card, fg_color="transparent")
        row.grid(row=4, column=1, columnspan=2, sticky="w", pady=(8, 10))
        self.go_b = self._b(row, "🧊 Stwórz model 3D", self.create, True)
        self.go_b.pack(side="left", padx=(0, 6))
        self.dl_b = self._b(row, "⬇ Pobierz model Hunyuan3D (4,6 GB)", self.download)
        self.info = ctk.CTkLabel(card, text="", text_color=C_MUTED, font=F(12), anchor="w", wraplength=760,
                                 justify="left")
        self.info.grid(row=5, column=0, columnspan=3, sticky="w", padx=16, pady=(0, 12))
        self._info_default = ("Z opisu: najpierw AI narysuje obrazek, potem zrobi z niego model. Plik wynikowy to "
                              ".glb (otwórz go np. w aplikacji „Przestrzeń 3D” z Windows albo w Blenderze).")
        self.refresh_model()
        self.build_result()
        self.bind("<Map>", lambda e: self.refresh_model(), add="+")

    def _b(self, parent, text, cmd, accent=False):
        return ctk.CTkButton(parent, text=text, command=cmd, height=34, corner_radius=17,
                             fg_color=C_ACCENT if accent else "#3a363b",
                             hover_color=C_ACCENT_HOVER if accent else "#4a4548",
                             text_color="#2a1f0c" if accent else C_TEXT, font=ctk.CTkFont("Segoe UI", 13))

    def status(self, t):
        self.info.configure(text=t)

    def build_result(self):
        F = lambda n=13, b="normal": ctk.CTkFont("Segoe UI", n, b)
        res = self.res = ctk.CTkFrame(self, fg_color=C_PANEL, corner_radius=14)
        self.res_l = ctk.CTkLabel(res, text="", text_color=C_TEXT, font=F(14, "bold"), anchor="w")
        self.res_l.pack(anchor="w", padx=16, pady=(12, 6))
        r2 = ctk.CTkFrame(res, fg_color="transparent")
        r2.pack(anchor="w", padx=12, pady=(0, 14))
        self._b(r2, "📂 Pokaż plik", self.show_file).pack(side="left", padx=4)
        self._b(r2, "💾 Zapisz jako…", self.save).pack(side="left", padx=4)

    def refresh_model(self):
        if self.busy:
            return
        if local_ai.hunyuan3d_ready(self.app.studio):
            self.dl_b.pack_forget()
            self.go_b.configure(state="normal")
            self.status(self._info_default)
        else:
            self.dl_b.pack(side="left", padx=6, after=self.go_b)
            self.go_b.configure(state="disabled")
            self.status("Do modeli 3D potrzebny jest model Hunyuan3D 2.0 (4,6 GB, pobiera się raz do studia).")

    def download(self):
        if self.busy:
            return
        dst = os.path.join(self.app.studio.comfy, "models", "checkpoints", local_ai.HUNYUAN3D_CKPT)
        bg_dst = os.path.join(self.app.studio.comfy, "models", "background_removal", local_ai.BG_REMOVAL_CKPT)
        self.busy = True
        self.dl_b.configure(state="disabled")
        box = {"t": "Pobieram Hunyuan3D..."}

        def work():
            try:
                import models
                models.download(local_ai.HUNYUAN3D_URL, dst,
                                progress=lambda f: box.__setitem__("t", f"Pobieram Hunyuan3D: {f * 100:.0f}% z 4,6 GB"))
                if not local_ai.bg_removal_ready(self.app.studio):
                    models.download(local_ai.BG_REMOVAL_URL, bg_dst,
                                    progress=lambda f: box.__setitem__(
                                        "t", f"Pobieram usuwanie tła (BiRefNet): {f * 100:.0f}% z 0,4 GB"))
                box["ok"] = True
            except Exception as e:
                box["err"] = str(e)

        def tick():
            if "ok" not in box and "err" not in box:
                self.status(box["t"])
                return self.after(500, tick)
            self.busy = False
            self.dl_b.configure(state="normal")
            if "err" in box:
                self.status("Pobieranie nie wyszło: " + box["err"][:200])
            self.refresh_model()
        threading.Thread(target=work, daemon=True).start()
        tick()

    def on_photo_change(self, path):
        self.src_image = path
        if path:
            self.src_l.configure(text="Zdjęcie załączone: " + os.path.basename(path) +
                                 " - jeśli dopiszesz opis, AI najpierw zmieni zdjęcie wg opisu, dopiero potem "
                                 "zrobi model 3D.")
        else:
            self.src_l.configure(text="+ dodaj zdjęcie (opcjonalnie) - można użyć samego opisu, "
                                 "samego zdjęcia, albo obu naraz (AI najpierw zmieni zdjęcie wg opisu)")

    def show_file(self):
        if self.glb:
            os.startfile(os.path.dirname(self.glb))

    def save(self):
        if not self.glb:
            return
        dst = filedialog.asksaveasfilename(title="Zapisz model 3D", defaultextension=".glb",
                                           initialfile=os.path.basename(self.glb), filetypes=[("glTF", "*.glb")])
        if dst:
            shutil.copy(self.glb, dst)
            self.status("Zapisano: " + dst)

    def create(self):
        if self.busy:
            return
        text = self.ask.get().strip()
        src_image = self.src_image
        if not src_image and not text:
            return self.status("Podaj opis albo wybierz zdjęcie.")
        if self.app.film:
            return self.status("Studio kręci teraz film - model 3D zrobię, jak skończy.")
        studio = self.app.studio
        resolution = round(self.res_s.get() / 512) * 512
        self.busy = True
        self.go_b.configure(state="disabled")
        box = {"t": "Pracuję..."}
        if getattr(self, "_bar", None) is None:
            self._bar = ctk.CTkProgressBar(self, height=8, progress_color=C_ACCENT, fg_color=C_SEL,
                                           mode="indeterminate")
        self._bar.grid(row=1, column=0, sticky="ew", padx=16, pady=(0, 10))
        self._bar.start()

        def set_status(prefix, t):
            # Job.status() woła z krotką (nagłówek, sekund_zostalo); inne wywołania - zwykłym tekstem
            box["t"] = prefix + (t[0] if isinstance(t, tuple) else t)

        def work():
            try:
                box["t"] = "✍ AI zamienia opis na prompt obrazka..."
                prompt = self.app.llm_text(dict(self.app.settings), (
                    f"Describe in ONE English line, for an image generator: {text}. "
                    f"Reply with the description only.")) or text if text else None
                if src_image and text:
                    box["t"] = "🖼 AI zmienia Twoje zdjęcie wg opisu..."
                    img = local_ai.make_local_image_edit(studio, src_image, prompt,
                                                         status=lambda t: set_status("🖼 ", t))
                elif src_image:
                    img = src_image
                else:
                    img = local_ai.make_local_image(studio, prompt, status=lambda t: set_status("🖼 ", t))
                box["t"] = "🧊 AI buduje siatkę 3D (pierwszy raz ładuje model do pamięci)..."
                box["glb"] = local_ai.make_local_mesh(studio, img, status=lambda t: set_status("🧊 ", t),
                                                      resolution=resolution)
            except Exception as e:
                box["err"] = str(e)

        def tick():
            if "glb" not in box and "err" not in box:
                self.status(box["t"])
                return self.after(250, tick)
            self._bar.stop()
            self._bar.grid_remove()
            self.busy = False
            self.go_b.configure(state="normal")
            if "err" in box:
                return self.status("Nie wyszło: " + box["err"][:250])
            self.glb = box["glb"]
            self.res_l.configure(text="🧊 Model 3D · " + os.path.basename(self.glb))
            self.res.grid(row=2, column=0, sticky="ew", pady=(10, 0))
            self.status("Gotowe! " + self.glb)
        threading.Thread(target=work, daemon=True).start()
        tick()


class StudioPage(ctk.CTkFrame):
    """Studio z zakładkami: Film, Obraz, Muzyka, Głos - w każdej tworzenie nowego i edycja."""

    def __init__(self, master, app):
        super().__init__(master, fg_color="transparent")
        self.app = app
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(1, weight=1)
        self.tabs = ctk.CTkSegmentedButton(self, values=["🎬 Film", "🖼 Obraz", "🎵 Muzyka", "🎤 Piosenka", "🗣 Głos",
                                                         "🧊 Model 3D"],
                                           command=self.show, height=36, font=ctk.CTkFont("Segoe UI", 14),
                                           selected_color=C_ACCENT, selected_hover_color=C_ACCENT_HOVER,
                                           text_color="#2a1f0c", unselected_color="#3a363b",
                                           unselected_hover_color="#4a4548")
        self.tabs.grid(row=0, column=0, sticky="w", pady=(0, 10))
        self._made = {}
        self.kinds = {"🎬 Film": ("film", lambda: FrameEditor(self, app, "film")),
                      "🖼 Obraz": ("image", lambda: FrameEditor(self, app, "image")),
                      "🎵 Muzyka": ("music", lambda: AudioPanel(self, app, "music")),
                      "🎤 Piosenka": ("song", lambda: SongPanel(self, app)),
                      "🗣 Głos": ("voice", lambda: AudioPanel(self, app, "voice")),
                      "🧊 Model 3D": ("mesh", lambda: MeshPanel(self, app))}
        self.tabs.set("🎬 Film")
        self.current = "🎬 Film"
        self._install_proc = None
        # baner: studio graficzne (ComfyUI + modele) nie jest jeszcze zainstalowane
        self.banner = ctk.CTkFrame(self, fg_color="#4a3b1f", corner_radius=12)
        self.banner_l = ctk.CTkLabel(self.banner, text="", text_color=C_TEXT, anchor="w", justify="left",
                                     wraplength=620, font=ctk.CTkFont("Segoe UI", 13))
        self.banner_l.pack(side="left", padx=14, pady=10, fill="x", expand=True)
        self.banner_b = ctk.CTkButton(self.banner, text="⬇ Zainstaluj studio", command=self.install_studio, height=34,
                                      corner_radius=17, fg_color=C_ACCENT, hover_color=C_ACCENT_HOVER,
                                      text_color="#2a1f0c", font=ctk.CTkFont("Segoe UI", 13))
        self.banner_b.pack(side="right", padx=12, pady=8)
        self.bind("<Map>", lambda e: self.show(self.current), add="+")  # zakładki budują się przy pierwszym otwarciu

    def tab(self, name):
        if name not in self._made:
            try:
                w = self.kinds[name][1]()
            except Exception:  # zakładka nie może znikać po cichu - pokazujemy, co się zepsuło
                import traceback
                w = ctk.CTkFrame(self, fg_color=C_PANEL, corner_radius=14)
                ctk.CTkLabel(w, text="Ta zakładka nie mogła się otworzyć. Szczegóły (przepisz je do zgłoszenia):\n\n" +
                             traceback.format_exc()[-900:], justify="left", anchor="w", wraplength=700,
                             text_color=C_TEXT, font=ctk.CTkFont("Consolas", 12)).pack(padx=16, pady=16, anchor="w")
            self._made[name] = w
            w.grid(row=1, column=0, sticky="nsew")
        return self._made[name]

    def refresh_banner(self):
        studio = self.app.studio
        miss = studio.missing()
        if not miss:
            self.banner.grid_remove()
            return False
        running = self._install_proc is not None and self._install_proc.poll() is None
        if running:
            self.banner_l.configure(text="Trwa instalacja studia w oknie konsoli (ComfyUI i modele, 20-60 min). "
                                         "Po zakończeniu to okno samo się odświeży.")
            self.banner_b.configure(state="disabled", text="Instaluję...")
        else:
            self.banner_l.configure(text="Studio graficzne nie jest zainstalowane w " + studio.dir + ". Bez niego nie "
                                         "powstaną filmy ani obrazki lokalnie. Brakuje: " + ", ".join(miss) + ".")
            self.banner_b.configure(state="normal", text="⬇ Zainstaluj studio")
        self.banner.grid(row=2, column=0, sticky="ew", pady=(10, 0))
        return True

    def install_studio(self):
        studio = self.app.studio
        try:
            proc = studio.start_install()
        except OSError as e:
            return self.banner_l.configure(text="Nie udało się uruchomić instalatora: " + str(e)[:200])
        if proc is None:
            return self.banner_l.configure(text="Brak pliku install-studio.ps1 obok aplikacji. Zainstaluj Chicken AI "
                                                "ponownie nowym instalatorem (zaznacz „Zainstaluj studio graficzne”).")
        self._install_proc = proc
        self.refresh_banner()
        self._watch_install()

    def _watch_install(self):
        if self._install_proc is None:
            return
        if self._install_proc.poll() is None:
            return self.after(3000, self._watch_install)
        self._install_proc = None
        if not self.refresh_banner():  # gotowe
            try:
                self.app.apply_models()  # wykrywa też świeżo pobrane modele filmowe (LTX, Wan)
                self.app.set_status("Studio graficzne zainstalowane - można robić filmy i obrazki")
            except Exception:
                pass

    @property
    def film(self):
        return self.tab("🎬 Film")

    @property
    def image(self):
        return self.tab("🖼 Obraz")

    @property
    def music(self):
        return self.tab("🎵 Muzyka")

    @property
    def voice(self):
        return self.tab("🗣 Głos")

    @property
    def pages(self):
        return {n: self.tab(n) for n in self.kinds}

    def show(self, name):
        self.current = name
        film = self._made.get("🎬 Film")
        if film is not None and hasattr(film, "stop_play"):
            film.stop_play()
        self.tab(name).tkraise()
        try:  # napis na zaznaczonej zakładce ciemny (na złotym tle), na pozostałych jasny
            for v, b in self.tabs._buttons_dict.items():
                b.configure(text_color="#2a1f0c" if v == name else C_TEXT)
        except Exception:
            pass
        self.refresh_banner()

    def stop_play(self):
        if "🎬 Film" in self._made:
            self._made["🎬 Film"].stop_play()
