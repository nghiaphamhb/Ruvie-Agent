<script lang="ts">
  import type { Snippet } from 'svelte';
  import { i18n } from '../../i18n/index.ts';
  import Icon from '../../shared/Icon.svelte';
  import type { CompanyDocument } from './company-documents-api.ts';

  let {
    items,
    loaded,
    loading,
    loadingMore,
    error,
    filtered,
    hasMore,
    onretry,
    onloadmore,
    emptyAction,
  }: {
    items: CompanyDocument[];
    loaded: boolean;
    loading: boolean;
    loadingMore: boolean;
    error: 'load_failed' | null;
    filtered: boolean;
    hasMore: boolean;
    onretry: () => void;
    onloadmore: () => void;
    emptyAction?: Snippet;
  } = $props();

  const dateFormatter = $derived(
    new Intl.DateTimeFormat($i18n.locale, {
      year: 'numeric',
      month: '2-digit',
      day: '2-digit',
    }),
  );
  const fullDateFormatter = $derived(
    new Intl.DateTimeFormat($i18n.locale, {
      dateStyle: 'full',
      timeStyle: 'long',
    }),
  );

  function format(document: CompanyDocument): string {
    if (document.mime_type === 'application/pdf') return 'PDF';
    if (document.mime_type === 'text/plain') return 'TXT';
    return document.mime_type;
  }

  /** Return the server error code only when it is a short machine code safe to show. */
  function safeErrorCode(code: string | null): string | null {
    return code !== null && /^[a-z0-9_]{1,64}$/.test(code) ? code : null;
  }
</script>

{#if error}
  <div class="error" role="alert">
    <Icon name="alert" size={18} />
    <span>{$i18n.t('documents.listError')}</span>
    <button type="button" class="text-button" disabled={loading || loadingMore} onclick={onretry}>
      {$i18n.t('common.retry')}
    </button>
  </div>
{/if}

<div class="list" aria-busy={loading || loadingMore}>
  <p class="notice" class:idle={!(loading || loadingMore)} role="status">
    {#if loading || loadingMore}{$i18n.t('documents.loading')}{/if}
  </p>
  {#if items.length}
    <table>
      <caption class="sr-only">{$i18n.t('documents.tableCaption')}</caption>
      <colgroup>
        <col style="width: 34%" />
        <col style="width: 10%" />
        <col style="width: 20%" />
        <col style="width: 18%" />
        <col style="width: 18%" />
      </colgroup>
      <thead
        ><tr>
          <th scope="col">{$i18n.t('documents.columns.title')}</th>
          <th scope="col">{$i18n.t('documents.columns.format')}</th>
          <th scope="col">{$i18n.t('documents.columns.status')}</th>
          <th scope="col">{$i18n.t('documents.columns.uploadedAt')}</th>
          <th scope="col">{$i18n.t('documents.columns.uploader')}</th>
        </tr></thead
      >
      <tbody>
        {#each items as document (document.document_id)}
          <tr>
            <td>
              <span class="title"
                ><Icon name="documents" size={18} /><span>{document.title}</span></span
              >
            </td>
            <td>{format(document)}</td>
            <td>
              <span class="status" data-status={document.status}>
                <span class="dot" aria-hidden="true"></span>
                {$i18n.t(`upload.status.${document.status}`)}
              </span>
              {#if document.status === 'failed' && safeErrorCode(document.error_code)}
                <small class="error-code">
                  {$i18n.t('upload.errorCode', { code: safeErrorCode(document.error_code) })}
                </small>
              {/if}
            </td>
            <td
              ><time
                datetime={document.uploaded_at}
                title={fullDateFormatter.format(new Date(document.uploaded_at))}
              >
                {dateFormatter.format(new Date(document.uploaded_at))}
              </time></td
            >
            <td>
              {#if document.uploader?.display_name.trim()}
                {document.uploader.display_name}
              {:else}
                <span class="missing">{$i18n.t('documents.uploaderUnavailable')}</span>
              {/if}
            </td>
          </tr>
        {/each}
      </tbody>
    </table>
  {:else if loaded && !loading && !error}
    <p class="empty">{$i18n.t(filtered ? 'documents.noResults' : 'documents.empty')}</p>
    <!-- Only a truly empty library shows the caller's action, never a filtered empty result. -->
    {#if !filtered && emptyAction}{@render emptyAction()}{/if}
  {/if}
  {#if hasMore && items.length}
    <div class="pagination">
      <button
        type="button"
        class="text-button"
        disabled={loading || loadingMore}
        onclick={onloadmore}
      >
        {$i18n.t('documents.loadMore')}
        <Icon name="chevron-down" size={16} />
      </button>
    </div>
  {/if}
</div>

<style>
  .list {
    /* Status dots: mid tones for the dark theme, darker stops for the light theme. */
    --status-pending: var(--muted);
    --status-running: #85b7eb;
    --status-ready: #97c459;
    --status-failed: var(--error);
  }
  :global(.workspace-shell[data-theme='light']) .list {
    --status-running: #185fa5;
    --status-ready: #3b6d11;
  }
  table {
    width: 100%;
    table-layout: fixed;
    border-collapse: collapse;
    text-align: left;
    color: var(--ink);
    font-size: 14px;
  }
  th,
  td {
    padding: 0.625rem 0.75rem;
    border-bottom: 1px solid var(--border);
    vertical-align: top;
    overflow-wrap: anywhere;
  }
  th {
    color: var(--muted);
    font-size: 13px;
    font-weight: 500;
  }
  .title {
    display: flex;
    gap: 0.5rem;
    align-items: flex-start;
  }
  .title :global(svg) {
    flex: none;
    margin-top: 1px;
    color: var(--muted);
  }
  .status {
    /* Block-level flex aligns with plain text cells; inline-flex sat lower. */
    display: flex;
    align-items: center;
    gap: 0.5rem;
  }
  .dot {
    flex: none;
    width: 8px;
    height: 8px;
    border-radius: 50%;
    background: var(--status-pending);
  }
  .status[data-status='running'] .dot {
    background: var(--status-running);
  }
  .status[data-status='ready'] .dot {
    background: var(--status-ready);
  }
  .status[data-status='failed'] {
    color: var(--error);
  }
  .status[data-status='failed'] .dot {
    background: var(--status-failed);
  }
  /* Indented to line up with the status text after the dot. */
  .error-code {
    display: block;
    padding-left: calc(8px + 0.5rem);
    color: var(--muted);
    font-size: 12px;
  }
  .missing {
    color: var(--muted);
    font-style: italic;
  }
  .error {
    display: flex;
    align-items: center;
    gap: 0.5rem;
    margin-bottom: 0.75rem;
    padding-left: 0.75rem;
    border-left: 3px solid var(--error);
    background: var(--error-bg);
    color: var(--error);
    font-size: 14px;
  }
  .error span {
    flex: 1;
  }
  .error .text-button {
    color: var(--error);
    text-decoration: underline;
  }
  .notice,
  .empty {
    color: var(--muted);
    line-height: 1.6;
  }
  .notice {
    min-height: 1.6em;
    margin-block: 0.5rem;
  }
  /* Keep the live region in the DOM, but take no space while idle. */
  .notice.idle {
    min-height: 0;
    margin: 0;
  }
  .pagination {
    display: flex;
    justify-content: center;
    padding-block: 0.75rem;
  }
  button {
    display: inline-flex;
    align-items: center;
    gap: 0.375rem;
    min-height: 44px;
    padding: 0 0.75rem;
    border: 0;
    border-radius: 6px;
    background: transparent;
    color: var(--muted);
    font: inherit;
    font-size: 14px;
    cursor: pointer;
  }
  button:hover:not(:disabled) {
    background: var(--soft);
    color: var(--ink);
  }
  button:focus-visible {
    outline: 2px solid var(--focus-color);
    outline-offset: 2px;
  }
  button:disabled {
    opacity: 0.6;
    cursor: default;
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
