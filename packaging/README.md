# Windows 安装版、便携版与单文件版

## 安装包（适合分享）

`dist/installer/智能书源生成器-安装包-0.4.1.exe` 是完整安装包，包含运行环境。
安装到当前用户目录，提供桌面/开始菜单入口及卸载功能；双击后显示可见的启动和控制窗口，浏览器未出现时也能看到操作地址。托盘菜单可重新唤回窗口或退出。

一键构建：`scripts/build_installer.ps1`。本机自动识别项目下 `Inno Setup 7/ISCC.exe`，
也可用 `-InnoSetupDir` 指定其他安装位置。桌面打包依赖见 `requirements-desktop.txt`。
`-SmokeTest` 直接检查正式分享包；0.2.1 起在安装包本身内选择可写临时目录，并按实际权限处理快捷方式和卸载注册，不再依赖测试脚本替换临时目录。
详细流程与验证边界见 [docs/INSTALLER.md](../docs/INSTALLER.md)。
动态页面的 Playwright 组件和驱动随包提供，使用系统 Edge/Chrome，不另行下载 Chromium。普通跳转可继续加载，真实验证码、登录、付费及被拒绝页面会停止。

## 便携版

当前保留安装版，旧便携副本已清理。执行 `scripts/build_exe.ps1` 可重新构建便携目录版：`dist/启动.bat`、`LegadoBookSourceGenerator.exe` 和 `_internal/`。
**不需要安装 Python、Node.js 或依赖**；必须保留整个目录，不能只复制 EXE。
`dist/智能书源生成器-便携版.zip` 只包含程序和说明，不包含已有书源、设置、密钥或日志。

## 使用

1. 解压整个便携压缩包，双击 `启动.bat`；
2. 等待控制台显示 `界面地址: http://127.0.0.1:8000`（端口被占用时会自动换到 8001-8100）；
3. 浏览器会自动打开界面；
4. 输入小说网站网址，生成书源；
5. 关闭控制台窗口即停止服务。

## 数据位置

通过便携启动脚本运行时，数据保存在同目录的 `data/`（本项目为 `dist/data`）。
源码 `start.bat` 使用项目根目录的 `data/`。两者独立，不自动合并；可通过界面导入导出书源。

直接双击 EXE 或使用单文件版时，默认保存在：

```text
%LOCALAPPDATA%\LegadoBookSourceGenerator
```

包含 SQLite 数据库、设置、日志。如果该目录不可写，会自动退回到 EXE 同目录下的 `data`。

## 重新构建

在项目根目录执行：

```powershell
./scripts/build_exe.ps1
```

先在 `frontend` 目录执行 `npm ci`、`npm run typecheck`、`npm run build`。
脚本将程序构建到 `build/portable`，再更新 `dist` 中的程序文件并生成压缩包，保留 `dist/data`。
不要在程序仍运行时替换 EXE。

需要单文件版时执行：

```powershell
./scripts/build_exe.ps1 -SingleFile
```

输出 `dist/single-file/LegadoBookSourceGenerator.exe`，与便携目录版分开保存。

打包后可运行 `backend/.venv/Scripts/python.exe scripts/smoke_exe.py` 检查便携 EXE。
检查仅使用原创本地测试站和 `.exe-test-data-maintenance` 隔离数据，不操作用户书源。

构建依赖：PyInstaller 6.11.1。`scripts/offline_install.py` 可在 pip 不可用时安装打包依赖。

## 注意

- EXE 未做数字签名，Windows SmartScreen 可能提示“未知发布者”，选择“更多信息 → 仍要运行”；
- 单文件模式首次启动会解压到临时目录，杀毒软件可能稍慢或误报，可加入白名单；
- 程序只监听 `127.0.0.1`，不会对局域网/公网开放；
- 仍然不能在真实阅读 APP 内自动验证规则，需要人工导入实测。
