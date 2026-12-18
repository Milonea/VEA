// GUI-01 spike: drive the real Python bridge through the transport-neutral
// client used by the Tauri PoC frontend. Runs in `npm test`.
import test from "node:test";
import assert from "node:assert/strict";
import { spawn, spawnSync } from "node:child_process";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";

import { BridgeClient, BridgeRpcError, COMPATIBLE_PROTOCOL, PROTOCOL, REQUEST_CANCELLED } from "../tauri/src/bridge-client.js";
import { WaveformSession } from "../tauri/src/waveform-session.js";

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "../../..");
const python = process.env.VEA_PYTHON || (process.platform === "win32" ? "python" : "python3");

function startBridge() {
  const child = spawn(python, ["-m", "vea.studio_bridge"], {
    cwd: root,
    env: { ...process.env, PYTHONPATH: path.join(root, "engine", "src") },
    stdio: ["pipe", "pipe", "pipe"],
  });
  const client = new BridgeClient((text) => child.stdin.write(text));
  child.stdout.setEncoding("utf8");
  child.stdout.on("data", (chunk) => client.feed(chunk));
  child.stderr.resume();
  const exited = new Promise((resolve) => child.on("exit", (code) => { client.close(); resolve(code); }));
  return { child, client, exited };
}

async function stop({ child, client, exited }) {
  await client.request("bridge.shutdown");
  child.stdin.end();
  return exited;
}

test("client buffers split chunks and ignores non-protocol lines", () => {
  const written = [];
  const client = new BridgeClient((text) => written.push(text));
  const { id, promise } = client.start("bridge.ping", { echo: 1 });
  client.feed('{"jsonrpc":"2.0","id":');
  client.feed(`${id},"result":{"pong":true}}\r\nnoise\n`);
  assert.equal(JSON.parse(written[0]).method, "bridge.ping");
  assert.deepEqual(client.protocolErrors, ["noise"]);
  return promise.then((result) => assert.equal(result.pong, true));
});

test("hello, unicode echo and JSON-RPC errors over real pipes", async () => {
  const bridge = startBridge();
  const ready = await bridge.client.ready;
  assert.equal(ready.protocol, PROTOCOL);
  assert.ok(ready.compatible_protocols.includes(COMPATIBLE_PROTOCOL));
  const hello = await bridge.client.request("bridge.hello");
  assert.ok(hello.methods.includes("media.waveform"));
  const echo = await bridge.client.request("bridge.ping", { echo: "다크 테마 · 자막 ✓" });
  assert.equal(echo.echo, "다크 테마 · 자막 ✓");
  await assert.rejects(bridge.client.request("missing.method"), (error) => error instanceof BridgeRpcError && error.code === -32601);
  assert.equal(await stop(bridge), 0);
  assert.deepEqual(bridge.client.protocolErrors, []);
});

test("progress streams per request id and cancellation rejects with -32800", async (t) => {
  const bridge = startBridge();
  await bridge.client.ready;
  const seen = [];
  const done = await bridge.client.request("job.simulate", { steps: 20, interval_ms: 10 }, {
    onProgress: (fraction) => seen.push(fraction),
  });
  assert.equal(done.steps, 20);
  assert.equal(seen.at(-1), 1);
  assert.deepEqual([...seen].sort((a, b) => a - b), seen);

  const job = bridge.client.start("job.simulate", { steps: 100000, interval_ms: 5 }, {
    onProgress: () => {},
  });
  await new Promise((resolve) => setTimeout(resolve, 100));
  const cancelled = await bridge.client.cancel(job.id);
  assert.equal(cancelled.cancelled, true);
  await assert.rejects(job.promise, (error) => error.code === REQUEST_CANCELLED);

  const rounds = 200;
  const started = process.hrtime.bigint();
  for (let i = 0; i < rounds; i += 1) await bridge.client.request("bridge.ping", { echo: i });
  const meanMs = Number(process.hrtime.bigint() - started) / 1e6 / rounds;
  t.diagnostic(`ping round trip mean ${meanMs.toFixed(3)} ms over ${rounds} requests`);
  assert.equal(await stop(bridge), 0);
});

const hasFfmpeg = ["ffmpeg", "ffprobe"].every((tool) => spawnSync(tool, ["-version"], { stdio: "ignore" }).status === 0);

test("opening a second file while a waveform runs keeps the newest waveform and cancel target", { skip: !hasFfmpeg && "FFmpeg not installed" }, async () => {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), "vea-gui01-"));
  let bridge;
  try {
    const first = path.join(dir, "첫 번째 클립.m4a");
    const second = path.join(dir, "두 번째 클립.m4a");
    for (const [file, seconds] of [[first, 20], [second, 7]]) {
      const made = spawnSync("ffmpeg", ["-v", "error", "-nostdin", "-f", "lavfi", "-i", `sine=frequency=440:duration=${seconds}`, "-c:a", "aac", file]);
      assert.equal(made.status, 0);
    }
    bridge = startBridge();
    await bridge.client.ready;
    const ui = { waves: [], jobs: [], statuses: [], progress: [] };
    const session = new WaveformSession(bridge.client, {
      onWave: (wave) => ui.waves.push(wave && wave.duration),
      onProgress: (fraction) => ui.progress.push(fraction),
      onStatus: (kind) => ui.statuses.push(kind),
      onJobChange: (id) => ui.jobs.push(id),
    });

    const firstRun = session.open(first);
    const firstId = session.currentJobId;
    const secondRun = session.open(second);
    const secondId = session.currentJobId;
    assert.notEqual(firstId, secondId);
    assert.equal(session.currentJobId, secondId, "cancel target is the newest request");

    let secondDone = false;
    const secondTracked = secondRun.then((outcome) => { secondDone = true; return outcome; });
    const firstOutcome = await firstRun;
    assert.equal(firstOutcome.outcome, "superseded");
    assert.equal(session.currentJobId, secondDone ? null : secondId, "stale completion kept the cancel target");
    const secondOutcome = await secondTracked;
    assert.equal(secondOutcome.outcome, "done");

    assert.ok(Math.abs(ui.waves.at(-1) - 7) < 0.5, `latest waveform is the second file (got ${ui.waves.at(-1)})`);
    assert.ok(!ui.waves.some((duration) => duration !== null && Math.abs(duration - 20) < 1), "first waveform never reached the UI");
    assert.deepEqual(ui.statuses, [], "superseded request reported no status");
    assert.deepEqual(ui.jobs, [firstId, secondId, null]);
    assert.equal(session.currentJobId, null);
    assert.equal(await stop(bridge), 0);
  } finally {
    if (bridge && bridge.child.exitCode === null) bridge.child.kill(); // never leave the sidecar behind on failure
    fs.rmSync(dir, { recursive: true, force: true });
  }
});
