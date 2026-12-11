<script lang="ts">
  import { tick } from 'svelte';

  /**
   * Table column header that opens a filter menu, the same style as the Users admin table.
   *
   * The button shows the column name while the default option is chosen, and the chosen
   * option otherwise. The menu is a popover, so a scrolling table does not clip it.
   * Labels are already translated by the caller; this component owns no feature state.
   */
  let {
    label,
    value,
    defaultValue = '',
    options,
    onchange,
  }: {
    /** Column name, also the menu's accessible name. */
    label: string;
    value: string;
    /** Value meaning "no filter"; the button then shows `label`. */
    defaultValue?: string;
    options: { value: string; label: string }[];
    onchange: (value: string) => void;
  } = $props();

  let trigger: HTMLButtonElement;
  let menu: HTMLDivElement;
  let open = $state(false);
  let position = $state({ left: 0, top: 0 });

  const shown = $derived(
    value === defaultValue
      ? label
      : (options.find((option) => option.value === value)?.label ?? label),
  );

  async function toggle() {
    if (open) {
      menu.hidePopover();
      return;
    }
    const rect = trigger.getBoundingClientRect();
    position = { left: Math.max(8, Math.min(rect.left, innerWidth - 240)), top: rect.bottom + 4 };
    menu.showPopover();
    await tick();
    menu.querySelector<HTMLButtonElement>('[aria-checked="true"]')?.focus();
  }

  function menuKey(event: KeyboardEvent) {
    const buttons = [...menu.querySelectorAll<HTMLButtonElement>('button')];
    const index = buttons.indexOf(document.activeElement as HTMLButtonElement);
    if (event.key === 'Escape') {
      event.preventDefault();
      menu.hidePopover();
      trigger.focus();
    } else if (['ArrowDown', 'ArrowUp', 'Home', 'End'].includes(event.key)) {
      event.preventDefault();
      let next: number;
      if (event.key === 'Home') next = 0;
      else if (event.key === 'End') next = buttons.length - 1;
      else next = (index + (event.key === 'ArrowDown' ? 1 : -1) + buttons.length) % buttons.length;
      buttons[next]?.focus();
    } else if (event.key === 'Tab') menu.hidePopover();
  }

  function choose(next: string) {
    menu.hidePopover();
    trigger.focus();
    if (next !== value) onchange(next);
  }
</script>

<button
  bind:this={trigger}
  class="column-filter"
  type="button"
  aria-haspopup="menu"
  aria-expanded={open}
  onclick={toggle}
  onkeydown={(event) => {
    if (event.key === 'ArrowDown' && !open) {
      event.preventDefault();
      void toggle();
    }
  }}
  >{shown}<svg viewBox="0 0 16 16" aria-hidden="true"
    ><path d="m4 6 4 4 4-4" fill="none" stroke="currentColor" stroke-width="1.5" /></svg
  ></button
>
<div
  bind:this={menu}
  popover="auto"
  role="menu"
  tabindex="-1"
  class="filter-menu"
  aria-label={label}
  style:left={`${position.left}px`}
  style:top={`${position.top}px`}
  ontoggle={(event) => (open = (event as ToggleEvent).newState === 'open')}
  onkeydown={menuKey}
>
  {#each options as option (option.value)}<button
      type="button"
      role="menuitemradio"
      aria-checked={value === option.value}
      onclick={() => choose(option.value)}
      >{option.label}<span aria-hidden="true">{value === option.value ? '✓' : ''}</span></button
    >{/each}
</div>

<style>
  .column-filter {
    display: inline-flex;
    align-items: center;
    gap: 5px;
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
  .column-filter svg {
    width: 14px;
    height: 14px;
  }
  .column-filter:focus-visible {
    outline: 2px solid var(--ink);
    outline-offset: 3px;
  }
  .filter-menu {
    position: fixed;
    inset: auto;
    margin: 0;
    padding: 4px;
    min-width: 200px;
    border: 1px solid color-mix(in srgb, var(--muted) 75%, var(--border));
    border-radius: 4px;
    background: var(--surface);
    color: var(--ink);
    box-shadow: 0 8px 24px #0004;
    font-size: 15px;
    font-weight: 400;
  }
  .filter-menu button {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 16px;
    width: 100%;
    min-height: 44px;
    padding: 10px 16px;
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
</style>
