<script lang="ts">
  import { i18n } from '../../i18n/index.ts';
  import SurfaceDialog from '../../shared/SurfaceDialog.svelte';
  import type { LibraryDocument } from './documents-api.ts';
  import type { DeleteDocumentResult } from './documents-state.svelte.ts';

  /**
   * Confirm deleting one document; open while `document` is set.
   *
   * The dialog stays open on failure and shows the error. It closes on success and when
   * admin access was lost, because then the delete action is no longer offered.
   */
  let {
    document,
    ondelete,
    ondeleted,
    onclose,
  }: {
    document: LibraryDocument | null;
    ondelete: (document: LibraryDocument) => Promise<DeleteDocumentResult>;
    /** Called after a deletion, also when the document was already gone. */
    ondeleted: (document: LibraryDocument, gone: boolean) => void;
    onclose: () => void;
  } = $props();

  let error = $state('');
  let busy = $state(false);

  $effect(() => {
    if (!document) return;
    error = '';
    busy = false;
  });

  async function confirm(event: SubmitEvent) {
    event.preventDefault();
    const target = document;
    if (busy || !target) return;
    busy = true;
    const result = await ondelete(target);
    busy = false;
    if (result.ok) {
      onclose();
      ondeleted(target, result.gone);
    } else if (result.code === 'admin_required') {
      onclose();
    } else {
      error = $i18n.t(`documents.delete.errors.${result.code}`);
    }
  }
</script>

<SurfaceDialog
  open={document !== null}
  title={$i18n.t('documents.delete.title')}
  {onclose}
  closeDisabled={busy}
  className="document-delete-dialog"
>
  <form class="confirm" onsubmit={confirm}>
    <p class="description">
      {$i18n.t('documents.delete.description', { title: document?.title ?? '' })}
    </p>
    <p class="warning">{$i18n.t('documents.delete.citationWarning')}</p>
    {#if error}<p class="error" role="alert">{error}</p>{/if}
    <div class="actions">
      <button type="button" onclick={onclose} disabled={busy}>{$i18n.t('admin.cancel')}</button>
      <button class="danger" type="submit" disabled={busy}
        >{$i18n.t('documents.delete.confirm')}</button
      >
    </div>
  </form>
</SurfaceDialog>

<style>
  :global(.surface-dialog.document-delete-dialog) {
    width: min(520px, calc(100vw - 32px));
  }
  .confirm {
    display: grid;
    gap: 16px;
  }
  .description,
  .warning,
  .error {
    margin: 0;
    line-height: 1.6;
  }
  .description {
    overflow-wrap: anywhere;
  }
  .warning {
    color: var(--muted);
  }
  .error {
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
  /* Solid red with white text in both themes, like the project purge button: `--error`
     is a light pink text colour in the dark theme, so it cannot be a button background. */
  .actions .danger {
    border-color: #b91c1c;
    background: #b91c1c;
    color: #fff;
  }
  .actions .danger:hover:not(:disabled) {
    border-color: #991b1b;
    background: #991b1b;
  }
  button:disabled {
    opacity: 0.6;
  }
</style>
