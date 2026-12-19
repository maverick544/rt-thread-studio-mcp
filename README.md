# RT-Thread Studio MCP

用智能体在 Windows 上读写 RT-Thread Studio 工程、调用 CDT 构建、运行 STM32F407 QEMU，并用 GDB、串口和引脚采样核对固件行为。仓库提供 **33 个 MCP 工具**、一份可单独安装的 Agent Skill 和可重复运行的摩尔斯信标示例。

Local stdio MCP server for RT-Thread Studio on Windows. Replay the recorded trace on any machine with Python, or build and debug a new STM32F407 QEMU project with Studio. This independent project does not program physical boards.

[图文使用说明](docs/guide.zh-CN.md) · [打印版 PDF](docs/guide.zh-CN.pdf) · [离线网页源码](docs/guide.zh-CN.html) · [工具与接口](docs/tools.zh-CN.md) · [验收记录](docs/verification.zh-CN.md) · [DeepSeek 与其他客户端](docs/clients.zh-CN.md) · [Skill 入口](skills/rt-thread-studio/SKILL.md)

![PF9 低电平点亮，三个脉冲长短长。图中标出一次完整的 K 和各边沿的采样区间。](docs/images/05-pf9-scope.svg)

## 先用一条命令验证示例

在仓库根目录运行。只需 Python 3.9 或更新版本，无需 Studio、实体硬件或网络连接。

```sh
python -I -B examples/morse-beacon/demo.py --min-cycles 2
```

预期得到 `mode: offline`、239 个采样点、16 次翻转、2 个完整周期。数据来自一次独立的 QEMU 仿真。脚本用记录的固件摘要和原始 CSV 核验波形。若要实际编译，请继续下面的步骤。

## 在 Windows 上新建并仿真

测试环境使用 RT-Thread Studio 2.3.1、Windows x64、CPython 3.13 和 uv。Studio 须单独安装，包括它的 CDT、JRE、ARM GCC 5.4.1、Make 和 RealThread QEMU 4.2.0.4 支持包。相对路径见 [tools.json](MCP/tools.json)。仓库不分发 IDE、编译器或 QEMU。建议用较短的本地英文工作路径，避免旧工具链的路径限制。

在 PowerShell 中执行下列命令。已有仓库副本时，从副本根目录直接执行第二段。

```powershell
git clone https://github.com/maverick544/rt-thread-studio-mcp.git
Set-Location .\rt-thread-studio-mcp
```

将 `$ide` 改为同时包含 `studio.exe` 和 `eclipsec.exe` 的实际安装目录。先执行只读检查。通过后再生成本地配置。

```powershell
uv venv --python 3.13 .\MCP\.venv
$py = '.\MCP\.venv\Scripts\python.exe'
uv pip install --python $py -r .\requirements.txt
uv pip check --python $py
$ide = 'D:\RT-ThreadStudio\IDE'
& $py -I -B .\MCP\configure.py --ide $ide --check-only
if ($LASTEXITCODE -ne 0) { throw 'Check the Studio installation' }
& $py -I -B .\MCP\configure.py --ide $ide
```

配置仅绑定这一份仓库。运行下面的检查应看到 `ok=True` 和 `count=33`。更换 PowerShell 窗口后需重新定义变量。

```powershell
$py = '.\MCP\.venv\Scripts\python.exe'
$env:RTTHREAD_MCP_HOME = (Resolve-Path .\MCP).Path
$cli = '.\skills\rt-thread-studio\scripts\studio_mcp.py'
$info = & $py -I -B $cli discover studio_create_project studio_verify | ConvertFrom-Json
$info | Select-Object ok,count,missing,errors
$info.results.studio_projects
```

先预览，确认目标路径后再加入 `--apply`。脚本调用 MCP 创建独立工程、预览和写入 C 驱动、复读摘要、全量构建、验证队列与 LED、采样并生成报告。它不打开桌面窗口，不会覆盖同名工程。运行需要几分钟。

```powershell
& $py -I -B .\examples\morse-beacon\demo.py --create RTT_Beacon
& $py -I -B .\examples\morse-beacon\demo.py --create RTT_Beacon --apply
```

结果中的 `path` 是工程位置，`report` 是本机可交互的 HTML，`trace` 和 `csv` 是同一批采样。打开报告后可拖动滑块查看真实采样值。重建会使旧固件证据失效。若中断，请先查 `studio_projects` 和 `studio_results`，保留已创建的内容。

## 接入智能体

[跨客户端实测与复现](docs/clients.zh-CN.md)包含 DeepSeek Harness 官方连接器、JavaScript SDK、Codex、Claude Code 和 VS Code 的接入范围。DeepSeek 示例在本地独立运行，可从零创建第二个摩尔斯信标 N，不会改动桌面端的配置。

**原生 MCP 客户端**使用本地 stdio。以仓库位于 `D:\src\rt-thread-studio-mcp` 为例。替换下列三个绝对路径，按宿主格式注册服务名 `rtthread_studio`。

```json
{
  "command": "D:\\src\\rt-thread-studio-mcp\\MCP\\.venv\\Scripts\\python.exe",
  "args": ["-I", "-B", "D:\\src\\rt-thread-studio-mcp\\MCP\\server.py"],
  "cwd": "D:\\src\\rt-thread-studio-mcp\\MCP"
}
```

**支持 Agent Skills 的客户端**可以把整个 [rt-thread-studio](skills/rt-thread-studio/) 目录复制到自己的技能目录。没有原生 MCP 的智能体可按 [调用指南](skills/rt-thread-studio/references/bridge.md) 使用 Python 连接同一个服务。单独复制 Skill 不会安装 Studio 或服务器。调用器应指定本次安装的 `--home` 或 `RTTHREAD_MCP_HOME`，尤其是在同一台机器有多份副本时。

可交给智能体的第一条任务如下。

> 用 rt-thread-studio 技能列出当前工程。确认 RTT_Beacon 的路径，读取 PF9 驱动，说明摩尔斯 K 的时序，并检查现有构建与测试是否仍然有效。保持只读，不重编译，不打开窗口。

## 适用范围

- 此工程独立于 RT-Thread 官方。随附 RT-Thread 5.2.1 标准版内核、FinSH 和精简虚拟板适配。只有已登记的仿真工程支持完整的 QEMU 验收流程。跨电脑复制目录不会迁移登记状态。
- 编译会执行工程自带的构建指令。仅导入和构建可信工程，先保存编辑器内容。默认使用独立后台工作区，桌面工作区另行导入。
- PF9 的虚拟输出锁存位不能证明真实引脚电压、接线或实体时钟。请勿将仿真固件烧入实板。配置检查和模板标识也不能证明任何竞赛资格。
- 运行日志、本机路径、源码历史和工作区仅留在本机。分享报告前请自行检查内容。离线测试可运行 `python -I -B -m unittest discover -s tests -v`。

## 许可证

[Apache License 2.0](LICENSE)。上游来源、保留的许可与适配内容见 [NOTICE](NOTICE)。
