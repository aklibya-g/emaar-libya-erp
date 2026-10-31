# v2.108 - مشغّل نظام اعمار ليبيا ERP (اختصار سطح المكتب)
# 1) يستخدم المنفذ القديم 5000 فقط، ولا يمسّ أي سيرفر آخر يعمل على منفذ مختلف.
# 2) إن كان السيرفر يعمل مسبقاً على 5000 يفتح المتصفح مباشرة بدل تشغيل نسخة ثانية.
# 3) إن كان المنفذ 5000 محجوزاً من برنامج آخر يتوقف ويُخبر المستخدم (بدون قتل أي عملية).
# 4) يفتح الموقع في المتصفح محلياً، ويُظهر أيضاً عنوان الشبكة المحلية.

$ErrorActionPreference = 'Continue'

$RepoRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
$Port     = 5000
$LocalUrl = "http://127.0.0.1:$Port/"
$PyExe    = 'C:\windows\py.exe'
if (-not (Test-Path $PyExe)) { $PyExe = 'python' }

function Test-PortOpen {
    param([int]$P)
    try {
        $client = New-Object Net.Sockets.TcpClient
        $iar = $client.BeginConnect('127.0.0.1', $P, $null, $null)
        if (-not $iar.AsyncWaitHandle.WaitOne(500)) { $client.Close(); return $false }
        $client.EndConnect($iar)
        $client.Close()
        return $true
    } catch { return $false }
}

function Test-EmaarApp {
    param([int]$P)
    try {
        $resp = Invoke-WebRequest -Uri "http://127.0.0.1:$P/auth/login" -UseBasicParsing -TimeoutSec 8
        if ($resp.StatusCode -ne 200) { return $false }
        return ($resp.Content -match 'emaar')
    } catch { return $false }
}

Write-Host ''
Write-Host '  نظام اعمار ليبيا ERP  -  المنفذ 5000' -ForegroundColor Cyan
Write-Host '  --------------------------------------' -ForegroundColor DarkGray

# --- الحالة 1: التطبيق يعمل مسبقاً على 5000 ---
if (Test-PortOpen $Port) {
    if (Test-EmaarApp $Port) {
        Write-Host '  السيرفر يعمل بالفعل على المنفذ 5000 - جارٍ فتح المتصفح...' -ForegroundColor Green
        Start-Process $LocalUrl
        Start-Sleep -Seconds 2
        exit 0
    }
    Write-Host ''
    Write-Host "  تحذير: المنفذ $Port محجوز من برنامج آخر (وليس نظام اعمار)." -ForegroundColor Yellow
    Write-Host '  لم يتم إيقاف أي عملية. أغلق البرنامج الذي يستخدم المنفذ 5000 ثم أعد المحاولة.' -ForegroundColor Yellow
    Write-Host ''
    Start-Sleep -Seconds 8
    exit 2
}

# --- الحالة 2: تشغيل السيرفر ---
Write-Host '  جارٍ تشغيل السيرفر...' -ForegroundColor Yellow
$server = Start-Process -FilePath $PyExe -ArgumentList 'start_server.py' `
    -WorkingDirectory $RepoRoot -WindowStyle Minimized -PassThru
if (-not $server) {
    Write-Host '  تعذّر تشغيل السيرفر (لم يتم العثور على Python).' -ForegroundColor Red
    Start-Sleep -Seconds 8
    exit 1
}

$ready = $false
for ($i = 0; $i -lt 60; $i++) {
    Start-Sleep -Milliseconds 700
    if (Test-EmaarApp $Port) { $ready = $true; break }
    if ($server.HasExited) { break }
}

if (-not $ready) {
    Write-Host '  لم يستجب السيرفر خلال 45 ثانية. راجع ملف data\server_live_err.txt' -ForegroundColor Red
    Write-Host ''
    Start-Sleep -Seconds 10
    exit 1
}

Write-Host '  تم التشغيل بنجاح.' -ForegroundColor Green
Start-Process $LocalUrl

# --- عناوين الشبكة المحلية (اختياري: للهاتف أو جهاز آخر) ---
$lanIps = @()
try {
    $lanIps = Get-NetIPAddress -AddressFamily IPv4 -ErrorAction Stop |
        Where-Object { $_.IPAddress -notlike '127.*' -and $_.IPAddress -notlike '169.254.*' } |
        Select-Object -ExpandProperty IPAddress -Unique
} catch {}
if ($lanIps.Count -gt 0) {
    Write-Host ''
    Write-Host '  من أجهزة الشبكة نفسها:' -ForegroundColor DarkGray
    foreach ($ip in $lanIps) { Write-Host "    http://${ip}:$Port/" -ForegroundColor DarkGray }
}
Write-Host '  (نافذة السيرفر مفتوحة مصغّرة - لا تغلقها أثناء العمل)' -ForegroundColor DarkGray
Write-Host ''
Start-Sleep -Seconds 4
exit 0
