<script lang="ts">
  import { i18n } from '../../i18n/index.ts';
  import type { UiMessage } from '../../i18n/messages.ts';
  import Icon from '../../shared/Icon.svelte';
  import type { ProjectListItem } from './projects-api.ts';
  let {
    projects,
    loading,
    error,
    onreload,
    onselect,
  }: {
    projects: ProjectListItem[];
    loading: boolean;
    error: UiMessage | null;
    onreload: () => void;
    onselect: (id: string) => void;
  } = $props();

  let query = $state('');
  const filtered = $derived.by(() => {
    const needle = query.trim().toLocaleLowerCase();
    if (!needle) return projects;
    return projects.filter(
      (project) =>
        project.name.toLocaleLowerCase().includes(needle) ||
        project.code.toLocaleLowerCase().includes(needle),
    );
  });

  /** Two-letter mark from the first letters of the first two words of a name. */
  function initials(name: string): string {
    const words = name.trim().split(/\s+/).filter(Boolean);
    const letters = words.length > 1 ? words[0][0] + words[1][0] : (words[0] ?? '').slice(0, 2);
    return letters.toLocaleUpperCase();
  }
</script>

<section class="projects-page" aria-labelledby="projects-heading">
  <header>
    <div class="title">
      <h1 id="projects-heading" data-view-heading tabindex="-1">{$i18n.t('workspace.projects')}</h1>
      {#if !loading && !error && projects.length}
        <p class="count">{$i18n.t('projects.list.count', { count: projects.length })}</p>
      {/if}
    </div>
    <div class="tools">
      {#if projects.length}
        <label class="search">
          <span class="search-icon"><Icon name="search" size={16} /></span>
          <input
            type="search"
            bind:value={query}
            placeholder={$i18n.t('projects.list.search')}
            aria-label={$i18n.t('projects.list.search')}
          />
        </label>
      {/if}
      <button
        class="icon-button"
        type="button"
        disabled={loading}
        onclick={onreload}
        aria-label={$i18n.t('common.reload')}
        title={$i18n.t('common.reload')}><Icon name="retry" size={18} /></button
      >
    </div>
  </header>
  {#if loading}<p class="state" role="status">{$i18n.t('upload.loadingProjects')}</p>
  {:else if error}<p class="state" role="alert">
      {$i18n.message(error)}
      <button type="button" onclick={onreload}>{$i18n.t('common.retry')}</button>
    </p>
  {:else if !projects.length}<p class="state">{$i18n.t('upload.empty')}</p>
  {:else if !filtered.length}<p class="state" role="status">{$i18n.t('projects.list.noMatch')}</p>
  {:else}
    <ul>
      {#each filtered as project (project.id)}
        <li>
          <button
            class="project-card"
            class:archived={project.archived}
            type="button"
            onclick={() => onselect(project.id)}
          >
            <span class="card-head">
              <span class="mark" aria-hidden="true">{initials(project.name)}</span>
              <span class="identity">
                <strong>{project.name}</strong>
                <span class="badges">
                  <span class="badge code">{project.code}</span>
                  {#if project.archived}<span class="badge"
                      >{$i18n.t('projects.list.archived')}</span
                    >{/if}
                </span>
              </span>
            </span>
            <span class="description" class:empty={!project.description}
              >{project.description || $i18n.t('projects.list.noDescription')}</span
            >
            <span class="meta">
              <span>{$i18n.t('projects.list.members', { count: project.member_count })}</span>
              <span>{$i18n.t('projects.list.documents', { count: project.document_count })}</span>
            </span>
          </button>
        </li>
      {/each}
    </ul>
  {/if}
</section>

<style>
  section {
    max-width: 1080px;
    margin: 0 auto;
    padding: 24px;
  }
  header {
    display: flex;
    align-items: flex-end;
    justify-content: space-between;
    gap: 16px;
  }
  h1 {
    margin: 0;
    font-size: 24px;
  }
  .count {
    margin: 4px 0 0;
    font-size: 14px;
  }
  p {
    line-height: 1.6;
    color: var(--muted);
  }
  .state {
    margin: 24px 0;
  }
  [role='alert'] {
    color: var(--error);
  }
  .tools {
    display: flex;
    align-items: center;
    gap: 8px;
  }
  .search {
    position: relative;
    display: flex;
    align-items: center;
  }
  .search-icon {
    position: absolute;
    left: 10px;
    display: flex;
    color: var(--muted);
    pointer-events: none;
  }
  .search input {
    width: 260px;
    height: 40px;
    padding: 0 12px 0 34px;
    border: 1px solid var(--border);
    border-radius: 4px;
    background: var(--surface);
    color: var(--ink);
    font: inherit;
    font-size: 14px;
  }
  button {
    min-height: 40px;
    padding: 8px 16px;
    border: 1px solid var(--border);
    border-radius: 8px;
    background: var(--surface);
    color: var(--ink);
  }
  .icon-button {
    display: flex;
    align-items: center;
    justify-content: center;
    width: 40px;
    padding: 0;
  }
  .icon-button:hover:not(:disabled) {
    background: var(--soft);
  }
  ul {
    list-style: none;
    display: grid;
    grid-template-columns: repeat(auto-fill, minmax(280px, 1fr));
    gap: 16px;
    padding: 0;
    margin: 24px 0;
  }
  li {
    min-width: 0;
  }
  .project-card {
    display: flex;
    flex-direction: column;
    align-items: stretch;
    gap: 12px;
    width: 100%;
    height: 100%;
    padding: 16px;
    border-radius: 4px;
    text-align: left;
    overflow-wrap: anywhere;
  }
  .project-card:hover {
    background: var(--soft);
  }
  .card-head {
    display: flex;
    align-items: center;
    gap: 12px;
  }
  .mark {
    display: flex;
    flex-shrink: 0;
    align-items: center;
    justify-content: center;
    width: 40px;
    height: 40px;
    border-radius: 4px;
    background: var(--soft);
    font-size: 14px;
    font-weight: 600;
  }
  .project-card:hover .mark {
    background: var(--surface);
  }
  .identity {
    display: flex;
    flex-direction: column;
    gap: 4px;
    min-width: 0;
  }
  .badges {
    display: flex;
    flex-wrap: wrap;
    gap: 6px;
  }
  .badge {
    padding: 1px 6px;
    border: 1px solid var(--border);
    border-radius: 4px;
    color: var(--muted);
    font-size: 12px;
  }
  .badge.code {
    font-family: ui-monospace, SFMono-Regular, Consolas, monospace;
  }
  .description {
    display: -webkit-box;
    -webkit-box-orient: vertical;
    -webkit-line-clamp: 2;
    line-clamp: 2;
    overflow: hidden;
    color: var(--muted);
    font-size: 14px;
    line-height: 1.5;
  }
  .description.empty {
    font-style: italic;
    opacity: 0.8;
  }
  .meta {
    display: flex;
    gap: 16px;
    margin-top: auto;
    color: var(--muted);
    font-size: 13px;
  }
  .archived strong,
  .archived .mark {
    color: var(--muted);
  }
</style>
