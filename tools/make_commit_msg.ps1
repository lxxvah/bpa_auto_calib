param(
    [string]$Out = "$env:TEMP\bpa_commit_msg.txt",
    [string]$Subject = ""
)

# 根据暂存区改动自动生成提交说明（更新点），供 push.bat 使用
$ErrorActionPreference = "Stop"

# git 输出为 UTF-8，显式按 UTF-8 解码，避免中文文件名乱码
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$OutputEncoding = [System.Text.Encoding]::UTF8

function Get-GroupName([string]$path) {
    $parts = $path -split "/"
    if ($parts.Count -le 1) { return "根目录" }
    switch ($parts[0]) {
        "ui_qt"  { return "界面交互" }
        "engine" { return "校准引擎" }
        "device" { return "设备通信" }
        "report" { return "报告生成" }
        "config" { return "配置数据" }
        "sdk"    { return "BPA700 SDK" }
        "tests"  { return "测试用例" }
        "tools"  { return "辅助工具" }
        "docs"   { return "文档截图" }
        "vendor" { return "第三方依赖" }
        default  { return $parts[0] }
    }
}

$lines = @(git -c core.quotepath=false diff --cached --name-status)
if ($lines.Count -eq 0) {
    $utf8Empty = New-Object System.Text.UTF8Encoding($false)
    [System.IO.File]::WriteAllText($Out, "chore: 无变更", $utf8Empty)
    exit 2
}

$entries = @()
foreach ($line in $lines) {
    if (-not $line.Trim()) { continue }
    $parts = $line -split "`t"
    if ($parts.Count -lt 2) { continue }
    $path = $parts[$parts.Count - 1]
    $entries += [pscustomobject]@{
        Status = $parts[0]
        Name   = ($path -split "/")[-1]
        Group  = (Get-GroupName $path)
    }
}

$add = @($entries | Where-Object { $_.Status -like "A*" }).Count
$del = @($entries | Where-Object { $_.Status -like "D*" }).Count
$mod = $entries.Count - $add - $del
$stamp = Get-Date -Format "yyyy-MM-dd HH:mm"

if (-not $Subject) { $Subject = "chore: 自动更新 $stamp" }

$sb = New-Object System.Text.StringBuilder
[void]$sb.AppendLine($Subject)
[void]$sb.AppendLine("")
[void]$sb.AppendLine("更新点：")
[void]$sb.AppendLine(("- 共 {0} 个文件：新增 {1} / 修改 {2} / 删除 {3}" -f $entries.Count, $add, $mod, $del))
foreach ($g in ($entries | Group-Object Group | Sort-Object Count -Descending)) {
    $names = @($g.Group | ForEach-Object { $_.Name })
    $shown = @($names | Select-Object -First 6)
    $more = ""
    if ($names.Count -gt 6) { $more = " 等 $($names.Count) 个" }
    [void]$sb.AppendLine(("- {0}：{1}{2}" -f $g.Name, ($shown -join "、"), $more))
}
[void]$sb.AppendLine("")
[void]$sb.AppendLine("生成时间：$stamp")

$utf8 = New-Object System.Text.UTF8Encoding($false)
[System.IO.File]::WriteAllText($Out, $sb.ToString(), $utf8)
Write-Output $Out
