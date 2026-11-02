# phase49 照合用: JV-Link から SLOP(坂路)・WOOD(ウッド)の通常データを取り、生のレコードをファイルに保存する(設計 2.1)。
# 32bit の PowerShell で実行する: C:\Windows\SysWOW64\WindowsPowerShell\v1.0\powershell.exe -File scripts\training\jv_fetch.ps1 -FromTime 20251010000000
# - JRA-VAN のサーバーに接続し、C:\ProgramData\JRA-VAN\Data Lab(JV-Link の cache)に書き込む → 実行の直前にユーザーの明示の承認が要る(設計 2.3)。
# - 設定を変えるメソッド(JVSetUIProperties・JVSetServiceKey・JVSetSavePath・JVSetSaveFlag)は呼ばない。option 1(通常データ)だけ。
# - 出力: data/raw/jravan/phase49_verify/{SLOP|WOOD}_{実行の時刻}.txt(1 行 = filename<TAB>レコード、cp932)。git から除外済み。
param(
    [Parameter(Mandatory = $true)][string]$FromTime,
    [string[]]$DataSpecs = @("SLOP", "WOOD"),
    [int]$StatusWaitSec = 1800
)
$ErrorActionPreference = "Stop"
if ([IntPtr]::Size -ne 4) { throw "32bit の PowerShell で実行してください(JV-Link は 32bit の COM)" }
$root = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
$outDir = Join-Path $root "data\raw\jravan\phase49_verify"
New-Item -ItemType Directory -Force $outDir | Out-Null
$sj = [Text.Encoding]::GetEncoding(932)
$stamp = Get-Date -Format "yyyyMMddHHmmss"
$summary = @()

$j = New-Object -ComObject JVDTLab.JVLink
$rc = $j.JVInit("UNKNOWN")
if ($rc -ne 0) { throw "JVInit の戻り値 $rc" }

foreach ($spec in $DataSpecs) {
    $readCount = 0; $downloadCount = 0; $lastTs = ""
    $rc = $j.JVOpen($spec, $FromTime, 1, [ref]$readCount, [ref]$downloadCount, [ref]$lastTs)
    if ($rc -ne 0) { $j.JVClose() | Out-Null; throw "JVOpen($spec) の戻り値 $rc" }
    try {
        # ダウンロードの完了を待つ(JVStatus が downloadcount と一致するまで。仕様書 24 頁)
        $t0 = Get-Date
        while ($downloadCount -gt 0) {
            $st = $j.JVStatus()
            if ($st -lt 0) { throw "JVStatus の戻り値 $st" }
            if ($st -ge $downloadCount) { break }
            if (((Get-Date) - $t0).TotalSeconds -gt $StatusWaitSec) { throw "ダウンロードの待ちが $StatusWaitSec 秒を超えた($st / $downloadCount)" }
            Start-Sleep -Seconds 2
        }
        $path = Join-Path $outDir "${spec}_$stamp.txt"
        $w = New-Object IO.StreamWriter($path, $false, $sj)
        $n = 0; $files = 0; $retry = 0
        try {
            while ($true) {
                $buff = ""; $fname = ""
                $r = $j.JVRead([ref]$buff, 110, [ref]$fname)
                if ($r -gt 0) { $w.WriteLine($fname + "`t" + $buff.TrimEnd("`r", "`n")); $n++; $retry = 0; continue }
                if ($r -eq -1) { $files++; continue }           # 次のファイルへの切り替え
                if ($r -eq 0) { break }                          # 全部読み終わり
                if ($r -eq -3 -and $retry -lt 60) { $retry++; Start-Sleep -Seconds 1; continue }   # ダウンロード中
                throw "JVRead の戻り値 $r"
            }
        } finally { $w.Close() }
        $summary += [pscustomobject]@{ spec = $spec; readcount = $readCount; downloadcount = $downloadCount; lastfiletimestamp = $lastTs; records = $n; files = $files; out = $path }
    } finally {
        $j.JVClose() | Out-Null
    }
}
$summary | ConvertTo-Json | Out-File -Encoding utf8 (Join-Path $outDir "summary_$stamp.json")
$summary | Format-Table -AutoSize | Out-String -Width 200
