<script lang="ts">
  import { tick, type Snippet } from 'svelte';
  import { i18n } from '../../i18n/index.ts';
  import Icon from '../../shared/Icon.svelte';
  import SurfaceDialog from '../../shared/SurfaceDialog.svelte';
  import type { Conversation } from './conversation-api.ts';
  import type { ConversationListOwner } from './conversation-list-state.svelte.ts';
  let {
    state: owner,
    onselect,
    showProject = false,
    libraryHeader,
    filtered = false,
  }: {
    state: ConversationListOwner;
    onselect: (id: string) => void;
    /**
     * History view layout: a bordered table-like list with Library and Updated columns.
     * The sidebar keeps the compact title-only rows because it is narrow.
     */
    showProject?: boolean;
    /**
     * Library column heading, such as a filter menu. With it the heading row stays even
     * when no row matches, so the filter can be changed back.
     */
    libraryHeader?: Snippet;
    /** A filter is active: an empty list then says nothing matched, not "no history". */
    filtered?: boolean;
  } = $props();
  const showHead = $derived(showProject && (owner.conversations.length > 0 || !!libraryHeader));
  const timeOptions = { hour: '2-digit', minute: '2-digit' } as const;
  const updatedFormatter = $derived(
    new Intl.DateTimeFormat($i18n.locale, {
      year: 'numeric',
      month: '2-digit',
      day: '2-digit',
      ...timeOptions,
    }),
  );
  // This year's dates leave out the year; older ones keep it.
  const thisYearFormatter = $derived(
    new Intl.DateTimeFormat($i18n.locale, { month: '2-digit', day: '2-digit', ...timeOptions }),
  );
  const fullFormatter = $derived(
    new Intl.DateTimeFormat($i18n.locale, { dateStyle: 'full', timeStyle: 'short' }),
  );
  /** Parse an ISO time; an invalid value gives null. */
  function parsed(value: string) {
    const date = new Date(value);
    return Number.isNaN(date.getTime()) ? null : date;
  }
  /** Format an ISO time for the Updated column; an invalid value shows nothing. */
  function updated(value: string) {
    const date = parsed(value);
    if (!date) return '';
    const formatter =
      date.getFullYear() === new Date().getFullYear() ? thisYearFormatter : updatedFormatter;
    return formatter.format(date);
  }
  let selected = $state<Conversation | null>(null),
    action = $state<'rename' | 'delete'>('rename'),
    title = $state(''),
    saving = $state(false),
    failed = $state(false);
  // One shared row-actions menu. It is a `popover="auto"` in the top layer, so the sidebar
  // scroller never clips it, the browser closes it on an outside click or Escape, and
  // opening another menu closes the previous one. Scrolling or resizing also closes it,
  // because the fixed position would no longer match its trigger.
  let menu: HTMLDivElement;
  let menuItem = $state<Conversation | null>(null);
  let menuTrigger: HTMLButtonElement | null = null;
  let menuPosition = $state({ left: 0, top: 0 });
  // A click on the open menu's trigger first light-dismisses it on pointerdown; this
  // remembers that close so the click does not open the same menu again.
  let lastClosed = { id: '', time: 0 };

  async function toggleMenu(item: Conversation, event: MouseEvent) {
    const trigger = event.currentTarget as HTMLButtonElement;
    const wasOpen =
      menuItem?.id === item.id ||
      (lastClosed.id === item.id && performance.now() - lastClosed.time < 400);
    if (menu.matches(':popover-open')) menu.hidePopover();
    if (wasOpen) {
      lastClosed = { id: '', time: 0 };
      return;
    }
    menuItem = item;
    menuTrigger = trigger;
    const rect = trigger.getBoundingClientRect();
    menuPosition = { left: rect.left, top: rect.bottom + 4 };
    menu.showPopover();
    await tick();
    // Open below and to the right of the trigger (its left edges aligned), so the menu
    // never covers the row titles; flip above it only near the window bottom.
    const below = rect.bottom + 4 + menu.offsetHeight <= innerHeight - 8;
    menuPosition = {
      left: Math.max(8, Math.min(rect.left, innerWidth - menu.offsetWidth - 8)),
      top: below ? rect.bottom + 4 : Math.max(8, rect.top - 4 - menu.offsetHeight),
    };
    menu.querySelector<HTMLButtonElement>('button')?.focus();
  }

  function closeMenu() {
    if (menu?.matches(':popover-open')) menu.hidePopover();
  }

  $effect(() => {
    if (!menuItem) return;
    // Capture scrolls of any scroller (the sidebar list, the page), not only the window.
    const close = (event: Event) => {
      if (event.target instanceof Node && menu.contains(event.target)) return;
      closeMenu();
    };
    addEventListener('scroll', close, true);
    addEventListener('resize', close);
    return () => {
      removeEventListener('scroll', close, true);
      removeEventListener('resize', close);
    };
  });

  /** Arrow, Home and End keys move between menu items; Tab closes the menu. */
  function menuKey(event: KeyboardEvent) {
    const buttons = [...menu.querySelectorAll<HTMLButtonElement>('button')];
    const index = buttons.indexOf(document.activeElement as HTMLButtonElement);
    if (['ArrowDown', 'ArrowUp', 'Home', 'End'].includes(event.key)) {
      event.preventDefault();
      buttons[
        event.key === 'Home'
          ? 0
          : event.key === 'End'
            ? buttons.length - 1
            : (index + (event.key === 'ArrowDown' ? 1 : -1) + buttons.length) % buttons.length
      ]?.focus();
    } else if (event.key === 'Tab') closeMenu();
  }

  function edit(kind: 'rename' | 'delete') {
    const item = menuItem;
    closeMenu();
    // The dialog returns focus to the element focused before it opened: the trigger.
    menuTrigger?.focus();
    if (!item) return;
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
  {#if showHead}
    <!-- Visual column headings; each row's cells also carry their own text. Only the
         library filter, when given, is a control. -->
    <div class="history-head">
      <span aria-hidden="true">{$i18n.t('history.columns.title')}</span>
      <span class="library-head"
        >{#if libraryHeader}{@render libraryHeader()}{:else}<span aria-hidden="true"
            >{$i18n.t('history.columns.project')}</span
          >{/if}</span
      >
      <span class="updated" aria-hidden="true">{$i18n.t('history.columns.updated')}</span>
      <span class="actions-space"></span>
    </div>
  {/if}
  {#if owner.listLoading}<p role="status">{$i18n.t('history.loading')}</p>{/if}
  {#if owner.listError}<p role="alert">{$i18n.t('history.error')}</p>
    <button onclick={() => owner.loadList()}>{$i18n.t('history.refresh')}</button>
  {:else if !owner.listLoading && !owner.conversations.length}<p>
      {$i18n.t(filtered ? 'history.emptyFiltered' : 'workspace.emptyConversations')}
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
          {:else if item.general}<span
              class="project-label company"
              title={$i18n.t('history.companyLibrary')}
              ><Icon name="building" size={14} /><span class="project-name"
                >{$i18n.t('history.company')}</span
              ></span
            >
          {:else}<!-- A project conversation whose project the owner can no longer open. --><span
              class="no-project"
              aria-hidden="true">—</span
            >{/if}
        </span>
        <time
          class="updated"
          datetime={item.updated_at}
          title={parsed(item.updated_at) ? fullFormatter.format(parsed(item.updated_at)!) : ''}
          >{updated(item.updated_at)}</time
        >
      {/if}
      <button
        class="menu-trigger"
        type="button"
        aria-haspopup="menu"
        aria-expanded={menuItem?.id === item.id}
        aria-label={$i18n.t('history.actions', { title: item.title })}
        onclick={(event) => void toggleMenu(item, event)}>⋯</button
      >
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
  <div
    bind:this={menu}
    popover="auto"
    role="menu"
    tabindex="-1"
    class="row-actions"
    aria-label={menuItem ? $i18n.t('history.actions', { title: menuItem.title }) : undefined}
    style:left={`${menuPosition.left}px`}
    style:top={`${menuPosition.top}px`}
    onkeydown={menuKey}
    ontoggle={(event) => {
      if (event.newState === 'closed') {
        lastClosed = { id: menuItem?.id ?? '', time: performance.now() };
        menuItem = null;
        // Escape or a click on the trigger: keep focus on the trigger, not the body.
        if (document.activeElement === document.body) menuTrigger?.focus();
      }
    }}
  >
    <button type="button" role="menuitem" onclick={() => edit('rename')}
      >{$i18n.t('history.rename')}</button
    >
    <button type="button" role="menuitem" onclick={() => edit('delete')}
      >{$i18n.t('history.delete')}</button
    >
  </div>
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
    width: 128px;
    text-align: right;
  }
  .history-head .actions-space {
    width: 68px;
  }
  .library-head {
    display: flex;
    min-width: 0;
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
  .history-row .menu-trigger,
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
  .history-row .menu-trigger[aria-expanded='true'] {
    background: var(--border);
  }
  /* Top-layer popover placed next to its trigger; sized to its longest label (ru-RU). */
  .row-actions {
    position: fixed;
    inset: auto;
    margin: 0;
    gap: 2px;
    width: max-content;
    padding: 4px;
    background: var(--surface);
    color: var(--ink);
    border: 1px solid var(--border);
    border-radius: 4px;
    box-shadow: 0 8px 24px #0004;
  }
  /* Only while open: a plain `display` would override the browser's hidden popover rule. */
  .row-actions:popover-open {
    display: grid;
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
