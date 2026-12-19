# RT-Thread Studio MCP 中文使用手册

## 1. 先用一份记录读懂摩尔斯 K

在 STM32F407 虚拟板上，PF9 接的 LED 反复亮出「长、短、长」，也就是摩尔斯字母 K（`-.-`）。先用仓库自带的记录检查节奏，再决定是否在自己的电脑上编译新固件。

![demo.py 的三种用法。离线读取样本，连接本机服务预览，或确认后创建并验证工程。](images/01-demo-routes.svg)

### 第一次运行

下载并解压 `maverick544/rt-thread-studio-mcp`，或用 Git 克隆仓库。打开 PowerShell，进入同时能看到 `MCP`、`examples`、`skills` 的仓库根目录。后续命令沿用同一个窗口。`demo.py` 默认只做离线复核，加 `--min-cycles 2` 要求至少两个完整周期。离线复核只需 Python 3.9 或更高版本的标准库，无需 Studio、开发板或 MCP 服务。

```powershell
$sample = '.\examples\morse-beacon'
$demo = Join-Path $sample 'demo.py'
python -I -B $demo --min-cycles 2
```

成功时应看到 `ok=true`、`mode="offline"` 和 `project="RTT_MorseBeacon"`。查看 `timing` 中的三组数值。

| 字段 | 仓库样本 | 如何理解 |
| --- | --- | --- |
| `samples`、`span_ticks` | 239、9204 | 采样点数与首尾内核节拍之差 |
| `edge_count`、`max_sample_gap` | 16、50 | 电平变化次数与最大采样间距 |
| `complete_cycles`、`target_period_ticks` | 2、3200 | 完整 K 的个数与目标周期 |

[示例脚本](../examples/morse-beacon/demo.py)会检查驱动文件摘要，再用[参考数据](../examples/morse-beacon/expected.json)验证采样。这里的两次 K 来自仓库记录。只想读波形，可直接看第 7 节。要重新编译并获取自己的报告，继续第 2、3 节。

## 2. 配置 Windows 上的 Studio 和 Python

准备好 `uv` 和单独安装的 RT-Thread Studio 2.3.1。安装路径可以与仓库分开。先确认 IDE 目录内有 `studio.exe` 和 `eclipsec.exe`，再对照[工具路径表](../MCP/tools.json)检查 Make、Arm GCC 5.4.1 和 QEMU 4.2.0.4。配置脚本还会检查 JRE、CDT 插件、调试工具和模板原始字节。

```powershell
uv venv --python 3.13 .\MCP\.venv
uv pip install --python .\MCP\.venv\Scripts\python.exe -r .\requirements.txt
$py = '.\MCP\.venv\Scripts\python.exe'
$ide = 'D:\RT-ThreadStudio\IDE'
& $py -I -B .\MCP\configure.py --ide $ide --check-only
```

运行前把 `$ide` 改为本机的 IDE 绝对路径。预检只读，看到 `ok=true` 即可继续。首次预检时 `configured=false` 属正常情况。任何一步报错都先处理，再运行下一步。

```powershell
& $py -I -B .\MCP\configure.py --ide $ide
$env:RTTHREAD_MCP_HOME = (Resolve-Path .\MCP).Path
```

正式配置返回 `configured=true` 和 `projects` 路径，把 IDE 位置写入 `MCP/studio.local.json`。环境变量指向本仓库的服务目录。重开 PowerShell 时重新设置 `$py`、`$sample`、`$demo` 和环境变量即可。

![桌面与后台工作区共享 Projects 下的同一份源码和 Debug 固件。采样与导出报告保存在 MCP 下的不同目录。](images/02-workspaces.svg)

**为什么要分清这两个工作区？** 后台编译可以独立完成，桌面工程树未必出现新工程。两边写入同一份 `Debug` 产物，请串行编译。在 IDE 中编辑后先保存，服务只读取磁盘版本。CDT 可能同步刷新同一工作区其他工程的 `.settings/language.settings.xml` 编译器缓存。

## 3. 用示例脚本创建并验证新工程

选一个未用过的名字。下文用 `RTT_Beacon`，与仓库记录中的 `RTT_MorseBeacon` 分开。新名称用 2～40 个 ASCII 字符，以英文字母开头，其余可用英文字母、数字、下划线或连字符。避开 Windows 保留名和模板名 `RTT_QueueDemo`。

### 第一步，预览目的地

```powershell
$P = 'RTT_Beacon'
& $py -I -B $demo --create $P
```

检查 `mode="preview"`、`applied=false`，以及 `path` 是否指向本仓库的 `Projects\RTT_Beacon`。预览会连接本仓库的服务、检查环境与名称，不会创建工程。项目名冲突时换一个新名字，重新预览。

### 第二步，确认后运行

下面的命令会创建工程、改写新工程的驱动、运行后台编译和 QEMU 测试，并导出报告。整个过程可能持续数分钟。请等到最后的 JSON 返回，期间不要再次提交。

```powershell
$run = & $py -I -B $demo --create $P --apply | ConvertFrom-Json
if (-not $run.ok) { $run | Format-List; throw 'Demo failed' }
$run | Select-Object mode,project,path,passed,total,elf_sha256
$run.build
$run.timing
$run | Select-Object report,trace,csv | Format-List
```

| 看哪里 | 成功后能确认什么 |
| --- | --- |
| `mode="built"`、`path` | 新工程已保存。`applications/main.c` 负责队列，`applications/led_pf9.c` 负责灯。 |
| `build`、`passed`、`total` | 核对错误、警告和两组测试的通过数。`passed` 应等于 `total`。 |
| `timing.complete_cycles` | 默认要求至少 1 个完整 K。若要求 2 个，首次应用命令需给脚本加 `--min-cycles 2`。 |
| `report`、`trace`、`csv` | 依次是可交互的 HTML、采样元数据和本轮报告中的采样表。 |

脚本不自动打开 IDE 或面板。想逐点读数，在本机执行 `Start-Process -FilePath $run.report` 打开报告，拖动波形下方的滑块。再次采样前将 `$run.trace` 另存一份，工程日志中的 `scope.json` 会更新。

**途中失败时，已建工程会保留。** 先按第 4 节查询工程，再按第 6、8 节检查结果和失败步骤。重复执行创建命令无法续跑同名工程。

## 4. 让智能体连接服务并找对工程

第 3 节已经跑完示例的读者可以直接复核结果。若要自行控制每一步，任选下面一个入口。两个入口都通过本机标准输入输出（stdio）调用 [MCP 服务](../MCP/server.py)。支持 Agent Skills 的客户端可以加载整个 [rt-thread-studio 技能目录](../skills/rt-thread-studio/SKILL.md)，技能文件本身不启动服务。

### 入口 A　原生 MCP 客户端

在宿主的 MCP 服务配置中添加 `rtthread_studio`。以下是该条目的字段。假设仓库放在 `D:\src\rt-thread-studio-mcp`，请把三个位置一起换成本机绝对路径。外层配置结构按宿主要求填写。

```json
{
  "command": "D:\\src\\rt-thread-studio-mcp\\MCP\\.venv\\Scripts\\python.exe",
  "args": ["-I", "-B", "D:\\src\\rt-thread-studio-mcp\\MCP\\server.py"],
  "cwd": "D:\\src\\rt-thread-studio-mcp\\MCP"
}
```

连接后读取工具清单，先用空对象 `{}` 分别调用 `studio_status` 和 `studio_projects`。查看 `studio_version`、`components`、`tools` 和 `projects_root`。新仓库中 `projects` 为空很正常。

### 入口 B　PowerShell 和 Python 调用器

```powershell
$scripts = '.\skills\rt-thread-studio\scripts'
$cli = Join-Path $scripts 'studio_mcp.py'
$tools = 'studio_create_project','studio_edit_source','studio_verify'
$info = & $py -I -B $cli discover @tools | ConvertFrom-Json
if (-not $info.ok) { $info.missing; $info.errors; throw 'Check Studio' }
$info.results.studio_status
$info.results.studio_projects.projects_root
$info.results.studio_projects.projects | Format-List
```

`discover` 只运行上述两项查询，`$info.schemas` 中的其他工具仅供查看参数。调用器从第 2 节的环境变量定位服务。`call` 返回 `result`，`MCP\studio.cmd` 返回 `results.工具名`。原生客户端可直接读结构化工具结果。

**操作已有工程前**，核对 `name`、`path`、`configurations` 和 `workspace_binding`。`matched` 表示路径吻合，`absent` 表示该工作区尚未登记。遇到 `different_directory` 或 `unverified`，先在 Studio 的工程属性中核对资源位置。所有支持 `project` 的工具都要明确指定工程名，部分原生工具省略它会指向 `RTT_QueueDemo`。

## 5. 手动创建工程并分两步修改驱动

本节演示第 3 节脚本内部的操作。练习时另用 `RTT_Manual`，避免碰到已完成的 `RTT_Beacon`。用原生 MCP 传 JSON 对象，或像下面这样借助 Python 调用器预览。`apply` 用布尔值。

```powershell
$P = 'RTT_Manual'
$req = @{ name = $P; apply = $false }
$req | ConvertTo-Json -Compress |
    & $py -I -B $cli call studio_create_project --json-file -
```

1. **创建。** `studio_create_project` 只接收 `name` 和 `apply`。确认 `path` 和 `simulation_only=true` 后，将 `$req.apply` 改为 `$true`，重跑上面的管道。`applied=true` 表示已创建基础模板。此时尚未安装摩尔斯驱动。
2. **读取。** 先保存 IDE 缓冲区。`studio_read_source` 传入 `project` 和 `path="applications/led_pf9.c"`。按 `next_start` 翻页，各页 `sha256` 必须一致。以下命令自动合并各页。

```powershell
$file = 'applications/led_pf9.c'
$old = & $py -I -B $cli read --project $P --path $file | ConvertFrom-Json
if (-not $old.ok) { throw $old.error }
```

![预览和保存都用磁盘旧摘要 A。预览返回的新摘要 B 用来核对保存结果和复读结果。](images/03-edit-review.svg)

3. **预览。** 用 `studio_edit_source` 将模板原文替换为[摩尔斯驱动](../examples/morse-beacon/led_pf9.c)全文。旧摘要按磁盘字节计算，含实际换行和可能存在的 BOM，直接使用服务返回值。核对 `diff` 和 `diff_truncated=false`。

```powershell
$edit = @{ project=$P; path=$file; expected_sha256=$old.result.sha256
  old_text=$old.result.text; new_text=(Get-Content "$sample\led_pf9.c" -Raw)
  apply=$false }
$edit | ConvertTo-Json | & $py -I -B $cli call studio_edit_source --json-file -
```

4. **应用。** 确认后执行 `$edit.apply = $true`，只重跑上面最后一行。确认 `result.applied=true`，再用第 2 步的 `read` 复读。保存和复读的 `sha256` 都应等于预览中的新版摘要。

## 6. 确认编译、测试和采样使用同一份固件

第 3 节已自动执行下面的步骤。只想复核时，查询 `studio_results` 并检查已有文件即可。手动路线请按顺序调用。每次都传 `project`，取值为目标工程名，此处用 `$P` 表示。

![从 rtthread.elf 到队列、LED 和采样的验证过程。测试通过数和采样点数来自随仓库提供的记录。](images/04-verify-evidence.svg)

1. **编译与测试。** 用 `studio_verify` 传 `rebuild=true`、`report=false`。检查 `ok=true`、`stage="complete"`、`build_audit.clean=true`、`same_binary=true` 和 `passed=total`。记下 `elf_sha256`，这是本轮固件的摘要。
2. **确认结果仍有效。** `studio_results` 应返回 `current_build=true`、`all_passed=true` 和相同的固件摘要。队列和 LED 测试验证了收发与灯控，摩尔斯长短还要用采样检查。
3. **采集新波形。** `studio_trace` 传 `duration_ms=11980`、`interval_ms=50`。检查 `observations_passed=true`、`missed_flip_estimate=0`。保留本轮完整 JSON 和 `csv_sha256`。
4. **导出同一批数据。** `studio_report` 传 `capture=false`。确认 `fresh_trace=false`、`sha256` 下的 `scope.csv` 与采样摘要一致。采样和报告的 `elf_sha256` 都应匹配第 1 步。省略 `capture` 会另采一批。

用仓库附带的命令行客户端，也可以依次运行以下命令。每步先检查返回的 `ok` 和上述字段。选择这条路线时无需再执行一次原生调用。

```powershell
$cmd = '.\MCP\studio.cmd'
& $cmd check --project $P --rebuild
& $cmd results --project $P
& $cmd trace --project $P --duration-ms 11980 --interval-ms 50
& $cmd report --project $P --reuse-trace
```

## 7. 读波形，用正反例验证长短顺序

[驱动](../examples/morse-beacon/led_pf9.c)每 200 tick 推进一个时间单位。PF9 低电平亮，高电平灭。K 依次是划、间隔、点、间隔、划、词间隔，共 16 个单位。模板每秒 1000 tick，故目标周期为 3200 tick，约合虚拟板上的 3.2 秒。请用 `tick` 计算，`host_ms` 记录的是主机时间。

![仓库 CSV 的 239 个实测点覆盖两次完整 K。下图放大第一个完整周期，琥珀色带标注相邻采样所限定的翻转区间。](images/05-pf9-scope.svg)

看[原始 CSV](../examples/morse-beacon/scope.csv)里的第一次完整 K。第一个长亮从 3373～3417 tick 之间开始，下一次 K 从 6598～6637 之间开始。两者相减，周期范围为 3181～3264 tick，包含目标值 3200。图中阶梯在首次读到新电平的位置跳变，实际边沿只能定位到相邻采样之间。

下例在 Python 3.13 上测试过，沿用第 1 节的 `$sample`。先验证正确节奏，再用同一批数据把「划、点、划」改成「点、划、点」来检验检查器。

```powershell
$ref = Get-Content "$sample\expected.json" -Raw | ConvertFrom-Json
$check = '.\skills\rt-thread-studio\scripts\verify_trace.py'
$ev = @('--trace', "$sample\trace.json", '--csv', "$sample\scope.csv",
        '--project', $ref.project, '--elf-sha256', $ref.elf_sha256)
$opts = @('--slack-ticks', '0', '--min-cycles', '2')
python -I -B $check @ev @opts --pattern '600,200,200,200,600,1400'
python -I -B $check @ev @opts --pattern '200,200,600,200,200,1400'
```

正例应返回 `ok=true` 和 `complete_cycles=2`。反例应因 `No alignment fits` 失败，退出码为 1。路径错误或摘要不符不能算作反例通过。复核自己的工程时，将 `$ev` 中的四个值依次换成 `$run.trace`、`$run.csv`、`$run.project`、`$run.elf_sha256`，按实际要求设完整周期数。

## 8. 在桌面查看工程、面板和报告

### 在 Studio 看代码

先核对 `$P` 是要打开的工程。若 `studio_projects` 显示 `desktop_imported=false` 且桌面绑定为 `absent`，请先保存编辑，正常关闭占用该桌面工作区的窗口，再执行导入。已导入时跳过第一条命令。

```powershell
& .\MCP\studio.cmd import --project $P --desktop
& .\MCP\studio.cmd open --project $P
```

当 `active_project_verified=false` 时，请在工程树中确认工程名，再打开 `applications/led_pf9.c`。工作区锁只能提示窗口占用情况。

### 看实时灯态，或逐点看记录

```powershell
& .\MCP\studio.cmd panel --project $P --action status
```

确认面板未运行且需要新窗口时，再把 `status` 换成 `open`。保留其他项目正在使用的面板。打开后相隔几秒再次查询两次，核对同一会话、同一固件，`running=true`、`latest_image=true`、`stale_sample=false` 且 `tick` 递增。

- 面板的「点亮」「熄灭」「自动闪烁」对应 `on`、`off`、`auto`。读顶层 `led`、`odr` 确认当前灯态。`command` 是上一次命令的回执。关闭面板会停止该虚拟板。
- 报告和实时面板各自运行，计数独立。切换灯态不会改动历史波形。有 Tk 时可用第 7 节的 `$ev` 执行以下命令。去掉 `--check-only` 打开窗口，用左右方向键逐点查看。

```powershell
python -I -B .\skills\rt-thread-studio\scripts\show_scope.py @ev --check-only
```

### 遇到问题先查哪里

| 现象 | 下一步 |
| --- | --- |
| 配置通过，服务仍报错 | 核对 `studio_status` 的版本和工具返回码。检查 Studio 的安装登记路径是否与配置相同。 |
| 模板或 CSV 摘要不符 | 从干净副本恢复原文件，检查换行是否被自动转换。保留原校验值。 |
| 编译失败或结果过期 | 查 `studio_diagnostics` 的 `diagnostics`、`current_artifact`。再用 `studio_audit` 查源文件是否真正参与链接。 |
| 周期不足或有漏采 | 对照 `span_ticks`、`max_sample_gap` 和 `missed_flip_estimate` 调整采样。最多 240 点、12 秒。每批单独计算。 |

**仅限仿真。** [虚拟板适配](../MCP/templates/queue-5.2.1/board/board_sim.c)用于 QEMU。实板项目先用 `studio_sdk`、`studio_inspect_project` 和 `studio_pinout` 核对支持包、时钟和引脚，再核对实际接线。服务不烧录设备。仅编译可信工程，构建可能执行项目自带指令。
