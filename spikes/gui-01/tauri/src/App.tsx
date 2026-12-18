import { useEffect, useRef, useState } from "react";
import { convertFileSrc } from "@tauri-apps/api/core";
import { open } from "@tauri-apps/plugin-dialog";
import { startBridge } from "./bridge-transport";
import { WaveformSession } from "./waveform-session.js";
import { t, type Lang } from "./i18n";

type Waveform = { min: number[]; max: number[]; duration: number };

function drawWaveform(canvas: HTMLCanvasElement, wave: Waveform | null, playhead: number) {
  const ratio = window.devicePixelRatio || 1;
  const width = (canvas.width = canvas.clientWidth * ratio);
  const height = (canvas.height = canvas.clientHeight * ratio);
  const ctx = canvas.getContext("2d");
  if (!ctx) return;
  ctx.clearRect(0, 0, width, height);
  if (!wave || wave.min.length === 0) return;
  const mid = height / 2;
  const step = width / wave.min.length;
  ctx.fillStyle = "#4c9dff";
  wave.min.forEach((low, i) => {
    const top = mid - (wave.max[i] / 32768) * mid;
    const bottom = mid - (low / 32768) * mid;
    ctx.fillRect(i * step, top, Math.max(step, 1), Math.max(bottom - top, 1));
  });
  ctx.fillStyle = "#ffcc4d";
  ctx.fillRect((playhead / Math.max(wave.duration, 0.001)) * width, 0, 2 * ratio, height);
}

export function App() {
  const [lang, setLang] = useState<Lang>("ko");
  const [status, setStatus] = useState("");
  const [mediaPath, setMediaPath] = useState<string | null>(null);
  const [wave, setWave] = useState<Waveform | null>(null);
  const [progress, setProgress] = useState(0);
  const [jobId, setJobId] = useState<number | null>(null);
  const [session, setSession] = useState<WaveformSession<Waveform> | null>(null);
  const [playhead, setPlayhead] = useState(0);
  const canvasRef = useRef<HTMLCanvasElement>(null);

  useEffect(() => {
    let disposed = false;
    setStatus(t(lang, "connecting"));
    startBridge().then(async ({ client: bridge, child }) => {
      if (disposed) {
        await child.kill();
        return;
      }
      const ready = await bridge.ready;
      setSession(
        new WaveformSession<Waveform>(bridge, {
          onWave: setWave,
          onProgress: setProgress,
          onJobChange: setJobId,
          onStatus: (kind, error) =>
            setStatus(kind === "cancelled" ? t(lang, "cancelled") : `${t(lang, "failed")}: ${error.message}`),
        }),
      );
      setStatus(`${t(lang, "connected")} · ${ready.protocol} · engine ${ready.engine_version}`);
    });
    return () => {
      disposed = true;
    };
    // The bridge lives for the whole window; language changes only relabel.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  useEffect(() => {
    if (canvasRef.current) drawWaveform(canvasRef.current, wave, playhead);
  }, [wave, playhead]);

  async function openMedia() {
    if (!session) return;
    const picked = await open({ multiple: false, filters: [{ name: "Media", extensions: ["mp4", "mov", "mkv", "m4a", "wav"] }] });
    if (typeof picked !== "string") return;
    setMediaPath(picked);
    // Opening while a waveform is running supersedes it: only the newest request
    // updates the waveform, progress and cancel target (see waveform-session.js).
    await session.open(picked);
  }

  return (
    <div className="app">
      <div className="toolbar">
        <strong>{t(lang, "title")}</strong>
        <button onClick={openMedia} disabled={!session}>{t(lang, "open")}</button>
        <button onClick={() => void session?.cancel()} disabled={jobId === null}>{t(lang, "cancel")}</button>
        <button onClick={() => setLang(lang === "ko" ? "en" : "ko")}>{t(lang, "language")}</button>
        <span className="status">{status}</span>
      </div>
      {mediaPath ? (
        <video src={convertFileSrc(mediaPath)} controls onTimeUpdate={(event) => setPlayhead(event.currentTarget.currentTime)} />
      ) : (
        <div />
      )}
      <canvas ref={canvasRef} aria-label={t(lang, "waveform")} />
      <progress value={progress} max={1} />
    </div>
  );
}
