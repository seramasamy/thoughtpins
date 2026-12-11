import { RefreshCw, Send, Trash2 } from "lucide-react";
import type { FormEvent } from "react";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { api, followSessionToken } from "../../api";
import type { ScreenProps } from "../../app/types";
import type { IngestResponse } from "../../types";
import { EmptyState, IconButton, KeyValue, PrimaryButton, SecondaryButton, StatusPill } from "../../components/ui";
import { truncate } from "../../components/format";
import { useExclusiveAction } from "../../components/useExclusiveAction";
import { EncryptedDraftQueue, INTERRUPTED_SUBMISSION_MS, browserStorage, isRetryableDraft, removeUnownedDrafts, syncDraftQueue, type CaptureDraft, type DraftSyncSummary } from "../../core";

export function CaptureView({ token, run, ownerId }: ScreenProps & { ownerId: string | null }) {
  const [text, setText] = useState("");
  const [savedAt, setSavedAt] = useState<Date | null>(null);
  const [drafts, setDrafts] = useState<CaptureDraft[]>([]);
  const [syncSummary, setSyncSummary] = useState<DraftSyncSummary | null>(null);
  const [queueMessage, setQueueMessage] = useState<string | null>(null);
  const [lastResult, setLastResult] = useState<IngestResponse | null>(null);
  const { pending, perform } = useExclusiveAction();
  // A note keeps one message id until it is saved. Saving it again, or syncing
  // the local draft a failed save left, reuses it so the server stores it once.
  const attempt = useRef<{ body: string; messageId: string } | null>(null);

  // Drafts belong to the account that wrote them, so the queue waits for it.
  const queue = useMemo(() => {
    const storage = browserStorage();
    if (!storage || !ownerId) return null;
    removeUnownedDrafts(storage);
    return new EncryptedDraftQueue(storage, ownerId);
  }, [ownerId]);

  const refreshDrafts = useCallback(async () => {
    setDrafts(queue ? await queue.list() : []);
  }, [queue]);

  useEffect(() => {
    void refreshDrafts();
  }, [refreshDrafts]);

  // A draft left "submitting" by an interrupted sync becomes retryable later.
  // Render again at that moment, so an idle tab enables "Sync queued" itself.
  const [retryClock, setRetryClock] = useState(0);
  useEffect(() => {
    const waits = drafts
      .filter((draft) => draft.status === "submitting")
      .map((draft) => Date.parse(draft.updatedAtUtc) + INTERRUPTED_SUBMISSION_MS - Date.now())
      .filter((wait) => wait > 0);
    if (!waits.length) return;
    const timer = window.setTimeout(() => setRetryClock((tick) => tick + 1), Math.min(...waits) + 50);
    return () => window.clearTimeout(timer);
  }, [drafts, retryClock]);

  const submit = async (event: FormEvent) => {
    event.preventDefault();
    await perform(async () => {
      const submitted = text;
      const body = text.trim();
      if (!body) return;
      const messageId = attempt.current?.body === body ? attempt.current.messageId : crypto.randomUUID();
      attempt.current = { body, messageId };

      // A queued entry is accepted but not yet enriched. Saying "saved" for both
      // outcomes is what makes a queued entry look finished while its memories are
      // still missing, so the two are reported differently.
      const queuedNotice = "Entry queued. Memories appear once processing finishes.";
      const result = await run(() => api.ingest(token, body, null, messageId), (response) =>
        response?.status === "queued" ? queuedNotice : "Entry saved",
      );
      if (result) {
        attempt.current = null;
        setSavedAt(new Date());
        setText(current => current === submitted ? "" : current);
        setQueueMessage(null);
        setLastResult(result);
        void refreshDrafts();
        return;
      }

      if (!queue) return;
      const queued = await run(() => queue.create(body, "queued", messageId));
      if (!queued) {
        setQueueMessage("Could not save locally. Your text is still here; try saving again.");
        return;
      }
      attempt.current = null;
      setText(current => current === submitted ? "" : current);
      setQueueMessage("Saved locally. Sync queued drafts when the connection or backend is healthy.");
      void refreshDrafts();
    });
  };

  const syncQueued = async () => {
    if (!queue) return;
    // A long queue can outlast the access token the sync started with.
    const liveToken = followSessionToken(token);
    const summary = await run(
      () => syncDraftQueue(queue, (draft) => api.ingest(liveToken(), draft.text, null, draft.id)),
      "Draft sync complete",
    );
    if (summary) {
      setSyncSummary(summary);
      setQueueMessage(summary.failed ? "Some local drafts still need attention." : "Queued drafts synced.");
      void refreshDrafts();
    }
  };

  const removeDraft = async (id: string) => {
    await queue?.remove(id);
    await refreshDrafts();
  };

  return (
    <section className="capture-surface">
      <form className="capture-editor" onSubmit={submit} aria-label="Explicit Journal Save">
        <textarea
          value={text}
          onChange={(event) => setText(event.target.value)}
          maxLength={50000}
          rows={10}
          autoFocus
          placeholder="What do you want to remember?"
          aria-label="Journal entry text"
        />
        <div className="capture-editor-foot">
          <span className="capture-saved">{savedAt ? `Last saved ${savedAt.toLocaleTimeString(undefined, { hour: "numeric", minute: "2-digit" })}` : "Not saved yet"}</span>
          <div className="capture-editor-actions">
            <span className="subtle">{text.length.toLocaleString()} / 50,000</span>
            <PrimaryButton disabled={pending || !text.trim()}>
              <Send size={16} />
              Save
            </PrimaryButton>
          </div>
        </div>
      </form>

      {lastResult && (
        <div className="capture-result" role="status" aria-live="polite">
          {lastResult.status === "queued" ? (
            <>
              <p className="capture-result-title">Queued for processing</p>
              <p className="inline-help">
                Your words are saved. People, places, and memories are still being pulled out, so this entry may
                take a moment to appear in Memory and Recall.
              </p>
              {lastResult.job_id && <KeyValue label="Job" value={lastResult.job_id} />}
            </>
          ) : (
            <>
              <p className="capture-result-title">Saved and organized</p>
              <div className="draft-summary">
                <KeyValue label="Memories" value={lastResult.memories} />
                <KeyValue label="People and places" value={lastResult.entities} />
                <KeyValue label="Events" value={lastResult.events} />
              </div>
            </>
          )}
        </div>
      )}

      <section className="capture-drafts">
        <header className="capture-drafts-head">
          <div>
            <h2>Local Draft Queue</h2>
            <p>Notes kept on this device when a save could not reach the server.</p>
          </div>
          <SecondaryButton onClick={syncQueued} disabled={!queue || !drafts.some((draft) => isRetryableDraft(draft))}>
            <RefreshCw size={15} />
            Sync queued
          </SecondaryButton>
        </header>
        {queueMessage && <p className="inline-help">{queueMessage}</p>}
        {syncSummary && (
          <div className="draft-summary" aria-live="polite">
            <KeyValue label="Attempted" value={syncSummary.attempted} />
            <KeyValue label="Synced" value={syncSummary.synced} />
            <KeyValue label="Failed" value={syncSummary.failed} />
          </div>
        )}
        {drafts.length ? (
          <div className="draft-list">
            {drafts.map((draft) => (
              <article className="draft-item" key={draft.id}>
                <div className="draft-meta">
                  <span className="draft-time">{new Date(draft.updatedAtUtc).toLocaleString(undefined, { month: "short", day: "numeric", hour: "numeric", minute: "2-digit" })}</span>
                  <StatusPill status={draft.status} />
                  <IconButton className="draft-delete" onClick={() => { void removeDraft(draft.id); }} aria-label="Remove local draft" title="Remove local draft">
                    <Trash2 size={15} />
                  </IconButton>
                </div>
                <p className="draft-text">{firstLine(draft.text)}</p>
                <p className="draft-attempts subtle">
                  {draft.attemptCount === 0
                    ? "Not sent yet"
                    : `${draft.attemptCount} sync ${draft.attemptCount === 1 ? "attempt" : "attempts"}`}
                  {draft.jobId ? ` · job_id ${draft.jobId}` : ""}
                </p>
                {draft.lastError && <p className="inline-help draft-error">{draft.lastError}</p>}
              </article>
            ))}
          </div>
        ) : (
          <EmptyState title="No local drafts" detail="If saving fails while offline or during maintenance, Thought Pins keeps a local queued draft here." />
        )}
      </section>
    </section>
  );
}

function firstLine(value: string) {
  const line = value.split("\n").find((part) => part.trim()) || "";
  return truncate(line, 140);
}
