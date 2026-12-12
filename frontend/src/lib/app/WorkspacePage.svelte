<script lang="ts">
  import { i18n } from '../i18n/index.ts';
  import { toast } from 'svelte-sonner';
  import ModelSelector from '../features/ai/models/ModelSelector.svelte';
  import Icon from '../shared/Icon.svelte';
  import type { UiMessage } from '../i18n/messages.ts';
  import { onDestroy, onMount, tick, untrack } from 'svelte';
  import { getAuthSession, type AuthUser } from '../features/auth/auth-api.ts';
  import { startPresence } from '../features/auth/presence.ts';
  import { message } from '../i18n/messages.ts';
  import { createChatState } from '../features/chat/chat-state.svelte.ts';
  import { createProjectsState } from '../features/projects/projects-state.svelte.ts';
  import DocumentsView from '../features/documents/DocumentsView.svelte';
  import { createDocumentsState } from '../features/documents/documents-state.svelte.ts';
  import type { LibraryRef } from '../features/documents/documents-api.ts';
  import ProjectPage from '../features/projects/ProjectPage.svelte';
  import { createProjectPageState } from '../features/projects/project-page-state.svelte.ts';
  import { createProjectMembersAdminState } from '../features/projects/project-members-admin-state.svelte.ts';
  import { createLlmState } from '../features/ai/models/models-state.svelte.ts';
  import { createOrganizationLlmState } from '../features/ai/connections/organization-llm-state.svelte.ts';
  import { createEmbeddingState } from '../features/ai/connections/embedding-state.svelte.ts';
  import ProjectsView from '../features/projects/ProjectsView.svelte';
  import FeaturePlaceholder from '../shared/FeaturePlaceholder.svelte';
  import AppSidebar from './layout/AppSidebar.svelte';
  import {
    viewLabels,
    workspaceViewUrl,
    isAdminView,
    type AdminView,
    conversationUrl,
    readWorkspaceLocation,
    type WorkspaceView,
  } from './navigation.ts';
  import WorkspaceShell from './layout/WorkspaceShell.svelte';
  import SettingsPanel from '../features/settings/SettingsPanel.svelte';
  import { createThemeState } from '../features/settings/theme.ts';
  import ChatControlsPanel from '../features/chat/ChatControlsPanel.svelte';
  import ConversationList from '../features/chat/ConversationList.svelte';
  import ProjectFilterMenu from '../features/chat/ProjectFilterMenu.svelte';
  import { createConversationListState } from '../features/chat/conversation-list-state.svelte.ts';
  import SurfaceDialog from '../shared/SurfaceDialog.svelte';
  import ChatView from '../features/chat/ChatView.svelte';
  let {
    authUser,
    csrfToken,
    authBusy,
    authError,
    onlogout,
    onexpired,
  }: {
    authUser: AuthUser;
    csrfToken: string;
    authBusy: boolean;
    authError: UiMessage | null;
    onlogout: () => void;
    onexpired: (notice?: UiMessage) => void;
  } = $props();
  let activeView = $state<WorkspaceView>('chat'),
    sidebarCollapsed = $state(false);
  let retainedAdminView = $state<AdminView | null>(null);

  // The admin area is a separate chunk, loaded only when an administrator opens an admin
  // view; other users never download it. Once loaded, the component renders at once.
  // A browser remembers a failed import() for the page's lifetime, so after a failure
  // only reloading the page can load it again.
  type AdminAreaComponent = (typeof import('./AdminArea.svelte'))['default'];
  let AdminArea = $state<AdminAreaComponent | null>(null);
  let adminAreaFailed = $state(false);
  let adminAreaLoad: Promise<void> | null = null;
  /** Load the admin chunk once per page; never rejects. */
  function loadAdminArea(): Promise<void> {
    adminAreaLoad ??= import('./AdminArea.svelte').then(
      (module) => {
        AdminArea = module.default;
      },
      () => {
        adminAreaFailed = true;
      },
    );
    return adminAreaLoad;
  }
  // Where the project page's back button returns: the Projects list or Admin → Projects.
  let projectReturnView = $state<'projects' | 'admin-projects'>('projects');
  let accountName = $state(untrack(() => authUser.display_name));
  let controlsOpen = $state(false);

  let adminRevoked = $state(false);
  const canAdmin = $derived(authUser.system_role === 'admin' && !adminRevoked);
  let navigationNotice = $state<UiMessage | null>(null);
  // Navigation reads can finish after logout or a newer Back/Forward action.
  let navigationGeneration = 0,
    viewRestoreSequence = 0;
  let chatNotice = $state<{ key: 'chat.configureModel' | 'chat.modelsLoading'; id: number } | null>(
    null,
  );
  let noticeId = 0;
  function showChatNotice(key: 'chat.configureModel' | 'chat.modelsLoading') {
    chatNotice = { key, id: ++noticeId };
  }
  $effect(() => {
    const notice = chatNotice;
    if (!notice) return;
    toast.error($i18n.t(notice.key), {
      id: 'chat-model-notice',
      onDismiss: () => {
        chatNotice = null;
      },
      onAutoClose: () => {
        chatNotice = null;
      },
    });
  });
  onDestroy(() => toast.dismiss('chat-model-notice'));
  function submitChat(event: SubmitEvent) {
    event.preventDefault();
    if (authBusy || chat.busy || !chat.draft.trim()) return;
    if (llm.loading || llm.modelBusy) {
      showChatNotice('chat.modelsLoading');
      return;
    }
    void chat.submit();
  }
  let selectedModel = $derived(
    llm.catalog?.selection_required
      ? undefined
      : llm.catalog?.models.find((model) => model.id === llm.catalog?.selected_model_id),
  );
  let expired = false,
    workspaceDisposed = false;
  let presence: ReturnType<typeof startPresence> | undefined;
  const sessionCsrf = untrack(() => csrfToken);
  const theme = createThemeState(untrack(() => authUser.id));
  const llm = createLlmState({
    csrfToken: sessionCsrf,
    onexpired: clearSession,
    isLocked: () => chat.busy || authBusy,
  });
  const organizationLlm = createOrganizationLlmState({
    csrfToken: sessionCsrf,
    onexpired: clearSession,
    onforbidden: () => {
      void lostAdminAccess();
    },
    onapplied: () => {
      void llm.reloadConnection();
    },
  });
  let aiConnection = $state<'reply' | 'embedding'>('reply');
  const embedding = createEmbeddingState({
    csrfToken: sessionCsrf,
    onexpired: clearSession,
    onforbidden: () => {
      void lostAdminAccess();
    },
    onapplied: () => {},
  });
  const chat = createChatState({
    csrfToken: sessionCsrf,
    onaccepted: (id) => setConversationUrl(id, 'replace'),
    onexpired: clearSession,
    getCatalog: () => llm.catalog,
    isLocked: () => llm.loading || llm.modelBusy || authBusy,
    onMissingModel: () => showChatNotice('chat.configureModel'),
    onModelUnavailable: () => {
      void llm.reloadModels();
    },
  });
  const projects = createProjectsState({ onexpired: clearSession });
  // History view list: separate from the sidebar list so its project filter
  // never changes the sidebar. Rename/delete go through the chat owner.
  const historyList = createConversationListState({
    csrfToken: sessionCsrf,
    onexpired: clearSession,
    actions: chat,
  });
  // Shown after the History count while a library filter is active.
  const historyFilterName = $derived.by(() => {
    const library = historyList.library;
    if (library.type === 'company') return $i18n.t('documents.libraries.company');
    if (library.type === 'project')
      return projects.projects.find((project) => project.id === library.projectId)?.name ?? '';
    return '';
  });
  const documents = createDocumentsState({
    csrfToken: sessionCsrf,
    onexpired: clearSession,
    onadminrequired: () => {
      void verifyUploadAccess();
    },
    // An upload target project was archived or purged: the library tree must catch up.
    onprojectsstale: () => void projects.reload(),
    ondocumentschanged: (library) => projectDocumentsChanged(library),
  });
  /** Reload the open project's overview (counts, latest documents) when its documents change. */
  function projectDocumentsChanged(library: LibraryRef) {
    if (library.type === 'project' && library.project.id === projectPage?.projectId) {
      void projectPage.reload();
    }
  }
  // The open project page owns two request owners; both are replaced when the project changes.
  let projectPage = $state<ReturnType<typeof createProjectPageState> | null>(null);
  let projectDocuments = $state<ReturnType<typeof createDocumentsState> | null>(null);
  // Admin member management for the open project; created only for an administrator.
  let projectMembersAdmin = $state<ReturnType<typeof createProjectMembersAdminState> | null>(null);
  // The user's own conversations in the open project (tab "My conversations").
  let projectConversations = $state<ReturnType<typeof createConversationListState> | null>(null);
  /** Create the owners of one project page, unless that project is already open. */
  function openProjectPage(projectId: string) {
    if (projectPage?.projectId === projectId) return;
    closeProjectPage();
    projectPage = createProjectPageState({
      projectId,
      onexpired: clearSession,
      onunavailable: () => void projectUnavailable(),
    });
    projectDocuments = createDocumentsState({
      csrfToken: sessionCsrf,
      onexpired: clearSession,
      library: { type: 'project', projectId },
      onadminrequired: () => {
        void verifyUploadAccess();
      },
      // The project was archived or purged during an upload: reload the overview (which
      // hides upload, or reports the project unavailable) and the library tree.
      onprojectsstale: () => {
        void projects.reload();
        void projectPage?.reload();
      },
      ondocumentschanged: (library) => projectDocumentsChanged(library),
    });
    projectConversations = createConversationListState({
      csrfToken: sessionCsrf,
      onexpired: clearSession,
      projectId,
      actions: chat,
    });
    if (canAdmin) {
      projectMembersAdmin = createProjectMembersAdminState({
        projectId,
        csrfToken: sessionCsrf,
        onexpired: clearSession,
        onforbidden: () => void lostAdminAccess(),
        onunavailable: () => void projectUnavailable(),
        // The overview shows the member count, so it reloads after a change.
        onchanged: () => void projectPage?.reload(),
      });
    }
  }
  function closeProjectPage() {
    projectPage?.dispose();
    projectDocuments?.dispose();
    projectMembersAdmin?.dispose();
    projectConversations?.dispose();
    projectPage = null;
    projectDocuments = null;
    projectMembersAdmin = null;
    projectConversations = null;
  }
  /** The server no longer lets this user open the project: go back to Projects. */
  async function projectUnavailable() {
    closeProjectPage();
    void projects.reload();
    await selectView('projects', 'replace');
    navigationNotice = message('projectPage.unavailable');
  }
  // A lost admin role drops the upload draft even while Documents is not the open view.
  // Only canAdmin is tracked; the owner's own state must not re-run this effect.
  $effect(() => {
    if (!canAdmin)
      untrack(() => {
        documents.discardUpload();
        projectDocuments?.discardUpload();
      });
  });
  /** Invalidate all request owners before App removes this account's workspace. */
  function dispose() {
    workspaceDisposed = true;
    finishSwitch(false);
    presence?.dispose();
    navigationGeneration++;
    viewRestoreSequence++;
    chat.dispose();
    historyList.dispose();
    projects.dispose();
    documents.dispose();
    closeProjectPage();
    llm.dispose();
    organizationLlm.dispose();
    embedding.dispose();
    theme.dispose();
  }
  function clearSession(notice?: UiMessage) {
    if (expired) return;
    expired = true;
    dispose();
    onexpired(notice);
  }
  onMount(() => {
    presence = startPresence(sessionCsrf, clearSession);
    const updateAccount = (event: Event) => {
      const user = (
        event as CustomEvent<{
          id: string;
          display_name: string;
          system_role: 'user' | 'admin';
          password_changed?: boolean;
        }>
      ).detail;
      if (user?.id !== authUser.id) return;
      if (user.password_changed) {
        clearSession();
        return;
      }
      if (typeof user.display_name === 'string') accountName = user.display_name;
      if (user.system_role === 'user' && authUser.system_role === 'admin') lostAdminAccess();
    };
    window.addEventListener('ruvie:account-updated', updateAccount);
    void restoreView(false);
    void projects.reload();
    void llm.initialize();
    void chat.loadList();
    return () => window.removeEventListener('ruvie:account-updated', updateAccount);
  });
  onDestroy(dispose);
  function toggleSidebar() {
    sidebarCollapsed = !sidebarCollapsed;
  }
  function openSettings() {
    void selectView('settings');
  }
  function closeControls() {
    controlsOpen = false;
    document.querySelector<HTMLButtonElement>('.chat-controls-trigger')?.focus();
  }
  /** View query selects presentation only; fresh server identity gates admin mounting. */
  async function selectView(
    view: WorkspaceView,
    mode: 'push' | 'replace' = 'push',
    moveFocus = true,
    restoring = false,
    projectId: string | null = null,
  ) {
    if (expired || workspaceDisposed) return;
    if (!restoring) viewRestoreSequence++;
    const current = ++navigationGeneration;
    navigationNotice = null;
    if (isAdminView(view)) {
      if (!canAdmin) {
        view = 'chat';
        mode = 'replace';
        navigationNotice = message('admin.errors.admin_required');
      } else {
        try {
          const session = await getAuthSession();
          if (current !== navigationGeneration || expired) return;
          if (!session || session.user.id !== authUser.id || session.csrf_token !== sessionCsrf) {
            clearSession();
            return;
          }
          if (session.user.system_role !== 'admin') {
            adminRevoked = true;
            view = 'chat';
            mode = 'replace';
            navigationNotice = message('admin.errors.admin_required');
          }
        } catch {
          if (current !== navigationGeneration || expired) return;
          view = 'chat';
          mode = 'replace';
          navigationNotice = message('admin.errors.sessionCheck');
        }
      }
    }
    if (view === 'project') {
      if (projectId) openProjectPage(projectId);
      else view = 'projects';
    } else if (view !== 'settings') {
      closeProjectPage();
    }
    const url = workspaceViewUrl(
      window.location.href,
      view,
      view === 'project' ? (projectPage?.projectId ?? null) : null,
    );
    if (url.href !== window.location.href) {
      if (mode === 'replace') history.replaceState({}, '', url);
      else history.pushState({}, '', url);
    }
    // Personal settings preserve an open admin form; other destinations dispose it.
    if (isAdminView(view)) retainedAdminView = view;
    else if (view !== 'settings') retainedAdminView = null;
    // The History view may be stale after chatting elsewhere, so it reloads on entry.
    if (view === 'history' && activeView !== 'history') void historyList.loadList();
    activeView = view;
    // The admin area loads on first use; wait for it so its heading can take focus.
    // A failed load shows its own alert, so navigation still finishes.
    if (isAdminView(view) && !AdminArea) await loadAdminArea();
    await tick();
    if (!moveFocus || current !== navigationGeneration || expired) return;
    const heading = [
      ...document.querySelectorAll<HTMLElement>(
        '.view-panel:not([hidden]) [data-view-heading],.view-panel:not([hidden]) #question',
      ),
    ].find((element) => element.getClientRects().length > 0);
    heading?.focus();
  }
  function setConversationUrl(id: string, mode: 'push' | 'replace' = 'push') {
    const url = conversationUrl(window.location.href, id);
    if (url.href !== window.location.href) {
      if (mode === 'push') history.pushState({}, '', url);
      else history.replaceState({}, '', url);
    }
  }
  let switchConfirm = $state(false);
  let resolveSwitch: ((proceed: boolean) => void) | null = null;
  function finishSwitch(proceed: boolean) {
    switchConfirm = false;
    resolveSwitch?.(proceed);
    resolveSwitch = null;
  }
  async function maySwitch() {
    if (workspaceDisposed || expired) return false;
    if (!chat.busy) return true;
    if (resolveSwitch) return false;
    const proceed = await new Promise<boolean>((resolve) => {
      resolveSwitch = resolve;
      switchConfirm = true;
    });
    if (!proceed) return false;
    await chat.stop();
    return !chat.busy && !expired && !workspaceDisposed;
  }
  async function openConversation(id: string) {
    if (id === chat.conversationId) {
      await selectView('chat');
      return;
    }
    if (!(await maySwitch())) return;
    const url = new URL(window.location.href);
    url.searchParams.delete('view');
    url.searchParams.set('conversation', id);
    history.pushState({}, '', url);
    await selectView('chat');
    await chat.open(id);
  }
  /**
   * Restore the workspace view and conversation from the current URL.
   *
   * @param moveFocus Whether to focus the restored view after navigation.
   */
  async function restoreView(moveFocus = true) {
    const current = ++viewRestoreSequence;
    const { view, conversationId: id, projectId } = readWorkspaceLocation(window.location.href);
    if (id !== chat.conversationId) {
      if (!(await maySwitch())) {
        if (current !== viewRestoreSequence || workspaceDisposed) return;
        setConversationUrl(chat.conversationId ?? '', 'replace');
        await selectView(activeView, 'replace', false, true, projectPage?.projectId ?? null);
        return;
      }
      if (current !== viewRestoreSequence || workspaceDisposed) return;
      if (id) await chat.open(id);
      else chat.reset();
    }
    if (current !== viewRestoreSequence || workspaceDisposed) return;
    setConversationUrl(chat.conversationId ?? '', 'replace');
    await selectView(view, 'replace', moveFocus, true, projectId);
  }
  async function lostAdminAccess() {
    let session;
    try {
      session = await getAuthSession();
    } catch {
      navigationNotice = message('admin.errors.sessionCheck');
      return;
    }
    if (!session || session.user.id !== authUser.id || session.csrf_token !== sessionCsrf) {
      clearSession();
      return;
    }
    if (session.user.system_role === 'admin') {
      navigationNotice = message('admin.errors.admin_required');
      return;
    }
    adminRevoked = true;
    await selectView('chat', 'replace');
    navigationNotice = message('admin.errors.admin_required');
  }
  /**
   * Re-check the role after Documents was refused with 403 admin_required.
   *
   * Upload stays locked unless the fresh session still says admin. Readers keep the
   * Documents view, so this does not navigate away like lostAdminAccess does.
   */
  async function verifyUploadAccess() {
    let session;
    try {
      session = await getAuthSession();
    } catch {
      if (!expired) navigationNotice = message('admin.errors.sessionCheck');
      return;
    }
    if (expired) return;
    if (!session || session.user.id !== authUser.id || session.csrf_token !== sessionCsrf) {
      clearSession();
      return;
    }
    if (session.user.system_role === 'admin') {
      documents.restoreUpload();
      projectDocuments?.restoreUpload();
      return;
    }
    adminRevoked = true;
    navigationNotice = message('admin.errors.admin_required');
  }
  /**
   * Open an empty chat. With `project`, the first question creates a conversation in
   * that project (the server checks access); the project is not kept on reload.
   */
  async function newChat(project?: { id: string; name: string }) {
    if (!(await maySwitch())) return;
    if (project) chat.startInProject(project);
    else chat.reset();
    const url = new URL(window.location.href);
    url.searchParams.delete('conversation');
    url.searchParams.delete('view');
    if (url.href !== window.location.href) history.pushState({}, '', url);
    await selectView('chat');
    document.getElementById('question')?.focus();
  }
  /** Open a project page from a Projects card; the server checks access when it loads. */
  async function selectProject(id: string) {
    projectReturnView = 'projects';
    await selectView('project', 'push', true, false, id);
  }
  /** Open a project page from Admin → Projects; back returns to the admin table. */
  async function openAdminProject(id: string) {
    projectReturnView = 'admin-projects';
    await selectView('project', 'push', true, false, id);
  }
</script>

<svelte:window
  onpopstate={() => {
    void restoreView();
  }}
/>
<WorkspaceShell
  theme={$theme.resolved}
  collapsed={sidebarCollapsed}
  oncontrols={() => {
    controlsOpen = !controlsOpen;
  }}
>
  {#snippet toolbar()}
    {#if activeView === 'chat'}
      {#if llm.catalog?.models.length}
        <div class="chat-model-shortcut">
          <ModelSelector
            toolbar
            id="chat-model"
            catalog={llm.catalog}
            loading={llm.loading || llm.modelBusy}
            disabled={chat.busy || authBusy}
            error={llm.modelError}
            onselect={llm.chooseModel}
            onreload={llm.reloadModels}
          />
        </div>
      {:else}
        <button
          class="chat-model-shortcut"
          type="button"
          disabled={llm.loading || llm.modelBusy}
          onclick={() => (canAdmin ? selectView('admin-settings') : llm.reloadConnection())}
          title={canAdmin
            ? (selectedModel?.name ?? $i18n.t('chat.modelNotSelected'))
            : $i18n.t('model.connectFirst')}
          aria-label={$i18n.t('chat.configureModelLabel', {
            model: selectedModel?.name ?? $i18n.t('chat.modelNotSelected'),
          })}
        >
          <span
            >{llm.loading || llm.modelBusy
              ? $i18n.t('chat.modelsLoadingLabel')
              : (selectedModel?.name ?? $i18n.t('chat.modelNotSelected'))}</span
          >
          {#if !selectedModel}<span aria-hidden="true">+</span>{/if}
        </button>
      {/if}
      {#if chat.project}
        <span class="chat-project-chip"
          ><Icon name="projects" />{$i18n.t('chat.projectChip', {
            name: chat.project.name,
          })}</span
        >
      {/if}
    {/if}
  {/snippet}
  {#snippet sidebar()}<AppSidebar
      activeView={activeView === 'project' ? 'projects' : activeView}
      {accountName}
      {canAdmin}
      busy={authBusy}
      collapsed={sidebarCollapsed}
      onselect={selectView}
      onnewchat={() => {
        void newChat();
      }}
      ontoggle={toggleSidebar}
      onsettings={() => openSettings()}
      {onlogout}
      >{#snippet conversations()}<ConversationList
          state={chat}
          onselect={openConversation}
        />{/snippet}</AppSidebar
    >{/snippet}
  {#if authError}<p class="auth-error" role="alert">{$i18n.message(authError)}</p>{/if}
  {#if navigationNotice}<p role="alert">{$i18n.message(navigationNotice)}</p>{/if}
  {#if retainedAdminView && canAdmin}
    <div class="view-panel" hidden={activeView === 'settings'}>
      {#if AdminArea}
        <AdminArea
          actorUserId={authUser.id}
          csrfToken={sessionCsrf}
          onexpired={clearSession}
          onforbidden={lostAdminAccess}
          view={retainedAdminView}
          active={activeView !== 'settings'}
          onselect={(view: AdminView) => selectView(view, 'push', false)}
          onprojectschanged={() => void projects.reload()}
          onopenproject={(id: string) => void openAdminProject(id)}
          {theme}
          settingsActive={activeView === 'admin-settings' && canAdmin}
          {organizationLlm}
          {embedding}
          formsDisabled={chat.busy || authBusy}
          bind:aiConnection
        />
      {:else if adminAreaFailed}
        <div class="admin-area-status" role="alert">
          <p>{$i18n.t('admin.areaLoadFailed')}</p>
          <button type="button" onclick={() => window.location.reload()}
            >{$i18n.t('admin.areaReload')}</button
          >
        </div>
      {:else}
        <p class="admin-area-status" role="status">{$i18n.t('admin.areaLoading')}</p>
      {/if}
    </div>
  {/if}
  <div class="view-panel" hidden={activeView !== 'settings'}>
    <SettingsPanel
      {theme}
      csrfToken={sessionCsrf}
      active={activeView === 'settings'}
      onexpired={(notice) => {
        clearSession(notice);
      }}
    />
  </div>
  <SurfaceDialog
    open={switchConfirm}
    title={$i18n.t('history.switchTitle')}
    onclose={() => finishSwitch(false)}
  >
    <p>{$i18n.t('history.switchText')}</p>
    <button class="history-control" data-dialog-initial-focus onclick={() => finishSwitch(false)}
      >{$i18n.t('history.cancel')}</button
    >
    <button class="history-control" onclick={() => finishSwitch(true)}
      >{$i18n.t('history.stopSwitch')}</button
    >
  </SurfaceDialog>
  <div class="view-panel" hidden={activeView !== 'history'}>
    <section class="history-page">
      <div class="history-header">
        <div>
          <h1 data-history-heading tabindex="-1">{$i18n.t('workspace.conversations')}</h1>
          {#if historyList.conversations.length}
            <!-- Pages load on demand, so "N+" until the last page is loaded. -->
            <p class="history-count">
              {$i18n.t(historyList.listCursor ? 'history.countMore' : 'history.count', {
                count: historyList.conversations.length,
              })}{#if historyFilterName}<span class="history-filter-name"
                  >{` · ${historyFilterName}`}</span
                >{/if}
            </p>
          {/if}
        </div>
      </div>
      <ConversationList
        state={historyList}
        onselect={openConversation}
        showProject
        filtered={historyList.library.type !== 'all'}
      >
        {#snippet libraryHeader()}
          <ProjectFilterMenu
            projects={projects.projects}
            selected={historyList.library}
            onchange={(filter) => void historyList.setLibrary(filter)}
          />
        {/snippet}
      </ConversationList>
    </section>
  </div>
  <div class="view-panel chat-view" hidden={activeView !== 'chat'}>
    {#if chat.loading}<p role="status">{$i18n.t('history.loading')}</p>{/if}
    {#if chat.historyError}<p role="alert">{$i18n.t('history.error')}</p>{/if}
    {#if chat.historyError && chat.conversationId}<button
        disabled={chat.loading}
        onclick={() => chat.open(chat.conversationId!)}>{$i18n.t('history.refresh')}</button
      >{/if}
    <ChatView
      name={accountName}
      hasOlder={!!chat.olderCursor}
      olderLoading={chat.loading}
      onolder={() => chat.open(chat.conversationId!, true)}
      turns={chat.turns}
      draft={chat.draft}
      busy={chat.busy}
      visible={activeView === 'chat'}
      catalog={llm.catalog}
      disabled={chat.busy || chat.loading || authBusy}
      modelDisabled={chat.busy || authBusy}
      modelLoading={llm.modelBusy || llm.loading}
      oninput={(value) => {
        chat.draft = value;
      }}
      onsubmit={submitChat}
      onstop={chat.stop}
      onretry={chat.retry}
      readOnlyReason={chat.readOnly}
    />
  </div>
  <div class="view-panel" hidden={activeView !== 'projects'}>
    <ProjectsView
      projects={projects.projects}
      loading={projects.loading}
      error={projects.error}
      onreload={projects.reload}
      onselect={selectProject}
    />
  </div>
  {#if activeView === 'documents'}
    <div class="view-panel">
      <DocumentsView
        {documents}
        {canAdmin}
        projects={projects.projects}
        projectsLoading={projects.loading}
        projectsError={projects.error !== null}
        onretryprojects={() => void projects.reload()}
        onprojectsstale={() => void projects.reload()}
      />
    </div>
  {/if}
  {#if activeView === 'project' && projectPage && projectDocuments}
    <div class="view-panel">
      <ProjectPage
        page={projectPage}
        documents={projectDocuments}
        {canAdmin}
        membersAdmin={canAdmin ? (projectMembersAdmin ?? undefined) : undefined}
        onback={() => void selectView(canAdmin ? projectReturnView : 'projects')}
        onunavailable={() => void projectUnavailable()}
        onnewchat={(project) => void newChat(project)}
        conversations={projectConversations ?? undefined}
        onopenconversation={(id) => void openConversation(id)}
        currentUserId={authUser.id}
      />
    </div>
  {/if}
  {#if !['history', 'chat', 'projects', 'project', 'documents', 'settings', 'admin-users', 'admin-projects', 'admin-settings'].includes(activeView)}<div
      class="view-panel"
    >
      <FeaturePlaceholder view={activeView} title={viewLabels[activeView]} />
    </div>{/if}
  <ChatControlsPanel
    open={controlsOpen}
    modelName={llm.catalog?.models.find((item) => item.id === llm.catalog?.selected_model_id)
      ?.name ?? ''}
    onclose={closeControls}
  />
</WorkspaceShell>
