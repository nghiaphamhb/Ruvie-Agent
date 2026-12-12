import { message } from '../../i18n/messages.ts';
import { listProjects, ProjectsApiError, type ProjectListItem } from './projects-api.ts';

/** Own the project collection for one authenticated workspace. */
export function createProjectsState({ onexpired }: { onexpired: () => void }) {
  const state = $state({
    projects: [] as ProjectListItem[],
    loading: false,
    error: null as ReturnType<typeof message> | null,
  });
  let disposed = false;
  async function reload() {
    if (disposed || state.loading) return;
    state.loading = true;
    state.error = null;
    try {
      const projects = await listProjects();
      if (!disposed) state.projects = projects;
    } catch (error) {
      if (!disposed) {
        if (error instanceof ProjectsApiError && error.status === 401) onexpired();
        else
          state.error = message(
            error instanceof ProjectsApiError && error.status === 404
              ? 'upload.errors.notFound'
              : 'upload.errors.projects',
          );
      }
    } finally {
      if (!disposed) state.loading = false;
    }
  }
  function dispose() {
    disposed = true;
    state.projects = [];
    state.loading = false;
    state.error = null;
  }
  return Object.assign(state, { reload, dispose });
}
