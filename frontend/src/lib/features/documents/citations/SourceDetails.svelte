<script lang="ts">
  import { i18n } from '../../../i18n/index.ts';
  import Icon from '../../../shared/Icon.svelte';
  import { documentContentUrl } from '../documents-api.ts';
  import { citationPages, type Citation } from './citation.ts';
  let { citation, text }: { citation: Citation; text?: string } = $props();
  const pages = $derived(citationPages(citation));
</script>

<p class="source-name">{citation.title}</p>
{#if pages !== null}<p class="source-pages">{$i18n.t('citations.page')} {pages}</p>{/if}
<p class="source-links">
  <a
    href={documentContentUrl(citation.document_id, { page: citation.page_start })}
    target="_blank"
    rel="noopener noreferrer"
    ><Icon name="external-link" size={16} />{$i18n.t('citations.openDocument')}</a
  >
  <a href={documentContentUrl(citation.document_id, { download: true })} download
    ><Icon name="download" size={16} />{$i18n.t('documents.actions.downloadShort')}</a
  >
</p>
{#if text !== undefined}<p class="excerpt">{text}</p>{/if}
<details>
  <summary>{$i18n.t('citations.details')}</summary>
  <dl>
    <div>
      <dt>{$i18n.t('citations.citation')}</dt>
      <dd>{citation.citation_id}</dd>
    </div>
    <div>
      <dt>{$i18n.t('citations.document')}</dt>
      <dd>{citation.document_id}</dd>
    </div>
    <div>
      <dt>{$i18n.t('citations.chunk')}</dt>
      <dd>{citation.chunk_id} · #{citation.ordinal}</dd>
    </div>
    <div>
      <dt>{$i18n.t('citations.offset')}</dt>
      <dd>{citation.start_offset}–{citation.end_offset}</dd>
    </div>
    <div>
      <dt>{$i18n.t('citations.hash')}</dt>
      <dd>{citation.source_hash}</dd>
    </div>
  </dl>
</details>

<style>
  p {
    overflow-wrap: anywhere;
    line-height: 1.65;
  }
  .source-name {
    font-weight: 650;
  }
  .source-pages {
    color: var(--muted);
  }
  .source-links {
    display: flex;
    flex-wrap: wrap;
    gap: 16px;
  }
  .source-links a {
    display: inline-flex;
    align-items: center;
    gap: 6px;
    min-height: 44px;
    color: var(--accent);
  }
  .excerpt {
    white-space: pre-wrap;
    padding: 16px;
    background: var(--soft);
    border-radius: 4px;
  }
  summary {
    min-height: 44px;
    padding: 12px 0;
    cursor: pointer;
    color: var(--accent);
  }
  dl {
    font-size: 13px;
    display: grid;
    gap: 10px;
  }
  dl div {
    display: grid;
    grid-template-columns: 110px minmax(0, 1fr);
    gap: 12px;
  }
  dt {
    color: var(--muted);
  }
  dd {
    margin: 0;
    overflow-wrap: anywhere;
  }
</style>
