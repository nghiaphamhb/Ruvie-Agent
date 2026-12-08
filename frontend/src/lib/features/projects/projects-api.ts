export type ProjectSummary = { id: string; code: string; name: string };

export class ProjectsApiError extends Error {
  readonly status?: number;
  constructor(status?: number) {
    super('Project request failed');
    this.name = 'ProjectsApiError';
    this.status = status;
  }
}

export async function listProjects(): Promise<ProjectSummary[]> {
  let response: Response;
  try {
    response = await fetch('/projects', { credentials: 'same-origin' });
  } catch {
    throw new ProjectsApiError();
  }
  if (!response.ok) throw new ProjectsApiError(response.status);
  const result = (await response.json()) as { items: ProjectSummary[] };
  return result.items;
}
