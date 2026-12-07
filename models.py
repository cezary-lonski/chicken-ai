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
    {"id": "gemma3:1b", "kind": "chat", "name": "Gemma 3 1B", "vram": 0, "size": "0,8 GB",
     "plus": "Bardzo szybka, działa nawet bez karty graficznej.", "minus": "Słaba w trudnych pytaniach i po polsku."},
    {"id": "qwen2.5:3b", "kind": "chat", "name": "Qwen 2.5 3B", "vram": 3, "size": "1,9 GB",
     "plus": "Szybka, dobra w kodzie i logice.", "minus": "Polski czasem kulawy, nie widzi obrazków."},
    {"id": "llama3.2:3b", "kind": "chat", "name": "Llama 3.2 3B", "vram": 3, "size": "2,0 GB",
     "plus": "Szybka i lekka, dobra do zwykłej rozmowy.", "minus": "Mało wiedzy, nie widzi obrazków."},
    {"id": "gemma3:4b", "kind": "chat", "name": "Gemma 3 4B", "vram": 4, "size": "3,3 GB",
     "plus": "Dobry polski, WIDZI obrazki, pisze prompty do filmów.", "minus": "Wolniejsza od modeli 3B."},
    {"id": "qwen2.5:7b", "kind": "chat", "name": "Qwen 2.5 7B", "vram": 6, "size": "4,7 GB",
     "plus": "Mądrzejsza, świetna w kodzie i zadaniach agenta.", "minus": "Na 6 GB ledwo się mieści, zajmuje kartę."},
    {"id": "llama3.1:8b", "kind": "chat", "name": "Llama 3.1 8B", "vram": 8, "size": "4,9 GB",
     "plus": "Dużo wiedzy, dobra w długich rozmowach.", "minus": "Potrzebuje 8 GB, polski średni."},
    {"id": "gemma3:12b", "kind": "chat", "name": "Gemma 3 12B", "vram": 12, "size": "8,1 GB",
     "plus": "Najlepszy polski i obrazki z tej listy.", "minus": "Potrzebuje 12 GB VRAM, wolniejsza."},
    # ---- obrazki (Stable Diffusion) ----
    {"id": "DreamShaper_8_pruned.safetensors", "kind": "image", "name": "DreamShaper 8 (SD 1.5)", "vram": 4,
     "size": "2,1 GB", "xl": False,
     "plus": "Szybki (ok. 1 min na 6 GB), ładny, uniwersalny styl.", "minus": "512×512, mniej szczegółów niż SDXL."},
    {"id": "sd_xl_base_1.0.safetensors", "kind": "image", "name": "Stable Diffusion XL 1.0", "vram": 8,
     "size": "6,9 GB", "xl": True,
     "url": "https://huggingface.co/stabilityai/stable-diffusion-xl-base-1.0/resolve/main/sd_xl_base_1.0.safetensors",
     "plus": "1024×1024, dużo więcej szczegółów i lepsze kadry.", "minus": "Na 6 GB bardzo wolny (kilka minut), duży plik."},
    # ---- filmy ----
    {"id": "animatediff-sd15", "kind": "video", "name": "AnimateDiff v2 + RIFE (SD 1.5)", "vram": 6, "size": "1,8 GB",
     "plus": "Jedyny, który działa na 6 GB: 2 s sceny, płynne 24 kl./s.", "minus": "Ok. 6 min na scenę, krótkie ujęcia."},
]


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


def download(url, dst, progress=None, cancel=None):
    """Pobiera plik (np. checkpoint) z paskiem postępu; najpierw do .part, potem zmiana nazwy."""
    tmp = dst + ".part"
    req = urllib.request.Request(url, headers={"User-Agent": "ChickenAI"})
    with urllib.request.urlopen(req, timeout=60) as r, open(tmp, "wb") as f:
        total = int(r.headers.get("Content-Length") or 0)
        got = 0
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
    os.replace(tmp, dst)
