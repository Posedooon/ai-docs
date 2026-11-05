# phase163: JV-Link 蓄積系 RACE を範囲つきで 1 回取り、RA・SE・HR・O1 の生のレコードだけをファイルに保存する(設計 D5・D5'・D5'')。
# 32bit の PowerShell で実行する(JV-Link は 32bit の COM)。scripts/training/jv_fetch.ps1 と同じ作法。
# - 設定を変えるメソッド(JVSetUIProperties・JVSetServiceKey・JVSetSavePath・JVSetSaveFlag)・JVFiledelete は呼ばない。
# - FromTime は "開始-終了"(YYYYMMDDhhmmss-YYYYMMDDhhmmss)。JV-Link 仕様 18 頁: 範囲の外のファイルは落ちてこない。
# - -CountOnly なら JVOpen の戻り値・readcount・downloadcount だけを記録して JVClose する(D5' の試し)。
# - 残す種別は -Keep(既定 RA,SE,HR,O1)。他(H1/H6/O2〜O6/WF/JG 等)は数えるだけで書かない。
# - 実行の直前にユーザーの明示の承認が要る(JRA-VAN のサーバーに接続し、JV-Link の cache に書く)。
param(
    [Parameter(Mandatory = $true)][string]$FromTime,
    [Parameter(Mandatory = $true)][string]$RawPath,
    [Parameter(Mandatory = $true)][string]$SummaryPath,
    [string]$DataSpec = "RACE",
    [int]$Option = 1,
    [switch]$CountOnly,
    [string[]]$Keep = @("RA", "SE", "HR", "O1"),
    [int]$BufSize = 110000,   # RACE の最大は H6(3連単票数)の 102890 バイト。足りないと JVRead が失敗する
    [int]$StatusWaitSec = 7200
)
$ErrorActionPreference = "Stop"
$Keep = @($Keep | ForEach-Object { $_ -split "," } | Where-Object { $_ })   # python から -Keep "UM,KS,CH" で渡す(-File では配列にならない。phase217)
$sj = [Text.Encoding]::GetEncoding(932)
$s = [ordered]@{ spec = $DataSpec; fromtime = $FromTime; option = $Option; count_only = [bool]$CountOnly;
    started = (Get-Date).ToString("yyyy-MM-ddTHH:mm:ss.fffzzz"); init_rc = $null; open_rc = $null; readcount = $null; downloadcount = $null;
    lastfiletimestamp = $null; status_last = $null; status_wait_sec = $null; read_rc = $null; read_retry_exceeded = $false;
    records = 0; kept = 0; files = 0; by_type = [ordered]@{}; exception = $null; ended = $null }
function Save-Summary {
    $s.ended = (Get-Date).ToString("yyyy-MM-ddTHH:mm:ss.fffzzz")
    [IO.File]::WriteAllText($SummaryPath, ($s | ConvertTo-Json -Compress -Depth 4), (New-Object Text.UTF8Encoding($false)))
}
$j = $null
$w = $null
try {
    if ([IntPtr]::Size -ne 4) { throw "32bit の PowerShell で実行してください" }
    if ($FromTime -notmatch '^\d{14}(-\d{14})?$') { throw "FromTime は YYYYMMDDhhmmss か YYYYMMDDhhmmss-YYYYMMDDhhmmss の形" }
    if (Test-Path $RawPath) { throw "生のファイルが既にある(上書きしない): $RawPath" }
    $j = New-Object -ComObject JVDTLab.JVLink
    $s.init_rc = $j.JVInit("UNKNOWN")
    if ($s.init_rc -ne 0) { return }
    $readCount = 0; $downloadCount = 0; $lastTs = ""
    $s.open_rc = $j.JVOpen($DataSpec, $FromTime, $Option, [ref]$readCount, [ref]$downloadCount, [ref]$lastTs)
    $s.readcount = $readCount; $s.downloadcount = $downloadCount; $s.lastfiletimestamp = $lastTs
    if ($s.open_rc -ne 0) { return }
    if ($CountOnly) { return }
    # ダウンロードの完了を待つ(JVStatus が downloadcount に届くまで。仕様書 24 頁)
    $t0 = Get-Date
    while ($downloadCount -gt 0) {
        $st = $j.JVStatus()
        $s.status_last = $st
        if ($st -lt 0) { throw "JVStatus の戻り値 $st" }
        if ($st -ge $downloadCount) { break }
        if (((Get-Date) - $t0).TotalSeconds -gt $StatusWaitSec) { throw "ダウンロードの待ちが $StatusWaitSec 秒を超えた($st / $downloadCount)" }
        Start-Sleep -Seconds 5
    }
    $s.status_wait_sec = [int]((Get-Date) - $t0).TotalSeconds
    $fs = New-Object IO.FileStream($RawPath, [IO.FileMode]::CreateNew)
    $w = New-Object IO.StreamWriter($fs, $sj)
    $retry = 0
    while ($true) {
        $buff = ""; $fname = ""
        $r = $j.JVRead([ref]$buff, $BufSize, [ref]$fname)
        if ($r -gt 0) {
            $s.records++; $retry = 0
            $t = $buff.Substring(0, 2)
            if ($s.by_type.Contains($t)) { $s.by_type[$t]++ } else { $s.by_type[$t] = 1 }
            if ($Keep -contains $t) { $w.WriteLine($fname + "`t" + $buff.TrimEnd("`r", "`n")); $s.kept++ }
            continue
        }
        if ($r -eq -1) { $s.files++; continue }           # 次のファイルへ
        if ($r -eq 0) { $s.read_rc = 0; break }           # 全部読み終わり
        if ($r -eq -3) { if ($retry -lt 120) { $retry++; Start-Sleep -Seconds 1; continue } else { $s.read_retry_exceeded = $true; $s.read_rc = -3; break } }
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
