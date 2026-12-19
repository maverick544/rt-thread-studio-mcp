# PF9 时序、波形与实时面板

## 只读复核已有证据

只要求核查时保留既有日志。先核对项目、构建时间和固件 SHA-256。服务可用时读 `studio_results(project=P)`，再从两个独立连接各查一次 `studio_panel(project=P,action="status")`。面板未开时报告未运行即可。当前的 `led`、`odr`、`tick` 和 `flips` 取面板结果顶层。`command` 是上次命令回执，显示的灯态可能已经过时。跨两次查询比较同一会话的节拍和固件摘要，交付时省略会话标识和回执。

完整仓库中的离线示例从仓库根目录运行。若只安装了 Skill，请自行提供对应的采样 JSON、CSV 和独立取得的固件摘要。应优先对本地 ELF 使用 `Get-FileHash -Algorithm SHA256`。仓库只分发脱敏后的采样和验收摘要，因此下面读取与该次构建对应的 `expected.json`。脚本不会沿 JSON 中的路径查找文件。

```powershell
$demo = '.\examples\morse-beacon'
$scripts = '.\skills\rt-thread-studio\scripts'
$m = Get-Content -Raw -Encoding UTF8 "$demo\expected.json" | ConvertFrom-Json
$evidence = @('--trace',"$demo\trace.json",'--csv',"$demo\scope.csv",
              '--project',$m.project,'--elf-sha256',$m.elf_sha256)
python -I -B "$scripts\verify_trace.py" @evidence --pattern 600,200,200,200,600,1400 --min-cycles 2 --slack-ticks 0
if ($LASTEXITCODE -ne 0) { throw 'Timing check failed' }
python -I -B "$scripts\show_scope.py" @evidence --check-only
```

两种脚本均接受原始 `studio_trace` 对象、调用器的完整成功响应或 `studio.cmd` 的 `results.studio_trace` 完整成功响应。

离线检查只能说明所给采样与预期时序相容。未访问面板时不要推断其当前状态。离线查看波形去掉 `--check-only` 即可，图形模式需要 Tk。

## 重新采样

1. 取本轮 `studio_verify` 或有效的 `studio_results` 返回的 `elf_sha256`。记录工程名称和摘要。结果过期时先重建再复测。
2. 选择足够长的 `studio_trace`。时长 1,000 至 12,000 毫秒，采样间隔 30 至 400 毫秒，最多 240 点。示例使用 `duration_ms=9580, interval_ms=40`。将其完整 JSON 和对应 CSV 保存。该工具会刷新工程的运行日志。在开始下一次采样前用 `studio_report(project=P,capture=false)` 保留同一批波形，检查返回的 HTML、CSV 摘要和工程名。
3. 使用独立查询得到的固件摘要，显式输入本地 CSV 路径。检查器按内核节拍拟合每个边沿的相邻采样区间。`--pattern` 是从低电平开始，低、高交替的一组正整数 tick，最后一段为高电平。`250,250,250,1250` 对应每 2,000 tick 亮两次。等间隔单闪可用 `500,500`。仅当 `RT_TICK_PER_SECOND=1000` 时一个 tick 才等于一毫秒。
4. 要求至少一个完整周期以及足够密集的采样。验证失败时先查 `missed_flip_estimate`、时钟、固件摘要、样本间隔和目标时序。必要时调整采样窗口后重采。勿为通过测试而放大容差。串行读取寄存器和计数存在先后，发生丢采或回绕时无法从这段数据给出确定结论。

## 如何判断采样足够长

先看输出的 `span_ticks` 和 `complete_cycles`。时长参数按主机毫秒计，输出的节拍来自客机。改变采样间隔可能改变客机实际推进速度。需要两个完整周期时可加 `--min-cycles 2`，仅覆盖一次就会返回失败。每批数据独立核对，不把不同实例首尾拼接。

摩尔斯 K 的低、高交替时长为 `600,200,200,200,600,1400`，总长 3,200 tick。一次实测中 `9580/40` 与 `11980/50` 两组时长和间隔各采 239 点，分别只有 1 和 2 个完整周期。对同一批记录再用错误的 `200,200,600,200,200,1400` 验证，应当被判为不匹配。先保证正确模式通过，再检查反例失败原因，避免把文件缺失当成反例成立。

## 重新采样示例

以下假设 Windows 上使用 PowerShell，当前目录为技能根目录，目标工程已构建、验收，且用户要求采样。此处假定运行的是仓库摩尔斯 K 示例。其他任务需按目标工程和实际节奏设置参数。用新的、空的临时目录保存这次 JSON。原生 MCP 也可将返回对象直接保存为 UTF-8。

```powershell
$P = 'RTT_Beacon'
$cli = '.\scripts\studio_mcp.py'
$proof = python -I -B $cli call studio_results --project $P | ConvertFrom-Json
if (-not $proof.ok -or -not $proof.result.all_passed) { throw 'Run studio_verify first' }
$sha = $proof.result.elf_sha256
$capture = @{duration_ms=11980;interval_ms=50} | ConvertTo-Json -Compress |
    python -I -B $cli call studio_trace --project $P --json-file - | ConvertFrom-Json
if (-not $capture.ok -or $capture.result.elf_sha256 -ne $sha) { throw 'Check the trace' }
$report = @{capture=$false} | ConvertTo-Json -Compress |
    python -I -B $cli call studio_report --project $P --json-file - | ConvertFrom-Json
if (-not $report.ok -or $report.result.elf_sha256 -ne $sha -or $capture.result.csv_sha256 -ne $report.result.sha256.'scope.csv') { throw 'Wrong report' }
$tmp = New-Item -ItemType Directory -Path (Join-Path ([IO.Path]::GetTempPath()) ([guid]::NewGuid().ToString('N')))
$json = Join-Path $tmp.FullName 'trace.json'
[IO.File]::WriteAllText($json, ($capture.result | ConvertTo-Json -Depth 20), [Text.UTF8Encoding]::new($false))
$csv = $report.result.csv
$evidence = @('--trace',$json,'--csv',$csv,'--project',$P,'--elf-sha256',$sha)
python -I -B .\scripts\verify_trace.py @evidence --pattern 600,200,200,200,600,1400 --slack-ticks 0
```

## 真正显示窗口

- `studio_panel(project=P,action="status")` 先检查面板归属。如果没有面板并要求启动，使用 `studio_panel(project=P,action="open")`。要跨会话保留，按 [工程操作](workflows.md) 使用已安装的 `studio.cmd`。不要把启动时一次结果当成持续运行证明，隔几秒从新连接查询状态并核对 `running`、`latest_image`、`stale_sample`、`tick` 和固件摘要。
- 自带的 `show_scope.py` 需要 Tk。先 `python -I -B .\scripts\show_scope.py @evidence --check-only`，然后以持久桌面进程执行同一命令并去掉 `--check-only`。Windows 可以使用带 Tk 的 `pythonw.exe`。避免关闭启动宿主时一并杀掉窗口。波形支持鼠标和左右方向键。若无 Tk，打开报告返回的已核验 HTML，也能逐点读数。
- 用户要看当前面板内的操作时，在同一会话中调用 `studio_panel(project=P,action="capture")`。核对 `session_id`、`elf_sha256`、最近样本和命令应答，打开返回的 `html`。这是最近最多 240 点的有限记录，关闭面板后只保留已导出的文件。未执行过命令时不推断命令响应。记录中的主机发送时刻和固件 tick 是两套时间基准。
- `studio_trace` 与 `show_scope.py` 展示独立采样，切换当前面板不会改写旧波形。不要把面板的 JSON 或 CSV 当作 `verify_trace.py` 的输入。
