# phase242 速報オッズを 1 レース分、複数の券種まとめて JVRTOpen で取り、生のレコードを券種ごとのファイルに保存する。
# scripts/jvodds/jv_rt_fetch.ps1 の写し(JVInit 1 回、券種ごとに JVRTOpen → JVRead → JVClose)。32bit の PowerShell で実行する。
# - 設定を変えるメソッド(JVSetUIProperties・JVSetServiceKey・JVSetSavePath・JVSetSaveFlag)・JVFiledelete は呼ばない。
# - 速報系(JVRTOpen)は受信の完了の後に返るので JVStatus の待ちは無い(JV-Link 仕様 23 頁)。
param(
    [Parameter(Mandatory = $true)][string]$Key,
    [Parameter(Mandatory = $true)][string]$RawPrefix,   # 券種ごとに <RawPrefix>_<券種>.txt
    [Parameter(Mandatory = $true)][string]$SummaryPath,
    [string]$Specs = "0B31,0B32,0B34"
)
$ErrorActionPreference = "Stop"
$sj = [Text.Encoding]::GetEncoding(932)
$bufOf = @{ "0B31" = 1100; "0B32" = 2100; "0B34" = 4100 }   # O1 962・O2 2042・O4 4031 バイト
function Now-Text { (Get-Date).ToString("yyyy-MM-ddTHH:mm:ss.fffzzz") }
$s = [ordered]@{ key = $Key; started = (Now-Text); init_rc = $null; exception = $null; specs = [ordered]@{}; ended = $null }
function Save-Summary {
    $s.ended = Now-Text
    [IO.File]::WriteAllText($SummaryPath, ($s | ConvertTo-Json -Compress -Depth 5), (New-Object Text.UTF8Encoding($false)))
}
$j = $null
try {
    if ([IntPtr]::Size -ne 4) { throw "32bit の PowerShell で実行してください" }
    $j = New-Object -ComObject JVDTLab.JVLink
    $s.init_rc = $j.JVInit("UNKNOWN")
    if ($s.init_rc -ne 0) { return }
    foreach ($spec in ($Specs -split ",")) {
        $r = [ordered]@{ open_rc = $null; read_rc = $null; read_retry_exceeded = $false; records = 0; files = 0; exception = $null;
            started = (Now-Text); ended = $null }
        $s.specs[$spec] = $r
        $w = $null
        try {
            $r.open_rc = $j.JVRTOpen($spec, $Key)
            if ($r.open_rc -eq 0) {
                $fs = New-Object IO.FileStream(($RawPrefix + "_" + $spec + ".txt"), [IO.FileMode]::CreateNew)   # 上書きしない
                $w = New-Object IO.StreamWriter($fs, $sj)
                $size = $bufOf[$spec]
                if ($null -eq $size) { $size = 4100 }
                $retry = 0
                while ($true) {
                    $buff = ""; $fname = ""
                    $n = $j.JVRead([ref]$buff, $size, [ref]$fname)
                    if ($n -gt 0) { $w.WriteLine($fname + "`t" + $buff.TrimEnd("`r", "`n")); $r.records++; $retry = 0; continue }
                    if ($n -eq -1) { $r.files++; continue }
                    if ($n -eq -3) { if ($retry -lt 60) { $retry++; Start-Sleep -Seconds 1; continue } else { $r.read_retry_exceeded = $true; $r.read_rc = -3; break } }
                    $r.read_rc = $n
                    break
                }
            }
        } catch {
            $r.exception = $_.Exception.Message
        } finally {
            if ($null -ne $w) { $w.Close() }
            if ($null -ne $r.open_rc) { try { $j.JVClose() | Out-Null } catch {} }
            $r.ended = Now-Text
        }
    }
} catch {
    $s.exception = $_.Exception.Message
} finally {
    Save-Summary
}
