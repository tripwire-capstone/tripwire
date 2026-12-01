import { useState } from 'react';
import { Alert, Button, Group, Modal, Paper, Stack, Text, TextInput, Title } from '@mantine/core';
import { useNavigate } from 'react-router-dom';
import { canManage, deleteProject, renameProject, renameWorkspace } from '../api';
import { useCurrentProject } from './Project';
import { useSession } from './Session';

// Settings' "Project" section: renaming the project (the account owner and the workspace's admins),
// renaming its workspace (the owner), and deleting the project. Deleting a workspace's last project
// also deletes the workspace, so only the owner can, and never the only workspace's last project.
export default function ProjectSection() {
  const session = useSession();
  const { workspace, project } = useCurrentProject();
  const manager = canManage(workspace);
  const owner = workspace.role === 'owner';

  return (
    <Stack gap="lg">
      <NameField label="Project name" value={project.name} editable={manager}
        readOnlyNote="Only the workspace's admins and the account owner can rename it."
        save={(name) => renameProject(project.id, name)} onSaved={session.reload} />
      <NameField label="Workspace" value={workspace.name} editable={owner}
        readOnlyNote="Only the account owner can rename workspaces."
        save={(name) => renameWorkspace(workspace.id, name)} onSaved={session.reload} />
      {manager && <DeleteProject />}
    </Stack>
  );
}

function NameField({ label, value, editable, readOnlyNote, save, onSaved }) {
  const [name, setName] = useState(value);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState(null);
  const changed = name.trim() && name.trim() !== value;

  const submit = async (event) => {
    event.preventDefault();
    setSaving(true);
    setError(null);
    try {
      await save(name.trim());
      onSaved();
    } catch (failure) {
      setError(failure.message);
      setSaving(false);
    }
  };

  return (
    <form onSubmit={submit}>
      <Stack gap={6} maw={480}>
        <Group align="flex-end" gap="sm">
          <TextInput label={label} value={name} disabled={!editable || saving} style={{ flex: 1 }}
            onChange={(e) => setName(e.currentTarget.value)} />
          {editable && <Button type="submit" variant="light" loading={saving} disabled={!changed}>Rename</Button>}
        </Group>
        {!editable && <Text size="xs" c="dimmed">{readOnlyNote}</Text>}
        {error && <Alert color="red" variant="light">{error}</Alert>}
      </Stack>
    </form>
  );
}

function DeleteProject() {
  const session = useSession();
  const navigate = useNavigate();
  const { workspace, project } = useCurrentProject();
  const [open, setOpen] = useState(false);
  const [typed, setTyped] = useState('');
  const [deleting, setDeleting] = useState(false);
  const [error, setError] = useState(null);

  const last = workspace.projects.length === 1;
  const onlyWorkspace = session.data.workspaces.length === 1;
  let blocked = null;
  if (last && onlyWorkspace) blocked = 'This is the last project of the only workspace, so it can\'t be deleted.';
  else if (last && workspace.role !== 'owner') {
    blocked = `This is ${workspace.name}'s last project: deleting it deletes the workspace, which only the account owner can do.`;
  }

  const close = () => {
    setOpen(false);
    setTyped('');
    setError(null);
  };
  const confirm = async () => {
    setDeleting(true);
    setError(null);
    try {
      await deleteProject(project.id, typed.trim());
      await session.reload();
      navigate('/', { replace: true });
    } catch (failure) {
      setError(failure.message);
      setDeleting(false);
    }
  };

  return (
    <Paper withBorder radius="md" p="md" maw={640} style={{ borderColor: 'var(--mantine-color-red-9)' }}>
      <Stack gap="sm">
        <Title order={5}>Delete project</Title>
        <Text size="sm" c="dimmed">
          Deletes {project.name}&apos;s signals, events and clusters in Tripwire, and its traces and keys in Laminar.
          {last && !blocked && ` It's ${workspace.name}'s last project, so the workspace is deleted too.`}
          {' '}This can&apos;t be undone.
        </Text>
        {blocked && <Text size="sm">{blocked}</Text>}
        <Group>
          <Button color="red" variant="light" disabled={Boolean(blocked)} onClick={() => setOpen(true)}>Delete project</Button>
        </Group>
      </Stack>

      <Modal opened={open} onClose={close} title={`Delete ${project.name}`} centered>
        <Stack gap="md">
          <Text size="sm">
            Everything in this project is deleted, here and in Laminar
            {last ? `, and so is the workspace ${workspace.name}` : ''}. This can&apos;t be undone.
          </Text>
          <Alert color="yellow" variant="light">
            Stop the agent sending traces to it first: its agent key can keep working for up to a day after the project
            is gone, and anything it sends is lost.
          </Alert>
          <TextInput label={`Type ${project.name} to confirm`} value={typed} data-autofocus
            onChange={(e) => setTyped(e.currentTarget.value)} />
          {error && <Alert color="red" variant="light">{error}</Alert>}
          <Group justify="flex-end">
            <Button variant="subtle" color="gray" onClick={close} disabled={deleting}>Cancel</Button>
            <Button color="red" loading={deleting} disabled={typed.trim() !== project.name} onClick={confirm}>
              Delete project
            </Button>
          </Group>
        </Stack>
      </Modal>
    </Paper>
  );
}
