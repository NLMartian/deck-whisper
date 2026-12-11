# Deck Whisper

Deck Whisper 是一个用于 Steam Deck 游戏模式的 Decky 插件。通过背键或键盘快捷键开始录音后，sherpa-onnx 在本机用阿里流式 Paraformer INT8 持续解码。录音结束后，插件整理结果并粘贴简体中文。引擎和模型随安装包提供，运行时可离线使用。

## 安装与使用

1. 将 `deck-whisper-0.3.0.zip` 复制到 Steam Deck。已安装 Decky Loader 的设备可以在游戏模式下打开 `…` → Decky → 设置 → 通用，启用开发者模式。
2. 在 Decky 设置的开发者页面选择 **Install Plugin from ZIP File**，选中 ZIP 并安装。
3. 打开 Decky 的 **Deck Whisper** 面板，确认快捷键已启用。默认是 **L4** 加 **按住录音**。在 **快捷键来源** 可选择 Steam Deck 背键或 **键盘 / Steam Input**。想在面板先试用识别，可以点 **试录普通话**，说完后再点 **停止试录并识别**。
4. 回到游戏并聚焦聊天、搜索或其他文本框。选 **按住录音** 时，按住所选键说话，松开后输入。选 **短按切换** 时，按一次开始录音，再按一次结束并输入。两种方式都最多录音 20 秒，粘贴后可以自行检查并发送。

## 绑定左触摸板虚拟菜单

将 **快捷键来源** 设为 **键盘 / Steam Input**，选一个游戏中空闲的键，例如 `F8`。在该游戏的 Steam Input 布局中，将左触摸板虚拟菜单里的一个项目映射为同一个键。

- **短按切换**适合只发送一次短按的菜单项。点击该项目开始录音，再点击同一项目结束。Steam Input 中使用普通键盘动作即可，由插件管理录音状态。
- **按住录音**需要菜单项持续发出按住状态，并在松开时发出释放。对于支持 **始终** 激活的菜单，选中时按住该键，手指离开时释放该键。[Steam Input 输入源模式](https://partner.steamgames.com/doc/features/steam_controller/input_source_modes)

## Dota 2 术语纠错

面板中的 **Dota 2 术语纠错** 默认开启，应用于 Steam 上的 Dota 2（App ID `570`）和面板试录。术语表覆盖「小黑」「牛头」「大屁股」「VS」「PA」等英雄简称，以及「A杖」「龙心」「跳刀」「BKB」「分身斧」等物品简称。它会把「龙芯」纠正为「龙心」，将模型拆开的 `v s` 和 `p a` 拼回 `VS` 和 `PA`。词表在 `py_modules/deck_whisper/dota2_terms.tsv`，每行第一列是输出写法，其余列是可匹配的误写。

识别采用 Paraformer 的贪心解码，术语表在简体转换后执行字面匹配。Paraformer 可能输出没有标点的连续文字。[sherpa-onnx 模型说明](https://k2-fsa.github.io/sherpa/onnx/pretrained_models/online-paraformer/paraformer-models.html) · [Dota 2 中文官网](https://www.dota2.com.cn/article/details/20260325/220463.html)

## 游戏与设备兼容性

- 游戏内粘贴面向 SteamOS 游戏模式的 XWayland 窗口，包括通过 XWayland 运行的 Proton 游戏。游戏文本框需要支持 `Ctrl+V` 和中文字符。
- 背键模式监听 Steam Deck 内置手柄。键盘模式监听当前游戏的 XWayland 键盘事件，可使用实体键盘或 Steam Input 发出的按键。游戏也会收到对应按键，请选择该游戏布局中空闲的键。
- 如果焦点切换或游戏未接受粘贴，可以在插件面板中查看、复制上一次识别结果。
- 插件通过 PipeWire 使用 SteamOS 的默认麦克风。录音与上一次识别结果只在内存中保存，重载插件后清除。每次自动输入会将识别结果放入系统剪贴板。

## 从源码构建

构建需要 Node.js 22+、pnpm 11、Python 3.9+ 和 `curl`。在 x86-64 Linux 上使用 C 编译器，其他平台使用 Zig 0.14.1 交叉编译 Linux x86-64 的识别程序。

```sh
pnpm install --frozen-lockfile
pnpm typecheck
python3 -m unittest discover -s tests
pnpm package
```

ZIP 输出到 `release/`。构建脚本会下载并校验 sherpa-onnx Linux 运行库、模型和 Python 依赖。若构建机无法直连 Hugging Face，可通过已配置的 HTTPS 代理运行命令，或先将模型下载到 `.build/sherpa/models/`。模型下载地址与 SHA-256 校验值见 `scripts/package.py`。

开发时，Steam Deck 上依次验证面板试录、Proton 游戏的可粘贴文本框、Steam Input 菜单触发、识别期间切换焦点和待机唤醒后的快捷键。背键组合在两键都按下时触发；按住录音模式下，松开任意一键即结束。
