export type WorkspaceView =
  | 'chat'
  | 'search'
  | 'notes'
  | 'workspace'
  | 'projects'
  | 'documents'
  | 'folders'
  | 'history'
  | 'settings'
  | 'admin-users'
  | 'admin-settings';

export const viewLabels = {
  chat: 'nav.chat',
  search: 'workspace.search',
  notes: 'workspace.notes',
  workspace: 'workspace.library',
  projects: 'workspace.projects',
  documents: 'nav.documents',
  folders: 'workspace.folders',
  history: 'workspace.conversations',
  settings: 'workspace.settings',
  'admin-users': 'admin.users',
  'admin-settings': 'admin.systemSettings',
} as const;

/** Read presentation state only; the workspace still revalidates administrator identity. */
export function readWorkspaceLocation(href: string): {
  view: WorkspaceView;
  conversationId: string | null;
} {
  const params = new URL(href).searchParams;
  const query = params.get('view');
  return {
    view: query && Object.hasOwn(viewLabels, query) ? (query as WorkspaceView) : 'chat',
    conversationId: params.get('conversation'),
  };
}

export function workspaceViewUrl(href: string, view: WorkspaceView): URL {
  const url = new URL(href);
  if (view === 'chat') url.searchParams.delete('view');
  else url.searchParams.set('view', view);
  return url;
}

export function conversationUrl(href: string, id: string): URL {
  const url = new URL(href);
  if (id) url.searchParams.set('conversation', id);
  else url.searchParams.delete('conversation');
  return url;
}
