"""Lokalne obrazki i filmy przez ComfyUI (Stable Diffusion 1.5 + AnimateDiff + RIFE).

Wszystko działa na karcie graficznej tego komputera, bez kluczy API. ComfyUI z modelami siedzi
w folderze "studio" (domyślnie D:\\ChickenAI-Studio); Chicken AI sam uruchamia jego serwer w tle
i wysyła mu zlecenia przez lokalne API (http://127.0.0.1:8188).
"""
import os
import re
import json
import glob
import time
import random
import datetime
import subprocess
import threading
import urllib.request
import urllib.error

def _home_drive():
    """Dysk, na którym zainstalowano aplikację (przy uruchamianiu z kodu: D:, jeśli jest)."""
    import sys
    if getattr(sys, "frozen", False):
        return os.path.splitdrive(sys.executable)[0] or "C:"
    return "D:" if os.path.isdir("D:\\") else "C:"


DEFAULT_STUDIO = os.path.join(_home_drive() + "\\", "ChickenAI", "Studio")


def find_studio(preferred=None):
    """Szuka gotowego studia: zapisane w ustawieniach, {dysk}\\ChickenAI\\Studio, stare ChickenAI-Studio."""
    import string
    cands = [preferred, DEFAULT_STUDIO]
    for L in string.ascii_uppercase[2:]:
        if os.path.isdir(L + ":\\"):
            cands += [os.path.join(L + ":\\", "ChickenAI", "Studio"), os.path.join(L + ":\\", "ChickenAI-Studio")]
    for c in cands:
        if c and os.path.exists(os.path.join(c, "ComfyUI", "main.py")):
            return c
    return preferred or DEFAULT_STUDIO
PORT = 8188
BASE = f"http://127.0.0.1:{PORT}"
CHECKPOINT = "DreamShaper_8_pruned.safetensors"  # SD 1.5 - filmy (AnimateDiff) zawsze na nim
IMAGE_CKPT = CHECKPOINT  # obrazki: wybór w oknie "Karta i modele"
IMAGE_XL = False  # SDXL: 1024x1024
MOTION_MODEL = "mm_sd_v15_v2.ckpt"
RIFE_MODEL = "rife47.pth"
FRAMES = 16          # AnimateDiff: 16 klatek = 2 s przy 8 kl./s
BASE_FPS = 8
RIFE_MULT = 3        # 8 kl./s -> 24 kl./s
NEGATIVE = ("worst quality, low quality, blurry, deformed, ugly, bad anatomy, extra limbs, watermark, text, "
            "signature, jpeg artifacts, hybrid creature, chimera, merged animals, mixed creatures, "
            "bird with bat wings, dragon head on bird")


class LocalError(Exception):
    pass


class Cancelled(Exception):
    pass


MEDIA_DIR = None  # podręczny folder aplikacji (ustawia okno: <studio>/media); użytkownik pobiera pliki przyciskiem


def media_dir(sub):
    d = os.path.join(MEDIA_DIR or os.path.join(DEFAULT_STUDIO, "media"), sub)
    os.makedirs(d, exist_ok=True)
    return d


def videos_dir():
    return media_dir("filmy")


def images_dir():
    return media_dir("obrazki")


def stamp():
    return datetime.datetime.now().strftime("%Y%m%d_%H%M%S")


MAX_PARTS = 300  # najdłuższy film: 300 scen = 10 min filmu (liczy się ponad dobę)


def split_parts(text):
    """'scena 1 | scena 2 | scena 3' (albo ';;' / nowe linie) -> lista opisów."""
    parts = [p.strip() for p in re.split(r"\s*(?:\||\n|;;)\s*", text) if p.strip()]
    return parts[:MAX_PARTS]


class Studio:
    """Serwer ComfyUI uruchamiany na żądanie i klient do jego API."""

    def __init__(self, studio_dir=None, log=None):
        self.dir = studio_dir or DEFAULT_STUDIO
        self.proc = None
        self.log = log or (lambda m: None)
        self.log_path = os.path.join(self.dir, "comfy.log")

    # ---------- ścieżki ----------
    @property
    def comfy(self):
        return os.path.join(self.dir, "ComfyUI")

    @property
    def python(self):
        return os.path.join(self.dir, "venv", "Scripts", "python.exe")

    def ffmpeg(self):
        hits = glob.glob(os.path.join(self.dir, "venv", "Lib", "site-packages", "imageio_ffmpeg", "binaries", "ffmpeg*.exe"))
        if not hits:
            raise LocalError("Brak ffmpeg w studiu (pakiet imageio-ffmpeg). Uruchom ponownie instalację studia.")
        return hits[0]

    def missing(self):
        """Lista brakujących elementów instalacji (pusta = wszystko jest)."""
        need = {
            "ComfyUI": os.path.join(self.comfy, "main.py"),
            "Python studia": self.python,
            "model SD 1.5": os.path.join(self.comfy, "models", "checkpoints", CHECKPOINT),
            "moduł ruchu AnimateDiff": os.path.join(self.comfy, "models", "animatediff_models", MOTION_MODEL),
            "AnimateDiff-Evolved": os.path.join(self.comfy, "custom_nodes", "ComfyUI-AnimateDiff-Evolved"),
        }
        return [k for k, p in need.items() if not os.path.exists(p)]

    # ---------- serwer ----------
    def _get(self, path, timeout=10):
        with urllib.request.urlopen(BASE + path, timeout=timeout) as r:
            return json.loads(r.read().decode("utf-8"))

    def alive(self):
        try:
            self._get("/system_stats", timeout=3)
            return True
        except Exception:
            return False

    def ensure_running(self, cancel=None, status=None):
        if self.alive():
            return
        miss = self.missing()
        if miss:
            raise LocalError("Lokalne studio nie jest zainstalowane w " + self.dir + ". Brakuje: " + ", ".join(miss) + ".")
        if self.proc is None or self.proc.poll() is not None:
            if status:
                status("Uruchamiam lokalne studio (ComfyUI)...")
            logf = open(self.log_path, "w", encoding="utf-8", errors="replace")
            env = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONUNBUFFERED="1")
            self.proc = subprocess.Popen(
                [self.python, "main.py", "--listen", "127.0.0.1", "--port", str(PORT), "--preview-method", "none",
                 "--disable-auto-launch"],
                cwd=self.comfy, stdout=logf, stderr=subprocess.STDOUT, env=env,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        t0 = time.time()
        while time.time() - t0 < 240:
            if cancel and cancel():
                raise Cancelled()
            if self.proc.poll() is not None:
                raise LocalError("Studio ComfyUI wyłączyło się przy starcie. Szczegóły w " + self.log_path)
            if self.alive():
                return
            time.sleep(1)
        raise LocalError("Studio ComfyUI nie wystartowało w 4 minuty. Szczegóły w " + self.log_path)

    def stop(self):
        # python.exe z venv uruchamia ComfyUI jako proces potomny - zamykamy całe drzewo
        if self.proc is not None and self.proc.poll() is None:
            try:
                subprocess.run(["taskkill", "/T", "/F", "/PID", str(self.proc.pid)], capture_output=True,
                               creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            except Exception:
                try:
                    self.proc.terminate()
                except Exception:
                    pass

    def interrupt(self):
        try:
            req = urllib.request.Request(BASE + "/interrupt", data=b"{}", method="POST",
                                         headers={"Content-Type": "application/json"})
            urllib.request.urlopen(req, timeout=5).close()
        except Exception:
            pass

    def has_node(self, name):
        try:
            return name in self._get("/object_info/" + urllib.request.quote(name), timeout=20)
        except Exception:
            return False

    def log_size(self):
        try:
            return os.path.getsize(self.log_path)
        except Exception:
            return 0

    def step_progress(self, since=0):
        """Ostatni pasek postępu (np. '12/20') z dziennika ComfyUI, tylko z linii dopisanych po `since`."""
        try:
            with open(self.log_path, "rb") as f:
                f.seek(0, 2)
                f.seek(max(since, f.tell() - 4000))
                tail = f.read().decode("utf-8", "replace")
            m = re.findall(r"(\d+)/(\d+) \[", tail)
            if m:
                a, b = m[-1]
                return int(a), int(b)
        except Exception:
            pass
        return None

    # ---------- zlecenia ----------
    def run(self, workflow, cancel=None, tick=None, timeout=3600, preview=None):
        req_body = {"prompt": workflow, "client_id": "chicken-ai"}
        if preview:  # podgląd kroków tylko dla tego zlecenia (np. rysowanie na żywo w Studiu)
            req_body["extra_data"] = {"preview_method": preview}
        body = json.dumps(req_body).encode("utf-8")
        req = urllib.request.Request(BASE + "/prompt", data=body, headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                pid = json.loads(r.read().decode("utf-8"))["prompt_id"]
        except urllib.error.HTTPError as e:
            detail = e.read().decode("utf-8", "replace")[:600]
            raise LocalError(f"ComfyUI odrzuciło zlecenie: {detail}")
        t0 = time.time()
        since = self.log_size()
        while True:
            if cancel and cancel():
                self.interrupt()
                raise Cancelled()
            if time.time() - t0 > timeout:
                self.interrupt()
                raise LocalError("Generowanie trwało za długo i zostało przerwane.")
            h = self._get("/history/" + pid, timeout=20).get(pid)
            if h:
                st = h.get("status", {})
                if st.get("status_str") == "error":
                    msgs = [m[1].get("exception_message", "") for m in st.get("messages", []) if m[0] == "execution_error"]
                    raise LocalError("Błąd w ComfyUI: " + (" ".join(msgs).strip() or "nieznany") +
                                     ("\n(Za mało pamięci karty - spróbuj mniejszej rozdzielczości.)" if any(
                                         "out of memory" in x.lower() for x in msgs) else ""))
                files = []
                for out in h.get("outputs", {}).values():
                    for im in out.get("images", []) + out.get("audio", []):  # obrazki i dźwięk (piosenki)
                        files.append(os.path.join(self.comfy, im.get("type", "output"), im.get("subfolder", ""),
                                                  im["filename"]))
                return files
            if tick:
                waiting = False
                try:
                    q = self._get("/queue", timeout=10)
                    waiting = any(item[1] == pid for item in q.get("queue_pending", []))
                except Exception:
                    pass
                if waiting:
                    since = self.log_size()  # paski postępu cudzego zadania nas nie dotyczą
                tick("queued" if waiting else self.step_progress(since))
            time.sleep(1)


# ---------- przepływy (workflow API ComfyUI) ----------
def wf_image(prompt, seed, width=None, height=None, steps=25, prefix="chicken_img"):
    width = width or (1024 if IMAGE_XL else 512)
    height = height or (1024 if IMAGE_XL else 512)
    return {
        "1": {"class_type": "CheckpointLoaderSimple", "inputs": {"ckpt_name": IMAGE_CKPT}},
        "2": {"class_type": "CLIPTextEncode", "inputs": {"text": prompt, "clip": ["1", 1]}},
        "3": {"class_type": "CLIPTextEncode", "inputs": {"text": NEGATIVE, "clip": ["1", 1]}},
        "4": {"class_type": "EmptyLatentImage", "inputs": {"width": width, "height": height, "batch_size": 1}},
        "5": {"class_type": "KSampler", "inputs": {
            "model": ["1", 0], "positive": ["2", 0], "negative": ["3", 0], "latent_image": ["4", 0],
            "seed": seed, "steps": steps, "cfg": 7.0, "sampler_name": "dpmpp_2m", "scheduler": "karras",
            "denoise": 1.0}},
        "6": {"class_type": "VAEDecode", "inputs": {"samples": ["5", 0], "vae": ["1", 2]}},
        "7": {"class_type": "SaveImage", "inputs": {"images": ["6", 0], "filename_prefix": prefix}},
    }


FILM_LIVE = {"img": None, "n": 0, "text": ""}  # podgląd na żywo: jak AI tworzy bieżącą scenę filmu (Studio -> Film)


def split_negative(prompt):
    """SD nie rozumie przeczeń: 'no chickens' w opisie dorysowałoby kurczaki. Przenosimy je do negatywnego promptu."""
    neg = []

    def take(m):
        neg.append(m.group(1).strip())
        return ""
    pos = re.sub(r",?\s*\b(?:no|without)\s+([a-z][a-z \-]*?)\s*(?=,|$)", take, prompt, flags=re.I)
    return pos.strip(" ,"), ", ".join(neg)


def wf_clip(prompt, seed, rife, width=512, height=512, steps=20, prefix="chicken_clip"):
    prompt, extra_neg = split_negative(prompt)
    wf = {
        "1": {"class_type": "CheckpointLoaderSimple", "inputs": {"ckpt_name": CHECKPOINT}},
        "2": {"class_type": "ADE_AnimateDiffLoaderGen1", "inputs": {
            "model": ["1", 0], "model_name": MOTION_MODEL, "beta_schedule": "sqrt_linear (AnimateDiff)"}},
        "3": {"class_type": "CLIPTextEncode", "inputs": {"text": prompt, "clip": ["1", 1]}},
        "4": {"class_type": "CLIPTextEncode", "inputs": {"text": NEGATIVE + (", " + extra_neg if extra_neg else ""),
                                                         "clip": ["1", 1]}},
        "5": {"class_type": "EmptyLatentImage", "inputs": {"width": width, "height": height, "batch_size": FRAMES}},
        "6": {"class_type": "KSampler", "inputs": {
            "model": ["2", 0], "positive": ["3", 0], "negative": ["4", 0], "latent_image": ["5", 0],
            "seed": seed, "steps": steps, "cfg": 7.5, "sampler_name": "euler_ancestral", "scheduler": "normal",
            "denoise": 1.0}},
        "7": {"class_type": "VAEDecode", "inputs": {"samples": ["6", 0], "vae": ["1", 2]}},
    }
    frames = ["7", 0]
    if rife:
        wf["8"] = {"class_type": "RIFE VFI", "inputs": {
            "frames": ["7", 0], "ckpt_name": RIFE_MODEL, "clear_cache_after_n_frames": 10, "multiplier": RIFE_MULT,
            "fast_mode": True, "ensemble": True, "scale_factor": 1.0,
            "dtype": "float32", "torch_compile": False, "batch_size": 1}}  # GTX 10xx: fp16 jest wolne
        frames = ["8", 0]
    wf["9"] = {"class_type": "SaveImage", "inputs": {"images": frames, "filename_prefix": prefix}}
    return wf


IMG_STEPS = 25
CLIP_STEPS = 20


def fmt_left(sec):
    sec = max(0, int(sec))
    if sec < 60:
        return f"ok. {max(5, round(sec / 5) * 5)} s"
    if sec >= 90 * 60:
        h, m = divmod(round(sec / 300) * 5, 60)
        return f"ok. {h} h {m} min" if m else f"ok. {h} h"
    m, s = divmod(round(sec / 10) * 10, 60)
    return f"ok. {m} min {s} s" if s else f"ok. {m} min"


class Job:
    """Plan pracy kurczaka: etapy z opisami i szacowany czas do końca.

    Czasy startowe pochodzą z pomiarów na GTX 1060; po każdym zadaniu zapisujemy prawdziwe tempo tej karty
    (timings.json w folderze studia), więc kolejne szacunki są coraz dokładniejsze.
    """
    DEFAULTS = {"llm": 15.0, "start": 25.0, "img_step": 1.8, "img_over": 12.0, "clip_step": 19.0,
                "clip_over": 20.0, "join": 6.0}

    def __init__(self, studio, kind, parts=1, status=None, with_llm=True):
        self.studio, self.kind, self.parts, self.status = studio, kind, parts, status
        self.with_llm = with_llm
        self.path = os.path.join(studio.dir, "timings.json")
        self.T = dict(self.DEFAULTS)
        try:
            with open(self.path, "r", encoding="utf-8") as f:
                self.T.update({k: float(v) for k, v in json.load(f).items() if k in self.DEFAULTS})
        except Exception:
            pass
        self.need_start = not studio.alive()
        self.cur, self.cur_t = None, time.time()
        self.step = None        # (a, b) z paska postępu
        self.step1_t = None     # kiedy pojawił się krok 1 (od niego liczymy tempo)
        self.measured = {}
        self.queued = False

    # ---------- plan ----------
    def plan(self):
        ph = []
        if self.with_llm:
            ph.append(("llm", self.T["llm"]))
        if self.need_start:
            ph.append(("start", self.T["start"]))
        if self.kind == "image":
            ph.append(("draw", IMG_STEPS * self.T["img_step"] + self.T["img_over"]))
        else:
            for i in range(1, self.parts + 1):
                ph.append((f"part{i}", CLIP_STEPS * self.T["clip_step"] + self.T["clip_over"]))
            ph.append(("join", self.T["join"]))
        return ph

    def left(self):
        ph = self.plan()
        names = [n for n, _ in ph]
        idx = names.index(self.cur) if self.cur in names else -1
        rest = sum(e for _, e in ph[idx + 1:])
        if idx < 0:
            return rest
        est = ph[idx][1]
        el = time.time() - self.cur_t
        cur_left = max(est - el, est * 0.05)
        if self.step and self.cur in ("draw",) or (self.step and self.cur.startswith("part")):
            a, b = self.step
            per = self.T["clip_step" if self.kind == "film" else "img_step"]
            if self.step1_t and a >= 2:
                live = (time.time() - self.step1_t) / (a - 1)
                w = min(1.0, (a - 1) / 6)  # na początku ufamy bardziej zapamiętanemu tempu
                per = w * live + (1 - w) * per
            over = self.T["clip_over" if self.kind == "film" else "img_over"] * 0.5
            cur_left = (b - a) * per + over
        return rest + cur_left

    # ---------- opisy ----------
    def headline(self):
        c = self.cur or ""
        film = self.kind == "film"
        if self.queued:
            return "Kurczak czeka w kolejce (studio kończy inne zadanie)"
        if c == "llm":
            return "Kurczak pisze scenariusz" if film else "Kurczak czyta Twój opis"
        if c == "start":
            return "Kurczak rozstawia kamerę" if film else "Kurczak rozstawia sztalugę"
        if c == "join":
            return "Kurczak skleja taśmę filmową"
        frac = (self.step[0] / self.step[1]) if self.step and self.step[1] else 0
        if c == "draw":
            if not self.step:
                return "Kurczak szykuje pędzle"
            if frac >= 1:
                return "Kurczak oprawia obrazek w ramkę"
            return ["Kurczak szkicuje kształty", "Kurczak maluje tło", "Kurczak dodaje szczegóły",
                    "Kurczak robi ostatnie poprawki"][min(3, int(frac * 4))]
        if c.startswith("part"):
            i = int(c[4:])
            pre = f"Scena {i}/{self.parts}: " if self.parts > 1 else ""
            if not self.step:
                return pre + "kurczak ustawia scenografię"
            if frac >= 1:
                return pre + "kurczak wygładza ruch"
            return pre + ["kurczak przygotowuje tło", "kurczak kręci ujęcie", "kurczak dopracowuje ruch"][
                min(2, int(frac * 3))]
        return "Kurczak pracuje"

    def emit(self):
        if not self.status:
            return
        d = fmt_left(self.left()) + " do końca" + (" (po zwolnieniu studia)" if self.queued else "")
        if self.step and self.step[0] < self.step[1]:
            d += f" · krok {self.step[0]}/{self.step[1]}"
        self.status((self.headline(), d))

    # ---------- zdarzenia ----------
    def enter(self, phase):
        now = time.time()
        if self.cur:
            self._learn(self.cur, now - self.cur_t)
        if phase == "start" and not self.need_start:
            phase = self.cur  # studio już działa - pomijamy etap
        if phase != self.cur:
            self.cur, self.cur_t = phase, now
            self.step, self.step1_t = None, None
        self.emit()

    def tick(self, prog):
        if prog == "queued":
            if not self.queued:
                self.queued = True
            self.cur_t = time.time()  # czekanie nie wlicza się do czasu etapu
            self.emit()
            return
        self.queued = False
        steps = IMG_STEPS if self.kind == "image" else CLIP_STEPS
        if prog and prog[1] == steps:  # inne paski (np. RIFE) ignorujemy
            if prog[0] >= 1 and self.step1_t is None:
                self.step1_t = time.time()
            if prog[0] >= 3 and self.step1_t:
                self.measured["clip_step" if self.kind == "film" else "img_step"] = \
                    (time.time() - self.step1_t) / (prog[0] - 1)
            self.step = prog
        self.emit()

    def _learn(self, phase, dur):
        if phase in ("llm", "start", "join"):
            self.measured[phase] = dur
        elif phase == "draw" or phase.startswith("part"):
            key, n = ("clip", CLIP_STEPS) if phase.startswith("part") else ("img", IMG_STEPS)
            per = self.measured.get(key + "_step")
            if per:
                self.measured[key + "_over"] = max(0.0, dur - n * per)

    def finish(self):
        if self.cur:
            self._learn(self.cur, time.time() - self.cur_t)
            self.cur = None
        for k, v in self.measured.items():
            self.T[k] = 0.5 * self.T[k] + 0.5 * v  # średnia z poprzednimi pomiarami
        try:
            with open(self.path, "w", encoding="utf-8") as f:
                json.dump(self.T, f, indent=1)
        except Exception:
            pass


STYLE = "masterpiece, best quality, highly detailed, cinematic lighting"


def make_local_image(studio, prompt, cancel=None, status=None, job=None):
    job = job or Job(studio, "image", status=status, with_llm=False)
    job.enter("start")
    studio.ensure_running(cancel)
    job.enter("draw")
    seed = random.randint(1, 2 ** 31)
    files = studio.run(wf_image(f"{prompt}, {STYLE}", seed, steps=IMG_STEPS), cancel, job.tick)
    job.finish()
    if not files:
        raise LocalError("ComfyUI nie zwróciło obrazka.")
    dst = os.path.join(images_dir(), f"chicken_local_{stamp()}.png")
    with open(files[0], "rb") as a, open(dst, "wb") as b:
        b.write(a.read())
    return dst


def keep_awake(on=True):
    """Nie pozwala Windows uśpić komputera, dopóki liczy się film (działa dla wątku, który to wywołał)."""
    try:
        import ctypes
        ES_CONTINUOUS, ES_SYSTEM_REQUIRED, ES_AWAYMODE_REQUIRED = 0x80000000, 0x00000001, 0x00000040
        flags = ES_CONTINUOUS | (ES_SYSTEM_REQUIRED | ES_AWAYMODE_REQUIRED if on else 0)
        ctypes.windll.kernel32.SetThreadExecutionState(flags)
    except Exception:
        pass


def unfinished_dir(studio):
    d = os.path.join(studio.dir, "unfinished")
    os.makedirs(d, exist_ok=True)
    return d


def unfinished_path(studio, run_id):
    return os.path.join(unfinished_dir(studio), f"{run_id}.json")


def load_unfinished_all(studio):
    """Wszystkie przerwane filmy (najnowszy pierwszy). Każdy ma 'done' = liczba gotowych scen."""
    files = glob.glob(os.path.join(unfinished_dir(studio), "*.json"))
    legacy = os.path.join(studio.dir, "unfinished_film.json")  # zapis ze starszej wersji (jeden plik)
    if os.path.exists(legacy):
        files.append(legacy)
    out, seen = [], set()
    for path in files:
        try:
            with open(path, encoding="utf-8") as f:
                rec = json.load(f)
        except Exception:
            continue
        if rec.get("run_id") in seen:
            continue
        seen.add(rec.get("run_id"))
        rec["done"] = sum(1 for i in range(1, len(rec["scenes"]) + 1) if scene_frames(studio, rec, i))
        out.append(rec)
    return sorted(out, key=lambda r: r["run_id"], reverse=True)


def load_unfinished(studio, skip=()):
    """Najnowszy przerwany film (pomijając run_id ze skip) albo None."""
    return next((r for r in load_unfinished_all(studio) if r["run_id"] not in skip), None)


def drop_unfinished(studio, run_id):
    for path in (unfinished_path(studio, run_id), os.path.join(studio.dir, "unfinished_film.json")):
        try:
            if path.endswith("unfinished_film.json"):
                with open(path, encoding="utf-8") as f:
                    if json.load(f).get("run_id") != run_id:
                        continue
            os.remove(path)
        except (OSError, ValueError):
            pass


def scene_frames(studio, rec, i):
    """Klatki gotowej sceny i z zapisu (pusta lista, jeśli scena nie jest kompletna)."""
    files = sorted(glob.glob(os.path.join(studio.comfy, "output", f"chicken_film_{rec['run_id']}_{i}_*.png")))
    need = (FRAMES - 1) * RIFE_MULT + 1 if rec.get("rife", True) else FRAMES
    return files if len(files) >= need else []


def make_local_film(studio, scenes, cancel=None, status=None, job=None, resume=None, meta=None):
    """scenes: lista angielskich opisów. Zwraca (ścieżka_mp4, ścieżka_miniatury).
    Postęp zapisuje w unfinished_film.json - po awarii (uśpienie, reset sterownika) film da się dokończyć (resume=zapis)."""
    n = len(scenes)
    job = job or Job(studio, "film", parts=n, status=status, with_llm=False)
    job.parts = n
    job.enter("start")
    studio.ensure_running(cancel)
    rife = studio.has_node("RIFE VFI")
    if resume:
        rec = dict(resume, scenes=scenes, rife=rife)
    else:  # ten sam seed we wszystkich częściach = spójniejszy wygląd
        rec = {"run_id": stamp(), "seed": random.randint(1, 2 ** 31), "scenes": scenes, "rife": rife,
               "meta": meta or {}}
    rec.pop("done", None)
    with open(unfinished_path(studio, rec["run_id"]), "w", encoding="utf-8") as f:
        json.dump(rec, f, ensure_ascii=False, indent=1)
    run_id, seed = rec["run_id"], rec["seed"]
    all_frames = []
    for i, scene in enumerate(scenes, 1):
        ready = scene_frames(studio, rec, i)
        if ready:  # scena policzona przed awarią
            all_frames += ready
            continue
        job.enter(f"part{i}")
        files = None
        for attempt in (1, 2):  # przy długim filmie jedna nieudana scena nie może zepsuć całej nocy
            def on_img(b, i=i):
                FILM_LIVE["img"] = b
                FILM_LIVE["n"] += 1

            def on_step(v, mx, i=i):
                FILM_LIVE["text"] = f"🎨 AI tworzy scenę {i} z {n} - krok {v} z {mx}"
            FILM_LIVE["text"] = f"🎨 AI zaczyna scenę {i} z {n} od szumu..."
            live = LivePreview(on_img, on_step)
            live.start()
            try:
                files = studio.run(wf_clip(f"{scene}, {STYLE}", seed, rife, steps=CLIP_STEPS,
                                           prefix=f"chicken_film_{run_id}_{i}"), cancel, job.tick,
                                   preview="latent2rgb")
            except Cancelled:
                live.close()
                raise
            except Exception:
                if n == 1 or attempt == 2:
                    if n == 1:
                        live.close()
                        raise
                    break
                studio.ensure_running(cancel)
                continue
            if files:
                break
        live.close()
        if files:
            all_frames += sorted(files)
    if not all_frames:
        raise LocalError("Żadna scena nie zwróciła klatek.")
    job.enter("join")
    out, thumb = join_frames(studio, all_frames, run_id, rife)
    drop_unfinished(studio, run_id)
    job.finish()
    return out, thumb


def join_saved(studio, rec):
    """Skleja same gotowe sceny przerwanego filmu. Zwraca (mp4, miniatura, liczba_scen)."""
    frames, done = [], 0
    for i in range(1, len(rec["scenes"]) + 1):
        f = scene_frames(studio, rec, i)
        if f:
            frames += f
            done += 1
    if not frames:
        raise LocalError("Ten film nie ma jeszcze żadnej gotowej sceny.")
    out, thumb = join_frames(studio, frames, rec["run_id"], rec.get("rife", True))
    drop_unfinished(studio, rec["run_id"])
    return out, thumb, done


def join_frames(studio, all_frames, run_id, rife):
    fps = BASE_FPS * (RIFE_MULT if rife else 1)
    out = os.path.join(videos_dir(), f"chicken_film_{run_id}.mp4")
    lst = os.path.join(studio.dir, "tmp", f"frames_{run_id}.txt")
    os.makedirs(os.path.dirname(lst), exist_ok=True)
    with open(lst, "w", encoding="utf-8") as f:
        for p in all_frames:
            f.write("file '" + p.replace("\\", "/").replace("'", r"'\''") + "'\n")
            f.write(f"duration {1 / fps:.6f}\n")
        f.write("file '" + all_frames[-1].replace("\\", "/").replace("'", r"'\''") + "'\n")
    vf = None if rife else "minterpolate=fps=24:mi_mode=mci:mc_mode=aobmc:vsbmc=1"
    cmd = [studio.ffmpeg(), "-y", "-f", "concat", "-safe", "0", "-i", lst]
    if vf:
        cmd += ["-vf", vf]
    cmd += ["-r", "24", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", "18", "-movflags", "+faststart", out]
    r = subprocess.run(cmd, capture_output=True, text=True, errors="replace",
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if r.returncode != 0 or not os.path.exists(out):
        raise LocalError("ffmpeg nie skleił filmu: " + r.stderr[-400:])
    thumb = os.path.join(videos_dir(), f"chicken_film_{run_id}.png")
    with open(all_frames[0], "rb") as a, open(thumb, "wb") as b:
        b.write(a.read())
    return out, thumb


SCENE_PROMPT = (
    "Zamień opis filmu użytkownika na prompty do Stable Diffusion 1.5 (AnimateDiff). "
    "Jeśli opis zawiera kilka scen oddzielonych znakiem |, zrób po jednej scenie na każdą część, w tej samej kolejności. "
    "Jeśli jest jeden opis, rozpisz go na dokładnie {n} kolejne sceny krótkiej historii. "
    "Każda scena: jedna linia po angielsku, 15-35 słów, konkretne obiekty, akcja/ruch, otoczenie, światło, styl; "
    "SPÓJNE POSTACIE: najpierw w myślach ustal jeden krótki angielski opis każdej postaci (liczba, kolor, cechy, "
    "rekwizyt, np. 'three small white chickens with red combs, one holding a wooden club') i KOPIUJ go słowo w słowo "
    "w każdej scenie, w której postać występuje - nigdy nie zmieniaj koloru ani liczby. "
    "RÓŻNE ISTOTY OSOBNO: model nie umie narysować dwóch różnych stworzeń w jednym kadrze (zlewa je w hybrydę), "
    "więc np. smok i kurczaki zawsze w OSOBNYCH scenach - w scenie ze smokiem dopisz 'no chickens', jak w filmie: "
    "ujęcie na smoka, potem ujęcie na bohaterów. "
    "AKCJA PRZEZ SKUTKI: model nie pokaże uderzenia ani kontaktu postaci - pokaż zamach, lot po ciosie, "
    "postać leżącą po walce, pokonanego przeciwnika z zamkniętymi oczami, itp. "
    "Jeśli część opisu jest już angielskim promptem, zostaw ją prawie bez zmian. "
    "ZASADY: zwierzęta opisuj jako zwierzęta, np. kurczak/kura = 'a cute white chicken bird', kogut = 'a rooster bird' (NIGDY słowo 'chick' - SD rysuje wtedy dziewczynę); postać z opisu zawsze na początku promptu; "
    "KAŻDA linia to osobna, samodzielna scena, która ZAWSZE zaczyna się od głównej postaci (nie pisz linii z samym tłem, światłem ani nastrojem). "
    "Zwróć WYŁĄCZNIE dokładnie {n} linii, bez numerów i komentarzy.\n\nOpis: {text}"
)
IMAGE_PROMPT = (
    "Zamień opis obrazka na prompt do Stable Diffusion 1.5: jedna linia po angielsku, 15-40 słów, słowa kluczowe "
    "oddzielone przecinkami (obiekt, wygląd, otoczenie, światło, styl). "
    "ZASADY: zwierzęta opisuj jako zwierzęta, np. kurczak/kura = 'a cute white chicken bird', kogut = 'a rooster bird' (NIGDY słowo 'chick' - SD rysuje wtedy dziewczynę); postać z opisu zawsze na początku promptu; "
    "NIE dodawaj postaci, ludzi ani zwierząt, których nie ma w opisie. Zwróć tylko prompt.\n\nOpis: {text}"
)


def fix_prompt(line):
    """'chick' to w SD slang na dziewczynę - zamieniamy na ptaka; 'chicken/hen/rooster' doprecyzowujemy."""
    line = re.sub(r"\bchicks?\b", "chicken bird", line, flags=re.I)
    if re.search(r"\b(chicken|hen|rooster)s?\b", line, re.I) and not re.search(r"\bbirds?\b", line, re.I):
        line = re.sub(r"\b(chicken|hen|rooster)(s?)\b", r"\1 bird\2", line, count=1, flags=re.I)
    return line


def is_english_prompt(text):
    """Scena napisana już po angielsku (bez polskich liter i typowych polskich słów) - idzie do SD bez zmian."""
    t = text.lower()
    if re.search(r"[ąćęłńóśźż]", t):
        return False
    words = re.findall(r"[a-z']+", t)
    pl = {"i", "w", "na", "z", "do", "się", "sie", "jest", "kurczak", "kurczaki", "smok", "który", "ktory", "oraz", "po"}
    en = {"the", "a", "an", "with", "of", "in", "on", "and", "at", "into", "through"}
    return len(words) >= 3 and sum(w in en for w in words) > sum(w in pl for w in words)


def clean_lines(text):
    out = []
    for line in text.splitlines():
        line = re.sub(r"^\s*(?:[-*•]|\d+[.)]|scene \d+:?)\s*", "", line.strip(), flags=re.I).strip(' "')
        line = fix_prompt(line)
        if len(line) > 3:
            out.append(line)
    return out


# ---------- rozpoznawanie próśb o obrazek / film w zwykłym czacie ----------
_VERB = (r"(?:narysuj|namaluj|naszkicuj|wygeneruj|generuj|stw[oó]rz|zr[oó]b|zr[oó]bisz|nakr[eę][cć]|poka[zż]|daj|"
         r"narysowa[cć]|namalowa[cć]|wygenerowa[cć]|stworzy[cć]|zrobi[cć]|nakr[eę]ci[cć])")
_ASK = r"^(?:prosz[eę]\s+|czy\s+mo[zż]esz\s+|mo[zż]esz\s+|hej[,!]?\s+)*"
_ME = r"(?:\s+(?:mi|nam|prosz[eę]|szybko|jaki[sś]|jak[aą][sś]|jedn[aą]))*"
_IMG = r"(?:obraz\w*|obrazek\w*|zdj[eę]ci\w*|fotk\w*|rysun\w*|grafik\w*|ilustracj\w*|tapet\w*|portret\w*|plakat\w*|logo)"
_VID = r"(?:film\w*|filmik\w*|animacj\w*|wideo|video|klip\w*)"
_LINK = r"(?:\s+(?:o|na\s+kt[oó]rym|na\s+kt[oó]rej|przedstawiaj[aą]c\w*|kt[oó]ry|kt[oó]ra|gdzie|jak))?"


def detect_media(text):
    """'narysuj kota' -> ('image', 'kota'); 'zrób film o smoku' -> ('video', 'smoku'); inaczej (None, text)."""
    t = text.strip()
    low = t.lower()
    for kind, noun in (("video", _VID), ("image", _IMG)):
        m = re.match(_ASK + _VERB + _ME + r"\s+" +
                     r"(?:\w+\s+){0,2}?" + noun + _LINK + r"[\s:,-]*", low)
        if m and len(t) > m.end():
            return kind, t[m.end():].strip(" .!?")
    m = re.match(_ASK + r"(?:narysuj|namaluj|naszkicuj|narysowa[cć]|namalowa[cć])" + _ME + r"\s+", low)
    if m and len(t) > m.end():
        return "image", t[m.end():].strip(" .!?")
    return None, t


SCENE_SECONDS = FRAMES / BASE_FPS   # jedna scena = 2 s filmu
MAX_SCENES = 6


def parse_seconds(text):
    """'film na 8 sekund' -> 8.0, 'pół minuty' -> 30.0; brak długości -> None."""
    t = text.lower()
    m = re.search(r"(\d+(?:[.,]\d+)?)\s*(?:s|sek\w*|sec\w*|seconds?)\b", t)
    if m:
        return float(m.group(1).replace(",", "."))
    m = re.search(r"(\d+(?:[.,]\d+)?)\s*min\w*", t)
    if m:
        return float(m.group(1).replace(",", ".")) * 60
    if re.search(r"p[oó][lł]\s+minut", t):
        return 30.0
    return None


def scenes_for_seconds(sec):
    return max(1, min(MAX_SCENES, round(sec / SCENE_SECONDS)))


_DUR = re.compile(r"\s*(?:\b(?:na|o\s+d[lł]ugo[sś]ci)\s+)?(?:\d+(?:[.,]\d+)?\s*(?:s|sek\w*|sec\w*|seconds?|min\w*)\b|p[oó][lł]\s+minut\w*)",
                  re.I)


def strip_seconds(text):
    """Usuwa długość filmu z opisu: '6 sekund o smoku' -> 'o smoku'."""
    out = _DUR.sub(" ", text)
    return re.sub(r"\s{2,}", " ", out).strip(" ,.-") or text


def fit_scenes(lines, n):
    """Gemma lubi dopisywać linie z samym tłem/nastrojem ("The coop is filled with...").
    Zamiast je ucinać albo kręcić puste sceny - dołączamy je do sceny przed nimi, tak żeby wyszło n scen."""
    lines = [x for x in lines if x.strip()]
    if len(lines) <= n:
        return lines
    size, extra = divmod(len(lines), n)
    out, i = [], 0
    for k in range(n):
        j = i + size + (1 if k < extra else 0)
        out.append(" ".join(lines[i:j]))
        i = j
    return out


class LivePreview(threading.Thread):
    """Odbiera podglądy z ComfyUI (websocket) - widać każdy krok, jak AI wyłania obrazek z szumu.
    Prosty klient websocket bez dodatkowych bibliotek."""

    def __init__(self, on_image, on_progress=None):
        super().__init__(daemon=True)
        self.on_image, self.on_progress = on_image, on_progress
        self.stop = False
        self.sock = None

    def _recv(self, n):
        buf = b""
        while len(buf) < n:
            chunk = self.sock.recv(n - len(buf))
            if not chunk:
                raise ConnectionError("koniec połączenia")
            buf += chunk
        return buf

    def run(self):
        import base64
        import socket
        import struct
        try:
            self.sock = socket.create_connection(("127.0.0.1", PORT), timeout=5)
            key = base64.b64encode(os.urandom(16)).decode()
            self.sock.sendall((f"GET /ws?clientId=chicken-ai HTTP/1.1\r\nHost: 127.0.0.1:{PORT}\r\n"
                               f"Upgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Key: {key}\r\n"
                               f"Sec-WebSocket-Version: 13\r\n\r\n").encode())
            head = b""
            while b"\r\n\r\n" not in head:
                head += self._recv(1)
            self.sock.settimeout(1.0)
            while not self.stop:
                try:
                    b1, b2 = self._recv(2)
                except socket.timeout:
                    continue
                self.sock.settimeout(10)
                op, n = b1 & 0x0F, b2 & 0x7F
                if n == 126:
                    n = struct.unpack(">H", self._recv(2))[0]
                elif n == 127:
                    n = struct.unpack(">Q", self._recv(8))[0]
                data = self._recv(n)
                self.sock.settimeout(1.0)
                if op == 2 and len(data) > 8 and struct.unpack(">I", data[:4])[0] == 1:
                    self.on_image(data[8:])  # podgląd kroku (JPEG/PNG)
                elif op == 1 and self.on_progress:
                    try:
                        msg = json.loads(data.decode("utf-8"))
                        if msg.get("type") == "progress":
                            self.on_progress(msg["data"]["value"], msg["data"]["max"])
                    except Exception:
                        pass
                elif op == 8:
                    break
        except Exception:
            pass
        finally:
            try:
                self.sock.close()
            except Exception:
                pass

    def close(self):
        self.stop = True
