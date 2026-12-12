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

  /** Up to two letters for a project's mark: the first letters of its first two words. */
  function initials(name: string) {
    const words = name.trim().split(/\s+/).filter(Boolean);
    const letters =
      words.length > 1
        ? [Array.from(words[0])[0], Array.from(words[1])[0]]
        : Array.from(words[0] ?? '?').slice(0, 2);
    return letters.join('').toLocaleUpperCase($i18n.locale);
  }

  // Visible tooltip for the icon-only row actions (same look as the Users tab).
  let tooltip = $state<{ text: string; left: number; top: number } | null>(null);
  function showTooltip(event: MouseEvent | FocusEvent, text: string) {
    const bounds = (event.currentTarget as HTMLElement).getBoundingClientRect();
    tooltip = {
      text,
      left: Math.min(innerWidth - 140, Math.max(140, bounds.left + bounds.width / 2)),
      top: bounds.top - 8,
    };
  }
  function hideTooltip() {
    tooltip = null;
  }

  /** Remember a short success notice for the screen reader status line. */
  function announce(key: string, name: string) {
    notice = $i18n.t(key, { name });
  }
</script>

<!-- Icon-only row action: the accessible name includes the project; the tooltip shows the action. -->
{#snippet iconAction(
  icon: string,
  labelKey: string,
  namedKey: string,
  name: string,
  tone: '' | 'restore' | 'danger',
  onclick: () => void,
)}
  <button
    class="icon-action {tone}"
    type="button"
    disabled={!active || admin.busy !== null}
    aria-label={$i18n.t(namedKey, { name })}
    onmouseenter={(event) => showTooltip(event, $i18n.t(labelKey))}
    onmouseleave={hideTooltip}
    onfocus={(event) => showTooltip(event, $i18n.t(labelKey))}
    onblur={hideTooltip}
    onclick={() => {
      hideTooltip();
      onclick();
    }}><Icon name={icon} size={18} /></button
  >
{/snippet}

<svelte:window
  onkeydown={(event) => {
    if (event.key === 'Escape') hideTooltip();
  }}
  onscroll={hideTooltip}
  onresize={hideTooltip}
/>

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
              <!-- Name cell: square initials mark, name link, one-line description below. -->
              <td class="name"
                ><span class="project-cell"
                  ><span class="mark" aria-hidden="true">{initials(project.name)}</span><span
                    class="project-text"
                    ><button
                      class="link"
                      type="button"
                      title={project.name}
                      onclick={() => onopen(project.id)}>{project.name}</button
                    ><span
                      class="description"
                      class:none={!project.description.trim()}
                      title={project.description.trim() || undefined}
                      >{project.description.trim() || $i18n.t('projects.list.noDescription')}</span
                    ></span
                  ></span
                ></td
              >
              <td><span class="code">{project.code}</span></td>
              <td
                ><span class="with-icon"><Icon name="users" size={16} />{project.member_count}</span
                ></td
              >
              <td
                ><span class="with-icon"
                  ><Icon name="documents" size={16} />{project.document_count}</span
                ></td
              >
              <td
                ><span class="with-icon status" class:archived
                  ><Icon name={archived ? 'archive' : 'circle-check'} size={16} />{$i18n.t(
                    archived ? 'adminProjects.archived' : 'adminProjects.active',
                  )}</span
                ></td
              >
              <td>
                <time datetime={project.created_at}
                  >{dateFormatter.format(new Date(project.created_at))}</time
                >
              </td>
              <td
                ><span class="actions"
                  >{@render iconAction(
                    'pencil',
                    'adminProjects.actions.edit',
                    'adminProjects.actions.editNamed',
                    project.name,
                    '',
                    () => (dialog = { kind: 'edit', project }),
                  )}{#if archived}{@render iconAction(
                      'archive-restore',
                      'adminProjects.actions.restore',
                      'adminProjects.actions.restoreNamed',
                      project.name,
                      'restore',
                      async () => {
                        const result = await admin.restore(project.id);
                        if (result.ok) announce('adminProjects.restored', project.name);
                        else notice = $i18n.t(`adminProjects.errors.${result.code}`);
                      },
                    )}{@render iconAction(
                      'trash',
                      'adminProjects.actions.purge',
                      'adminProjects.actions.purgeNamed',
                      project.name,
                      'danger',
                      () => (dialog = { kind: 'purge', project }),
                    )}{:else}{@render iconAction(
                      'archive',
                      'adminProjects.actions.archive',
                      'adminProjects.actions.archiveNamed',
                      project.name,
                      '',
                      () => (dialog = { kind: 'archive', project }),
                    )}{/if}{#if rowBusy}<span class="sr-only" role="status"
                      >{$i18n.t('adminProjects.working')}</span
                    >{/if}</span
                ></td
              >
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

{#if tooltip}
  <div
    role="tooltip"
    class="action-tooltip"
    style:left={`${tooltip.left}px`}
    style:top={`${tooltip.top}px`}
  >
    {tooltip.text}
  </div>
{/if}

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
  /* The table sits in a bordered frame, like the Users tab. */
  .table-wrap {
    overflow-x: auto;
    border: 1px solid var(--border);
    border-radius: 4px;
  }
  tbody tr:last-child td {
    border-bottom: 0;
  }
  :is(th, td):first-child {
    padding-left: 16px;
  }
  :is(th, td):last-child {
    padding-right: 12px;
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
    max-width: 360px;
  }
  .project-cell {
    display: flex;
    align-items: center;
    gap: 10px;
    min-width: 0;
  }
  .mark {
    display: grid;
    flex: none;
    place-items: center;
    width: 32px;
    height: 32px;
    border-radius: 4px;
    background: var(--soft);
    color: var(--muted);
    font-size: 12px;
    font-weight: 600;
  }
  .project-text {
    display: grid;
    min-width: 0;
  }
  .project-text > * {
    overflow: hidden;
    text-overflow: ellipsis;
  }
  .description {
    color: var(--muted);
    font-size: 13px;
  }
  .description.none {
    font-style: italic;
  }
  .code {
    padding: 2px 6px;
    border: 1px solid var(--border);
    border-radius: 4px;
    font-family: ui-monospace, SFMono-Regular, Consolas, monospace;
    font-size: 12px;
  }
  .with-icon {
    display: inline-flex;
    align-items: center;
    gap: 6px;
  }
  .with-icon :global(svg) {
    flex: none;
    color: var(--muted);
  }
  .status:not(.archived),
  .status:not(.archived) :global(svg) {
    color: #15803d;
  }
  :global([data-theme='dark']) .status:not(.archived),
  :global([data-theme='dark']) .status:not(.archived) :global(svg) {
    color: #86efac;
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
  tr.archived td,
  tr.archived .link {
    color: var(--muted);
  }
  .actions {
    display: flex;
    justify-content: flex-end;
    gap: 4px;
  }
  /* Square icon buttons, the same size as the Users tab row actions. */
  .icon-action {
    display: inline-grid;
    place-items: center;
    width: 40px;
    height: 40px;
    min-height: 40px;
    padding: 0;
    color: var(--ink);
  }
  .icon-action.restore {
    color: #15803d;
  }
  .icon-action.danger {
    color: #b91c1c;
  }
  :global([data-theme='dark']) .icon-action.restore {
    color: #86efac;
  }
  :global([data-theme='dark']) .icon-action.danger {
    color: #fda4af;
  }
  .action-tooltip {
    position: fixed;
    z-index: 1000;
    transform: translate(-50%, -100%);
    max-width: min(260px, calc(100vw - 24px));
    padding: 8px 12px;
    border-radius: 4px;
    background: #172b3a;
    color: #fff;
    font-size: 13px;
    line-height: 1.4;
    pointer-events: none;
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
