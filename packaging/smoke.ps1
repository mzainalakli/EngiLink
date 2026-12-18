# Uji asap hasil build (jalankan setelah build.ps1, dari akar repo).
$ErrorActionPreference = "Stop"

Write-Host "== Server MCP =="
python packaging/smoke_test.py dist\engilink-server\engilink-server.exe
if ($LASTEXITCODE -ne 0) { throw "uji server gagal" }

Write-Host "== Aplikasi GUI (jendela, xterm.js, jembatan, PTY) =="
$log = Join-Path $env:TEMP "engilink-selftest.txt"
Remove-Item $log -ErrorAction SilentlyContinue
$p = Start-Process -FilePath dist\EngiLink\EngiLink.exe -ArgumentList "--selftest" -PassThru
$null = $p.Handle
if (-not $p.WaitForExit(180000)) {
    $p.Kill()
    if (Test-Path $log) { Get-Content $log }
    throw "selftest GUI tidak selesai dalam 180 detik"
}
if (Test-Path $log) { Get-Content $log } else { Write-Host "(tidak ada log selftest)" }
if ($p.ExitCode -ne 0) { throw "selftest GUI gagal (kode $($p.ExitCode))" }
Write-Host "Semua uji asap lulus."
