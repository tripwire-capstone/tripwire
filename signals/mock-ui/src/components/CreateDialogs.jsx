import { useState } from 'react';
import { Button, Group, Modal, Stack, Text, TextInput } from '@mantine/core';
import { useNavigate } from 'react-router-dom';
import { useSession } from './Session';
import { SetupProgress, WORKSPACE_STEPS, useSetupRun } from './SetupSteps';
import { projectSetupUrl } from './links';

// "Create project" and "Create workspace" from the project picker. Both make the project and its two
// keys in Laminar, connect it to Tripwire, then open its agent setup prompt. A dialog closed half
// way keeps nothing: what Laminar already made stays there and shows in the picker as "Not connected".

function useCreate(onClose) {
  const session = useSession();
  const navigate = useNavigate();
  const setup = useSetupRun();
  const create = async (what) => {
    const made = await setup.run(what);
    if (made) {
      onClose();
      await session.reload();
      navigate(projectSetupUrl(made.projectId));
    }
  };
  return { setup, create };
}

export function CreateProjectDialog({ workspace, opened, onClose }) {
  return (
    <Modal opened={opened} onClose={onClose} title="Create project" centered>
      {/* Mounted only while open, so each opening starts empty. */}
      {opened && <CreateProjectForm workspace={workspace} onClose={onClose} />}
    </Modal>
  );
}

function CreateProjectForm({ workspace, onClose }) {
  const [name, setName] = useState('');
  const { setup, create } = useCreate(onClose);
  const submit = (event) => {
    event.preventDefault();
    create({ workspace, projectName: name.trim() });
  };
  return (
    <form onSubmit={submit}>
      <Stack>
        <Text size="sm" c="dimmed">A new project in {workspace.name}, with its own signals and keys.</Text>
        <TextInput label="Project name" placeholder="support-agent" value={name} data-autofocus
          disabled={setup.running || setup.started} onChange={(e) => setName(e.currentTarget.value)} />
        <SetupProgress setup={setup} />
        <Group justify="flex-end">
          <Button variant="subtle" color="gray" onClick={onClose} disabled={setup.running}>Cancel</Button>
          <Button type="submit" loading={setup.running} disabled={!name.trim()}>
            {setup.error ? 'Try again' : 'Create'}
          </Button>
        </Group>
      </Stack>
    </form>
  );
}

export function CreateWorkspaceDialog({ opened, onClose }) {
  return (
    <Modal opened={opened} onClose={onClose} title="Create workspace" centered>
      {opened && <CreateWorkspaceForm onClose={onClose} />}
    </Modal>
  );
}

function CreateWorkspaceForm({ onClose }) {
  const [workspaceName, setWorkspaceName] = useState('');
  const [projectName, setProjectName] = useState('');
  const [projectEdited, setProjectEdited] = useState(false);
  const { setup, create } = useCreate(onClose);
  // The project name follows the workspace name until it's edited (Laminar makes both together).
  const project = projectEdited ? projectName : workspaceName;
  const submit = (event) => {
    event.preventDefault();
    create({ workspaceName: workspaceName.trim(), projectName: project.trim() });
  };
  return (
    <form onSubmit={submit}>
      <Stack>
        <Text size="sm" c="dimmed">You become its owner and can invite people to it from Members.</Text>
        <TextInput label="Workspace name" placeholder="Acme" value={workspaceName} data-autofocus
          disabled={setup.running || setup.started} onChange={(e) => setWorkspaceName(e.currentTarget.value)} />
        <TextInput label="First project name" placeholder="support-agent" value={project}
          disabled={setup.running || setup.started}
          onChange={(e) => { setProjectEdited(true); setProjectName(e.currentTarget.value); }} />
        <SetupProgress setup={setup} steps={WORKSPACE_STEPS} />
        <Group justify="flex-end">
          <Button variant="subtle" color="gray" onClick={onClose} disabled={setup.running}>Cancel</Button>
          <Button type="submit" loading={setup.running} disabled={!workspaceName.trim() || !project.trim()}>
            {setup.error ? 'Try again' : 'Create'}
          </Button>
        </Group>
      </Stack>
    </form>
  );
}
