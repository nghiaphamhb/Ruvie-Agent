<script lang="ts">
  import { i18n } from '../../i18n/index.ts';
  import { tick, onMount } from 'svelte';
  import type { ChatTurn } from './chat-turn.ts';
  import type { ModelsResult } from '../ai/models/models-api.ts';
  import CitationSources from './CitationSources.svelte';
  import AnswerContent from './rendering/AnswerContent.svelte';
  import { copyText } from './rendering/copy.ts';
  import Icon from '../../shared/Icon.svelte';
  import type { MessageKey } from '../../i18n/messages.ts';
  let {
    turns,
    visible,
    busy = false,
    retryDisabled = false,
    catalog = null,
    onretry = () => {},
    hasOlder = false,
    olderLoading = false,
    onolder = async () => {},
  }: {
    hasOlder?: boolean;
    olderLoading?: boolean;
    onolder?: () => Promise<void>;
    turns: ChatTurn[];
    visible: boolean;
    busy?: boolean;
    retryDisabled?: boolean;
    catalog?: ModelsResult | null;
    onretry?: (id: number, modelId?: string) => void;
  } = $props();
  let conversation: HTMLDivElement;
  let turnList: HTMLElement;
  const actionsId = $props.id();
  let actionMenu: HTMLDivElement;
  let actionTrigger: HTMLButtonElement | null = null;
  let actionTurn = $state<ChatTurn | null>(null);
  let actionsOpen = $state(false);
  let menuPosition = $state({ left: 8, top: 8 });
  let hint = $state<{ key: MessageKey; left: number; top: number; above: boolean } | null>(null);

  function showHint(event: FocusEvent | PointerEvent, key: MessageKey) {
    if (actionsOpen) return;
    const box = (event.currentTarget as HTMLElement).getBoundingClientRect();
    const above = box.top >= 48;
    hint = {
      key,
      left: Math.max(140, Math.min(innerWidth - 140, box.left + box.width / 2)),
      top: above ? box.top - 8 : box.bottom + 8,
      above,
    };
  }
  function leaveHint(event: PointerEvent) {
    if (event.currentTarget !== document.activeElement) hint = null;
  }
  function closeActions(restoreFocus = true) {
    actionMenu?.hidePopover();
    actionsOpen = false;
    hint = null;
    if (restoreFocus) actionTrigger?.focus();
  }
  // Reuse AccountMenu's native popover and focus behavior outside the scroll container.
  async function toggleActions(event: MouseEvent, turn: ChatTurn) {
    const trigger = event.currentTarget as HTMLButtonElement;
    if (actionsOpen && actionTrigger === trigger) {
      closeActions();
      return;
    }
    actionTrigger = trigger;
    actionTurn = turn;
    hint = null;
    await tick();
    actionMenu.showPopover();
    actionsOpen = true;
    const box = trigger.getBoundingClientRect();
    const width = actionMenu.offsetWidth;
    const height = actionMenu.offsetHeight;
    menuPosition = {
      left: Math.max(8, Math.min(box.left, innerWidth - width - 8)),
      top:
        box.bottom + height + 8 <= innerHeight - 8
          ? box.bottom + 8
          : Math.max(8, box.top - height - 8),
    };
    actionMenu.querySelector<HTMLButtonElement>('button:not(:disabled)')?.focus();
  }
  function actionsToggled(event: ToggleEvent) {
    actionsOpen = event.newState === 'open';
    const focused = document.activeElement;
    if (
      !actionsOpen &&
      actionTrigger?.isConnected &&
      (focused === document.body || actionMenu.contains(focused))
    )
      actionTrigger.focus();
  }
  function actionsKeydown(event: KeyboardEvent) {
    if (event.key === 'Escape') {
      event.preventDefault();
      closeActions();
    } else if (['ArrowDown', 'ArrowUp', 'Home', 'End'].includes(event.key)) {
      event.preventDefault();
      const buttons = [...actionMenu.querySelectorAll<HTMLButtonElement>('button:not(:disabled)')];
      const index = buttons.indexOf(document.activeElement as HTMLButtonElement);
      const next =
        event.key === 'Home'
          ? 0
          : event.key === 'End'
            ? buttons.length - 1
            : (index + (event.key === 'ArrowDown' ? 1 : -1) + buttons.length) % buttons.length;
      buttons[next]?.focus();
    }
  }
  function retryAction(modelId?: string) {
    const turn = actionTurn;
    closeActions();
    if (turn) onretry(turn.id, modelId);
  }
  $effect(() => {
    if (
      actionsOpen &&
      (!visible || busy || retryDisabled || !turns.some((turn) => turn.id === actionTurn?.id))
    )
      closeActions(false);
    if (!visible) hint = null;
  });
  onMount(() => {
    const observer = new ResizeObserver(() => {
      if (visible && followOutput && conversation)
        conversation.scrollTop = conversation.scrollHeight;
    });
    observer.observe(turnList);
    return () => observer.disconnect();
  });
  let followOutput = $state(true),
    readingPosition = 0,
    lastTurnId = 0;
  function handleScroll() {
    if (!visible) return;
    hint = null;
    if (actionsOpen) closeActions(false);
    readingPosition = conversation.scrollTop;
    followOutput = conversation.scrollHeight - readingPosition - conversation.clientHeight < 80;
  }
  async function loadOlder() {
    followOutput = false;
    const height = conversation.scrollHeight,
      position = conversation.scrollTop;
    await onolder();
    await tick();
    if (conversation) {
      conversation.scrollTop = position + conversation.scrollHeight - height;
      readingPosition = conversation.scrollTop;
    }
  }
  function toBottom() {
    followOutput = true;
    conversation.scrollTop = conversation.scrollHeight;
  }
  $effect(() => {
    const shown = visible;
    turns.map((turn) => turn.id + ':' + turn.answer + ':' + turn.status).join('|');
    const newest = turns.at(-1)?.id ?? 0;
    if (newest !== lastTurnId) {
      lastTurnId = newest;
      followOutput = true;
    }
    if (!shown) return;
    void tick().then(() => {
      if (!visible || !conversation) return;
      conversation.scrollTop = followOutput ? conversation.scrollHeight : readingPosition;
    });
  });
</script>

<svelte:window
  onkeydown={(event) => {
    if (event.key === 'Escape') hint = null;
  }}
  onresize={() => {
    hint = null;
    closeActions(false);
  }}
/>

<div class="conversation-region">
  <div class="conversation" bind:this={conversation} onscroll={handleScroll}>
    {#if hasOlder}<button disabled={olderLoading || busy} onclick={loadOlder}
        >{$i18n.t('history.older')}</button
      >{/if}
    <section bind:this={turnList} class="turn-list" aria-label={$i18n.t('chat.conversation')}>
      {#each turns as turn (turn.id)}<article class="turn">
          <div class="user-row">
            <div class="user-message">
              {turn.question}{#if turn.createdAt}<time datetime={turn.createdAt}
                  >{new Intl.DateTimeFormat($i18n.locale, {
                    dateStyle: 'medium',
                    timeStyle: 'short',
                  }).format(new Date(turn.createdAt))}</time
                >{/if}
            </div>
          </div>
          <div class="assistant-row">
            <span class="assistant-mark" aria-hidden="true">R</span>
            <div class="assistant-content">
              <div class="assistant-name">
                Ruvie Agent {#if turn.modelId}<small>{turn.modelId}</small>{/if}
              </div>
              {#if turn.contentUnavailable}<p role="status">
                  {$i18n.t('history.unavailable')}
                </p>{/if}
              {#if turn.status === 'interrupted'}<p role="status">
                  {$i18n.t('history.interrupted')}
                </p>{/if}
              {#if turn.answer}<div class="answer">
                  <AnswerContent content={turn.answer} />
                </div>{/if}
              {#if turn.status === 'loading' || turn.status === 'streaming'}<p
                  class="response-status"
                  aria-live="polite"
                >
                  <span class="status-dot" aria-hidden="true"></span>{$i18n.t(
                    turn.status === 'loading'
                      ? turn.contextPhase === 'preparing'
                        ? 'chat.context.preparing'
                        : 'chat.loading'
                      : 'chat.streaming',
                  )}
                </p>
              {:else if turn.status === 'stopped'}<p class="response-stopped" role="status">
                  {$i18n.t('chat.stopped')}
                </p>{/if}
              {#if turn.contextFlags?.length}<p class="response-status" role="status">
                  {turn.contextFlags.map((flag) => $i18n.t(`chat.context.${flag}`)).join(' ')}
                </p>{/if}
              {#if turn.error}<p class="response-error" role="alert">
                  {$i18n.message(turn.error)}
                </p>{/if}
              {#if turn.status === 'completed' && turn.citations.length}<CitationSources
                  citations={turn.citations}
                />{/if}
              <div class="message-actions">
                {#if turn.answer}
                  <button
                    class="icon-action"
                    type="button"
                    aria-label={$i18n.t('chat.copy')}
                    onpointerenter={(event) => showHint(event, 'chat.copy')}
                    onpointerleave={leaveHint}
                    onfocus={(event) => showHint(event, 'chat.copy')}
                    onblur={() => (hint = null)}
                    onclick={() => copyText(turn.answer)}><Icon name="copy" size={18} /></button
                  >
                {/if}
                {#if ['completed', 'error', 'stopped', 'interrupted'].includes(turn.status)}
                  <button
                    class="icon-action"
                    type="button"
                    aria-label={$i18n.t('chat.actions')}
                    aria-haspopup="menu"
                    aria-expanded={actionsOpen && actionTurn?.id === turn.id}
                    aria-controls={actionsId}
                    disabled={busy || retryDisabled}
                    onpointerenter={(event) => showHint(event, 'chat.actions')}
                    onpointerleave={leaveHint}
                    onfocus={(event) => showHint(event, 'chat.actions')}
                    onblur={() => (hint = null)}
                    onclick={(event) => toggleActions(event, turn)}
                    ><Icon name="dots" size={18} /></button
                  >
                {/if}
              </div>
            </div>
          </div>
        </article>{/each}
    </section>
  </div>
  {#if !followOutput}
    <button
      class="jump-bottom"
      type="button"
      aria-label={$i18n.t('chat.latest')}
      onpointerenter={(event) => showHint(event, 'chat.latest')}
      onpointerleave={leaveHint}
      onfocus={(event) => showHint(event, 'chat.latest')}
      onblur={() => (hint = null)}
      onclick={() => {
        hint = null;
        toBottom();
      }}><Icon name="arrow-down" size={20} /></button
    >
  {/if}
  <div
    id={actionsId}
    class="answer-actions-menu"
    role="menu"
    tabindex="-1"
    aria-label={$i18n.t('chat.actions')}
    popover="auto"
    bind:this={actionMenu}
    ontoggle={actionsToggled}
    onkeydown={actionsKeydown}
    style:left={`${menuPosition.left}px`}
    style:top={`${menuPosition.top}px`}
  >
    {#if actionTurn}
      <button
        type="button"
        role="menuitem"
        disabled={busy || retryDisabled}
        onclick={() => retryAction()}
        ><Icon name="retry" size={18} />{$i18n.t(
          actionTurn.status === 'completed' ? 'chat.regenerate' : 'chat.retry',
        )}</button
      >
      {#if actionTurn.error?.key === 'chat.retryModel' && catalog?.selected_model_id}
        <button
          type="button"
          role="menuitem"
          disabled={busy || retryDisabled}
          onclick={() => retryAction(catalog?.selected_model_id ?? undefined)}
          ><Icon name="retry" size={18} />{$i18n.t('chat.retrySelected')}</button
        >
      {/if}
    {/if}
  </div>
  {#if hint}
    <div
      class="action-hint"
      class:hint-above={hint.above}
      role="tooltip"
      style:left={`${hint.left}px`}
      style:top={`${hint.top}px`}
    >
      {$i18n.t(hint.key)}
    </div>
  {/if}
</div>

<style>
  time {
    display: block;
    font-size: 12px;
    opacity: 0.8;
    margin-top: 8px;
  }
  .conversation-region {
    position: relative;
    display: flex;
    flex: 1;
    min-height: min(220px, 50dvh);
    min-width: 0;
  }
  .conversation {
    flex: 1;
    min-height: 0;
    overflow-y: auto;
    overscroll-behavior: contain;
    scroll-padding-bottom: 24px;
  }
  .turn-list {
    width: min(100%, var(--content-width));
    margin: 0 auto;
    padding: 36px 24px 56px;
  }
  .turn + .turn {
    margin-top: 44px;
  }
  .user-row {
    display: flex;
    justify-content: flex-end;
  }
  .user-message {
    max-width: min(82%, 640px);
    padding: 12px 17px;
    border-radius: var(--radius);
    background: var(--soft);
    line-height: 1.55;
    white-space: pre-wrap;
    overflow-wrap: anywhere;
  }
  .assistant-row {
    display: flex;
    align-items: flex-start;
    gap: 14px;
    margin-top: 26px;
  }
  .assistant-content {
    flex: 1;
    min-width: 0;
    padding-top: 3px;
  }
  .assistant-name {
    margin-bottom: 9px;
    font-size: 13px;
    font-weight: 700;
  }
  .answer {
    font-size: 15px;
    min-width: 0;
  }
  .response-status {
    display: flex;
    align-items: center;
    gap: 9px;
    margin: 9px 0 0;
    color: var(--muted);
    font-size: 13px;
  }
  .response-stopped {
    color: var(--muted);
    font-size: 13px;
  }
  .response-error {
    margin: 10px 0 0;
    padding: 10px 13px;
    border: 1px solid var(--error-border);
    border-radius: var(--radius);
    background: var(--error-bg);
    color: var(--error);
    font-size: 13px;
    line-height: 1.5;
  }
  .message-actions {
    display: flex;
    gap: 4px;
    margin-top: 8px;
  }
  button {
    min-height: 44px;
    border: 1px solid var(--border);
    border-radius: 10px;
    padding: 8px 12px;
    background: var(--surface);
    color: var(--ink);
    font-size: 13px;
  }
  button:disabled {
    opacity: 0.55;
  }
  .icon-action,
  .jump-bottom {
    display: grid;
    place-items: center;
    width: 44px;
    height: 44px;
    padding: 0;
    cursor: pointer;
  }
  .icon-action {
    border: 0;
    background: transparent;
    color: var(--muted);
    border-radius: 8px;
  }
  .icon-action:hover,
  .icon-action[aria-expanded='true'],
  .answer-actions-menu button:hover {
    background: var(--soft);
    color: var(--ink);
  }
  .icon-action[aria-haspopup='menu'] {
    color: var(--ink);
  }
  .icon-action[aria-haspopup='menu'] :global(svg) {
    stroke-width: 3;
  }
  .icon-action:disabled {
    cursor: default;
  }
  .jump-bottom {
    position: absolute;
    bottom: 14px;
    left: 50%;
    transform: translateX(-50%);
    border-radius: 50%;
    box-shadow: 0 4px 16px #0004;
  }
  .jump-bottom:hover {
    background: var(--soft);
  }
  .answer-actions-menu {
    position: fixed;
    inset: auto;
    margin: 0;
    width: max-content;
    min-width: 180px;
    max-width: min(320px, calc(100vw - 16px));
    max-height: calc(100dvh - 16px);
    overflow-y: auto;
    padding: 6px;
    border: 1px solid var(--border);
    border-radius: 12px;
    background: var(--surface);
    color: var(--ink);
    box-shadow: 0 8px 24px #0004;
  }
  .answer-actions-menu button {
    display: flex;
    align-items: center;
    gap: 10px;
    width: 100%;
    border: 0;
    padding: 8px 12px;
    text-align: left;
    cursor: pointer;
  }
  .answer-actions-menu button :global(svg) {
    flex: none;
  }
  .answer-actions-menu button:focus-visible {
    outline: 2px solid var(--focus-color);
    outline-offset: -2px;
  }
  .action-hint {
    position: fixed;
    z-index: 40;
    transform: translateX(-50%);
    max-width: min(260px, calc(100vw - 16px));
    padding: 7px 10px;
    border: 1px solid var(--border);
    border-radius: 7px;
    background: var(--surface);
    color: var(--ink);
    font-size: 12px;
    line-height: 1.4;
    pointer-events: none;
    box-shadow: 0 4px 12px #0003;
  }
  .hint-above {
    transform: translate(-50%, -100%);
  }
</style>
