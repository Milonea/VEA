import { Command, type Child } from "@tauri-apps/plugin-shell";
import { BridgeClient } from "./bridge-client.js";

/**
 * Spawn the Python bridge. Release builds run the frozen sidecar
 * (`binaries/vea-bridge-<target-triple>`, built with PyInstaller); dev builds
 * run `python3 -m vea.studio_bridge` from an environment with `pip install -e ./engine`.
 */
export async function startBridge(): Promise<{ client: BridgeClient; child: Child }> {
  const command = import.meta.env.DEV
    ? Command.create("vea-bridge-dev", ["-m", "vea.studio_bridge"])
    : Command.sidecar("binaries/vea-bridge");
  let child: Child | undefined;
  const queued: string[] = [];
  const client = new BridgeClient((text) => {
    if (child) void child.write(text);
    else queued.push(text);
  });
  command.stdout.on("data", (line) => client.feedLine(line));
  command.stderr.on("data", (line) => console.debug("[vea-bridge]", line));
  command.on("close", () => client.close("vea bridge exited"));
  child = await command.spawn();
  for (const text of queued) await child.write(text);
  return { client, child };
}
