export type WorkspaceView =
  | 'chat'
  | 'search'
  | 'notes'
  | 'workspace'
  | 'projects'
  | 'project'
  | 'documents'
  | 'folders'
  | 'history'
  | 'settings'
  | 'admin-users'
  | 'admin-projects'
  | 'admin-settings';

/** Views inside the admin page; each is mounted only after a fresh admin check. */
export type AdminView = 'admin-users' | 'admin-projects' | 'admin-settings';

export function isAdminView(view: WorkspaceView): view is AdminView {
  return view === 'admin-users' || view === 'admin-projects' || view === 'admin-settings';
}

export const viewLabels = {
  chat: 'nav.chat',
  search: 'workspace.search',
  notes: 'workspace.notes',
  workspace: 'workspace.library',
  projects: 'workspace.projects',
  project: 'workspace.projects',
  documents: 'nav.documents',
  folders: 'workspace.folders',
  history: 'workspace.conversations',
  settings: 'workspace.settings',
  'admin-users': 'admin.users',
  'admin-projects': 'adminProjects.title',
  'admin-settings': 'admin.systemSettings',
} as const;

/**
 * Read presentation state only; the workspace still revalidates administrator identity.
 *
 * `?view=project&project=<id>` opens one project page. The id is not authorization:
 * the server answers 404 when the user cannot open that project. Without an id the
 * project view falls back to the Projects list.
 */
export function readWorkspaceLocation(href: string): {
  view: WorkspaceView;
  conversationId: string | null;
  projectId: string | null;
} {
  const params = new URL(href).searchParams;
  const query = params.get('view');
  let view: WorkspaceView =
    query && Object.hasOwn(viewLabels, query) ? (query as WorkspaceView) : 'chat';
  const projectId = view === 'project' ? params.get('project')?.trim() || null : null;
  if (view === 'project' && !projectId) view = 'projects';
  return { view, conversationId: params.get('conversation'), projectId };
}

/** URL of a view; `projectId` is kept only for the project view. */
export function workspaceViewUrl(
  href: string,
  view: WorkspaceView,
  projectId: string | null = null,
): URL {
  const url = new URL(href);
  if (view === 'chat') url.searchParams.delete('view');
  else url.searchParams.set('view', view);
  if (view === 'project' && projectId) url.searchParams.set('project', projectId);
  else url.searchParams.delete('project');
  return url;
}

export function conversationUrl(href: string, id: string): URL {
  const url = new URL(href);
  if (id) url.searchParams.set('conversation', id);
  else url.searchParams.delete('conversation');
  return url;
}
