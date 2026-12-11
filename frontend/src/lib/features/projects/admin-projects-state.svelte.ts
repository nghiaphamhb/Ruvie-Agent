import {
  AdminProjectsApiError,
  archiveProject,
  createProject,
  listAdminProjects,
  purgeProject,
  restoreProject,
  updateProject,
  type AdminProject,
  type AdminProjectErrorCode,
  type AdminProjectState,
  type ProjectInput,
} from './admin-projects-api.ts';

/** Result of one admin action: the changed project, or a safe error code to show. */
export type AdminProjectResult =
  { ok: true; project?: AdminProject } | { ok: false; code: AdminProjectErrorCode };

/**
 * Own the admin project table: filters, pages and lifecycle actions.
 *
 * Args:
 *   csrfToken: The session's CSRF token, sent with every write.
 *   onexpired: Called once on 401; the state is disposed first.
 *   onforbidden: Called on 403 `admin_required`; the workspace re-checks the role.
 *   onchanged: Called after a successful write, so the Projects owner can reload.
 */
export function createAdminProjectsState({
  csrfToken,
  onexpired,
  onforbidden,
  onchanged = () => {},
}: {
  csrfToken: string;
  onexpired: () => void;
  onforbidden: () => void;
  onchanged?: () => void;
}) {
  const state = $state({
    items: [] as AdminProject[],
    query: '',
    filter: 'all' as AdminProjectState,
    nextCursor: null as string | null,
    loaded: false,
    loading: false,
    loadingMore: false,
    error: null as 'load_failed' | null,
    // Id of the project with a write in flight, or 'new' while creating.
    busy: null as string | null,
  });
  let disposed = false;
  // Each list request takes a number; only the latest one may change the table.
  let generation = 0;

  /** Turn a failure into a code; 401 and 403 admin_required also notify the workspace. */
  function failure(error: unknown): AdminProjectErrorCode {
    const code = error instanceof AdminProjectsApiError ? error.code : 'unknown';
    const status = error instanceof AdminProjectsApiError ? error.status : undefined;
    if (status === 401) {
      dispose();
      onexpired();
    } else if (status === 403 && code === 'admin_required') {
      onforbidden();
    }
    return code;
  }

  async function reload() {
    if (disposed) return;
    const current = ++generation;
    state.loading = true;
    state.loadingMore = false;
    state.error = null;
    try {
      const page = await listAdminProjects({ query: state.query, state: state.filter });
      if (disposed || current !== generation) return;
      state.items = page.items;
      state.nextCursor = page.next_cursor;
      state.loaded = true;
    } catch (error) {
      if (disposed || current !== generation) return;
      failure(error);
      if (!disposed) state.error = 'load_failed';
    } finally {
      if (!disposed && current === generation) state.loading = false;
    }
  }

  async function loadMore() {
    if (disposed || state.loading || state.loadingMore || !state.nextCursor) return;
    const current = generation;
    state.loadingMore = true;
    try {
      const page = await listAdminProjects({
        query: state.query,
        state: state.filter,
        cursor: state.nextCursor,
      });
      if (disposed || current !== generation) return;
      const known = state.items.map((item) => item.id);
      state.items = [...state.items, ...page.items.filter((item) => !known.includes(item.id))];
      state.nextCursor = page.next_cursor;
    } catch (error) {
      if (disposed || current !== generation) return;
      failure(error);
      if (!disposed) state.error = 'load_failed';
    } finally {
      if (!disposed && current === generation) state.loadingMore = false;
    }
  }

  function setQuery(query: string) {
    if (disposed || query === state.query) return;
    state.query = query;
    void reload();
  }

  function setFilter(filter: AdminProjectState) {
    if (disposed || filter === state.filter) return;
    state.filter = filter;
    void reload();
  }

  /** True when the current filter still lists this project. */
  function visible(project: AdminProject): boolean {
    if (state.filter === 'active') return project.archived_at === null;
    if (state.filter === 'archived') return project.archived_at !== null;
    return true;
  }

  function replace(project: AdminProject) {
    state.items = visible(project)
      ? state.items.map((item) => (item.id === project.id ? project : item))
      : state.items.filter((item) => item.id !== project.id);
  }

  function remove(projectId: string) {
    state.items = state.items.filter((item) => item.id !== projectId);
  }

  /** Run one write; on success apply it, tell the Projects owner and return the project. */
  async function act(
    key: string,
    run: () => Promise<AdminProject | void>,
    apply: (project: AdminProject | void) => void,
  ): Promise<AdminProjectResult> {
    if (disposed) return { ok: false, code: 'unknown' };
    if (state.busy !== null) return { ok: false, code: 'unknown' };
    state.busy = key;
    try {
      const project = await run();
      if (disposed) return { ok: false, code: 'unknown' };
      apply(project);
      onchanged();
      return { ok: true, project: project ?? undefined };
    } catch (error) {
      if (disposed) return { ok: false, code: 'unknown' };
      const code = failure(error);
      // The project is gone (purged elsewhere): drop the stale row.
      if (code === 'project_not_found' && key !== 'new') remove(key);
      return { ok: false, code };
    } finally {
      if (!disposed) state.busy = null;
    }
  }

  const create = (input: ProjectInput) =>
    act(
      'new',
      () => createProject(input, csrfToken),
      // The table is ordered by name on the server; reload to place the new row.
      () => void reload(),
    );

  const update = (projectId: string, input: Pick<ProjectInput, 'name' | 'description'>) =>
    act(
      projectId,
      () => updateProject(projectId, input, csrfToken),
      (project) => project && replace(project),
    );

  const archive = (projectId: string) =>
    act(
      projectId,
      () => archiveProject(projectId, csrfToken),
      (project) => project && replace(project),
    );

  const restore = (projectId: string) =>
    act(
      projectId,
      () => restoreProject(projectId, csrfToken),
      (project) => project && replace(project),
    );

  const purge = (projectId: string, confirmCode: string) =>
    act(
      projectId,
      () => purgeProject(projectId, confirmCode, csrfToken),
      () => remove(projectId),
    );

  function dispose() {
    disposed = true;
    generation++;
    state.loading = false;
    state.loadingMore = false;
    state.busy = null;
  }

  return Object.assign(state, {
    reload,
    loadMore,
    setQuery,
    setFilter,
    create,
    update,
    archive,
    restore,
    purge,
    dispose,
  });
}
