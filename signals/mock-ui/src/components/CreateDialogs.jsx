import { useState } from 'react';
import { Button, Group, Modal, Stack, Text, TextInput } from '@mantine/core';
import { useNavigate } from 'react-router-dom';
import { createProject, createWorkspace } from '../api';
import { useSession } from './Session';
import { SetupProgress, useSetupRun } from './SetupSteps';
import { projectSetupUrl } from './links';

// "Create project" and "Create workspace" from the project picker. Tripwire makes the project (and
// its Laminar side), then opens its agent setup prompt.

function useCreate(onClose) {
  const session = useSession();
  const navigate = useNavigate();
  const setup = useSetupRun();
  const create = async (call) => {
    const made = await setup.run(call);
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
    create(() => createProject(workspace.id, name.trim()));
  };
  return (
    <form onSubmit={submit}>
      <Stack>
        <Text size="sm" c="dimmed">A new project in {workspace.name}, with its own signals and keys.</Text>
        <TextInput label="Project name" placeholder="support-agent" value={name} data-autofocus
          disabled={setup.running} onChange={(e) => setName(e.currentTarget.value)} />
        <SetupProgress setup={setup} />
        <Group justify="flex-end">
          <Button variant="subtle" color="gray" onClick={onClose} disabled={setup.running}>Cancel</Button>
          <Button type="submit" loading={setup.running} disabled={!name.trim()}>Create</Button>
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

// The workspace and its first project: a workspace always has at least one project.
export function WorkspaceFields({ setup, onSubmit, submitLabel = 'Create', children }) {
  const [workspaceName, setWorkspaceName] = useState('');
  const [projectName, setProjectName] = useState('');
  const [projectEdited, setProjectEdited] = useState(false);
  // The project name follows the workspace name until it's edited.
  const project = projectEdited ? projectName : workspaceName;
  const submit = (event) => {
    event.preventDefault();
    onSubmit(workspaceName.trim(), project.trim());
  };
  return (
    <form onSubmit={submit}>
      <Stack>
        <TextInput label="Workspace name" placeholder="Acme" value={workspaceName} data-autofocus
          disabled={setup.running} onChange={(e) => setWorkspaceName(e.currentTarget.value)} />
        <TextInput label="First project name" placeholder="support-agent" value={project}
          disabled={setup.running}
          onChange={(e) => { setProjectEdited(true); setProjectName(e.currentTarget.value); }} />
        <SetupProgress setup={setup} />
        <Group justify="flex-end">
          {children}
          <Button type="submit" loading={setup.running} disabled={!workspaceName.trim() || !project.trim()}>
            {submitLabel}
          </Button>
        </Group>
      </Stack>
    </form>
  );
}

function CreateWorkspaceForm({ onClose }) {
  const { setup, create } = useCreate(onClose);
  return (
    <Stack>
      <Text size="sm" c="dimmed">A new workspace and its first project. You can invite people to it from Members.</Text>
      <WorkspaceFields setup={setup} onSubmit={(name, project) => create(() => createWorkspace(name, project))}>
        <Button variant="subtle" color="gray" onClick={onClose} disabled={setup.running}>Cancel</Button>
      </WorkspaceFields>
    </Stack>
  );
}
