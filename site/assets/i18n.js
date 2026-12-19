/*
 * VEA 홈페이지 한국어·영어 전환 (브라우저·Node.js 공용).
 *
 * 메시지 사전은 아래 i18n:begin / i18n:end 표시 사이의 순수 JSON이어야 합니다.
 * `tools/check_site.py`가 이 구간을 JSON으로 읽어 HTML의 data-i18n 키가
 * 두 언어에 모두 있는지 검사합니다. 서버나 외부 서비스 없이 동작합니다.
 */
(function (root, factory) {
  "use strict";
  if (typeof module === "object" && module.exports) {
    module.exports = factory();
  } else {
    root.VEAI18n = factory();
  }
})(typeof self !== "undefined" ? self : this, function () {
  "use strict";

  const MESSAGES = /* i18n:begin */ {
    "ko": {
      "meta.title.index": "VEA — 원본을 지키는 영상 편집 자동화",
      "meta.title.demo": "VEA 인터랙티브 데모 — 무음 컷·승인·Premiere 인계",
      "meta.description": "VEA는 영상 분석 엔진과 편집기 자동화를 공통 데이터 계약으로 연결하는 MIT 라이선스 오픈소스 프레임워크입니다.",
      "skip": "본문으로 건너뛰기",
      "nav.label": "주요 메뉴",
      "nav.features": "기능",
      "nav.workflow": "작업 흐름",
      "nav.status": "검증 상태",
      "nav.start": "시작하기",
      "nav.demo": "데모",
      "nav.home": "홈",
      "nav.github": "GitHub",
      "lang.label": "언어 선택",
      "hero.eyebrow": "오픈소스 · MIT License · 로컬 우선",
      "hero.title": "원본은 지키고, 반복 편집은 계획으로.",
      "hero.lead": "VEA(Video Editing Automation)는 녹화본을 분석해 무음·의뢰서 지시를 반영한 편집 계획을 만들고, 사람이 승인한 계획 하나로 Premiere에서 다시 편집할 수 있는 XML·SRT를 함께 내보냅니다.",
      "hero.ctaDemo": "데모 체험하기",
      "hero.ctaGithub": "GitHub에서 보기",
      "hero.note": "현재 엔진 구현과 자동 회귀 테스트까지 완료된 상태이며, 실제 Windows·Premiere 실기 검증은 진행 전입니다.",
      "pillars.title": "VEA가 약속하는 것",
      "pillar1.title": "원본 비파괴",
      "pillar1.body": "원본 미디어와 기존 시퀀스를 덮어쓰거나 삭제하지 않습니다. 결과물은 새 폴더와 REVIEW 사본에만 씁니다.",
      "pillar2.title": "승인 우선, fail-closed",
      "pillar2.body": "Dry-run과 실제 실행은 같은 계획을 씁니다. 승인 뒤 입력·설정이 바뀌면 다시 승인하기 전까지 생성을 거부합니다.",
      "pillar3.title": "내 컴퓨터에서",
      "pillar3.body": "분석과 전사는 로컬에서 실행합니다. 진단 자료를 보낼 때도 원본·의뢰문은 항상 빼고 식별 경로를 가립니다.",
      "pillar4.title": "계약 기반 크로스플랫폼",
      "pillar4.body": "macOS·Windows, Python·JavaScript 경계를 버전 지정 JSON Schema와 공용 Fixture로 함께 검증합니다.",
      "workflow.title": "작업 흐름",
      "workflow.lead": "분석부터 인계까지 네 단계이며, 편집기에 무언가를 쓰기 전에는 항상 사람이 확인합니다.",
      "step1.title": "분석",
      "step1.body": "FFprobe로 스트림·트랙을 읽고, 분석용 마이크와 출력 트랙을 따로 고릅니다. VFR과 누락 트랙을 감지합니다.",
      "step2.title": "계획",
      "step2.body": "무음 기준과 의뢰서 지시로 편집 계획을 만듭니다. 명시적 보존이 무음 제거보다 우선합니다.",
      "step3.title": "승인",
      "step3.body": "계획·입력·설정을 지문으로 묶은 승인 기록을 남깁니다. 하나라도 바뀌면 승인이 낡은 것으로 처리됩니다.",
      "step4.title": "인계",
      "step4.body": "승인된 계획 하나에서 FCP7 XML, 컷 이후 SRT, 원본↔출력 시간 대응표를 함께 만듭니다.",
      "features.title": "v1 핵심 요구사항 R1~R7",
      "features.lead": "모두 엔진 구현과 자동 회귀 테스트까지 마쳤습니다. 실제 원본·호스트 실기 검증은 별도로 진행합니다.",
      "badge.implemented": "구현 · 자동 테스트",
      "badge.pending": "실기 검증 대기",
      "r1.title": "R1 원본·트랙 선택",
      "r1.body": "OBS 다중 트랙에서 분석용 트랙과 출력 트랙을 분리하고, 샘플 디코딩으로 미리 진단합니다.",
      "r2.title": "R2 로컬 전사",
      "r2.body": "모델 설치 뒤 오프라인 CPU 전사. CUDA가 없으면 대체 경로를 안내하고 용어 교정은 개별 취소할 수 있습니다.",
      "r3.title": "R3 지시 충돌 차단",
      "r3.body": "유지·삭제 동시 지시, 보존 구간 안의 컷, 역전·범위 초과 구간은 검토 전까지 실행을 막습니다.",
      "r4.title": "R4 채널 프로필 재사용",
      "r4.body": "용어집·트랙 규칙·무음 기준을 불변 버전으로 저장하고, 채널을 바꿔도 설정이 새지 않습니다.",
      "r5.title": "R5 편집 가능한 Premiere 인계",
      "r5.body": "XML·SRT·시간 대응표를 한 계획에서 만들고, 검사점별 1프레임 이내 오차를 대조합니다.",
      "r6.title": "R6 승인·복구",
      "r6.body": "변경 시 재승인을 요구하고, 중단 뒤 재개 결과가 정상 실행과 일치하며 원본 해시를 유지합니다.",
      "r7.title": "R7 혼자 설치하고 해결하기",
      "r7.body": "한국어·영어 설치 안내, 환경 진단과 오류 코드별 복구 안내, 합성 샘플 프로젝트, 동의 기반 진단 내보내기.",
      "status.title": "솔직한 검증 상태",
      "status.body": "VEA는 아직 프로덕션 릴리스 준비 완료가 아닙니다. CI 통과는 실제 Premiere·GPU·Apple Silicon·외장 SSD 검증을 뜻하지 않으며, 우리는 이 상태들을 따로 기록합니다.",
      "status.item1": "완료: JSON Schema 계약, 엔진·JavaScript 자동 회귀 테스트, 합성 호스트 검증",
      "status.item2": "대기: 실제 Windows·Premiere 가져오기 대조, Whisper CPU/CUDA 전사, 신규 계정 설치 실기",
      "status.item3": "미정: 결제·판매처 연동, VEA Studio 데스크톱 호스트 확정",
      "status.link": "기능 지원표 전체 보기",
      "start.title": "시작하기",
      "start.lead": "Python 3.11 이상과 Node.js 20 이상, 미디어 기능에는 FFmpeg·FFprobe가 필요합니다.",
      "start.step1": "저장소를 받고 엔진을 설치합니다.",
      "start.step2": "환경을 점검합니다.",
      "start.step3": "합성 샘플 프로젝트로 전체 흐름을 실행합니다.",
      "start.install": "설치 안내 (한국어)",
      "start.installEn": "Install guide (English)",
      "start.editor": "편집자용 E2E 가이드",
      "start.handoff": "Premiere 인계 안내",
      "demoCta.title": "설치 전에 흐름부터 보고 싶다면",
      "demoCta.body": "브라우저에서 합성 60초 녹화로 무음 컷, 보존 지시, 승인, 인계 SRT 생성을 직접 조작해 보세요.",
      "footer.license": "MIT License로 배포되는 오픈소스 프로젝트입니다.",
      "footer.privacy": "이 사이트는 쿠키·분석 도구·외부 스크립트를 쓰지 않습니다. 언어 선택만 브라우저에 저장합니다.",
      "footer.security": "보안·개인정보",
      "footer.changelog": "변경 기록",
      "demo.title": "인터랙티브 데모",
      "demo.lead": "합성 60초 녹화로 VEA의 계획 → 승인 → 인계 원칙을 체험합니다.",
      "demo.disclaimer": "이 데모는 브라우저 안에서만 동작하는 단순화된 시뮬레이션입니다. 실제 엔진(vea CLI)을 실행하지 않으며, 결과 수치는 실제 편집 성능이나 실기 검증 결과가 아닙니다.",
      "demo.source.title": "1. 원본",
      "demo.source.body": "발화 8개가 있는 합성 녹화(60초, 30fps). 원본은 읽기만 합니다.",
      "demo.settings.title": "2. 무음 기준",
      "demo.minGap": "최소 무음 길이",
      "demo.padding": "컷 앞뒤 여백",
      "demo.instr.title": "3. 의뢰서 지시",
      "instr.preserveJoke": "00:17–00:25 농담 뒤 여운은 그대로 보존",
      "instr.deleteAside": "00:43.8–00:49.2 주제와 무관한 이야기 삭제",
      "instr.conflictKeep": "00:46–00:48 유지 (삭제 지시와 충돌)",
      "instr.invalidRange": "00:58–01:10 삭제 (원본 길이 초과)",
      "demo.timeline.title": "편집 계획",
      "demo.timeline.label": "원본 시간축 위의 발화·컷·보존 구간",
      "legend.speech": "발화",
      "legend.cut": "무음 컷",
      "legend.delete": "삭제 지시",
      "legend.protected": "보존으로 제외된 무음 후보",
      "summary.source": "원본 길이",
      "summary.output": "출력 길이",
      "summary.cuts": "컷 수",
      "summary.protected": "보존된 무음 후보",
      "summary.saved": "줄어든 시간",
      "plan.ready": "계획 준비됨 — 승인할 수 있습니다.",
      "plan.blocked": "실행 차단 — 지시를 검토해야 합니다. (엔진에서는 prepare가 코드 2로 멈춥니다)",
      "conflict.reversed_range": "시작이 끝보다 늦은 구간: {ids}",
      "conflict.out_of_range": "원본 범위를 벗어난 구간: {ids}",
      "conflict.preserve_delete_overlap": "보존과 삭제가 겹침: {ids}",
      "conflict.keep_delete_overlap": "유지와 삭제가 겹침: {ids}",
      "demo.approve.title": "4. 승인",
      "demo.approve.button": "이 계획 승인",
      "approval.none": "아직 승인 기록이 없습니다.",
      "approval.approved": "승인됨: {id}",
      "approval.stale": "승인이 낡았습니다({id}). 승인 뒤 설정이나 지시가 바뀌었으니 다시 승인하세요.",
      "approval.blocked": "차단된 계획은 승인할 수 없습니다.",
      "demo.handoff.title": "5. Premiere 인계",
      "demo.handoff.button": "인계 묶음 생성",
      "handoff.idle": "승인 후 생성하면 컷 이후 시간축 SRT와 시간 대응표를 미리 볼 수 있습니다.",
      "handoff.ok": "생성됨: 승인 {id}의 인계 묶음. 아래는 SRT와 시간 대응표 미리보기이며, XML은 실제 엔진에서만 만듭니다.",
      "handoff.PLAN_BLOCKED": "생성 거부: 계획이 차단된 상태입니다.",
      "handoff.APPROVAL_NOT_ISSUED": "생성 거부(APPROVAL_NOT_ISSUED): 승인 기록이 없습니다.",
      "handoff.APPROVAL_STALE": "생성 거부(APPROVAL_STALE): 승인 뒤 계획이 바뀌었습니다. 아무 파일도 쓰지 않았습니다.",
      "handoff.srt": "컷 이후 SRT",
      "handoff.timemap": "원본↔출력 시간 대응표",
      "timemap.source": "원본 구간",
      "timemap.output": "출력 구간",
      "demo.reset": "처음 상태로",
      "demo.next.title": "실제 엔진으로 해 보기",
      "demo.next.body": "설치 뒤 vea sample create로 합성 샘플 프로젝트를 만들고, vea premiere-handoff로 같은 흐름을 실제 파일로 확인할 수 있습니다.",
      "seg.s1": "안녕하세요, 오늘은 VEA로 녹화본을 정리해 볼게요.",
      "seg.s2": "먼저 원본을 분석해서 마이크 트랙을 고릅니다.",
      "seg.s3": "무음 구간은 기준 길이 이상일 때만 컷 후보가 됩니다.",
      "seg.s4": "여기서 잠깐 농담 하나.",
      "seg.s5": "이 여운은 의뢰서에서 보존하라고 했으니 남겨 둡니다.",
      "seg.s6": "계획을 승인하면 지문이 승인 기록에 묶입니다.",
      "seg.s7": "아, 그런데 어제 점심 메뉴 얘기를 하자면…",
      "seg.s8": "마지막으로 XML과 SRT를 함께 Premiere로 넘깁니다."
    },
    "en": {
      "meta.title.index": "VEA — Video editing automation that protects your originals",
      "meta.title.demo": "VEA interactive demo — silence cuts, approval, Premiere handoff",
      "meta.description": "VEA is an MIT-licensed open-source framework that links a media analysis engine and editor automation through shared data contracts.",
      "skip": "Skip to content",
      "nav.label": "Main menu",
      "nav.features": "Features",
      "nav.workflow": "Workflow",
      "nav.status": "Status",
      "nav.start": "Get started",
      "nav.demo": "Demo",
      "nav.home": "Home",
      "nav.github": "GitHub",
      "lang.label": "Language",
      "hero.eyebrow": "Open source · MIT License · Local first",
      "hero.title": "Keep the originals. Turn repetitive edits into a plan.",
      "hero.lead": "VEA (Video Editing Automation) analyzes your recording, builds an edit plan from silence rules and client instructions, and exports an editable Premiere XML and SRT together from the single plan a person approved.",
      "hero.ctaDemo": "Try the demo",
      "hero.ctaGithub": "View on GitHub",
      "hero.note": "The engine and its automated regression tests are complete; real Windows and Premiere host validation has not been done yet.",
      "pillars.title": "What VEA promises",
      "pillar1.title": "Non-destructive",
      "pillar1.body": "Never overwrites or deletes source media or existing sequences. Output goes only to new folders and REVIEW copies.",
      "pillar2.title": "Approval first, fail-closed",
      "pillar2.body": "Dry-run and execution share the same plan. If inputs or settings change after approval, generation is refused until you approve again.",
      "pillar3.title": "On your machine",
      "pillar3.body": "Analysis and transcription run locally. Diagnostic bundles always exclude source media and instructions, and mask identifying paths.",
      "pillar4.title": "Contract-based, cross-platform",
      "pillar4.body": "macOS and Windows, Python and JavaScript are validated against the same versioned JSON Schemas and shared fixtures.",
      "workflow.title": "Workflow",
      "workflow.lead": "Four steps from analysis to handoff. A person always reviews before anything is written to the editor.",
      "step1.title": "Analyze",
      "step1.body": "Reads streams and tracks with FFprobe, picks the analysis mic and the output tracks separately, and detects VFR and missing tracks.",
      "step2.title": "Plan",
      "step2.body": "Builds an edit plan from silence rules and client instructions. Explicit preservation always wins over silence removal.",
      "step3.title": "Approve",
      "step3.body": "Records an approval bound to a fingerprint of the plan, inputs and settings. If any of them changes, the approval becomes stale.",
      "step4.title": "Hand off",
      "step4.body": "From one approved plan, produces an FCP7 XML, a post-cut SRT and a source-to-output time map together.",
      "features.title": "v1 core requirements R1–R7",
      "features.lead": "All are implemented in the engine with automated regression tests. Validation on real media and hosts is tracked separately.",
      "badge.implemented": "Implemented · tested",
      "badge.pending": "Host validation pending",
      "r1.title": "R1 Source and track selection",
      "r1.body": "Separates analysis and output tracks in multi-track OBS recordings and pre-checks decoding with sample reads.",
      "r2.title": "R2 Local transcription",
      "r2.body": "Offline CPU transcription once a model is installed. Guides a fallback when CUDA is unavailable; glossary fixes can be undone one by one.",
      "r3.title": "R3 Instruction conflict blocking",
      "r3.body": "Keep-and-delete instructions, cuts inside preserved ranges, and reversed or out-of-range spans block execution until reviewed.",
      "r4.title": "R4 Reusable channel profiles",
      "r4.body": "Stores glossaries, track rules and silence settings as immutable versions so switching channels never leaks settings.",
      "r5.title": "R5 Editable Premiere handoff",
      "r5.body": "Generates XML, SRT and a time map from one plan and checks each checkpoint for errors within one frame.",
      "r6.title": "R6 Approval and recovery",
      "r6.body": "Requires re-approval on change; resumed runs match uninterrupted ones and source hashes stay intact.",
      "r7.title": "R7 Install and fix it yourself",
      "r7.body": "Korean and English install guides, environment checks with per-error recovery steps, a synthetic sample project, and consent-based diagnostics export.",
      "status.title": "Honest validation status",
      "status.body": "VEA is not production-ready yet. Passing CI does not mean real Premiere, GPU, Apple Silicon or external SSD validation, and we record those states separately.",
      "status.item1": "Done: JSON Schema contracts, engine and JavaScript regression tests, synthetic host tests",
      "status.item2": "Pending: real Windows and Premiere import checks, Whisper CPU/CUDA transcription, clean-account install runs",
      "status.item3": "Undecided: payment and store integration, VEA Studio desktop host",
      "status.link": "See the full feature support matrix",
      "start.title": "Get started",
      "start.lead": "You need Python 3.11+, Node.js 20+, and FFmpeg/FFprobe for media features.",
      "start.step1": "Clone the repository and install the engine.",
      "start.step2": "Check your environment.",
      "start.step3": "Run the whole flow on a synthetic sample project.",
      "start.install": "설치 안내 (Korean)",
      "start.installEn": "Install guide (English)",
      "start.editor": "Editor E2E guide (Korean)",
      "start.handoff": "Premiere handoff guide (Korean)",
      "demoCta.title": "Want to see the flow before installing?",
      "demoCta.body": "Play with silence cuts, preserve instructions, approval and handoff SRT on a synthetic 60-second recording, right in your browser.",
      "footer.license": "An open-source project released under the MIT License.",
      "footer.privacy": "This site uses no cookies, analytics or third-party scripts. Only your language choice is stored in your browser.",
      "footer.security": "Security & privacy",
      "footer.changelog": "Changelog",
      "demo.title": "Interactive demo",
      "demo.lead": "Experience VEA's plan → approve → hand off principles on a synthetic 60-second recording.",
      "demo.disclaimer": "This demo is a simplified simulation that runs only in your browser. It does not run the real engine (vea CLI), and its numbers are not real editing performance or host validation results.",
      "demo.source.title": "1. Source",
      "demo.source.body": "A synthetic recording with eight utterances (60 s, 30 fps). The source is read-only.",
      "demo.settings.title": "2. Silence rules",
      "demo.minGap": "Minimum silence",
      "demo.padding": "Padding around cuts",
      "demo.instr.title": "3. Client instructions",
      "instr.preserveJoke": "00:17–00:25 keep the pause after the joke as is",
      "instr.deleteAside": "00:43.8–00:49.2 delete the off-topic aside",
      "instr.conflictKeep": "00:46–00:48 keep (conflicts with the delete)",
      "instr.invalidRange": "00:58–01:10 delete (past the end of the source)",
      "demo.timeline.title": "Edit plan",
      "demo.timeline.label": "Speech, cuts and preserved ranges on the source timeline",
      "legend.speech": "Speech",
      "legend.cut": "Silence cut",
      "legend.delete": "Delete instruction",
      "legend.protected": "Silence candidate kept by preserve",
      "summary.source": "Source length",
      "summary.output": "Output length",
      "summary.cuts": "Cuts",
      "summary.protected": "Protected candidates",
      "summary.saved": "Time removed",
      "plan.ready": "Plan ready — you can approve it.",
      "plan.blocked": "Execution blocked — review the instructions. (The engine's prepare stops with exit code 2.)",
      "conflict.reversed_range": "Range ends before it starts: {ids}",
      "conflict.out_of_range": "Range outside the source: {ids}",
      "conflict.preserve_delete_overlap": "Preserve overlaps delete: {ids}",
      "conflict.keep_delete_overlap": "Keep overlaps delete: {ids}",
      "demo.approve.title": "4. Approve",
      "demo.approve.button": "Approve this plan",
      "approval.none": "No approval record yet.",
      "approval.approved": "Approved: {id}",
      "approval.stale": "Approval {id} is stale. Settings or instructions changed after approval; approve again.",
      "approval.blocked": "A blocked plan cannot be approved.",
      "demo.handoff.title": "5. Premiere handoff",
      "demo.handoff.button": "Build handoff bundle",
      "handoff.idle": "After approval, build the bundle to preview the post-cut SRT and the time map.",
      "handoff.ok": "Built: handoff bundle for approval {id}. Below are previews of the SRT and time map; the XML is produced only by the real engine.",
      "handoff.PLAN_BLOCKED": "Refused: the plan is blocked.",
      "handoff.APPROVAL_NOT_ISSUED": "Refused (APPROVAL_NOT_ISSUED): there is no approval record.",
      "handoff.APPROVAL_STALE": "Refused (APPROVAL_STALE): the plan changed after approval. Nothing was written.",
      "handoff.srt": "Post-cut SRT",
      "handoff.timemap": "Source ↔ output time map",
      "timemap.source": "Source range",
      "timemap.output": "Output range",
      "demo.reset": "Reset",
      "demo.next.title": "Try it with the real engine",
      "demo.next.body": "After installing, create a synthetic sample project with vea sample create and check the same flow on real files with vea premiere-handoff.",
      "seg.s1": "Hi, today let's tidy up a recording with VEA.",
      "seg.s2": "First we analyze the source and pick the mic track.",
      "seg.s3": "Silences only become cut candidates past the threshold.",
      "seg.s4": "Quick joke here.",
      "seg.s5": "The client asked to keep this pause, so it stays.",
      "seg.s6": "Approving the plan binds its fingerprint to the record.",
      "seg.s7": "Oh, and speaking of yesterday's lunch…",
      "seg.s8": "Finally, the XML and SRT go to Premiere together."
    }
  } /* i18n:end */;

  const SUPPORTED = ["ko", "en"];
  const STORAGE_KEY = "vea-site-lang";

  function format(template, params) {
    return template.replace(/\{(\w+)\}/g, (match, name) => (params && name in params ? String(params[name]) : match));
  }

  function translate(lang, key, params) {
    const table = MESSAGES[lang] || MESSAGES.ko;
    const template = key in table ? table[key] : MESSAGES.ko[key];
    return template === undefined ? key : format(template, params);
  }

  /** ?lang= → 저장된 선택 → 브라우저 언어 → 한국어 순서로 고릅니다. */
  function resolveLanguage(search, stored, navigatorLanguages) {
    const fromQuery = new URLSearchParams(search || "").get("lang");
    if (SUPPORTED.includes(fromQuery)) return fromQuery;
    if (SUPPORTED.includes(stored)) return stored;
    for (const candidate of navigatorLanguages || []) {
      const base = String(candidate).toLowerCase().split("-")[0];
      if (SUPPORTED.includes(base)) return base;
    }
    return "ko";
  }

  function readStored(storage) {
    try {
      return storage ? storage.getItem(STORAGE_KEY) : null;
    } catch (error) {
      return null;
    }
  }

  function writeStored(storage, lang) {
    try {
      if (storage) storage.setItem(STORAGE_KEY, lang);
    } catch (error) {
      /* 저장할 수 없는 환경(file:// 제한 등)에서는 이번 방문에만 적용합니다. */
    }
  }

  /**
   * 사이트 안 상대 링크에 `lang` 쿼리를 붙입니다. 외부·`#`만 있는 링크와
   * mailto 등은 그대로 둡니다. 기존 쿼리와 `#조각`은 보존합니다.
   */
  function withLang(href, lang) {
    if (!href || href.startsWith("#") || /^[a-z][a-z0-9+.-]*:/i.test(href) || href.startsWith("//")) return href;
    const hashIndex = href.indexOf("#");
    const hash = hashIndex >= 0 ? href.slice(hashIndex) : "";
    const beforeHash = hashIndex >= 0 ? href.slice(0, hashIndex) : href;
    const queryIndex = beforeHash.indexOf("?");
    const path = queryIndex >= 0 ? beforeHash.slice(0, queryIndex) : beforeHash;
    const params = new URLSearchParams(queryIndex >= 0 ? beforeHash.slice(queryIndex + 1) : "");
    params.set("lang", lang);
    return `${path}?${params.toString()}${hash}`;
  }

  /** 문서의 data-i18n* 속성을 선택한 언어로 바꿉니다. */
  function apply(doc, lang) {
    doc.documentElement.lang = lang;
    for (const element of doc.querySelectorAll("[data-i18n]")) {
      element.textContent = translate(lang, element.getAttribute("data-i18n"));
    }
    for (const element of doc.querySelectorAll("[data-i18n-attr]")) {
      for (const pair of element.getAttribute("data-i18n-attr").split(";")) {
        const [attribute, key] = pair.split(":").map((part) => part.trim());
        if (attribute && key) element.setAttribute(attribute, translate(lang, key));
      }
    }
    const titleKey = doc.documentElement.getAttribute("data-i18n-title");
    if (titleKey) doc.title = translate(lang, titleKey);
    for (const button of doc.querySelectorAll("[data-lang-option]")) {
      button.setAttribute("aria-pressed", String(button.getAttribute("data-lang-option") === lang));
    }
    /* 홈↔데모 이동에도 현재 언어가 따라가도록 사이트 안 링크에 lang을 붙입니다. */
    for (const link of doc.querySelectorAll("a[href]")) {
      if (!link.hasAttribute("data-base-href")) link.setAttribute("data-base-href", link.getAttribute("href"));
      link.setAttribute("href", withLang(link.getAttribute("data-base-href"), lang));
    }
  }

  /** 새로고침해도 현재 언어가 유지되도록 주소의 lang 쿼리를 바꿉니다(기록은 남기지 않음). */
  function syncLocation(win, lang) {
    try {
      const url = new URL(win.location.href);
      if (url.searchParams.get("lang") === lang) return;
      url.searchParams.set("lang", lang);
      win.history.replaceState(win.history.state, "", url.href);
    } catch (error) {
      /* replaceState를 쓸 수 없으면 저장된 선택과 링크의 lang으로만 유지합니다. */
    }
  }

  function init(win) {
    const doc = win.document;
    const storage = (() => {
      try {
        return win.localStorage;
      } catch (error) {
        return null;
      }
    })();
    let current = resolveLanguage(win.location.search, readStored(storage), win.navigator.languages || [win.navigator.language]);
    const listeners = [];
    const setLanguage = (lang) => {
      if (!SUPPORTED.includes(lang)) return;
      current = lang;
      writeStored(storage, lang);
      syncLocation(win, lang);
      apply(doc, lang);
      for (const listener of listeners) listener(lang);
    };
    for (const button of doc.querySelectorAll("[data-lang-option]")) {
      button.addEventListener("click", () => setLanguage(button.getAttribute("data-lang-option")));
    }
    /* 쿼리로 정한 언어도 저장해, lang 없는 주소로 들어와도 같은 언어를 씁니다. */
    writeStored(storage, current);
    syncLocation(win, current);
    apply(doc, current);
    return {
      get lang() {
        return current;
      },
      t: (key, params) => translate(current, key, params),
      setLanguage,
      onChange: (listener) => listeners.push(listener)
    };
  }

  const api = { MESSAGES, SUPPORTED, STORAGE_KEY, translate, resolveLanguage, withLang, apply, init };
  if (typeof window !== "undefined" && window.document) {
    api.ready = new Promise((resolve) => {
      const start = () => resolve(init(window));
      if (window.document.readyState === "loading") {
        window.document.addEventListener("DOMContentLoaded", start);
      } else {
        start();
      }
    });
  }
  return api;
});
