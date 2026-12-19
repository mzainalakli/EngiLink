# Membangun EngiLink.exe (GUI) dan engilink-server.exe (MCP). Dipakai CI dan workflow rilis.
# Jalankan dari akar repo:  pwsh packaging/build.ps1
$ErrorActionPreference = "Stop"

function Invoke-Native {
    param([string]$Exe, [string[]]$Arguments)
    & $Exe @Arguments
    if ($LASTEXITCODE -ne 0) { throw "$Exe gagal (kode $LASTEXITCODE)" }
}

Remove-Item -Recurse -Force build, dist -ErrorAction SilentlyContinue

# 1) Server MCP: konsol, dipakai lewat stdio oleh Claude Code.
Invoke-Native python @(
    "-m", "PyInstaller", "--noconfirm", "--clean", "--console",
    "--name", "engilink-server", "--paths", "src",
    "--copy-metadata", "mcp",
    "--hidden-import", "pythoncom", "--hidden-import", "pywintypes",
    "--hidden-import", "win32com.client",
    "src/engilink/launch_server.py"
)

# 2) Aplikasi jendela: pywebview (WebView2) + xterm.js + ConPTY (pywinpty).
Invoke-Native python @(
    "-m", "PyInstaller", "--noconfirm", "--clean", "--windowed",
    "--name", "EngiLink", "--paths", "src",
    "--add-data", "src/engilink/webui;engilink/webui",
    "--collect-all", "webview", "--collect-all", "winpty",
    "--collect-all", "pythonnet", "--collect-all", "clr_loader",
    "--hidden-import", "clr",
    "--collect-all", "pypdfium2", "--collect-all", "pypdfium2_raw",
    "--collect-submodules", "ezdxf", "--hidden-import", "openpyxl",
    "--copy-metadata", "mcp", "--copy-metadata", "keyring",
    "--hidden-import", "keyring.backends.Windows", "--collect-submodules", "win32ctypes",
    "--hidden-import", "pythoncom", "--hidden-import", "pywintypes",
    "--hidden-import", "win32com.client",
    "src/engilink/launch_gui.py"
)

Write-Host "Build selesai:"
Get-ChildItem dist | ForEach-Object { Write-Host " - $($_.FullName)" }
