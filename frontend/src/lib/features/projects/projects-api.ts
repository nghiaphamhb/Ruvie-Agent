/**
 * One project the user may open, from GET /projects.
 *
 * `archived` is true only for an administrator: members never receive archived projects.
 */
export type ProjectSummary = { id: string; code: string; name: string; archived: boolean };

/**
 * One project in the GET /projects list, with the counts its card shows.
 *
 * `document_count` counts only the project documents this user may read.
 */
export type ProjectListItem = ProjectSummary & {
  description: string;
  member_count: number;
  document_count: number;
};

export class ProjectsApiError extends Error {
  readonly status?: number;
  constructor(status?: number) {
    super('Project request failed');
    this.name = 'ProjectsApiError';
    this.status = status;
  }
}

function isNonEmptyString(value: unknown): value is string {
  return typeof value === 'string' && value.trim().length > 0;
}

/** Accept a project only when every field has the expected shape. */
export function isProjectSummary(value: unknown): value is ProjectSummary {
  if (typeof value !== 'object' || value === null || Array.isArray(value)) return false;
  const project = value as Record<string, unknown>;
  return (
    isNonEmptyString(project.id) &&
    isNonEmptyString(project.code) &&
    isNonEmptyString(project.name) &&
    typeof project.archived === 'boolean'
  );
}

/** Number of readable project documents in each processing state. */
export type ProjectDocumentCounts = {
  pending: number;
  running: number;
  ready: number;
  failed: number;
};

/** GET /projects/{id}: one project with its member count and document counts. */
export type ProjectOverview = ProjectSummary & {
  description: string;
  member_count: number;
  documents: ProjectDocumentCounts;
};

/** One project member; `email` is present only in an administrator's response. */
export type ProjectMember = { id: string; display_name: string; email?: string };

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value);
}

function isCount(value: unknown): value is number {
  return typeof value === 'number' && Number.isSafeInteger(value) && value >= 0;
}

/** Accept an overview only when the summary, description and every count are valid. */
export function isProjectOverview(value: unknown): value is ProjectOverview {
  if (!isProjectSummary(value)) return false;
  const project = value as Record<string, unknown>;
  const documents = project.documents;
  return (
    typeof project.description === 'string' &&
    isCount(project.member_count) &&
    isRecord(documents) &&
    isCount(documents.pending) &&
    isCount(documents.running) &&
    isCount(documents.ready) &&
    isCount(documents.failed)
  );
}

/** Accept a list item only when the summary, description and both counts are valid. */
export function isProjectListItem(value: unknown): value is ProjectListItem {
  if (!isProjectSummary(value)) return false;
  const project = value as Record<string, unknown>;
  return (
    typeof project.description === 'string' &&
    isCount(project.member_count) &&
    isCount(project.document_count)
  );
}

/** Accept a member with an id and a display name; `email`, when present, must be a string. */
export function isProjectMember(value: unknown): value is ProjectMember {
  return (
    isRecord(value) &&
    isNonEmptyString(value.id) &&
    typeof value.display_name === 'string' &&
    (value.email === undefined || typeof value.email === 'string')
  );
}

/** GET a JSON body from a project route; any failure becomes ProjectsApiError. */
async function getProjectJson(path: string, signal?: AbortSignal): Promise<unknown> {
  let response: Response;
  try {
    response = await fetch(path, { credentials: 'same-origin', cache: 'no-store', signal });
  } catch (error) {
    if (signal?.aborted) throw error;
    throw new ProjectsApiError();
  }
  if (!response.ok) throw new ProjectsApiError(response.status);
  try {
    return await response.json();
  } catch (error) {
    if (signal?.aborted) throw error;
    throw new ProjectsApiError();
  }
}

/**
 * GET /projects/{id} -> overview of one project.
 *
 * 404 (ProjectsApiError status 404) means the user cannot open the project: it does not
 * exist, is archived for a member, or the user is no longer a member.
 */
export async function getProjectOverview(
  projectId: string,
  signal?: AbortSignal,
): Promise<ProjectOverview> {
  const result = await getProjectJson(`/projects/${encodeURIComponent(projectId)}`, signal);
  if (!isProjectOverview(result) || result.id !== projectId) throw new ProjectsApiError();
  return result;
}

/** GET /projects/{id}/members -> members ordered by display name; 404 as for the overview. */
export async function listProjectMembers(
  projectId: string,
  signal?: AbortSignal,
): Promise<ProjectMember[]> {
  const result = await getProjectJson(`/projects/${encodeURIComponent(projectId)}/members`, signal);
  const items = isRecord(result) ? result.items : undefined;
  if (!Array.isArray(items) || !items.every(isProjectMember)) throw new ProjectsApiError();
  return items;
}

/**
 * GET /projects -> the projects the server lets this user open.
 *
 * Raises ProjectsApiError with the HTTP status, or without one for a network error or
 * an unexpected response body; the body is never shown to the user.
 */
export async function listProjects(): Promise<ProjectListItem[]> {
  let response: Response;
  try {
    response = await fetch('/projects', { credentials: 'same-origin', cache: 'no-store' });
  } catch {
    throw new ProjectsApiError();
  }
  if (!response.ok) throw new ProjectsApiError(response.status);
  let result: unknown;
  try {
    result = await response.json();
  } catch {
    throw new ProjectsApiError();
  }
  const items = (result as { items?: unknown } | null)?.items;
  if (!Array.isArray(items) || !items.every(isProjectListItem)) throw new ProjectsApiError();
  return items;
}
