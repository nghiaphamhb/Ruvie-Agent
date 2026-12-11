/**
 * Project administration API: GET/POST/PATCH /admin/projects and lifecycle actions.
 *
 * Every write sends the session's CSRF token. Errors keep only the HTTP status and an
 * allowlisted code; the server body is never shown to the user.
 */

/** Project as the admin table shows it; `archived_at` is null for an active project. */
export type AdminProject = {
  id: string;
  code: string;
  name: string;
  description: string;
  archived_at: string | null;
  member_count: number;
  document_count: number;
  created_at: string;
};

export type AdminProjectState = 'all' | 'active' | 'archived';

export type AdminProjectsQuery = {
  query?: string;
  state?: AdminProjectState;
  cursor?: string;
};

export type AdminProjectsPage = { items: AdminProject[]; next_cursor: string | null };

export type ProjectInput = { code: string; name: string; description: string };

/** Codes from the project administration contract that the UI may translate. */
export const adminProjectErrorCodes = [
  'authentication_required',
  'admin_required',
  'csrf_invalid',
  'origin_not_allowed',
  'validation_error',
  'project_not_found',
  'project_code_taken',
  'project_name_taken',
  'project_not_archived',
  'project_archived',
  'code_invalid',
  'code_immutable',
  'name_required',
  'name_too_long',
  'description_too_long',
  'confirm_code_mismatch',
  'project_update_failed',
  'service_unavailable',
  'account_not_found',
] as const;

export type AdminProjectErrorCode = (typeof adminProjectErrorCodes)[number] | 'unknown';

export class AdminProjectsApiError extends Error {
  readonly code: AdminProjectErrorCode;
  readonly status?: number;
  constructor(code: AdminProjectErrorCode, status?: number) {
    super('Project administration request failed');
    this.name = 'AdminProjectsApiError';
    this.code = code;
    this.status = status;
  }
}

/** Same limits as the server; the server still checks every value. */
export const PROJECT_CODE_PATTERN = /^[A-Za-z0-9_-]{1,100}$/;
export const MAX_PROJECT_NAME_LENGTH = 255;
export const MAX_PROJECT_DESCRIPTION_LENGTH = 1000;
export const ADMIN_PROJECTS_PAGE_SIZE = 20;

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value);
}

function isTimestamp(value: unknown): value is string {
  return typeof value === 'string' && Number.isFinite(Date.parse(value));
}

function isCount(value: unknown): value is number {
  return typeof value === 'number' && Number.isSafeInteger(value) && value >= 0;
}

/** Accept a project only when every field has the documented shape. */
export function isAdminProject(value: unknown): value is AdminProject {
  return (
    isRecord(value) &&
    typeof value.id === 'string' &&
    value.id.trim().length > 0 &&
    typeof value.code === 'string' &&
    value.code.trim().length > 0 &&
    typeof value.name === 'string' &&
    value.name.trim().length > 0 &&
    typeof value.description === 'string' &&
    (value.archived_at === null || isTimestamp(value.archived_at)) &&
    isCount(value.member_count) &&
    isCount(value.document_count) &&
    isTimestamp(value.created_at)
  );
}

async function send(path: string, init: RequestInit = {}): Promise<Response> {
  let response: Response;
  try {
    response = await fetch(path, { ...init, credentials: 'same-origin', cache: 'no-store' });
  } catch {
    throw new AdminProjectsApiError('unknown');
  }
  if (response.ok) return response;
  let code: AdminProjectErrorCode = 'unknown';
  try {
    const detail = (await response.json())?.detail;
    if (adminProjectErrorCodes.includes(detail?.code)) code = detail.code;
  } catch {
    // An unreadable error body keeps the code 'unknown'.
  }
  throw new AdminProjectsApiError(code, response.status);
}

async function readProject(response: Response): Promise<AdminProject> {
  let value: unknown;
  try {
    value = await response.json();
  } catch {
    throw new AdminProjectsApiError('unknown', response.status);
  }
  if (!isAdminProject(value)) throw new AdminProjectsApiError('unknown', response.status);
  return value;
}

function write(method: string, csrfToken: string, payload?: unknown): RequestInit {
  return {
    method,
    headers: {
      'X-CSRF-Token': csrfToken,
      ...(payload === undefined ? {} : { 'Content-Type': 'application/json' }),
    },
    body: payload === undefined ? undefined : JSON.stringify(payload),
  };
}

function projectPath(projectId: string, action = ''): string {
  return `/admin/projects/${encodeURIComponent(projectId)}${action}`;
}

/** GET /admin/projects?query=&state=&cursor=&limit=20 -> one page ordered by name. */
export async function listAdminProjects(
  query: AdminProjectsQuery = {},
): Promise<AdminProjectsPage> {
  const params = new URLSearchParams({
    state: query.state ?? 'all',
    limit: String(ADMIN_PROJECTS_PAGE_SIZE),
  });
  if (query.query?.trim()) params.set('query', query.query.trim());
  if (query.cursor) params.set('cursor', query.cursor);
  const response = await send(`/admin/projects?${params}`);
  let value: unknown;
  try {
    value = await response.json();
  } catch {
    throw new AdminProjectsApiError('unknown', response.status);
  }
  if (
    !isRecord(value) ||
    !Array.isArray(value.items) ||
    !value.items.every(isAdminProject) ||
    !(value.next_cursor === null || typeof value.next_cursor === 'string')
  )
    throw new AdminProjectsApiError('unknown', response.status);
  return { items: value.items, next_cursor: value.next_cursor };
}

/** POST /admin/projects {code, name, description} -> 201 the new project. */
export async function createProject(input: ProjectInput, csrfToken: string): Promise<AdminProject> {
  return readProject(await send('/admin/projects', write('POST', csrfToken, input)));
}

/** PATCH /admin/projects/{id} {name, description} -> the changed project; code never changes. */
export async function updateProject(
  projectId: string,
  input: Pick<ProjectInput, 'name' | 'description'>,
  csrfToken: string,
): Promise<AdminProject> {
  return readProject(await send(projectPath(projectId), write('PATCH', csrfToken, input)));
}

/** POST /admin/projects/{id}/archive -> the project; members lose access at once. */
export async function archiveProject(projectId: string, csrfToken: string): Promise<AdminProject> {
  return readProject(await send(projectPath(projectId, '/archive'), write('POST', csrfToken)));
}

/** POST /admin/projects/{id}/restore -> the project; members get access back. */
export async function restoreProject(projectId: string, csrfToken: string): Promise<AdminProject> {
  return readProject(await send(projectPath(projectId, '/restore'), write('POST', csrfToken)));
}

/**
 * POST /admin/projects/{id}/purge {confirm_code} -> 202 with no body. Cannot be undone.
 *
 * The project must be archived; `confirmCode` must equal its code exactly.
 */
export async function purgeProject(
  projectId: string,
  confirmCode: string,
  csrfToken: string,
): Promise<void> {
  await send(
    projectPath(projectId, '/purge'),
    write('POST', csrfToken, { confirm_code: confirmCode }),
  );
}

/** Project member as an administrator sees it: email and account state included. */
export type AdminProjectMember = {
  id: string;
  display_name: string;
  email: string;
  is_active: boolean;
  added_at: string;
};

/** Accept a member only when every field has the documented shape. */
export function isAdminProjectMember(value: unknown): value is AdminProjectMember {
  return (
    isRecord(value) &&
    typeof value.id === 'string' &&
    value.id.trim().length > 0 &&
    typeof value.display_name === 'string' &&
    typeof value.email === 'string' &&
    typeof value.is_active === 'boolean' &&
    isTimestamp(value.added_at)
  );
}

function memberPath(projectId: string, userId = ''): string {
  return projectPath(projectId, '/members' + (userId ? '/' + encodeURIComponent(userId) : ''));
}

/** GET /admin/projects/{id}/members -> every member ordered by display name. */
export async function listAdminProjectMembers(projectId: string): Promise<AdminProjectMember[]> {
  const response = await send(memberPath(projectId));
  let value: unknown;
  try {
    value = await response.json();
  } catch {
    throw new AdminProjectsApiError('unknown', response.status);
  }
  if (!isRecord(value) || !Array.isArray(value.items) || !value.items.every(isAdminProjectMember))
    throw new AdminProjectsApiError('unknown', response.status);
  return value.items;
}

/**
 * POST /admin/projects/{id}/members {user_id} -> the member.
 *
 * 201 adds the account; 200 means it was already a member. An archived project answers
 * 409 `project_archived`; an unknown account 404 `account_not_found`.
 */
export async function addProjectMember(
  projectId: string,
  userId: string,
  csrfToken: string,
): Promise<AdminProjectMember> {
  const response = await send(memberPath(projectId), write('POST', csrfToken, { user_id: userId }));
  let value: unknown;
  try {
    value = await response.json();
  } catch {
    throw new AdminProjectsApiError('unknown', response.status);
  }
  if (!isAdminProjectMember(value)) throw new AdminProjectsApiError('unknown', response.status);
  return value;
}

/** DELETE /admin/projects/{id}/members/{user_id} -> 204, also when it was not a member. */
export async function removeProjectMember(
  projectId: string,
  userId: string,
  csrfToken: string,
): Promise<void> {
  await send(memberPath(projectId, userId), write('DELETE', csrfToken));
}
