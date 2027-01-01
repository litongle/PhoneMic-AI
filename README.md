# PhoneMic AI

把手机变成 Windows 的输入框。用平时的手机输入法说话或打字，再把文字、照片和截图填到电脑当前的 AI 对话框里。

[使用指南](AI-Guide.md) · [Android 构建说明](android/README.md) · [工具箱说明](USER_GUIDE.md) · [反馈问题](https://github.com/litongle/PhoneMic-AI/issues)

## 下载安装 · [2.2 正式版](https://github.com/litongle/PhoneMic-AI/releases/tag/v2.2)

| 平台 | 下载 | 使用方法 |
| --- | --- | --- |
| Windows x64 | [电脑便携版 ZIP](https://github.com/litongle/PhoneMic-AI/releases/latest/download/PhoneMic-Windows-x64.zip) | 完整解压，保留 `_internal` 文件夹，双击 `PhoneMic.exe`。 |
| Android 8.0 及以上 | [手机安装包 APK](https://github.com/litongle/PhoneMic-AI/releases/latest/download/PhoneMic-Android.apk) | 在手机上安装后打开，扫描电脑配对码。 |

只想先试用时，下载 Windows 版即可。电脑端已内置手机网页与安卓安装包，手机浏览器配对后可从「工具箱」下载 APK。

[查看最新版本和更新说明](https://github.com/litongle/PhoneMic-AI/releases/latest) · [下载 SHA-256 校验文件](https://github.com/litongle/PhoneMic-AI/releases/latest/download/SHA256SUMS.txt)

**从旧版升级**　先保存手机草稿，在电脑端选择「程序 → 退出」，将新版解压到独立文件夹再启动。安卓端可用同签名的 APK 覆盖安装。请同时更新两端，以便使用设备记忆和原生视频。

## 2.2 悬浮鼠标与局域网桌面

手机打开「工具箱 → 桌面 → 开始共享」。你可以切换应用窗口、横屏全屏查看代码、双指缩放、点按或拖动操作电脑，也可以在手机上框选画面，直接加入 AI 草稿。

![安卓端横屏全屏，箭头指向代码，右下角是可拖动的悬浮鼠标。画面为模拟示例。](docs/images/floating-mouse.png)

- **悬浮鼠标**　共享先进入「查看」。点「鼠标」后，单指滑动移动箭头，轻点画面会左击箭头所在位置。用悬浮面板的右键打开菜单，上下滑动中间滚轮翻页，拖动左键选中文字。拖动六个点挪动面板，轻点收起或展开。
- **减少误触**　桌面「设置」里可以调指针速度，也可以关闭轻点左击，只用面板按键。喜欢直接点按电脑画面时，切换到「直接触屏」即可。手机会记住这些偏好。
- **记住手机**　首次在电脑上核对设备码，选择「允许并记住这台手机」。手机切到后台会停止共享，回来后点「开始共享」即可重新验证设备。可在电脑「程序 → 已记住的手机」撤销授权。普通输入配对仍然独立。
- **原生视频**　安卓客户端通过 MediaCodec 播放独立加密的 H.264 视频流。Windows 优先尝试 NVENC 和 Quick Sync，必要时使用软件编码。自动和高清模式在画面稳定后补发无损图片，方便阅读小字。
- **兼容模式**　浏览器或原生视频不可用时，可通过加密连接接收连续图像，完整画面的流畅模式还会尝试 WebRTC 直连。浏览器共享需要逐次确认。

桌面画面仅限同一局域网。电脑端会显示停止按钮。被遮挡的窗口区域会隐藏，最小化窗口需要先恢复。外网仅保留输入与原有工具功能。

## 怎么用

1. 在 Windows 上启动 PhoneMic，让手机和电脑连接同一个可信局域网。
2. 用手机浏览器或配套的安卓客户端扫描电脑上的二维码。若两端显示识别码，核对一致后在电脑上允许连接。
3. 点击电脑上的目标输入框。手机顶部会显示应用名和可获取的窗口标题。
4. 在手机上用键盘听写、打字或选图，点 **填入电脑**。检查文字和附件后，如需提交，再点 **发送给 AI** 并确认。

手机浏览器可以直接使用。安卓客户端另支持记住电脑、扫码连接和从系统分享菜单接收图文。语音识别由手机输入法完成，是否联网取决于输入法设置。

## 输入和编辑

| 功能 | 使用方式 |
| --- | --- |
| 预览后填入 | 电脑悬浮窗同步显示手机草稿。改好后再填入，适合长指令和多行文字。 |
| 实时输入 | 文字随输入法更新直接写入当前光标。带草稿切窗时自动跟随新目标，回到预览，避免重复输入。 |
| 图文输入 | 从相册选图或拍照，一次最多 4 张。也可从手机发起或取消 Windows 区域截图。 |
| 再次编辑 | 点「编辑上一条」或「历史」取回本次打开期间最近 20 条文字。要替换电脑原文，请先选中原文。 |
| 常用指令 | 编辑六个快捷按钮，快速插入常用的检查、测试和总结要求。 |

图片附件需要目标应用支持粘贴截图。窗口标题和焦点由 Windows 提供，同一应用内的不同输入框可能共用窗口标识。实时输入时请保持光标位置不变。工具箱还支持键鼠控制，请只配对自己的设备。

## 在 Windows 上从源码运行

需要 Git、[uv](https://docs.astral.sh/uv/) 和 Python 3.13。以下命令在 PowerShell 中执行。

```powershell
git clone https://github.com/litongle/PhoneMic-AI.git
cd PhoneMic-AI
uv sync --locked --python 3.13
.\.venv\Scripts\python.exe -m phonemic.PhoneMic
```

## 构建安装包

安卓端需要 JDK 17 或更高版本、Android SDK Platform 35、Build Tools 35.0.0 和 PowerShell 7。设置 `JAVA_HOME` 与 `ANDROID_HOME`，或参考 [Android 构建说明](android/README.md) 指定路径。

```powershell
pwsh -NoProfile -File android/build.ps1
uv pip install --python .venv\Scripts\python.exe pyinstaller==6.22.3
powershell -NoProfile -File tools/build-portable.ps1
```

- 安卓安装包生成在 `outputs/PhoneMic-Android.apk`。首次构建会生成本地签名，请妥善保存 `android/signing/`，后续覆盖安装需要相同签名。
- Windows 程序生成在 `outputs/PhoneMic-Windows/`，分发时请保留整个目录。如果构建时已有 APK，配对后的手机浏览器可在「工具箱」里下载。
- 仓库提供源码和构建脚本。修改手机页面后，请重新构建安卓客户端，再打包 Windows 端。

## 运行测试

```powershell
.\.venv\Scripts\python.exe -m playwright install chromium --only-shell
.\.venv\Scripts\python.exe -m pytest -q
# 已构建 APK 时，可额外验证安装包内置页面与配对流程
.\.venv\Scripts\python.exe android/tests/check_apk.py
```

## 来源与许可

本项目基于 [franj/PhoneMic](https://github.com/franj/PhoneMic/tree/c0feab19c339611eb7d989c6de6f3ac090df0500)，保留上游提交历史。本版新增 Windows 图文输入、手机编辑页、安卓伴侣及相关测试。新版图文功能需要本仓库的电脑端与手机端配合使用。

沿用 [Apache License 2.0](LICENSE)。第三方组件见 [NOTICE.txt](NOTICE.txt)、[NOTICE_en.txt](NOTICE_en.txt)、[桌面视频组件声明](NOTICE-Desktop.txt) 和 [安卓组件声明](android/NOTICE.android.txt)。PySide6 和 Qt 相关条款见 [LICENSE.LGPL.txt](LICENSE.LGPL.txt)。

© 2026 PhoneMic 开发者。感谢上游作者和贡献者。
