# Chicken AI - (c) 2026 Cezary Lonski - github.com/cezary-lonski/chicken-ai
# Wszelkie prawa zastrzezone (patrz LICENSE). Zakaz kopiowania/rebrandingu bez zgody autora.
"""Lokalne obrazki i filmy przez ComfyUI (Stable Diffusion 1.5 + AnimateDiff + RIFE).

Wszystko działa na karcie graficznej tego komputera, bez kluczy API. ComfyUI z modelami siedzi
w folderze "studio" (domyślnie D:\\ChickenAI-Studio); Chicken AI sam uruchamia jego serwer w tle
i wysyła mu zlecenia przez lokalne API (http://127.0.0.1:8188).
"""
import os
import re
import sys
import json
import glob
import shutil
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
    # studia jeszcze nie ma: zapisany folder bierzemy tylko, jeśli jego dysk istnieje (stare ustawienia z innego
    # komputera, np. D:\ChickenAI-Studio, kończyły się błędem przy tworzeniu folderów i nieotwierającymi się zakładkami)
    drive = os.path.splitdrive(preferred or "")[0]
    if preferred and (not drive or os.path.isdir(drive + "\\")):
        return preferred
    return DEFAULT_STUDIO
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
            "signature, jpeg artifacts, flamingo, stork, heron, wading bird, long legs, red legs, pheasant, "
            "spotted feathers, hybrid creature, chimera, merged animals, mixed creatures, "
            "bird with bat wings, dragon head on bird")


class LocalError(Exception):
    pass


class Cancelled(Exception):
    pass


MEDIA_DIR = None  # podręczny folder aplikacji (ustawia okno: <studio>/media); użytkownik pobiera pliki przyciskiem


def media_dir(sub):
    d = os.path.join(MEDIA_DIR or os.path.join(DEFAULT_STUDIO, "media"), sub)
    try:
        os.makedirs(d, exist_ok=True)
    except OSError:  # dysk studia nie istnieje albo brak praw - pliki lądują w danych aplikacji
        d = os.path.join(os.environ.get("APPDATA") or os.path.expanduser("~"), "ChickenAI", "media", sub)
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

    # ---------- instalacja studia ----------
    def install_script(self):
        """install-studio.ps1 leży obok ChickenAI.exe (instalator go tam kładzie) albo obok kodu źródłowego."""
        base = os.path.dirname(sys.executable) if getattr(sys, "frozen", False) else os.path.dirname(os.path.abspath(__file__))
        p = os.path.join(base, "install-studio.ps1")
        return p if os.path.exists(p) else None

    def start_install(self, video=False):
        """Otwiera okno konsoli z instalatorem studia (ComfyUI, modele). None, jeśli brak skryptu."""
        script = self.install_script()
        if not script:
            return None
        cmd = ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", script,
               "-StudioDir", self.dir, "-Pause"]
        if video:
            cmd.append("-Video")
        return subprocess.Popen(cmd, creationflags=getattr(subprocess, "CREATE_NEW_CONSOLE", 0))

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
            raise LocalError("Lokalne studio nie jest zainstalowane w " + self.dir + ". Brakuje: " + ", ".join(miss) +
                             ". Wejdź w zakładkę Studio i kliknij „Zainstaluj studio”.")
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
    def ipa_ready(self):
        m = os.path.join(self.comfy, "models")
        return (os.path.isdir(os.path.join(self.comfy, "custom_nodes", "ComfyUI_IPAdapter_plus")) and
                os.path.exists(os.path.join(m, "ipadapter", "ip-adapter_sd15.safetensors")) and
                os.path.exists(os.path.join(m, "clip_vision", "CLIP-ViT-H-14-laion2B-s32B-b79K.safetensors")))

    def prepare_hen_ref(self, workflow):
        """Zdjęcie wzorcowe kury trafia do ComfyUI; gdy IP-Adapter nie jest zainstalowany, pomijamy wzorzec."""
        if "ipa_img" not in workflow:
            return
        src = hen_ref_path()
        if src and self.ipa_ready():
            dst_dir = os.path.join(self.comfy, "input")
            os.makedirs(dst_dir, exist_ok=True)
            shutil.copy(src, os.path.join(dst_dir, HEN_REF))
        else:
            strip_hen_ref(workflow)

    def run(self, workflow, cancel=None, tick=None, timeout=3600, preview=None):
        self.prepare_hen_ref(workflow)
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
                    for im in out.get("images", []) + out.get("audio", []) + out.get("3d", []):  # + modele 3D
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


# ---------- wzorzec kury (IP-Adapter): kurczak ma wyglądać jak na zdjęciu kura_wzorzec.jpg ----------
HEN_REF = "kura_wzorzec.jpg"
HEN_WEIGHT = 0.55
HEN_RE = re.compile(r"\b(chicken|hen|rooster|cockerel)s?\b", re.I)


def hen_ref_path():
    for d in (getattr(sys, "_MEIPASS", None), os.path.dirname(os.path.abspath(__file__)),
              os.path.dirname(os.path.abspath(sys.argv[0] or "."))):
        if d and os.path.exists(os.path.join(d, HEN_REF)):
            return os.path.join(d, HEN_REF)
    return None


def add_hen_ref(wf, prompt, weight=None):
    """Gdy w opisie jest kurczak: model dostaje zdjęcie wzorcowe (IP-Adapter), więc rysuje TĘ kurę."""
    if not HEN_RE.search(prompt or ""):
        return wf
    for k, n in wf.items():
        if n["inputs"].get("model") == ["1", 0]:
            n["inputs"]["model"] = ["ipa", 0]
    wf["ipa_img"] = {"class_type": "LoadImage", "inputs": {"image": HEN_REF}}
    wf["ipa_ld"] = {"class_type": "IPAdapterUnifiedLoader", "inputs": {
        "model": ["1", 0], "preset": "STANDARD (medium strength)"}}
    wf["ipa"] = {"class_type": "IPAdapter", "inputs": {
        "model": ["ipa_ld", 0], "ipadapter": ["ipa_ld", 1], "image": ["ipa_img", 0],
        "weight": HEN_WEIGHT if weight is None else weight, "weight_type": "standard", "combine_embeds": "concat",
        "start_at": 0.0, "end_at": 1.0, "embeds_scaling": "V only"}}
    return wf


def strip_hen_ref(wf):
    for k in ("ipa_img", "ipa_ld", "ipa"):
        wf.pop(k, None)
    for n in wf.values():
        if n["inputs"].get("model") == ["ipa", 0]:
            n["inputs"]["model"] = ["1", 0]


# ---------- przepływy (workflow API ComfyUI) ----------
def wf_image(prompt, seed, width=None, height=None, steps=25, prefix="chicken_img"):
    width = width or (1024 if IMAGE_XL else 512)
    height = height or (1024 if IMAGE_XL else 512)
    return add_hen_ref({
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
    }, prompt)


FILM_LIVE = {"img": None, "n": 0, "text": ""}  # podgląd na żywo: jak AI tworzy bieżącą scenę filmu (Studio -> Film)


def split_negative(prompt):
    """SD nie rozumie przeczeń: 'no chickens' w opisie dorysowałoby kurczaki. Przenosimy je do negatywnego promptu."""
    neg = []

    def take(m):
        neg.append(m.group(1).strip())
        return ""
    pos = re.sub(r",?\s*\b(?:no|without)\s+([a-z][a-z \-]*?)\s*(?=,|$)", take, prompt, flags=re.I)
    return pos.strip(" ,"), ", ".join(neg)


def wf_clip(prompt, seed, rife, width=512, height=512, steps=20, prefix="chicken_clip", camera=None):
    """AnimateDiff. camera = (plik motion LoRA, siła) - ruch kamery: zoom, przesuw, pochylenie."""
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
    if camera:
        wf["2a"] = {"class_type": "ADE_AnimateDiffLoRALoader", "inputs": {"name": camera[0], "strength": camera[1]}}
        wf["2"]["inputs"]["motion_lora"] = ["2a", 0]
    frames = ["7", 0]
    if rife:
        wf["8"] = {"class_type": "RIFE VFI", "inputs": {
            "frames": ["7", 0], "ckpt_name": RIFE_MODEL, "clear_cache_after_n_frames": 10, "multiplier": RIFE_MULT,
            "fast_mode": True, "ensemble": True, "scale_factor": 1.0,
            "dtype": "float32", "torch_compile": False, "batch_size": 1}}  # GTX 10xx: fp16 jest wolne
        frames = ["8", 0]
    wf["9"] = {"class_type": "SaveImage", "inputs": {"images": frames, "filename_prefix": prefix}}
    return add_hen_ref(wf, prompt)


IMG_STEPS = 25
CLIP_STEPS = 20


# ---------- silniki filmu: AnimateDiff, LTX-Video, Wan ----------
VIDEO_BACKEND = "auto"   # auto | animatediff | ltx | wan (ustawia aplikacja z ustawień)
ACTIVE_BACKEND = "animatediff"
CROSSFADE = 0.5          # płynne przejścia między scenami (s); 0 = twarde cięcia
SHARPEN = True           # każda scena: powiększenie (lanczos) + wyostrzenie przy sklejaniu

LTX_CKPT = "ltxv-2b-0.9.8-distilled-fp8.safetensors"
LTX_TEXT = "t5xxl_fp8_e4m3fn.safetensors"
WAN_UNET = "wan2.1_t2v_1.3B_fp16.safetensors"
WAN_TEXT = "umt5_xxl_fp8_e4m3fn_scaled.safetensors"
WAN_VAE = "wan_2.1_vae.safetensors"

STYLE_VIDEO = "cinematic lighting, smooth natural motion, highly detailed"
NEGATIVE_VIDEO = ("worst quality, inconsistent motion, blurry, jittery, distorted, deformed, watermark, text, "
                  "subtitles, static, still image")

# frames = klatek na scenę z modelu, fps = ich tempo, mult = mnożnik RIFE, size = rozdzielczość, scale = powiększenie
BACKENDS = {
    "animatediff": {"name": "AnimateDiff v2 (SD 1.5)", "frames": 16, "fps": 8, "mult": 3, "size": (512, 512),
                    "scale": 2.0, "steps": CLIP_STEPS},
    "ltx": {"name": "LTX-Video 2B distilled", "frames": 121, "fps": 24, "mult": 1, "size": (768, 512),
            "scale": 1.5, "steps": 8, "timing": {"clip_step": 6.0, "clip_over": 70.0, "start": 40.0}},
    "wan": {"name": "Wan 2.1 1.3B", "frames": 81, "fps": 16, "mult": 2, "size": (832, 480),
            "scale": 1.5, "steps": 20, "timing": {"clip_step": 22.0, "clip_over": 90.0, "start": 40.0}},
}


def backend_files(studio, be):
    """Pliki modeli potrzebne silnikowi (AnimateDiff ma swoje w Studio.missing())."""
    m = os.path.join(studio.comfy, "models")
    if be == "ltx":
        return {"model LTX-Video": os.path.join(m, "checkpoints", LTX_CKPT),
                "enkoder tekstu T5": os.path.join(m, "text_encoders", LTX_TEXT)}
    if be == "wan":
        return {"model Wan 2.1 1.3B": os.path.join(m, "diffusion_models", WAN_UNET),
                "enkoder tekstu UMT5": os.path.join(m, "text_encoders", WAN_TEXT),
                "VAE Wan": os.path.join(m, "vae", WAN_VAE)}
    return {}


def backend_missing(studio, be):
    return [k for k, p in backend_files(studio, be).items() if not os.path.exists(p)]


def backend_ready(studio, be):
    return be == "animatediff" or (be in BACKENDS and not backend_missing(studio, be))


def pick_backend(studio, want=None):
    """Wybrany silnik, a gdy jego modeli brak (albo 'auto') - najlepszy gotowy: LTX, inaczej AnimateDiff."""
    want = want or VIDEO_BACKEND
    if want in BACKENDS and backend_ready(studio, want):
        return want
    if want == "auto" and backend_ready(studio, "ltx"):
        return "ltx"
    return "animatediff"


def refresh_backend(studio):
    """Ustawia aktywny silnik i długość jednej sceny (AnimateDiff 2 s, LTX i Wan ok. 5 s)."""
    global ACTIVE_BACKEND, SCENE_SECONDS
    ACTIVE_BACKEND = pick_backend(studio)
    B = BACKENDS[ACTIVE_BACKEND]
    SCENE_SECONDS = B["frames"] / B["fps"]
    return ACTIVE_BACKEND


def _mult(B, rife):
    return B["mult"] if rife else 1


def need_frames(B, rife):
    """Ile klatek (PNG) ma kompletna scena po RIFE."""
    m = _mult(B, rife)
    return (B["frames"] - 1) * m + 1 if m > 1 else B["frames"]


def scene_fps(B, rife):
    return B["fps"] * _mult(B, rife)


# --- ruch kamery w AnimateDiff (motion LoRA v2 autorów AnimateDiff) ---
CAMERA_LORAS = {"zoomin": "v2_lora_ZoomIn.ckpt", "zoomout": "v2_lora_ZoomOut.ckpt",
                "panleft": "v2_lora_PanLeft.ckpt", "panright": "v2_lora_PanRight.ckpt",
                "tiltup": "v2_lora_TiltUp.ckpt", "tiltdown": "v2_lora_TiltDown.ckpt"}
CAMERA_STRENGTH = 0.8
_CAMERA_RULES = [(k, re.compile(p, re.I)) for k, p in (
    ("zoomout", r"zoom(?:ing)? out|pull(?:s|ing)? back|pulled back"),
    ("tiltup", r"tilt\w* up|looking up|camera (?:rising|rises|climbing)|rising|climbing"),
    ("tiltdown", r"tilt\w* down|looking down|descend\w*"),
    ("panleft", r"pan\w* left|track\w* left"),
    ("panright", r"pan\w* right|track\w* right|slow pan|panning|orbit\w*"),
    ("zoomin", r"zoom(?:ing)? in|push\w* (?:in|through|forward)|dolly|approach\w*|"
               r"(?:glid|mov|rush|walk|creep|track)\w* (?:fast )?(?:forward|along|down|through|toward)|flyover|fly[- ]?through|drone"),
)]


def camera_lora(scene):
    """Klucz ruchu kamery rozpoznany w opisie sceny (po angielsku) albo None."""
    for key, rx in _CAMERA_RULES:
        if rx.search(scene):
            return key
    return None


def camera_for(studio, scene):
    """(plik LoRA, siła) dla sceny, jeśli LoRA jest pobrana w studiu; inaczej None."""
    name = CAMERA_LORAS.get(camera_lora(scene))
    if name and os.path.exists(os.path.join(studio.comfy, "models", "animatediff_motion_lora", name)):
        return (name, CAMERA_STRENGTH)
    return None


def _rife_node(src, mult):
    return {"class_type": "RIFE VFI", "inputs": {
        "frames": src, "ckpt_name": RIFE_MODEL, "clear_cache_after_n_frames": 10, "multiplier": mult,
        "fast_mode": True, "ensemble": True, "scale_factor": 1.0,
        "dtype": "float32", "torch_compile": False, "batch_size": 1}}


def wf_ltx(prompt, seed, width=768, height=512, frames=121, steps=8, prefix="chicken_clip"):
    """LTX-Video 2B distilled (natywne węzły ComfyUI): 5 s, 24 kl./s, bez RIFE. frames = 8n+1."""
    return {
        "1": {"class_type": "CheckpointLoaderSimple", "inputs": {"ckpt_name": LTX_CKPT}},
        "2": {"class_type": "CLIPLoader", "inputs": {"clip_name": LTX_TEXT, "type": "ltxv"}},
        "3": {"class_type": "CLIPTextEncode", "inputs": {"text": prompt, "clip": ["2", 0]}},
        "4": {"class_type": "CLIPTextEncode", "inputs": {"text": NEGATIVE_VIDEO, "clip": ["2", 0]}},
        "5": {"class_type": "LTXVConditioning", "inputs": {"positive": ["3", 0], "negative": ["4", 0],
                                                           "frame_rate": 24.0}},
        "6": {"class_type": "EmptyLTXVLatentVideo", "inputs": {"width": width, "height": height, "length": frames,
                                                               "batch_size": 1}},
        "7": {"class_type": "KSampler", "inputs": {
            "model": ["1", 0], "positive": ["5", 0], "negative": ["5", 1], "latent_image": ["6", 0], "seed": seed,
            "steps": steps, "cfg": 1.0, "sampler_name": "euler", "scheduler": "simple", "denoise": 1.0}},
        "8": {"class_type": "VAEDecode", "inputs": {"samples": ["7", 0], "vae": ["1", 2]}},
        "9": {"class_type": "SaveImage", "inputs": {"images": ["8", 0], "filename_prefix": prefix}},
    }


def wf_wan(prompt, seed, rife, width=832, height=480, frames=81, steps=20, prefix="chicken_clip"):
    """Wan 2.1 T2V 1.3B: spójniejszy ruch niż AnimateDiff, 5 s w 16 kl./s (RIFE podwaja do 32)."""
    wf = {
        "1": {"class_type": "UNETLoader", "inputs": {"unet_name": WAN_UNET, "weight_dtype": "default"}},
        "2": {"class_type": "CLIPLoader", "inputs": {"clip_name": WAN_TEXT, "type": "wan"}},
        "3": {"class_type": "VAELoader", "inputs": {"vae_name": WAN_VAE}},
        "4": {"class_type": "ModelSamplingSD3", "inputs": {"model": ["1", 0], "shift": 8.0}},
        "5": {"class_type": "CLIPTextEncode", "inputs": {"text": prompt, "clip": ["2", 0]}},
        "6": {"class_type": "CLIPTextEncode", "inputs": {"text": NEGATIVE_VIDEO, "clip": ["2", 0]}},
        "7": {"class_type": "EmptyHunyuanLatentVideo", "inputs": {"width": width, "height": height, "length": frames,
                                                                  "batch_size": 1}},
        "8": {"class_type": "KSampler", "inputs": {
            "model": ["4", 0], "positive": ["5", 0], "negative": ["6", 0], "latent_image": ["7", 0], "seed": seed,
            "steps": steps, "cfg": 6.0, "sampler_name": "uni_pc", "scheduler": "simple", "denoise": 1.0}},
        "9": {"class_type": "VAEDecode", "inputs": {"samples": ["8", 0], "vae": ["3", 0]}},
    }
    out = ["9", 0]
    if rife:
        wf["10"] = _rife_node(out, BACKENDS["wan"]["mult"])
        out = ["10", 0]
    wf["11"] = {"class_type": "SaveImage", "inputs": {"images": out, "filename_prefix": prefix}}
    return wf


def clip_workflow(studio, be, scene, seed, rife, prefix):
    """Zlecenie ComfyUI dla jednej sceny wybranym silnikiem."""
    B = BACKENDS[be]
    if be == "ltx":
        return wf_ltx(f"{scene}, {STYLE_VIDEO}", seed, B["size"][0], B["size"][1], B["frames"], B["steps"], prefix)
    if be == "wan":
        return wf_wan(f"{scene}, {STYLE_VIDEO}", seed, rife, B["size"][0], B["size"][1], B["frames"], B["steps"], prefix)
    return wf_clip(f"{scene}, {STYLE}", seed, rife, steps=CLIP_STEPS, prefix=prefix, camera=camera_for(studio, scene))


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

    def __init__(self, studio, kind, parts=1, status=None, with_llm=True, backend=None):
        self.studio, self.kind, self.parts, self.status = studio, kind, parts, status
        self.with_llm = with_llm
        self.set_backend(backend or ACTIVE_BACKEND)
        self.need_start = not studio.alive()
        self.cur, self.cur_t = None, time.time()
        self.step = None        # (a, b) z paska postępu
        self.step1_t = None     # kiedy pojawił się krok 1 (od niego liczymy tempo)
        self.measured = {}
        self.queued = False

    def set_backend(self, be):
        """Silnik filmu wyznacza liczbę kroków (do paska postępu) i zapamiętane czasy (osobno dla każdego)."""
        if be not in BACKENDS:
            be = "animatediff"
        B = BACKENDS[be]
        self.backend, self.clip_steps = be, B["steps"]
        self.path = os.path.join(self.studio.dir, "timings.json" if be == "animatediff" else f"timings_{be}.json")
        self.T = dict(self.DEFAULTS)
        self.T.update(B.get("timing", {}))
        try:
            with open(self.path, "r", encoding="utf-8") as f:
                self.T.update({k: float(v) for k, v in json.load(f).items() if k in self.DEFAULTS})
        except Exception:
            pass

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
                ph.append((f"part{i}", self.clip_steps * self.T["clip_step"] + self.T["clip_over"]))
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
        steps = IMG_STEPS if self.kind == "image" else self.clip_steps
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
            key, n = ("clip", self.clip_steps) if phase.startswith("part") else ("img", IMG_STEPS)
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


def upload_input_image(studio, src_path, prefix="chicken_upload"):
    """Kopiuje dowolny obraz do ComfyUI/input pod unikalną nazwą - tak ComfyUI dostaje obraz wejściowy
    (obraz->obraz, obraz->film, obraz->model 3D). Zwraca samą nazwę pliku (do wpisania w LoadImage)."""
    inp = os.path.join(studio.comfy, "input")
    os.makedirs(inp, exist_ok=True)
    from PIL import Image
    name = f"{prefix}_{stamp()}.png"
    Image.open(src_path).convert("RGB").save(os.path.join(inp, name))
    return name


# ---------------------------------------------------------------- obraz -> obraz (img2img)
def wf_image_edit(prompt, seed, image_name, denoise=0.6, steps=25, prefix="chicken_edit"):
    """Wgrany obraz + opis -> nowy obraz: KSampler startuje z obrazu (nie z szumu); denoise steruje jak bardzo
    AI go zmienia (0.15-0.35 = drobna korekta/styl, 0.5-0.7 = spora przeróbka, blisko 1.0 = prawie nowy obraz)."""
    return add_hen_ref({
        "1": {"class_type": "CheckpointLoaderSimple", "inputs": {"ckpt_name": IMAGE_CKPT}},
        "2": {"class_type": "CLIPTextEncode", "inputs": {"text": prompt, "clip": ["1", 1]}},
        "3": {"class_type": "CLIPTextEncode", "inputs": {"text": NEGATIVE, "clip": ["1", 1]}},
        "4": {"class_type": "LoadImage", "inputs": {"image": image_name}},
        "5": {"class_type": "VAEEncode", "inputs": {"pixels": ["4", 0], "vae": ["1", 2]}},
        "6": {"class_type": "KSampler", "inputs": {
            "model": ["1", 0], "positive": ["2", 0], "negative": ["3", 0], "latent_image": ["5", 0],
            "seed": seed, "steps": steps, "cfg": 7.0, "sampler_name": "dpmpp_2m", "scheduler": "karras",
            "denoise": denoise}},
        "7": {"class_type": "VAEDecode", "inputs": {"samples": ["6", 0], "vae": ["1", 2]}},
        "8": {"class_type": "SaveImage", "inputs": {"images": ["7", 0], "filename_prefix": prefix}},
    }, prompt)


def make_local_image_edit(studio, src_image, prompt, denoise=0.6, cancel=None, status=None, job=None, preview=None):
    """Obraz z dysku + opis zmiany -> nowy obraz (img2img). src_image: ścieżka do pliku użytkownika.
    preview: np. "latent2rgb" - dla podglądu na żywo w Studiu (LivePreview po stronie wołającego)."""
    job = job or Job(studio, "image", status=status, with_llm=False)
    job.enter("start")
    studio.ensure_running(cancel)
    name = upload_input_image(studio, src_image)
    job.enter("draw")
    seed = random.randint(1, 2 ** 31)
    files = studio.run(wf_image_edit(f"{prompt}, {STYLE}", seed, name, denoise=denoise, steps=IMG_STEPS), cancel,
                       job.tick, preview=preview)
    job.finish()
    if not files:
        raise LocalError("ComfyUI nie zwróciło obrazka.")
    dst = os.path.join(images_dir(), f"chicken_edit_{stamp()}.png")
    with open(files[0], "rb") as a, open(dst, "wb") as b:
        b.write(a.read())
    return dst


# ---------------------------------------------------------------- obraz -> film (image-to-video)
def wf_clip_i2v(prompt, seed, image_name, rife, width=512, height=512, steps=20, denoise=0.75,
                prefix="chicken_i2v"):
    """AnimateDiff zaczyna od wgranego obrazu (nie od czystego szumu): pierwsza klatka zostaje bliska
    obrazowi, kolejne AI dośpiewuje jako ruch. denoise nizej = wierniej trzyma się obrazu, mniej ruchu."""
    prompt, extra_neg = split_negative(prompt)
    wf = {
        "1": {"class_type": "CheckpointLoaderSimple", "inputs": {"ckpt_name": CHECKPOINT}},
        "2": {"class_type": "ADE_AnimateDiffLoaderGen1", "inputs": {
            "model": ["1", 0], "model_name": MOTION_MODEL, "beta_schedule": "sqrt_linear (AnimateDiff)"}},
        "3": {"class_type": "CLIPTextEncode", "inputs": {"text": prompt, "clip": ["1", 1]}},
        "4": {"class_type": "CLIPTextEncode", "inputs": {"text": NEGATIVE + (", " + extra_neg if extra_neg else ""),
                                                         "clip": ["1", 1]}},
        "4i": {"class_type": "LoadImage", "inputs": {"image": image_name}},
        "4r": {"class_type": "ImageScale", "inputs": {"image": ["4i", 0], "width": width, "height": height,
                                                       "upscale_method": "lanczos", "crop": "center"}},
        "4e": {"class_type": "VAEEncode", "inputs": {"pixels": ["4r", 0], "vae": ["1", 2]}},
        "5": {"class_type": "RepeatLatentBatch", "inputs": {"samples": ["4e", 0], "amount": FRAMES}},
        "6": {"class_type": "KSampler", "inputs": {
            "model": ["2", 0], "positive": ["3", 0], "negative": ["4", 0], "latent_image": ["5", 0],
            "seed": seed, "steps": steps, "cfg": 7.5, "sampler_name": "euler_ancestral", "scheduler": "normal",
            "denoise": denoise}},
        "7": {"class_type": "VAEDecode", "inputs": {"samples": ["6", 0], "vae": ["1", 2]}},
    }
    frames = ["7", 0]
    if rife:
        wf["8"] = {"class_type": "RIFE VFI", "inputs": {
            "frames": ["7", 0], "ckpt_name": RIFE_MODEL, "clear_cache_after_n_frames": 10, "multiplier": RIFE_MULT,
            "fast_mode": True, "ensemble": True, "scale_factor": 1.0,
            "dtype": "float32", "torch_compile": False, "batch_size": 1}}
        frames = ["8", 0]
    wf["9"] = {"class_type": "SaveImage", "inputs": {"images": frames, "filename_prefix": prefix}}
    return wf


def make_local_video_from_image(studio, src_image, prompt, seconds=2.0, denoise=0.75, cancel=None, status=None,
                                job=None):
    """Jeden obraz + krótki opis ruchu -> krótki film (AnimateDiff, bez pobierania dodatkowych modeli).
    Dłuższy niz jedna scena (2 s) film z obrazu robi kolejne sceny tym samym obrazem jako punktem startu."""
    n = max(1, round(seconds / SCENE_SECONDS))
    job = job or Job(studio, "film", parts=n, status=status, with_llm=False)
    studio.ensure_running(cancel)
    name = upload_input_image(studio, src_image)
    seed = random.randint(1, 2 ** 31)
    all_frames = []
    for i in range(n):
        job.enter(f"part{i + 1}")
        files = studio.run(wf_clip_i2v(f"{prompt}, {STYLE}", seed, name, True, denoise=denoise), cancel, job.tick)
        if not files:
            raise LocalError("ComfyUI nie zwróciło klatek.")
        all_frames += sorted(files)
    job.enter("join")
    run_id = stamp()
    out, thumb = join_frames(studio, all_frames, run_id, True)
    job.finish()
    return out, thumb


# ---------------------------------------------------------------- tekst/obraz -> model 3D (Hunyuan3D 2.0)
HUNYUAN3D_CKPT = "hunyuan3d-dit-v2_fp16.safetensors"
HUNYUAN3D_URL = ("https://huggingface.co/Comfy-Org/hunyuan3D_2.0_repackaged/resolve/main/split_files/"
                 "hunyuan3d-dit-v2_fp16.safetensors")


def hunyuan3d_ready(studio):
    return os.path.exists(os.path.join(studio.comfy, "models", "checkpoints", HUNYUAN3D_CKPT))


BG_REMOVAL_CKPT = "birefnet.safetensors"
BG_REMOVAL_URL = "https://huggingface.co/Comfy-Org/BiRefNet/resolve/main/background_removal/birefnet.safetensors"


def bg_removal_ready(studio):
    return os.path.exists(os.path.join(studio.comfy, "models", "background_removal", BG_REMOVAL_CKPT))


def wf_mesh(image_name, seed, steps=20, cfg=8.0, resolution=1536, prefix="chicken_mesh", remove_bg=True):
    """Obraz -> model 3D (siatka .glb). Oficjalny pipeline Hunyuan3D 2.0 (Comfy-Org): checkpoint daje model,
    enkoder CLIP wizyjny i VAE naraz. resolution steruje gęstością siatki (3072 = domyślna jakość producenta,
    ale ciężka na 6 GB - tu domyślnie niżej, dla pewności że się zmieści). Hunyuan3D jest trenowany na
    izolowanych obiektach (bez tła) - bez usunięcia tła model robi płaski "obrazek na płycie" zamiast bryły,
    więc jeśli model BiRefNet jest pobrany, najpierw czyścimy tło (biały background) przed enkodowaniem."""
    g = {
        "1": {"class_type": "ImageOnlyCheckpointLoader", "inputs": {"ckpt_name": HUNYUAN3D_CKPT}},
        "2": {"class_type": "ModelSamplingAuraFlow", "inputs": {"model": ["1", 0], "shift": 1.0}},
        "3": {"class_type": "LoadImage", "inputs": {"image": image_name}},
    }
    img_src = ["3", 0]
    if remove_bg:
        g["20"] = {"class_type": "LoadBackgroundRemovalModel", "inputs": {"bg_removal_name": BG_REMOVAL_CKPT}}
        g["21"] = {"class_type": "RemoveBackground", "inputs": {"bg_removal_model": ["20", 0], "image": ["3", 0],
                                                                 "resolution": 1024}}
        g["24"] = {"class_type": "GetImageSize", "inputs": {"image": ["3", 0]}}
        g["23"] = {"class_type": "EmptyImage", "inputs": {"width": ["24", 0], "height": ["24", 1],
                                                           "batch_size": 1, "color": 16777215}}
        g["22"] = {"class_type": "ImageCompositeMasked", "inputs": {
            "destination": ["23", 0], "source": ["3", 0], "mask": ["21", 0],
            "x": 0, "y": 0, "resize_source": False}}
        img_src = ["22", 0]
    g.update({
        "4": {"class_type": "CLIPVisionEncode", "inputs": {"clip_vision": ["1", 1], "image": img_src,
                                                            "crop": "center"}},
        "5": {"class_type": "Hunyuan3Dv2Conditioning", "inputs": {"clip_vision_output": ["4", 0]}},
        "6": {"class_type": "EmptyLatentHunyuan3Dv2", "inputs": {"resolution": resolution, "batch_size": 1}},
        "7": {"class_type": "KSampler", "inputs": {
            "model": ["2", 0], "positive": ["5", 0], "negative": ["5", 1], "latent_image": ["6", 0],
            "seed": seed, "steps": steps, "cfg": cfg, "sampler_name": "euler", "scheduler": "normal",
            "denoise": 1.0}},
        "8": {"class_type": "VAEDecodeHunyuan3D", "inputs": {"samples": ["7", 0], "vae": ["1", 2],
                                                             "num_chunks": 8000, "octree_resolution": 256}},
        "9": {"class_type": "VoxelToMesh", "inputs": {"voxel": ["8", 0], "algorithm": "surface net",
                                                       "threshold": 0.6}},
        "10": {"class_type": "SaveGLB", "inputs": {"mesh": ["9", 0], "filename_prefix": prefix}},
    })
    return g


def make_local_mesh(studio, src_image, cancel=None, status=None, job=None, resolution=1536):
    """Obraz (z dysku albo dopiero co wygenerowany z tekstu) -> model 3D .glb. Model Hunyuan3D-2 (4,6 GB) trzeba
    pobrać raz (zakładka Model 3D w Studiu). Ciężkie zadanie: na 6 GB VRAM liczy się długo (kilkanaście minut+)."""
    if not hunyuan3d_ready(studio):
        raise LocalError("Model Hunyuan3D 2.0 nie jest pobrany - pobierz go raz w zakładce Model 3D (4,6 GB).")
    job = job or Job(studio, "image", status=status, with_llm=False)
    job.enter("start")
    studio.ensure_running(cancel)
    name = upload_input_image(studio, src_image, prefix="chicken_mesh_src")
    job.enter("draw")
    if status:
        status("🧊 AI buduje siatkę 3D (pierwszy raz ładuje 4,6 GB do pamięci)...")
    seed = random.randint(1, 2 ** 31)
    remove_bg = bg_removal_ready(studio)
    files = studio.run(wf_mesh(name, seed, resolution=resolution, prefix="chicken_mesh_" + stamp(),
                               remove_bg=remove_bg), cancel, job.tick)
    job.finish()
    if not files:
        raise LocalError("ComfyUI nie zwróciło modelu 3D.")
    dst = os.path.join(media_dir("modele_3d"), f"chicken_model_{stamp()}.glb")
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
    B = BACKENDS.get(rec.get("backend", "animatediff"), BACKENDS["animatediff"])
    return files if len(files) >= need_frames(B, rec.get("rife", True)) else []


def make_local_film(studio, scenes, cancel=None, status=None, job=None, resume=None, meta=None, backend=None):
    """scenes: lista angielskich opisów. Zwraca (ścieżka_mp4, ścieżka_miniatury).
    Silnik: AnimateDiff, LTX-Video albo Wan (backend=None -> ustawienie aplikacji / najlepszy gotowy).
    Postęp zapisuje w unfinished_film.json - po awarii (uśpienie, reset sterownika) film da się dokończyć (resume=zapis)."""
    n = len(scenes)
    be = resume.get("backend", "animatediff") if resume else pick_backend(studio, backend)
    job = job or Job(studio, "film", parts=n, status=status, with_llm=False, backend=be)
    job.parts = n
    job.set_backend(be)
    job.enter("start")
    studio.ensure_running(cancel)
    rife = studio.has_node("RIFE VFI") if BACKENDS[be]["mult"] > 1 else False
    if resume:
        rec = dict(resume, scenes=scenes, rife=rife, backend=be)
    else:  # ten sam seed we wszystkich częściach = spójniejszy wygląd
        rec = {"run_id": stamp(), "seed": random.randint(1, 2 ** 31), "scenes": scenes, "rife": rife,
               "backend": be, "meta": meta or {}}
    rec.pop("done", None)

    def save_rec():
        with open(unfinished_path(studio, rec["run_id"]), "w", encoding="utf-8") as f:
            json.dump(rec, f, ensure_ascii=False, indent=1)
    save_rec()
    run_id, seed = rec["run_id"], rec["seed"]
    per_scene = []  # klatki każdej sceny osobno (potrzebne do płynnych przejść)
    for i, scene in enumerate(scenes, 1):
        ready = scene_frames(studio, rec, i)
        if ready:  # scena policzona przed awarią
            per_scene.append(ready)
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
                files = studio.run(clip_workflow(studio, be, scene, seed, rife, f"chicken_film_{run_id}_{i}"),
                                   cancel, job.tick, preview="latent2rgb")
            except Cancelled:
                live.close()
                raise
            except Exception as e:
                if be != "animatediff" and not per_scene and "odrzuci" in str(e):
                    # LTX/Wan nie ruszył (brak węzła w starym ComfyUI albo modelu) - kręcimy AnimateDiffem
                    be = "animatediff"
                    rife = studio.has_node("RIFE VFI")
                    rec.update(backend=be, rife=rife)
                    save_rec()
                    job.set_backend(be)
                    if status:
                        status(("Nowy silnik filmu nie ruszył - kręcę AnimateDiffem", ""))
                    continue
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
            per_scene.append(sorted(files))
    if not per_scene:
        raise LocalError("Żadna scena nie zwróciła klatek.")
    job.enter("join")
    out, thumb = join_film(studio, per_scene, run_id, be, rife)
    drop_unfinished(studio, run_id)
    job.finish()
    return out, thumb


def join_saved(studio, rec):
    """Skleja same gotowe sceny przerwanego filmu. Zwraca (mp4, miniatura, liczba_scen)."""
    per_scene = []
    for i in range(1, len(rec["scenes"]) + 1):
        f = scene_frames(studio, rec, i)
        if f:
            per_scene.append(f)
    if not per_scene:
        raise LocalError("Ten film nie ma jeszcze żadnej gotowej sceny.")
    out, thumb = join_film(studio, per_scene, rec["run_id"], rec.get("backend", "animatediff"), rec.get("rife", True))
    drop_unfinished(studio, rec["run_id"])
    return out, thumb, len(per_scene)


def _ff(studio, args, what="ffmpeg"):
    r = subprocess.run([studio.ffmpeg(), "-y", "-v", "error"] + args, capture_output=True, text=True, errors="replace",
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if r.returncode != 0:
        raise LocalError(f"{what} nie wyszedł: " + r.stderr[-400:])


def _even(x):
    return max(2, int(round(x / 2)) * 2)


def encode_scene(studio, frames, fps, B, minterp, dst, lst):
    """Klatki jednej sceny -> mp4 24 kl./s; z powiększeniem (lanczos) i delikatnym wyostrzeniem (SHARPEN)."""
    with open(lst, "w", encoding="utf-8") as f:
        for p in frames:
            f.write("file '" + p.replace("\\", "/").replace("'", r"'\''") + "'\n")
            f.write(f"duration {1 / fps:.6f}\n")
        f.write("file '" + frames[-1].replace("\\", "/").replace("'", r"'\''") + "'\n")
    vf = []
    if minterp:  # AnimateDiff bez RIFE: 8 -> 24 kl./s przez ffmpeg
        vf.append("minterpolate=fps=24:mi_mode=mci:mc_mode=aobmc:vsbmc=1")
    if SHARPEN:
        w, h = B["size"]
        vf += [f"scale={_even(w * B['scale'])}:{_even(h * B['scale'])}:flags=lanczos", "unsharp=5:5:0.6:5:5:0.0"]
    vf += ["setsar=1", "fps=24", "format=yuv420p"]
    _ff(studio, ["-f", "concat", "-safe", "0", "-i", lst, "-vf", ",".join(vf), "-r", "24", "-c:v", "libx264",
                 "-preset", "veryfast", "-crf", "17", "-pix_fmt", "yuv420p", dst], "kodowanie sceny")


def xfade_merge(studio, clips, durs, xd, out, tmp):
    """Skleja sceny z płynnym przejściem (xfade) po max 10 naraz; długie filmy w kilku poziomach."""
    level = 0
    while len(clips) > 1:
        nxt, nd = [], []
        for g in range(0, len(clips), 10):
            grp, gd = clips[g:g + 10], durs[g:g + 10]
            if len(grp) == 1:
                nxt.append(grp[0])
                nd.append(gd[0])
                continue
            dst = out if len(clips) <= 10 else os.path.join(tmp, f"x{level}_{g}.mp4")
            parts, prev, total = [], "[0:v]", gd[0]
            for k in range(1, len(grp)):
                lab = f"[v{k}]"
                parts.append(f"{prev}[{k}:v]xfade=transition=fade:duration={xd:.3f}:offset={total - xd:.3f}{lab}")
                prev, total = lab, total + gd[k] - xd
            args = []
            for c in grp:
                args += ["-i", c]
            _ff(studio, args + ["-filter_complex", ";".join(parts), "-map", prev, "-c:v", "libx264", "-preset",
                                "veryfast", "-crf", "17", "-pix_fmt", "yuv420p", "-movflags", "+faststart", dst],
                "płynne przejścia")
            nxt.append(dst)
            nd.append(total)
        clips, durs = nxt, nd
        level += 1


def join_film(studio, per_scene, run_id, be, rife):
    """Klatki scen -> film mp4: każda scena osobno (powiększenie + wyostrzenie), potem płynne przejścia."""
    B = BACKENDS.get(be, BACKENDS["animatediff"])
    fps = scene_fps(B, rife)
    tmp = os.path.join(studio.dir, "tmp", f"film_{run_id}")
    os.makedirs(tmp, exist_ok=True)
    out = os.path.join(videos_dir(), f"chicken_film_{run_id}.mp4")
    clips, durs = [], []
    try:
        for k, frames in enumerate(per_scene, 1):
            dst = os.path.join(tmp, f"c{k:03d}.mp4")
            encode_scene(studio, frames, fps, B, be == "animatediff" and not rife, dst, os.path.join(tmp, f"c{k:03d}.txt"))
            clips.append(dst)
            durs.append(len(frames) / fps)
        xd = min(CROSSFADE, 0.4 * min(durs)) if CROSSFADE > 0 else 0.0
        if len(clips) == 1:
            shutil.copyfile(clips[0], out)
        elif xd >= 0.1:
            xfade_merge(studio, clips, durs, xd, out, tmp)
        else:  # twarde cięcia: bez ponownego kodowania
            lst = os.path.join(tmp, "all.txt")
            with open(lst, "w", encoding="utf-8") as f:
                for c in clips:
                    f.write("file '" + c.replace("\\", "/").replace("'", r"'\''") + "'\n")
            _ff(studio, ["-f", "concat", "-safe", "0", "-i", lst, "-c", "copy", "-movflags", "+faststart", out], "sklejanie")
        if not os.path.exists(out):
            raise LocalError("Film nie powstał (ffmpeg).")
        scene_s = (sum(durs) - (len(durs) - 1) * (xd if len(clips) > 1 else 0.0)) / len(durs)
        try:  # długość sceny dla edycji filmu (media_edit.scene_len)
            with open(out[:-4] + ".json", "w", encoding="utf-8") as f:
                json.dump({"backend": be, "scene_s": round(scene_s, 3), "scenes": len(per_scene)}, f)
        except OSError:
            pass
        thumb = os.path.join(videos_dir(), f"chicken_film_{run_id}.png")
        with open(per_scene[0][0], "rb") as a, open(thumb, "wb") as b:
            b.write(a.read())
        return out, thumb
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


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


MASCOT = ("a plump domestic farm hen, round chubby body, chestnut-brown feathers, large red comb and red wattles, "
          "short yellow legs, yellow beak, round orange eye")  # tak wygląda "kurczak": zwykła kura z fermy

SCENE_PROMPT = (
    "Zamień opis filmu użytkownika na prompty do Stable Diffusion 1.5 (AnimateDiff). "
    "Jeśli opis zawiera kilka scen oddzielonych znakiem |, zrób po jednej scenie na każdą część, w tej samej kolejności. "
    "Jeśli jest jeden opis, rozpisz go na dokładnie {n} kolejne sceny krótkiej historii. "
    "Każda scena: jedna linia po angielsku, 15-35 słów, konkretne obiekty, akcja/ruch, otoczenie, światło, styl; "
    "SPÓJNE POSTACIE: najpierw w myślach ustal jeden krótki angielski opis każdej postaci (liczba, kolor, cechy, "
    "rekwizyt, np. 'three brave hens with red combs, one holding a wooden club') i KOPIUJ go słowo w słowo "
    "w każdej scenie, w której postać występuje - nigdy nie zmieniaj koloru ani liczby. "
    "RÓŻNE ISTOTY OSOBNO: model nie umie narysować dwóch różnych stworzeń w jednym kadrze (zlewa je w hybrydę), "
    "więc np. smok i kurczaki zawsze w OSOBNYCH scenach - w scenie ze smokiem dopisz 'no chickens', jak w filmie: "
    "ujęcie na smoka, potem ujęcie na bohaterów. "
    "AKCJA PRZEZ SKUTKI: model nie pokaże uderzenia ani kontaktu postaci - pokaż zamach, lot po ciosie, "
    "postać leżącą po walce, pokonanego przeciwnika z zamkniętymi oczami, itp. "
    "Jeśli część opisu jest już angielskim promptem, zostaw ją prawie bez zmian. "
    "ZASADY: zwierzęta opisuj jako zwierzęta, np. kurczak/kura = '" + MASCOT + "', kogut = 'a rooster bird' (kurczak ma wyglądać jak prawdziwa kura - NIE rób go białego ani puchatego, chyba że użytkownik tak napisze; NIGDY słowo 'chick' - SD rysuje wtedy dziewczynę); postać z opisu zawsze na początku promptu; "
    "KAŻDA linia to osobna, samodzielna scena, która ZAWSZE zaczyna się od głównej postaci (nie pisz linii z samym tłem, światłem ani nastrojem). "
    "Zwróć WYŁĄCZNIE dokładnie {n} linii, bez numerów i komentarzy.\n\nOpis: {text}"
)
IMAGE_PROMPT = (
    "Zamień opis obrazka na prompt do Stable Diffusion 1.5: jedna linia po angielsku, 15-40 słów, słowa kluczowe "
    "oddzielone przecinkami (obiekt, wygląd, otoczenie, światło, styl). "
    "ZASADY: zwierzęta opisuj jako zwierzęta, np. kurczak/kura = '" + MASCOT + "', kogut = 'a rooster bird' (kurczak ma wyglądać jak prawdziwa kura - NIE rób go białego ani puchatego, chyba że użytkownik tak napisze; NIGDY słowo 'chick' - SD rysuje wtedy dziewczynę); postać z opisu zawsze na początku promptu; "
    "NIE dodawaj postaci, ludzi ani zwierząt, których nie ma w opisie. Zwróć tylko prompt.\n\nOpis: {text}"
)


def fix_prompt(line):
    """'chick' to w SD slang na dziewczynę - zamieniamy na ptaka; 'chicken/hen/rooster' doprecyzowujemy."""
    line = re.sub(r"\bchicks?\b", "chicken bird", line, flags=re.I)
    if re.search(r"\b(chicken|hen|rooster)s?\b", line, re.I) and not re.search(r"\bbirds?\b", line, re.I):
        line = re.sub(r"\b(chicken|hen|rooster)(s?)\b", r"\1 bird\2", line, count=1, flags=re.I)
    if re.search(r"\b(chicken|hen)s?\b", line, re.I) and not re.search(r"\bcomb\b", line, re.I):
        # model tekstowy nie wie, jak wygląda kurczak (pisze 'cute fluffy yellow chicken') - podmieniamy całą frazę
        # na opis prawdziwej kury; liczba mnoga zostaje, bo wtedy to stado
        line = _HEN_PHRASE.sub(lambda m: m.group(0) if m.group(0).lower().rstrip().endswith("s") else MASCOT,
                               line, count=1)
    return line


_HEN_PHRASE = re.compile(
    r"\b(?:(?:a|an|the)\s+)?(?:(?:cute|small|tiny|little|fluffy|baby|yellow|white|adorable|young|fuzzy|sweet|happy|"
    r"funny|round|chubby|plump|brown|farm|domestic|realistic|tame)[ ,]+)*(?:chicken|hen)s?(?:\s+birds?)?\b", re.I)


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
