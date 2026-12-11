<script lang="ts">
  import { tick } from 'svelte';
  import { i18n } from '../../i18n/index.ts';
  import type { ChatTurn } from './chat-turn.ts';
  import type { ModelsResult } from '../ai/models/models-api.ts';
  import ChatWelcome from './ChatWelcome.svelte';
  import ChatConversation from './ChatConversation.svelte';
  import ChatComposer from './ChatComposer.svelte';
  import type { ChatReadOnlyReason } from './chat-state.svelte.ts';
  import Icon from '../../shared/Icon.svelte';
  let {
    name,
    turns,
    draft,
    visible,
    disabled,
    busy = false,
    onstop = () => {},
    onretry = () => {},
    modelDisabled,
    modelLoading,
    catalog,
    oninput,
    onsubmit,
    hasOlder = false,
    olderLoading = false,
    onolder = async () => {},
    readOnlyReason = null,
  }: {
    /** Set when the server refuses new turns in this project conversation. */
    readOnlyReason?: ChatReadOnlyReason | null;
    hasOlder?: boolean;
    olderLoading?: boolean;
    onolder?: () => Promise<void>;
    busy?: boolean;
    onstop?: () => void;
    onretry?: (id: number, modelId?: string) => void;
    name: string;
    turns: ChatTurn[];
    draft: string;
    visible: boolean;
    disabled: boolean;
    modelDisabled: boolean;
    modelLoading: boolean;
    catalog: ModelsResult | null;
    oninput: (value: string) => void;
    onsubmit: (event: SubmitEvent) => void;
  } = $props();
  const suggestions = [
    {
      label: 'chat.suggestDiagnose',
      example: 'chat.exampleDiagnose',
      prompt: 'chat.promptDiagnose',
    },
    { label: 'chat.suggestInstall', example: 'chat.exampleInstall', prompt: 'chat.promptInstall' },
    { label: 'chat.suggestGuide', example: 'chat.exampleGuide', prompt: 'chat.promptGuide' },
  ] as const;
  async function suggest(value: string) {
    oninput(value);
    await tick();
    document.getElementById('question')?.focus();
  }
</script>

<section class="chat-page" class:empty={turns.length === 0} aria-label={$i18n.t('nav.chat')}>
  {#if turns.length === 0}<div class="welcome-wrap">
      <ChatWelcome {name} />
    </div>{:else}<ChatConversation
      {turns}
      {visible}
      {busy}
      {catalog}
      {onretry}
      {hasOlder}
      {olderLoading}
      {onolder}
      retryDisabled={modelLoading || (modelDisabled && !busy) || readOnlyReason !== null}
    />{/if}
  <div class="chat-composer-wrap">
    {#if readOnlyReason}<p class="chat-read-only" role="status">
        <Icon name="lock" />{$i18n.t(`chat.readOnly.${readOnlyReason}`)}
      </p>{/if}
    <ChatComposer
      {draft}
      disabled={disabled || readOnlyReason !== null}
      {busy}
      {onstop}
      {oninput}
      {onsubmit}
    />
    <p class="chat-input-hint">{$i18n.t('chat.inputHint')}</p>
  </div>
  {#if turns.length === 0}
    <div
      class="chat-suggestions"
      class:concealed={draft.trim().length > 0}
      inert={draft.trim().length > 0}
      aria-hidden={draft.trim().length > 0}
    >
      <p>✧ {$i18n.t('workspace.suggestions')}</p>
      {#each suggestions as item (item.label)}<button
          type="button"
          onclick={() => suggest($i18n.t(item.prompt))}
          ><strong>{$i18n.t(item.label)}</strong><span>{$i18n.t(item.example)}</span></button
        >{/each}
    </div>
  {/if}
</section>

<style>
  .chat-page {
    display: flex;
    flex-direction: column;
    flex: 1;
    min-width: 0;
    min-height: 0;
    padding: 12px 24px 20px;
    overflow: hidden;
    scrollbar-width: thin;
    scrollbar-color: var(--border) transparent;
  }
  .chat-page.empty {
    justify-content: flex-start;
    padding-top: max(24px, calc((100dvh - 620px) / 2));
    overflow-y: auto;
    overscroll-behavior: contain;
  }
  .welcome-wrap {
    flex: none;
  }
  .chat-composer-wrap {
    flex: none;
    width: min(100%, 900px);
    margin: 20px auto 0;
  }
  .chat-read-only {
    display: flex;
    gap: 8px;
    align-items: flex-start;
    margin: 0 0 8px;
    padding: 8px 12px;
    border: 1px solid var(--border);
    border-radius: 4px;
    background: var(--soft);
    color: var(--ink);
    font-size: 14px;
  }
  .chat-read-only :global(svg) {
    flex: none;
    margin-top: 1px;
  }
  .chat-suggestions {
    flex: none;
    width: min(100%, 900px);
    display: grid;
    grid-template-columns: repeat(auto-fit, minmax(min(100%, 220px), 1fr));
    gap: 12px;
    margin: 24px auto 0;
    opacity: 1;
    visibility: visible;
    transition:
      opacity 150ms ease,
      visibility 150ms;
  }
  .chat-suggestions.concealed {
    opacity: 0;
    visibility: hidden;
    pointer-events: none;
  }
  @media (prefers-reduced-motion: reduce) {
    .chat-suggestions {
      transition: none;
    }
  }
  .chat-suggestions p {
    grid-column: 1 / -1;
    margin: 0;
    color: var(--muted);
    font-size: 14px;
  }
  .chat-suggestions button {
    display: block;
    min-height: 44px;
    max-width: 100%;
    padding: 16px;
    text-align: left;
    color: var(--ink);
    border: 1px solid var(--border);
    border-radius: 8px;
    background: var(--surface);
    font-size: 16px;
    line-height: 1.5;
  }
  .chat-suggestions strong,
  .chat-suggestions span {
    display: block;
  }
  .chat-suggestions strong {
    font-size: 15px;
    font-weight: 600;
  }
  .chat-suggestions span {
    margin-top: 6px;
    color: var(--muted);
    font-size: 14px;
  }
  .chat-suggestions button:focus-visible {
    outline: 2px solid var(--accent);
    outline-offset: 3px;
  }
  .chat-suggestions button:hover {
    background: var(--soft);
  }
  @media (max-height: 600px) {
    .chat-page.empty {
      padding-top: 12px;
    }
  }
  .chat-input-hint {
    margin: 8px 12px 0;
    color: var(--muted);
    font-size: 14px;
    line-height: 1.5;
    text-align: center;
  }
</style>
