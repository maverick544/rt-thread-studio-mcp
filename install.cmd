@echo off
setlocal EnableExtensions DisableDelayedExpansion
rem Windows x64. Only this process uses the private uv and Python directories.
if not defined LOCALAPPDATA goto :missinghome
set "RTT_SETUP=%~dp0installer\install.py"
if not exist "%RTT_SETUP%" goto :unpack
set "RTT_BOOT=%LOCALAPPDATA%\RTThreadStudioMCP-Tools"
set "RTT_UV=%RTT_BOOT%\uv-0.12.17.exe"
set "UV_PYTHON_INSTALL_DIR=%RTT_BOOT%\python"
set "UV_PYTHON_BIN_DIR=%RTT_BOOT%\bin"
set "UV_CACHE_DIR=%RTT_BOOT%\cache"
set "UV_NO_CONFIG=1"
set "UV_HTTP_TIMEOUT=60"
set "UV_HTTP_RETRIES=3"
set "PYTHONUTF8=1"
set "RTT_PY=%UV_PYTHON_INSTALL_DIR%\cpython-3.13.15-windows-x86_64-none\python.exe"
set "RTT_INTERACTIVE="
if "%~1"=="" set "RTT_INTERACTIVE=yes"
echo RT-Thread Studio MCP + Skill / Windows x64 1>&2
echo Checking private runtime. First use downloads uv and Python over HTTPS. 1>&2
"%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" -NoLogo -NoProfile -NonInteractive -Command ^
  "$ErrorActionPreference='Stop'; $ProgressPreference='SilentlyContinue';" ^
  "if (-not [Environment]::Is64BitOperatingSystem) { throw 'Windows x64 is required.' };" ^
  "function Get-RttSha([string]$file){$s=[IO.File]::OpenRead($file); $h=[Security.Cryptography.SHA256]::Create(); try { [BitConverter]::ToString($h.ComputeHash($s)).Replace('-','') } finally {$h.Dispose(); $s.Dispose()} };" ^
  "$dest=$env:RTT_UV; $expected='2019cdf564cb8f749262f5f021cedc75a99abb1c6081227ca340bbcda972611d';" ^
  "if (Test-Path -LiteralPath $dest -PathType Leaf) { if ((Get-RttSha $dest) -ne $expected) { throw 'Cached uv failed verification. Check the Tools folder.' }; exit 0 };" ^
  "[void][IO.Directory]::CreateDirectory($env:RTT_BOOT); Add-Type -AssemblyName System.IO.Compression.FileSystem;" ^
  "[Net.ServicePointManager]::SecurityProtocol=[Net.SecurityProtocolType]::Tls12;" ^
  "$tmp=Join-Path $env:RTT_BOOT ([guid]::NewGuid().ToString('N'));$zip=$tmp+'.zip';" ^
  "$wheel=@{url='https://files.pythonhosted.org/packages/54/19/1d5009571cecd0b1c4260823e95dc0c11ccc9429ad0a7cadebab855886cc/uv-0.12.17-py3-none-win_amd64.whl';sha='7a14aafc5d5816cebfb8b61b8529fe6f9b99210363523fe2a9d441e757bd3cb7';entry='uv-0.12.17.data/scripts/uv.exe'};" ^
  "$release=@{url='https://github.com/astral-sh/uv/releases/download/0.12.17/uv-x86_64-pc-windows-msvc.zip';sha='a252121d5b59398fcb137c6ea448176459a44010f33f67e0072305a637119ca7';entry='uv.exe'};" ^
  "try { $attempt=0; foreach ($source in @($wheel,$release,$wheel)) { $attempt++; [Console]::Error.WriteLine(('Downloading uv from {0} (attempt {1}/3)' -f ([uri]$source.url).Host,$attempt));" ^
  "try { Invoke-WebRequest -UseBasicParsing -Uri $source.url -OutFile $zip -TimeoutSec 100; break } catch { if ($attempt -eq 3) { throw } } };" ^
  "if ((Get-RttSha $zip) -ne $source.sha) { throw 'Downloaded uv archive failed verification.' };" ^
  "$arc=[IO.Compression.ZipFile]::OpenRead($zip); try { [IO.Compression.ZipFileExtensions]::ExtractToFile($arc.GetEntry($source.entry),$tmp) } finally { $arc.Dispose() };" ^
  "if ((Get-RttSha $tmp) -ne $expected) { throw 'Extracted uv failed verification.' }; [IO.File]::Move($tmp,$dest)" ^
  "} finally { [IO.File]::Delete($zip); [IO.File]::Delete($tmp) }"
if errorlevel 1 goto :failed
if exist "%RTT_PY%" goto :launch
"%RTT_UV%" --no-config python install 3.13.15 --no-bin --no-registry --install-dir "%UV_PYTHON_INSTALL_DIR%"
if errorlevel 1 goto :failed
if not exist "%RTT_PY%" goto :failed
:launch
"%RTT_PY%" -I -B -X utf8 "%RTT_SETUP%" %*
set "RTT_RC=%errorlevel%"
if not "%RTT_RC%"=="0" if defined RTT_INTERACTIVE pause
exit /b %RTT_RC%
:unpack
echo Extract the complete GitHub ZIP to a local folder first.
if "%~1"=="" pause
exit /b 2
:missinghome
echo Windows LOCALAPPDATA is missing.
exit /b 2
:failed
echo Runtime setup failed. See docs\install.zh-CN.md and try again.
if defined RTT_INTERACTIVE pause
exit /b 1
