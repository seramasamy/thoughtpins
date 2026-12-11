import type {
  AskResponse,
  ChatConversationsPageResponse,
  ChatMessagesPageResponse,
  ChatRequest,
  ChatResponse,
  ClientConfigResponse,
  DeepHealthResponse,
  DeviceRegistrationRequest,
  DeviceResponse,
  DevicesPageResponse,
  EntriesPageResponse,
  EntryResponse,
  IngestResponse,
  InviteRequestResponse,
  InviteStatusResponse,
  JobsPageResponse,
  JobResponse,
  LegalDocument,
  LibraryIngestRequest,
  LibraryIngestResponse,
  LibrarySourceResponse,
  MemoryCardDetailResponse,
  MemoryCardsResponse,
  MeResponse,
  PasswordSetRequest,
  PasswordSetResponse,
  PreferencesResponse,
  PreferencesUpdateRequest,
  ReportResponse,
  SafetyReportRequest,
  SafetyReportResponse,
  SessionResponse,
  SessionsPageResponse,
  SignInMethodsResponse,
  StatsResponse,
  TokenResponse,
  UploadDestination,
  UploadIngestResponse,
  VaultConflictPolicy,
  VaultImportMode,
  VaultImportResponse,
  VaultImportSessionResponse,
  VoiceArchiveConsentRequest,
  VoiceArchiveDeleteResponse,
  VoiceArchiveStatusResponse,
} from "./types";
import { validateUpload } from "./core/upload";
import {
  API_BASE_URL,
  ApiError,
  blobToBase64,
  configureApiSession,
  followSessionToken,
  request,
  requestBlob,
  sha256Hex,
  type ApiSession,
} from "./api-transport";

// Re-exported so callers keep importing everything from ./api.
export { ApiError, configureApiSession, followSessionToken };
export type { ApiSession };

export const api = {
  baseUrl: API_BASE_URL,
  clientConfig() {
    return request<ClientConfigResponse>("/v1/client-config", { token: null });
  },
  register(body: { email?: string | null; phone?: string | null; password: string }) {
    return request<{ status: string; user_id: string; api_key: string | null }>("/v1/auth/register", {
      method: "POST",
      body,
    });
  },
  oauthLogin(
    provider: "google" | "apple",
    idToken: string,
    displayName?: string,
    authorizationCode?: string,
    redirectUri?: string,
    nonce?: string,
  ) {
    return request<TokenResponse>("/v1/auth/oauth", {
      method: "POST",
      body: {
        provider,
        id_token: idToken,
        authorization_code: authorizationCode || null,
        redirect_uri: redirectUri || null,
        nonce: nonce || null,
        display_name: displayName || null,
      },
    });
  },
  login(identifier: string, password: string) {
    return request<TokenResponse>("/v1/auth/login", {
      method: "POST",
      body: { identifier, password },
    });
  },
  requestMagicLink(email: string) {
    return request<{ status: string }>("/v1/auth/magic-link/request", {
      method: "POST",
      body: { email },
    });
  },
  consumeMagicLink(token: string) {
    return request<TokenResponse>("/v1/auth/magic-link/consume", {
      method: "POST",
      body: { token },
    });
  },
  consumeMagicCode(email: string, code: string) {
    return request<TokenResponse>("/v1/auth/magic-code/consume", {
      method: "POST",
      body: { email, code },
    });
  },
  refresh(refreshToken: string) {
    return request<TokenResponse>("/v1/auth/refresh", {
      method: "POST",
      body: { refresh_token: refreshToken },
    });
  },
  logout(refreshToken: string) {
    return request<{ status: string }>("/v1/auth/logout", {
      method: "POST",
      body: { refresh_token: refreshToken },
    });
  },
  me(token: string) {
    return request<MeResponse>("/v1/me", { token });
  },
  chat(token: string, body: ChatRequest, signal?: AbortSignal) {
    const messageId = body.message_id || crypto.randomUUID();
    return request<ChatResponse>("/v1/chat", {
      method: "POST",
      token,
      body: { surface: "web", conversation_id: "main", ...body, message_id: messageId },
      idempotencyKey: messageId,
      signal,
    });
  },
  chatConversations(token: string, page = 1, limit = 20) {
    return request<ChatConversationsPageResponse>(`/v1/chat/conversations?page=${page}&limit=${limit}`, { token });
  },
  chatMessages(token: string, conversationId: string, page = 1, limit = 80, latest = false) {
    const order = latest ? "&latest=true" : "";
    return request<ChatMessagesPageResponse>(`/v1/chat/conversations/${encodeURIComponent(conversationId)}/messages?page=${page}&limit=${limit}${order}`, { token });
  },
  memoryCards(token: string, section = "people", q = "", limit = 24) {
    return request<MemoryCardsResponse>(`/v1/memory/cards?section=${encodeURIComponent(section)}&q=${encodeURIComponent(q)}&limit=${limit}`, { token });
  },
  memoryCard(token: string, entityId: string) {
    return request<MemoryCardDetailResponse>(`/v1/memory/cards/${encodeURIComponent(entityId)}`, { token });
  },
  status(token: string) {
    return request<StatsResponse>("/v1/status", { token });
  },
  deepHealth(token: string) {
    return request<DeepHealthResponse>("/v1/health/deep", { token });
  },
  ingest(token: string, text: string, userImportance: number | null = null, idempotencyKey?: string) {
    const messageId = idempotencyKey || crypto.randomUUID();
    return request<IngestResponse>("/v1/entries", {
      method: "POST",
      token,
      body: { text, user_importance: userImportance, message_id: messageId },
      idempotencyKey: messageId,
    });
  },
  ask(token: string, query: string) {
    return request<AskResponse>(`/v1/ask?q=${encodeURIComponent(query)}`, { token });
  },
  report(token: string, type: "daily" | "weekly" | "monthly", query = "") {
    return request<ReportResponse>(`/v1/reports?type=${encodeURIComponent(type)}&query=${encodeURIComponent(query)}`, { token });
  },
  entries(token: string, page = 1, limit = 20) {
    return request<EntriesPageResponse>(`/v1/entries?page=${page}&limit=${limit}`, { token });
  },
  updateEntryImportance(token: string, entryId: string, userImportance: number | null) {
    return request<EntryResponse>(`/v1/entries/${encodeURIComponent(entryId)}/importance`, {
      method: "PATCH",
      token,
      body: { user_importance: userImportance },
    });
  },
  deleteEntry(token: string, entryId: string) {
    return request<{ status: string; entry_id: string }>(`/v1/entries/${entryId}`, {
      method: "DELETE",
      token,
    });
  },
  createLibrarySource(token: string, body: LibraryIngestRequest) {
    return request<LibraryIngestResponse>("/v1/library", {
      method: "POST",
      token,
      body,
    });
  },
  async uploadFile(token: string, file: File, options: {
    destination?: UploadDestination;
    caption?: string | null;
    title?: string | null;
    source_type?: string | null;
    conversation_id?: string;
    idempotency_key?: string;
  } = {}) {
    validateUpload(file);
    return request<UploadIngestResponse>("/v1/uploads", {
      method: "POST",
      token,
      idempotencyKey: options.idempotency_key,
      body: {
        filename: file.name || "upload",
        media_type: file.type || null,
        content_base64: await blobToBase64(file),
        destination: options.destination || "auto",
        caption: options.caption || null,
        title: options.title || null,
        source_type: options.source_type || null,
        surface: "web",
        conversation_id: options.conversation_id || "uploads",
      },
    });
  },
  async importObsidianVault(token: string, file: File, mode: VaultImportMode = "auto", dryRun = false) {
    return request<VaultImportResponse>("/v1/import/obsidian", {
      method: "POST",
      token,
      body: {
        filename: file.name || "obsidian-vault.zip",
        content_base64: await blobToBase64(file),
        mode,
        dry_run: dryRun,
      },
    });
  },
  createVaultImportUpload(
    token: string,
    file: File,
    mode: VaultImportMode = "auto",
    conflictPolicy: VaultConflictPolicy = "skip",
    signal?: AbortSignal,
  ) {
    return request<VaultImportSessionResponse>("/v1/import/obsidian/uploads", {
      method: "POST",
      token,
      signal,
      body: {
        filename: file.name || "obsidian-vault.zip",
        expected_bytes: file.size,
        mode,
        conflict_policy: conflictPolicy,
      },
    });
  },
  async appendVaultImportChunk(
    token: string,
    transferId: string,
    offset: number,
    chunk: Blob,
    signal?: AbortSignal,
  ) {
    const chunkSha256 = await sha256Hex(chunk);
    return request<VaultImportSessionResponse>(`/v1/import/obsidian/uploads/${encodeURIComponent(transferId)}/chunks`, {
      method: "PUT",
      token,
      signal,
      idempotencyKey: `vault-chunk-${transferId}-${offset}-${chunkSha256.slice(0, 16)}`,
      body: {
        offset,
        content_base64: await blobToBase64(chunk),
        chunk_sha256: chunkSha256,
      },
    });
  },
  vaultImportSession(token: string, transferId: string, signal?: AbortSignal) {
    return request<VaultImportSessionResponse>(`/v1/import/obsidian/uploads/${encodeURIComponent(transferId)}`, {
      token,
      signal,
    });
  },
  previewVaultImport(token: string, transferId: string, conflictPolicy: VaultConflictPolicy, signal?: AbortSignal) {
    return request<VaultImportSessionResponse>(`/v1/import/obsidian/uploads/${encodeURIComponent(transferId)}/preview`, {
      method: "POST",
      token,
      signal,
      body: { conflict_policy: conflictPolicy },
    });
  },
  applyVaultImport(token: string, transferId: string, conflictPolicy: VaultConflictPolicy, signal?: AbortSignal) {
    return request<VaultImportSessionResponse>(`/v1/import/obsidian/uploads/${encodeURIComponent(transferId)}/apply`, {
      method: "POST",
      token,
      signal,
      body: { conflict_policy: conflictPolicy },
    });
  },
  cancelVaultImport(token: string, transferId: string) {
    return request<VaultImportSessionResponse>(`/v1/import/obsidian/uploads/${encodeURIComponent(transferId)}/cancel`, {
      method: "POST",
      token,
      body: {},
    });
  },
  downloadObsidianVault(token: string) {
    return requestBlob("/v1/export/vault/download?obsidian_defaults=true", { token });
  },
  librarySources(token: string, limit = 50, options: { offset?: number; query?: string; signal?: AbortSignal } = {}) {
    const params = new URLSearchParams({ limit: String(limit), offset: String(options.offset || 0), q: options.query || "" });
    return request<LibrarySourceResponse[]>(`/v1/library?${params}`, { token, signal: options.signal });
  },
  librarySource(token: string, sourceRef: string) {
    return request<LibrarySourceResponse>(`/v1/library/${encodeURIComponent(sourceRef)}`, { token });
  },
  preferences(token: string) {
    return request<PreferencesResponse>("/v1/preferences", { token });
  },
  updatePreferences(token: string, body: PreferencesUpdateRequest) {
    return request<PreferencesResponse>("/v1/preferences", {
      method: "PATCH",
      token,
      body,
    });
  },
  voiceArchive(token: string) {
    return request<VoiceArchiveStatusResponse>("/v1/voice-archive", { token });
  },
  enableVoiceArchive(token: string, body: VoiceArchiveConsentRequest) {
    return request<VoiceArchiveStatusResponse>("/v1/voice-archive/consent", {
      method: "POST",
      token,
      body,
    });
  },
  disableVoiceArchive(token: string) {
    return request<VoiceArchiveStatusResponse>("/v1/voice-archive/consent", {
      method: "DELETE",
      token,
    });
  },
  deleteVoiceArchive(token: string) {
    return request<VoiceArchiveDeleteResponse>("/v1/voice-archive", {
      method: "DELETE",
      token,
      body: { confirm: "DELETE VOICE ARCHIVE" },
    });
  },
  acceptLegalDocument(token: string, document: LegalDocument, version: string) {
    return request<PreferencesResponse>("/v1/legal/acceptances", {
      method: "POST",
      token,
      body: { document, version },
    });
  },
  createSafetyReport(token: string, body: SafetyReportRequest) {
    return request<SafetyReportResponse>("/v1/safety/reports", {
      method: "POST",
      token,
      body: { source: "web", target_type: "general", ...body },
    });
  },
  devices(token: string) {
    return request<DevicesPageResponse>("/v1/devices", { token });
  },
  registerDevice(token: string, body: DeviceRegistrationRequest) {
    return request<DeviceResponse>("/v1/devices", {
      method: "POST",
      token,
      body,
    });
  },
  revokeDevice(token: string, installationId: string) {
    return request<DeviceResponse>(`/v1/devices/${encodeURIComponent(installationId)}`, {
      method: "DELETE",
      token,
    });
  },
  sessions(token: string) {
    return request<SessionsPageResponse>("/v1/sessions", { token });
  },
  revokeSession(token: string, sessionId: string) {
    return request<SessionResponse>(`/v1/sessions/${encodeURIComponent(sessionId)}`, {
      method: "DELETE",
      token,
    });
  },
  revokeOtherSessions(token: string) {
    return request<{ status: string; count: number }>("/v1/sessions/revoke-others", {
      method: "POST",
      token,
    });
  },
  inviteStatus(token: string) {
    return request<InviteStatusResponse>("/v1/invites/status", { token });
  },
  redeemInvite(token: string, code: string) {
    return request<InviteStatusResponse>("/v1/invites/redeem", {
      method: "POST",
      token,
      body: { code },
    });
  },
  requestInvite(token: string, note: string) {
    return request<InviteRequestResponse>("/v1/invites/request", {
      method: "POST",
      token,
      body: { note: note || null },
    });
  },
  signInMethods(token: string) {
    return request<SignInMethodsResponse>("/v1/account/sign-in-methods", { token });
  },
  setPassword(token: string, body: PasswordSetRequest) {
    return request<PasswordSetResponse>("/v1/account/password", {
      method: "POST",
      token,
      body,
    });
  },
  jobs(token: string, status = "", page = 1, limit = 20) {
    const suffix = status ? `&status=${encodeURIComponent(status)}` : "";
    return request<JobsPageResponse>(`/v1/jobs?page=${page}&limit=${limit}${suffix}`, { token });
  },
  job(token: string, jobId: string) {
    return request<JobResponse>(`/v1/jobs/${jobId}`, { token });
  },
  retryJob(token: string, jobId: string) {
    return request<JobResponse>(`/v1/jobs/${jobId}/retry`, { method: "POST", token });
  },
  cancelJob(token: string, jobId: string) {
    return request<JobResponse>(`/v1/jobs/${jobId}/cancel`, { method: "POST", token });
  },
  // Kept as bytes: the export is only ever saved to a file, never shown.
  exportAccount(token: string) {
    return requestBlob("/v1/export", { token });
  },
  deleteAccount(token: string) {
    return request<{ status: string; deleted: Record<string, number> }>("/v1/me", {
      method: "DELETE",
      token,
      body: { confirm: "DELETE" },
    });
  },
};
