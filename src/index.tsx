import { addEventListener, callable, definePlugin, removeEventListener, toaster } from "@decky/api";
import {
  ButtonItem, DropdownItem, PanelSection, PanelSectionRow, ToggleField, staticClasses,
} from "@decky/ui";
import { useEffect, useState } from "react";
import { FaMicrophone } from "react-icons/fa";

const backButtons = ["L4", "R4", "L5", "R5", "L4+R4", "L5+R5"];
type RecordingMode = "hold" | "toggle";
type ShortcutSource = "back" | "keyboard";
type Status = {
  revision: number;
  enabled: boolean;
  shortcut: string;
  dota_terms: boolean;
  recording_mode: RecordingMode;
  controller: "disabled" | "waiting" | "ready" | "permission" | "waiting_game" | "keyboard_unavailable";
  phase: "idle" | "recording" | "recognizing";
  test: boolean;
  message: string;
  transcript: string;
};

const getStatus = callable<[], Status>("get_status");
const getKeyboardKeys = callable<[], string[]>("get_keyboard_keys");
const setSettings = callable<[
  enabled: boolean, shortcut: string, dotaTerms: boolean, recordingMode: RecordingMode,
], Status>("set_settings");
const toggleTest = callable<[], Status>("toggle_test");
const copyTranscript = callable<[], Status>("copy_transcript");
const statusEvent = "dictation_status";

const controllerMessages: Record<Status["controller"], string> = {
  disabled: "游戏快捷键已关闭",
  waiting: "正在等待 Steam Deck 内置手柄",
  ready: "快捷键就绪",
  permission: "Decky 无法读取内置手柄，请检查 SteamOS 的设备权限",
  waiting_game: "进入游戏后，键盘快捷键就绪",
  keyboard_unavailable: "当前游戏窗口的键盘快捷键不可用",
};

function Content() {
  const [status, setStatus] = useState<Status>();
  const [keyboardKeys, setKeyboardKeys] = useState<string[]>([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  function applyStatus(next: Status) {
    setStatus((current) => !current || next.revision >= current.revision ? next : current);
  }

  useEffect(() => {
    let active = true;
    const listener = addEventListener<[Status]>(statusEvent, applyStatus);
    void Promise.all([getStatus(), getKeyboardKeys()]).then(([next, keys]) => {
      if (active) {
        applyStatus(next);
        setKeyboardKeys(keys);
      }
    }).catch(() => {
      if (active) setError("无法连接语音输入服务，请从 Decky 重新加载插件。");
    });
    return () => {
      active = false;
      removeEventListener(statusEvent, listener);
    };
  }, []);

  async function run(action: () => Promise<Status>) {
    setBusy(true);
    setError("");
    try {
      applyStatus(await action());
    } catch {
      setError("操作失败，请从 Decky 重新加载插件后重试。");
    } finally {
      setBusy(false);
    }
  }

  function saveSettings(changes: Partial<Pick<Status, "enabled" | "shortcut" | "dota_terms" | "recording_mode">>) {
    if (!status) return;
    const next = { ...status, ...changes };
    void run(() => setSettings(next.enabled, next.shortcut, next.dota_terms, next.recording_mode));
  }

  const shortcutSource: ShortcutSource = status && !backButtons.includes(status.shortcut) ? "keyboard" : "back";

  return (
    <>
      <PanelSection title="语音输入">
        {status && <>
          <PanelSectionRow>
            <ToggleField
              label="启用游戏快捷键"
              description={controllerMessages[status.controller]}
              checked={status.enabled}
              disabled={busy}
              onChange={(enabled) => saveSettings({ enabled })}
            />
          </PanelSectionRow>
          <PanelSectionRow>
            <DropdownItem
              label="快捷键来源"
              rgOptions={[
                { data: "back", label: "Steam Deck 背键" },
                { data: "keyboard", label: "键盘 / Steam Input" },
              ]}
              selectedOption={shortcutSource}
              disabled={busy || keyboardKeys.length === 0}
              onChange={({ data }) => {
                if (data !== shortcutSource) saveSettings({ shortcut: data === "keyboard" ? "F8" : "L4" });
              }}
            />
          </PanelSectionRow>
          <PanelSectionRow>
            <DropdownItem
              label="录音快捷键"
              description={shortcutSource === "keyboard" ? "将 Steam Input 菜单项映射为同一个键。" : undefined}
              rgOptions={(shortcutSource === "keyboard" ? keyboardKeys : backButtons)
                .map((shortcut) => ({ data: shortcut, label: shortcut }))}
              selectedOption={status.shortcut}
              disabled={busy}
              onChange={({ data }) => saveSettings({ shortcut: data })}
            />
          </PanelSectionRow>
          <PanelSectionRow>
            <DropdownItem
              label="录音方式"
              description={status.recording_mode === "hold" ? "按住录音，松开后输入。" : "按一次开始，再按一次结束并输入。"}
              rgOptions={[
                { data: "hold", label: "按住录音" },
                { data: "toggle", label: "短按切换" },
              ]}
              selectedOption={status.recording_mode}
              disabled={busy}
              onChange={({ data }) => saveSettings({ recording_mode: data as RecordingMode })}
            />
          </PanelSectionRow>
          <PanelSectionRow>
            <ToggleField
              label="Dota 2 术语纠错"
              description="在 Dota 2 和面板试录中修正常见同音误写。"
              checked={status.dota_terms}
              disabled={busy || status.phase !== "idle"}
              onChange={(dotaTerms) => saveSettings({ dota_terms: dotaTerms })}
            />
          </PanelSectionRow>
          <PanelSectionRow>
            <ButtonItem
              layout="below"
              disabled={busy || status.phase === "recognizing" || (status.phase === "recording" && !status.test)}
              onClick={() => void run(toggleTest)}
            >
              {status.test && status.phase === "recording" ? "停止试录并识别" : "试录普通话"}
            </ButtonItem>
          </PanelSectionRow>
          <PanelSectionRow>
            <div role="status" aria-live="polite">
              {status.message || "Paraformer INT8 离线识别 · 每次最多 20 秒"}
            </div>
          </PanelSectionRow>
        </>}
        {error && <PanelSectionRow><div role="alert">{error}</div></PanelSectionRow>}
        {!status && !error && <PanelSectionRow><div>正在连接语音输入服务…</div></PanelSectionRow>}
      </PanelSection>
      {status?.transcript && (
        <PanelSection title="上次识别结果">
          <PanelSectionRow>
            <div lang="zh-Hans" style={{ overflowWrap: "anywhere", userSelect: "text" }}>
              {status.transcript}
            </div>
          </PanelSectionRow>
          <PanelSectionRow>
            <ButtonItem
              layout="below"
              disabled={busy || status.phase !== "idle"}
              onClick={() => void run(copyTranscript)}
            >
              复制到剪贴板
            </ButtonItem>
          </PanelSectionRow>
        </PanelSection>
      )}
    </>
  );
}

export default definePlugin(() => {
  const listener = addEventListener<[string]>("dictation_toast", (body) => {
    toaster.toast({ title: "Deck Whisper", body });
  });

  return {
    name: "Deck Whisper",
    titleView: <div className={staticClasses.Title}>语音输入</div>,
    content: <Content />,
    icon: <FaMicrophone />,
    onDismount: () => removeEventListener("dictation_toast", listener),
  };
});
