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
    projectId: null,
  });
  assert.deepEqual(nav.readWorkspaceLocation('https://app.test/?view=admin-users'), {
    view: 'admin-users',
    conversationId: null,
    projectId: null,
  });
});

test('project view keeps its project id in the URL and falls back without one', async () => {
  const nav = await import('../src/lib/app/navigation.ts');
  assert.deepEqual(nav.readWorkspaceLocation('https://app.test/?view=project&project=p1'), {
    view: 'project',
    conversationId: null,
    projectId: 'p1',
  });
  assert.deepEqual(nav.readWorkspaceLocation('https://app.test/?view=project&project=%20'), {
    view: 'projects',
    conversationId: null,
    projectId: null,
  });
  // A project id on another view is ignored.
  assert.equal(
    nav.readWorkspaceLocation('https://app.test/?view=documents&project=p1').projectId,
    null,
  );
  const opened = nav.workspaceViewUrl('https://app.test/?other=keep', 'project', 'p 1');
  assert.equal(opened.searchParams.get('view'), 'project');
  assert.equal(opened.searchParams.get('project'), 'p 1');
  assert.equal(opened.searchParams.get('other'), 'keep');
  const left = nav.workspaceViewUrl(opened.href, 'projects');
  assert.equal(left.searchParams.has('project'), false);
  assert.equal(left.searchParams.get('view'), 'projects');
});
