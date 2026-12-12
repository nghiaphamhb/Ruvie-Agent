import { HistoryError, historyRequest, type Conversation } from './conversation-api.ts';

/** Library filter of a conversation list: every conversation, general ones, or one project's. */
export type ConversationLibraryFilter =
  { type: 'all' } | { type: 'company' } | { type: 'project'; projectId: string };

/**
 * What `ConversationList` reads and calls. Both the chat owner (sidebar) and a
 * conversation list owner (History view, project page) provide it.
 */
export type ConversationListOwner = {
  readonly conversations: Conversation[];
  readonly listLoading: boolean;
  readonly listError: boolean;
  readonly listCursor: string | null;
  /** The conversation open in Chat; marks the current row. */
  readonly conversationId: string | null;
  loadList(more?: boolean): Promise<void>;
  rename(id: string, title: string, version: number): Promise<boolean>;
  remove(id: string): Promise<boolean>;
};

/**
 * Own one filtered page list of the user's conversations.
 *
 * Calls `GET /conversations?project_id=…|scope=general&cursor=…`. The server returns only
 * the caller's own conversations, so the filter is never an authorization.
 * Rename and delete go through the chat owner (`actions`), which also keeps the
 * sidebar and the open conversation in step; this list then reloads itself.
 *
 * @param options.projectId Initial filter; `null` lists every conversation.
 * @param options.actions Chat-owner operations reused for rename, delete and the current row.
 * @returns A `ConversationListOwner` plus `projectId`, `library`, `setProject`,
 *   `setLibrary` and `dispose`.
 */
export function createConversationListState(options: {
  csrfToken?: string;
  projectId?: string | null;
  onexpired: () => void;
  actions: {
    readonly conversationId: string | null;
    rename(id: string, title: string, version: number): Promise<boolean>;
    remove(id: string): Promise<boolean>;
  };
}) {
  const csrf = options.csrfToken ?? '';
  let conversations = $state<Conversation[]>([]),
    listLoading = $state(false),
    listError = $state(false),
    listCursor = $state<string | null>(null),
    projectId = $state<string | null>(options.projectId ?? null),
    // General conversations only; never together with a project filter.
    general = $state(false);
  // Only the newest request may write the list; older responses are ignored.
  let sequence = 0,
    request: AbortController | null = null,
    disposed = false;

  function listPath(more: boolean) {
    const query: string[] = [];
    if (projectId) query.push('project_id=' + encodeURIComponent(projectId));
    else if (general) query.push('scope=general');
    if (more && listCursor) query.push('cursor=' + encodeURIComponent(listCursor));
    return `/conversations${query.length ? '?' + query.join('&') : ''}`;
  }

  /** Load the first page, or the next page when `more` is true. */
  async function loadList(more = false) {
    if (disposed) return;
    const current = ++sequence;
    request?.abort();
    request = new AbortController();
    listLoading = true;
    listError = false;
    try {
      const page = await historyRequest<{ items: Conversation[]; next_cursor: string | null }>(
        listPath(more),
        csrf,
        'GET',
        undefined,
        request.signal,
      );
      if (disposed || current !== sequence) return;
      const previous = more
        ? conversations.filter((item) => !page.items.some((incoming) => incoming.id === item.id))
        : [];
      conversations = [...previous, ...page.items];
      listCursor = page.next_cursor;
    } catch (error) {
      if (disposed || current !== sequence) return;
      listError = true;
      if (error instanceof HistoryError && error.status === 401) options.onexpired();
    } finally {
      if (!disposed && current === sequence) listLoading = false;
    }
  }

  /** Change the project filter (`null` = all) and load its first page. */
  function setProject(id: string | null) {
    return setLibrary(id === null ? { type: 'all' } : { type: 'project', projectId: id });
  }

  /** Change the library filter and load its first page. */
  function setLibrary(filter: ConversationLibraryFilter) {
    if (disposed) return Promise.resolve();
    projectId = filter.type === 'project' ? filter.projectId : null;
    general = filter.type === 'company';
    conversations = [];
    listCursor = null;
    return loadList();
  }

  async function rename(id: string, title: string, version: number) {
    const ok = await options.actions.rename(id, title, version);
    // Reload on failure too: a version conflict needs the fresh version shown.
    await loadList();
    return ok;
  }

  async function remove(id: string) {
    const ok = await options.actions.remove(id);
    if (ok && !disposed) conversations = conversations.filter((item) => item.id !== id);
    return ok;
  }

  /** Stop requests and clear the list when the owning view closes. */
  function dispose() {
    disposed = true;
    ++sequence;
    request?.abort();
    conversations = [];
    listLoading = false;
    listError = false;
    listCursor = null;
  }

  return {
    get conversations() {
      return conversations;
    },
    get listLoading() {
      return listLoading;
    },
    get listError() {
      return listError;
    },
    get listCursor() {
      return listCursor;
    },
    get conversationId() {
      return options.actions.conversationId;
    },
    get projectId() {
      return projectId;
    },
    get library(): ConversationLibraryFilter {
      if (projectId) return { type: 'project', projectId };
      return general ? { type: 'company' } : { type: 'all' };
    },
    loadList,
    setProject,
    setLibrary,
    rename,
    remove,
    dispose,
  };
}
