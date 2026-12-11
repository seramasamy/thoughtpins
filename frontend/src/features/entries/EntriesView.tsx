import { ChevronLeft, ChevronRight, FileText, RefreshCw, Trash2 } from "lucide-react";
import { useCallback, useEffect, useRef, useState } from "react";
import { api } from "../../api";
import type { ScreenProps } from "../../app/types";
import type { EntriesPageResponse, EntryResponse } from "../../types";
import { formatDate, parseServerTime } from "../../components/format";
import { ImportanceRating } from "../../components/ImportanceRating";
import { ContentSkeleton, EmptyState, IconButton, Panel, PanelTitle, StatusPill, useContentSwap } from "../../components/ui";
import { useExclusiveAction } from "../../components/useExclusiveAction";

export function EntriesView({ token, run }: ScreenProps) {
  const [page, setPage] = useState(1);
  const [entries, setEntries] = useState<EntriesPageResponse | null>(null);
  const [ratingEntryId, setRatingEntryId] = useState<string | null>(null);
  const [confirmingId, setConfirmingId] = useState<string | null>(null);
  // Keep and Delete remove the buttons that had focus; a keyboard user is sent
  // back to the entry's trash button, or to the list's refresh button.
  const [focusAfter, setFocusAfter] = useState<string | null>(null);
  const timeline = useRef<HTMLDivElement>(null);
  const deletion = useExclusiveAction();
  const swap = useContentSwap(entries !== null);

  const load = useCallback(async () => {
    const result = await run(() => api.entries(token, page));
    if (result) setEntries(result);
  }, [page, run, token]);

  useEffect(() => {
    void load();
  }, [load]);

  // Deleting is permanent, so the trash button only asks. The confirmation
  // sends one request however often it is clicked.
  const remove = (entryId: string) => deletion.perform(async () => {
    const result = await run(() => api.deleteEntry(token, entryId), "Entry deleted");
    if (!result) return;
    setConfirmingId(null);
    setFocusAfter("[data-entries-refresh]");
    void load();
  });

  const keep = (entryId: string) => {
    setConfirmingId(null);
    setFocusAfter(`[data-entry-delete="${entryId}"]`);
  };

  useEffect(() => {
    if (!focusAfter) return;
    const root = timeline.current?.parentElement ?? document;
    (root.querySelector(focusAfter) as HTMLElement | null)?.focus();
    setFocusAfter(null);
  }, [focusAfter]);

  const setImportance = async (entryId: string, value: number | null) => {
    setRatingEntryId(entryId);
    try {
      const result = await run(
        () => api.updateEntryImportance(token, entryId, value),
        value === null ? "Importance cleared" : `Importance set to ${value} of 5`,
      );
      if (result) {
        setEntries((current) => current ? {
          ...current,
          items: current.items.map((entry) => entry.id === entryId ? result : entry),
        } : current);
      }
    } finally {
      setRatingEntryId(null);
    }
  };

  return (
    <Panel>
      <PanelTitle icon={<FileText size={18} />} title="Entries" action={<IconButton onClick={load} data-entries-refresh aria-label="Refresh entries" title="Refresh entries"><RefreshCw size={17} /></IconButton>} />
      <div className="entry-timeline content-swap stagger" ref={timeline}>
        {swap !== "ready" && <ContentSkeleton rows={5} label="Loading journal entries" leaving={swap === "leaving"} />}
        {swap !== "loading" && (entries?.items || []).map((entry) => {
          const rail = railDate(entry);
          return (
            <article className="entry-row" key={entry.id}>
              <div className="entry-rail">
                <span className="entry-rail-day">{rail.day}</span>
                <span className="entry-rail-month">{rail.monthYear}</span>
              </div>
              <div className="entry-card">
                <div className="entry-head">
                  <div>
                    <strong>{entry.local_time || "Journal entry"}</strong>
                    <span>{entry.source}</span>
                  </div>
                  <StatusPill status={entry.processed_status} />
                </div>
                <p>{entry.raw_text}</p>
                <div className="entry-foot">
                  <ImportanceRating value={entry.user_importance} disabled={ratingEntryId === entry.id} onChange={(value) => void setImportance(entry.id, value)} />
                  {confirmingId === entry.id ? (
                    <div className="row-actions entry-delete-confirm" role="group" aria-label="Confirm deleting this entry">
                      <span className="subtle">Delete permanently?</span>
                      <button className="quiet-button" type="button" autoFocus disabled={deletion.pending} onClick={() => keep(entry.id)}>Keep</button>
                      <button className="danger-button" type="button" disabled={deletion.pending} onClick={() => void remove(entry.id)}>Delete</button>
                    </div>
                  ) : (
                    <IconButton danger className="entry-delete" data-entry-delete={entry.id} onClick={() => setConfirmingId(entry.id)} aria-label="Delete entry" title="Delete entry"><Trash2 size={16} /></IconButton>
                  )}
                </div>
              </div>
            </article>
          );
        })}
        {swap === "ready" && entries !== null && !entries.items.length && <EmptyState title="No entries yet" detail="Use Chat or Capture to save your first journal note." />}
      </div>
      <div className="pager">
        <button className="quiet-button" type="button" onClick={() => setPage((p) => Math.max(1, p - 1))} disabled={page === 1}><ChevronLeft size={15} aria-hidden="true" /> Previous</button>
        <span>Page {page}</span>
        <button className="quiet-button" type="button" onClick={() => setPage((p) => p + 1)} disabled={!entries?.has_next}>Next <ChevronRight size={15} aria-hidden="true" /></button>
      </div>
    </Panel>
  );
}

function railDate(entry: EntryResponse) {
  const raw = entry.local_date || entry.created_at_utc;
  const dateOnly = /^(\d{4})-(\d{2})-(\d{2})$/.exec(raw);
  const date = dateOnly
    ? new Date(Number(dateOnly[1]), Number(dateOnly[2]) - 1, Number(dateOnly[3]))
    : parseServerTime(raw);
  if (Number.isNaN(date.valueOf())) {
    return { day: formatDate(entry.created_at_utc), monthYear: "" };
  }
  return {
    day: String(date.getDate()),
    monthYear: date.toLocaleDateString(undefined, { month: "short", year: "numeric" }),
  };
}
