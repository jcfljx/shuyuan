# 安装版制作与分享

## 分享给别人

发送 `dist/installer/智能书源生成器-安装包-0.4.1.exe` 即可，对方无需安装 Python、Node.js 或 Inno Setup。
安装时可以选择位置及桌面快捷方式；安装包只包含程序、依赖和说明，不包含制作者的书源、设置、日志、历史任务或 API Key。
0.3.2 起包含 Playwright 和驱动，动态页面使用系统 Edge/Chrome 的隔离临时上下文，不读个人浏览器资料。系统至少需有其中一个浏览器；普通 HTTP 页面不启动自动化浏览器。

安装后双击快捷方式，程序准备完成后显示一个可见的启动窗口，提供打开界面、复制地址和退出程序。浏览器未出现时也不会无声地停在后台。
操作界面仍由浏览器呈现；自动浏览器请求不再阻塞服务监控和退出信号。再次启动会唤回同一控制窗口。关闭窗口或浏览器后服务仍在运行，完全退出需使用窗口或托盘中的退出功能。
安装包先尝试当前临时目录，再尝试用户数据目录和安装包旁的专用目录，仅对子进程设置 TEMP/TMP，不修改系统环境变量或文件夹权限。
遇到禁止创建快捷方式或系统卸载注册项的权限限制时，会跳过相应可选项并提示，程序仍可从安装目录打开。
通知区域（可能位于任务栏上箭头内）的书本图标提供“打开界面”“打开数据和日志目录”“退出程序”。
再次打开快捷方式会重用已有实例。默认只在 `127.0.0.1` 上提供服务，不需要对外开放端口。

## 数据与更新

安装版默认数据目录：`%LOCALAPPDATA%\LegadoBookSourceGenerator`。
源码与便携版的 `data` 目录相互独立；如需转移书源，可在原版导出 JSON，再在安装版导入。

更新前从托盘退出，运行新版安装包，保留安装路径即可覆盖升级。
Windows“已安装的应用”中可以卸载，也可从开始菜单或安装目录的“卸载.bat”操作。卸载入口会准备可写临时目录。
升级和卸载默认保留用户数据。确认不再需要时，可以自行删除数据目录；删除前请备份书源和设置。

## 修改源码后重新制作

在项目根目录执行：

```powershell
.\scripts\build_installer.ps1
```

脚本依次执行前端类型检查和构建、生成图标、PyInstaller 桌面版打包、Inno Setup 编译，再用 Windows 自带的 .NET Framework 编译器生成单文件安装启动层。
启动层内嵌安装内容并校验 SHA256，发布目录只保留分享包和校验文件；原始 Inno 安装内容位于 `build/installer-payload`。
使用项目内 `Inno Setup 7`，也会检查 `INNO_SETUP_DIR` 和常见安装位置：

```powershell
.\scripts\build_installer.ps1 -InnoSetupDir 'E:\书\Inno Setup 7'
```

前端已确认构建且未变更时可加 `-SkipFrontend`。
发布版本号来自 `backend/app/__init__.py`；修改该版本号后，安装包名称与安装器版本会同步更新。
程序在 `build/installer-program` 构建，不会覆盖现有便携版或处理用户 `data`。

制作环境另需：

```powershell
backend\.venv\Scripts\python.exe -m pip install -r packaging/requirements-desktop.txt pyinstaller==6.11.1
```

安装包内提供 pystray 源码和相关授权，可在 `_internal/third_party` 中查看和替换。

## 验证方式与边界

后端自动化测试：`cd backend; .venv\Scripts\python.exe -m pytest`。
安装程序检查：`scripts/smoke_installer.py`，默认要求当前用户未正式安装该产品，并只使用项目内的独立目录。
检查会通过 Windows 窗口 API 确认启动窗口真实可见、重复启动复用同一窗口，而不只检查后台进程和 HTTP。
检查同时使用原创陌生模板验证：多级入口、误导性的 URL 路径和无搜索接口时，仍能发现详情、目录与正文并生成已验证书源。

可使用以下命令，直接验证正式安装包：

```powershell
.\scripts\build_installer.ps1 -SkipFrontend -SmokeTest
```

0.2.1 已直接在原有 TEMP 受限的执行环境中验证文件安装、托盘启动、重复启动、生成下载、覆盖升级和卸载后的数据保留，不再为测试替换 TEMP/TMP。
当前环境中的快捷方式和卸载注册写入实际受限，正式包会自动跳过并提示；允许写入时的 Windows 集成仍需在正常用户会话中确认。

安装包未做数字签名。遇到 Windows 发布者提示时，应核对文件来源。
真实 Android 阅读 APP 导入、真实 AI 服务、完整浏览器点击流仍不属于安装包检查范围。

## 清理旧发布文件

覆盖升级并验证新版本后，可运行 `scripts/cleanup_old_releases.ps1 -KeepVersion 0.4.1` 预览清单，加 `-Apply` 执行。
脚本核对新版已安装，清理旧安装包、便携程序和编译/测试副本，并检查当前用户下载目录中的同款旧安装包；保留源码、书源 JSON、设置、数据库和用户数据备份。删除清单写入 `data/cleanup-old-releases.json`。
