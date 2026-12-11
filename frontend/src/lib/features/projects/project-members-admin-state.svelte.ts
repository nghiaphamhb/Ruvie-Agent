import { AdminApiError, listAccounts, type AccountSummary } from '../accounts/accounts-api.ts';
import {
  addProjectMember,
  AdminProjectsApiError,
  listAdminProjectMembers,
  removeProjectMember,
  type AdminProjectErrorCode,
  type AdminProjectMember,
} from './admin-projects-api.ts';
import type { AdminProjectResult } from './admin-projects-state.svelte.ts';

/** How many accounts one member search shows. */
export const MEMBER_SEARCH_LIMIT = 10;

/**
 * Own the member list of one project for an administrator: list, search, add, remove.
 *
 * Every call goes to an admin route, so the server checks the role again each time.
 *
 * Args:
 *   projectId: The project whose members are managed.
 *   csrfToken: The session's CSRF token, sent with every write.
 *   onexpired: Called once on 401; the state is disposed first.
 *   onforbidden: Called on 403 `admin_required`; the workspace re-checks the role.
 *   onunavailable: Called on 404 `project_not_found` (the project was purged).
 *   onchanged: Called after a member was added or removed, so the overview reloads.
 */
export function createProjectMembersAdminState({
  projectId,
  csrfToken,
  onexpired,
  onforbidden,
  onunavailable,
  onchanged = () => {},
}: {
  projectId: string;
  csrfToken: string;
  onexpired: () => void;
  onforbidden: () => void;
  onunavailable: () => void;
  onchanged?: () => void;
}) {
  const state = $state({
    members: [] as AdminProjectMember[],
    loaded: false,
    loading: false,
    error: null as 'load_failed' | null,
    // Id of the account with a write in flight.
    busy: null as string | null,
  });
  let disposed = false;
  let generation = 0;

  /** Map a failure to a code; 401, 403 admin_required and 404 also notify the workspace. */
  function failure(error: unknown): AdminProjectErrorCode {
    const status =
      error instanceof AdminProjectsApiError || error instanceof AdminApiError
        ? error.status
        : undefined;
    const code: AdminProjectErrorCode =
      error instanceof AdminProjectsApiError
        ? error.code
        : error instanceof AdminApiError && error.code === 'admin_required'
          ? 'admin_required'
          : 'unknown';
    if (status === 401) {
      dispose();
      onexpired();
    } else if (status === 403 && code === 'admin_required') {
      onforbidden();
    } else if (status === 404 && code === 'project_not_found') {
      dispose();
      onunavailable();
    }
    return code;
  }

  async function reload() {
    if (disposed) return;
    const current = ++generation;
    state.loading = true;
    state.error = null;
    try {
      const members = await listAdminProjectMembers(projectId);
      if (disposed || current !== generation) return;
      state.members = members;
      state.loaded = true;
    } catch (error) {
      if (disposed || current !== generation) return;
      failure(error);
      if (!disposed) state.error = 'load_failed';
    } finally {
      if (!disposed && current === generation) state.loading = false;
    }
  }

  /** Search accounts by name or email; failures return a code instead of throwing. */
  async function search(
    query: string,
  ): Promise<
    { ok: true; accounts: AccountSummary[] } | { ok: false; code: AdminProjectErrorCode }
  > {
    if (disposed) return { ok: false, code: 'unknown' };
    try {
      const page = await listAccounts({ q: query.trim(), page: 1, page_size: MEMBER_SEARCH_LIMIT });
      if (disposed) return { ok: false, code: 'unknown' };
      return { ok: true, accounts: page.users };
    } catch (error) {
      if (disposed) return { ok: false, code: 'unknown' };
      return { ok: false, code: failure(error) };
    }
  }

  async function change(userId: string, run: () => Promise<unknown>): Promise<AdminProjectResult> {
    if (disposed || state.busy !== null) return { ok: false, code: 'unknown' };
    state.busy = userId;
    try {
      await run();
      if (disposed) return { ok: false, code: 'unknown' };
      await reload();
      onchanged();
      return { ok: true };
    } catch (error) {
      if (disposed) return { ok: false, code: 'unknown' };
      return { ok: false, code: failure(error) };
    } finally {
      if (!disposed) state.busy = null;
    }
  }

  /** Add an account; adding an existing member also succeeds (server answers 200). */
  const add = (userId: string) =>
    change(userId, () => addProjectMember(projectId, userId, csrfToken));

  /** Remove an account; the member loses access to the project at once. */
  const remove = (userId: string) =>
    change(userId, () => removeProjectMember(projectId, userId, csrfToken));

  function dispose() {
    disposed = true;
    generation++;
    state.loading = false;
    state.busy = null;
  }

  return Object.assign(state, { reload, search, add, remove, dispose });
}
