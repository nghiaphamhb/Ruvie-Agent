<script lang="ts">
  import { i18n } from '../../i18n/index.ts';
  import SurfaceDialog from '../../shared/SurfaceDialog.svelte';
  import type { AdminProjectResult } from './admin-projects-state.svelte.ts';

  /**
   * Confirm one project action, such as archive or purge.
   *
   * With `requiredText` the confirm button stays disabled until the typed value equals
   * it exactly (purge asks for the project code). The server checks the value again.
   */
  let {
    open,
    title,
    description,
    confirmLabel,
    danger = false,
    requiredText,
    onconfirm,
    onclose,
  }: {
    open: boolean;
    title: string;
    description: string;
    confirmLabel: string;
    danger?: boolean;
    requiredText?: string;
    /** Receives the typed text; empty without `requiredText`. */
    onconfirm: (typed: string) => Promise<AdminProjectResult>;
    onclose: () => void;
  } = $props();

  let typed = $state('');
  let error = $state('');
  let busy = $state(false);

  $effect(() => {
    if (!open) return;
    typed = '';
    error = '';
    busy = false;
  });

  const matches = $derived(requiredText === undefined || typed === requiredText);

  async function confirm(event: SubmitEvent) {
    event.preventDefault();
    if (busy || !matches) return;
    busy = true;
    const result = await onconfirm(typed);
    busy = false;
    if (result.ok) onclose();
    else error = $i18n.t(`adminProjects.errors.${result.code}`);
  }
</script>

<SurfaceDialog {open} {title} {onclose} closeDisabled={busy} className="confirm-dialog">
  <form class="confirm" onsubmit={confirm}>
    <p class="description">{description}</p>
    {#if requiredText !== undefined}
      <label>
        <span>{$i18n.t('adminProjects.typeCode', { code: requiredText })}</span>
        <input
          value={typed}
          oninput={(event) => (typed = event.currentTarget.value)}
          autocomplete="off"
          spellcheck="false"
          data-dialog-initial-focus
        />
      </label>
    {/if}
    {#if error}<p class="error" role="alert">{error}</p>{/if}
    <div class="actions">
      <button type="button" onclick={onclose} disabled={busy}>{$i18n.t('admin.cancel')}</button>
      <button class:danger type="submit" disabled={busy || !matches}>{confirmLabel}</button>
    </div>
  </form>
</SurfaceDialog>

<style>
  :global(.surface-dialog.confirm-dialog) {
    width: min(520px, calc(100vw - 32px));
  }
  .confirm {
    display: grid;
    gap: 16px;
  }
  .description {
    margin: 0;
    line-height: 1.6;
    white-space: pre-line;
  }
  label {
    display: grid;
    gap: 6px;
  }
  input {
    min-height: 44px;
    padding: 10px 12px;
    border: 1px solid var(--border);
    border-radius: 4px;
    background: var(--surface);
    color: var(--ink);
    font: inherit;
  }
  .error {
    margin: 0;
    color: var(--error);
  }
  .actions {
    display: flex;
    justify-content: flex-end;
    gap: 12px;
  }
  .actions button {
    min-height: 44px;
    padding: 10px 18px;
    border: 1px solid var(--border);
    border-radius: 8px;
    background: var(--surface);
    color: var(--ink);
  }
  .actions .danger {
    border-color: var(--error);
    background: var(--error);
    color: #fff;
  }
  button:disabled {
    opacity: 0.6;
  }
</style>
