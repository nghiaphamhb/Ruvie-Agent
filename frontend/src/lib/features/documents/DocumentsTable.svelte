<script lang="ts">
  import type { Snippet } from 'svelte';
  import { i18n } from '../../i18n/index.ts';
  import Icon from '../../shared/Icon.svelte';
  import {
    documentContentUrl,
    isBrowserViewable,
    type DocumentSummary,
    type LibraryDocument,
  } from './documents-api.ts';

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
    emptyHint,
    showLibrary = false,
    libraryHeader,
    statusHeader,
    keepHeader = false,
    compact = false,
    ondelete,
  }: {
    /**
     * A short preview inside another page (the project overview): no count footer and
     * no minimum frame height. The caller shows it only when there are rows.
     */
    compact?: boolean;
    // Rows of any library. The Library column is shown only when several libraries are mixed.
    items: LibraryDocument[];
    loaded: boolean;
    loading: boolean;
    loadingMore: boolean;
    // project_unavailable is handled by the view (it changes library), so it shows no strip here.
    error: 'load_failed' | 'project_unavailable' | null;
    filtered: boolean;
    hasMore: boolean;
    onretry: () => void;
    onloadmore: () => void;
    /** Extra line under the empty-library message; never shown for a filtered empty result. */
    emptyHint?: string;
    showLibrary?: boolean;
    libraryHeader?: Snippet;
    statusHeader?: Snippet;
    /**
     * Keep the header row when no row matches, so filters in the header can still be
     * changed. The view sets it while a header filter is active.
     */
    keepHeader?: boolean;
    /** Offer a delete button on every row; the caller passes it only to administrators. */
    ondelete?: (document: LibraryDocument) => void;
  } = $props();

  const showTable = $derived(items.length > 0 || (keepHeader && loaded && !error));
  const showEmpty = $derived(!items.length && loaded && !loading && !error);

  // Column widths in percent: Title (with its format badge), (Library), Status, Added, Uploader, Actions.
  // The Actions column holds one button, or two with delete.
  const widths = $derived.by(() => {
    if (!ondelete) return showLibrary ? [34, 18, 16, 12, 12, 8] : [42, 20, 15, 15, 8];
    return showLibrary ? [31, 17, 15, 12, 12, 13] : [39, 19, 15, 14, 13];
  });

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

  const formats: Record<string, string> = {
    'application/pdf': 'PDF',
    'text/plain': 'TXT',
    'text/csv': 'CSV',
    'text/markdown': 'MD',
    'application/vnd.openxmlformats-officedocument.wordprocessingml.document': 'DOCX',
    'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet': 'XLSX',
    'application/vnd.openxmlformats-officedocument.presentationml.presentation': 'PPTX',
  };

  function format(document: DocumentSummary): string {
    return Object.hasOwn(formats, document.mime_type)
      ? formats[document.mime_type]
      : document.mime_type;
  }

  /** Return the server error code only when it is a short machine code safe to show. */
  function safeErrorCode(code: string | null): string | null {
    return code !== null && /^[a-z0-9_]{1,64}$/.test(code) ? code : null;
  }
</script>

{#if error === 'load_failed'}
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
  {#if showTable || showEmpty}
    <div class="frame" class:compact>
      <div class="scroll">
        {#if showTable}
          <table>
            <caption class="sr-only">{$i18n.t('documents.tableCaption')}</caption>
            <colgroup>
              {#each widths as width, index (index)}
                <col style="width: {width}%" />
              {/each}
            </colgroup>
            <thead
              ><tr>
                <th scope="col">{$i18n.t('documents.columns.title')}</th>
                {#if showLibrary}
                  <th scope="col"
                    >{#if libraryHeader}{@render libraryHeader()}{:else}{$i18n.t(
                        'documents.columns.library',
                      )}{/if}</th
                  >
                {/if}
                <th scope="col"
                  >{#if statusHeader}{@render statusHeader()}{:else}{$i18n.t(
                      'documents.columns.status',
                    )}{/if}</th
                >
                <th scope="col">{$i18n.t('documents.columns.uploadedAt')}</th>
                <th scope="col">{$i18n.t('documents.columns.uploader')}</th>
                <th scope="col"
                  ><span class="sr-only">{$i18n.t('documents.columns.actions')}</span></th
                >
              </tr></thead
            >
            <tbody>
              {#each items as document (document.document_id)}
                <tr>
                  <td>
                    <span class="title"
                      ><Icon
                        name="documents"
                        size={18}
                      />{#if isBrowserViewable(document.mime_type)}<a
                          class="title-text"
                          href={documentContentUrl(document.document_id)}
                          target="_blank"
                          rel="noopener noreferrer"
                          title={document.title}
                          aria-label={$i18n.t('documents.actions.open', { title: document.title })}
                          >{document.title}</a
                        >{:else}<a
                          class="title-text"
                          href={documentContentUrl(document.document_id, { download: true })}
                          download
                          title={document.title}
                          aria-label={$i18n.t('documents.actions.download', {
                            title: document.title,
                          })}>{document.title}</a
                        >{/if}<span class="format">{format(document)}</span></span
                    >
                  </td>
                  {#if showLibrary}
                    <td>
                      {#if document.library.type === 'project'}
                        <span class="library" title={document.library.project.name}>
                          <span class="library-name">{document.library.project.name}</span>
                          {#if document.library.project.archived}
                            <span class="badge">{$i18n.t('documents.libraries.archived')}</span>
                          {/if}
                        </span>
                      {:else}
                        {$i18n.t('documents.libraries.company')}
                      {/if}
                    </td>
                  {/if}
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
                  <td class="actions">
                    <a
                      class="icon-action"
                      href={documentContentUrl(document.document_id, { download: true })}
                      download
                      title={$i18n.t('documents.actions.downloadShort')}
                      aria-label={$i18n.t('documents.actions.download', { title: document.title })}
                      ><Icon name="download" size={18} /></a
                    >
                    {#if ondelete}
                      <button
                        type="button"
                        class="icon-action delete"
                        title={$i18n.t('documents.actions.deleteShort')}
                        aria-label={$i18n.t('documents.actions.delete', { title: document.title })}
                        onclick={() => ondelete(document)}><Icon name="trash" size={18} /></button
                      >
                    {/if}
                  </td>
                </tr>
              {/each}
            </tbody>
          </table>
        {/if}
        {#if showEmpty}
          <div class="empty-state">
            <Icon name="documents" size={24} />
            <p class="empty">{$i18n.t(filtered ? 'documents.noResults' : 'documents.empty')}</p>
            <!-- Only a truly empty library shows the hint, never a filtered empty result. -->
            {#if !filtered && emptyHint}<p class="empty-hint">{emptyHint}</p>{/if}
          </div>
        {/if}
      </div>
    </div>
  {/if}
  {#if items.length && !compact}
    <div class="footer">
      <span>{$i18n.t('documents.shownCount', { count: items.length })}</span>
      {#if hasMore}
        <button
          type="button"
          class="text-button"
          disabled={loading || loadingMore}
          onclick={onloadmore}
        >
          {$i18n.t('documents.loadMore')}
          <Icon name="chevron-down" size={16} />
        </button>
      {/if}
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
    display: flex;
    flex: 1;
    flex-direction: column;
    min-height: 0;
  }
  .frame {
    display: flex;
    flex: 0 1 auto;
    flex-direction: column;
    min-height: 200px;
    /* A view that is not height-bound (the project page) caps the frame with this. */
    max-height: var(--documents-frame-max-height, none);
    border: 1px solid var(--border);
    border-radius: 4px;
    background: var(--surface);
    overflow: hidden;
  }
  .frame.compact {
    min-height: 0;
  }
  .scroll {
    flex: 1;
    min-height: 0;
    overflow: auto;
    scrollbar-width: thin;
    scrollbar-color: var(--border) transparent;
  }
  thead th {
    position: sticky;
    top: 0;
    z-index: 1;
    /* A collapsed border would scroll away from a sticky cell; the shadow stays with it. */
    border-bottom: 0;
    background: var(--surface);
    box-shadow: inset 0 -1px 0 var(--border);
  }
  tbody tr:hover td {
    background: var(--soft);
  }
  tbody tr:last-child td {
    border-bottom: 0;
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
  /*
   * Header filter buttons keep this page's 44px targets; the negative margin keeps the
   * header row as tall as a plain header. nowrap keeps the chevron beside its label.
   */
  th :global(.column-filter) {
    min-width: 44px;
    min-height: 44px;
    margin-block: -0.75rem;
    white-space: nowrap;
  }
  .title {
    display: flex;
    gap: 0.5rem;
    align-items: center;
    min-width: 0;
  }
  .title :global(svg) {
    flex: none;
    color: var(--muted);
  }
  .title-text {
    min-width: 0;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
    color: inherit;
    text-decoration: none;
  }
  .title-text:hover,
  .title-text:focus-visible {
    color: var(--accent);
    text-decoration: underline;
  }
  td.actions {
    padding-block: 0.25rem;
    text-align: right;
    white-space: nowrap;
  }
  .icon-action {
    display: inline-grid;
    place-items: center;
    width: 44px;
    height: 44px;
    border-radius: 8px;
    color: var(--muted);
  }
  .icon-action:hover,
  .icon-action:focus-visible {
    background: var(--surface);
    color: var(--ink);
  }
  button.icon-action {
    padding: 0;
    border: 0;
    background: none;
    cursor: pointer;
  }
  .icon-action.delete:hover,
  .icon-action.delete:focus-visible {
    background: var(--surface);
    color: var(--error);
  }
  .format {
    flex: none;
    padding: 0 0.375rem;
    border: 1px solid var(--border);
    border-radius: 4px;
    color: var(--muted);
    font-size: 11px;
    font-weight: 500;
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
  .library {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 0.375rem;
  }
  .library-name {
    min-width: 0;
  }
  .badge {
    padding: 0 0.375rem;
    border: 1px solid var(--border);
    border-radius: 4px;
    color: var(--muted);
    font-size: 11px;
    font-weight: 500;
  }
  .error {
    display: flex;
    flex: none;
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
  .notice {
    flex: none;
    min-height: 1.6em;
    margin-block: 0.5rem;
    color: var(--muted);
    line-height: 1.6;
  }
  .empty-state {
    display: grid;
    justify-items: center;
    gap: 0.25rem;
    padding: 2.5rem 1rem;
    text-align: center;
  }
  .empty-state :global(svg) {
    color: var(--muted);
  }
  .empty {
    margin: 0.25rem 0 0;
    color: var(--ink);
    font-weight: 500;
  }
  .empty-hint {
    margin: 0;
    color: var(--muted);
    font-size: 14px;
  }
  /* Keep the live region in the DOM, but take no space while idle. */
  .notice.idle {
    min-height: 0;
    margin: 0;
  }
  .footer {
    display: flex;
    flex: none;
    align-items: center;
    justify-content: space-between;
    gap: 1rem;
    min-height: 44px;
    padding: 0.25rem 0 0 0.25rem;
    color: var(--muted);
    font-size: 13px;
  }
  button {
    display: inline-flex;
    align-items: center;
    gap: 0.375rem;
    min-height: 44px;
    padding: 0 0.75rem;
    border: 0;
    border-radius: 8px;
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
