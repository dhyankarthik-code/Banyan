/* Shared meeting row — used on Home (recent) and in the Meetings library.
   Renders only fields the session store actually provides today. */

import { Icon } from "./icons";
import {
  fmtClock,
  fmtDuration,
  meetingDayGroup,
  type MeetingSummaryVM,
} from "../../lib/meeting";

interface MeetingRowProps {
  meeting: MeetingSummaryVM;
  onOpen: () => void;
}

export default function MeetingRow({ meeting, onOpen }: MeetingRowProps) {
  return (
    <div className="cf-mrow" onClick={onOpen} role="button" tabIndex={0}
      onKeyDown={(e) => {
        if (e.key === "Enter" || e.key === " ") {
          e.preventDefault();
          onOpen();
        }
      }}
    >
      <div className="cf-mrow__glyph">
        <Icon.mic />
      </div>
      <div className="cf-mrow__body">
        <div className="cf-mrow__title">{meeting.title}</div>
        <div className="cf-mrow__meta">
          <span>{fmtClock(meeting.startedAt)}</span>
          {meeting.durationMin !== null && (
            <>
              <span className="cf-mrow__meta-dot" />
              <span>{fmtDuration(meeting.durationMin)}</span>
            </>
          )}
          <span className="cf-mrow__meta-dot" />
          <span>
            {meeting.utterances} utterance{meeting.utterances === 1 ? "" : "s"}
          </span>
        </div>
      </div>
      <div className="cf-mrow__right">
        <span className="cf-mrow__time">{meetingDayGroup(meeting.startedAt)}</span>
      </div>
    </div>
  );
}
