# Chicken AI - instalator studia graficznego (ComfyUI + AnimateDiff + RIFE + glos i muzyka).
# Uruchamiany przez instalator Chicken AI albo recznie:
#   powershell -ExecutionPolicy Bypass -File install-studio.ps1 -StudioDir C:\ChickenAI\Studio
# Skrypt jest bezpieczny do ponownego uruchomienia: co jest gotowe, to pomija; przerwane pobieranie dociaga.
# Plik celowo bez polskich znakow (Windows PowerShell 5.1 czyta skrypty w starym kodowaniu).
param(
    [string]$StudioDir = "C:\ChickenAI\Studio",
    [switch]$NoModels,      # tylko srodowisko, bez duzych modeli
    [switch]$Video,         # dodatkowo LTX-Video 2B i Wan 2.1 1.3B (ok. 18 GB)
    [switch]$Pause          # na koncu czeka na Enter (okno instalatora)
)

$ErrorActionPreference = "Stop"
$ProgressPreference = "SilentlyContinue"
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12

$Tools  = Join-Path $StudioDir "tools"
$State  = Join-Path $StudioDir ".state"
$Comfy  = Join-Path $StudioDir "ComfyUI"
$Venv   = Join-Path $StudioDir "venv"
$Py     = Join-Path $Venv "Scripts\python.exe"
$Uv     = Join-Path $Tools "uv.exe"
$Dl     = Join-Path $StudioDir "downloads"
foreach ($d in @($StudioDir, $Tools, $State, $Dl)) { New-Item -ItemType Directory -Force -Path $d | Out-Null }

$Log = Join-Path $StudioDir "install.log"
try { Start-Transcript -Path $Log -Append | Out-Null } catch {}

function Say($m)  { Write-Host ""; Write-Host "=== $m ===" -ForegroundColor Yellow }
function Info($m) { Write-Host "    $m" }
function Done($n) { Set-Content -Path (Join-Path $State "$n.ok") -Value (Get-Date -Format s) }
function IsDone($n) { Test-Path (Join-Path $State "$n.ok") }

function Get-File($url, $dest) {
    # curl.exe jest w Windows 10/11: pasek postepu, wznawianie (-C -), ponowienia
    if (Test-Path $dest) { Info "juz jest: $(Split-Path $dest -Leaf)"; return }
    New-Item -ItemType Directory -Force -Path (Split-Path $dest) | Out-Null
    $part = "$dest.part"
    for ($i = 1; $i -le 8; $i++) {
        & curl.exe -L -f --retry 5 --retry-delay 3 --connect-timeout 30 -C - --progress-bar -o $part $url
        if ($LASTEXITCODE -eq 0) { Move-Item -Force $part $dest; return }
        Info "przerwane pobieranie (proba $i/8), ponawiam..."
        Start-Sleep -Seconds 4
    }
    throw "Nie udalo sie pobrac: $url"
}

function Expand-Repo($url, $name, $target) {
    # pobiera zip repozytorium GitHub i rozpakowuje bez katalogu nadrzednego
    if (Test-Path $target) { Info "juz jest: $name"; return }
    $zip = Join-Path $Dl "$name.zip"
    Get-File $url $zip
    $tmp = Join-Path $Dl "$name-extract"
    if (Test-Path $tmp) { Remove-Item -Recurse -Force $tmp }
    Expand-Archive -Path $zip -DestinationPath $tmp -Force
    $inner = Get-ChildItem $tmp -Directory | Select-Object -First 1
    New-Item -ItemType Directory -Force -Path (Split-Path $target) | Out-Null
    Move-Item -Force $inner.FullName $target
    Remove-Item -Recurse -Force $tmp
    Remove-Item -Force $zip
}

function Invoke-Uv([string[]]$a) {
    & $Uv @a
    if ($LASTEXITCODE -ne 0) { throw "uv $($a -join ' ') zakonczyl sie bledem $LASTEXITCODE" }
}

try {
    Write-Host "Chicken AI - instalacja studia graficznego" -ForegroundColor Yellow
    Write-Host "Folder: $StudioDir"
    $free = (Get-PSDrive -Name ($StudioDir.Substring(0, 1))).Free / 1GB
    $need = if ($Video) { 30 } else { 14 }
    Info ("Wolne miejsce: {0:N0} GB (potrzeba ok. {1} GB)" -f $free, $need)
    if ($free -lt $need) { throw "Za malo miejsca na dysku $($StudioDir.Substring(0,1)): (wolne $([int]$free) GB, potrzeba $need GB)." }

    # ---- 1. uv (menedzer Pythona i pakietow, jeden plik) ----
    Say "1/7 Narzedzia (uv)"
    if (-not (Test-Path $Uv)) {
        $uvzip = Join-Path $Dl "uv.zip"
        Get-File "https://github.com/astral-sh/uv/releases/latest/download/uv-x86_64-pc-windows-msvc.zip" $uvzip
        Expand-Archive -Path $uvzip -DestinationPath $Tools -Force
        Remove-Item -Force $uvzip
        if (-not (Test-Path $Uv)) { $f = Get-ChildItem $Tools -Recurse -Filter uv.exe | Select-Object -First 1; Copy-Item $f.FullName $Uv }
    }
    $env:UV_CACHE_DIR = Join-Path $StudioDir "uv-cache"
    $env:UV_PYTHON_INSTALL_DIR = Join-Path $StudioDir "python"

    # ---- 2. Python 3.12 + venv ----
    Say "2/7 Python 3.12 dla studia"
    if (-not (Test-Path $Py)) { Invoke-Uv @("venv", "--python", "3.12", $Venv) } else { Info "juz jest" }

    # ---- 3. PyTorch pod Twoja karte ----
    Say "3/7 PyTorch (karta graficzna)"
    if (-not (IsDone "torch")) {
        $cap = $null
        try { $cap = [double](((& nvidia-smi --query-gpu=compute_cap --format=csv,noheader 2>$null) | Select-Object -First 1).Trim()) } catch {}
        if ($null -eq $cap) {
            $index = "https://download.pytorch.org/whl/cpu"; Info "Nie wykryto karty NVIDIA - wersja na procesor (bedzie wolno)."
        } elseif ($cap -ge 12.0) {
            $index = "https://download.pytorch.org/whl/cu128"; Info "NVIDIA Blackwell (RTX 50xx), compute $cap -> CUDA 12.8"
        } else {
            $index = "https://download.pytorch.org/whl/cu126"; Info "NVIDIA compute $cap -> CUDA 12.6"
        }
        Invoke-Uv @("pip", "install", "--python", $Py, "torch", "torchvision", "torchaudio", "--index-url", $index)
        Done "torch"
    } else { Info "juz jest" }

    # ---- 4. ComfyUI ----
    Say "4/7 ComfyUI"
    Expand-Repo "https://github.com/comfyanonymous/ComfyUI/archive/refs/heads/master.zip" "ComfyUI" $Comfy
    if (-not (IsDone "comfy-req")) {
        Invoke-Uv @("pip", "install", "--python", $Py, "-r", (Join-Path $Comfy "requirements.txt"))
        Invoke-Uv @("pip", "install", "--python", $Py, "imageio-ffmpeg", "scipy", "numpy", "pillow", "soundfile")
        Done "comfy-req"
    }

    # ---- 5. Wtyczki: AnimateDiff-Evolved + RIFE (plynne klatki) ----
    Say "5/7 Wtyczki ComfyUI (AnimateDiff, RIFE)"
    $nodes = Join-Path $Comfy "custom_nodes"
    Expand-Repo "https://github.com/Kosinkadink/ComfyUI-AnimateDiff-Evolved/archive/refs/heads/main.zip" "AnimateDiff-Evolved" (Join-Path $nodes "ComfyUI-AnimateDiff-Evolved")
    $vfi = Join-Path $nodes "ComfyUI-Frame-Interpolation"
    Expand-Repo "https://github.com/Fannovel16/ComfyUI-Frame-Interpolation/archive/refs/heads/main.zip" "Frame-Interpolation" $vfi
    if (-not (IsDone "vfi-req")) {
        Invoke-Uv @("pip", "install", "--python", $Py, "-r", (Join-Path $vfi "requirements-no-cupy.txt"))
        Done "vfi-req"
    }
    Expand-Repo "https://github.com/cubiq/ComfyUI_IPAdapter_plus/archive/refs/heads/main.zip" "IPAdapter-plus" (Join-Path $nodes "ComfyUI_IPAdapter_plus")
    $rife = Join-Path $vfi "ckpts\rife\rife47.pth"
    if (-not (Test-Path $rife)) {
        try { Get-File "https://huggingface.co/marduk191/rife/resolve/main/rife47.pth" $rife }
        catch { Info "RIFE pobierze sie przy pierwszym filmie (wtyczka ma wlasne lustra)." }
    }

    # ---- 6. Glos i muzyka (Piper, MusicGen) ----
    Say "6/7 Pakiety dla glosu i muzyki"
    if (-not (IsDone "audio-req")) {
        Invoke-Uv @("pip", "install", "--python", $Py, "transformers", "accelerate", "sentencepiece", "piper-tts")
        Done "audio-req"
    }

    # ---- 7. Modele ----
    if ($NoModels) { Say "7/7 Modele - pominieto (-NoModels)" }
    else {
        Say "7/7 Modele (to najdluzsza czesc)"
        $models = Join-Path $Comfy "models"
        Info "DreamShaper 8 (SD 1.5), ok. 2 GB"
        Get-File "https://huggingface.co/Lykon/DreamShaper/resolve/main/DreamShaper_8_pruned.safetensors" (Join-Path $models "checkpoints\DreamShaper_8_pruned.safetensors")
        Info "Modul ruchu AnimateDiff v2, ok. 1,7 GB"
        Get-File "https://huggingface.co/guoyww/animatediff/resolve/main/mm_sd_v15_v2.ckpt" (Join-Path $models "animatediff_models\mm_sd_v15_v2.ckpt")
        Info "Wzorzec kurczaka (IP-Adapter), ok. 2,5 GB - kurczak wyglada jak na zdjeciu wzorcowym"
        Get-File "https://huggingface.co/h94/IP-Adapter/resolve/main/models/ip-adapter_sd15.safetensors" (Join-Path $models "ipadapter\ip-adapter_sd15.safetensors")
        Get-File "https://huggingface.co/h94/IP-Adapter/resolve/main/models/image_encoder/model.safetensors" (Join-Path $models "clip_vision\CLIP-ViT-H-14-laion2B-s32B-b79K.safetensors")
        Info "Ruchy kamery AnimateDiff (zoom, przesuw, pochylenie), 6 x 74 MB"
        foreach ($cam in @("ZoomIn", "ZoomOut", "PanLeft", "PanRight", "TiltUp", "TiltDown")) {
            Get-File "https://huggingface.co/guoyww/animatediff/resolve/main/v2_lora_$cam.ckpt" (Join-Path $models "animatediff_motion_lora\v2_lora_$cam.ckpt")
        }
        if ($Video) {
            Info "LTX-Video 2B distilled fp8, ok. 4,3 GB"
            Get-File "https://huggingface.co/Lightricks/LTX-Video/resolve/main/ltxv-2b-0.9.8-distilled-fp8.safetensors" (Join-Path $models "checkpoints\ltxv-2b-0.9.8-distilled-fp8.safetensors")
            Info "Enkoder tekstu T5 fp8, ok. 4,7 GB"
            Get-File "https://huggingface.co/comfyanonymous/flux_text_encoders/resolve/main/t5xxl_fp8_e4m3fn.safetensors" (Join-Path $models "text_encoders\t5xxl_fp8_e4m3fn.safetensors")
            Info "Wan 2.1 T2V 1.3B, ok. 2,7 GB"
            $wan = "https://huggingface.co/Comfy-Org/Wan_2.1_ComfyUI_repackaged/resolve/main/split_files"
            Get-File "$wan/diffusion_models/wan2.1_t2v_1.3B_fp16.safetensors" (Join-Path $models "diffusion_models\wan2.1_t2v_1.3B_fp16.safetensors")
            Get-File "$wan/text_encoders/umt5_xxl_fp8_e4m3fn_scaled.safetensors" (Join-Path $models "text_encoders\umt5_xxl_fp8_e4m3fn_scaled.safetensors")
            Get-File "$wan/vae/wan_2.1_vae.safetensors" (Join-Path $models "vae\wan_2.1_vae.safetensors")
        }
    }

    # ---- sprawdzenie ----
    Say "Sprawdzam instalacje"
    $chk = & $Py -c "import torch,sys; print('torch', torch.__version__, '| CUDA', torch.cuda.is_available(), '|', torch.cuda.get_device_name(0) if torch.cuda.is_available() else 'brak karty')"
    Info $chk
    $missing = @()
    foreach ($p in @("ComfyUI\main.py", "venv\Scripts\python.exe", "ComfyUI\custom_nodes\ComfyUI-AnimateDiff-Evolved")) {
        if (-not (Test-Path (Join-Path $StudioDir $p))) { $missing += $p }
    }
    if (-not $NoModels) {
        foreach ($p in @("ComfyUI\models\checkpoints\DreamShaper_8_pruned.safetensors", "ComfyUI\models\animatediff_models\mm_sd_v15_v2.ckpt")) {
            if (-not (Test-Path (Join-Path $StudioDir $p))) { $missing += $p }
        }
    }
    if ($missing.Count) { throw "Brakuje: $($missing -join ', ')" }
    if ($chk -match "CUDA False" -and $null -ne (Get-Command nvidia-smi -ErrorAction SilentlyContinue)) {
        Write-Host "UWAGA: karta NVIDIA jest, ale PyTorch jej nie widzi - zaktualizuj sterownik karty." -ForegroundColor Red
    }
    Done "all"
    Remove-Item -Recurse -Force $Dl -ErrorAction SilentlyContinue
    Write-Host ""
    Write-Host "GOTOWE. Studio graficzne jest zainstalowane w $StudioDir" -ForegroundColor Green
    Write-Host "Chicken AI uruchomi je samo przy pierwszym filmie lub obrazku."
    $code = 0
}
catch {
    Write-Host ""
    Write-Host "BLAD: $($_.Exception.Message)" -ForegroundColor Red
    Write-Host "Szczegoly: $Log. Uruchom ten skrypt ponownie - dokonczy od miejsca przerwania."
    $code = 1
}
try { Stop-Transcript | Out-Null } catch {}
if ($Pause) { Write-Host ""; Read-Host "Nacisnij Enter, aby zamknac to okno" | Out-Null }
exit $code
