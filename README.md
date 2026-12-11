# Deck Whisper

Deck Whisper 是一个用于 Steam Deck 游戏模式的 Decky 插件。长按背键说普通话时，sherpa-onnx 在本机用阿里流式 Paraformer INT8 持续解码。松开背键后，插件整理结果并粘贴简体中文。引擎和模型随安装包提供，运行时可离线使用。

## 安装与使用

1. 将 `deck-whisper-0.2.1.zip` 复制到 Steam Deck。已安装 Decky Loader 的设备可以在游戏模式下打开 `…` → Decky → 设置 → 通用，启用开发者模式。
2. 在 Decky 设置的开发者页面选择 **Install Plugin from ZIP File**，选中 ZIP 并安装。
3. 打开 Decky 的 **Deck Whisper** 面板，确认快捷键已启用。默认是 **L4**，可改为 **R4、L5、R5、L4+R4 或 L5+R5**。如果想先确认麦克风和简体中文识别，可以点 **试录普通话**，说完后再点 **停止试录并识别**。
4. 回到游戏，打开聊天、搜索或其他文本框。按住所绑定的背键说话，松开后等待识别和粘贴。一次最多录音 20 秒，粘贴后可以自行检查并发送。

## Dota 2 术语纠错

面板中的 **Dota 2 术语纠错** 默认开启，应用于 Steam 上的 Dota 2（App ID `570`）和面板试录。术语表覆盖「小黑」「牛头」「大屁股」「VS」「PA」等英雄简称，以及「A杖」「龙心」「跳刀」「BKB」「分身斧」等物品简称。它会把「龙芯」纠正为「龙心」，将模型拆开的 `v s` 和 `p a` 拼回 `VS` 和 `PA`。词表在 `py_modules/deck_whisper/dota2_terms.tsv`，每行第一列是输出写法，其余列是可匹配的误写。

识别采用 Paraformer 的贪心解码，术语表在简体转换后执行字面匹配。Paraformer 可能输出没有标点的连续文字。[sherpa-onnx 模型说明](https://k2-fsa.github.io/sherpa/onnx/pretrained_models/online-paraformer/paraformer-models.html) · [Dota 2 中文官网](https://www.dota2.com.cn/article/details/20260325/220463.html)

## 游戏与设备兼容性

- 游戏内粘贴面向 SteamOS 游戏模式的 XWayland 窗口，包括通过 XWayland 运行的 Proton 游戏。游戏文本框需要支持 `Ctrl+V` 和中文字符。
- 快捷键监听 Steam Deck 内置手柄的实体背键。游戏仍会收到背键原有的映射，建议选用该游戏布局中空闲的背键。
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

开发时，Steam Deck 上依次验证面板试录、Proton 游戏的可粘贴文本框、识别期间切换焦点和待机唤醒后的快捷键。按住组合键时，两键均按下才开始录音，松开任意一键停止。
