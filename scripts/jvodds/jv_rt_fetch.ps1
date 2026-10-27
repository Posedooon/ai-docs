# phase130 時系列オッズ(0B41)を 1 レース分 JVRTOpen で取り、生のレコードをファイルに保存する(設計 3・6 章)。
# 32bit の PowerShell で実行する(JV-Link は 32bit の COM)。scripts/training/jv_daily.ps1 と同じ作法。
# - 設定を変えるメソッド(JVSetUIProperties・JVSetServiceKey・JVSetSavePath・JVSetSaveFlag)・JVFiledelete は呼ばない。
# - 速報系(JVRTOpen)は受信の完了の後に返るので JVStatus の待ちは無い(JV-Link 仕様 23 頁)。
param(
    [Parameter(Mandatory = $true)][string]$Key,
    [Parameter(Mandatory = $true)][string]$RawPath,
    [Parameter(Mandatory = $true)][string]$SummaryPath,
    [string]$DataSpec = "0B41",
    [int]$BufSize = 1100   # JVRead のバッファ(バイト)。O1 は 962。段 3 の RA は 1272 なので 0B15・0B12 では 2048 を渡す
)
$ErrorActionPreference = "Stop"
$sj = [Text.Encoding]::GetEncoding(932)
$s = [ordered]@{ spec = $DataSpec; key = $Key; started = (Get-Date).ToString("yyyy-MM-ddTHH:mm:ss.fffzzz");
    init_rc = $null; open_rc = $null; read_rc = $null; read_retry_exceeded = $false; records = 0; files = 0; exception = $null; ended = $null }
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
    $s.open_rc = $j.JVRTOpen($DataSpec, $Key)
    if ($s.open_rc -ne 0) { return }
    $fs = New-Object IO.FileStream($RawPath, [IO.FileMode]::CreateNew)   # 上書きしない
    $w = New-Object IO.StreamWriter($fs, $sj)
    $retry = 0
    while ($true) {
        $buff = ""; $fname = ""
        $r = $j.JVRead([ref]$buff, $BufSize, [ref]$fname)
        if ($r -gt 0) { $w.WriteLine($fname + "`t" + $buff.TrimEnd("`r", "`n")); $s.records++; $retry = 0; continue }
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
