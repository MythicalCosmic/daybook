@echo off
rem koz-agent with ONNX Runtime GPU in its own environment .venv-gpu (see koz-gpu).
set "UV_PROJECT_ENVIRONMENT=%~dp0.venv-gpu"
uv run --project "%~dp0." --no-group cpu --group gpu koz-agent %*
