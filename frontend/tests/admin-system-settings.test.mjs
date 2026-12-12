import assert from 'node:assert/strict';
import test from 'node:test';
import { fileURLToPath } from 'node:url';
import { createServer } from 'vite';
import { svelte } from '@sveltejs/vite-plugin-svelte';

/** Render the admin system settings pieces once and share them across assertions. */
async function withServer(run) {
  const server = await createServer({
    root: fileURLToPath(new URL('../', import.meta.url)),
    cacheDir: fileURLToPath(new URL('../dist/.admin-system-settings-cache', import.meta.url)),
    configFile: false,
    plugins: [svelte()],
    server: { middlewareMode: true, hmr: false },
    appType: 'custom',
  });
  try {
    const { render } = await server.ssrLoadModule('svelte/server');
    const { initI18n, i18n } = await server.ssrLoadModule('/src/lib/i18n/index.ts');
    await initI18n();
    const { get } = await server.ssrLoadModule('svelte/store');
    await run({ server, render, t: (key) => get(i18n).t(key) });
  } finally {
    await server.close();
  }
}

const replyState = (overrides = {}) => ({
  metadata: { configured: true, has_api_key: true },
  baseUrl: 'https://provider.test/v1',
  apiKey: '',
  keyAction: 'keep',
  networkMode: 'direct',
  proxyUrl: '',
  busy: false,
  verified: true,
  canApply: true,
  canKeep: true,
  uncertain: false,
  errorCode: null,
  saved: false,
  dirty: false,
  models: [
    { id: 'vendor/a', name: 'A', available: true },
    { id: 'vendor/b', name: 'B', available: false },
  ],
  allowedModelIds: ['vendor/a'],
  defaultModelId: 'vendor/a',
  open() {},
  close() {},
  verify() {},
  apply() {},
  probe() {},
  setPolicy() {},
  ...overrides,
});

test('system settings nav shows a fixed group label and per-connection status icons', async () => {
  await withServer(async ({ server, render, t }) => {
    const { default: SettingsPanel } = await server.ssrLoadModule(
      '/src/lib/features/settings/SettingsPanel.svelte',
    );
    const theme = { preference: 'system', resolved: 'light', choose() {} };
    const html = render(SettingsPanel, {
      props: { theme, system: true, connectionStatus: { reply: true, embedding: false } },
    }).body;
    assert.match(html, /<span class="group-label[^"]*"/);
    assert.ok(html.includes(t('ai.connections')));
    assert.doesNotMatch(html, /aria-expanded/, 'the group is no longer collapsible');
    const statuses = [...html.matchAll(/class="connection-status([^"]*)"/g)].map((m) => m[1]);
    assert.deepEqual(
      statuses.map((s) => s.includes('configured')),
      [true, false],
    );
    assert.ok(html.includes(t('ai.status.configured')));
    assert.ok(html.includes(t('ai.status.unconfigured')));

    const loading = render(SettingsPanel, { props: { theme, system: true } }).body;
    assert.doesNotMatch(loading, /class="connection-status/, 'no icon before metadata loads');
  });
});

test('connection form uses an icon reload, two-column fields and probe beside apply', async () => {
  await withServer(async ({ server, render, t }) => {
    const { default: Form } = await server.ssrLoadModule(
      '/src/lib/features/ai/connections/LlmConnectionForm.svelte',
    );
    const html = render(Form, { props: { state: replyState(), active: false } }).body;

    const reload = html.match(/<button[^>]*class="reload[^"]*"[^>]*>[\s\S]*?<\/button>/)[0];
    assert.ok(reload.includes(`aria-label="${t('common.reload')}"`));
    assert.ok(reload.includes('<svg'), 'reload renders the shared icon');
    assert.ok(!reload.includes('↻'));

    const fields = html.slice(
      html.indexOf('class="fields'),
      html.indexOf('class="connection-actions'),
    );
    assert.ok(fields.includes('class="key-extra'));
    assert.ok(fields.includes('class="network-settings'), 'network sits in the field grid');
    assert.ok(fields.includes(t('llm.org.savedKey')));

    const footer = html.slice(html.indexOf('class="form-footer'));
    const actions = footer.slice(footer.indexOf('class="footer-actions'));
    const probeAt = actions.indexOf(`>${t('ai.probe')}</button>`);
    const applyAt = actions.indexOf(`>${t('llm.org.apply')}</button>`);
    assert.ok(probeAt > 0 && applyAt > probeAt, 'probe comes right before apply');
    assert.equal(html.split(`>${t('ai.probe')}</button>`).length, 2, 'one probe button');

    assert.match(html, /class="model-item[^"]*is-unavailable/);
    const unverified = render(Form, {
      props: { state: replyState({ verified: false }), active: false },
    }).body;
    assert.ok(!unverified.includes(`>${t('ai.probe')}</button>`), 'probe waits for verification');
  });
});
