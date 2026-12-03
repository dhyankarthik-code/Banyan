/* CF Software — Meetings library (searchable list) + meeting detail
   (transcript timeline, live Q&A capture, summary, export). Wired to the
   real SQLite session store via list_sessions / get_session. */

import { useMemo, useState } from "react";
import { Icon } from "./icons";
import MeetingRow from "./MeetingRow";
import {
  fmtClock,
  fmtDateLong,
  fmtDuration,
  meetingDayGroup,
  type MeetingDetailVM,
  type MeetingSummaryVM,
  type SummaryBlock,
} from "../../lib/meeting";

// ---------------------------------------------------------------------------
// Library list
// ---------------------------------------------------------------------------

interface MeetingsViewProps {
  meetings: MeetingSummaryVM[];
  onOpenMeeting: (id: number) => void;
}

export function MeetingsView({ meetings, onOpenMeeting }: MeetingsViewProps) {
  const [q, setQ] = useState("");

  const filtered = useMemo(() => {
    const needle = q.trim().toLowerCase();
    if (!needle) return meetings;
    return meetings.filter((m) =>
      (m.title + " " + meetingDayGroup(m.startedAt)).toLowerCase().includes(needle),
    );
  }, [meetings, q]);

  const groups = useMemo(() => {
    const out: { label: string; items: MeetingSummaryVM[] }[] = [];
    for (const m of filtered) {
      const label = meetingDayGroup(m.startedAt);
      let bucket = out.find((x) => x.label === label);
      if (!bucket) {
        bucket = { label, items: [] };
        out.push(bucket);
      }
      bucket.items.push(m);
    }
    return out;
  }, [filtered]);

  return (
    <div className="cf-page cf-fade">
      <div className="cf-page__head">
        <span className="cf-page__eyebrow">Library</span>
        <h1 className="cf-page__title">Meetings</h1>
        <p className="cf-page__sub">
          Every session is saved here — transcript, the questions CF answered,
          and the summary. Stored locally, searchable, forever.
        </p>
      </div>

      <div className="cf-search" style={{ marginBottom: "var(--s-2)" }}>
        <Icon.search style={{ width: 16, height: 16 }} />
        <input
          value={q}
          onChange={(e) => setQ(e.target.value)}
          placeholder="Search meetings…"
        />
      </div>

      {meetings.length === 0 ? (
        <div className="cf-empty">
          <Icon.meetings className="cf-empty__icon" />
          <div className="cf-empty__title">No sessions yet</div>
          <div className="cf-empty__sub">Start a session and it'll be saved here.</div>
        </div>
      ) : filtered.length === 0 ? (
        <div className="cf-empty">
          <Icon.meetings className="cf-empty__icon" />
          <div className="cf-empty__title">Nothing matches</div>
          <div className="cf-empty__sub">Try a different search.</div>
        </div>
      ) : (
        <div className="cf-mlist">
          {groups.map((g) => (
            <div key={g.label}>
              <div className="cf-mgroup-label">{g.label}</div>
              {g.items.map((m) => (
                <MeetingRow key={m.id} meeting={m} onOpen={() => onOpenMeeting(m.id)} />
              ))}
            </div>
          ))}
        </div>
      )}
    </div>
  );
}

// ---------------------------------------------------------------------------
// Detail
// ---------------------------------------------------------------------------

interface MeetingDetailProps {
  detail: MeetingDetailVM | null;
  loading: boolean;
  onBack: () => void;
}

export function MeetingDetail({ detail, loading, onBack }: MeetingDetailProps) {
  const [copied, setCopied] = useState(false);

  if (loading || !detail) {
    return (
      <div className="cf-detail cf-fade">
        <button className="cf-back" onClick={onBack}>
          <Icon.back style={{ width: 13, height: 13 }} /> Meetings
        </button>
        <div style={{ display: "flex", alignItems: "center", gap: 10, paddingTop: "var(--s-6)" }}>
          <span style={loadDot} />
          <span className="cf-mono-caps" style={{ color: "var(--ink-dim)" }}>
            Loading session…
          </span>
        </div>
      </div>
    );
  }

  function handleExport() {
    navigator.clipboard
      ?.writeText(toMarkdown(detail!))
      .then(() => {
        setCopied(true);
        setTimeout(() => setCopied(false), 1800);
      })
      .catch(() => {
        /* clipboard unavailable — leave the button label unchanged */
      });
  }

  return (
    <div className="cf-detail cf-fade">
      <button className="cf-back" onClick={onBack}>
        <Icon.back style={{ width: 13, height: 13 }} /> Meetings
      </button>

      <div className="cf-detail__head">
        <div style={{ minWidth: 0, flex: 1 }}>
          <h1 className="cf-detail__title">{detail.title}</h1>
          <div className="cf-detail__meta">
            <span>{fmtDateLong(detail.startedAt)}</span>
            <span className="cf-mrow__meta-dot" />
            <span>{fmtClock(detail.startedAt)}</span>
            {detail.durationMin !== null && (
              <>
                <span className="cf-mrow__meta-dot" />
                <span>{fmtDuration(detail.durationMin)}</span>
              </>
            )}
            <span className="cf-mrow__meta-dot" />
            <span>{detail.questionsAnswered} answered</span>
          </div>
        </div>
        <button
          className="cf-btn cf-btn--ghost"
          onClick={handleExport}
          style={{ display: "inline-flex", alignItems: "center", gap: 7, flexShrink: 0 }}
        >
          <Icon.download style={{ width: 14, height: 14 }} />
          {copied ? "Copied" : "Export"}
        </button>
      </div>

      {/* Summary */}
      {detail.summaryBlocks.length > 0 && (
        <div className="cf-card cf-card--pad cf-selectable" style={{ marginTop: "var(--s-5)" }}>
          {detail.summaryBlocks.map((b, i) => (
            <SummaryBlockView key={i} block={b} />
          ))}
        </div>
      )}

      {/* Transcript + Q&A */}
      <div className="cf-detail__cols cf-selectable">
        <div>
          <div className="cf-sec-head" style={{ margin: "0 0 var(--s-2)" }}>
            <span className="cf-sec-head__title">Transcript</span>
          </div>
          {detail.transcript.length === 0 ? (
            <div style={emptyHint}>Nothing was transcribed in this session.</div>
          ) : (
            detail.transcript.map((line, i) => (
              <div key={i} className={"cf-tline" + (line.isQuestion ? " cf-tline--q" : "")}>
                <span className="cf-tline__time">{line.time}</span>
                <div>
                  <div className="cf-tline__text">
                    {line.text}
                    {line.isQuestion && (
                      <span className="cf-tline__badge">
                        <Icon.sparkle style={{ width: 10, height: 10 }} /> answered
                      </span>
                    )}
                  </div>
                </div>
              </div>
            ))
          )}
        </div>

        <div>
          <div className="cf-sec-head" style={{ margin: "0 0 var(--s-2)" }}>
            <span className="cf-sec-head__title">Answered live · {detail.qa.length}</span>
          </div>
          {detail.qa.length === 0 ? (
            <div style={emptyHint}>No questions detected in this session.</div>
          ) : (
            detail.qa.map((qa, i) => (
              <div key={i} className="cf-qa">
                <div className="cf-qa__q">“{qa.question}”</div>
                <div className="cf-qa__a">{qa.answer}</div>
                {qa.sources.length > 0 && (
                  <div className="cf-qa__src">
                    {qa.sources.map((src) => (
                      <span key={src} className="cf-src-chip">
                        <Icon.doc /> {src.replace(/\.md$/i, "")}
                      </span>
                    ))}
                  </div>
                )}
              </div>
            ))
          )}
        </div>
      </div>
    </div>
  );
}

function SummaryBlockView({ block }: { block: SummaryBlock }) {
  return (
    <div className="cf-sumblock">
      <div className="cf-sumblock__head">{block.heading}</div>
      {block.lines.map((l, i) =>
        l.bullet ? (
          <div key={i} className="cf-sumblock__bullet">
            <span className="cf-sumblock__bullet-mark">—</span>
            <span className="cf-sumblock__bullet-text">{l.text}</span>
          </div>
        ) : (
          <p key={i} className="cf-sumblock__p">
            {l.text}
          </p>
        ),
      )}
    </div>
  );
}

function toMarkdown(d: MeetingDetailVM): string {
  const lines: string[] = [];
  lines.push(`# ${d.title}`);
  const meta = [fmtDateLong(d.startedAt), fmtClock(d.startedAt)];
  if (d.durationMin !== null) meta.push(fmtDuration(d.durationMin));
  meta.push(`${d.questionsAnswered} answered`);
  lines.push(`_${meta.join(" · ")}_`, "");

  if (d.summaryBlocks.length > 0) {
    lines.push("## Summary");
    for (const b of d.summaryBlocks) {
      lines.push(`### ${b.heading}`);
      for (const l of b.lines) lines.push(l.bullet ? `- ${l.text}` : l.text);
      lines.push("");
    }
  }

  if (d.transcript.length > 0) {
    lines.push("## Transcript");
    for (const t of d.transcript) {
      lines.push(`- [${t.time}]${t.isQuestion ? " (Q)" : ""} ${t.text}`);
    }
    lines.push("");
  }

  if (d.qa.length > 0) {
    lines.push("## Answered live");
    for (const qa of d.qa) {
      lines.push(`**Q:** ${qa.question}`, `**A:** ${qa.answer}`);
      if (qa.sources.length > 0) lines.push(`_Sources: ${qa.sources.join(", ")}_`);
      lines.push("");
    }
  }
  return lines.join("\n");
}

const loadDot: React.CSSProperties = {
  width: 7,
  height: 7,
  borderRadius: "50%",
  background: "var(--accent)",
  boxShadow: "0 0 12px var(--accent-glow)",
  animation: "cf-blink 1.1s ease-in-out infinite",
};

const emptyHint: React.CSSProperties = {
  fontFamily: "var(--font-mono)",
  fontSize: "var(--text-xs)",
  color: "var(--ink-faint)",
  padding: "var(--s-3) 0",
};
