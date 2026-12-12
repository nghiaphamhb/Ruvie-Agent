<script lang="ts">
  import { onMount, tick, untrack } from 'svelte';
  import { i18n } from '../../i18n/index.ts';
  import Icon from '../../shared/Icon.svelte';
  import DocumentsView from '../documents/DocumentsView.svelte';
  import DocumentsTable from '../documents/DocumentsTable.svelte';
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
    currentUserId,
  }: {
    /** The signed-in user's ID, to mark their own row in the members table. Display only. */
    currentUserId?: string;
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

  /** First letter of a display name for its avatar (a whole emoji or accented letter). */
  function initial(name: string) {
    return (Array.from(name.trim())[0] ?? '?').toLocaleUpperCase($i18n.locale);
  }

  /** Open a tab from inside a panel and move focus to its tab button. */
  async function selectTab(tab: Tab) {
    activeTab = tab;
    await tick();
    tabButtons[tab]?.focus();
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

  const timeFormatter = $derived(
    new Intl.DateTimeFormat($i18n.locale, { hour: '2-digit', minute: '2-digit' }),
  );
  const thisYearFormatter = $derived(
    new Intl.DateTimeFormat($i18n.locale, {
      month: 'short',
      day: 'numeric',
      hour: '2-digit',
      minute: '2-digit',
    }),
  );

  /**
   * Short date for a conversation row: "today, 14:20", the day and month this year, and
   * the full date for older years. The cell's tooltip always shows the full date.
   */
  function compactDate(value: string, now = new Date()): string {
    const date = new Date(value);
    if (date.toDateString() === now.toDateString())
      return $i18n.t('projectPage.conversations.today', { time: timeFormatter.format(date) });
    if (date.getFullYear() === now.getFullYear()) return thisYearFormatter.format(date);
    return dateTimeFormatter.format(date);
  }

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

<!-- Name cell: initial avatar, name ("you" on the current user's row), email below. -->
{#snippet memberCell(id: string, name: string, email: string | null | undefined)}
  <span class="user-cell"
    ><span class="avatar" aria-hidden="true">{initial(name)}</span><span class="user-text"
      ><span class="user-name"
        >{name}{#if id === currentUserId}<span class="you">{` (${$i18n.t('admin.you')})`}</span
          >{/if}</span
      >{#if email}<span class="user-email">{email}</span>{/if}</span
    ></span
  >
{/snippet}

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

        <div class="section-head">
          <h2>{$i18n.t('projectPage.latestDocuments')}</h2>
          {#if page.latest.length}
            <button
              class="secondary all-documents"
              type="button"
              onclick={() => selectTab('documents')}
              >{$i18n.t('projectPage.allDocuments')}<Icon name="chevron-right" size={16} /></button
            >
          {/if}
        </div>
        {#if page.latest.length}
          <!-- The same table as the Documents tab, as a short preview. -->
          <div class="latest">
            <DocumentsTable
              items={page.latest}
              loaded
              loading={false}
              loadingMore={false}
              error={null}
              filtered={false}
              hasMore={false}
              onretry={() => page.reload()}
              onloadmore={() => {}}
              compact
            />
          </div>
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
            <table>
              <caption class="visually-hidden">{$i18n.t('projectPage.tabs.conversations')}</caption>
              <thead>
                <tr>
                  <th scope="col">{$i18n.t('history.columns.title')}</th>
                  <th scope="col" class="updated">{$i18n.t('history.columns.updated')}</th>
                </tr>
              </thead>
              <tbody>
                {#each conversations.conversations as item (item.id)}
                  <tr>
                    <td>
                      <button
                        class="conversation-link"
                        type="button"
                        title={item.title}
                        onclick={() => onopenconversation?.(item.id)}
                        ><Icon name="chat" size={16} /><span class="conversation-title"
                          >{item.title}</span
                        ></button
                      >
                    </td>
                    <td class="updated">
                      <time
                        datetime={item.updated_at}
                        title={dateTimeFormatter.format(new Date(item.updated_at))}
                        >{compactDate(item.updated_at)}</time
                      >
                    </td>
                  </tr>
                {/each}
              </tbody>
            </table>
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
          {#if membersAdmin.members.length}
            <span class="muted member-count"
              >{$i18n.t('projectPage.members.count', { count: membersAdmin.members.length })}</span
            >
          {/if}
          {#if page.overview.archived}
            <span class="muted">{$i18n.t('adminProjects.members.archivedHint')}</span>
          {/if}
          <button
            class="add"
            type="button"
            disabled={membersAdmin.busy !== null || page.overview.archived}
            onclick={() => (addOpen = true)}
          >
            <Icon name="plus" size={18} />
            {$i18n.t('adminProjects.members.addTitle')}
          </button>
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
          <div class="members-frame">
            <table class="members admin">
              <caption class="visually-hidden">{$i18n.t('projectPage.tabs.members')}</caption>
              <thead>
                <tr>
                  <th scope="col">{$i18n.t('projectPage.members.name')}</th>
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
                  <tr class:inactive={!member.is_active}>
                    <td>{@render memberCell(member.id, member.display_name, member.email)}</td>
                    <td>
                      <span class="with-icon account" class:active={member.is_active}
                        ><Icon
                          name={member.is_active ? 'circle-check' : 'lock'}
                          size={16}
                        />{$i18n.t(
                          member.is_active
                            ? 'adminProjects.members.active'
                            : 'adminProjects.members.inactive',
                        )}</span
                      >
                    </td>
                    <td class="muted">
                      <time datetime={member.added_at}
                        >{dateFormatter.format(new Date(member.added_at))}</time
                      >
                    </td>
                    <td class="row-actions">
                      <button
                        class="icon-action danger"
                        type="button"
                        disabled={membersAdmin.busy !== null}
                        aria-label={$i18n.t('adminProjects.members.removeNamed', {
                          name: member.display_name,
                        })}
                        title={$i18n.t('adminProjects.members.remove')}
                        onclick={() => (removing = member)}
                        ><Icon name="user-minus" size={18} /></button
                      >
                    </td>
                  </tr>
                {/each}
              </tbody>
            </table>
          </div>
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
          <p class="muted member-count">
            {$i18n.t('projectPage.members.count', { count: page.members.length })}
          </p>
          <div class="members-frame">
            <table class="members">
              <caption class="visually-hidden">{$i18n.t('projectPage.tabs.members')}</caption>
              <thead>
                <tr>
                  <th scope="col">{$i18n.t('projectPage.members.name')}</th>
                </tr>
              </thead>
              <tbody>
                {#each page.members as member (member.id)}
                  <tr>
                    <td
                      >{@render memberCell(
                        member.id,
                        member.display_name,
                        canAdmin ? member.email : null,
                      )}</td
                    >
                  </tr>
                {/each}
              </tbody>
            </table>
          </div>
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
    /* White button like the other project page actions (mockup 2026-12-12). */
    border: 1px solid var(--border);
    border-radius: 8px;
    background: var(--surface);
    color: var(--ink);
    font: inherit;
    font-size: 14px;
    cursor: pointer;
  }
  .new-chat:hover:not(:disabled) {
    background: var(--soft);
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
  /* "Latest documents" heading with the link to the Documents tab on the right. */
  .section-head {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 12px;
    margin: 28px 0 12px;
  }
  .section-head h2 {
    margin: 0;
  }
  .all-documents {
    min-height: 32px;
    padding: 4px 10px 4px 12px;
    font-size: 13px;
  }
  .latest {
    display: flex;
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
  .conversation-table {
    overflow: hidden;
    background: var(--surface);
  }
  .conversation-table table {
    width: 100%;
    table-layout: fixed;
    border-collapse: collapse;
  }
  .conversation-table th {
    padding: 10px 16px;
    border-bottom: 1px solid var(--border);
    color: var(--muted);
    font-size: 13px;
    font-weight: 600;
    text-align: left;
  }
  .conversation-table td {
    padding: 0 16px 0 8px;
    border-bottom: 1px solid var(--border);
  }
  .conversation-table tbody tr:last-child td {
    border-bottom: 0;
  }
  .conversation-table tbody tr:hover td {
    background: var(--soft);
  }
  .conversation-table .updated {
    width: 160px;
    padding-right: 16px;
    text-align: right;
  }
  .conversation-table td.updated {
    color: var(--muted);
    font-size: 13px;
    font-variant-numeric: tabular-nums;
    white-space: nowrap;
  }
  .conversation-link {
    display: flex;
    align-items: center;
    gap: 10px;
    width: 100%;
    min-height: 44px;
    padding: 6px 8px;
    border: 0;
    border-radius: 8px;
    background: transparent;
    color: var(--ink);
    font: inherit;
    text-align: left;
    cursor: pointer;
  }
  .conversation-link :global(svg) {
    flex: none;
    color: var(--muted);
  }
  .conversation-title {
    min-width: 0;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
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
  .member-tools {
    display: flex;
    align-items: center;
    gap: 12px;
    margin-bottom: 12px;
  }
  .member-tools .add {
    margin-left: auto;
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
  /* Members tables: framed like the admin Users table (mockup 2026-12-12). */
  .members-frame {
    border: 1px solid var(--border);
    border-radius: 4px;
    background: var(--surface);
    overflow: hidden;
  }
  .members {
    width: 100%;
    table-layout: fixed;
    border-collapse: collapse;
  }
  .members th,
  .members td {
    padding: 10px 12px;
    border-bottom: 1px solid var(--border);
    text-align: left;
    vertical-align: middle;
  }
  .members th:first-child,
  .members td:first-child {
    padding-left: 16px;
  }
  .members tbody tr:last-child td {
    border-bottom: 0;
  }
  .members th {
    color: var(--muted);
    font-size: 13px;
    font-weight: 600;
  }
  .members.admin th:nth-child(2) {
    width: 24%;
  }
  .members.admin th:nth-child(3) {
    width: 18%;
  }
  .members.admin th:nth-child(4) {
    width: 72px;
  }
  .member-count {
    margin: 0 0 12px;
    font-size: 13px;
  }
  .member-tools .member-count {
    margin: 0;
  }
  .user-cell {
    display: flex;
    align-items: center;
    gap: 10px;
    min-width: 0;
  }
  .avatar {
    display: grid;
    flex: none;
    place-items: center;
    width: 32px;
    height: 32px;
    border-radius: 50%;
    background: var(--soft);
    color: var(--muted);
    font-size: 13px;
    font-weight: 600;
  }
  .user-text {
    display: grid;
    min-width: 0;
  }
  .user-name,
  .user-email {
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
  .user-email,
  .you {
    color: var(--muted);
    font-size: 13px;
  }
  tr.inactive .user-name {
    color: var(--muted);
  }
  .with-icon {
    display: inline-flex;
    align-items: center;
    gap: 6px;
  }
  .with-icon :global(svg) {
    flex: none;
  }
  .account {
    color: #b91c1c;
  }
  .account.active {
    color: #15803d;
  }
  :global([data-theme='dark']) .account {
    color: #fda4af;
  }
  :global([data-theme='dark']) .account.active {
    color: #86efac;
  }
  /* Icon-only remove, like the admin Projects row actions. */
  .row-actions .icon-action {
    display: inline-grid;
    place-items: center;
    width: 36px;
    min-height: 36px;
    padding: 0;
  }
  .row-actions .icon-action.danger {
    color: #b91c1c;
  }
  :global([data-theme='dark']) .row-actions .icon-action.danger {
    color: #fda4af;
  }
  .row-actions .icon-action:hover:not(:disabled) {
    background: var(--soft);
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
  /*
   * Page actions (new chat, add members): the colours and text style of "Add document"
   * on the Documents page (DocumentsView.svelte `.primary`); sizes stay as they were.
   * "All documents" keeps the plain surface button.
   */
  .new-chat,
  .secondary:not(.all-documents),
  .member-tools .add {
    border-color: var(--accent);
    background: var(--accent);
    color: var(--send-ink);
    font-weight: 600;
  }
  .new-chat:hover:not(:disabled),
  .secondary:not(.all-documents):hover:not(:disabled),
  .member-tools .add:hover:not(:disabled) {
    border-color: var(--accent-hover);
    background: var(--accent-hover);
  }
</style>
