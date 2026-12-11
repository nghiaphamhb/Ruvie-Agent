<script lang="ts">
  import { onDestroy, onMount } from 'svelte';
  import { i18n } from '../../i18n/index.ts';
  import Icon from '../../shared/Icon.svelte';
  import ColumnFilterMenu from '../../shared/ColumnFilterMenu.svelte';
  import type { AdminProject, AdminProjectState } from './admin-projects-api.ts';
  import type { createAdminProjectsState } from './admin-projects-state.svelte.ts';
  import ProjectConfirmDialog from './ProjectConfirmDialog.svelte';
  import ProjectFormDialog from './ProjectFormDialog.svelte';

  /**
   * Admin → Projects: every project, archived ones included, with lifecycle actions.
   *
   * Opening a row shows the shared project page; that page re-reads the project from
   * the server, so this table never grants access by itself.
   */
  let {
    admin,
    active = true,
    onopen,
  }: {
    admin: ReturnType<typeof createAdminProjectsState>;
    active?: boolean;
    onopen: (projectId: string) => void;
  } = $props();

  type Dialog =
    { kind: 'create' } | { kind: 'edit' | 'archive' | 'purge'; project: AdminProject } | null;
  let dialog = $state<Dialog>(null);
  let notice = $state('');
  let searchText = $state('');
  let searchTimer: ReturnType<typeof setTimeout> | undefined;

  const filters: { value: AdminProjectState; label: string }[] = [
    { value: 'all', label: 'adminProjects.filter.all' },
    { value: 'active', label: 'adminProjects.filter.active' },
    { value: 'archived', label: 'adminProjects.filter.archived' },
  ];

  const dateFormatter = $derived(
    new Intl.DateTimeFormat($i18n.locale, { year: 'numeric', month: '2-digit', day: '2-digit' }),
  );

  onMount(() => {
    if (!admin.loaded && !admin.loading) void admin.reload();
  });
  onDestroy(() => clearTimeout(searchTimer));

  function search(event: Event) {
    searchText = (event.currentTarget as HTMLInputElement).value;
    clearTimeout(searchTimer);
    searchTimer = setTimeout(() => admin.setQuery(searchText.trim()), 300);
  }

  /** Apply a status from the Status column menu; unknown values are ignored. */
  function changeFilter(value: string) {
    const filter = filters.find((item) => item.value === value);
    if (filter) admin.setFilter(filter.value);
  }

  function close() {
    dialog = null;
  }

  /** Remember a short success notice for the screen reader status line. */
  function announce(key: string, name: string) {
    notice = $i18n.t(key, { name });
  }
</script>

<section class="admin-projects" aria-labelledby="admin-projects-caption">
  <div class="toolbar">
    <label class="search">
      <span class="sr-only">{$i18n.t('adminProjects.search')}</span>
      <Icon name="search" size={18} />
      <input
        type="search"
        value={searchText}
        placeholder={$i18n.t('adminProjects.search')}
        oninput={search}
      />
    </label>
    <button
      class="primary"
      type="button"
      disabled={!active || admin.busy !== null}
      onclick={() => (dialog = { kind: 'create' })}
    >
      <Icon name="plus" size={18} />
      {$i18n.t('adminProjects.createTitle')}
    </button>
  </div>

  <p class="sr-only" role="status">{notice}</p>

  {#if admin.error && !admin.items.length}
    <p class="error" role="alert">
      {$i18n.t('adminProjects.loadFailed')}
      <button type="button" onclick={() => admin.reload()}>{$i18n.t('common.retry')}</button>
    </p>
  {:else if admin.loading && !admin.loaded}
    <p role="status">{$i18n.t('adminProjects.loading')}</p>
  {:else if admin.loaded && !admin.items.length && !admin.query && admin.filter === 'all'}
    <p class="muted">{$i18n.t('adminProjects.empty')}</p>
  {:else}
    <div class="table-wrap" aria-busy={admin.loading}>
      <table>
        <caption id="admin-projects-caption" class="sr-only"
          >{$i18n.t('adminProjects.title')}</caption
        >
        <thead>
          <tr>
            <th scope="col">{$i18n.t('adminProjects.columns.name')}</th>
            <th scope="col">{$i18n.t('adminProjects.columns.code')}</th>
            <th scope="col">{$i18n.t('adminProjects.columns.members')}</th>
            <th scope="col">{$i18n.t('adminProjects.columns.documents')}</th>
            <th scope="col"
              ><ColumnFilterMenu
                label={$i18n.t('adminProjects.columns.status')}
                value={admin.filter}
                defaultValue="all"
                options={filters.map((filter) => ({
                  value: filter.value,
                  label: $i18n.t(filter.label),
                }))}
                onchange={changeFilter}
              /></th
            >
            <th scope="col">{$i18n.t('adminProjects.columns.createdAt')}</th>
            <th scope="col"
              ><span class="sr-only">{$i18n.t('adminProjects.columns.actions')}</span></th
            >
          </tr>
        </thead>
        <tbody>
          {#each admin.items as project (project.id)}
            {@const archived = project.archived_at !== null}
            {@const rowBusy = admin.busy === project.id}
            <tr class:archived>
              <td class="name">
                <button class="link" type="button" onclick={() => onopen(project.id)}
                  >{project.name}</button
                >
              </td>
              <td>{project.code}</td>
              <td>{project.member_count}</td>
              <td>{project.document_count}</td>
              <td>
                <span class="status" class:archived>
                  {$i18n.t(archived ? 'adminProjects.archived' : 'adminProjects.active')}
                </span>
              </td>
              <td>
                <time datetime={project.created_at}
                  >{dateFormatter.format(new Date(project.created_at))}</time
                >
              </td>
              <td class="actions">
                <button
                  type="button"
                  disabled={!active || admin.busy !== null}
                  aria-label={$i18n.t('adminProjects.actions.editNamed', { name: project.name })}
                  onclick={() => (dialog = { kind: 'edit', project })}
                  >{$i18n.t('adminProjects.actions.edit')}</button
                >
                {#if archived}
                  <button
                    type="button"
                    disabled={!active || admin.busy !== null}
                    aria-label={$i18n.t('adminProjects.actions.restoreNamed', {
                      name: project.name,
                    })}
                    onclick={async () => {
                      const result = await admin.restore(project.id);
                      if (result.ok) announce('adminProjects.restored', project.name);
                      else notice = $i18n.t(`adminProjects.errors.${result.code}`);
                    }}>{$i18n.t('adminProjects.actions.restore')}</button
                  >
                  <button
                    class="danger"
                    type="button"
                    disabled={!active || admin.busy !== null}
                    aria-label={$i18n.t('adminProjects.actions.purgeNamed', {
                      name: project.name,
                    })}
                    onclick={() => (dialog = { kind: 'purge', project })}
                    >{$i18n.t('adminProjects.actions.purge')}</button
                  >
                {:else}
                  <button
                    type="button"
                    disabled={!active || admin.busy !== null}
                    aria-label={$i18n.t('adminProjects.actions.archiveNamed', {
                      name: project.name,
                    })}
                    onclick={() => (dialog = { kind: 'archive', project })}
                    >{$i18n.t('adminProjects.actions.archive')}</button
                  >
                {/if}
                {#if rowBusy}<span class="sr-only" role="status"
                    >{$i18n.t('adminProjects.working')}</span
                  >{/if}
              </td>
            </tr>
          {:else}
            <!-- Keep the header, and its Status filter, so a filter with no result can be changed. -->
            <tr>
              <td class="muted no-match" colspan="7">{$i18n.t('adminProjects.noMatches')}</td>
            </tr>
          {/each}
        </tbody>
      </table>
    </div>
    {#if admin.error}
      <p class="error" role="alert">
        {$i18n.t('adminProjects.loadFailed')}
        <button type="button" onclick={() => admin.reload()}>{$i18n.t('common.retry')}</button>
      </p>
    {/if}
    {#if admin.nextCursor}
      <button
        class="more"
        type="button"
        disabled={admin.loadingMore}
        onclick={() => admin.loadMore()}>{$i18n.t('adminProjects.loadMore')}</button
      >
    {/if}
  {/if}
</section>

<ProjectFormDialog
  open={dialog?.kind === 'create' || dialog?.kind === 'edit'}
  project={dialog?.kind === 'edit' ? dialog.project : null}
  onclose={close}
  onsubmit={async (input) => {
    const current = dialog;
    const result =
      current?.kind === 'edit'
        ? await admin.update(current.project.id, {
            name: input.name,
            description: input.description,
          })
        : await admin.create(input);
    if (result.ok)
      announce(
        current?.kind === 'edit' ? 'adminProjects.saved' : 'adminProjects.created',
        input.name,
      );
    return result;
  }}
/>

<ProjectConfirmDialog
  open={dialog?.kind === 'archive'}
  title={$i18n.t('adminProjects.archiveTitle')}
  description={dialog?.kind === 'archive'
    ? $i18n.t('adminProjects.archiveDescription', { name: dialog.project.name })
    : ''}
  confirmLabel={$i18n.t('adminProjects.actions.archive')}
  onclose={close}
  onconfirm={async () => {
    if (dialog?.kind !== 'archive') return { ok: false, code: 'unknown' };
    const project = dialog.project;
    const result = await admin.archive(project.id);
    if (result.ok) announce('adminProjects.archivedNotice', project.name);
    return result;
  }}
/>

<ProjectConfirmDialog
  open={dialog?.kind === 'purge'}
  title={$i18n.t('adminProjects.purgeTitle')}
  description={dialog?.kind === 'purge'
    ? $i18n.t('adminProjects.purgeDescription', { name: dialog.project.name })
    : ''}
  confirmLabel={$i18n.t('adminProjects.actions.purge')}
  danger
  requiredText={dialog?.kind === 'purge' ? dialog.project.code : undefined}
  onclose={close}
  onconfirm={async (typed) => {
    if (dialog?.kind !== 'purge') return { ok: false, code: 'unknown' };
    const project = dialog.project;
    const result = await admin.purge(project.id, typed);
    if (result.ok) announce('adminProjects.purged', project.name);
    return result;
  }}
/>

<style>
  .admin-projects {
    display: grid;
    gap: 16px;
    box-sizing: border-box;
    /* Same horizontal inset as the admin tab bar and the Users tab. */
    padding: 24px clamp(16px, 3vw, 32px);
  }
  .toolbar {
    display: grid;
    grid-template-columns: minmax(0, 1fr) auto;
    gap: 12px;
    align-items: center;
  }
  .search {
    position: relative;
    display: flex;
    align-items: center;
  }
  .search :global(svg) {
    position: absolute;
    left: 12px;
    color: var(--muted);
  }
  input {
    width: 100%;
    min-height: 44px;
    padding: 8px 12px;
    border: 1px solid var(--border);
    border-radius: 4px;
    background: var(--surface);
    color: var(--ink);
    font: inherit;
  }
  .search input {
    padding-left: 38px;
  }
  button {
    min-height: 36px;
    padding: 6px 12px;
    border: 1px solid var(--border);
    border-radius: 8px;
    background: var(--surface);
    color: var(--ink);
    font: inherit;
  }
  button:disabled {
    opacity: 0.55;
  }
  .primary {
    display: inline-flex;
    align-items: center;
    gap: 6px;
    min-height: 44px;
    padding: 8px 16px;
    background: var(--ink);
    color: var(--surface);
  }
  .danger {
    border-color: var(--error);
    color: var(--error);
  }
  .table-wrap {
    overflow-x: auto;
  }
  table {
    width: 100%;
    border-collapse: collapse;
    text-align: left;
  }
  th,
  td {
    padding: 10px 12px;
    border-bottom: 1px solid var(--border);
    white-space: nowrap;
  }
  th {
    color: var(--muted);
    font-size: 13px;
    font-weight: 600;
  }
  td.name {
    max-width: 320px;
    overflow: hidden;
    text-overflow: ellipsis;
  }
  .link {
    min-height: 0;
    padding: 0;
    border: 0;
    background: none;
    color: var(--ink);
    font-weight: 600;
    text-align: left;
    text-decoration: underline;
    text-underline-offset: 3px;
    cursor: pointer;
  }
  tr.archived td:not(.actions) {
    color: var(--muted);
  }
  .status {
    padding: 2px 8px;
    border: 1px solid var(--border);
    border-radius: 4px;
    font-size: 12px;
  }
  .actions {
    display: flex;
    justify-content: flex-end;
    gap: 6px;
  }
  .more {
    justify-self: center;
    min-height: 44px;
  }
  .muted {
    color: var(--muted);
  }
  .error {
    color: var(--error);
  }
  .error button {
    margin-left: 8px;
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
