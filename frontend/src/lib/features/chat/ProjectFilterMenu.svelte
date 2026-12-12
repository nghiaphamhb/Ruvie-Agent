<script lang="ts">
  import { tick } from 'svelte';
  import { i18n } from '../../i18n/index.ts';
  import Icon from '../../shared/Icon.svelte';
  import type { ConversationLibraryFilter } from './conversation-list-state.svelte.ts';

  /**
   * Library column-header filter of the History view.
   *
   * Same pattern as the Users table column filter: the column heading is the trigger and
   * opens a popover menu of `menuitemradio` options, the checked one marked with ✓.
   * Options: every library, general conversations (company library), then each project.
   * `projects` comes from the Projects owner; the list owner sends the choice to the server.
   */
  let {
    projects,
    selected,
    onchange,
  }: {
    /** `code` is shown next to the name when known (Projects summaries carry it). */
    projects: { id: string; name: string; archived: boolean; code?: string }[];
    selected: ConversationLibraryFilter;
    onchange: (filter: ConversationLibraryFilter) => void;
  } = $props();

  let menu: HTMLDivElement;
  let trigger: HTMLButtonElement;
  let menuOpen = $state(false);
  let position = $state({ left: 0, top: 0 });
  // Name of the last chosen project, kept in case it later leaves `projects`.
  let chosenName = $state('');

  const selectedProjectId = $derived(selected.type === 'project' ? selected.projectId : null);

  /** Name of the choice, used in the accessible label; "All" when nothing is filtered. */
  const selectedName = $derived.by(() => {
    if (selected.type === 'all') return $i18n.t('history.filter.all');
    if (selected.type === 'company') return $i18n.t('documents.libraries.company');
    return projects.find((project) => project.id === selectedProjectId)?.name ?? chosenName;
  });

  /** The heading shows the column name until a filter is chosen, then the choice. */
  const heading = $derived(
    selected.type === 'all' ? $i18n.t('history.columns.project') : selectedName,
  );

  async function toggleMenu() {
    if (menuOpen) {
      menu.hidePopover();
      return;
    }
    const rect = trigger.getBoundingClientRect();
    position = { left: rect.left, top: rect.bottom + 4 };
    menu.showPopover();
    await tick();
    // Start at the heading, but keep the menu inside the window.
    position = {
      left: Math.max(8, Math.min(rect.left, innerWidth - menu.offsetWidth - 8)),
      top: rect.bottom + 4,
    };
    menu.querySelector<HTMLButtonElement>('[aria-checked="true"]')?.focus();
  }

  function isSelected(filter: ConversationLibraryFilter) {
    if (filter.type !== selected.type) return false;
    return filter.type !== 'project' || filter.projectId === selectedProjectId;
  }

  function choose(filter: ConversationLibraryFilter, name = '') {
    menu.hidePopover();
    trigger.focus();
    chosenName = name;
    if (!isSelected(filter)) onchange(filter);
  }

  /** Arrow, Home and End keys move between options; Escape closes the menu. */
  function menuKey(event: KeyboardEvent) {
    const buttons = [...menu.querySelectorAll<HTMLButtonElement>('button')];
    const index = buttons.indexOf(document.activeElement as HTMLButtonElement);
    if (event.key === 'Escape') {
      event.preventDefault();
      menu.hidePopover();
      trigger.focus();
    } else if (['ArrowDown', 'ArrowUp', 'Home', 'End'].includes(event.key)) {
      event.preventDefault();
      buttons[
        event.key === 'Home'
          ? 0
          : event.key === 'End'
            ? buttons.length - 1
            : (index + (event.key === 'ArrowDown' ? 1 : -1) + buttons.length) % buttons.length
      ]?.focus();
    } else if (event.key === 'Tab') menu.hidePopover();
  }
</script>

<button
  bind:this={trigger}
  class="column-filter"
  class:active={selected.type !== 'all'}
  type="button"
  aria-haspopup="menu"
  aria-expanded={menuOpen}
  aria-label={$i18n.t('history.filter.label', { name: selectedName })}
  onclick={() => void toggleMenu()}
  onkeydown={(event) => {
    if (event.key === 'ArrowDown' && !menuOpen) {
      event.preventDefault();
      void toggleMenu();
    }
  }}
  ><span class="value">{heading}</span><svg viewBox="0 0 16 16" aria-hidden="true"
    ><path d="m4 6 4 4 4-4" fill="none" stroke="currentColor" stroke-width="1.5" /></svg
  ></button
>

<div
  bind:this={menu}
  popover="auto"
  role="menu"
  tabindex="-1"
  class="filter-menu"
  aria-label={$i18n.t('history.filter.menu')}
  style:left={`${position.left}px`}
  style:top={`${position.top}px`}
  ontoggle={(event) => (menuOpen = event.newState === 'open')}
  onkeydown={menuKey}
>
  <button
    type="button"
    role="menuitemradio"
    aria-checked={selected.type === 'all'}
    onclick={() => choose({ type: 'all' })}
    ><span class="name">{$i18n.t('history.filter.all')}</span><span aria-hidden="true"
      >{selected.type === 'all' ? '✓' : ''}</span
    ></button
  >
  <button
    type="button"
    role="menuitemradio"
    aria-checked={selected.type === 'company'}
    onclick={() => choose({ type: 'company' })}
    ><span class="name"
      ><Icon name="building" size={16} />{$i18n.t('documents.libraries.company')}</span
    ><span aria-hidden="true">{selected.type === 'company' ? '✓' : ''}</span></button
  >
  {#if projects.length}
    <p class="group" aria-hidden="true">{$i18n.t('documents.libraries.projects')}</p>
  {/if}
  {#each projects as project (project.id)}<button
      type="button"
      role="menuitemradio"
      aria-checked={selectedProjectId === project.id}
      onclick={() => choose({ type: 'project', projectId: project.id }, project.name)}
      ><span class="name"
        ><Icon name="projects" size={16} /><span class="label"
          >{project.name}{#if project.code}<span class="muted">
              · {project.code}</span
            >{/if}{#if project.archived}<span class="muted">
              · {$i18n.t('documents.libraries.archived')}</span
            >{/if}</span
        ></span
      ><span aria-hidden="true">{selectedProjectId === project.id ? '✓' : ''}</span></button
    >{/each}
</div>

<style>
  /* A plain column heading with a chevron, like the Users table column filters. */
  .column-filter {
    display: inline-flex;
    align-items: center;
    gap: 5px;
    max-width: 100%;
    min-height: 0;
    padding: 0;
    border: 0;
    border-radius: 8px;
    background: transparent;
    color: var(--muted);
    font: inherit;
    font-weight: 600;
    cursor: pointer;
  }
  .column-filter.active {
    color: var(--ink);
  }
  .column-filter:focus-visible {
    outline: 2px solid var(--ink);
    outline-offset: 3px;
  }
  .value {
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
  .column-filter svg {
    flex: none;
    width: 14px;
    height: 14px;
  }
  .filter-menu {
    position: fixed;
    inset: auto;
    margin: 0;
    padding: 4px;
    min-width: 240px;
    max-width: 320px;
    max-height: 360px;
    overflow-y: auto;
    border: 1px solid color-mix(in srgb, var(--muted) 75%, var(--border));
    border-radius: 4px;
    background: var(--surface);
    color: var(--ink);
    box-shadow: 0 8px 24px #0004;
    font-size: 14px;
    font-weight: 400;
  }
  .filter-menu button {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 16px;
    width: 100%;
    min-height: 40px;
    padding: 8px 10px;
    border: 0;
    border-radius: 8px;
    background: transparent;
    color: var(--ink);
    font: inherit;
    text-align: left;
    cursor: pointer;
  }
  .filter-menu button:hover,
  .filter-menu button:focus-visible,
  .filter-menu button[aria-checked='true'] {
    background: var(--soft);
  }
  .name {
    display: flex;
    align-items: center;
    gap: 8px;
    min-width: 0;
  }
  .name :global(svg) {
    flex: none;
    color: var(--muted);
  }
  .label {
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
  .group {
    margin: 0;
    padding: 8px 10px 4px;
    color: var(--muted);
    font-size: 12px;
  }
  .muted {
    color: var(--muted);
  }
</style>
