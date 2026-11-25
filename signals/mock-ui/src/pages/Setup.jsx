import { useState } from 'react';
import { Anchor, Button, Center, Group, Paper, Stack, Text, TextInput, Title } from '@mantine/core';
import { Link, Navigate, useNavigate } from 'react-router-dom';
import { defaultProject, devLogout } from '../api';
import { SessionWait, useSession } from '../components/Session';
import { SetupProgress, WORKSPACE_STEPS, useSetupRun } from '../components/SetupSteps';
import { projectSetupUrl, projectUrl } from '../components/links';

// First-time setup: the page users land on after their first login, before anything is connected.
//   not set up, logged in    the form: name a workspace and project; Tripwire creates both and its keys
//   set up, no workspace     "ask whoever set it up to invite you"
//   set up, in a workspace   straight to their project (more projects come from the project picker)
//   not set up, locally      how to connect with .env keys
// A project's own agent setup prompt is ProjectSetup.jsx.
export default function Setup() {
  const session = useSession();
  if (session.status !== 'ready') return <SessionWait session={session} />;
  const data = session.data;
  const { auth, setup, workspaces } = data;

  if (setup.connected && (auth !== 'cognito' || workspaces.length)) {
    const id = defaultProject(data);
    if (id) return <Navigate to={projectUrl(id)} replace />;
  }

  let content;
  if (auth !== 'cognito') content = <LocalNotConnected />;
  else if (setup.connected) content = <NotInvited setupBy={setup.setupBy} />;
  else content = <SetupForm workspace={workspaces[0] ?? null} />;

  return (
    <SetupFrame>
      <Paper withBorder radius="md" p="xl">{content}</Paper>
    </SetupFrame>
  );
}

// The full-screen frame of the setup pages, with the pretend login's "Log out" locally.
export function SetupFrame({ children }) {
  const session = useSession();
  return (
    <Center mih="100vh" p="lg">
      <Stack w="100%" maw={720} gap="xs">
        {children}
        {session.data?.dev && (
          <Text size="xs" c="dimmed" ta="center">
            {session.data.email} ·{' '}
            <Anchor component="button" size="xs" onClick={() => devLogout().then(session.reload)}>Log out</Anchor>
          </Text>
        )}
      </Stack>
    </Center>
  );
}

function SetupForm({ workspace }) {
  const session = useSession();
  const navigate = useNavigate();
  const setup = useSetupRun();
  const [workspaceName, setWorkspaceName] = useState('');
  const [projectName, setProjectName] = useState('');
  const [projectEdited, setProjectEdited] = useState(false);

  // The project name follows the workspace name until it's edited.
  const project = projectEdited ? projectName : workspaceName;
  const ready = project.trim() && (workspace || workspaceName.trim());

  const submit = async (event) => {
    event.preventDefault();
    const made = await setup.run({ workspace, workspaceName: workspaceName.trim(), projectName: project.trim() });
    if (made) {
      await session.reload();
      navigate(projectSetupUrl(made.projectId));
    }
  };

  return (
    <form onSubmit={submit}>
      <Stack gap="lg">
        <div>
          <Title order={2}>Set up Tripwire</Title>
          <Text c="dimmed" mt={4}>
            {workspace
              ? `Name the project your agent will send traces to. It's created in your workspace ${workspace.name}.`
              : 'Name your workspace and the project your agent will send traces to. You become the workspace owner and can invite your team afterwards.'}
          </Text>
        </div>
        {!workspace && (
          <TextInput label="Workspace name" placeholder="Acme" value={workspaceName} data-autofocus
            disabled={setup.running || setup.started} onChange={(e) => setWorkspaceName(e.currentTarget.value)} />
        )}
        <TextInput label="Project name" placeholder="support-agent" value={project}
          disabled={setup.running || setup.started}
          onChange={(e) => { setProjectEdited(true); setProjectName(e.currentTarget.value); }} />
        <SetupProgress setup={setup} steps={workspace ? undefined : WORKSPACE_STEPS} />
        <Group justify="flex-end">
          <Button type="submit" loading={setup.running} disabled={!ready}>
            {setup.error ? 'Try again' : 'Create'}
          </Button>
        </Group>
      </Stack>
    </form>
  );
}

function NotInvited({ setupBy }) {
  return (
    <Stack gap="sm">
      <Title order={2}>Tripwire is already set up</Title>
      <Text c="dimmed">
        You aren&apos;t in any of its workspaces yet.{' '}
        {setupBy ? <>Ask <Text span fw={600} c="bright">{setupBy}</Text> to invite you from the Members page.</>
          : 'Ask whoever set it up to invite you from the Members page.'}
      </Text>
    </Stack>
  );
}

function LocalNotConnected() {
  return (
    <Stack gap="sm">
      <Title order={2}>Not connected yet</Title>
      <Text c="dimmed">
        Running locally, Tripwire connects with the keys in the backend&apos;s .env: set LMNR_PROJECT_API_KEY and
        LMNR_PROJECT_ID, then restart it. On AWS, this page creates the project and keys for you.
      </Text>
      <Group><Anchor component={Link} to="/" size="sm">Go to Tripwire</Anchor></Group>
    </Stack>
  );
}
