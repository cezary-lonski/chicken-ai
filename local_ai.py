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
import urllib.request
import urllib.error

DEFAULT_STUDIO = r"D:\ChickenAI-Studio"
PORT = 8188
BASE = f"http://127.0.0.1:{PORT}"
CHECKPOINT = "DreamShaper_8_pruned.safetensors"
MOTION_MODEL = "mm_sd_v15_v2.ckpt"
RIFE_MODEL = "rife47.pth"
FRAMES = 16          # AnimateDiff: 16 klatek = 2 s przy 8 kl./s
BASE_FPS = 8
RIFE_MULT = 3        # 8 kl./s -> 24 kl./s
NEGATIVE = ("worst quality, low quality, blurry, deformed, ugly, bad anatomy, extra limbs, watermark, text, "
            "signature, jpeg artifacts")


class LocalError(Exception):
    pass


class Cancelled(Exception):
    pass


def videos_dir():
    d = os.path.join(os.path.expanduser("~"), "Videos", "ChickenAI")
    os.makedirs(d, exist_ok=True)
    return d


def images_dir():
    d = os.path.join(os.path.expanduser("~"), "Pictures", "ChickenAI")
    os.makedirs(d, exist_ok=True)
    return d


def stamp():
    return datetime.datetime.now().strftime("%Y%m%d_%H%M%S")


def split_parts(text):
    """'scena 1 | scena 2 | scena 3' (albo ';;' / nowe linie) -> lista opisów."""
    parts = [p.strip() for p in re.split(r"\s*(?:\||\n|;;)\s*", text) if p.strip()]
    return parts[:6]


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

    def step_progress(self):
        """Ostatni pasek postępu (np. '12/20') z dziennika ComfyUI."""
        try:
            with open(self.log_path, "rb") as f:
                f.seek(0, 2)
                f.seek(max(0, f.tell() - 4000))
                tail = f.read().decode("utf-8", "replace")
            m = re.findall(r"(\d+)/(\d+) \[", tail)
            if m:
                a, b = m[-1]
                return int(a), int(b)
        except Exception:
            pass
        return None

    # ---------- zlecenia ----------
    def run(self, workflow, cancel=None, tick=None, timeout=3600):
        body = json.dumps({"prompt": workflow, "client_id": "chicken-ai"}).encode("utf-8")
        req = urllib.request.Request(BASE + "/prompt", data=body, headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                pid = json.loads(r.read().decode("utf-8"))["prompt_id"]
        except urllib.error.HTTPError as e:
            detail = e.read().decode("utf-8", "replace")[:600]
            raise LocalError(f"ComfyUI odrzuciło zlecenie: {detail}")
        t0 = time.time()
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
                    for im in out.get("images", []):
                        files.append(os.path.join(self.comfy, im.get("type", "output"), im.get("subfolder", ""),
                                                  im["filename"]))
                return files
            if tick:
                tick(self.step_progress())
            time.sleep(1)


# ---------- przepływy (workflow API ComfyUI) ----------
def wf_image(prompt, seed, width=512, height=512, steps=25, prefix="chicken_img"):
    return {
        "1": {"class_type": "CheckpointLoaderSimple", "inputs": {"ckpt_name": CHECKPOINT}},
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


def wf_clip(prompt, seed, rife, width=512, height=512, steps=20, prefix="chicken_clip"):
    wf = {
        "1": {"class_type": "CheckpointLoaderSimple", "inputs": {"ckpt_name": CHECKPOINT}},
        "2": {"class_type": "ADE_AnimateDiffLoaderGen1", "inputs": {
            "model": ["1", 0], "model_name": MOTION_MODEL, "beta_schedule": "sqrt_linear (AnimateDiff)"}},
        "3": {"class_type": "CLIPTextEncode", "inputs": {"text": prompt, "clip": ["1", 1]}},
        "4": {"class_type": "CLIPTextEncode", "inputs": {"text": NEGATIVE, "clip": ["1", 1]}},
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


STYLE = "masterpiece, best quality, highly detailed, cinematic lighting"


def make_local_image(studio, prompt, cancel=None, status=None):
    studio.ensure_running(cancel, status)
    if status:
        status("Rysuję lokalnie (Stable Diffusion)...")
    seed = random.randint(1, 2 ** 31)

    def tick(p):
        if p and status:
            status(f"Rysuję lokalnie... krok {p[0]}/{p[1]}")
    files = studio.run(wf_image(f"{prompt}, {STYLE}", seed), cancel, tick)
    if not files:
        raise LocalError("ComfyUI nie zwróciło obrazka.")
    dst = os.path.join(images_dir(), f"chicken_local_{stamp()}.png")
    with open(files[0], "rb") as a, open(dst, "wb") as b:
        b.write(a.read())
    return dst


def make_local_film(studio, scenes, cancel=None, status=None):
    """scenes: lista angielskich opisów. Zwraca (ścieżka_mp4, ścieżka_miniatury)."""
    studio.ensure_running(cancel, status)
    rife = studio.has_node("RIFE VFI")
    seed = random.randint(1, 2 ** 31)  # ten sam seed we wszystkich częściach = spójniejszy wygląd
    run_id = stamp()
    all_frames = []
    n = len(scenes)
    for i, scene in enumerate(scenes, 1):
        t0 = time.time()

        def tick(p, i=i, t0=t0):
            if status:
                s = f" · krok {p[0]}/{p[1]}" if p else ""
                status(f"Film: część {i}/{n}{s} · {int(time.time() - t0)} s")
        tick(None)
        files = studio.run(wf_clip(f"{scene}, {STYLE}", seed, rife, prefix=f"chicken_film_{run_id}_{i}"), cancel, tick)
        if not files:
            raise LocalError(f"Część {i} nie zwróciła klatek.")
        all_frames += sorted(files)
    if status:
        status("Film: sklejam części...")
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
    "te same postacie opisuj w każdej scenie tymi samymi słowami (spójny wygląd). "
    "Zwróć WYŁĄCZNIE sceny, każdą w osobnej linii, bez numerów i komentarzy.\n\nOpis: {text}"
)
IMAGE_PROMPT = (
    "Zamień opis obrazka na prompt do Stable Diffusion 1.5: jedna linia po angielsku, 15-40 słów, słowa kluczowe "
    "oddzielone przecinkami (obiekt, wygląd, otoczenie, światło, styl). Zwróć tylko prompt.\n\nOpis: {text}"
)


def clean_lines(text):
    out = []
    for line in text.splitlines():
        line = re.sub(r"^\s*(?:[-*•]|\d+[.)]|scene \d+:?)\s*", "", line.strip(), flags=re.I).strip(' "')
        if len(line) > 3:
            out.append(line)
    return out
