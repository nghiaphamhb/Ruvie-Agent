import type { UiMessage } from '../../i18n/messages.ts';
import type { Citation } from '../documents/citations/citation.ts';
import type { ContextFlag } from './chat-api.ts';

export type ChatTurn = {
  id: number;
  serverId?: string;
  createdAt?: string;
  attemptId?: string;
  requestId?: string;
  contentUnavailable?: boolean;
  contextPhase?: 'preparing' | 'ready';
  contextFlags?: ContextFlag[];
  question: string;
  modelId?: string;
  answer: string;
  citations: Citation[];
  status: 'loading' | 'streaming' | 'completed' | 'error' | 'stopped' | 'interrupted';
  error: UiMessage | null;
};
