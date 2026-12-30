# UU 自定义屏保

把网易UU远程的「隐私屏保」换成你自己选的图片。不修改 UU 的任何安装文件，也不需要会员。

## 快速使用

1. 把 `dist\UU自定义屏保.exe` 复制到**被控端电脑**（也就是远程控制时、需要显示屏保的那台电脑）。
2. 双击运行，点「选择图片」，选一张你喜欢的图（建议 1920×1080 以上）。
3. 选择显示方式（填满裁切 / 完整显示 / 拉伸铺满），保持「自动替换隐私屏保」开启。
4. **点「安装」安装守护组件**，在 UAC 弹窗点「是」（只需一次，详见下文）。
5. 关掉窗口即可，程序会缩到托盘继续守护。

UU远程开启隐私屏保时，本机会自动显示你的图片；关闭隐私屏保后自动恢复。

## 守护组件（SYSTEM）

UU远程 4.48 起，隐私屏保窗口 `GameViewerPrivateWindowClass` 由 SYSTEM 权限的
`GameViewerServer.exe` 创建。普通权限程序创建的窗口无法压过它（所有跨进程窗口操作
都会返回 `ERROR_ACCESS_DENIED`），所以需要一个以 SYSTEM 身份运行的守护组件：

- 安装时创建一个开机启动的计划任务（名称「UU自定义屏保守护」），把 exe 复制到
  `C:\Program Files\UU自定义屏保\`，并以 `--launcher` 参数运行；
- 启动器把代理进程投放到当前登录用户的桌面会话，代理检测到隐私窗口后创建全屏
  覆盖层；
- UU 的隐私窗口运行在更高的 z-band（UIAccess 层级，band 2），普通/SYSTEM 进程都无法
  通过置顶或 owner 覆盖它，因此代理会把 UU 的隐私窗口**移出屏幕**，再由覆盖层显示
  你的图片；
- 覆盖层设置 `WDA_EXCLUDEFROMCAPTURE` 且完全鼠标穿透，因此**远控画面里仍然是正常桌面**，
  手机端的鼠标操作也不受影响；
- 使用「纯黑背景」预设时，代理会在被控期间把屏幕亮度降到面板里设定的值（0–50%，默认 10%），
  退出被控后自动恢复原亮度；使用自定义图片时不会改动亮度；
- UU 隐私屏保关闭后，代理撤下覆盖层，并把被挪走的 UU 隐私窗口恢复原位。

面板上的「卸载」会停止并删除计划任务、结束代理进程并清理安装目录。

## 工作原理

UU远程开启隐私屏保时，被控端桌面上会出现一个名为 `GameViewerPrivateWindowClass`
（旧版本为 `GameViewerPrivacyMonitorWindowClass`）的置顶窗口。安装守护组件后，由
SYSTEM 权限的代理负责检测和覆盖：

- 出现时，在所有显示器上创建置顶覆盖窗口并渲染你选的图片；
- 把 UU 的隐私窗口移出屏幕（该窗口在更高的 z-band，无法靠层级覆盖）；
- 窗口消失后立即撤下覆盖层。

## 小贴士与限制

- 在被控端电脑上保持本工具运行（可勾选「开机自动启动」）。
- 快捷键 `Ctrl+Alt+S`：手动显示 / 隐藏覆盖，方便验证。
- 托盘菜单：打开面板、预览（点屏幕退出）、暂停 / 启用替换、退出。
- 「纯黑背景」按钮一键使用纯黑预设；配合「被控时调暗屏幕」滑块（仅纯黑预设生效），
  可让被控端看起来像关屏。
- 配置保存在 `C:\ProgramData\UUPrivacyScreensaver\config.json`（旧版
  `%APPDATA%\UUPrivacyScreensaver\` 会自动迁移）。
- 守护组件的日志在 `C:\ProgramData\UUPrivacyScreensaver\agent.log` / `launcher.log`。
- 需要 Windows 10 2004 及以上系统，`WDA_EXCLUDEFROMCAPTURE` 才能保证远控画面不受影响；
  老系统会退化为「捕获时显示黑块」。
- 如果 UU 使用「增强隐私 / 安全桌面」模式，覆盖层可能盖不上去；普通隐私屏保不受影响。
- UU 客户端升级后如果窗口类名发生变化，需要同步更新检测逻辑。

## 从源码运行 / 重新打包

```powershell
# 直接运行
py -3.14 -m venv .venv
.\.venv\Scripts\python -m pip install PySide6 Pillow
.\.venv\Scripts\python app.py

# 一键打包
powershell -ExecutionPolicy Bypass -File build.ps1
```

## 本地验证模式

没有 UU 会话时，可以创建一个同名的测试窗口来验证覆盖效果：

```powershell
.\.venv\Scripts\python app.py --test-window --seconds 20
```

## 文件说明

- `app.py`：主程序（PySide6 + Win32 API）
- `agent.py`：SYSTEM 守护代理（无 Qt，仅 ctypes + Pillow）
- `assets\icon.ico`：应用图标
- `build.ps1`：重新打包脚本
- `dist\UU自定义屏保.exe`：可直接双击运行的成品
