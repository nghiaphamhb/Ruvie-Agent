<script lang="ts">
  import { onMount } from 'svelte';
  import { i18n } from '../../i18n/index.ts';
  import Icon from '../../shared/Icon.svelte';
  import CompanyDocumentsTable from './CompanyDocumentsTable.svelte';
  import CompanyDocumentUploadDialog from './CompanyDocumentUploadDialog.svelte';
  import { isCompanyDocumentStatus } from './company-documents-api.ts';
  import type { createCompanyDocumentsState } from './company-documents-state.svelte.ts';

  let {
    documents,
    canAdmin = false,
  }: { documents: ReturnType<typeof createCompanyDocumentsState>; canAdmin?: boolean } = $props();

  // WorkspacePage drops the draft when the role is lost, even while this view is not shown.
  // After a 403 admin_required the owner locks upload until the role is confirmed again.
  const canUpload = $derived(canAdmin && !documents.uploadLocked);

  const filtered = $derived(documents.query.trim().length > 0 || documents.status !== undefined);

  onMount(() => {
    if (!documents.loaded && !documents.loading) {
      void documents.reload();
    }
  });

  function changeStatus(event: Event) {
    const value = (event.currentTarget as HTMLSelectElement).value;
    if (value === '' || isCompanyDocumentStatus(value)) {
      void documents.setStatus(value === '' ? undefined : value);
    }
  }

  function clearFilters() {
    documents.setQuery('');
    void documents.setStatus(undefined);
  }

  /** Clear the filters that hide the accepted document, then hide the receipt notice. */
  function showReceiptDocument() {
    clearFilters();
    documents.dismissReceipt();
  }
</script>

<section aria-labelledby="documents-heading">
  <header>
    <div class="heading">
      <h1 id="documents-heading" data-view-heading tabindex="-1">
        {$i18n.t('documents.tableCaption')}
      </h1>
      <p class="scope-note">{$i18n.t('documents.scopeNote')}</p>
    </div>
    <div class="actions">
      <button
        type="button"
        class="icon-button"
        aria-label={$i18n.t('common.reload')}
        title={$i18n.t('common.reload')}
        disabled={documents.loading || documents.loadingMore}
        onclick={() => void documents.reload()}
      >
        <Icon name="retry" />
      </button>
      {#if canUpload}
        <button type="button" class="primary" onclick={() => documents.openUpload()}>
          <Icon name="plus" size={18} />
          {$i18n.t('documents.addDocument')}
        </button>
      {/if}
    </div>
  </header>
  <div class="toolbar">
    <label class="search">
      <span class="sr-only">{$i18n.t('documents.searchLabel')}</span>
      <Icon name="search" size={18} />
      <input
        type="search"
        placeholder={$i18n.t('documents.searchLabel')}
        value={documents.query}
        oninput={(event) => documents.setQuery(event.currentTarget.value)}
      />
    </label>
    <label>
      <span class="sr-only">{$i18n.t('documents.columns.status')}</span>
      <select value={documents.status ?? ''} onchange={changeStatus}>
        <option value="">{$i18n.t('documents.allStatuses')}</option>
        <option value="pending">{$i18n.t('upload.status.pending')}</option>
        <option value="running">{$i18n.t('upload.status.running')}</option>
        <option value="ready">{$i18n.t('upload.status.ready')}</option>
        <option value="failed">{$i18n.t('upload.status.failed')}</option>
      </select>
    </label>
    {#if filtered}
      <button type="button" class="text-button" onclick={clearFilters}>
        <Icon name="close" size={16} />
        {$i18n.t('documents.clearFilters')}
      </button>
    {/if}
  </div>
  {#if canAdmin && documents.uploadLocked}
    <div class="notice" role="status">
      <p>{$i18n.t('documents.upload.accessCheck')}</p>
    </div>
  {/if}
  {#if documents.receiptNotice}
    <div class="notice" role="status">
      <p>
        {$i18n.t('documents.receipt.accepted', { title: documents.receiptNotice.title })}
        {#if documents.receiptNotice.hiddenByFilter}
          {$i18n.t('documents.receipt.hiddenByFilter')}
        {/if}
      </p>
      {#if documents.receiptNotice.hiddenByFilter}
        <button type="button" class="text-button" onclick={showReceiptDocument}>
          {$i18n.t('documents.clearFilters')}
        </button>
      {/if}
      <button
        type="button"
        class="icon-button text-button"
        aria-label={$i18n.t('notifications.close')}
        title={$i18n.t('notifications.close')}
        onclick={() => documents.dismissReceipt()}
      >
        <Icon name="close" size={16} />
      </button>
    </div>
  {/if}
  {#if documents.processingTimedOut}
    <div class="notice" role="status">
      <p>{$i18n.t('documents.processing.timedOut')}</p>
      <button type="button" class="text-button" onclick={() => documents.refreshStatuses()}>
        <Icon name="retry" size={16} />
        {$i18n.t('documents.processing.refresh')}
      </button>
    </div>
  {/if}
  <CompanyDocumentsTable
    items={documents.items}
    loaded={documents.loaded}
    loading={documents.loading}
    loadingMore={documents.loadingMore}
    error={documents.error}
    {filtered}
    hasMore={documents.nextCursor !== null}
    onretry={() => void documents.reload()}
    onloadmore={() => void documents.loadMore()}
    emptyAction={canUpload ? adminEmptyAction : undefined}
  />
  {#if canUpload}
    <CompanyDocumentUploadDialog {documents} />
  {/if}
  <!-- Always mounted, so screen readers notice when the text changes. -->
  <p class="sr-only" role="status">
    {#if documents.statusAnnouncement}
      {$i18n.t(`documents.processing.${documents.statusAnnouncement.status}`, {
        title: documents.statusAnnouncement.title,
      })}
    {/if}
  </p>
</section>

{#snippet adminEmptyAction()}
  <p class="empty-hint">{$i18n.t('documents.emptyAdminHint')}</p>
  <button type="button" class="primary" onclick={() => documents.openUpload()}>
    <Icon name="plus" size={18} />
    {$i18n.t('documents.addDocument')}
  </button>
{/snippet}

<style>
  section {
    width: 100%;
    max-width: 1200px;
    min-width: 0;
    box-sizing: border-box;
    margin-inline: auto;
    padding: 24px;
  }
  header {
    display: flex;
    align-items: flex-start;
    justify-content: space-between;
    gap: 1rem;
  }
  .heading {
    display: grid;
    gap: 0.25rem;
    min-width: 0;
  }
  h1 {
    margin: 0;
    color: var(--ink);
    font-size: 22px;
    font-weight: 600;
  }
  .scope-note,
  .empty-hint {
    margin: 0;
    color: var(--muted);
    font-size: 14px;
  }
  .actions {
    display: flex;
    flex: none;
    gap: 0.5rem;
  }
  .toolbar {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 0.75rem;
    margin-block: 1.5rem 0.75rem;
  }
  .search {
    position: relative;
    flex: 1;
    min-width: 240px;
  }
  /* The icon lives in a child component, so it needs :global to be positioned here. */
  .search :global(svg) {
    position: absolute;
    top: 50%;
    left: 0.75rem;
    transform: translateY(-50%);
    color: var(--muted);
    pointer-events: none;
  }
  input,
  select,
  button {
    min-height: 44px;
    box-sizing: border-box;
    padding: 0 0.75rem;
    border: 1px solid var(--border);
    border-radius: 6px;
    background: var(--surface);
    color: var(--ink);
    font: inherit;
    font-size: 14px;
  }
  input {
    width: 100%;
    padding-left: 2.5rem;
    background: var(--paper);
  }
  select {
    min-width: 11rem;
  }
  button {
    display: inline-flex;
    align-items: center;
    justify-content: center;
    gap: 0.5rem;
    cursor: pointer;
  }
  button:hover:not(:disabled) {
    background: var(--soft);
  }
  .icon-button {
    width: 44px;
    padding: 0;
  }
  .primary {
    border-color: var(--accent);
    background: var(--accent);
    color: var(--send-ink);
    font-weight: 600;
  }
  .primary:hover:not(:disabled) {
    background: var(--accent-hover);
  }
  .text-button {
    border-color: transparent;
    background: transparent;
    color: var(--muted);
  }
  .text-button:hover:not(:disabled) {
    color: var(--ink);
  }
  input:focus-visible,
  select:focus-visible,
  button:focus-visible {
    outline: 2px solid var(--focus-color);
    outline-offset: 2px;
  }
  button:disabled {
    opacity: 0.6;
    cursor: default;
  }
  .notice {
    display: flex;
    align-items: center;
    gap: 0.5rem;
    margin-bottom: 0.75rem;
    padding: 0 0.25rem 0 0.75rem;
    border-left: 3px solid var(--focus-color);
    background: var(--soft);
    color: var(--ink);
    font-size: 14px;
  }
  .notice p {
    flex: 1;
    margin: 0.5rem 0;
    min-width: 0;
    overflow-wrap: anywhere;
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
