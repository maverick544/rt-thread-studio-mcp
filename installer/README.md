# 安装器维护与测试

使用者请从仓库根目录运行 [install.cmd](../install.cmd)。[中文说明](../docs/install.zh-CN.md)列出了安装目标和撤销方式。这里的命令仅供维护者在 Git 工作树中运行。

## 本地测试

在 Windows x64 上，从仓库根目录运行以下 PowerShell 命令。需要 uv 和 Python 3.13，测试环境放在已忽略的 `.venv` 下。若该目录另有用途，请换用全新的虚拟环境目录。

```powershell
uv venv --python 3.13 .\.venv\installer-tests
$python = '.\.venv\installer-tests\Scripts\python.exe'
uv pip install --python $python --require-hashes --only-binary :all: -r .\installer\yaml.lock
& $python -I -B -m unittest discover -s .\installer\tests -v
& $python -I -B -m unittest discover -s .\tests -v
```

单元测试使用内存配置和临时目录，无需真实客户端或已安装的 Studio。全量集成测试需要正式安装 Studio 和支持包。请选择独立的可写服务目录及测试账户目录。以下示例只操作这里指定的服务和模拟客户端目录，私有运行时和缓存仍在当前用户的本地应用目录。

```powershell
$isolated = @('--root', 'D:\RTTInstallTest', '--profile-root', 'D:\RTTFakeProfile')
$clients = 'codex,claude,cursor,copilot,vscode,deepseek,portable'
.\install.cmd @isolated --agents $clients --dry-run
.\install.cmd @isolated --agents $clients
.\install.cmd @isolated --agents $clients --check
.\install.cmd @isolated --agents $clients
.\install.cmd @isolated --undo
```

安装和检查均应返回 `ok=true`。在全空的测试目录下，全部勾选时首次写入 73 个文件。7 份配置和导出文件，另有 6 份各含 11 个文件的 Skill，两种 VS Code 入口共用一份。重复运行的 `changed` 应为 0。撤销后原有配置应逐字节恢复。模拟目录没有登录态，不能用这个结果代替真实客户端对话测试。

## 更新发布包

- `build_manifest.py` 只处理 Git 已跟踪的部署输入。新增或修改源码、文档和依赖后，先检查并暂存预期文件，再运行下列命令。检查清单变更，不要提交用户工程、真实配置、构建输出和缓存。
- `tested.lock` 锁定 Windows x64、Python 3.13 的服务依赖。`yaml.lock` 只供 DeepSeek 配置解析。更新时应重新生成带哈希的完整依赖清单，核对 wheel 来源，在新的虚拟环境中执行安装和 `uv pip check`。
- 修改 `install.cmd` 中的 uv 版本时，同时更新官方 wheel 地址、压缩包和可执行文件的 SHA-256。修改解释器版本时，同步检查私有安装路径和锁定依赖。
- 缺少旧版本受管理文件的更新会被拒绝。需要改名或删除部署文件时应先提供迁移路径，保留用户项目和现有撤销记录。

```powershell
& $python -I -B .\installer\build_manifest.py
git diff -- installer/payload.json
& $python -I -B -m unittest discover -s .\installer\tests -q
git diff --check
```

发布前还需在新解压的 ZIP 中验证双击入口、中文解压路径、离线复检、同名冲突和旧配置保护。移动解压目录后，从固定服务目录单独运行检查。对真实构建，使用全新项目名并核对 QEMU 结果。
