import { useCallback, useEffect, useState } from 'react';
import {
  ActionIcon, Alert, Anchor, Button, Code, CopyButton, Divider, Group, Loader, Paper, Select, Stack, Text, Title,
  Tooltip,
} from '@mantine/core';
import { IconCheck, IconCopy, IconLock } from '@tabler/icons-react';
import { Link, useNavigate } from 'react-router-dom';
import { createAgentKey, loadAgent } from '../api';
import { agentPrompt, envBlock, installCommand } from '../components/agentPrompt';
import { homeUrl, newTripwireUrl, projectSetupUrl } from '../components/links';
import { useCurrentProject } from '../components/Project';
import { useSession } from '../components/Session';
import { SetupFrame } from './Setup';

const ICON_SIZE = 18;
const ICON_STROKE = 1.6;

// How to connect a project's agent: shown right after the project is created, and later from the
// project picker. The settings to copy into the agent's .env, the install command (once per
// computer: skills and MCP server), and a prompt for the coding agent. Nothing writes .env for you.
export default function ProjectSetup() {
  const session = useSession();
  const navigate = useNavigate();
  const { project } = useCurrentProject();
  const [agent, setAgent] = useState(null);
  const [error, setError] = useState(null);
  const [creating, setCreating] = useState(false);

  const load = useCallback(() => {
    setAgent(null);
    loadAgent(project.id === 'local' ? null : project.id).then(setAgent, (failure) => setError(failure.message));
  }, [project.id]);
  useEffect(load, [load]);

  const createKey = async () => {
    setCreating(true);
    setError(null);
    try {
      setAgent(await createAgentKey(project.id));
    } catch (failure) {
      setError(failure.message);
    } finally {
      setCreating(false);
    }
  };

  const name = project.name ?? 'Laminar project';
  const loggedIn = session.data?.auth === 'cognito';
  const hasKey = Boolean(agent?.ingestKey);
  const projects = loggedIn ? projectOptions(session.data) : [];

  return (
    <SetupFrame>
      <Paper withBorder radius="md" p="xl">
        <Stack gap="lg">
          <div>
            <Title order={2}>Set up {name}</Title>
            <Text c="dimmed" mt={4}>
              Follow the steps below to start sending traces to Tripwire:
            </Text>
          </div>
          {projects.length > 1 && (
            <Select label="Project" data={projects} value={project.id} allowDeselect={false}
              searchable={projects.length > 6} onChange={(id) => navigate(projectSetupUrl(id))} />
          )}
          {error && <Alert color="red" variant="light">{error}</Alert>}
          {!agent && !error && <Loader size="sm" />}
          {agent && !hasKey && (
            <Alert color="yellow" variant="light" title="No agent key yet">
              {loggedIn
                ? 'The settings need an ingest-only key: it can send traces but not read them.'
                : 'Set LMNR_INGEST_API_KEY in the backend\'s .env to show one here.'}
              {loggedIn && (
                <Group mt="sm">
                  <Button size="xs" loading={creating} onClick={createKey}>Create agent key</Button>
                </Group>
              )}
            </Alert>
          )}
          {agent && (
            <>
              <Step n={1} title="Add these settings to your agent's .env">
                <CopyBox label="settings" text={envBlock(agent)} mono
                  footer={hasKey && (
                    <Group gap={6} wrap="nowrap">
                      <IconLock size={14} stroke={ICON_STROKE} />
                      <Text size="xs" c="dimmed">
                        Your project&apos;s ingest key is included. Don&apos;t share these publicly.
                      </Text>
                    </Group>
                  )} />
              </Step>
              <Step n={2} title="Install Tripwire's MCP server">
                <CopyBox label="install command" text={installCommand()} mono />
              </Step>
              <Step n={3} title="Ask your coding agent to set up the SDK:">
                <CopyBox label="setup prompt" text={agentPrompt({ projectName: name })} />
              </Step>
            </>
          )}
          <Group justify="space-between">
            <Anchor component={Link} to={homeUrl()} size="sm" c="dimmed">Go to Tripwire</Anchor>
            <Button variant="light" component={Link} to={newTripwireUrl()}>Create your first signal</Button>
          </Group>
        </Stack>
      </Paper>
    </SetupFrame>
  );
}

// The projects the person can see, as "Workspace / project".
function projectOptions(data) {
  return (data.workspaces ?? []).flatMap((w) => w.projects.map((p) => ({ value: p.id, label: `${w.name} / ${p.name}` })));
}

function Step({ n, title, children }) {
  return (
    <Stack gap="xs">
      <Text fw={600} size="sm">{n}. {title}</Text>
      {children}
    </Stack>
  );
}

function CopyBox({ label, text, mono, footer }) {
  return (
    <Paper withBorder radius="md" p="md" pos="relative">
      <CopyButton value={text} timeout={1500}>
        {({ copied, copy }) => (
          <Tooltip label={copied ? 'Copied' : 'Copy'} withArrow position="left">
            <ActionIcon variant="subtle" color={copied ? 'green' : 'gray'} onClick={copy} aria-label={`Copy ${label}`}
              pos="absolute" top={8} right={8}>
              {copied ? <IconCheck size={ICON_SIZE} /> : <IconCopy size={ICON_SIZE} stroke={ICON_STROKE} />}
            </ActionIcon>
          </Tooltip>
        )}
      </CopyButton>
      {mono
        ? <Code block pr={40} style={{ whiteSpace: 'pre-wrap', wordBreak: 'break-all' }}>{text}</Code>
        : <Text size="sm" pr={40} style={{ whiteSpace: 'pre-wrap', wordBreak: 'break-word' }}>{text}</Text>}
      {footer && (
        <>
          <Divider my="sm" />
          {footer}
        </>
      )}
    </Paper>
  );
}
