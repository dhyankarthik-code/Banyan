/**
 * Adapter: maps the sidecar's SQLite session data (list_sessions /
 * get_session) into the view models the Meetings/Home surfaces render.
 *
 * Phase 0 intentionally only uses fields the backend actually produces.
 * Richer fields the design shows but the store doesn't keep yet — meeting
 * `type`, participants/speakers, structured {tldr,decisions,actions,topics}
 * summaries — are derived where cheap and omitted (not faked) otherwise.
 */

// ---------------------------------------------------------------------------
// Sidecar contract (mirrors session_store.py; parent owns all fetching)
// ---------------------------------------------------------------------------

export interface SessionListItem {
  id: number;
  started_at: string; // ISO
  ended_at: string | null; // ISO or null
  utterances: number;
  has_summary: number | boolean;
}

export interface SessionTranscriptLine {
  ts: string;
  text: string;
  is_question: number | boolean;
}

export interface SessionAnswer {
  ts: string;
  question: string;
  answer: string;
  sources: string[];
}

export interface SessionDetail {
  id: number;
  started_at: string;
  ended_at: string | null;
  vault_path: string;
  utterances: number;
  summary: string;
  transcript: SessionTranscriptLine[];
  answers: SessionAnswer[];
}

/** Result states from the sidecar `keys_validated` message (mirrors the
 * sidecar's key_validation.KeyState). "error" = couldn't verify (offline /
 * API hiccup) — distinct from "invalid" (the key was rejected). */
export type KeyState = "valid" | "invalid" | "missing" | "error";

export interface KeysValidatedRaw {
  deepgram: string;
  deepgram_code: number | null;
}

export interface KeyValidationVM {
  deepgram: KeyState;
  deepgramCode: number | null;
}

export type ProviderErrorCode =
  | "bad_settings"
  | "auth"
  | "model_not_found"
  | "no_credits"
  | "rate_limited"
  | "unreachable"
  | "bad_request"
  | "provider_error"
  | "not_configured"
  | "timeout"
  | "offline";

export interface ProviderFailure {
  ok: false;
  code: ProviderErrorCode;
  message: string;
}

export interface ModelOption {
  id: string;
  label: string;
}

export type ModelsResult =
  | {
      ok: true;
      models: ModelOption[];
      recommendedLive: string | null;
      recommendedSummary: string | null;
    }
  | ProviderFailure;

export type SpeedResult = { ok: true; ttftMs: number; totalMs: number } | ProviderFailure;

const PROVIDER_ERROR_CODES: ReadonlySet<string> = new Set<ProviderErrorCode>([
  "bad_settings", "auth", "model_not_found", "no_credits", "rate_limited",
  "unreachable", "bad_request", "provider_error", "not_configured",
  "timeout", "offline",
]);

function toFailure(raw: Record<string, unknown>): ProviderFailure {
  const code = String(raw.error_code ?? "");
  return {
    ok: false,
    code: PROVIDER_ERROR_CODES.has(code) ? (code as ProviderErrorCode) : "provider_error",
    message: typeof raw.message === "string" && raw.message ? raw.message : "The provider returned an error.",
  };
}

function str(value: unknown): string | null {
  return typeof value === "string" && value ? value : null;
}

export function toModelsResult(raw: Record<string, unknown>): ModelsResult {
  if (raw.ok !== true) return toFailure(raw);
  const models = Array.isArray(raw.models)
    ? raw.models.flatMap((m) => {
        const id = str((m as Record<string, unknown>)?.id);
        if (!id) return [];
        return [{ id, label: str((m as Record<string, unknown>).label) ?? id }];
      })
    : [];
  const rec = (raw.recommended ?? {}) as Record<string, unknown>;
  return {
    ok: true,
    models,
    recommendedLive: str(rec.live),
    recommendedSummary: str(rec.summary),
  };
}

export function toSpeedResult(raw: Record<string, unknown>): SpeedResult {
  if (raw.ok !== true) return toFailure(raw);
  const ttft = Number(raw.ttft_ms);
  const total = Number(raw.total_ms);
  if (!Number.isFinite(ttft)) {
    return { ok: false, code: "provider_error", message: "The speed test returned no timing." };
  }
  return { ok: true, ttftMs: ttft, totalMs: Number.isFinite(total) ? total : ttft };
}

/** One entry from the sidecar `audio_devices` message (audio.list_devices). */
export interface AudioDeviceRaw {
  index: string | number;
  name: string;
  channels: number;
  sample_rate: number;
  loopback: boolean;
}

export interface AudioDeviceVM {
  id: string;
  name: string;
  loopback: boolean;
}

export function toAudioDevices(raw: unknown): AudioDeviceVM[] {
  if (!Array.isArray(raw)) return [];
  return raw
    .filter((d): d is AudioDeviceRaw => Boolean(d) && typeof d.name === "string")
    .map((d) => ({
      id: String(d.index),
      name: d.name,
      loopback: Boolean(d.loopback),
    }));
}

/** Folder/notes tree from the sidecar `vault_tree` message. The sidecar owns
 * the walk (webview fs access is default-deny) and applies the same junk-dir
 * pruning as indexing, so the browser shows what the index actually sees. */
export interface VaultTreeRaw {
  vault_path: string;
  ok: boolean;
  folders: { name: string; notes: string[] }[];
}

/** Authoritative index stats from the sidecar `vault_stats` message — what the
 * RAG engine will actually answer from. */
export interface VaultStatsRaw {
  vault_path: string;
  indexed: boolean;
  notes: number;
  chunks: number | null;
  indexed_at: string | null;
}

// ---------------------------------------------------------------------------
// View models
// ---------------------------------------------------------------------------

export interface MeetingSummaryVM {
  id: number;
  title: string;
  startedAt: string;
  endedAt: string | null;
  durationMin: number | null;
  utterances: number;
  hasSummary: boolean;
}

export interface TranscriptLineVM {
  time: string; // call-relative MM:SS
  text: string;
  isQuestion: boolean;
}

export interface QaVM {
  question: string;
  answer: string;
  sources: string[];
}

export interface SummaryLine {
  text: string;
  bullet: boolean;
}

export interface SummaryBlock {
  heading: string;
  lines: SummaryLine[];
}

export interface MeetingDetailVM {
  id: number;
  title: string;
  startedAt: string;
  endedAt: string | null;
  durationMin: number | null;
  vaultPath: string;
  utterances: number;
  questionsAnswered: number;
  summaryBlocks: SummaryBlock[];
  transcript: TranscriptLineVM[];
  qa: QaVM[];
}

export interface VaultStatsVM {
  vaultPath: string;
  indexed: boolean;
  notes: number;
  chunks: number | null;
  indexedAt: string | null;
}

export interface VaultFolderVM {
  name: string;
  notes: string[];
}

export interface VaultTreeVM {
  vaultPath: string;
  /** false = walk failed or no vault path — render "browser unavailable". */
  ok: boolean;
  folders: VaultFolderVM[];
}

// ---------------------------------------------------------------------------
// Formatting helpers
// ---------------------------------------------------------------------------

export function fmtDuration(min: number | null): string {
  if (min === null || min <= 0) return "—";
  const h = Math.floor(min / 60);
  const m = min % 60;
  return h > 0 ? `${h}h ${m}m` : `${m}m`;
}

export function fmtClock(iso: string): string {
  return new Date(iso).toLocaleTimeString("en-US", {
    hour: "numeric",
    minute: "2-digit",
  });
}

export function fmtDateLong(iso: string): string {
  return new Date(iso).toLocaleDateString("en-US", {
    weekday: "long",
    month: "long",
    day: "numeric",
  });
}

function fmtMonthDay(iso: string): string {
  return new Date(iso).toLocaleDateString("en-US", {
    month: "short",
    day: "numeric",
  });
}

/** Relative "when indexed" label for the Vault browser status bar. */
export function fmtIndexedAt(iso: string | null): string {
  if (!iso) return "—";
  const then = new Date(iso).getTime();
  if (!Number.isFinite(then)) return "—";
  const mins = Math.floor((Date.now() - then) / 60_000);
  if (mins < 1) return "just now";
  if (mins < 60) return `${mins}m ago`;
  const hrs = Math.floor(mins / 60);
  if (hrs < 24) return `${hrs}h ago`;
  const days = Math.floor(hrs / 24);
  if (days < 7) return `${days}d ago`;
  return new Date(iso).toLocaleDateString("en-US", {
    month: "short",
    day: "numeric",
  });
}

/** Relative day bucket ("Today" / "Yesterday" / …) anchored on the real now. */
export function meetingDayGroup(iso: string): string {
  const d = new Date(iso);
  const now = new Date();
  const startOf = (x: Date) =>
    new Date(x.getFullYear(), x.getMonth(), x.getDate()).getTime();
  const days = Math.round((startOf(now) - startOf(d)) / 86_400_000);
  if (days <= 0) return "Today";
  if (days === 1) return "Yesterday";
  if (days <= 7) return "Earlier this week";
  return "Earlier";
}

function durationMinutes(started: string, ended: string | null): number | null {
  if (!ended) return null;
  const ms = new Date(ended).getTime() - new Date(started).getTime();
  if (!Number.isFinite(ms) || ms < 0) return null;
  return Math.max(0, Math.round(ms / 60_000));
}

/** Wall-clock ISO timestamp → call-relative MM:SS from the session start. */
function relativeClock(startedAt: string, ts: string): string {
  const ms = new Date(ts).getTime() - new Date(startedAt).getTime();
  const total = Number.isFinite(ms) && ms > 0 ? Math.floor(ms / 1000) : 0;
  const m = Math.floor(total / 60);
  const s = total % 60;
  return `${String(m).padStart(2, "0")}:${String(s).padStart(2, "0")}`;
}

/**
 * Phase 0 title: the store keeps no meeting name, so derive a stable,
 * honest label from the date. Phase 1 will replace this with a title
 * derived from the opening utterance server-side.
 */
function titleFor(startedAt: string): string {
  return `Session — ${fmtMonthDay(startedAt)}`;
}

function toBool(v: number | boolean): boolean {
  return Boolean(v);
}

// ---------------------------------------------------------------------------
// Summary parsing — same block model as the post-call SessionSummary, so the
// meeting detail and the live summary read identically. Free-text Groq output
// is split into headed blocks of prose lines + "—"/"•"-marked bullets.
// ---------------------------------------------------------------------------

export function parseSummary(raw: string): SummaryBlock[] {
  if (!raw || !raw.trim()) return [];
  const blocks: SummaryBlock[] = [];
  let current: SummaryBlock | null = null;
  for (const rawLine of raw.split("\n")) {
    const line = rawLine.trim();
    if (!line) continue;
    const headerMatch = line.match(/^([A-Z][A-Za-z ]{2,24}):\s*(.*)$/);
    if (headerMatch && !line.startsWith("-")) {
      current = { heading: headerMatch[1], lines: [] };
      blocks.push(current);
      if (headerMatch[2]) current.lines.push({ text: headerMatch[2], bullet: false });
      continue;
    }
    if (!current) {
      current = { heading: "Overview", lines: [] };
      blocks.push(current);
    }
    const bullet = line.startsWith("-") || line.startsWith("•");
    current.lines.push({ text: line.replace(/^[-•]\s*/, ""), bullet });
  }
  return blocks;
}

// ---------------------------------------------------------------------------
// Mappers
// ---------------------------------------------------------------------------

export function toMeetingSummary(item: SessionListItem): MeetingSummaryVM {
  return {
    id: item.id,
    title: titleFor(item.started_at),
    startedAt: item.started_at,
    endedAt: item.ended_at,
    durationMin: durationMinutes(item.started_at, item.ended_at),
    utterances: item.utterances,
    hasSummary: toBool(item.has_summary),
  };
}

export function toMeetingDetail(detail: SessionDetail): MeetingDetailVM {
  return {
    id: detail.id,
    title: titleFor(detail.started_at),
    startedAt: detail.started_at,
    endedAt: detail.ended_at,
    durationMin: durationMinutes(detail.started_at, detail.ended_at),
    vaultPath: detail.vault_path,
    utterances: detail.utterances,
    questionsAnswered: detail.answers.length,
    summaryBlocks: parseSummary(detail.summary),
    transcript: detail.transcript.map((t) => ({
      time: relativeClock(detail.started_at, t.ts),
      text: t.text,
      isQuestion: toBool(t.is_question),
    })),
    qa: detail.answers.map((a) => ({
      question: a.question,
      answer: a.answer,
      sources: Array.isArray(a.sources) ? a.sources : [],
    })),
  };
}

function toKeyState(v: unknown): KeyState {
  return v === "valid" || v === "invalid" || v === "missing" ? v : "error";
}

export function toKeyValidation(raw: KeysValidatedRaw): KeyValidationVM {
  return {
    deepgram: toKeyState(raw.deepgram),
    deepgramCode: typeof raw.deepgram_code === "number" ? raw.deepgram_code : null,
  };
}

export function toVaultTree(raw: VaultTreeRaw): VaultTreeVM {
  return {
    vaultPath: raw.vault_path ?? "",
    ok: Boolean(raw.ok),
    folders: Array.isArray(raw.folders)
      ? raw.folders.map((f) => ({
          name: String(f.name),
          notes: Array.isArray(f.notes) ? f.notes.map(String) : [],
        }))
      : [],
  };
}

export function toVaultStats(raw: VaultStatsRaw): VaultStatsVM {
  return {
    vaultPath: raw.vault_path,
    indexed: Boolean(raw.indexed),
    notes: Number.isFinite(raw.notes) ? raw.notes : 0,
    chunks: typeof raw.chunks === "number" ? raw.chunks : null,
    indexedAt: raw.indexed_at ?? null,
  };
}

/** Aggregate stats for the Home dashboard, from the session list alone. */
export function aggregateStats(meetings: MeetingSummaryVM[]): {
  sessions: number;
  totalMinutes: number;
  utterances: number;
} {
  return meetings.reduce(
    (acc, m) => ({
      sessions: acc.sessions + 1,
      totalMinutes: acc.totalMinutes + (m.durationMin ?? 0),
      utterances: acc.utterances + m.utterances,
    }),
    { sessions: 0, totalMinutes: 0, utterances: 0 },
  );
}
