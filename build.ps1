$ErrorActionPreference = "Stop"
Set-Location -Path $PSScriptRoot

if (-not (Test-Path ".venv")) {
    py -3.14 -m venv .venv
}
.\.venv\Scripts\python.exe -m pip install --upgrade pip
.\.venv\Scripts\python.exe -m pip install PySide6 pyinstaller Pillow

.\.venv\Scripts\pyinstaller.exe --noconfirm --clean --onefile --noconsole `
    --name "UU自定义屏保" --icon "assets\icon.ico" `
    --hidden-import agent --hidden-import PIL.Image --hidden-import PIL.ImageOps app.py

Write-Host "打包完成：dist\UU自定义屏保.exe"
