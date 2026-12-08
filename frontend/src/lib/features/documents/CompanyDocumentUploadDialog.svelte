<script lang="ts">
  import { i18n } from '../../i18n/index.ts';
  import SurfaceDialog from '../../shared/SurfaceDialog.svelte';
  import DocumentUploadPanel from './DocumentUploadPanel.svelte';
  import type { createCompanyDocumentsState } from './company-documents-state.svelte.ts';

  // The caller mounts this dialog only for admins; the server still checks the role on upload.
  let { documents }: { documents: ReturnType<typeof createCompanyDocumentsState> } = $props();
</script>

<SurfaceDialog
  open={documents.uploadOpen}
  title={$i18n.t('documents.upload.dialogTitle')}
  onclose={() => documents.closeUpload()}
  closeDisabled={documents.uploadPhase === 'sending'}
  className="company-upload-dialog"
  dismissOnBackdrop
>
  <DocumentUploadPanel {documents} />
</SurfaceDialog>

<style>
  /* SurfaceDialog is shared; these rules restyle only the company upload dialog. */
  :global(dialog.company-upload-dialog) {
    width: min(500px, calc(100vw - 32px));
    padding: 0;
    border-radius: 8px;
  }
  :global(dialog.company-upload-dialog > header) {
    min-height: 60px;
    margin: 0;
    padding: 0 60px 0 16px;
    border-bottom: 1px solid var(--border);
  }
  :global(dialog.company-upload-dialog > header h2) {
    font-size: 16px;
    font-weight: 600;
  }
  :global(dialog.company-upload-dialog > header > button) {
    top: 8px;
    right: 8px;
    border-radius: 6px;
    color: var(--muted);
    font-size: 24px;
    font-weight: 300;
    line-height: 1;
  }
</style>
