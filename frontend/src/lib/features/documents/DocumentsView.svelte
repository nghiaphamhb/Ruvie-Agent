<script lang="ts">
  import { onMount } from 'svelte';
  import { toast } from 'svelte-sonner';
  import { i18n } from '../../i18n/index.ts';
  import ColumnFilterMenu from '../../shared/ColumnFilterMenu.svelte';
  import Icon from '../../shared/Icon.svelte';
  import type { ProjectSummary } from '../projects/projects-api.ts';
  import DocumentDeleteDialog from './DocumentDeleteDialog.svelte';
  import DocumentUploadDialog from './DocumentUploadDialog.svelte';
  import DocumentsTable from './DocumentsTable.svelte';
  import LibraryTree from './LibraryTree.svelte';
  import {
    isCompanyDocumentStatus,
    type LibraryDocument,
    type LibraryRef,
    type LibrarySelection,
  } from './documents-api.ts';
  import type { createDocumentsState } from './documents-state.svelte.ts';

  /**
   * The document library: a library tree beside one shared table.
   *
   * `projects` comes from the Projects owner; this view never asks for projects itself.
   * With `lockedLibrary` (the project page) the tree and the Library filter are hidden
   * and the library cannot change; the caller gives an owner created for that library.
   */
  let {
    documents,
    canAdmin = false,
    projects = [],
    projectsLoading = false,
    projectsError = false,
    onretryprojects,
    onprojectsstale = () => {},
    lockedLibrary,
    lockedTarget = null,
  }: {
    documents: ReturnType<typeof createDocumentsState>;
    canAdmin?: boolean;
    projects?: ProjectSummary[];
    projectsLoading?: boolean;
    projectsError?: boolean;
    onretryprojects?: () => void;
    /** Called when a project library answered 404, so the Projects owner can reload. */
    onprojectsstale?: () => void;
    lockedLibrary?: LibrarySelection;
    /**
     * Upload target of a locked library: the page's project while it is open; null when it
     * is archived or not loaded yet, which hides upload.
     */
    lockedTarget?: LibraryRef | null;
  } = $props();

  const library = $derived(lockedLibrary ?? documents.library);

  // Library an upload goes to from here: the caller's target for a locked library; null
  // under "all" (the dialog asks), the company library, or the listed project while it is
  // known and not archived.
  const currentTarget = $derived.by((): LibraryRef | null => {
    if (lockedLibrary) return lockedTarget;
    if (library.type === 'all') return null;
    if (library.type === 'company') return { type: 'company', project: null };
    const projectId = library.projectId;
    const project = projects.find((item) => item.id === projectId);
    return project && !project.archived ? { type: 'project', project } : null;
  });

  // Libraries offered by the dialog's target picker: never an archived project. A locked
  // library offers only its own target, never another library.
  const uploadTargets = $derived.by((): LibraryRef[] => {
    if (lockedLibrary) return currentTarget ? [currentTarget] : [];
    return [
      { type: 'company', project: null },
      ...projects
        .filter((project) => !project.archived)
        .map((project): LibraryRef => ({ type: 'project', project })),
    ];
  });

  // WorkspacePage drops the draft when the role is lost, even while this view is not shown.
  // After a 403 admin_required the owner locks upload until the role is confirmed again.
  // A project library, locked or not, offers upload only while the project is open.
  const canUpload = $derived(
    canAdmin && !documents.uploadLocked && (library.type === 'all' || currentTarget !== null),
  );

  // Deletion is offered in every library, archived projects included; the server checks the role.
  const canDelete = $derived(canAdmin && !documents.uploadLocked);
  let pendingDelete = $state<LibraryDocument | null>(null);

  function documentDeleted(document: LibraryDocument, gone: boolean) {
    if (gone) toast.info($i18n.t('documents.delete.gone', { title: document.title }));
    else toast.success($i18n.t('documents.delete.deleted', { title: document.title }));
  }

  const filtered = $derived(documents.query.trim().length > 0 || documents.status !== undefined);

  // The Library column holds the library filter, so it stays while the library can change.
  // A locked library (the project page) has one library and no column.
  const showLibraryColumn = $derived(!lockedLibrary);

  // Keep the table header when a header filter hides every row, so it can be changed back.
  const headerFilterActive = $derived(
    documents.status !== undefined || (!lockedLibrary && library.type !== 'all'),
  );

  const libraryOptions = $derived([
    { value: 'all', label: $i18n.t('documents.libraries.all') },
    { value: 'company', label: $i18n.t('documents.libraries.company') },
    ...projects.map((project) => ({
      value: `project:${project.id}`,
      label: project.archived
        ? $i18n.t('documents.libraries.archivedProject', { name: project.name })
        : project.name,
    })),
  ]);

  const statusOptions = $derived([
    { value: '', label: $i18n.t('documents.allStatuses') },
    ...(['pending', 'running', 'ready', 'failed'] as const).map((status) => ({
      value: status,
      label: $i18n.t(`upload.status.${status}`),
    })),
  ]);

  let libraryUnavailable = $state(false);

  const libraryName = $derived.by(() => {
    if (library.type === 'all') return $i18n.t('documents.libraries.all');
    if (library.type === 'company') return $i18n.t('documents.libraries.company');
    const projectId = library.projectId;
    return projects.find((project) => project.id === projectId)?.name ?? '';
  });

  // The filter value encodes the same selection as the tree, so both always agree.
  const libraryFilterValue = $derived(
    library.type === 'project' ? `project:${library.projectId}` : library.type,
  );

  onMount(() => {
    if (!documents.loaded && !documents.loading) {
      void documents.reload();
    }
  });

  $effect(() => {
    if (documents.error !== 'project_unavailable' || lockedLibrary) return;
    libraryUnavailable = true;
    void documents.setLibrary({ type: 'all' });
    onprojectsstale();
  });

  function selectLibrary(selection: LibrarySelection) {
    if (lockedLibrary) return;
    libraryUnavailable = false;
    void documents.setLibrary(selection);
  }

  /** Apply a Library header choice: `all`, `company` or `project:<id>`. */
  function changeLibrary(value: string) {
    if (value === 'all' || value === 'company') selectLibrary({ type: value });
    else if (value.startsWith('project:')) {
      const projectId = value.slice('project:'.length);
      if (projects.some((project) => project.id === projectId)) {
        selectLibrary({ type: 'project', projectId });
      }
    }
  }

  function changeStatus(value: string) {
    if (value === '' || isCompanyDocumentStatus(value)) {
      void documents.setStatus(value === '' ? undefined : value);
    }
  }

  function clearFilters() {
    documents.setQuery('');
    void documents.setStatus(undefined);
  }

  function showReceiptDocument() {
    clearFilters();
    const target = documents.receiptNotice?.library;
    if (target && library.type !== 'all') {
      selectLibrary(
        target.type === 'company'
          ? { type: 'company' }
          : { type: 'project', projectId: target.project.id },
      );
    }
    documents.dismissReceipt();
  }
</script>

<div class="documents-layout" class:locked={lockedLibrary !== undefined}>
  {#if !lockedLibrary}
    <aside class="tree">
      <LibraryTree
        {projects}
        selection={library}
        onselect={selectLibrary}
        {projectsLoading}
        {projectsError}
        {onretryprojects}
      />
    </aside>
  {/if}
  <section aria-labelledby="documents-heading">
    <header>
      <div class="heading">
        {#if lockedLibrary}
          <!-- Inside the project page, whose own h1 receives the view focus. -->
          <h2 id="documents-heading">{$i18n.t('documents.tableCaption')}</h2>
        {:else if library.type !== 'all' && libraryName}
          <p class="eyebrow">{$i18n.t('documents.tableCaption')}</p>
          <h1 id="documents-heading" data-view-heading tabindex="-1">{libraryName}</h1>
        {:else}
          <h1 id="documents-heading" data-view-heading tabindex="-1">
            {$i18n.t('documents.tableCaption')}
          </h1>
        {/if}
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
          <button type="button" class="primary" onclick={() => documents.openUpload(currentTarget)}>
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
      {#if filtered}
        <button type="button" class="text-button" onclick={clearFilters}>
          <Icon name="close" size={16} />
          {$i18n.t('documents.clearFilters')}
        </button>
      {/if}
    </div>
    {#if libraryUnavailable}
      <div class="notice" role="status">
        <p>{$i18n.t('documents.libraries.unavailable')}</p>
        <button
          type="button"
          class="icon-button text-button"
          aria-label={$i18n.t('notifications.close')}
          title={$i18n.t('notifications.close')}
          onclick={() => (libraryUnavailable = false)}
        >
          <Icon name="close" size={16} />
        </button>
      </div>
    {/if}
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
    {#snippet libraryHeader()}
      <ColumnFilterMenu
        label={$i18n.t('documents.columns.library')}
        value={libraryFilterValue}
        defaultValue="all"
        options={libraryOptions}
        onchange={changeLibrary}
      />
    {/snippet}
    {#snippet statusHeader()}
      <ColumnFilterMenu
        label={$i18n.t('documents.columns.status')}
        value={documents.status ?? ''}
        options={statusOptions}
        onchange={changeStatus}
      />
    {/snippet}
    <DocumentsTable
      items={documents.items}
      showLibrary={showLibraryColumn}
      loaded={documents.loaded}
      loading={documents.loading}
      loadingMore={documents.loadingMore}
      error={documents.error}
      {filtered}
      hasMore={documents.nextCursor !== null}
      onretry={() => void documents.reload()}
      onloadmore={() => void documents.loadMore()}
      emptyHint={canUpload ? $i18n.t('documents.emptyAdminHint') : undefined}
      keepHeader={headerFilterActive}
      {libraryHeader}
      {statusHeader}
      ondelete={canDelete ? (document) => (pendingDelete = document) : undefined}
    />
    <DocumentDeleteDialog
      document={canDelete ? pendingDelete : null}
      ondelete={(document) => documents.deleteDocument(document)}
      ondeleted={documentDeleted}
      onclose={() => (pendingDelete = null)}
    />
    {#if canUpload}
      <DocumentUploadDialog {documents} targets={uploadTargets} />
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
</div>

<style>
  /*
   * The library page fills the view panel, so the page itself does not scroll: the tree
   * and the table frame scroll on their own and the header stays in place.
   */
  .documents-layout {
    display: grid;
    grid-template-columns: 240px minmax(0, 1fr);
    grid-template-rows: minmax(0, 1fr);
    gap: 1rem;
    width: 100%;
    height: 100%;
    max-width: 1440px;
    box-sizing: border-box;
    margin-inline: auto;
    padding: 24px;
  }
  /*
   * Embedded with one fixed library (the project page): no tree column, the page scrolls
   * as before and only the frame height is capped, so its header row still sticks.
   */
  .documents-layout.locked {
    grid-template-columns: minmax(0, 1fr);
    grid-template-rows: none;
    height: auto;
    max-width: 1200px;
    --documents-frame-max-height: 70vh;
  }
  .tree {
    min-width: 0;
    min-height: 0;
    overflow: auto;
  }
  section {
    display: flex;
    flex-direction: column;
    width: 100%;
    min-width: 0;
    min-height: 0;
    box-sizing: border-box;
  }
  section > :is(header, .toolbar, .notice) {
    flex: none;
  }
  .eyebrow {
    margin: 0;
    color: var(--muted);
    font-size: 13px;
    font-weight: 500;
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
  h1,
  h2 {
    margin: 0;
    color: var(--ink);
    font-size: 22px;
    font-weight: 600;
    overflow-wrap: anywhere;
  }
  .scope-note {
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
  button {
    min-height: 44px;
    box-sizing: border-box;
    padding: 0 0.75rem;
    border: 1px solid var(--border);
    border-radius: 8px;
    background: var(--surface);
    color: var(--ink);
    font: inherit;
    font-size: 14px;
  }
  input {
    width: 100%;
    border-radius: 4px;
    padding-left: 2.5rem;
    background: var(--paper);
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
