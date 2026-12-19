# MCP 工具与接口

本页对应 [server.py](../MCP/server.py) 暴露的 33 个工具。表格给出作用及判断结果的方法。参数、类型和默认值以正在运行的服务为准。先按 [安装说明](../README.md) 完成配置，再从仓库根目录运行。

```powershell
$py = '.\MCP\.venv\Scripts\python.exe'
$cli = '.\skills\rt-thread-studio\scripts\studio_mcp.py'
$env:RTTHREAD_MCP_HOME = (Resolve-Path .\MCP).Path
& $py -I -B $cli list
& $py -I -B $cli describe studio_read_source
& $py -I -B $cli discover studio_create_project studio_edit_source
```

`discover` 只调用环境和工程清单，列出的其他工具仅返回参数说明。通过 Python 调用器执行普通调用时，先检查外层 `ok`，再读 `result` 内的业务字段。原生 MCP 通常直接返回对象。用 `studio.cmd` 时结果位于 `results.<工具名>`。

## 工程与环境

| 工具 | 用途和注意事项 |
| --- | --- |
| `studio_status` | 核对 Studio 注册版本、安装路径、工具版本及工作区锁。 |
| `studio_projects` | 列出已识别的 Eclipse 工程、配置与两个工作区的绑定。 |
| `studio_create_project` | 用校验过的模板创建独立仿真工程。先传 `name` 与 `apply=false` 预览，再明确应用。名称为 2～40 个字符、以英文字母开头。 |
| `studio_import` | 导入后台或桌面工作区。首次桌面导入前先关闭对应的 Studio 工作区。 |
| `studio_open` | 打开桌面工作区。只有在目标已经导入桌面时才指定它，打开结果无法保证当前焦点。 |
| `studio_inspect_project` | 对照内核版本、配置项、头文件、链接脚本和 BSP 标记，静态结果不能证明实板兼容性。 |
| `studio_sdk` | 查本机芯片包、板级支持、虚拟机型及调试器。不会打开串口。 |
| `studio_packages` | 对照本地软件包索引、选择版本、依赖和工程目录，不下载安装包。 |
| `studio_mdk_check` | 只读检查本地 Keil 工程的路径、目标、外部引用与构建钩子。 |
| `studio_pinout` | 核对引脚宏、串口与已有 .ioc，不进行电气测量。 |
| `studio_reference` | 查本地手册、API 声明与工程实现。优先使用目标工程的实际声明。 |

## 源码与配置

| 工具 | 用途和注意事项 |
| --- | --- |
| `studio_sources` | 按应用、板级、内核、驱动、软件包目录列文件。 |
| `studio_find_source` | 查找字面文本或整词，返回文件、行列和上下文。 |
| `studio_read_source` | `start` 从 1 开始，`lines` 每页 1～300 行，至多 24,000 字符。用 `next_start` 继续。 |
| `studio_edit_source` | 用唯一的原文和文件原始摘要预览替换。先保存 IDE 缓冲区，检查差异后再应用。 |
| `studio_configure` | 调整模板支持的线程、栈或 LED 参数。提交时绑定预览中的 `before`。 |
| `studio_history` | 查指定相对路径已有的本地历史副本，核对 `verified` 和 `current`。 |
| `studio_restore_source` | 绑定当前摘要和所选历史摘要，预览后恢复。文件恢复后重新构建。 |

`read` 是调用器提供的分页操作，使用同一条 stdio 连接反复调用 `studio_read_source`。它按每页的全文件摘要检查版本。`text` 返回 LF 换行，`sha256` 来自磁盘字节，可能含 BOM 和 CRLF。请勿把重编码后的文本摘要用于提交。

## 构建与诊断

| 工具 | 用途和注意事项 |
| --- | --- |
| `studio_build` | 后台导入并调用 CDT。仅构建信任的工程，真实配置名见工程清单。 |
| `studio_diagnostics` | 区分 MCP 构建日志和桌面日志，核对 `current_artifact`。 |
| `studio_audit` | 检查应用与板级源文件是否编译、链接并保留有效段。 |
| `studio_firmware` | 分析 ELF、段和内存。`action=export` 可为支持的仿真工程导出文件。 |
| `studio_startup` | 检查初始化函数表和 FinSH 命令表，登记状态需配合运行记录判断。 |
| `studio_debug_snapshot` | 在独立 QEMU 中用 GDB 命中支持的断点，按需单步。 |
| `studio_addr2line` | 将 1～16 个十六进制地址映射到同一份 ELF。若 `status=source`，查看 `rows[].location.path` 与 `line`。 |

## 仿真与证据

| 工具 | 用途和注意事项 |
| --- | --- |
| `studio_test_queue` | 检查队列收发、顺序、版本与异常迹象。 |
| `studio_test_led` | 测试 PF9、手动控制保持和自动恢复，并读取虚拟寄存器。 |
| `studio_verify` | 组合构建、链接审计及两组测试。核对 `stage`、`same_binary` 和通过数。`report=true` 还会采样并生成报告。 |
| `studio_results` | 核对当前产物与历史结果。必须同时检查 `current_build` 和 `all_passed`。 |
| `studio_console` | 在独立虚拟板读取允许的 FinSH 命令，如 `list timer`、`stats`、`led status`。 |
| `studio_trace` | 从全新仿真实例采样并写入 CSV 与 JSON。时长 1,000～12,000 ms，间隔 30～400 ms，时长整除间隔的商不超过 240。新采样的 `monitor_read_retries` 统计整组重读次数，`checks.counter_matches_pin` 检查计数变化的奇偶与电平变化是否一致。 |
| `studio_report` | 生成交互 HTML 及 CSV。`capture=false` 复用当前构建的已有采样，默认重新采样。 |
| `studio_panel` | 打开或操作实时 QEMU 面板。先查归属。灯态读顶层字段，`command` 是先前命令的回执。 |

## 继续开发

- 支持 `project` 的调用都应显式传入工程名。脚本会拒绝缺少目标的请求。部分原生工具为兼容已有安装保留了 `RTT_QueueDemo` 默认值，新安装不含这个预建工程。
- 使用 `--json-file` 传 UTF-8 参数文件，或从标准输入传 `--json-file -`。布尔值使用 JSON 的 `true` 或 `false`。较长的构建可以把 `--timeout 420` 放在子命令前。超时后先查实际状态再决定是否重试。
- 不同仿真实例的计数分别起算。不要把面板刷新当作高速采样，或用队列与 LED 通用测试替代功能专用的时序测试。示例见 [波形复核](../skills/rt-thread-studio/references/waveform.md)。
