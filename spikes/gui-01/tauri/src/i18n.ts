export type Lang = "ko" | "en";

const messages = {
  ko: {
    title: "VEA Studio 기술 검증",
    open: "미디어 열기",
    cancel: "취소",
    language: "English",
    connecting: "엔진 연결 중…",
    connected: "엔진 연결됨",
    waveform: "파형",
    timeline: "타임라인",
    subtitles: "자막",
    cancelled: "취소했습니다",
    failed: "실패",
  },
  en: {
    title: "VEA Studio spike",
    open: "Open media",
    cancel: "Cancel",
    language: "한국어",
    connecting: "Connecting to engine…",
    connected: "Engine connected",
    waveform: "Waveform",
    timeline: "Timeline",
    subtitles: "Subtitles",
    cancelled: "Cancelled",
    failed: "Failed",
  },
} as const;

export type MessageKey = keyof (typeof messages)["ko"];

export function t(lang: Lang, key: MessageKey): string {
  return messages[lang][key];
}
