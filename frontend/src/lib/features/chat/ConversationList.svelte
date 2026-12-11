<script lang="ts">
  import { tick } from 'svelte';
  import { i18n } from '../../i18n/index.ts';
  import Icon from '../../shared/Icon.svelte';
  import SurfaceDialog from '../../shared/SurfaceDialog.svelte';
  import type { Conversation } from './conversation-api.ts';
  import type { ConversationListOwner } from './conversation-list-state.svelte.ts';
  let {
    state: owner,
    onselect,
    showProject = false,
  }: {
    state: ConversationListOwner;
    onselect: (id: string) => void;
    /**
     * History view layout: a bordered table-like list with Project and Updated columns.
     * The sidebar keeps the compact title-only rows because it is narrow.
     */
    showProject?: boolean;
  } = $props();
  const updatedFormatter = $derived(
    new Intl.DateTimeFormat($i18n.locale, {
      year: 'numeric',
      month: '2-digit',
      day: '2-digit',
      hour: '2-digit',
      minute: '2-digit',
    }),
  );
  /** Format an ISO time for the Updated column; an invalid value shows nothing. */
  function updated(value: string) {
    const date = new Date(value);
    return Number.isNaN(date.getTime()) ? '' : updatedFormatter.format(date);
  }
  let selected = $state<Conversation | null>(null),
    action = $state<'rename' | 'delete'>('rename'),
    title = $state(''),
    saving = $state(false),
    failed = $state(false);
  function edit(item: Conversation, kind: 'rename' | 'delete', event: MouseEvent) {
    const menu = (event.currentTarget as HTMLElement).closest('details');
    menu?.removeAttribute('open');
    menu?.querySelector<HTMLElement>('summary')?.focus();
    selected = item;
    action = kind;
    title = item.title;
    failed = false;
  }
  async function save(event: SubmitEvent) {
    event.preventDefault();
    if (
      !selected ||
      saving ||
      (action === 'rename' &&
        (Array.from(title.trim()).length < 1 || Array.from(title.trim()).length > 120))
    )
      return;
    saving = true;
    failed = false;
    const success =
      action === 'rename'
        ? await owner.rename(selected.id, title, selected.version)
        : await owner.remove(selected.id);
    saving = false;
    if (success) {
      selected = null;
      await tick();
      if (action === 'delete')
        [...document.querySelectorAll<HTMLElement>('[data-history-heading],#question')]
          .find((element) => element.getClientRects().length > 0)
          ?.focus();
    } else {
      failed = true;
      // Conflict requires a fresh displayed version before another explicit submission.
      selected = owner.conversations.find((item) => item.id === selected?.id) ?? selected;
      title = selected.title;
    }
  }
</script>

<div
  class="conversation-list"
  class:detailed={showProject}
  aria-label={$i18n.t('workspace.conversations')}
>
  {#if showProject && owner.conversations.length}
    <!-- Visual column headings; each row's cells also carry their own text. -->
    <div class="history-head" aria-hidden="true">
      <span>{$i18n.t('history.columns.title')}</span>
      <span>{$i18n.t('history.columns.project')}</span>
      <span class="updated">{$i18n.t('history.columns.updated')}</span>
      <span class="actions-space"></span>
    </div>
  {/if}
  {#if owner.listLoading}<p role="status">{$i18n.t('history.loading')}</p>{/if}
  {#if owner.listError}<p role="alert">{$i18n.t('history.error')}</p>
    <button onclick={() => owner.loadList()}>{$i18n.t('history.refresh')}</button>
  {:else if !owner.listLoading && !owner.conversations.length}<p>
      {$i18n.t('workspace.emptyConversations')}
    </p>{/if}
  {#each owner.conversations as item (item.id)}
    <div class="history-row">
      <button
        class="chat-link"
        aria-current={owner.conversationId === item.id ? 'page' : undefined}
        title={item.title}
        onclick={() => onselect(item.id)}>{item.title}</button
      >
      {#if showProject}
        <span class="project-cell">
          {#if item.project}
            <span
              class="project-label"
              class:archived={item.project.archived}
              title={item.project.archived
                ? $i18n.t('history.projectArchived', { name: item.project.name })
                : item.project.name}
              ><Icon name="projects" size={14} /><span class="project-name"
                >{item.project.name}</span
              >{#if item.project.archived}<span class="visually-hidden"
                  >{$i18n.t('history.projectArchived', { name: item.project.name })}</span
                >{/if}</span
            >
          {:else}<span class="no-project" aria-hidden="true">—</span>{/if}
        </span>
        <time class="updated" datetime={item.updated_at}>{updated(item.updated_at)}</time>
      {/if}
      <details>
        <summary aria-label={$i18n.t('history.actions', { title: item.title })}>⋯</summary>
        <div class="row-actions">
          <button onclick={(event) => edit(item, 'rename', event)}
            >{$i18n.t('history.rename')}</button
          >
          <button onclick={(event) => edit(item, 'delete', event)}
            >{$i18n.t('history.delete')}</button
          >
        </div>
      </details>
      <span class="pin-placeholder" title={$i18n.t('history.pinSoon')}>
        <button class="pin-button" type="button" disabled aria-label={$i18n.t('history.pinSoon')}>
          <svg
            width="16"
            height="16"
            viewBox="0 0 24 24"
            fill="none"
            stroke="currentColor"
            stroke-width="1.5"
            stroke-linecap="round"
            stroke-linejoin="round"
            aria-hidden="true"
          >
            <path d="m16 3 5 5-4 1-3 5v3l-2 2-7-7 2-2h3l5-3 1-4ZM9 15l-6 6" />
          </svg>
        </button>
      </span>
    </div>
  {/each}
  {#if owner.listCursor}<button
      class="more"
      disabled={owner.listLoading}
      onclick={() => owner.loadList(true)}>{$i18n.t('history.more')}</button
    >{/if}
</div>
<SurfaceDialog
  open={selected !== null}
  title={$i18n.t(action === 'rename' ? 'history.rename' : 'history.delete')}
  closeDisabled={saving}
  onclose={() => {
    selected = null;
  }}
>
  <form onsubmit={save}>
    {#if action === 'rename'}<label
        >{$i18n.t('history.title')}<input
          data-dialog-initial-focus
          bind:value={title}
          required
          maxlength="240"
          disabled={saving}
        /></label
      >
    {:else}<p>{$i18n.t('history.confirmDelete', { title: selected?.title ?? '' })}</p>{/if}
    {#if failed}<p role="alert">{$i18n.t('history.writeError')}</p>{/if}
    <div class="dialog-actions">
      <button
        type="button"
        disabled={saving}
        onclick={() => {
          selected = null;
        }}>{$i18n.t('history.cancel')}</button
      ><button
        disabled={saving ||
          (action === 'rename' && (!title.trim() || Array.from(title.trim()).length > 120))}
        >{$i18n.t(action === 'rename' ? 'history.save' : 'history.delete')}</button
      >
    </div>
  </form>
</SurfaceDialog>

<style>
  .conversation-list {
    display: grid;
    gap: 4px;
    min-width: 0;
  }
  .history-row {
    display: flex;
    align-items: center;
    min-width: 0;
    gap: 0;
    border-radius: 4px;
  }
  .history-row:hover,
  .history-row:focus-within,
  .history-row:has([aria-current='page']) {
    background: var(--soft);
  }
  .history-row > button:hover,
  .history-row summary:hover,
  .history-row > button[aria-current='page'] {
    background: transparent;
  }
  button,
  summary {
    cursor: pointer;
    color: var(--ink);
    background: transparent;
    border: 0;
    border-radius: 8px;
    padding: 10px;
    min-height: 44px;
    min-width: 44px;
  }
  button:hover,
  summary:hover,
  button[aria-current='page'] {
    background: var(--soft);
  }
  .chat-link {
    flex: 1;
    min-width: 0;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
    text-align: left;
  }
  /* History view: bordered list with Title, Project and Updated columns. */
  .detailed {
    gap: 0;
    border: 1px solid var(--border);
    border-radius: 4px;
  }
  .detailed > p {
    margin: 0;
    padding: 12px;
  }
  .history-head {
    display: flex;
    align-items: center;
    gap: 12px;
    min-height: 36px;
    padding: 0 0 0 10px;
    color: var(--muted);
    font-size: 12px;
  }
  .history-head span:first-child {
    flex: 1;
  }
  .history-head span:nth-child(2),
  .project-cell {
    flex: none;
    width: 168px;
  }
  .history-head .updated,
  time.updated {
    flex: none;
    width: 136px;
    text-align: right;
  }
  .history-head .actions-space {
    width: 68px;
  }
  .detailed .history-row {
    gap: 12px;
    min-height: 44px;
    border-top: 1px solid var(--border);
    border-radius: 0;
  }
  time.updated {
    color: var(--muted);
    font-size: 13px;
    font-variant-numeric: tabular-nums;
  }
  .project-cell {
    display: flex;
    min-width: 0;
  }
  .no-project {
    color: var(--muted);
  }
  .detailed .more {
    width: 100%;
    border-top: 1px solid var(--border);
    border-radius: 0 0 4px 4px;
    color: var(--muted);
  }
  .project-label {
    display: inline-flex;
    flex: 0 1 auto;
    min-width: 0;
    align-items: center;
    gap: 4px;
    max-width: 100%;
    padding: 2px 8px;
    border: 1px solid var(--border);
    border-radius: 4px;
    color: var(--muted);
    font-size: 12px;
  }
  .project-label.archived {
    border-style: dashed;
  }
  .project-name {
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
  .visually-hidden {
    position: absolute;
    width: 1px;
    height: 1px;
    overflow: hidden;
    clip: rect(0 0 0 0);
    white-space: nowrap;
  }
  .history-row summary,
  .history-row .pin-button {
    box-sizing: border-box;
    display: grid;
    place-items: center;
    width: 28px;
    min-width: 28px;
    padding: 4px;
  }
  .pin-placeholder {
    display: flex;
    flex: none;
  }
  .pin-button {
    display: grid;
    place-items: center;
    opacity: 0.45;
    cursor: default;
  }
  .pin-button:hover {
    background: transparent;
  }
  details {
    position: relative;
  }
  summary {
    list-style: none;
  }
  /* Size the menu to its longest label; otherwise the 44px button min-width
     collapses the grid and long labels (e.g. ru-RU) overflow into the clipped sidebar. */
  .row-actions {
    position: absolute;
    right: 0;
    z-index: 2;
    display: grid;
    width: max-content;
    padding: 4px;
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: 4px;
  }
  .row-actions button {
    white-space: nowrap;
    text-align: left;
  }
  p {
    color: var(--muted);
  }
  label {
    display: grid;
    gap: 8px;
  }
  input {
    padding: 10px;
    background: var(--surface);
    color: var(--ink);
    border: 1px solid var(--border);
    border-radius: 4px;
  }
  .dialog-actions {
    display: flex;
    justify-content: end;
    gap: 8px;
    margin-top: 16px;
  }
</style>
