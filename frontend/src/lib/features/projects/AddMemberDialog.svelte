<script lang="ts">
  import { onDestroy } from 'svelte';
  import { i18n } from '../../i18n/index.ts';
  import SurfaceDialog from '../../shared/SurfaceDialog.svelte';
  import type { AccountSummary } from '../accounts/accounts-api.ts';
  import type { createProjectMembersAdminState } from './project-members-admin-state.svelte.ts';

  /**
   * Find accounts by name or email and add them to the project.
   *
   * The dialog stays open after an add, so several accounts can be added in a row.
   * A current member is marked, and a deactivated account cannot be chosen.
   */
  let {
    open,
    members,
    onclose,
  }: {
    open: boolean;
    members: ReturnType<typeof createProjectMembersAdminState>;
    onclose: () => void;
  } = $props();

  let query = $state('');
  let accounts = $state<AccountSummary[]>([]);
  let searching = $state(false);
  let searched = $state(false);
  let error = $state('');
  let notice = $state('');
  let timer: ReturnType<typeof setTimeout> | undefined;
  let sequence = 0;

  const memberIds = $derived(members.members.map((member) => member.id));

  $effect(() => {
    if (!open) return;
    query = '';
    accounts = [];
    searched = false;
    error = '';
    notice = '';
    void run('');
  });
  onDestroy(() => clearTimeout(timer));

  async function run(text: string) {
    const current = ++sequence;
    searching = true;
    const result = await members.search(text);
    if (current !== sequence) return;
    searching = false;
    searched = true;
    if (result.ok) {
      accounts = result.accounts;
      error = '';
    } else {
      accounts = [];
      error = $i18n.t(`adminProjects.errors.${result.code}`);
    }
  }

  function type(event: Event) {
    query = (event.currentTarget as HTMLInputElement).value;
    clearTimeout(timer);
    timer = setTimeout(() => void run(query), 300);
  }

  async function add(account: AccountSummary) {
    const result = await members.add(account.id);
    if (result.ok) {
      error = '';
      notice = $i18n.t('adminProjects.members.added', { name: account.display_name });
    } else {
      error = $i18n.t(`adminProjects.errors.${result.code}`);
    }
  }
</script>

<SurfaceDialog
  {open}
  title={$i18n.t('adminProjects.members.addTitle')}
  {onclose}
  closeDisabled={members.busy !== null}
>
  <div class="add-member">
    <label>
      <span>{$i18n.t('adminProjects.members.search')}</span>
      <input
        type="search"
        value={query}
        oninput={type}
        autocomplete="off"
        data-dialog-initial-focus
        aria-controls="member-search-results"
      />
    </label>
    <p class="sr-only" role="status">{searching ? $i18n.t('adminProjects.working') : notice}</p>
    {#if error}<p class="error" role="alert">{error}</p>{/if}
    <ul id="member-search-results" aria-busy={searching}>
      {#each accounts as account (account.id)}
        {@const isMember = memberIds.includes(account.id)}
        <li>
          <span class="who">
            <strong>{account.display_name}</strong>
            <small>{account.email}</small>
          </span>
          {#if isMember}
            <span class="tag">{$i18n.t('adminProjects.members.alreadyMember')}</span>
          {:else if !account.is_active}
            <span class="tag">{$i18n.t('adminProjects.members.inactive')}</span>
          {:else}
            <button
              type="button"
              disabled={members.busy !== null}
              aria-label={$i18n.t('adminProjects.members.addNamed', {
                name: account.display_name,
              })}
              onclick={() => add(account)}>{$i18n.t('adminProjects.members.add')}</button
            >
          {/if}
        </li>
      {/each}
    </ul>
    {#if searched && !searching && !accounts.length && !error}
      <p class="muted">{$i18n.t('adminProjects.members.noAccounts')}</p>
    {/if}
    <div class="actions">
      <button type="button" onclick={onclose} disabled={members.busy !== null}
        >{$i18n.t('adminProjects.members.done')}</button
      >
    </div>
  </div>
</SurfaceDialog>

<style>
  .add-member {
    display: grid;
    gap: 12px;
  }
  label {
    display: grid;
    gap: 6px;
  }
  label > span {
    font-weight: 600;
  }
  input {
    min-height: 44px;
    padding: 8px 12px;
    border: 1px solid var(--border);
    border-radius: 4px;
    background: var(--surface);
    color: var(--ink);
    font: inherit;
  }
  ul {
    display: grid;
    max-height: 50vh;
    margin: 0;
    padding: 0;
    overflow-y: auto;
    list-style: none;
  }
  li {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 12px;
    padding: 10px 0;
    border-bottom: 1px solid var(--border);
  }
  .who {
    display: grid;
    min-width: 0;
  }
  .who strong,
  .who small {
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
  .who small,
  .tag,
  .muted {
    color: var(--muted);
  }
  .tag {
    font-size: 13px;
  }
  button {
    min-height: 36px;
    padding: 6px 14px;
    border: 1px solid var(--border);
    border-radius: 8px;
    background: var(--surface);
    color: var(--ink);
    font: inherit;
  }
  button:disabled {
    opacity: 0.55;
  }
  .actions {
    display: flex;
    justify-content: flex-end;
  }
  .error {
    margin: 0;
    color: var(--error);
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
