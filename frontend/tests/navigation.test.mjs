import assert from 'node:assert/strict';
import test from 'node:test';

test('navigation helpers preserve unrelated URL state and normalize chat', async () => {
  const nav = await import('../src/lib/app/navigation.ts').catch(() => null);
  assert.ok(nav, 'Workspace URL behavior must have an app owner');
  const initial = new URL('https://app.test/?view=projects&conversation=c&other=keep#anchor');
  const next = nav.workspaceViewUrl(initial.href, 'chat');
  assert.equal(next.searchParams.has('view'), false);
  assert.equal(next.searchParams.get('conversation'), 'c');
  assert.equal(next.searchParams.get('other'), 'keep');
  assert.equal(next.hash, '#anchor');
  assert.equal(initial.searchParams.get('view'), 'projects');
  const cleared = nav.conversationUrl(next.href, '');
  assert.equal(cleared.searchParams.has('conversation'), false);
  assert.equal(cleared.searchParams.get('other'), 'keep');
});

test('navigation parsing defaults unknown views without granting admin access', async () => {
  const nav = await import('../src/lib/app/navigation.ts').catch(() => null);
  assert.ok(nav, 'Workspace URL behavior must have an app owner');
  assert.deepEqual(nav.readWorkspaceLocation('https://app.test/?view=unknown&conversation=c'), {
    view: 'chat',
    conversationId: 'c',
  });
  assert.deepEqual(nav.readWorkspaceLocation('https://app.test/?view=admin-users'), {
    view: 'admin-users',
    conversationId: null,
  });
});
