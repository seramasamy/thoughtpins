export type SessionTokenPair = { accessToken: string; refreshToken: string };
type Snapshot = { session: SessionTokenPair; lineage: object };
type Access = {
  get: () => SessionTokenPair | null;
  set: (session: SessionTokenPair | null) => void;
  /** The session saved for every tab of this browser, read fresh. */
  stored?: () => SessionTokenPair | null;
};

/** The account a token was issued to. Only read here; the server verifies it. */
function tokenSubject(token: string): string | null {
  try {
    const payload = token.split(".")[1];
    if (!payload) return null;
    const claims = JSON.parse(atob(payload.replace(/-/g, "+").replace(/_/g, "/"))) as { sub?: unknown };
    return typeof claims.sub === "string" && claims.sub ? claims.sub : null;
  } catch {
    return null;
  }
}

/** Rotate once per session; an older request never adopts a different account. */
export function createSessionRecovery(
  access: Access,
  renew: (refreshToken: string) => Promise<SessionTokenPair>,
  isRejected: (error: unknown) => boolean,
) {
  // Weak keys retain neither an account history nor tokens after callers finish.
  const lineages = new WeakMap<SessionTokenPair, object>();
  let pending: { session: SessionTokenPair; promise: Promise<SessionTokenPair | null> } | null = null;

  function capture(): Snapshot | null {
    const session = access.get();
    if (!session?.accessToken || !session.refreshToken) return null;
    let lineage = lineages.get(session);
    if (!lineage) {
      lineage = {};
      lineages.set(session, lineage);
    }
    return { session, lineage };
  }

  function recover(original: Snapshot | null, rejectedToken: string | null): Promise<SessionTokenPair | null> {
    const current = capture();
    if (!original || !current || !rejectedToken || original.session.accessToken !== rejectedToken
      || current.lineage !== original.lineage) return Promise.resolve(null);
    // A delayed 401 may arrive after another request already rotated this session.
    if (current.session !== original.session) return Promise.resolve(current.session);
    if (pending?.session === current.session) return pending.promise;

    const promise = Promise.resolve().then(() => renew(current.session.refreshToken)).then(next => {
      if (access.get() !== current.session) return null;
      lineages.set(next, current.lineage);
      access.set(next);
      return next;
    }).catch(error => {
      // Logout, a new login, or unmount may have replaced the original account.
      // Neither success nor rejection from the older operation may overwrite it.
      if (access.get() !== current.session || !isRejected(error)) throw error;
      // Another tab may have spent the shared refresh token first. Its renewal
      // is in storage, and signing out here would erase that tab's session too.
      const renewed = access.stored?.();
      const subject = tokenSubject(current.session.accessToken);
      if (renewed && renewed.refreshToken !== current.session.refreshToken
        && subject && tokenSubject(renewed.accessToken) === subject) {
        lineages.set(renewed, current.lineage);
        access.set(renewed);
        return renewed;
      }
      access.set(null);
      throw error;
    }).finally(() => {
      if (pending?.promise === promise) pending = null;
    });
    pending = { session: current.session, promise };
    return promise;
  }

  /**
   * The token for each next step of work that began with `token`. Work that
   * outlives a renewal continues with the renewed token; a sign-out or another
   * sign-in leaves it on the old one, which the server then refuses.
   */
  function follow(token: string): () => string {
    const start = capture();
    if (!start || start.session.accessToken !== token) return () => token;
    return () => {
      const now = capture();
      return now && now.lineage === start.lineage ? now.session.accessToken : token;
    };
  }

  return { capture, recover, follow };
}
