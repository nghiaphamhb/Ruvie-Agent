import {
  DocumentsApiError,
  listLibraryDocuments,
  type LibraryDocument,
} from '../documents/documents-api.ts';
import {
  getProjectOverview,
  listProjectMembers,
  ProjectsApiError,
  type ProjectMember,
  type ProjectOverview,
} from './projects-api.ts';

/** How many recent documents the Overview tab lists. */
export const LATEST_DOCUMENTS_LIMIT = 5;

/** True when the server says this user cannot open the project (404). */
export function isProjectUnavailableError(error: unknown): boolean {
  if (error instanceof ProjectsApiError) return error.status === 404;
  return (
    error instanceof DocumentsApiError && error.status === 404 && error.code === 'project_not_found'
  );
}

function isExpiredError(error: unknown): boolean {
  return (
    (error instanceof ProjectsApiError || error instanceof DocumentsApiError) &&
    error.status === 401
  );
}

/**
 * Own the data of one project page: overview, members and the latest documents.
 *
 * The page loads all three together. The server decides access: a 404 from any of them
 * means the project is gone for this user (archived, member removed, or purged).
 *
 * Args:
 *   projectId: Project to show. Taken from the URL; the server still checks access.
 *   onexpired: Called once on 401; the state is disposed first.
 *   onunavailable: Called once on 404; the state is disposed first.
 */
export function createProjectPageState({
  projectId,
  onexpired,
  onunavailable,
}: {
  projectId: string;
  onexpired: () => void;
  onunavailable: () => void;
}) {
  const state = $state({
    projectId,
    overview: null as ProjectOverview | null,
    members: [] as ProjectMember[],
    latest: [] as LibraryDocument[],
    loading: false,
    loaded: false,
    // Any other failure keeps the page open with a retry button.
    error: null as 'load_failed' | null,
  });
  let disposed = false;
  // Aborting the previous request makes a late answer unable to overwrite a newer one.
  let controller: AbortController | null = null;

  async function reload() {
    if (disposed) return;
    controller?.abort();
    const request = new AbortController();
    controller = request;
    state.loading = true;
    state.error = null;
    try {
      const [overview, members, latest] = await Promise.all([
        getProjectOverview(projectId, request.signal),
        listProjectMembers(projectId, request.signal),
        listLibraryDocuments(
          { type: 'project', projectId },
          { limit: LATEST_DOCUMENTS_LIMIT },
          request.signal,
        ),
      ]);
      if (disposed || controller !== request) return;
      state.overview = overview;
      state.members = members;
      state.latest = latest.items;
      state.loaded = true;
    } catch (error) {
      if (disposed || controller !== request) return;
      if (isExpiredError(error)) {
        dispose();
        onexpired();
      } else if (isProjectUnavailableError(error)) {
        dispose();
        onunavailable();
      } else {
        state.error = 'load_failed';
      }
    } finally {
      if (!disposed && controller === request) {
        state.loading = false;
        controller = null;
      }
    }
  }

  function dispose() {
    disposed = true;
    controller?.abort();
    controller = null;
    state.loading = false;
  }

  return Object.assign(state, { reload, dispose });
}
