# phase197 D5: JV-Link の保存先などのプロパティを読むだけで記録する(32bit の PowerShell)。
# 設定を変えるメソッド(JVSetUIProperties・JVSetServiceKey・JVSetSavePath・JVSetSaveFlag)・JVFiledelete は呼ばない。JVOpen もしない。
param([Parameter(Mandatory = $true)][string]$SummaryPath)
$ErrorActionPreference = "Stop"
$s = [ordered]@{ init_rc = $null; m_savepath = $null; m_saveflag = $null; m_JVLinkVersion = $null; exception = $null }
try {
    if ([IntPtr]::Size -ne 4) { throw "32bit の PowerShell で実行してください" }
    $j = New-Object -ComObject JVDTLab.JVLink
    $s.init_rc = $j.JVInit("UNKNOWN")
    $s.m_savepath = $j.m_savepath
    $s.m_saveflag = $j.m_saveflag
    $s.m_JVLinkVersion = $j.m_JVLinkVersion
} catch {
    $s.exception = $_.Exception.Message
} finally {
    [IO.File]::WriteAllText($SummaryPath, ($s | ConvertTo-Json -Compress), (New-Object Text.UTF8Encoding($false)))
}
