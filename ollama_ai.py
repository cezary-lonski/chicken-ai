# Chicken AI - (c) 2026 Cezary Lonski - github.com/cezary-lonski/chicken-ai
# Wszelkie prawa zastrzezone (patrz LICENSE). Zakaz kopiowania/rebrandingu bez zgody autora.
"""Lokalny czat przez Ollamę (http://127.0.0.1:11434) - bez klucza API i bez internetu.

Chicken AI używa go do rozmowy (dostawca "Ollama") oraz do pisania promptów do obrazków i filmów,
zanim ComfyUI zacznie liczyć na karcie graficznej.
"""
import os
import json
import time
import shutil
import subprocess
import urllib.request
import urllib.error

BASE = "http://127.0.0.1:11434"
DEFAULT_MODEL = "gemma3:4b"
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


class OllamaError(Exception):
    pass


def find_exe():
    cands = [r"D:\Ollama\ollama.exe",
             os.path.join(os.environ.get("LOCALAPPDATA", ""), "Programs", "Ollama", "ollama.exe")]
    for c in cands:
        if os.path.exists(c):
            return c
    return shutil.which("ollama")


def _get(path, timeout=5):
    with urllib.request.urlopen(BASE + path, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def _post(path, body, timeout=600):
    req = urllib.request.Request(BASE + path, data=json.dumps(body).encode("utf-8"), method="POST",
                                 headers={"Content-Type": "application/json"})
    try:
        return urllib.request.urlopen(req, timeout=timeout)
    except urllib.error.HTTPError as e:
        try:
            msg = json.loads(e.read().decode("utf-8")).get("error", "")
        except Exception:
            msg = str(e)
        raise OllamaError(f"Ollama: {msg}")
    except urllib.error.URLError as e:
        raise OllamaError(f"Ollama nie odpowiada ({e.reason}).")


def alive():
    try:
        _get("/api/version", timeout=2)
        return True
    except Exception:
        return False


def available():
    """Czy Ollama jest zainstalowana albo już działa."""
    return alive() or bool(find_exe())


def ensure_running():
    if alive():
        return
    exe = find_exe()
    if not exe:
        raise OllamaError("Ollama nie jest zainstalowana. Pobierz ją z ollama.com albo podłącz klucz API "
                          "w Ustawieniach.")
    env = dict(os.environ)
    if not env.get("OLLAMA_MODELS") and os.path.isdir(r"D:\Ollama\models"):
        env["OLLAMA_MODELS"] = r"D:\Ollama\models"
    subprocess.Popen([exe, "serve"], env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                     creationflags=NO_WINDOW)
    for _ in range(40):
        if alive():
            return
        time.sleep(0.5)
    raise OllamaError("Ollama nie wystartowała. Spróbuj uruchomić aplikację Ollama ręcznie.")


def has_model(model):
    names = [m.get("name", "") for m in _get("/api/tags", timeout=10).get("models", [])]
    want = model if ":" in model else model + ":latest"
    return want in names


def ensure_model(model, status=None):
    """Pobiera model, jeśli go nie ma (jednorazowo, kilka GB)."""
    ensure_running()
    if has_model(model):
        return
    with _post("/api/pull", {"model": model, "stream": True}, timeout=7200) as r:
        last = 0
        for raw in r:
            try:
                d = json.loads(raw.decode("utf-8"))
            except Exception:
                continue
            if d.get("error"):
                raise OllamaError("Nie udało się pobrać modelu " + model + ": " + d["error"])
            if status and time.time() - last > 0.5:
                last = time.time()
                tot, done = d.get("total"), d.get("completed")
                pct = f" {int(done * 100 / tot)}%" if tot and done else ""
                status(f"Pobieram model {model}{pct} (tylko za pierwszym razem)")


def stream_chat(model, history, system, temperature=0.7, max_tokens=2048, status=None):
    ensure_model(model, status)
    msgs = ([{"role": "system", "content": system}] if system else []) + history
    body = {"model": model, "messages": msgs, "stream": True,
            "options": {"temperature": temperature, "num_predict": max_tokens}}
    with _post("/api/chat", body) as r:
        for raw in r:
            try:
                d = json.loads(raw.decode("utf-8"))
            except Exception:
                continue
            if d.get("error"):
                raise OllamaError("Ollama: " + d["error"])
            tok = (d.get("message") or {}).get("content")
            if tok:
                yield tok
            if d.get("done"):
                break


def ask(model, prompt, temperature=0.7, status=None, unload=True):
    """Jednorazowe pytanie. unload=True zwalnia pamięć karty (przed liczeniem w ComfyUI)."""
    ensure_model(model, status)
    body = {"model": model, "messages": [{"role": "user", "content": prompt}], "stream": False,
            "options": {"temperature": temperature, "num_predict": 1024}}
    if unload:
        body["keep_alive"] = 0
    with _post("/api/chat", body) as r:
        d = json.loads(r.read().decode("utf-8"))
    return (d.get("message") or {}).get("content", "")


TOOL_MODELS = ("qwen2.5", "qwen2.5-coder", "qwen3", "llama3.1", "llama3.2", "mistral", "granite", "command-r")


def tool_model(prefer):
    """Model z obsługą narzędzi: wybrany, a jeśli nie umie, pierwszy zainstalowany, który umie."""
    names = [m.get("name", "") for m in _get("/api/tags", timeout=10).get("models", [])]
    if prefer and prefer.split(":")[0] in TOOL_MODELS:
        return prefer
    for n in names:
        if n.split(":")[0] in TOOL_MODELS:
            return n
    return None


def chat_tools(model, messages, tools, temperature=0.4, max_tokens=2048):
    """Jeden krok agenta: zwraca wiadomość asystenta (content + ewentualne tool_calls)."""
    body = {"model": model, "messages": messages, "tools": tools, "stream": False,
            "options": {"temperature": temperature, "num_predict": max_tokens}}
    with _post("/api/chat", body) as r:
        d = json.loads(r.read().decode("utf-8"))
    if d.get("error"):
        raise OllamaError("Ollama: " + d["error"])
    return d.get("message") or {}
