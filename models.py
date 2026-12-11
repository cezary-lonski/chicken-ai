# Chicken AI - (c) 2026 Cezary Lonski - github.com/cezary-lonski/chicken-ai
# Wszelkie prawa zastrzezone (patrz LICENSE). Zakaz kopiowania/rebrandingu bez zgody autora.
"""Chicken AI - karta graficzna i dobór modeli (czat, obrazki, filmy)."""
import os
import re
import subprocess
import urllib.request

import ollama_ai

GPU_PRESETS = [("Bez karty NVIDIA (tylko procesor)", 0), ("4 GB (np. GTX 1650)", 4), ("6 GB (np. GTX 1060, RTX 2060)", 6),
               ("8 GB (np. RTX 3060 Ti, 4060)", 8), ("12 GB (np. RTX 3060 12GB, 4070)", 12),
               ("16 GB (np. RTX 4080, 4060 Ti 16GB)", 16), ("24 GB (np. RTX 3090, 4090)", 24)]

# vram = minimum GB, żeby działało sensownie; size = ile pobrać
CATALOG = [
    # ---- czat (Ollama) ----
    {"id": "gemma3:1b", "q": 1, "sp": 5, "kind": "chat", "name": "Gemma 3 1B", "vram": 0, "size": "0,8 GB",
     "plus": "Bardzo szybka, działa nawet bez karty graficznej.", "minus": "Słaba w trudnych pytaniach i po polsku."},
    {"id": "qwen2.5:3b", "q": 2, "sp": 4, "kind": "chat", "name": "Qwen 2.5 3B", "vram": 3, "size": "1,9 GB",
     "plus": "Szybka, dobra w kodzie i logice.", "minus": "Polski czasem kulawy, nie widzi obrazków."},
    {"id": "llama3.2:3b", "q": 2, "sp": 4, "kind": "chat", "name": "Llama 3.2 3B", "vram": 3, "size": "2,0 GB",
     "plus": "Szybka i lekka, dobra do zwykłej rozmowy.", "minus": "Mało wiedzy, nie widzi obrazków."},
    {"id": "gemma3:4b", "q": 3, "sp": 3, "kind": "chat", "name": "Gemma 3 4B", "vram": 4, "size": "3,3 GB",
     "plus": "Dobry polski, WIDZI obrazki, pisze prompty do filmów.", "minus": "Wolniejsza od modeli 3B."},
    {"id": "qwen2.5:7b", "q": 4, "sp": 2, "good": 8, "kind": "chat", "name": "Qwen 2.5 7B", "vram": 6, "size": "4,7 GB",
     "plus": "Mądrzejsza, świetna w kodzie i zadaniach agenta.", "minus": "Na 6 GB ledwo się mieści, zajmuje kartę."},
    {"id": "llama3.1:8b", "q": 3, "sp": 2, "kind": "chat", "name": "Llama 3.1 8B", "vram": 8, "size": "4,9 GB",
     "plus": "Dużo wiedzy, dobra w długich rozmowach.", "minus": "Potrzebuje 8 GB, polski średni."},
    {"id": "gemma3:12b", "q": 4, "sp": 2, "good": 16, "kind": "chat", "name": "Gemma 3 12B", "vram": 12, "size": "8,1 GB",
     "plus": "Bardzo dobry polski, widzi obrazki.", "minus": "Potrzebuje 12 GB VRAM, wolniejsza."},
    {"id": "qwen2.5:14b", "q": 4, "sp": 2, "good": 16, "kind": "chat", "name": "Qwen 2.5 14B", "vram": 12, "size": "9,0 GB",
     "plus": "Mocna w logice, matematyce i planowaniu.", "minus": "Nie widzi obrazków, 12 GB VRAM."},
    {"id": "gemma3:27b", "q": 5, "sp": 1, "good": 24, "kind": "chat", "name": "Gemma 3 27B", "vram": 24, "size": "17 GB",
     "plus": "Najlepszy lokalny czat: polski, obrazki, długie teksty.", "minus": "Tylko karty 24 GB (RTX 3090/4090)."},
    # ---- kodowanie (Ollama, działa też w trybie agenta) ----
    {"id": "qwen2.5-coder:1.5b", "q": 1, "sp": 5, "kind": "code", "name": "Qwen 2.5 Coder 1.5B", "vram": 0, "size": "1,0 GB",
     "plus": "Błyskawiczny, działa nawet na samym procesorze.", "minus": "Tylko proste skrypty i poprawki."},
    {"id": "qwen2.5-coder:3b", "q": 2, "sp": 4, "kind": "code", "name": "Qwen 2.5 Coder 3B", "vram": 3, "size": "1,9 GB",
     "plus": "Szybki, dobry w Pythonie, JS i HTML, umie narzędzia agenta.", "minus": "Gubi się w dużych projektach."},
    {"id": "qwen2.5-coder:7b", "q": 3, "sp": 3, "good": 8, "kind": "code", "name": "Qwen 2.5 Coder 7B", "vram": 6, "size": "4,7 GB",
     "plus": "Najlepszy kod na 6-8 GB, dobrze prowadzi agenta.", "minus": "Na 6 GB wolniejszy i zajmuje całą kartę."},
    {"id": "qwen2.5-coder:14b", "q": 4, "sp": 2, "good": 12, "kind": "code", "name": "Qwen 2.5 Coder 14B", "vram": 12, "size": "9,0 GB",
     "plus": "Poziom dobrych modeli z chmury w kodzie.", "minus": "Potrzebuje 12 GB VRAM."},
    {"id": "qwen2.5-coder:32b", "q": 5, "sp": 1, "good": 24, "kind": "code", "name": "Qwen 2.5 Coder 32B", "vram": 24, "size": "20 GB",
     "plus": "Najlepszy lokalny model do kodu, duże projekty i agent.", "minus": "Tylko karty 24 GB."},
    # ---- obrazki (Stable Diffusion) ----
    {"id": "DreamShaper_8_pruned.safetensors", "q": 3, "sp": 4, "kind": "image", "name": "DreamShaper 8 (SD 1.5)", "vram": 4,
     "size": "2,1 GB", "xl": False,
     "plus": "Szybki (ok. 1 min na 6 GB), ładny, uniwersalny styl.", "minus": "512×512, mniej szczegółów niż SDXL."},
    {"id": "sd_xl_base_1.0.safetensors", "q": 4, "sp": 1, "good": 8, "kind": "image", "name": "Stable Diffusion XL 1.0", "vram": 6,
     "size": "6,9 GB", "xl": True,
     "url": "https://huggingface.co/stabilityai/stable-diffusion-xl-base-1.0/resolve/main/sd_xl_base_1.0.safetensors",
     "plus": "1024×1024, dużo więcej szczegółów i lepsze kadry.", "minus": "Na 6 GB bardzo wolny (kilka minut), duży plik."},
    {"id": "flux1-schnell", "q": 5, "sp": 2, "good": 16, "kind": "image", "name": "FLUX.1 schnell", "vram": 12,
     "size": "17 GB", "soon": True,
     "plus": "Najlepsze obrazki i czytelne napisy na obrazkach.", "minus": "12 GB+ VRAM, duży plik."},
    # ---- filmy ----
    {"id": "animatediff-sd15", "q": 2, "sp": 2, "kind": "video", "name": "AnimateDiff v2 + RIFE (SD 1.5)", "vram": 6, "size": "1,8 GB",
     "plus": "Jedyny, który działa na 6 GB: 2 s sceny, płynne 24 kl./s.", "minus": "Ok. 6 min na scenę, krótkie ujęcia."},
    {"id": "wan2.1-1.3b", "q": 4, "sp": 2, "good": 12, "kind": "video", "name": "Wan 2.1 1.3B", "vram": 8, "size": "9,4 GB",
     "plus": "Spójniejszy ruch i postacie niż AnimateDiff, ujęcia po 5 s.",
     "minus": "Wolny (kilka-kilkanaście minut na scenę), 480p, potrzebuje 8 GB."},
    {"id": "ltx-video", "q": 3, "sp": 4, "kind": "video", "name": "LTX-Video 2B distilled", "vram": 8, "size": "9 GB",
     "plus": "Najszybszy i najdłuższe ujęcia: 5 s w 768×512 (24 kl./s), 1-3 min na scenę.",
     "minus": "Ruch mniej spójny, słabsze zwierzęta i ludzie niż Wan."},
    {"id": "wan2.1-14b", "q": 5, "sp": 1, "kind": "video", "name": "Wan 2.1 14B", "vram": 24, "size": "30 GB",
     "soon": True, "plus": "Filmy prawie jak z chmury, 720p.", "minus": "Tylko 24 GB, kilkanaście minut na ujęcie."},
    # ---- głos i muzyka (Etap 3 - już widać, co udźwignie komputer) ----
    {"id": "piper-pl", "q": 3, "sp": 5, "kind": "voice", "name": "Piper (polskie głosy)", "vram": 0, "size": "60 MB",
     "plus": "Działa na procesorze, mówi szybciej niż w czasie rzeczywistym.", "minus": "Głos trochę robotyczny."},
    {"id": "xtts-v2", "q": 5, "sp": 2, "good": 8, "kind": "voice", "name": "XTTS v2", "vram": 4, "size": "1,8 GB",
     "plus": "Naturalny głos z emocjami, mówi po polsku (tryb Hyper quality).",
     "minus": "Wolniejszy, karta 4 GB, licencja tylko niekomercyjna."},
    {"id": "musicgen-small", "q": 2, "sp": 2, "kind": "music", "name": "MusicGen Small", "vram": 4, "size": "1,0 GB",
     "plus": "Muzyka w tle z opisu, mieści się na 6 GB.", "minus": "Ok. minuty na kilka sekund muzyki."},
    {"id": "musicgen-medium", "q": 4, "sp": 1, "kind": "music", "name": "MusicGen Medium", "vram": 8, "good": 12, "size": "3,3 GB",
     "plus": "Dużo lepsze melodie i instrumenty.", "minus": "Potrzebuje 8 GB i jest bardzo wolny."},
    {"id": "musicgen-large", "q": 5, "sp": 1, "kind": "music", "name": "MusicGen Large", "vram": 12, "size": "6,5 GB",
     "plus": "Najlepsza muzyka: pełne utwory z wieloma instrumentami (Hyper quality).",
     "minus": "Karty 12 GB+ (liczy w fp16), bardzo wolny."},
]

# id wpisu katalogu filmów -> silnik w local_ai.BACKENDS
VIDEO_BACKEND_OF = {"animatediff-sd15": "animatediff", "ltx-video": "ltx", "wan2.1-1.3b": "wan"}

KINDS = [("chat", "💬 Tekst i rozmowa"), ("code", "👨‍💻 Kodowanie i agent"), ("image", "🖼 Obrazki"),
         ("video", "🎬 Filmy"), ("voice", "🗣 Głos (lektor)"), ("music", "🎵 Muzyka")]
OLLAMA_KINDS = ("chat", "code")


def _ps(cmd):
    r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", cmd], capture_output=True, text=True,
                       timeout=20, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    return r.stdout.strip()


def diagnose(studio_dir=None):
    """Pełny skan komputera: karta, procesor, RAM, dyski, Ollama, studio."""
    import ctypes
    import shutil
    import string
    d = {"gpu": None, "vram": 0, "driver": "", "cpu": "?", "cores": os.cpu_count() or 0, "ram": 0, "ram_free": 0,
         "disks": [], "ollama": False, "studio": False}
    try:
        r = subprocess.run(["nvidia-smi", "--query-gpu=name,memory.total,driver_version", "--format=csv,noheader,nounits"],
                           capture_output=True, text=True, timeout=10,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        name, mib, drv = [x.strip() for x in r.stdout.strip().splitlines()[0].split(",")]
        d.update(gpu=name, vram=round(int(float(mib)) / 1024), driver=drv)
    except Exception:
        try:
            d["gpu"] = (_ps("(Get-CimInstance Win32_VideoController | Select-Object -First 1).Name") or "brak") + " (nie NVIDIA)"
        except Exception:
            d["gpu"] = "nie wykryto"
    try:
        import winreg
        k = winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"HARDWARE\DESCRIPTION\System\CentralProcessor\0")
        d["cpu"] = winreg.QueryValueEx(k, "ProcessorNameString")[0].strip()
    except Exception:
        pass

    class MS(ctypes.Structure):
        _fields_ = [("l", ctypes.c_ulong), ("load", ctypes.c_ulong), ("total", ctypes.c_ulonglong),
                    ("avail", ctypes.c_ulonglong), ("a", ctypes.c_ulonglong), ("b", ctypes.c_ulonglong),
                    ("c", ctypes.c_ulonglong), ("e", ctypes.c_ulonglong), ("f", ctypes.c_ulonglong)]
    try:
        ms = MS(); ms.l = ctypes.sizeof(MS)
        ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(ms))
        d["ram"], d["ram_free"] = round(ms.total / 2 ** 30), round(ms.avail / 2 ** 30, 1)
    except Exception:
        pass
    for L in string.ascii_uppercase:
        root = L + ":\\"
        try:
            if ctypes.windll.kernel32.GetDriveTypeW(root) == 3:
                u = shutil.disk_usage(root)
                d["disks"].append((L, round(u.free / 2 ** 30), round(u.total / 2 ** 30)))
        except Exception:
            pass
    try:
        d["ollama"] = ollama_ai.alive() or bool(ollama_ai.available())
    except Exception:
        pass
    d["studio"] = bool(studio_dir) and os.path.isdir(os.path.join(studio_dir, "ComfyUI"))
    return d


def fit(m, d):
    """'gpu' - mieści się w karcie, 'cpu' - pójdzie wolno na procesorze i RAM, None - za słaby komputer."""
    if m["vram"] <= d.get("vram", 0):
        return "gpu"
    if m["kind"] in OLLAMA_KINDS + ("voice",) and m["vram"] * 1.6 + 2 <= d.get("ram", 0) * 0.6:
        return "cpu"
    return None


def speed(m, d):
    """Szybkość z uwzględnieniem karty: na mocniejszej karcie ciężki model przyspiesza."""
    return min(5, m["sp"] + (2 if d.get("vram", 0) >= m.get("good", 99) else 0))


def recommend(kind, d):
    """(najlepszy, [(alternatywa, opis kompromisu)]) dla danego zadania."""
    ms = [m for m in CATALOG if m["kind"] == kind]
    gpu = [m for m in ms if fit(m, d) == "gpu"]
    pool = gpu or [m for m in ms if fit(m, d)]
    pool = [m for m in pool if not m.get("soon")] or pool  # polecaj to, co już działa
    if not pool:
        return None, []
    if kind == "chat":  # po polsku i z obrazkami Gemma wygrywa z większymi Qwen/Llama
        pool = [m for m in pool if m["id"].startswith("gemma3")] or pool
    best = max(pool, key=lambda m: (m["q"] + speed(m, d), m["q"]))  # najlepszy kompromis jakości i czasu
    alts = []
    for m in sorted(ms, key=lambda m: (-m["q"], -speed(m, d))):
        f = fit(m, d)
        if m is best or not f:
            continue
        if f == "cpu":
            why = "pójdzie na procesorze - działa, ale wolno"
        elif m["q"] > best["q"]:
            why = "lepsza jakość, ale wolniej"
        elif speed(m, d) > speed(best, d):
            why = "szybciej, ale słabsza jakość"
        else:
            why = "podobny poziom, inny styl"
        if m.get("soon"):
            why += " (wkrótce)"
        alts.append((m, why))
    return best, alts


def detect_gpu():
    """(nazwa, VRAM w GB) z nvidia-smi albo None."""
    try:
        r = subprocess.run(["nvidia-smi", "--query-gpu=name,memory.total", "--format=csv,noheader,nounits"],
                           capture_output=True, text=True, timeout=10,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        name, mib = [x.strip() for x in r.stdout.strip().splitlines()[0].split(",")]
        return name, round(int(float(mib)) / 1024)
    except Exception:
        return None


def installed_chat():
    try:
        if not ollama_ai.alive():
            ollama_ai.ensure_running()
        return {m.get("name", "") for m in ollama_ai._get("/api/tags", timeout=10).get("models", [])}
    except Exception:
        return set()


def installed_checkpoints(studio_dir):
    d = os.path.join(studio_dir, "ComfyUI", "models", "checkpoints")
    try:
        return {f for f in os.listdir(d) if f.endswith((".safetensors", ".ckpt"))}
    except OSError:
        return set()


def best_for(kind, vram):
    """Najlepszy model danego rodzaju, który zmieści się w karcie."""
    fit = [m for m in CATALOG if m["kind"] == kind and m["vram"] <= max(vram, 0)]
    if kind == "chat":  # do rozmowy po polsku i z obrazkami Gemma jest lepsza niż większe Qwen/Llama
        pref = [m for m in fit if m["id"].startswith("gemma3")]
        fit = pref or fit
    return fit[-1] if fit else None


def download(url, dst, progress=None, cancel=None, tries=50):
    """Pobiera duży plik z paskiem postępu. Najpierw do .part; po zerwaniu dociąga od miejsca przerwania."""
    import time
    tmp = dst + ".part"
    total = 0
    for attempt in range(tries):
        got = os.path.getsize(tmp) if os.path.exists(tmp) else 0
        headers = {"User-Agent": "ChickenAI"}
        if got:
            headers["Range"] = f"bytes={got}-"
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=60) as r:
                if got and r.status != 206:  # serwer nie umie dociągać - od nowa
                    got = 0
                total = got + int(r.headers.get("Content-Length") or 0)
                with open(tmp, "ab" if got else "wb") as f:
                    while True:
                        if cancel and cancel():
                            raise RuntimeError("Przerwano pobieranie.")
                        chunk = r.read(1 << 20)
                        if not chunk:
                            break
                        f.write(chunk)
                        got += len(chunk)
                        if progress and total:
                            progress(got / total)
            if not total or got >= total:
                break
        except RuntimeError:
            raise
        except Exception:
            if attempt == tries - 1:
                raise
            time.sleep(3)
    os.replace(tmp, dst)
