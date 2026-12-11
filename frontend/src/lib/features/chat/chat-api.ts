import { HistoryError, projectLockCodes } from './conversation-api.ts';
import { message, type UiMessage } from '../../i18n/messages.ts';
import { isCitation, type Citation } from '../documents/citations/citation.ts';

export const contextFlags = [
  'truncated',
  'history_filtered',
  'summary_failed',
  'query_fallback',
] as const;
export type ContextFlag = (typeof contextFlags)[number];
export function safeContextFlags(value: unknown): ContextFlag[] {
  return Array.isArray(value)
    ? [...new Set(value.filter((flag): flag is ContextFlag => contextFlags.includes(flag)))]
    : [];
}

export type ChatEvent =
  | { type: 'accepted'; conversation_id: string; turn_id: string; attempt_id: string }
  | { type: 'context'; phase: 'preparing' | 'ready'; flags: ContextFlag[] }
  | { type: 'delta'; text: string }
  | { type: 'citations'; citations: Citation[] }
  | { type: 'completed' };

export type ChatErrorCode =
  | 'auth_required'
  | 'invalid_request'
  | 'model_unavailable'
  | 'embedding_unavailable'
  | 'provider_unavailable'
  | 'generation_failed'
  | 'network_error'
  | 'interrupted'
  | 'protocol_error'
  | 'history_unavailable'
  | 'context_limit_exceeded'
  | 'context_preparation_timeout'
  | 'context_changed';

/** Carry a safe message key; translate only when the UI renders it. */
export class ChatApiError extends Error {
  readonly code: ChatErrorCode;
  readonly uiMessage: UiMessage;

  constructor(code: ChatErrorCode) {
    super('Chat request failed');
    this.uiMessage = message(`chat.errors.${code}`);
    this.name = 'ChatApiError';
    this.code = code;
  }
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value);
}

function parseFrame(frame: string): ChatEvent | { type: 'error'; code: ChatErrorCode } {
  const lines = frame.split('\n');
  const name = lines
    .find((line) => line.startsWith('event:'))
    ?.slice(6)
    .trim();
  const rawData = lines
    .filter((line) => line.startsWith('data:'))
    .map((line) => line.slice(5).trimStart())
    .join('\n');
  let data: unknown;
  try {
    data = JSON.parse(rawData);
  } catch {
    throw new ChatApiError('protocol_error');
  }
  if (!isRecord(data)) throw new ChatApiError('protocol_error');

  if (
    name === 'accepted' &&
    ['conversation_id', 'turn_id', 'attempt_id'].every((key) => typeof data[key] === 'string')
  )
    return {
      type: 'accepted',
      conversation_id: data.conversation_id as string,
      turn_id: data.turn_id as string,
      attempt_id: data.attempt_id as string,
    };
  if (
    name === 'context' &&
    (data.phase === 'preparing' || data.phase === 'ready') &&
    Array.isArray(data.flags) &&
    data.flags.every((flag) => contextFlags.includes(flag))
  ) {
    return { type: 'context', phase: data.phase, flags: safeContextFlags(data.flags) };
  }
  if (name === 'delta' && typeof data.text === 'string') return { type: 'delta', text: data.text };
  if (name === 'citations' && Array.isArray(data.citations) && data.citations.every(isCitation)) {
    return { type: 'citations', citations: data.citations };
  }
  if (name === 'completed') return { type: 'completed' };
  if (
    name === 'error' &&
    (data.code === 'provider_unavailable' ||
      data.code === 'generation_failed' ||
      data.code === 'embedding_unavailable' ||
      data.code === 'history_unavailable' ||
      data.code === 'context_limit_exceeded' ||
      data.code === 'context_preparation_timeout' ||
      data.code === 'context_changed')
  ) {
    return { type: 'error', code: data.code };
  }
  throw new ChatApiError('protocol_error');
}

/** POST {message, model_id?}; read the existing SSE contract. URL/key stay on the server. */
export async function streamChat(
  message: string,
  onEvent: (event: ChatEvent) => void,
  signal?: AbortSignal,
  modelId?: string,
  operation?: {
    requestId: string;
    conversationId?: string | null;
    /** Project of a new conversation; never sent with an existing conversation. */
    projectId?: string | null;
    turnId?: string;
    csrfToken: string;
  },
): Promise<void> {
  if (!message.trim()) throw new ChatApiError('invalid_request');

  let response: Response;
  try {
    response = await fetch(
      operation?.turnId
        ? `/conversations/${operation.conversationId}/turns/${operation.turnId}/retry`
        : '/chat',
      {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': operation?.csrfToken ?? '' },
        body: JSON.stringify({
          ...(operation?.turnId
            ? {}
            : {
                message,
                ...(operation?.conversationId
                  ? { conversation_id: operation.conversationId }
                  : operation?.projectId
                    ? { project_id: operation.projectId }
                    : {}),
              }),
          request_id: operation?.requestId ?? crypto.randomUUID(),
          ...(modelId === undefined ? {} : { model_id: modelId }),
        }),
        credentials: 'same-origin',
        signal,
      },
    );
  } catch {
    if (signal?.aborted) throw new ChatApiError('interrupted');
    throw new ChatApiError('network_error');
  }

  if (response.status === 401) throw new ChatApiError('auth_required');
  if (response.status === 422)
    throw new ChatApiError(modelId === undefined ? 'invalid_request' : 'model_unavailable');
  if (response.status === 409) {
    const data = await response.json().catch(() => null);
    throw new HistoryError(409, data?.detail?.code ?? 'generation_active', data?.detail ?? {});
  }
  if (response.status === 403 || response.status === 404) {
    // Project access is checked by the server on every turn; keep its code so the
    // conversation can become read-only instead of looking like a network failure.
    const code = (await response.json().catch(() => null))?.detail?.code;
    if ((projectLockCodes as readonly string[]).includes(code))
      throw new HistoryError(response.status, code);
    if (response.status === 404) throw new HistoryError(404, 'conversation_not_found');
  }
  if (!response.ok)
    throw new ChatApiError(response.status === 503 ? 'history_unavailable' : 'network_error');
  if (!response.headers.get('content-type')?.startsWith('text/event-stream') || !response.body) {
    throw new ChatApiError('protocol_error');
  }

  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let pending = '';
  try {
    while (true) {
      let chunk: ReadableStreamReadResult<Uint8Array>;
      try {
        chunk = await reader.read();
      } catch {
        throw new ChatApiError('interrupted');
      }
      if (chunk.done) break;
      pending = (pending + decoder.decode(chunk.value, { stream: true })).replace(/\r\n/g, '\n');
      let boundary: number;
      while ((boundary = pending.indexOf('\n\n')) !== -1) {
        const frame = pending.slice(0, boundary);
        pending = pending.slice(boundary + 2);
        if (!frame.trim()) continue;
        const event = parseFrame(frame);
        if (event.type === 'error') throw new ChatApiError(event.code);
        onEvent(event);
        if (event.type === 'completed') return;
      }
    }
  } finally {
    reader.releaseLock();
  }
  throw new ChatApiError('interrupted');
}
