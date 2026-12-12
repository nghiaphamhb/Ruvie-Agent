<script lang="ts">
  import AdminPage from './AdminPage.svelte';
  import type { AdminView } from './navigation.ts';
  import SettingsPanel from '../features/settings/SettingsPanel.svelte';
  import type { createThemeState } from '../features/settings/theme.ts';
  import EmbeddingConnectionForm from '../features/ai/connections/EmbeddingConnectionForm.svelte';
  import LlmConnectionForm from '../features/ai/connections/LlmConnectionForm.svelte';
  import type { createOrganizationLlmState } from '../features/ai/connections/organization-llm-state.svelte.ts';
  import type { createEmbeddingState } from '../features/ai/connections/embedding-state.svelte.ts';

  /**
   * Everything only administrators open: the admin page and its connection forms.
   *
   * WorkspacePage loads this file with `import()` only when an administrator opens an
   * admin view, so its code is a separate chunk that other users never download.
   * Loading code is not authorization: the workspace re-checks the session before it
   * shows an admin view, and every admin API checks the role on the server.
   * The state owners stay in WorkspacePage; this component only composes them.
   */
  let {
    actorUserId,
    csrfToken,
    onexpired,
    onforbidden,
    view,
    active,
    onselect,
    onprojectschanged,
    onopenproject,
    theme,
    settingsActive,
    organizationLlm,
    embedding,
    formsDisabled,
    aiConnection = $bindable(),
  }: {
    actorUserId: string;
    csrfToken: string;
    onexpired: () => void;
    onforbidden: () => void;
    view: AdminView;
    /** False while personal Settings covers the admin view; it stays mounted. */
    active: boolean;
    onselect: (view: AdminView) => Promise<void>;
    onprojectschanged: () => void;
    onopenproject: (projectId: string) => void;
    theme: ReturnType<typeof createThemeState>;
    /** True while the admin Settings tab is shown to a current administrator. */
    settingsActive: boolean;
    organizationLlm: ReturnType<typeof createOrganizationLlmState>;
    embedding: ReturnType<typeof createEmbeddingState>;
    /** Locks the connection forms while a chat or sign-in action runs. */
    formsDisabled: boolean;
    /** The connection tab shown in admin Settings; kept by WorkspacePage across mounts. */
    aiConnection: 'reply' | 'embedding';
  } = $props();
</script>

<AdminPage
  {actorUserId}
  {csrfToken}
  {onexpired}
  {onforbidden}
  {view}
  {active}
  {onselect}
  {onprojectschanged}
  {onopenproject}
>
  {#snippet settings()}
    <SettingsPanel
      {theme}
      system
      active={settingsActive}
      bind:connection={aiConnection}
      connectionStatus={{
        reply: organizationLlm.metadata ? !!organizationLlm.metadata.configured : undefined,
        embedding: embedding.metadata ? !!embedding.metadata.configured : undefined,
      }}
    >
      <div hidden={aiConnection !== 'reply'}>
        <LlmConnectionForm
          state={organizationLlm}
          visible={aiConnection === 'reply'}
          active={settingsActive}
          disabled={formsDisabled}
        />
      </div>
      <div hidden={aiConnection !== 'embedding'}>
        <EmbeddingConnectionForm
          state={embedding}
          active={settingsActive}
          visible={aiConnection === 'embedding'}
          disabled={formsDisabled}
        />
      </div>
    </SettingsPanel>
  {/snippet}
</AdminPage>
