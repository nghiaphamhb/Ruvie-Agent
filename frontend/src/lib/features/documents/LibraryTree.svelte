<script lang="ts">
  import { i18n } from '../../i18n/index.ts';
  import Icon from '../../shared/Icon.svelte';
  import type { ProjectSummary } from '../projects/projects-api.ts';
  import type { LibrarySelection } from './documents-api.ts';

  /** Libraries to choose from. Projects come from the Projects owner; the server already filtered them. */
  let {
    projects,
    selection,
    onselect,
    projectsLoading = false,
    projectsError = false,
    onretryprojects,
  }: {
    projects: ProjectSummary[];
    selection: LibrarySelection;
    onselect: (selection: LibrarySelection) => void;
    projectsLoading?: boolean;
    projectsError?: boolean;
    onretryprojects?: () => void;
  } = $props();

  /** A project search box appears only when the list is longer than this. */
  const SEARCH_THRESHOLD = 8;

  let projectQuery = $state('');

  const visibleProjects = $derived.by(() => {
    const query = projectQuery.trim().toLocaleLowerCase();
    if (query === '') return projects;
    return projects.filter(
      (project) =>
        project.name.toLocaleLowerCase().includes(query) ||
        project.code.toLocaleLowerCase().includes(query),
    );
  });

  function isSelected(candidate: LibrarySelection): boolean {
    if (candidate.type !== selection.type) return false;
    return (
      candidate.type !== 'project' ||
      (selection.type === 'project' && candidate.projectId === selection.projectId)
    );
  }
</script>

<nav class="library-tree" aria-label={$i18n.t('documents.libraries.label')}>
  <ul class="roots">
    <li>
      <button
        type="button"
        aria-current={isSelected({ type: 'all' }) ? 'page' : undefined}
        onclick={() => onselect({ type: 'all' })}
      >
        <Icon name="documents" size={18} />
        <span class="label">{$i18n.t('documents.libraries.all')}</span>
      </button>
    </li>
    <li>
      <button
        type="button"
        aria-current={isSelected({ type: 'company' }) ? 'page' : undefined}
        onclick={() => onselect({ type: 'company' })}
      >
        <Icon name="building" size={18} />
        <span class="label">{$i18n.t('documents.libraries.company')}</span>
      </button>
    </li>
  </ul>

  {#if projects.length || projectsLoading || projectsError}
    <h2 id="library-tree-projects">{$i18n.t('documents.libraries.projects')}</h2>
    {#if projects.length > SEARCH_THRESHOLD}
      <label class="project-search">
        <span class="sr-only">{$i18n.t('documents.libraries.searchProjects')}</span>
        <input
          type="search"
          placeholder={$i18n.t('documents.libraries.searchProjects')}
          value={projectQuery}
          oninput={(event) => (projectQuery = event.currentTarget.value)}
        />
      </label>
    {/if}
    {#if projectsError}
      <p class="projects-error" role="alert">
        <span>{$i18n.t('documents.libraries.projectsError')}</span>
        {#if onretryprojects}
          <button
            type="button"
            class="text-button"
            disabled={projectsLoading}
            onclick={onretryprojects}
          >
            {$i18n.t('common.retry')}
          </button>
        {/if}
      </p>
    {/if}
    <ul class="projects" aria-labelledby="library-tree-projects" aria-busy={projectsLoading}>
      {#each visibleProjects as project (project.id)}
        {@const candidate = { type: 'project', projectId: project.id } as const}
        <li>
          <button
            type="button"
            title={project.name}
            aria-current={isSelected(candidate) ? 'page' : undefined}
            onclick={() => onselect(candidate)}
          >
            <Icon name="projects" size={18} />
            <span class="label">{project.name}</span>
            {#if project.archived}
              <span class="badge">{$i18n.t('documents.libraries.archived')}</span>
            {/if}
          </button>
        </li>
      {:else}
        {#if projectQuery.trim() && projects.length}
          <li class="none">{$i18n.t('documents.libraries.noProjects')}</li>
        {/if}
      {/each}
    </ul>
  {/if}
</nav>

<style>
  .library-tree {
    display: flex;
    flex-direction: column;
    gap: 0.5rem;
    min-height: 0;
  }
  ul {
    display: grid;
    gap: 2px;
    margin: 0;
    padding: 0;
    list-style: none;
  }
  .projects {
    /* A long project list scrolls inside the tree, not the page. */
    max-height: 60vh;
    overflow-y: auto;
  }
  h2 {
    margin: 0.75rem 0 0;
    padding-inline: 0.75rem;
    color: var(--muted);
    font-size: 12px;
    font-weight: 600;
    letter-spacing: 0.02em;
    text-transform: uppercase;
  }
  button {
    display: flex;
    align-items: center;
    gap: 0.5rem;
    width: 100%;
    min-height: 40px;
    box-sizing: border-box;
    padding: 0 0.75rem;
    border: 0;
    border-radius: 8px;
    background: transparent;
    color: var(--ink);
    font: inherit;
    font-size: 14px;
    text-align: left;
    cursor: pointer;
  }
  button :global(svg) {
    flex: none;
    color: var(--muted);
  }
  button:hover:not(:disabled) {
    background: var(--soft);
  }
  button[aria-current='page'] {
    background: var(--soft);
    font-weight: 600;
  }
  button[aria-current='page'] :global(svg) {
    color: var(--accent);
  }
  button:focus-visible,
  input:focus-visible {
    outline: 2px solid var(--focus-color);
    outline-offset: 2px;
  }
  button:disabled {
    opacity: 0.6;
    cursor: default;
  }
  .label {
    flex: 1;
    min-width: 0;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
  .badge {
    flex: none;
    padding: 0 0.375rem;
    border: 1px solid var(--border);
    border-radius: 4px;
    color: var(--muted);
    font-size: 11px;
    font-weight: 500;
  }
  .project-search input {
    width: 100%;
    min-height: 36px;
    box-sizing: border-box;
    padding: 0 0.75rem;
    border: 1px solid var(--border);
    border-radius: 4px;
    background: var(--paper);
    color: var(--ink);
    font: inherit;
    font-size: 13px;
  }
  .projects-error {
    display: flex;
    align-items: center;
    gap: 0.25rem;
    margin: 0;
    padding-left: 0.75rem;
    color: var(--error);
    font-size: 13px;
  }
  .projects-error span {
    flex: 1;
  }
  .text-button {
    width: auto;
    min-height: 32px;
    color: var(--error);
    text-decoration: underline;
  }
  .none {
    padding: 0.5rem 0.75rem;
    color: var(--muted);
    font-size: 13px;
  }
  .sr-only {
    position: absolute;
    width: 1px;
    height: 1px;
    overflow: hidden;
    clip: rect(0 0 0 0);
    white-space: nowrap;
  }
</style>
