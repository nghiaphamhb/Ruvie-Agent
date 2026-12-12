<script lang="ts">
  import { onDestroy, onMount, tick } from 'svelte';
  import { toast } from 'svelte-sonner';
  import { i18n } from '../../i18n/index.ts';
  import CreateAccountForm from './CreateAccountForm.svelte';
  import EditUserModal from './EditUserModal.svelte';
  import SurfaceDialog from '../../shared/SurfaceDialog.svelte';
  import Icon from '../../shared/Icon.svelte';
  import type { createAdminState } from './accounts-state.svelte.ts';
  import type { AccountSummary } from './accounts-api.ts';
  import type { AccountInput } from './accounts-form.ts';
  let {
    state: adminState,
    active = true,
    actorUserId,
  }: {
    state: ReturnType<typeof createAdminState>;
    active?: boolean;
    actorUserId: string;
  } = $props();
  let menu: HTMLDivElement;
  let trigger: HTMLButtonElement;
  let kind = $state<'role' | 'activity'>('role');
  let menuOpen = $state(false);
  let position = $state({ left: 0, top: 0 });
  const options = {
    role: [
      { value: '', label: 'admin.allRoles' },
      { value: 'admin', label: 'admin.roleAdmin' },
      { value: 'user', label: 'admin.roleUser' },
    ],
    activity: [
      { value: '', label: 'admin.allStatuses' },
      { value: 'true', label: 'admin.active' },
      { value: 'false', label: 'admin.locked' },
    ],
  } as const;
  async function openMenu(event: MouseEvent | KeyboardEvent, next: 'role' | 'activity') {
    const button = event.currentTarget as HTMLButtonElement;
    if (menuOpen && trigger === button) {
      menu.hidePopover();
      return;
    }
    trigger = button;
    kind = next;
    const rect = button.getBoundingClientRect();
    position = { left: Math.max(8, Math.min(rect.left, innerWidth - 240)), top: rect.bottom + 4 };
    menu.showPopover();
    await tick();
    menu.querySelector<HTMLButtonElement>('[aria-checked="true"]')?.focus();
  }
  function menuKey(event: KeyboardEvent) {
    const buttons = [...menu.querySelectorAll<HTMLButtonElement>('button')];
    const index = buttons.indexOf(document.activeElement as HTMLButtonElement);
    if (event.key === 'Escape') {
      event.preventDefault();
      menu.hidePopover();
      trigger.focus();
    } else if (['ArrowDown', 'ArrowUp', 'Home', 'End'].includes(event.key)) {
      event.preventDefault();
      buttons[
        event.key === 'Home'
          ? 0
          : event.key === 'End'
            ? buttons.length - 1
            : (index + (event.key === 'ArrowDown' ? 1 : -1) + buttons.length) % buttons.length
      ]?.focus();
    } else if (event.key === 'Tab') menu.hidePopover();
  }
  let opener: HTMLButtonElement;
  let search = $state('');
  let page = $state(1);
  let role = $state('');
  let activity = $state('');
  function listQuery() {
    return {
      q: search,
      page,
      page_size: pageSize,
      ...(role ? { system_role: role as 'user' | 'admin' } : {}),
      ...(activity ? { is_active: activity === 'true' } : {}),
    };
  }
  function filterChanged() {
    page = 1;
    clearTimeout(searchTimer);
    void adminState.loadUsers(listQuery());
  }
  function clearFilters() {
    search = '';
    role = '';
    activity = '';
    filterChanged();
  }
  const pageSize = 20;
  /** First letter of a display name for its avatar (a whole emoji or accented letter). */
  function initial(name: string) {
    return (Array.from(name.trim())[0] ?? '?').toLocaleUpperCase($i18n.locale);
  }
  let searchTimer: ReturnType<typeof setTimeout>;
  let editing = $state<AccountSummary | null>(null);
  let activityTarget = $state<AccountSummary | null>(null);
  let activityDesired = $state(false);
  let actionTooltip = $state<{ triggerId: string; text: string; left: number; top: number } | null>(
    null,
  );
  /** Position outside the scrolling table so the tooltip is not clipped. */
  function showActionTooltip(event: MouseEvent | FocusEvent, text: string) {
    const bounds = (event.currentTarget as HTMLElement).getBoundingClientRect();
    actionTooltip = {
      triggerId: (event.currentTarget as HTMLElement).id,
      text,
      left: Math.min(window.innerWidth - 140, Math.max(140, bounds.left + bounds.width / 2)),
      top: bounds.top - 8,
    };
  }
  let editOpener: HTMLButtonElement | null = null;
  const displayed = $derived(adminState.created ?? adminState.found);
  const notices = {
    authentication_required: 'admin.errors.authentication_required',
    admin_required: 'admin.errors.admin_required',
    csrf_invalid: 'admin.errors.csrf_invalid',
    origin_not_allowed: 'admin.errors.origin_not_allowed',
    email_taken: 'admin.errors.email_taken',
    validation_error: 'admin.errors.validation_error',
    account_creation_failed: 'admin.errors.account_creation_failed',
    account_lookup_unavailable: 'admin.errors.account_lookup_unavailable',
    account_update_unavailable: 'admin.errors.account_update_unavailable',
    account_not_found: 'admin.errors.account_not_found',
    last_active_admin: 'admin.errors.last_active_admin',
    self_deactivation_forbidden: 'admin.errors.self_deactivation_forbidden',
    account_activity_unavailable: 'admin.errors.account_activity_unavailable',
    unknown: 'admin.errors.unknown',
  } as const;
  onMount(() => void adminState.loadUsers({ q: '', page: 1, page_size: pageSize }));
  onDestroy(() => clearTimeout(searchTimer));
  $effect(() => {
    if (!active) {
      actionTooltip = null;
      activityTarget = null;
      adminState.invalidateActivity();
      toast.dismiss('admin-activity');
    }
  });
  onDestroy(() => {
    adminState.invalidateActivity();
    toast.dismiss('admin-activity');
  });
  async function confirmActivity() {
    const target = activityTarget;
    if (!target || adminState.activityBusy) return;
    const latest = adminState.users.find((user) => user.id === target.id);
    if (!latest || latest.is_active !== target.is_active) {
      activityTarget = null;
      toast.error($i18n.t('admin.activityChanged'), { id: 'admin-activity' });
      return;
    }
    const result = await adminState.changeActivity(target, activityDesired);
    if (!active || activityTarget !== target || result.status === 'ignored') return;
    activityTarget = null;
    if (result.status === 'updated')
      toast.success($i18n.t(activityDesired ? 'admin.activityOpened' : 'admin.activityLocked'), {
        id: 'admin-activity',
      });
    else if (result.status === 'observed')
      toast.info($i18n.t('admin.activityObserved'), { id: 'admin-activity' });
    else if (result.status === 'uncertain')
      toast.error($i18n.t('admin.activityUncertain'), { id: 'admin-activity' });
    else
      toast.error(
        $i18n.t(
          adminState.activityError === 'last_active_admin'
            ? 'admin.activityLastAdmin'
            : notices[adminState.activityError ?? 'unknown'],
        ),
        {
          id: 'admin-activity',
        },
      );
  }
  $effect(() => {
    if (!active) return;
    const query = listQuery();
    let timer: ReturnType<typeof setTimeout>;
    let stopped = false;
    let refreshing = false;
    const schedule = () => {
      if (!stopped && !document.hidden) timer = setTimeout(() => void refresh(), 15000);
    };
    async function refresh() {
      clearTimeout(timer);
      if (stopped || document.hidden || refreshing) return;
      refreshing = true;
      try {
        await adminState.loadUsers(query, true);
      } finally {
        refreshing = false;
      }
      schedule();
    }
    const visibilityChanged = () => {
      clearTimeout(timer);
      if (!document.hidden) void refresh();
    };
    document.addEventListener('visibilitychange', visibilityChanged);
    schedule();
    return () => {
      stopped = true;
      clearTimeout(timer);
      document.removeEventListener('visibilitychange', visibilityChanged);
    };
  });
  function lastActiveLabel(userId: string): string {
    const record = adminState.presence[userId];
    if (!record || adminState.presenceStale) return $i18n.t('admin.presenceUnavailable');
    if (record.is_online) return $i18n.t('admin.online');
    if (!record.last_active_at) return $i18n.t('admin.neverActive');
    const seconds = Math.max(
      0,
      (adminState.presenceUpdatedAt - Date.parse(record.last_active_at)) / 1000,
    );
    if (seconds < 60) return $i18n.t('admin.justNow');
    const units = [
      [31536000, 'year'],
      [2592000, 'month'],
      [86400, 'day'],
      [3600, 'hour'],
      [60, 'minute'],
    ] as const;
    const [divisor, unit] = units.find(([divisor]) => seconds >= divisor)!;
    return new Intl.RelativeTimeFormat($i18n.locale, { numeric: 'auto' }).format(
      -Math.floor(seconds / divisor),
      unit,
    );
  }
  function searchChanged(value: string) {
    search = value;
    page = 1;
    clearTimeout(searchTimer);
    searchTimer = setTimeout(() => void adminState.loadUsers(listQuery()), 300);
  }
  function goToPage(next: number) {
    page = next;
    void adminState.loadUsers(listQuery());
  }
  async function closeEdit() {
    editing = null;
    await tick();
    editOpener?.focus();
  }
  async function restoreFocus() {
    await tick();
    opener?.focus();
  }
  async function create(input: AccountInput) {
    const result = await adminState.create(input);
    if (result) await restoreFocus();
    return result;
  }
  function close() {
    if (adminState.busy) return;
    adminState.close();
    void restoreFocus();
  }
</script>

<svelte:window
  onkeydown={(event) => {
    if (event.key === 'Escape') actionTooltip = null;
  }}
  onresize={() => {
    actionTooltip = null;
  }}
  onscroll={() => {
    actionTooltip = null;
  }}
/>

<section class="accounts-panel" aria-labelledby="admin-users-heading">
  <header>
    <h1 id="admin-users-heading" class="sr-only" data-view-heading tabindex="-1">
      {$i18n.t('admin.users')}
    </h1>
    <label class="user-search">
      <span class="sr-only">{$i18n.t('admin.searchUsers')}</span>
      <Icon name="search" size={18} />
      <input
        type="search"
        placeholder={$i18n.t('admin.searchUsers')}
        value={search}
        oninput={(event) => searchChanged(event.currentTarget.value)}
      />
    </label>
    {#if search || role || activity}<button
        class="primary clear-filters"
        type="button"
        onclick={clearFilters}
        ><Icon name="close" size={16} />{$i18n.t('admin.clearFilters')}</button
      >{/if}
    <button
      class="primary create-account"
      bind:this={opener}
      type="button"
      disabled={adminState.formOpen ||
        adminState.busy ||
        Boolean(activityTarget) ||
        Boolean(editing)}
      onclick={adminState.open}><Icon name="plus" size={18} />{$i18n.t('admin.create')}</button
    >
  </header>
  {#snippet creationFeedback()}
    {#if adminState.error}<p role="alert">{$i18n.t(notices[adminState.error])}</p>{/if}
    {#if adminState.uncertain}
      <p role="status">
        {$i18n.t('admin.unknown', { email: adminState.sentEmail })}
      </p>
    {/if}
    {#if adminState.sentEmail && !adminState.created}
      <button type="button" disabled={adminState.busy} onclick={() => adminState.lookup()}
        >{$i18n.t(adminState.busy ? 'admin.busy' : 'admin.lookup')}</button
      >
    {/if}
    {#if adminState.lookupDone && !adminState.found}<p role="status">
        {$i18n.t('admin.notFound')}
      </p>{/if}
    {#if displayed}
      <div role="status" class="result">
        <h2>{$i18n.t(adminState.created ? 'admin.created' : 'admin.found')}</h2>
        {#if !adminState.created}<p>
            {$i18n.t('admin.foundHelp')}
          </p>{/if}
        <dl>
          <dt>{$i18n.t('auth.name')}</dt>
          <dd>{displayed.display_name}</dd>
          <dt>{$i18n.t('auth.email')}</dt>
          <dd>{displayed.email}</dd>
          <dt>{$i18n.t('admin.role')}</dt>
          <dd>
            {$i18n.t(displayed.system_role === 'admin' ? 'admin.roleAdmin' : 'admin.roleUser')}
          </dd>
          <dt>{$i18n.t('admin.status')}</dt>
          <dd>{$i18n.t(displayed.is_active ? 'admin.active' : 'admin.inactive')}</dd>
        </dl>
        {#if adminState.created}<p>
            {$i18n.t('admin.handover')}
          </p>{/if}
      </div>
    {/if}
  {/snippet}
  <SurfaceDialog
    open={adminState.formOpen && active}
    title={$i18n.t('admin.create')}
    onclose={close}
    closeDisabled={adminState.busy}
    dismissOnBackdrop
    className="create-account-dialog"
  >
    {#if adminState.formOpen}
      <CreateAccountForm
        embedded
        busy={adminState.busy}
        uncertain={adminState.uncertain || Boolean(adminState.found)}
        fieldErrors={adminState.fieldErrors}
        oncreate={create}
        oncancel={close}
      />
      {@render creationFeedback()}
    {/if}
  </SurfaceDialog>
  {#if !adminState.formOpen}{@render creationFeedback()}{/if}
  <section class="directory" aria-labelledby="directory-heading">
    <h2 id="directory-heading" class="sr-only">{$i18n.t('admin.directory')}</h2>
    {#if adminState.listError}
      <div role="alert">
        <p>{$i18n.t(notices[adminState.listError])}</p>
        <button type="button" onclick={() => adminState.loadUsers(listQuery())}
          >{$i18n.t('admin.retry')}</button
        >
      </div>
    {:else if adminState.listLoading && adminState.users.length === 0}
      <p role="status">{$i18n.t('admin.loadingUsers')}</p>
    {:else}
      <div class="table-scroll" aria-busy={adminState.listLoading}>
        <table>
          <thead
            ><tr>
              <th scope="col">{$i18n.t('auth.name')}</th>
              <th scope="col"
                ><button
                  class="column-filter"
                  type="button"
                  aria-haspopup="menu"
                  aria-expanded={menuOpen && kind === 'role'}
                  onclick={(event) => openMenu(event, 'role')}
                  onkeydown={(event) => {
                    if (event.key === 'ArrowDown') {
                      event.preventDefault();
                      void openMenu(event, 'role');
                    }
                  }}
                  >{$i18n.t(
                    role
                      ? options.role.find((option) => option.value === role)!.label
                      : 'admin.role',
                  )}<svg viewBox="0 0 16 16" aria-hidden="true"
                    ><path
                      d="m4 6 4 4 4-4"
                      fill="none"
                      stroke="currentColor"
                      stroke-width="1.5"
                    /></svg
                  ></button
                ></th
              >
              <th scope="col"
                ><button
                  class="column-filter"
                  type="button"
                  aria-haspopup="menu"
                  aria-expanded={menuOpen && kind === 'activity'}
                  onclick={(event) => openMenu(event, 'activity')}
                  onkeydown={(event) => {
                    if (event.key === 'ArrowDown') {
                      event.preventDefault();
                      void openMenu(event, 'activity');
                    }
                  }}
                  >{$i18n.t(
                    activity
                      ? options.activity.find((option) => option.value === activity)!.label
                      : 'admin.status',
                  )}<svg viewBox="0 0 16 16" aria-hidden="true"
                    ><path
                      d="m4 6 4 4 4-4"
                      fill="none"
                      stroke="currentColor"
                      stroke-width="1.5"
                    /></svg
                  ></button
                ></th
              >
              <th scope="col">{$i18n.t('admin.lastActive')}</th>
              <th scope="col">{$i18n.t('admin.createdAt')}</th>
              <th scope="col"><span class="sr-only">{$i18n.t('admin.actions')}</span></th>
            </tr></thead
          >
          <tbody>
            {#if adminState.users.length === 0}<tr
                ><td colspan="6"
                  >{$i18n.t(
                    search || role || activity ? 'admin.noSearchResults' : 'admin.noUsers',
                  )}</td
                ></tr
              >{/if}
            {#each adminState.users as user (user.id)}
              <tr>
                <!-- Name cell: initial avatar, name ("you" on the actor's row), email below. -->
                <td
                  ><span class="user-cell"
                    ><span class="avatar" aria-hidden="true">{initial(user.display_name)}</span
                    ><span class="user-text"
                      ><span class="user-name"
                        >{user.display_name}{#if user.id === actorUserId}<span class="you"
                            >{` (${$i18n.t('admin.you')})`}</span
                          >{/if}</span
                      ><span class="user-email">{user.email}</span></span
                    ></span
                  ></td
                >
                <td
                  ><span class="with-icon" class:admin-role={user.system_role === 'admin'}
                    ><Icon
                      name={user.system_role === 'admin' ? 'shield-check' : 'user'}
                      size={16}
                    />{$i18n.t(
                      user.system_role === 'admin' ? 'admin.roleAdmin' : 'admin.roleUser',
                    )}</span
                  ></td
                >
                <td
                  ><span
                    class="with-icon status"
                    class:active={user.is_active}
                    class:locked={!user.is_active}
                    ><Icon name={user.is_active ? 'circle-check' : 'lock'} size={16} />{$i18n.t(
                      user.is_active ? 'admin.active' : 'admin.locked',
                    )}</span
                  ></td
                >
                <td
                  ><span
                    class="presence"
                    role="button"
                    tabindex={adminState.presence[user.id]?.last_active_at ? 0 : undefined}
                    onkeydown={(event) => {
                      if (event.key === 'Enter' || event.key === ' ') {
                        event.preventDefault();
                        event.currentTarget.focus();
                      }
                    }}
                    onfocus={(event) => {
                      const value = adminState.presence[user.id]?.last_active_at;
                      if (value)
                        showActionTooltip(
                          event,
                          new Intl.DateTimeFormat($i18n.locale, {
                            dateStyle: 'full',
                            timeStyle: 'long',
                          }).format(new Date(value)),
                        );
                    }}
                    onblur={() => (actionTooltip = null)}
                    class:online={!adminState.presenceStale &&
                      adminState.presence[user.id]?.is_online}
                    title={adminState.presence[user.id]?.last_active_at
                      ? new Date(adminState.presence[user.id].last_active_at!).toLocaleString(
                          $i18n.locale,
                        )
                      : undefined}>{lastActiveLabel(user.id)}</span
                  ></td
                >
                <td
                  ><time datetime={user.created_at}
                    >{new Date(user.created_at).toLocaleDateString($i18n.locale)}</time
                  ></td
                >
                <td
                  ><button
                    class="row-action edit"
                    type="button"
                    aria-label={$i18n.t('admin.editUser', { name: user.display_name })}
                    disabled={Boolean(activityTarget) ||
                      adminState.activityBusy ||
                      adminState.formOpen}
                    onclick={(event) => {
                      editOpener = event.currentTarget;
                      editing = user;
                    }}>✎</button
                  >
                  <button
                    class="row-action account-action"
                    id={'account-action-' + user.id}
                    class:deactivate={user.is_active}
                    class:reactivate={!user.is_active}
                    type="button"
                    disabled={adminState.activityBusy ||
                      Boolean(editing) ||
                      adminState.editBusy ||
                      adminState.formOpen ||
                      adminState.activityUncertainIds.includes(user.id)}
                    aria-disabled={user.id === actorUserId && user.is_active}
                    aria-label={$i18n.t(user.is_active ? 'admin.lockUser' : 'admin.unlockUser', {
                      name: user.display_name,
                    })}
                    aria-describedby={actionTooltip?.triggerId === 'account-action-' + user.id
                      ? 'account-action-tooltip'
                      : undefined}
                    onmouseenter={(event) =>
                      showActionTooltip(
                        event,
                        $i18n.t(
                          user.id === actorUserId && user.is_active
                            ? 'admin.selfLock'
                            : user.is_active
                              ? 'admin.lock'
                              : 'admin.unlock',
                        ),
                      )}
                    onmouseleave={() => {
                      actionTooltip = null;
                    }}
                    onfocus={(event) =>
                      showActionTooltip(
                        event,
                        $i18n.t(
                          user.id === actorUserId && user.is_active
                            ? 'admin.selfLock'
                            : user.is_active
                              ? 'admin.lock'
                              : 'admin.unlock',
                        ),
                      )}
                    onblur={() => {
                      actionTooltip = null;
                    }}
                    onclick={() => {
                      if (user.id === actorUserId && user.is_active) return;
                      actionTooltip = null;
                      activityTarget = user;
                      activityDesired = !user.is_active;
                    }}
                  >
                    <svg
                      width="22"
                      height="22"
                      viewBox="0 0 24 24"
                      fill="none"
                      stroke="currentColor"
                      stroke-width="1.8"
                      stroke-linecap="round"
                      stroke-linejoin="round"
                      aria-hidden="true"
                    >
                      <circle cx="9" cy="6" r="4" />
                      <path d="M12 20H3v-2a6 6 0 0 1 10-4.5" />
                      <circle cx="17.5" cy="17.5" r="5" />
                      {#if user.is_active}<path d="m16 16 3 3m0-3-3 3" />{:else}<path
                          d="m15.5 17.5 1.3 1.3 2.7-2.7"
                        />{/if}
                    </svg>
                  </button>
                </td>
              </tr>
            {/each}
          </tbody>
        </table>
      </div>
      <!-- Paging controls appear only when the list spans more than one page. -->
      {#if adminState.total > pageSize}<footer class="pagination">
          <div>
            <button
              type="button"
              disabled={page <= 1 || adminState.listLoading}
              onclick={() => goToPage(page - 1)}>{$i18n.t('admin.previous')}</button
            >
            <span
              >{$i18n.t('admin.pageOf', {
                page,
                pages: Math.max(1, Math.ceil(adminState.total / pageSize)),
              })}</span
            >
            <button
              type="button"
              disabled={page * pageSize >= adminState.total || adminState.listLoading}
              onclick={() => goToPage(page + 1)}>{$i18n.t('admin.next')}</button
            >
          </div>
        </footer>{/if}
    {/if}
  </section>
</section>
{#if actionTooltip}
  <div
    id="account-action-tooltip"
    role="tooltip"
    class="action-tooltip"
    style:left={`${actionTooltip.left}px`}
    style:top={`${actionTooltip.top}px`}
  >
    {actionTooltip.text}
  </div>
{/if}
<SurfaceDialog
  open={Boolean(activityTarget) && active}
  title={$i18n.t(activityDesired ? 'admin.unlockTitle' : 'admin.lockTitle')}
  onclose={() => {
    activityTarget = null;
  }}
>
  {#if activityTarget}
    <p>{activityTarget.display_name} · {activityTarget.email}</p>
    <p>{$i18n.t(activityDesired ? 'admin.unlockHelp' : 'admin.lockHelp')}</p>
    <button
      type="button"
      data-dialog-initial-focus
      onclick={() => {
        activityTarget = null;
      }}>{$i18n.t('admin.activityCancel')}</button
    >
    <button
      type="button"
      class:destructive={!activityDesired}
      class:positive={activityDesired}
      disabled={adminState.activityBusy}
      onclick={confirmActivity}
      >{$i18n.t(
        adminState.activityBusy ? 'admin.busy' : activityDesired ? 'admin.unlock' : 'admin.lock',
      )}</button
    >
  {/if}
</SurfaceDialog>
{#if editing}
  <EditUserModal
    user={editing}
    busy={adminState.editBusy}
    error={adminState.editError}
    onsave={(user, changes) => adminState.saveUser(user, changes)}
    onclose={closeEdit}
  />
{/if}

<div
  bind:this={menu}
  popover="auto"
  role="menu"
  tabindex="-1"
  class="filter-menu"
  aria-label={$i18n.t(kind === 'role' ? 'admin.role' : 'admin.status')}
  style:left={`${position.left}px`}
  style:top={`${position.top}px`}
  ontoggle={(event) => (menuOpen = event.newState === 'open')}
  onkeydown={menuKey}
>
  {#each options[kind] as option (option.value)}<button
      type="button"
      role="menuitemradio"
      aria-checked={(kind === 'role' ? role : activity) === option.value}
      onclick={() => {
        if (kind === 'role') role = option.value;
        else activity = option.value;
        menu.hidePopover();
        trigger.focus();
        filterChanged();
      }}
      >{$i18n.t(option.label)}<span aria-hidden="true"
        >{(kind === 'role' ? role : activity) === option.value ? '✓' : ''}</span
      ></button
    >{/each}
</div>

<style>
  .column-filter {
    display: inline-flex;
    align-items: center;
    gap: 5px;
    padding: 0;
    border: 0;
    border-radius: 8px;
    background: transparent;
    color: var(--muted);
    font-weight: 600;
  }
  .column-filter svg {
    width: 14px;
    height: 14px;
  }
  .filter-menu {
    position: fixed;
    inset: auto;
    margin: 0;
    padding: 4px;
    min-width: 200px;
    border: 1px solid color-mix(in srgb, var(--muted) 75%, var(--border));
    border-radius: 4px;
    background: var(--surface);
    color: var(--ink);
    box-shadow: 0 8px 24px #0004;
  }
  .filter-menu button {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 16px;
    width: 100%;
    border: 0;
    border-radius: 8px;
    text-align: left;
    background: transparent;
  }
  .filter-menu button:hover,
  .filter-menu button:focus-visible,
  .filter-menu button[aria-checked='true'] {
    background: var(--soft);
  }

  .row-action {
    display: inline-grid;
    place-items: center;
    vertical-align: middle;
    width: 40px;
    height: 40px;
    min-height: 40px;
    padding: 0;
  }
  .account-action {
    margin-left: 4px;
  }
  .account-action.deactivate {
    color: #b91c1c;
  }
  .account-action.reactivate {
    color: #15803d;
  }
  :global([data-theme='dark']) .account-action.deactivate {
    color: #fda4af;
  }
  :global([data-theme='dark']) .account-action.reactivate {
    color: #86efac;
  }
  .account-action[aria-disabled='true'] {
    color: var(--muted);
    opacity: 0.6;
    cursor: not-allowed;
  }
  button.destructive {
    background: #b91c1c;
    border-color: #b91c1c;
    color: #fff;
  }
  button.destructive:hover:not(:disabled) {
    background: #991b1b;
    border-color: #991b1b;
  }
  button.positive {
    background: #15803d;
    border-color: #15803d;
    color: #fff;
  }
  button.positive:hover:not(:disabled) {
    background: #166534;
    border-color: #166534;
  }
  .action-tooltip {
    position: fixed;
    z-index: 1000;
    transform: translate(-50%, -100%);
    max-width: min(260px, calc(100vw - 24px));
    padding: 8px 12px;
    border-radius: 4px;
    background: #172b3a;
    color: #fff;
    font-size: 13px;
    line-height: 1.4;
    pointer-events: none;
  }
  .accounts-panel {
    width: 100%;
    /* Same inset as the Projects admin tab, so the toolbar does not jump between tabs. */
    padding: 24px clamp(16px, 3vw, 32px);
    box-sizing: border-box;
    color: var(--ink);
    overflow-wrap: anywhere;
  }
  header {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 1rem;
    margin-bottom: 0;
  }
  h2 {
    font-size: 1.15rem;
  }
  button {
    font: inherit;
    color: var(--ink);
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: 8px;
    padding: 0.65rem 1rem;
    min-height: 44px;
    cursor: pointer;
  }
  button:disabled {
    opacity: 0.6;
    cursor: default;
  }
  button:focus-visible {
    outline: 2px solid var(--ink);
    outline-offset: 3px;
  }
  p {
    line-height: 1.5;
  }
  .result {
    max-width: 48rem;
    border: 1px solid var(--border);
    border-radius: var(--radius);
    padding: 1rem;
    margin-top: 1rem;
    background: var(--surface);
  }
  .directory {
    width: 100%;
    min-width: 0;
  }
  .pagination,
  .pagination > div {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 1rem;
    flex-wrap: wrap;
  }
  .accounts-panel :global(.create-account-dialog) {
    width: min(30rem, calc(100vw - 32px));
    max-height: min(90dvh, 48rem);
    border-radius: 4px;
    box-shadow: 0 24px 80px rgb(0 0 0 / 35%);
  }
  .user-search {
    position: relative;
    display: flex;
    flex: 1 1 auto;
    align-items: center;
    min-width: 0;
  }
  .user-search :global(svg) {
    position: absolute;
    left: 12px;
    color: var(--muted);
    pointer-events: none;
  }
  .user-search input {
    padding-left: 38px;
  }
  .primary {
    display: inline-flex;
    align-items: center;
    gap: 6px;
    padding: 8px 16px;
    border-color: var(--ink);
    background: var(--ink);
    color: var(--surface);
  }
  header > button {
    flex: none;
  }
  .create-account {
    margin-left: auto;
  }
  input {
    width: 100%;
    min-height: 44px;
    min-width: 0;
    padding: 0.5rem 0.75rem;
    font: inherit;
    color: var(--ink);
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: 4px;
  }
  /* The table sits in a bordered frame, like the Documents table. */
  .table-scroll {
    width: 100%;
    overflow-x: auto;
    margin-block: 1rem 0.75rem;
    border: 1px solid var(--border);
    border-radius: 4px;
    box-sizing: border-box;
  }
  tbody tr:last-child td {
    border-bottom: 0;
  }
  table {
    width: 100%;
    border-collapse: collapse;
    text-align: left;
  }
  th,
  td {
    padding: 10px 12px;
    border-bottom: 1px solid var(--border);
    white-space: nowrap;
  }
  th {
    color: var(--muted);
    font-size: 13px;
    font-weight: 600;
  }
  th:nth-child(1) {
    width: 32%;
  }
  th:nth-child(2) {
    width: 16%;
  }
  th:nth-child(3) {
    width: 16%;
  }
  th:nth-child(4) {
    width: 14%;
  }
  th:nth-child(5) {
    width: 10%;
  }
  :is(th, td):first-child {
    padding-left: 16px;
  }
  :is(th, td):last-child {
    padding-right: 12px;
    text-align: right;
  }
  .user-cell {
    display: flex;
    max-width: 100%;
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
  }
  .user-email,
  .you {
    color: var(--muted);
    font-size: 13px;
  }
  .with-icon {
    display: inline-flex;
    align-items: center;
    gap: 6px;
  }
  .with-icon :global(svg) {
    flex: none;
    color: var(--muted);
  }
  .admin-role :global(svg) {
    color: #2563eb;
  }
  .status.active,
  .status.active :global(svg) {
    color: #15803d;
  }
  .status.locked,
  .status.locked :global(svg) {
    color: #b91c1c;
  }
  :global([data-theme='dark']) .admin-role :global(svg) {
    color: #93c5fd;
  }
  :global([data-theme='dark']) .status.active,
  :global([data-theme='dark']) .status.active :global(svg) {
    color: #86efac;
  }
  :global([data-theme='dark']) .status.locked,
  :global([data-theme='dark']) .status.locked :global(svg) {
    color: #fda4af;
  }
  .pagination {
    color: var(--muted);
  }
  /* "Online" is green text; other times are plain text, without a dot. */
  .presence.online {
    color: #15803d;
  }
  :global([data-theme='dark']) .presence.online {
    color: #86efac;
  }
  .pagination button {
    min-height: 40px;
    padding: 0.45rem 0.75rem;
  }
  .edit {
    font-size: 1.15rem;
  }
  .sr-only {
    position: absolute;
    width: 1px;
    height: 1px;
    padding: 0;
    margin: -1px;
    overflow: hidden;
    clip: rect(0, 0, 0, 0);
    white-space: nowrap;
    border: 0;
  }
  dl {
    display: grid;
    gap: 0.5rem;
  }
  dt {
    font-weight: 600;
  }
  dd {
    margin: 0;
  }
</style>
