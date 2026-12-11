<script lang="ts">
  import { i18n, formatFileSize } from '../../i18n/index.ts';
  import Icon from '../../shared/Icon.svelte';
  import type { LibraryRef } from './documents-api.ts';
  import type { createDocumentsState } from './documents-state.svelte.ts';

  // The Documents owner keeps the draft, so closing the dialog does not lose it.
  // `targets` are the libraries offered in the target picker (no archived project).
  let {
    documents,
    targets,
  }: { documents: ReturnType<typeof createDocumentsState>; targets: LibraryRef[] } = $props();
  let fileInput: HTMLInputElement;
  let dragging = $state(false);
  // While the request runs, every control that could change or close the draft is locked.
  const sending = $derived(documents.uploadPhase === 'sending');
  // Ask for the library when every library is listed, or after the target was rejected.
  const chooseTarget = $derived(documents.library.type === 'all' || documents.draftTarget === null);
  const targetValue = $derived(targetKey(documents.draftTarget));

  /** Encode a library as one select value: "company" or "project:<id>"; "" for none. */
  function targetKey(target: LibraryRef | null): string {
    if (target === null) return '';
    return target.type === 'company' ? 'company' : `project:${target.project.id}`;
  }

  /** Pass the chosen library to the owner; the empty option clears the target. */
  function chooseTargetValue(event: Event) {
    const value = (event.currentTarget as HTMLSelectElement).value;
    documents.setUploadTarget(targets.find((target) => targetKey(target) === value) ?? null);
  }

  /** Pass the picker's files to the owner, then clear the input. */
  function chooseFile(event: Event) {
    const input = event.currentTarget as HTMLInputElement;
    documents.selectFiles(input.files ?? []);
    // Clearing the value lets the same file fire `change` again after it was removed.
    input.value = '';
  }

  /** Allow a drop and show the drop highlight. */
  function dragOver(event: DragEvent) {
    event.preventDefault();
    dragging = true;
  }

  /** Remove the highlight only when the pointer leaves the whole drop area. */
  function dragLeave(event: DragEvent) {
    const area = event.currentTarget as HTMLElement;
    if (!area.contains(event.relatedTarget as Node | null)) dragging = false;
  }

  /** Pass dropped files to the owner; several files are rejected there, not trimmed here. */
  function dropFiles(event: DragEvent) {
    event.preventDefault();
    dragging = false;
    documents.selectFiles(event.dataTransfer?.files ?? []);
  }

  /** Send the draft; the owner checks it first and ignores a second submit while sending. */
  function submit(event: SubmitEvent) {
    event.preventDefault();
    void documents.submitUpload();
  }
</script>

<form novalidate aria-busy={sending} onsubmit={submit}>
  <fieldset class="body" disabled={sending}>
    {#if chooseTarget}
      <div class="field">
        <label class="label" for="upload-target">{$i18n.t('documents.upload.target')}</label>
        <select id="upload-target" value={targetValue} onchange={chooseTargetValue}>
          <option value="">{$i18n.t('documents.upload.targetPlaceholder')}</option>
          {#each targets as target (targetKey(target))}
            <option value={targetKey(target)}>
              {target.type === 'company'
                ? $i18n.t('documents.libraries.company')
                : target.project.name}
            </option>
          {/each}
        </select>
      </div>
    {:else if documents.draftTarget}
      <p class="scope">
        <Icon name={documents.draftTarget.type === 'company' ? 'building' : 'projects'} size={18} />
        <span
          ><span class="sr-only">{$i18n.t('documents.upload.scopeLabel')}: </span>{documents
            .draftTarget.type === 'company'
            ? $i18n.t('documents.upload.scope')
            : $i18n.t('documents.upload.scopeProject', {
                name: documents.draftTarget.project.name,
              })}</span
        >
      </p>
    {/if}

    <div class="field">
      <!-- The whole drop area is one button: a large target that also opens the picker. -->
      <button
        type="button"
        class="drop"
        class:dragging
        data-dialog-initial-focus
        aria-label={$i18n.t('documents.upload.drop')}
        aria-describedby={documents.fileError
          ? 'upload-file-help upload-file-error'
          : 'upload-file-help'}
        ondragenter={dragOver}
        ondragover={dragOver}
        ondragleave={dragLeave}
        ondrop={dropFiles}
        onclick={() => fileInput.click()}
      >
        <Icon name="upload" size={22} />
        <span>{$i18n.t('documents.upload.drop')}</span>
        <small id="upload-file-help">{$i18n.t('documents.upload.support')}</small>
      </button>
      <input
        bind:this={fileInput}
        type="file"
        accept=".pdf,.txt,application/pdf,text/plain"
        tabindex="-1"
        hidden
        onchange={chooseFile}
      />

      {#if documents.draftFile}
        <!-- Local file name and size only: no URL, preview or download. -->
        <div class="file-row">
          <Icon name="documents" size={20} />
          <div class="file-meta">
            <strong>{documents.draftFile.name}</strong>
            <small>{formatFileSize(documents.draftFile.size, $i18n.locale)}</small>
          </div>
          <button
            type="button"
            class="icon-button"
            aria-label={$i18n.t('documents.upload.remove')}
            title={$i18n.t('documents.upload.remove')}
            onclick={() => documents.removeFile()}
          >
            <Icon name="close" size={18} />
          </button>
        </div>
      {/if}
      {#if documents.fileError}
        <p id="upload-file-error" class="error" role="alert">
          {$i18n.t(`documents.upload.errors.${documents.fileError}`)}
        </p>
      {/if}
    </div>

    <div class="field">
      <label class="label" for="upload-title">{$i18n.t('documents.upload.title')}</label>
      <input
        id="upload-title"
        type="text"
        value={documents.draftTitle}
        aria-invalid={documents.titleError !== null}
        aria-describedby={documents.titleError ? 'upload-title-error' : undefined}
        oninput={(event) => documents.setTitle(event.currentTarget.value)}
      />
      {#if documents.titleError}
        <p id="upload-title-error" class="error" role="alert">
          {$i18n.t(`documents.upload.errors.${documents.titleError}`)}
        </p>
      {/if}
    </div>

    {#if documents.uploadPhase === 'unknown'}
      <p class="notice" role="alert">{$i18n.t('documents.upload.unknown')}</p>
    {/if}
    {#if documents.formError}
      <p class="error" role="alert">
        {$i18n.t(`documents.upload.errors.${documents.formError}`)}
      </p>
    {/if}
  </fieldset>

  <footer>
    <button
      type="button"
      class="text-button"
      disabled={sending}
      onclick={() => documents.closeUpload()}
    >
      {$i18n.t('documents.upload.cancel')}
    </button>
    <button class="primary" type="submit" disabled={sending || documents.draftTarget === null}>
      <Icon name="upload" size={18} />
      {$i18n.t(sending ? 'documents.upload.sending' : 'documents.upload.submit')}
    </button>
  </footer>
</form>

<style>
  .body {
    display: grid;
    gap: 1rem;
    padding: 1rem;
  }
  .scope {
    display: flex;
    align-items: center;
    gap: 0.5rem;
    margin: 0;
    color: var(--muted);
    font-size: 14px;
  }
  .field {
    display: grid;
    gap: 0.5rem;
    min-width: 0;
  }
  .label {
    color: var(--muted);
    font-size: 14px;
  }
  .drop {
    display: grid;
    justify-items: center;
    gap: 0.25rem;
    width: 100%;
    padding: 1.25rem;
    border: 1px dashed var(--border);
    background: transparent;
    color: var(--ink);
    text-align: center;
  }
  .drop small {
    color: var(--muted);
    font-size: 13px;
  }
  .drop:hover,
  .drop.dragging {
    border-color: var(--focus-color);
    background: var(--soft);
  }
  .file-row {
    display: flex;
    align-items: center;
    gap: 0.75rem;
    padding: 0 0 0 0.75rem;
    border: 1px solid var(--border);
    border-radius: 4px;
    color: var(--muted);
  }
  .file-meta {
    display: grid;
    flex: 1;
    min-width: 0;
    overflow-wrap: anywhere;
  }
  .file-meta strong {
    color: var(--ink);
    font-size: 14px;
    font-weight: 500;
  }
  .file-meta small {
    font-size: 13px;
  }
  .error {
    margin: 0;
    color: var(--error);
    font-size: 14px;
  }
  /* The fieldset only groups the controls to disable them; drop its default frame. */
  fieldset.body {
    min-width: 0;
    margin: 0;
    border: 0;
  }
  .notice {
    margin: 0;
    padding: 0.5rem 0.75rem;
    border-left: 3px solid var(--focus-color);
    background: var(--soft);
    color: var(--ink);
    font-size: 14px;
  }
  footer {
    display: flex;
    justify-content: flex-end;
    gap: 0.5rem;
    padding: 0.75rem 1rem;
    border-top: 1px solid var(--border);
  }
  input[type='text'],
  button {
    min-height: 44px;
    box-sizing: border-box;
    padding: 0 0.75rem;
    border: 1px solid var(--border);
    background: var(--surface);
    color: var(--ink);
    font: inherit;
    font-size: 14px;
  }
  /* Corner radius rule: inputs 4px, buttons 8px. */
  input[type='text'] {
    width: 100%;
    border-radius: 4px;
    background: var(--paper);
  }
  select {
    width: 100%;
    min-height: 44px;
    box-sizing: border-box;
    padding: 0 0.75rem;
    border: 1px solid var(--border);
    border-radius: 4px;
    background: var(--paper);
    color: var(--ink);
    font: inherit;
    font-size: 14px;
  }
  select:focus-visible {
    outline: 2px solid var(--focus-color);
    outline-offset: 2px;
  }
  input[aria-invalid='true'] {
    border-color: var(--error);
  }
  button {
    display: inline-flex;
    border-radius: 8px;
    align-items: center;
    justify-content: center;
    gap: 0.5rem;
    cursor: pointer;
  }
  .icon-button {
    width: 44px;
    padding: 0;
    border: 0;
    background: transparent;
    color: var(--muted);
  }
  .icon-button:hover,
  .text-button:hover {
    background: var(--soft);
    color: var(--ink);
  }
  .text-button {
    border-color: transparent;
    background: transparent;
    color: var(--muted);
  }
  .primary {
    border-color: var(--accent);
    background: var(--accent);
    color: var(--send-ink);
    font-weight: 600;
  }
  .primary:hover {
    background: var(--accent-hover);
  }
  button:disabled {
    opacity: 0.6;
    cursor: default;
  }
  input:focus-visible,
  button:focus-visible {
    outline: 2px solid var(--focus-color);
    outline-offset: 2px;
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
