import { isTauri } from "@tauri-apps/api/core";

/**
 * In the desktop app the shell plugin only opens addresses matched by
 * `plugins.shell.open` in tauri.conf.json.
 */
export async function openExternal(url: string): Promise<void> {
  if (!isTauri()) {
    window.open(url, "_blank", "noopener,noreferrer");
    return;
  }
  const { open } = await import("@tauri-apps/plugin-shell");
  await open(url);
}
