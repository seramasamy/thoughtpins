import type { KeyValueStorage } from "./storage";
import type { CaptureDraft, DraftStatus } from "./draftQueue";
import { decryptJson, encryptJson, generateAesKey, importAesKey, exportAesKey, hasWebCrypto } from "./crypto";
import { normalizeJournalText, validateJournalText } from "./validation";

type EncryptedDraftQueueOptions = {
  now?: () => Date;
  newId?: () => string;
};

/** Unsynced drafts one account may keep on a device. Beyond it, saving refuses. */
export const DRAFT_QUEUE_CAPACITY = 250;

/**
 * How long a draft may read as "submitting" before it counts as interrupted.
 * A reload or a closed tab mid-sync leaves that status behind; a live tab's
 * request finishes well inside this, so two tabs do not claim the same draft.
 */
export const INTERRUPTED_SUBMISSION_MS = 2 * 60_000;

// Queues from before drafts had owners. Nothing records whose they are.
const UNOWNED_QUEUE_KEYS = [
  "thoughtpins.encryptedCaptureDrafts.v1",
  "thoughtpins.encryptedCaptureDrafts.key.v1",
  "thoughtpins.captureDrafts.v1",
];

/**
 * Remove drafts queued before drafts had an owner. On a shared browser they
 * may belong to someone else, so they are deleted rather than shown to, or sent
 * as, whoever signs in next.
 */
export function removeUnownedDrafts(storage: KeyValueStorage): void {
  for (const key of UNOWNED_QUEUE_KEYS) storage.removeItem(key);
}

/** Whether a sync may send this draft: queued, failed, or interrupted mid-send. */
export function isRetryableDraft(draft: CaptureDraft, now: Date = new Date()): boolean {
  if (draft.status === "queued" || draft.status === "failed") return true;
  // Its id is the request's idempotency key, so a resend cannot duplicate the entry.
  return draft.status === "submitting" && now.getTime() - Date.parse(draft.updatedAtUtc) >= INTERRUPTED_SUBMISSION_MS;
}

/**
 * One account's drafts on this device, encrypted, under storage keys named for
 * that account. Another account signed in to the same browser gets its own
 * queue and never lists or sends these. The owner is the account id, which a
 * token renewal does not change.
 */
export class EncryptedDraftQueue {
  private readonly storageKey: string;
  private readonly keyStorageKey: string;
  private readonly lockName: string;
  private readonly now: () => Date;
  private readonly newId: () => string;

  constructor(private readonly storage: KeyValueStorage, owner: string, options: EncryptedDraftQueueOptions = {}) {
    if (!owner) throw new Error("A draft queue needs the account that owns it.");
    const scope = encodeURIComponent(owner);
    this.storageKey = `thoughtpins.encryptedCaptureDrafts.v2.${scope}`;
    this.keyStorageKey = `thoughtpins.encryptedCaptureDrafts.key.v2.${scope}`;
    this.lockName = `thoughtpins.encryptedCaptureDrafts.${scope}`;
    this.now = options.now || (() => new Date());
    this.newId = options.newId || (() => crypto.randomUUID());
  }

  /** Drafts for display. An unreadable queue lists as empty; it is never rewritten. */
  async list(): Promise<CaptureDraft[]> {
    if (!hasWebCrypto()) {
      return [];
    }
    try {
      return await this.read();
    } catch {
      return [];
    }
  }

  /** `id` lets a draft keep the message id of the save that failed, so syncing it cannot store it twice. */
  async create(text: string, status: DraftStatus = "draft", id?: string): Promise<CaptureDraft> {
    if (!hasWebCrypto()) {
      throw new Error("Secure local drafts are not available in this browser.");
    }
    const normalized = normalizeJournalText(text);
    const issues = validateJournalText(normalized);
    if (issues.length) {
      throw new Error(issues[0].message);
    }
    return this.exclusive(async () => {
      const existing = await this.read();
      if (existing.length >= DRAFT_QUEUE_CAPACITY) {
        // Dropping the oldest unsent draft to make room would lose it silently.
        throw new Error(`This device already holds ${DRAFT_QUEUE_CAPACITY} unsent drafts. Sync or remove some before saving more here.`);
      }
      const now = this.now().toISOString();
      const draft: CaptureDraft = {
        id: id || this.newId(),
        text: normalized,
        status,
        createdAtUtc: now,
        updatedAtUtc: now,
        attemptCount: 0,
      };
      await this.write([...existing, draft]);
      return draft;
    });
  }

  async update(id: string, patch: Partial<Omit<CaptureDraft, "id" | "createdAtUtc">>): Promise<CaptureDraft | null> {
    return this.exclusive(async () => {
      let updated: CaptureDraft | null = null;
      const drafts = (await this.read()).map((draft) => {
        if (draft.id !== id) {
          return draft;
        }
        updated = {
          ...draft,
          ...patch,
          updatedAtUtc: this.now().toISOString(),
        };
        return updated;
      });
      await this.write(drafts);
      return updated;
    });
  }

  async pending(): Promise<CaptureDraft[]> {
    const now = this.now();
    return (await this.list()).filter((draft) => isRetryableDraft(draft, now));
  }

  async remove(id: string): Promise<void> {
    await this.exclusive(async () => {
      await this.write((await this.read()).filter((draft) => draft.id !== id));
    });
  }

  async clear(): Promise<void> {
    await this.exclusive(async () => {
      this.storage.removeItem(this.storageKey);
      this.storage.removeItem(this.keyStorageKey);
    });
  }

  /**
   * Run a read-modify-write while no other tab or window changes this queue.
   * Each writer read the whole queue, added its draft and wrote the whole queue
   * back, so two tabs saving at once both said "Saved locally" and one draft was
   * lost. The Web Locks API serializes writers across every tab of the origin;
   * without it (an old browser), writes proceed as before.
   */
  private async exclusive<T>(task: () => Promise<T>): Promise<T> {
    const locks = typeof navigator !== "undefined" ? navigator.locks : undefined;
    if (!locks) return task();
    return locks.request(this.lockName, task);
  }

  /** The stored drafts. Throws when they cannot be decrypted, so no writer replaces them. */
  private async read(): Promise<CaptureDraft[]> {
    const raw = this.storage.getItem(this.storageKey);
    if (!raw) {
      return [];
    }
    const key = await this.existingKey();
    if (!key) {
      throw new Error("Drafts saved on this device cannot be read, so nothing was changed.");
    }
    try {
      const drafts = await decryptJson<CaptureDraft[]>(JSON.parse(raw), key);
      return drafts.sort((a, b) => a.createdAtUtc.localeCompare(b.createdAtUtc));
    } catch {
      throw new Error("Drafts saved on this device cannot be read, so nothing was changed.");
    }
  }

  private async write(drafts: CaptureDraft[]): Promise<void> {
    const retained = drafts.filter((draft) => draft.status !== "synced");
    const envelope = await encryptJson(retained, await this.writeKey());
    this.storage.setItem(this.storageKey, JSON.stringify(envelope));
  }

  private async existingKey(): Promise<CryptoKey | null> {
    const existing = this.storage.getItem(this.keyStorageKey);
    return existing ? importAesKey(existing) : null;
  }

  /** The key for a write, created on first use. Only writers, under the lock, create it. */
  private async writeKey(): Promise<CryptoKey> {
    const existing = await this.existingKey();
    if (existing) {
      return existing;
    }
    const key = await generateAesKey();
    this.storage.setItem(this.keyStorageKey, await exportAesKey(key));
    return key;
  }
}
