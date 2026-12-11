<script lang="ts">
  import { i18n } from '../../i18n/index.ts';
  import SurfaceDialog from '../../shared/SurfaceDialog.svelte';
  import {
    MAX_PROJECT_DESCRIPTION_LENGTH,
    MAX_PROJECT_NAME_LENGTH,
    PROJECT_CODE_PATTERN,
    type AdminProject,
    type AdminProjectErrorCode,
    type ProjectInput,
  } from './admin-projects-api.ts';
  import type { AdminProjectResult } from './admin-projects-state.svelte.ts';

  /**
   * Create a project, or edit the name and description of one.
   *
   * Without `project` the form creates; with it the code is shown read-only, because a
   * project code never changes. The dialog stays open with the typed values on failure.
   */
  let {
    open,
    project = null,
    onsubmit,
    onclose,
  }: {
    open: boolean;
    project?: AdminProject | null;
    onsubmit: (input: ProjectInput) => Promise<AdminProjectResult>;
    onclose: () => void;
  } = $props();

  type Field = 'code' | 'name' | 'description';
  let code = $state('');
  let name = $state('');
  let description = $state('');
  let errors = $state<Partial<Record<Field | 'form', AdminProjectErrorCode>>>({});
  let busy = $state(false);

  // Fill the fields each time the dialog opens.
  $effect(() => {
    if (!open) return;
    code = project?.code ?? '';
    name = project?.name ?? '';
    description = project?.description ?? '';
    errors = {};
    busy = false;
  });

  // Which input shows each server error; other codes appear above the buttons.
  const fieldOf: Partial<Record<AdminProjectErrorCode, Field>> = {
    code_invalid: 'code',
    code_immutable: 'code',
    project_code_taken: 'code',
    name_required: 'name',
    name_too_long: 'name',
    project_name_taken: 'name',
    description_too_long: 'description',
  };

  function check(): typeof errors {
    const found: typeof errors = {};
    if (!project && !PROJECT_CODE_PATTERN.test(code.trim())) found.code = 'code_invalid';
    if (!name.trim()) found.name = 'name_required';
    else if (name.trim().length > MAX_PROJECT_NAME_LENGTH) found.name = 'name_too_long';
    if (description.length > MAX_PROJECT_DESCRIPTION_LENGTH)
      found.description = 'description_too_long';
    return found;
  }

  async function submit(event: SubmitEvent) {
    event.preventDefault();
    if (busy) return;
    errors = check();
    if (Object.keys(errors).length) return;
    busy = true;
    const result = await onsubmit({ code: code.trim(), name: name.trim(), description });
    busy = false;
    if (result.ok) {
      onclose();
      return;
    }
    const field = fieldOf[result.code];
    errors = field ? { [field]: result.code } : { form: result.code };
  }

  const errorText = (code: AdminProjectErrorCode | undefined) =>
    code ? $i18n.t(`adminProjects.errors.${code}`) : '';
</script>

<SurfaceDialog
  {open}
  title={$i18n.t(project ? 'adminProjects.editTitle' : 'adminProjects.createTitle')}
  {onclose}
  closeDisabled={busy}
>
  <form class="project-form" novalidate onsubmit={submit}>
    <!-- Each label holds only the field name; help, counter and errors are descriptions. -->
    <div class="field">
      <label for="project-code">{$i18n.t('adminProjects.fields.code')}</label>
      <input
        id="project-code"
        value={code}
        oninput={(event) => (code = event.currentTarget.value)}
        readonly={project !== null}
        maxlength="100"
        autocomplete="off"
        spellcheck="false"
        data-dialog-initial-focus={project ? undefined : ''}
        aria-invalid={errors.code ? 'true' : undefined}
        aria-describedby="project-code-help project-code-error"
      />
      <small id="project-code-help">
        {$i18n.t(project ? 'adminProjects.codeLocked' : 'adminProjects.codeHelp')}
      </small>
      {#if errors.code}<small class="error" id="project-code-error">{errorText(errors.code)}</small
        >{/if}
    </div>
    <div class="field">
      <label for="project-name">{$i18n.t('adminProjects.fields.name')}</label>
      <input
        id="project-name"
        bind:value={name}
        maxlength={MAX_PROJECT_NAME_LENGTH}
        autocomplete="off"
        data-dialog-initial-focus={project ? '' : undefined}
        aria-invalid={errors.name ? 'true' : undefined}
        aria-describedby="project-name-error"
      />
      {#if errors.name}<small class="error" id="project-name-error">{errorText(errors.name)}</small
        >{/if}
    </div>
    <div class="field">
      <label for="project-description">{$i18n.t('adminProjects.fields.description')}</label>
      <textarea
        id="project-description"
        bind:value={description}
        rows="4"
        maxlength={MAX_PROJECT_DESCRIPTION_LENGTH}
        aria-invalid={errors.description ? 'true' : undefined}
        aria-describedby="project-description-error"></textarea>
      <small class="counter">{description.length}/{MAX_PROJECT_DESCRIPTION_LENGTH}</small>
      {#if errors.description}<small class="error" id="project-description-error"
          >{errorText(errors.description)}</small
        >{/if}
    </div>
    {#if errors.form}<p class="error" role="alert">{errorText(errors.form)}</p>{/if}
    <div class="actions">
      <button type="button" onclick={onclose} disabled={busy}>{$i18n.t('admin.cancel')}</button>
      <button class="primary" type="submit" disabled={busy}>
        {$i18n.t(project ? 'adminProjects.save' : 'adminProjects.create')}
      </button>
    </div>
  </form>
</SurfaceDialog>

<style>
  .project-form {
    display: grid;
    gap: 16px;
  }
  .field {
    display: grid;
    gap: 6px;
  }
  label {
    font-weight: 600;
  }
  input,
  textarea {
    min-height: 44px;
    padding: 10px 12px;
    border: 1px solid var(--border);
    border-radius: 4px;
    background: var(--surface);
    color: var(--ink);
    font: inherit;
  }
  textarea {
    resize: vertical;
  }
  input[readonly] {
    color: var(--muted);
  }
  small {
    color: var(--muted);
  }
  .counter {
    justify-self: end;
  }
  .error {
    margin: 0;
    color: var(--error);
  }
  .actions {
    display: flex;
    justify-content: flex-end;
    gap: 12px;
  }
  .actions button {
    min-height: 44px;
    padding: 10px 18px;
    border: 1px solid var(--border);
    border-radius: 8px;
    background: var(--surface);
    color: var(--ink);
  }
  .actions .primary {
    background: var(--ink);
    color: var(--surface);
  }
  button:disabled {
    opacity: 0.6;
  }
</style>
