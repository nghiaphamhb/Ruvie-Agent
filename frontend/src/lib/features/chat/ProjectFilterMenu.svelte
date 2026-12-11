<script lang="ts">
  import { tick } from 'svelte';
  import { i18n } from '../../i18n/index.ts';

  /**
   * "Project: All ▾" filter for the History view.
   *
   * Same pattern as the Users table column filter: a trigger button opens a popover
   * menu of `menuitemradio` options, the checked one marked with ✓. `projects` comes
   * from the Projects owner; the list owner sends the chosen id as `?project_id=`.
   */
  let {
    projects,
    selected,
    onchange,
  }: {
    /** `code` is shown next to the name when known (Projects summaries carry it). */
    projects: { id: string; name: string; archived: boolean; code?: string }[];
    /** Chosen project id; `null` means every conversation. */
    selected: string | null;
    onchange: (projectId: string | null) => void;
  } = $props();

  let menu: HTMLDivElement;
  let trigger: HTMLButtonElement;
  let menuOpen = $state(false);
  let position = $state({ left: 0, top: 0 });
  // Name of the last chosen project, kept in case it later leaves `projects`.
  let chosenName = $state('');

  const selectedName = $derived(
    selected === null
      ? $i18n.t('history.filter.all')
      : (projects.find((project) => project.id === selected)?.name ?? chosenName),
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
    // Align the menu's right edge with the box, but keep it inside the window.
    position = {
      left: Math.max(8, Math.min(rect.right - menu.offsetWidth, innerWidth - menu.offsetWidth - 8)),
      top: rect.bottom + 4,
    };
    menu.querySelector<HTMLButtonElement>('[aria-checked="true"]')?.focus();
  }

  function choose(id: string | null, name = '') {
    menu.hidePopover();
    trigger.focus();
    chosenName = name;
    if (id !== selected) onchange(id);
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
  ><span class="value"
    ><span class="prefix">{$i18n.t('history.filter.prefix')}</span> {selectedName}</span
  ><svg viewBox="0 0 16 16" aria-hidden="true"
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
    aria-checked={selected === null}
    onclick={() => choose(null)}
    >{$i18n.t('history.filter.all')}<span aria-hidden="true">{selected === null ? '✓' : ''}</span
    ></button
  >
  {#each projects as project (project.id)}<button
      type="button"
      role="menuitemradio"
      aria-checked={selected === project.id}
      onclick={() => choose(project.id, project.name)}
      ><span class="name"
        >{project.name}{#if project.code}<span class="muted">
            · {project.code}</span
          >{/if}{#if project.archived}<span class="muted">
            · {$i18n.t('documents.libraries.archived')}</span
          >{/if}</span
      ><span aria-hidden="true">{selected === project.id ? '✓' : ''}</span></button
    >{/each}
</div>

<style>
  /* A bordered box, so it reads as a control (unlike the plain Users column header). */
  .column-filter {
    display: inline-flex;
    align-items: center;
    justify-content: space-between;
    gap: 8px;
    box-sizing: border-box;
    min-width: 190px;
    max-width: 320px;
    min-height: 36px;
    padding: 0 10px 0 12px;
    border: 1px solid var(--border);
    border-radius: 8px;
    background: var(--surface);
    color: var(--ink);
    font: inherit;
    font-size: 14px;
    cursor: pointer;
  }
  .column-filter:hover,
  .column-filter[aria-expanded='true'] {
    background: var(--soft);
  }
  .value {
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
  .prefix {
    color: var(--muted);
  }
  .column-filter svg {
    flex: none;
    width: 14px;
    height: 14px;
    color: var(--muted);
  }
  .filter-menu {
    position: fixed;
    inset: auto;
    margin: 0;
    padding: 4px;
    min-width: 220px;
    max-width: 320px;
    max-height: 360px;
    overflow-y: auto;
    border: 1px solid color-mix(in srgb, var(--muted) 75%, var(--border));
    border-radius: 4px;
    background: var(--surface);
    color: var(--ink);
    box-shadow: 0 8px 24px #0004;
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
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
  .muted {
    color: var(--muted);
  }
</style>
