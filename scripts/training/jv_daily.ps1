# phase50 毎日の取得(設計 reports/phase50_training_fetch_trial_design.md 4.1・11.3)。取得だけを行い、戻り値をそのまま要約に書く。
# 分類・状態・ログ・ハッシュは Python(scripts/training/daily.py)が行う。32bit の PowerShell で実行する。
# - JRA-VAN のサーバーに接続し、C:\ProgramData\JRA-VAN\Data Lab(JV-Link の cache)に書く(ユーザーの承認 2026-10-10)。
# - 設定を変えるメソッド(JVSetUIProperties・JVSetServiceKey・JVSetSavePath・JVSetSaveFlag)・JVFiledelete は呼ばない。option 1 だけ。
param(
    [Parameter(Mandatory = $true)][string]$DataSpec,
    [Parameter(Mandatory = $true)][string]$FromTime,
    [Parameter(Mandatory = $true)][string]$RawPath,
    [Parameter(Mandatory = $true)][string]$SummaryPath,
    [int]$StatusWaitSec = 1800
)
$ErrorActionPreference = "Stop"
$sj = [Text.Encoding]::GetEncoding(932)
$s = [ordered]@{ spec = $DataSpec; fromtime = $FromTime; started = (Get-Date).ToString("yyyy-MM-ddTHH:mm:ss.fffzzz");
    init_rc = $null; open_rc = $null; readcount = $null; downloadcount = $null; lastfiletimestamp = $null;
    status_rc = $null; status_timeout = $false; read_rc = $null; read_retry_exceeded = $false;
    records = 0; files = 0; max_file_ts = $null; exception = $null; ended = $null }
function Save-Summary {
    $s.ended = (Get-Date).ToString("yyyy-MM-ddTHH:mm:ss.fffzzz")
    [IO.File]::WriteAllText($SummaryPath, ($s | ConvertTo-Json -Compress), (New-Object Text.UTF8Encoding($false)))
}
$j = $null
$w = $null
try {
    if ([IntPtr]::Size -ne 4) { throw "32bit の PowerShell で実行してください" }
    $j = New-Object -ComObject JVDTLab.JVLink
    $s.init_rc = $j.JVInit("UNKNOWN")
    if ($s.init_rc -ne 0) { return }
    $readCount = 0; $downloadCount = 0; $lastTs = ""
    $s.open_rc = $j.JVOpen($DataSpec, $FromTime, 1, [ref]$readCount, [ref]$downloadCount, [ref]$lastTs)
    $s.readcount = $readCount; $s.downloadcount = $downloadCount; $s.lastfiletimestamp = $lastTs
    if ($s.open_rc -ne 0) { return }
    $t0 = Get-Date
    while ($downloadCount -gt 0) {
        $st = $j.JVStatus()
        $s.status_rc = $st
        if ($st -lt 0) { return }
        if ($st -ge $downloadCount) { break }
        if (((Get-Date) - $t0).TotalSeconds -gt $StatusWaitSec) { $s.status_timeout = $true; return }
        Start-Sleep -Seconds 2
    }
    $fs = New-Object IO.FileStream($RawPath, [IO.FileMode]::CreateNew)   # 上書きしない
    $w = New-Object IO.StreamWriter($fs, $sj)
    $retry = 0
    while ($true) {
        $buff = ""; $fname = ""
        $r = $j.JVRead([ref]$buff, 110, [ref]$fname)
        if ($r -gt 0) {
            $w.WriteLine($fname + "`t" + $buff.TrimEnd("`r", "`n")); $s.records++; $retry = 0
            if ($fname -match '(\d{14})\.jvd$') { if ($null -eq $s.max_file_ts -or $Matches[1] -gt $s.max_file_ts) { $s.max_file_ts = $Matches[1] } }
            continue
        }
        if ($r -eq -1) { $s.files++; continue }
        if ($r -eq -3) { if ($retry -lt 60) { $retry++; Start-Sleep -Seconds 1; continue } else { $s.read_retry_exceeded = $true; $s.read_rc = -3; break } }
        $s.read_rc = $r
        break
    }
} catch {
    $s.exception = $_.Exception.Message
} finally {
    if ($null -ne $w) { $w.Close() }
    if ($null -ne $j -and $null -ne $s.open_rc) { try { $j.JVClose() | Out-Null } catch {} }
    Save-Summary
}
