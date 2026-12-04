# NBA 定时任务注册脚本 — 直接复制运行
# 本地: 10:00, 15:00, 16:00 (电脑开机自动跑)
# 云端: 14:00, 18:00, 20:30, 21:30 (GitHub Actions 自动跑, 21:30 跑完发邮件)

# ===== 本地 Windows 定时任务 =====
$batPath = "C:\Users\admin\.local\share\TeleAgent\TeleAgent的工作空间\NBA项目\NBA每日全流程.bat"
$workDir = "C:\Users\admin\.local\share\TeleAgent\TeleAgent的工作空间\NBA项目"

foreach ($time in @("10:00", "15:00", "16:00")) {
    $taskName = "NBA每日全流程-$time"
    $action = New-ScheduledTaskAction -Execute $batPath -WorkingDirectory $workDir
    $trigger = New-ScheduledTaskTrigger -Daily -At $time
    $settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable
    Register-ScheduledTask -TaskName $taskName -Action $action -Trigger $trigger -Settings $settings -Force -Description "NBA预测每日全流程 $time"
    Write-Host "✅ 已注册: $taskName ($time)"
}

Write-Host "`n===== 本地定时任务注册完成 ====="
Write-Host "任务将在每天 10:00, 15:00, 16:00 自动运行"
Write-Host "电脑关机时错过的时间，开机后会自动补跑"
Write-Host ""
