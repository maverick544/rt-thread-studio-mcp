# Studio MCP 操作与判据

下文用 `P` 表示本次目标工程的确切名称，`F` 表示工程相对路径。调用示意采用具名参数，实际通过 MCP 传 JSON 对象。布尔值用 `true`、`false`。凡支持 `project` 的工具都传 `project=P`。新版缺少工程名时会拒绝操作，旧版可能落到演示工程。先查当前服务的工具定义，按需要阅读以下小节。

## 选择工程

- **已有工程**。在 `studio_projects()` 的 `projects[]` 中核对 `name`、`path`、`configurations` 和 `workspace_binding`。同名路径不符时先解决冲突。普通可信 Eclipse 工程可用 `studio_build(project=P, configuration="Debug", rebuild=false)` 后台导入并构建，配置名按工程实际值替换。编译会执行工程构建指令。
- **新仿真工程**。调用 `studio_create_project(name=P, apply=false)` 核对 `path` 和 `simulation_only`。用户已要求创建且名称可用时，以同名传 `apply=true`，检查 `applied`。名称须以字母开头，共 2 至 40 个英文字母、数字、下划线或连字符。失败后先查是否已创建，不要覆盖同名项目。
- **桌面显示**。后台导入与桌面导入分开。需要显示工程且 `desktop_imported=false` 时，在桌面工作区锁释放后调用 `studio_import(project=P, desktop=true)`，再 `studio_open(project=P)`。避免中断已有编辑。若 `active_project_verified=false`，只确认工作区已打开。桌面和后台共享源码与 Debug 产物，避免同时编译。
- **新实板工程**　见[芯片与实板流程](hardware.md)。`studio_create_board` 负责生成独立工程，`studio_bringup` 可一并配环境、编译和复核。已登记且关键配置一致的实板 Debug 工程可用 `studio_build(rebuild=true)`，不得交给教学仿真入口。
- **实板与外部工程**。先用 `studio_inspect_project` 核对 `rtthread.source_version`、`rtthread.edition`、`warnings`，用 `studio_sdk(query="F407")` 区分本机芯片包和虚拟机型。`studio_mdk_check` 只读预检 Keil 工程。`standard_candidate` 仅提供静态线索。实际烧录需另核板型、BSP、时钟、接线及授权。下文的 QEMU 验收仅适用于已适配的 F407 教学工程及登记副本。

## 多文件变更与工程快照

1. 对照已保存的工程，使用 `studio_snapshot(project=P,action="create")` 检查 `scope` 和拟保存的清单。确认后，在原参数中加上 `apply=true,expected_sha256=预览.plan_sha256`，记下 `snapshot_id`。快照只保留允许的源码与配置，不能替代整个目录的备份。
2. 用 `studio_snapshot(project=P)` 列出快照，再用 `action="diff",snapshot_id=S` 翻页复核。方向是当前磁盘到恢复目标。`changes[].before` 是当前摘要，`after` 是恢复后的摘要，带 `-` 的日志行将被移除。`retained` 表示保留快照后新增的文件。用 `action="restore",snapshot_id=S` 重新取计划。获准恢复这些变更后，在原参数中加上当前恢复摘要与 `apply=true`。
3. 分页只影响显示，恢复覆盖整个计划。实际恢复有改动时保存 `before_snapshot_id`。若要撤销，用它作 `snapshot_id` 先取差异，重新预览并按授权执行。上次补回的缺失文件也可能计入 `retained_count`，不会自动删除。登记及关键文件不匹配时暂停实板操作。
4. 复读关键源码，核对目标快照的 `change_count` 和保留项。对受信任工程重建，对照恢复目标的 `input_sha256`、静态用量，并校验本次 ELF 与本次记录一致。时间宏可能让不同轮次的 ELF 摘要不同。不要据此断言源码恢复失败或整个目录已还原。

## 单文件编辑与恢复

1. 保存 Studio 的编辑缓冲区。用 `studio_find_source(project=P, query="blink_tick", whole_word=true)` 定位，再 `studio_read_source(project=P, path=F, start=1, lines=120)`。`start` 从 1 开始，`lines` 为 1～300，默认 120，每页至多 24,000 字符，整个源文件至多 192 KiB。跟随 `next_start`，为空时完成。旧服务用 `end + 1` 继续，直到 `end == line_count`。遇到单页过长应减小行数。任一页 `sha256` 改变时重新读取。脚本入口的 `read` 会自动处理分页。返回的 `text` 以 LF 换行并略去 BOM。`sha256` 始终针对磁盘整文件原始字节，含实际换行和可能存在的 BOM。直接使用该摘要，不要从 `text` 另算期望值。
2. 以唯一原文和整文件哈希调用 `studio_edit_source(project=P, path=F, old_text=原文, new_text=新文, expected_sha256=当前哈希, apply=false)`。检查 `diff`、`diff_truncated`。授权范围内仅将 `apply` 改为 `true`，复读确认摘要与预览的 `sha256` 相符。若版本变化，重新读取并预览。新文件用 `expected_sha256="new"` 和空 `old_text`，父目录须存在。
3. 可写范围为 `applications`、`board` 及未由配置系统管理的 `rtconfig.h`。模板数值调整可用 `studio_configure(project=P, setting="LED_HALF_MS", value=250)`，保存时加 `expected_sha256=预览.before` 与 `apply=true`。若 `unchanged=true` 无需写入。
4. 回退时从 `studio_history(project=P, path=F)` 选 `versions[]` 中 `verified=true` 且 `current=false` 的版本。调用 `studio_restore_source(project=P, path=F, revision=该版本.sha256, expected_sha256=历史结果顶层.sha256, apply=false)`，核对后再应用。新文件没有旧版。写入或恢复后刷新编辑器并重建。

## 验收与故障定位

- 开始前看 `studio_status.build_workspace_active`。工作区繁忙时先等已有构建结束，勿清锁、重发或删除记录。失败后看 `studio_diagnostics` 的 `last_attempt`、`last_success`、`advice` 与 `recommended_action`。启动前被拦截时原成功记录可保留，仍需核对 `current_artifact`。编译已经启动且失败时，即使旧 ELF 仍在也不可沿用。按首条有依据的诊断定位文件和行号，修复后重建。

- 适配工程调用 `studio_verify(project=P, rebuild=true, report=true)`，给长调用预留约 300 秒。检查 `ok`、`stage="complete"`、`build_audit.clean`、`same_binary`、`passed` 与 `total`。记录 `elf_sha256`、`tests.queue.last_sample`、`tests.led.monitor` 和 `report.html`。复查旧结果看 `studio_results(project=P).all_passed`。
- 构建异常先看 `studio_diagnostics(project=P)` 的 `build_ok`、`current_artifact`、`diagnostics[]` 与 `desktop`。桌面重编或源码变化可使旧 ELF 失效。检查 `studio_audit` 的 `files[]` 和 `map_status`，再看 `studio_startup` 的 `initialization.entries`、`finsh.entries`。链接登记还需断点或命令回读验证。
- 查手册用 `studio_reference(project=P, query="rt_mq_recv")`，查看 `hits[]`、`project_declaration_found` 与 `notes`。旧文档和项目头文件不同时，以当前声明及实现为准。运行状态可用 `studio_console(project=P, commands=["list timer","stats","led status"])` 查看 `observations`，它启动独立虚拟板。
- 用 `studio_debug_snapshot(project=P, breakpoint="blink_tick", step=true)` 对比 `hit.registers.pc` 与 `after_step.registers.pc`。用 `studio_addr2line(project=P, addresses=[PC, LR], elf_sha256=快照.elf_sha256)` 反查 `rows[].location.path` 和 `rows[].location.line`，传十六进制字符串。LR 也可能是异常返回标志。
- **保留模板接口**。队列测试依赖工程名启动行、`stamp` 线程、`samples` 队列和 `stats` 输出。面板与采样还依赖 `blink9`、PF9 低有效、`led on/off/auto/status` 回显及 32 位符号 `sent received gaps failures transitions automatic rt_tick`。改成另一套协议后应按新功能设计验证，不能直接套用示例结论。

## 实时面板和波形

1. `studio_panel(project=P, action="status")` 先辨认已有窗口。同一份 MCP 安装共享一个面板，不擅自关闭其他工程。无面板用 `open`，可用 `on`、`off`、`auto` 控制。再次查 `status`，同时确认 `running=true`、`latest_image=true`、`stale_sample=false`、固件摘要一致且 `tick` 持续增加。读结果顶层的 `led` 和 `odr` 获取当前灯态。`command` 是历史回执。换固件后需重开面板。
2. 临时宿主退出可能带走窗口。用户要保留显示时，优先从本机持久桌面进程调用 `studio.cmd` 的交互入口，启动后从新连接再查状态。以下 PowerShell 示例假设 `RTTHREAD_MCP_HOME` 已设为实际服务目录。

   ```powershell
   $P = 'RTT_Beacon'  # 示例，请替换为已确认的目标工程
   & (Join-Path $env:RTTHREAD_MCP_HOME 'studio.cmd') panel --project $P --action open
   ```

3. `studio_verify(report=true)` 将报告路径写入结果，不会自动显示图表。用户要看图时用本机浏览器打开 `report.html` 指向的实际文件。需要自选采样时，先 `studio_trace(project=P, duration_ms=9500, interval_ms=40)`，核对 `observations_passed`、`missed_flip_estimate`、`elf_sha256`，再 `studio_report(project=P, capture=false)` 复用该批，取顶层 `html`、`csv`。默认 `capture=true` 会重新采样。
4. 报告是同固件独立运行的采样快照，面板持续刷新。二者计数各自起算。按 CSV 的 `tick` 对比相邻采样，边沿只能定位到时间区间。`configured_half_period_ticks` 取自定时器间隔，双闪等多段模式需另外核对完整周期。用户要求看窗口时保持打开，结束本次独占测试才用 `close` 停止其虚拟板。
