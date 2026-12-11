# Chicken AI - (c) 2026 Cezary Lonski - github.com/cezary-lonski/chicken-ai
# Wszelkie prawa zastrzezone (patrz LICENSE). Zakaz kopiowania/rebrandingu bez zgody autora.
"""ACE-Step 1.5 - najlepszy otwarty model piosenek (tryb 💎 Hyper). Działa jako osobny serwer REST
(oficjalny projekt ACE-Step-1.5 z własnym środowiskiem uv), instalowany do folderu studia na żądanie."""
import io
import json
import os
import subprocess
import time
import urllib.request
import zipfile

REPO_ZIP = "https://github.com/ACE-Step/ACE-Step-1.5/archive/refs/heads/main.zip"
PORT = 8765
CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


class Ace15Error(Exception):
    pass


def root(studio):
    return os.path.join(studio.dir, "ACE-Step-1.5")


def uv_exe(studio):
    return os.path.join(studio.dir, "tools", "uv.exe")


def ckpt_dir(studio):
    d = os.path.join(studio.dir, "models", "ace15")
    os.makedirs(d, exist_ok=True)
    return d


def _env(studio, **extra):
    env = dict(os.environ, UV_CACHE_DIR=os.path.join(studio.dir, "uv-cache"),
               UV_PYTHON_INSTALL_DIR=os.path.join(studio.dir, "python"),
               ACESTEP_CHECKPOINTS_DIR=ckpt_dir(studio), ACESTEP_DOWNLOAD_SOURCE="huggingface",
               PYTHONIOENCODING="utf-8", PYTHONUTF8="1")
    env.update(extra)
    return env


def pick_models(vram):
    """(model DiT, model LM) dobrane do karty - zgodnie z tabelą twórców ACE-Step 1.5."""
    if vram and vram >= 20:
        return "acestep-v15-xl-sft", "acestep-5Hz-lm-1.7B"
    if vram and vram >= 12:
        return "acestep-v15-sft", "acestep-5Hz-lm-1.7B"
    return "acestep-v15-sft", "acestep-5Hz-lm-0.6B"


def installed(studio):
    return os.path.exists(os.path.join(root(studio), ".chicken_ready"))


def install(studio, vram=None, status=None, cancel=None):
    """Pobiera kod, instaluje zależności (uv sync) i modele. Idempotentne; ok. 15 GB za pierwszym razem."""
    say = status or (lambda s: None)
    uv = uv_exe(studio)
    if not os.path.exists(uv):
        raise Ace15Error("Brak studia graficznego - zainstaluj je najpierw (Zainstaluj studio).")
    r = root(studio)
    if not os.path.exists(os.path.join(r, "pyproject.toml")):
        say("Pobieram ACE-Step 1.5 (kod)...")
        req = urllib.request.Request(REPO_ZIP, headers={"User-Agent": "ChickenAI"})
        with urllib.request.urlopen(req, timeout=120) as resp:
            data = resp.read()
        tmp = os.path.join(studio.dir, "_ace15_unpack")
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            z.extractall(tmp)
        inner = os.path.join(tmp, os.listdir(tmp)[0])
        os.makedirs(os.path.dirname(r), exist_ok=True)
        os.replace(inner, r)
        try:
            os.rmdir(tmp)
        except OSError:
            pass
    dit, lm = pick_models(vram)
    steps = [("Instaluję środowisko ACE-Step 1.5 (PyTorch, kilka GB)...", [uv, "sync"]),
             (f"Pobieram model {dit}...", [uv, "run", "acestep-download", "--model", dit]),
             ("Pobieram model główny (turbo + LM + VAE)...", [uv, "run", "acestep-download"]),
             (f"Pobieram {lm}...", [uv, "run", "acestep-download", "--model", lm])]
    for text, cmd in steps:
        say(text)
        p = subprocess.Popen(cmd, cwd=r, env=_env(studio), stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                             text=True, encoding="utf-8", errors="replace", creationflags=CREATE_NO_WINDOW)
        tail = []
        for line in p.stdout:
            tail = (tail + [line.rstrip()])[-8:]
            if cancel and cancel():
                p.kill()
                raise Ace15Error("Przerwano.")
        if p.wait() != 0:
            raise Ace15Error(f"{text} - błąd: " + " | ".join(t for t in tail if t.strip())[-400:])
    with open(os.path.join(r, ".chicken_ready"), "w", encoding="utf-8") as f:
        json.dump({"dit": dit, "lm": lm}, f)
    return dit, lm


def config(studio):
    try:
        with open(os.path.join(root(studio), ".chicken_ready"), encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {"dit": "acestep-v15-sft", "lm": "acestep-5Hz-lm-0.6B"}


def _call(path, payload=None, timeout=30):
    url = f"http://127.0.0.1:{PORT}{path}"
    if payload is None:
        req = urllib.request.Request(url)
    else:
        req = urllib.request.Request(url, data=json.dumps(payload).encode("utf-8"),
                                     headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def _pick_port():
    """Windows rezerwuje całe zakresy portów (Hyper-V), więc szukamy takiego, który da się zająć."""
    import socket
    global PORT
    for p in [PORT] + list(range(8766, 8800)) + [18765, 28765, 38765]:
        s = socket.socket()
        try:
            s.bind(("127.0.0.1", p))
            PORT = p
            return p
        except OSError:
            continue
        finally:
            s.close()
    return PORT


def _alive():
    try:
        _call("/v1/models", timeout=3)
        return True
    except Exception:
        return False


_proc = None


def start_server(studio, status=None, cancel=None, wait=420):
    global _proc
    if _proc is not None and _proc.poll() is None and _alive():
        return
    _pick_port()
    cfg = config(studio)
    log = open(os.path.join(root(studio), "server.log"), "w", encoding="utf-8")
    _proc = subprocess.Popen([uv_exe(studio), "run", "acestep-api", "--port", str(PORT)], cwd=root(studio),
                             env=_env(studio, ACESTEP_CONFIG_PATH=cfg["dit"], ACESTEP_LM_MODEL_PATH=cfg["lm"],
                                      ACESTEP_INIT_LLM="auto", ACESTEP_LM_BACKEND="pt"),
                             stdout=log, stderr=subprocess.STDOUT, creationflags=CREATE_NO_WINDOW)
    t0 = time.time()
    while time.time() - t0 < wait:
        if cancel and cancel():
            stop_server()
            raise Ace15Error("Przerwano.")
        if _proc.poll() is not None:
            raise Ace15Error("Serwer ACE-Step 1.5 się zamknął - szczegóły w " + log.name)
        if _alive():
            return
        if status:
            status("Uruchamiam ACE-Step 1.5 (pierwszy raz kilka minut)...")
        time.sleep(3)
    stop_server()
    raise Ace15Error("Serwer ACE-Step 1.5 nie wystartował w 7 minut - szczegóły w " + log.name)


def stop_server():
    """Zwalnia kartę graficzną (ComfyUI i ACE-Step 1.5 nie powinny trzymać VRAM naraz)."""
    global _proc
    if _proc and _proc.poll() is None:
        subprocess.run(["taskkill", "/F", "/T", "/PID", str(_proc.pid)], capture_output=True,
                       creationflags=CREATE_NO_WINDOW)
    _proc = None


def generate(studio, tags, lyrics, seconds, out_audio, lang="pl", status=None, cancel=None, tick=None):
    """Piosenka -> plik mp3. Tryb SFT (50 kroków, CFG) + planista LM = najwyższa jakość."""
    start_server(studio, status, cancel)
    cfg = config(studio)
    xl = "xl" in cfg["dit"]
    payload = {"prompt": tags, "lyrics": lyrics, "audio_duration": float(seconds), "vocal_language": lang,
               "thinking": True, "use_format": False, "model": cfg["dit"], "inference_steps": 50,
               "guidance_scale": 7.0, "batch_size": 1, "audio_format": "wav", "use_random_seed": True}
    task = _call("/release_task", payload, timeout=60)["data"]["task_id"]
    t0 = time.time()
    while True:
        if cancel and cancel():
            raise Ace15Error("Przerwano.")
        time.sleep(3)
        row = _call("/query_result", {"task_id_list": [task]}, timeout=30)["data"][0]
        if tick:
            tick(min(0.95, (time.time() - t0) / max(60.0, seconds * (1.2 if xl else 0.8))))
        if row["status"] == 2:
            raise Ace15Error("ACE-Step 1.5 zgłosił błąd generowania (szczegóły w server.log).")
        if row["status"] == 1:
            res = json.loads(row["result"])
            if not res or not res[0].get("file"):
                raise Ace15Error("ACE-Step 1.5 nie zwrócił pliku.")
            url = f"http://127.0.0.1:{PORT}{res[0]['file']}"
            with urllib.request.urlopen(url, timeout=120) as r, open(out_audio, "wb") as f:
                f.write(r.read())
            return out_audio
