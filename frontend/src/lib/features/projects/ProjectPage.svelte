<script lang="ts">
  import { onMount, tick, untrack } from 'svelte';
  import { i18n } from '../../i18n/index.ts';
  import Icon from '../../shared/Icon.svelte';
  import DocumentsView from '../documents/DocumentsView.svelte';
  import type { LibraryRef } from '../documents/documents-api.ts';
  import type { createDocumentsState } from '../documents/documents-state.svelte.ts';
  import type { createProjectPageState } from './project-page-state.svelte.ts';
  import type { createProjectMembersAdminState } from './project-members-admin-state.svelte.ts';
  import AddMemberDialog from './AddMemberDialog.svelte';
  import ProjectConfirmDialog from './ProjectConfirmDialog.svelte';
  import type { AdminProjectMember } from './admin-projects-api.ts';
  import type { createConversationListState } from '../chat/conversation-list-state.svelte.ts';

  /**
   * One project: Overview, Documents, My conversations and Members tabs.
   *
   * `page` owns the overview, members and latest documents; `documents` is a Documents
   * owner created for this project's library, so the Documents tab cannot change library.
   * Both owners belong to WorkspacePage, which disposes them when the page closes.
   */
  let {
    page,
    documents,
    canAdmin = false,
    membersAdmin,
    initialTab = 'overview',
    onback,
    onunavailable,
    onnewchat,
    conversations,
    onopenconversation,
  }: {
    /** The user's own conversations in this project; the tab is shown only when given. */
    conversations?: ReturnType<typeof createConversationListState>;
    /** Open one conversation in Chat. */
    onopenconversation?: (id: string) => void;
    /** Start an empty chat whose first question creates a conversation in this project. */
    onnewchat?: (project: { id: string; name: string }) => void;
    page: ReturnType<typeof createProjectPageState>;
    documents: ReturnType<typeof createDocumentsState>;
    canAdmin?: boolean;
    /** Admin member management; given only to an administrator. The server checks each call. */
    membersAdmin?: ReturnType<typeof createProjectMembersAdminState>;
    /** Tab shown first; the page always opens on Overview from navigation. */
    initialTab?: 'overview' | 'documents' | 'conversations' | 'members';
    onback: () => void;
    /** Called when the Documents tab finds the project gone (404). */
    onunavailable: () => void;
  } = $props();

  type Tab = 'overview' | 'documents' | 'conversations' | 'members';
  const tabs = $derived<Tab[]>(
    conversations
      ? ['overview', 'documents', 'conversations', 'members']
      : ['overview', 'documents', 'members'],
  );
  // svelte-ignore state_referenced_locally
  let activeTab = $state<Tab>(initialTab);
  const tabButtons: Record<string, HTMLButtonElement | undefined> = {};

  const library = $derived({ type: 'project' as const, projectId: page.projectId });
  // Upload goes to this project while it is open; archived or not loaded hides upload.
  const uploadTarget = $derived.by((): LibraryRef | null => {
    const overview = page.overview;
    if (!overview || overview.archived) return null;
    const { id, code, name } = overview;
    return { type: 'project', project: { id, code, name, archived: false } };
  });
  const counts = $derived(page.overview?.documents);
  const statuses = ['ready', 'running', 'pending', 'failed'] as const;

  /** Return a failed document's error code only when it is a short machine code safe to show. */
  function safeErrorCode(document: { status: string; error_code: string | null }) {
    const code = document.error_code;
    return document.status === 'failed' && code !== null && /^[a-z0-9_]{1,64}$/.test(code)
      ? code
      : null;
  }

  let addOpen = $state(false);
  let removing = $state<AdminProjectMember | null>(null);
  let memberNotice = $state('');

  // Load the admin member list the first time the Members tab opens.
  $effect(() => {
    if (activeTab === 'members' && membersAdmin && !membersAdmin.loaded && !membersAdmin.loading)
      void membersAdmin.reload();
  });

  // Reload each time the tab opens: the user may have just chatted in this project.
  $effect(() => {
    if (activeTab === 'conversations' && conversations)
      untrack(() => void conversations.loadList());
  });

  const dateFormatter = $derived(
    new Intl.DateTimeFormat($i18n.locale, { year: 'numeric', month: '2-digit', day: '2-digit' }),
  );
  const dateTimeFormatter = $derived(
    new Intl.DateTimeFormat($i18n.locale, {
      year: 'numeric',
      month: '2-digit',
      day: '2-digit',
      hour: '2-digit',
      minute: '2-digit',
    }),
  );

  onMount(() => {
    if (!page.loaded && !page.loading) void page.reload();
  });

  // A 404 inside the Documents tab means the same as a 404 for the overview.
  $effect(() => {
    if (documents.error === 'project_unavailable') onunavailable();
  });

  /** Move between tabs with the arrow, Home and End keys (WAI-ARIA tabs pattern). */
  async function onTabKeydown(event: KeyboardEvent) {
    const index = tabs.indexOf(activeTab);
    let next: number;
    if (event.key === 'ArrowRight') next = (index + 1) % tabs.length;
    else if (event.key === 'ArrowLeft') next = (index - 1 + tabs.length) % tabs.length;
    else if (event.key === 'Home') next = 0;
    else if (event.key === 'End') next = tabs.length - 1;
    else return;
    event.preventDefault();
    activeTab = tabs[next];
    await tick();
    tabButtons[activeTab]?.focus();
  }
</script>

<section class="project-page" aria-labelledby="project-heading">
  <button class="back" type="button" onclick={onback}>
    <Icon name="chevron-right" />
    {$i18n.t('projectPage.back')}
  </button>
  <header>
    <h1 id="project-heading" data-view-heading tabindex="-1">
      {page.overview?.name ?? $i18n.t('workspace.projects')}
    </h1>
    {#if page.overview}
      <span class="code">{page.overview.code}</span>
      {#if page.overview.archived}
        <span class="badge">{$i18n.t('documents.libraries.archived')}</span>
      {/if}
      {#if onnewchat && activeTab === 'overview'}
        <!-- An archived project accepts no new chat (BE024-011 returns 409/404). -->
        <button
          class="primary new-chat"
          type="button"
          disabled={page.overview.archived}
          onclick={() => onnewchat({ id: page.overview!.id, name: page.overview!.name })}
          ><Icon name="chat" />{$i18n.t('projectPage.newChat')}</button
        >
      {/if}
    {/if}
  </header>

  {#if page.loading && !page.loaded}
    <p role="status">{$i18n.t('projectPage.loading')}</p>
  {:else if page.error && !page.loaded}
    <p class="error" role="alert">
      {$i18n.t('projectPage.loadFailed')}
      <button type="button" onclick={() => page.reload()}>{$i18n.t('common.retry')}</button>
    </p>
  {:else if page.overview}
    <div class="tabs" role="tablist" aria-label={$i18n.t('projectPage.tabs.label')}>
      {#each tabs as tab (tab)}
        <button
          bind:this={tabButtons[tab]}
          id={`project-tab-${tab}`}
          type="button"
          role="tab"
          aria-selected={activeTab === tab}
          aria-controls={`project-panel-${tab}`}
          tabindex={activeTab === tab ? 0 : -1}
          onclick={() => (activeTab = tab)}
          onkeydown={onTabKeydown}>{$i18n.t(`projectPage.tabs.${tab}`)}</button
        >
      {/each}
    </div>

    <div
      class="panel"
      id={`project-panel-${activeTab}`}
      role="tabpanel"
      aria-labelledby={`project-tab-${activeTab}`}
    >
      {#if activeTab === 'overview'}
        <dl class="facts">
          <div>
            <dt>{$i18n.t('projectPage.code')}</dt>
            <dd>{page.overview.code}</dd>
          </div>
          <div>
            <dt>{$i18n.t('projectPage.memberCount')}</dt>
            <dd>{page.overview.member_count}</dd>
          </div>
          <div class="wide">
            <dt>{$i18n.t('projectPage.description')}</dt>
            <dd class:muted={!page.overview.description.trim()}>
              {page.overview.description.trim() || $i18n.t('projectPage.noDescription')}
            </dd>
          </div>
        </dl>

        <h2>{$i18n.t('projectPage.documentCounts')}</h2>
        <p class="section-hint">{$i18n.t('projectPage.documentCountsHint')}</p>
        <ul class="counts">
          {#each statuses as status (status)}
            {@const count = counts?.[status] ?? 0}
            <li data-status={status} class:alert={status === 'failed' && count > 0}>
              <strong>{count}</strong>
              <span class="status"
                ><span class="dot" aria-hidden="true"></span>{$i18n.t(
                  `upload.status.${status}`,
                )}</span
              >
            </li>
          {/each}
        </ul>

        <h2>{$i18n.t('projectPage.latestDocuments')}</h2>
        {#if page.latest.length}
          <table class="latest">
            <thead>
              <tr>
                <th scope="col">{$i18n.t('documents.columns.title')}</th>
                <th scope="col">{$i18n.t('documents.columns.status')}</th>
                <th scope="col">{$i18n.t('documents.columns.uploadedAt')}</th>
              </tr>
            </thead>
            <tbody>
              {#each page.latest as document (document.document_id)}
                {@const errorCode = safeErrorCode(document)}
                <tr>
                  <td class="title">{document.title}</td>
                  <td>
                    <span class="status" data-status={document.status}
                      ><span class="dot" aria-hidden="true"></span>{$i18n.t(
                        `upload.status.${document.status}`,
                      )}</span
                    >
                    {#if errorCode}
                      <small class="error-code"
                        >{$i18n.t('upload.errorCode', { code: errorCode })}</small
                      >
                    {/if}
                  </td>
                  <td
                    ><time datetime={document.uploaded_at}
                      >{dateFormatter.format(new Date(document.uploaded_at))}</time
                    ></td
                  >
                </tr>
              {/each}
            </tbody>
          </table>
        {:else}
          <p class="muted">{$i18n.t('projectPage.noDocuments')}</p>
        {/if}
      {:else if activeTab === 'documents'}
        <DocumentsView {documents} {canAdmin} lockedLibrary={library} lockedTarget={uploadTarget} />
      {:else if activeTab === 'conversations' && conversations}
        {#snippet newChatButton()}
          {#if onnewchat}
            <button
              class="secondary"
              type="button"
              disabled={page.overview!.archived}
              onclick={() => onnewchat({ id: page.overview!.id, name: page.overview!.name })}
              ><Icon name="chat" size={16} />{$i18n.t('projectPage.newChat')}</button
            >
          {/if}
        {/snippet}
        {#if conversations.listError && !conversations.conversations.length}
          <p class="error" role="alert">
            {$i18n.t('projectPage.conversations.loadFailed')}
            <button type="button" onclick={() => conversations.loadList()}
              >{$i18n.t('common.retry')}</button
            >
          </p>
        {:else if conversations.listLoading && !conversations.conversations.length}
          <p role="status">{$i18n.t('projectPage.conversations.loading')}</p>
        {:else if conversations.conversations.length}
          <div class="conversation-tools">
            <!-- Pages load on demand, so "N+" until the last page is loaded. -->
            <span class="muted"
              >{$i18n.t(conversations.listCursor ? 'history.countMore' : 'history.count', {
                count: conversations.conversations.length,
              })} · {$i18n.t('projectPage.conversations.order')}</span
            >
            {@render newChatButton()}
          </div>
          <div class="conversation-table">
            <div class="conversation-head" aria-hidden="true">
              <span>{$i18n.t('history.columns.title')}</span>
              <span class="updated">{$i18n.t('history.columns.updated')}</span>
            </div>
            <ul>
              {#each conversations.conversations as item (item.id)}
                <li>
                  <button
                    class="conversation-link"
                    type="button"
                    title={item.title}
                    onclick={() => onopenconversation?.(item.id)}>{item.title}</button
                  >
                  <time class="updated" datetime={item.updated_at}
                    >{dateTimeFormatter.format(new Date(item.updated_at))}</time
                  >
                </li>
              {/each}
            </ul>
            {#if conversations.listCursor}
              <button
                class="more"
                type="button"
                disabled={conversations.listLoading}
                onclick={() => conversations.loadList(true)}
                >{$i18n.t('projectPage.conversations.more')}</button
              >
            {/if}
          </div>
        {:else}
          <div class="conversation-empty">
            <Icon name="chat" size={22} />
            <p class="empty-title">{$i18n.t('projectPage.conversations.emptyTitle')}</p>
            <p class="muted">{$i18n.t('projectPage.conversations.empty')}</p>
            {@render newChatButton()}
          </div>
        {/if}
      {:else if membersAdmin}
        <div class="member-tools">
          <p class="sr-only" role="status">{memberNotice}</p>
          <button
            class="add"
            type="button"
            disabled={membersAdmin.busy !== null || page.overview.archived}
            onclick={() => (addOpen = true)}
          >
            <Icon name="plus" size={18} />
            {$i18n.t('adminProjects.members.addTitle')}
          </button>
          {#if page.overview.archived}
            <span class="muted">{$i18n.t('adminProjects.members.archivedHint')}</span>
          {/if}
        </div>
        {#if membersAdmin.error && !membersAdmin.members.length}
          <p class="error" role="alert">
            {$i18n.t('adminProjects.members.loadFailed')}
            <button type="button" onclick={() => membersAdmin.reload()}
              >{$i18n.t('common.retry')}</button
            >
          </p>
        {:else if membersAdmin.loading && !membersAdmin.loaded}
          <p role="status">{$i18n.t('adminProjects.working')}</p>
        {:else if membersAdmin.members.length}
          <table class="members">
            <caption class="visually-hidden">{$i18n.t('projectPage.tabs.members')}</caption>
            <thead>
              <tr>
                <th scope="col">{$i18n.t('projectPage.members.name')}</th>
                <th scope="col">{$i18n.t('projectPage.members.email')}</th>
                <th scope="col">{$i18n.t('adminProjects.members.account')}</th>
                <th scope="col">{$i18n.t('adminProjects.members.addedAt')}</th>
                <th scope="col"
                  ><span class="visually-hidden">{$i18n.t('adminProjects.columns.actions')}</span
                  ></th
                >
              </tr>
            </thead>
            <tbody>
              {#each membersAdmin.members as member (member.id)}
                <tr>
                  <td>{member.display_name}</td>
                  <td>{member.email}</td>
                  <td class:muted={!member.is_active}>
                    {$i18n.t(
                      member.is_active
                        ? 'adminProjects.members.active'
                        : 'adminProjects.members.inactive',
                    )}
                  </td>
                  <td>
                    <time datetime={member.added_at}
                      >{dateFormatter.format(new Date(member.added_at))}</time
                    >
                  </td>
                  <td class="row-actions">
                    <button
                      type="button"
                      disabled={membersAdmin.busy !== null}
                      aria-label={$i18n.t('adminProjects.members.removeNamed', {
                        name: member.display_name,
                      })}
                      onclick={() => (removing = member)}
                      >{$i18n.t('adminProjects.members.remove')}</button
                    >
                  </td>
                </tr>
              {/each}
            </tbody>
          </table>
        {:else}
          <p class="muted">{$i18n.t('projectPage.members.empty')}</p>
        {/if}
        <AddMemberDialog open={addOpen} members={membersAdmin} onclose={() => (addOpen = false)} />
        <ProjectConfirmDialog
          open={removing !== null}
          title={$i18n.t('adminProjects.members.removeTitle')}
          description={removing
            ? $i18n.t('adminProjects.members.removeDescription', {
                name: removing.display_name,
                project: page.overview.name,
              })
            : ''}
          confirmLabel={$i18n.t('adminProjects.members.remove')}
          danger
          onclose={() => (removing = null)}
          onconfirm={async () => {
            const member = removing;
            if (!member) return { ok: false, code: 'unknown' };
            const result = await membersAdmin.remove(member.id);
            if (result.ok)
              memberNotice = $i18n.t('adminProjects.members.removed', {
                name: member.display_name,
              });
            return result;
          }}
        />
      {:else}
        {#if page.members.length}
          <table class="members">
            <caption class="visually-hidden">{$i18n.t('projectPage.tabs.members')}</caption>
            <thead>
              <tr>
                <th scope="col">{$i18n.t('projectPage.members.name')}</th>
                {#if canAdmin}<th scope="col">{$i18n.t('projectPage.members.email')}</th>{/if}
              </tr>
            </thead>
            <tbody>
              {#each page.members as member (member.id)}
                <tr>
                  <td>{member.display_name}</td>
                  {#if canAdmin}<td>{member.email ?? ''}</td>{/if}
                </tr>
              {/each}
            </tbody>
          </table>
        {:else}
          <p class="muted">{$i18n.t('projectPage.members.empty')}</p>
        {/if}
      {/if}
    </div>
  {/if}
</section>

<style>
  .project-page {
    max-width: 1200px;
    margin: 0 auto;
    padding: 24px;
    /* Status dots: same tones as the documents table (DocumentsTable.svelte). */
    --status-pending: var(--muted);
    --status-running: #85b7eb;
    --status-ready: #97c459;
    --status-failed: var(--error);
  }
  :global(.workspace-shell[data-theme='light']) .project-page {
    --status-running: #185fa5;
    --status-ready: #3b6d11;
  }
  .back {
    display: inline-flex;
    align-items: center;
    gap: 6px;
    min-height: 36px;
    padding: 6px 12px 6px 8px;
    border: 1px solid transparent;
    border-radius: 8px;
    background: transparent;
    color: var(--muted);
  }
  .back :global(svg) {
    transform: rotate(180deg);
  }
  .back:hover {
    color: var(--ink);
    border-color: var(--border);
  }
  header {
    display: flex;
    flex-wrap: wrap;
    align-items: baseline;
    gap: 12px;
    margin: 12px 0 20px;
  }
  h1 {
    margin: 0;
    font-size: 24px;
    overflow-wrap: anywhere;
  }
  h2 {
    margin: 28px 0 12px;
    font-size: 16px;
  }
  .code {
    color: var(--muted);
    font-size: 14px;
  }
  .new-chat {
    display: inline-flex;
    align-items: center;
    gap: 6px;
    min-height: 36px;
    margin-left: auto;
    align-self: center;
    padding: 6px 14px;
    border: 1px solid var(--accent);
    border-radius: 8px;
    background: var(--accent);
    color: var(--send-ink);
    font: inherit;
    font-size: 14px;
    cursor: pointer;
  }
  .new-chat:hover:not(:disabled) {
    border-color: var(--accent-hover);
    background: var(--accent-hover);
  }
  .new-chat:disabled {
    cursor: not-allowed;
    opacity: 0.55;
  }
  .badge {
    padding: 2px 8px;
    border: 1px solid var(--border);
    border-radius: 4px;
    color: var(--muted);
    font-size: 12px;
  }
  .tabs {
    display: flex;
    gap: 4px;
    border-bottom: 1px solid var(--border);
  }
  [role='tab'] {
    min-height: 40px;
    padding: 8px 16px;
    border: 0;
    border-bottom: 2px solid transparent;
    background: transparent;
    color: var(--muted);
  }
  [role='tab'][aria-selected='true'] {
    border-bottom-color: var(--ink);
    color: var(--ink);
    font-weight: 600;
  }
  .panel {
    padding-top: 20px;
  }
  .facts {
    display: grid;
    grid-template-columns: repeat(2, minmax(0, 220px)) 1fr;
    gap: 16px;
    margin: 0;
  }
  .facts dt {
    color: var(--muted);
    font-size: 13px;
  }
  .facts dd {
    margin: 4px 0 0;
    overflow-wrap: anywhere;
    white-space: pre-line;
  }
  .counts {
    display: grid;
    grid-template-columns: repeat(4, minmax(0, 160px));
    gap: 12px;
    padding: 0;
    list-style: none;
  }
  .counts li {
    display: grid;
    gap: 4px;
    padding: 12px 16px;
    border: 1px solid var(--border);
    border-radius: 4px;
    background: var(--surface);
  }
  .counts strong {
    font-size: 22px;
  }
  .counts .status,
  .section-hint,
  .muted {
    color: var(--muted);
  }
  .section-hint {
    margin: -4px 0 0;
    font-size: 13px;
  }
  /* A failed count above zero stands out so it is not read as a ready document. */
  /* Each card's border takes its status dot colour. */
  .counts li[data-status='pending'] {
    border-color: var(--status-pending);
  }
  .counts li[data-status='running'] {
    border-color: var(--status-running);
  }
  .counts li[data-status='ready'] {
    border-color: var(--status-ready);
  }
  .counts li[data-status='failed'] {
    border-color: var(--status-failed);
  }
  .counts li.alert strong {
    color: var(--error);
  }
  /* Status dots match the documents table (DocumentsTable.svelte). */
  .status {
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
  [data-status='running'] .dot {
    background: var(--status-running);
  }
  [data-status='ready'] .dot {
    background: var(--status-ready);
  }
  [data-status='failed'] .dot {
    background: var(--status-failed);
  }
  .latest .status[data-status='failed'] {
    color: var(--error);
  }
  .error-code {
    display: block;
    padding-left: calc(8px + 0.5rem);
    color: var(--muted);
    font-size: 12px;
  }
  .latest {
    width: 100%;
    table-layout: fixed;
    border-collapse: collapse;
  }
  .latest th {
    color: var(--muted);
    font-size: 13px;
    font-weight: 600;
    text-align: left;
  }
  .latest th:nth-child(2) {
    width: 200px;
  }
  .latest th:nth-child(3) {
    width: 120px;
  }
  .latest th,
  .latest td {
    padding: 10px 12px 10px 0;
    border-bottom: 1px solid var(--border);
    vertical-align: top;
  }
  /* My conversations tab: toolbar, bordered list and empty state (mockup 2026-12-11). */
  .conversation-tools {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 12px;
    margin-bottom: 12px;
    font-size: 13px;
  }
  .secondary {
    display: inline-flex;
    align-items: center;
    gap: 6px;
    min-height: 36px;
    padding: 6px 14px;
    border: 1px solid var(--border);
    border-radius: 8px;
    background: var(--surface);
    color: var(--ink);
    font: inherit;
    font-size: 14px;
    cursor: pointer;
  }
  .secondary:hover:not(:disabled) {
    background: var(--soft);
  }
  .secondary:disabled {
    cursor: not-allowed;
    opacity: 0.55;
  }
  .conversation-table {
    border: 1px solid var(--border);
    border-radius: 4px;
  }
  .conversation-table ul {
    margin: 0;
    padding: 0;
    list-style: none;
  }
  .conversation-head,
  .conversation-table li {
    display: flex;
    align-items: center;
    gap: 12px;
    padding: 0 12px 0 4px;
  }
  .conversation-head {
    min-height: 36px;
    padding-left: 12px;
    color: var(--muted);
    font-size: 12px;
  }
  .conversation-head span:first-child {
    flex: 1;
  }
  .conversation-table li {
    min-height: 44px;
    border-top: 1px solid var(--border);
  }
  .conversation-table li:hover {
    background: var(--soft);
  }
  .updated {
    flex: none;
    width: 136px;
    text-align: right;
  }
  time.updated {
    color: var(--muted);
    font-size: 13px;
    font-variant-numeric: tabular-nums;
  }
  .conversation-link {
    flex: 1;
    overflow: hidden;
    min-width: 0;
    min-height: 36px;
    padding: 6px 8px;
    border: 0;
    border-radius: 8px;
    background: transparent;
    color: var(--ink);
    font: inherit;
    text-align: left;
    text-overflow: ellipsis;
    white-space: nowrap;
    cursor: pointer;
  }
  .more {
    width: 100%;
    min-height: 40px;
    border: 0;
    border-top: 1px solid var(--border);
    border-radius: 0 0 4px 4px;
    background: transparent;
    color: var(--muted);
    font: inherit;
    cursor: pointer;
  }
  .more:hover:not(:disabled) {
    background: var(--soft);
  }
  .conversation-empty {
    display: grid;
    justify-items: center;
    gap: 6px;
    padding: 28px 16px;
    border: 1px dashed var(--border);
    border-radius: 4px;
    color: var(--muted);
    text-align: center;
  }
  .conversation-empty p {
    margin: 0;
  }
  .conversation-empty .empty-title {
    color: var(--ink);
    font-weight: 600;
  }
  .conversation-empty .secondary {
    margin-top: 8px;
  }
  .latest .title {
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
  .latest time {
    color: var(--muted);
  }
  .member-tools {
    display: flex;
    align-items: center;
    gap: 12px;
    margin-bottom: 12px;
  }
  .member-tools .add,
  .row-actions button,
  .error button {
    display: inline-flex;
    align-items: center;
    gap: 6px;
    min-height: 36px;
    padding: 6px 14px;
    border: 1px solid var(--border);
    border-radius: 8px;
    background: var(--surface);
    color: var(--ink);
    font: inherit;
  }
  .member-tools .add:disabled,
  .row-actions button:disabled {
    opacity: 0.55;
  }
  .row-actions {
    text-align: right;
  }
  .sr-only {
    position: absolute;
    width: 1px;
    height: 1px;
    overflow: hidden;
    clip: rect(0 0 0 0);
    white-space: nowrap;
  }
  .members {
    width: 100%;
    border-collapse: collapse;
  }
  .members th,
  .members td {
    padding: 10px 12px;
    border-bottom: 1px solid var(--border);
    text-align: left;
    overflow-wrap: anywhere;
  }
  .members th {
    color: var(--muted);
    font-size: 13px;
    font-weight: 600;
  }
  .error {
    color: var(--error);
  }
  .error button {
    margin-left: 8px;
  }
  .visually-hidden {
    position: absolute;
    width: 1px;
    height: 1px;
    overflow: hidden;
    clip: rect(0 0 0 0);
    white-space: nowrap;
  }
</style>
