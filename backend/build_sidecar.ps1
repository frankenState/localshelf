# Builds the Python engine as a PyInstaller onedir bundle.
# onedir (not onefile) keeps cold start near 0.2 s instead of extracting
# ~200 MB into %TEMP% on every launch.
#
#   powershell -ExecutionPolicy Bypass -File backend/build_sidecar.ps1

param(
    [string]$Name = "localshelf-engine",
    [switch]$SkipInstall
)

$ErrorActionPreference = "Stop"
$backend = $PSScriptRoot
$venvPython = Join-Path $backend ".venv\Scripts\python.exe"
$embedder = Join-Path $backend "assets\embedder"
$ocr = Join-Path $backend "assets\ocr"

# A release must index without a network, so the ONNX weights ride along.
if (-not (Test-Path (Join-Path $embedder "model_optimized.onnx"))) {
    throw "Bundled embedding weights missing. Run: backend/.venv/Scripts/python backend/fetch_embedder.py"
}

# Same promise for Scan & Import: the three PP-OCRv6/cls models are shipped.
if (-not (Test-Path (Join-Path $ocr "PP-OCRv6_rec_small.onnx"))) {
    throw "Bundled OCR weights missing. Run: backend/.venv/Scripts/python backend/fetch_ocr.py"
}

if (-not (Test-Path $venvPython)) {
    throw "Python venv missing. Run: python -m venv backend/.venv; backend/.venv/Scripts/pip install -r backend/requirements.txt"
}

if (-not $SkipInstall) {
    & $venvPython -m pip install --upgrade pyinstaller
    if ($LASTEXITCODE -ne 0) { throw "Failed to install PyInstaller." }
}

# llama_cpp loads its llama.cpp DLLs with ctypes at runtime, which PyInstaller
# cannot see by itself. Bundle the whole package when it is installed, or an
# installed app would answer chat with "No inference engine is ready".
$llamaCppArgs = @()
if (Test-Path (Join-Path $backend ".venv\Lib\site-packages\llama_cpp")) {
    $llamaCppArgs += @("--collect-all", "llama_cpp")
}

Push-Location $backend
try {
    & $venvPython -m PyInstaller `
        --noconfirm --clean --onedir `
        --name $Name `
        --console `
        --exclude-module tkinter `
        --exclude-module matplotlib `
        --exclude-module scipy `
        --exclude-module pytest `
        --exclude-module IPython `
        --exclude-module torch `
        --collect-submodules uvicorn `
        --collect-submodules fitz `
        --collect-binaries onnxruntime `
        --collect-data fastembed `
        --collect-binaries cv2 `
        --collect-data rapidocr `
        --add-data "$embedder;assets/embedder" `
        --add-data "$ocr;assets/ocr" `
        --hidden-import uvicorn.logging `
        --hidden-import uvicorn.loops.auto `
        --hidden-import uvicorn.protocols.http.auto `
        --hidden-import uvicorn.protocols.websockets.auto `
        --hidden-import uvicorn.lifespan.on `
        --hidden-import multipart `
        --hidden-import rapidocr `
        $llamaCppArgs `
        server.py
    if ($LASTEXITCODE -ne 0) { throw "PyInstaller build failed." }
}
finally {
    Pop-Location
}

Write-Host ""
Write-Host "Engine bundle: $backend\dist\$Name\$Name.exe"
Write-Host "Next: PACKAGE.cmd (or: cargo tauri build)"
