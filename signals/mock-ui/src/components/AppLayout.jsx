import { useState } from 'react';
import {
  Alert, Anchor, AppShell, Burger, Group, Menu, Text, Title, UnstyledButton, NavLink as MantineNavLink,
} from '@mantine/core';
import { useDisclosure } from '@mantine/hooks';
import {
  IconAlertTriangle, IconArrowLeft, IconBroadcast, IconCheck, IconChevronDown, IconExternalLink, IconHome,
  IconLogout, IconMessages, IconPlus, IconRocket, IconSettings, IconTerminal2, IconUsers,
} from '@tabler/icons-react';
import { Link, NavLink, Outlet, useLocation } from 'react-router-dom';
import { canCreateWorkspace, canManage, devLogout, useSettings } from '../api';
import { CreateProjectDialog, CreateWorkspaceDialog } from './CreateDialogs';
import { useCurrentProject } from './Project';
import { useSession } from './Session';
import { homeUrl, membersUrl, projectSetupUrl, projectUrl, settingsUrl, tracesUrl, tripwireListUrl } from './links';
import { devUrl } from './links'; // dev view

const ICON_SIZE = 18;
const ICON_STROKE = 1.6;
const menuIcon = (Icon) => <Icon size={14} stroke={ICON_STROKE} />;

function SidebarLink({ to, label, icon: Icon, end, dimmed, onClick }) {
  return (
    <NavLink to={to} end={end} onClick={onClick} style={{ textDecoration: 'none', color: 'inherit' }}>
      {({ isActive }) => (
        <MantineNavLink component="span" label={label} active={isActive} c={dimmed ? 'dimmed' : undefined}
          leftSection={<Icon size={ICON_SIZE} stroke={ICON_STROKE} />} />
      )}
    </NavLink>
  );
}

// Shown on every page while the project has no Laminar key, or no OpenAI key (not on Settings itself,
// which says the same thing in place). Nothing shows while settings load or when the API can't be
// reached: pages show their own "can't reach the API" message.
function NotConnectedBanner({ settings }) {
  const { pathname } = useLocation();
  if (!settings || settings.connected || pathname === settingsUrl()) return null;
  const noLaminar = settings.laminar.source === 'missing';
  return (
    <Alert color="yellow" variant="light" icon={<IconAlertTriangle size={ICON_SIZE} />} mb="lg"
      title="Not connected yet">
      {noLaminar
        ? <>Tripwire isn&apos;t connected to a Laminar project yet.{' '}
          <Anchor component={Link} to={projectSetupUrl()} inherit>Finish setup</Anchor>.</>
        : <>Signals need an OpenAI key. You&apos;ll be asked for it when you turn on a signal, or add it in{' '}
          <Anchor component={Link} to={settingsUrl('openai')} inherit>Settings</Anchor>.</>}
    </Alert>
  );
}

// The project picker in the header: a workspace's projects, and "All workspaces" to switch workspace.
// The account owner creates workspaces; the owner and a workspace's admins create its projects.
function ProjectPicker({ onCreateProject, onCreateWorkspace }) {
  const session = useSession();
  const { workspace, project } = useCurrentProject();
  const { workspaces = [], email, dev } = session.data ?? {};
  const [viewing, setViewing] = useState(workspace?.id ?? null);
  const [allWorkspaces, setAllWorkspaces] = useState(false);
  const shown = workspaces.find((w) => w.id === viewing) ?? workspace;
  const name = project.name ?? 'Laminar project';

  const reset = () => { setViewing(workspace?.id ?? null); setAllWorkspaces(false); };

  return (
    <Menu position="bottom-start" width={260} withinPortal onOpen={reset}>
      <Menu.Target>
        <UnstyledButton aria-label="Switch project">
          <Group gap={6} wrap="nowrap">
            <Text size="sm" fw={500} truncate maw={200}>{name}</Text>
            <IconChevronDown size={14} stroke={ICON_STROKE} />
          </Group>
        </UnstyledButton>
      </Menu.Target>
      <Menu.Dropdown>
        {allWorkspaces ? (
          <>
            <Menu.Label>Workspaces</Menu.Label>
            {workspaces.map((w) => (
              <Menu.Item key={w.id} closeMenuOnClick={false}
                leftSection={w.id === workspace?.id ? menuIcon(IconCheck) : <span style={{ width: 14 }} />}
                onClick={() => { setViewing(w.id); setAllWorkspaces(false); }}>
                {w.name}
              </Menu.Item>
            ))}
            {canCreateWorkspace(session.data) && (
              <>
                <Menu.Divider />
                <Menu.Item leftSection={menuIcon(IconPlus)} onClick={onCreateWorkspace}>Create workspace</Menu.Item>
              </>
            )}
          </>
        ) : (
          <>
            {workspaces.length > 0 && (
              <Menu.Item leftSection={menuIcon(IconArrowLeft)} closeMenuOnClick={false}
                onClick={() => setAllWorkspaces(true)}>
                All workspaces
              </Menu.Item>
            )}
            <Menu.Label>{shown ? shown.name : 'Projects'}</Menu.Label>
            {shown ? shown.projects.map((p) => (
              <Menu.Item key={p.id} component={Link} to={projectUrl(p.id)}
                leftSection={p.id === project.id ? menuIcon(IconCheck) : <span style={{ width: 14 }} />}>
                {p.name}
              </Menu.Item>
            )) : (
              <Menu.Item leftSection={menuIcon(IconCheck)}>{name}</Menu.Item>
            )}
            {/* The current project's: only next to it, not while looking at another workspace */}
            {(!shown || shown.id === workspace?.id) && (
              <Menu.Item leftSection={menuIcon(IconRocket)} component={Link} to={projectSetupUrl()}>
                Setup instructions
              </Menu.Item>
            )}
            {shown && canManage(shown) && (
              <>
                <Menu.Divider />
                <Menu.Item leftSection={menuIcon(IconPlus)} onClick={() => onCreateProject(shown)}>
                  Create project
                </Menu.Item>
              </>
            )}
          </>
        )}
        {/* Local development's pretend login: log out to come back as someone else (a teammate, say) */}
        {dev && (
          <>
            <Menu.Divider />
            <Menu.Label>{email}</Menu.Label>
            <Menu.Item leftSection={menuIcon(IconLogout)} onClick={() => devLogout().then(session.reload)}>
              Log out
            </Menu.Item>
          </>
        )}
      </Menu.Dropdown>
    </Menu>
  );
}

// Development only: Laminar's own pages for the project, in a new tab. People never use Laminar, so
// it's hidden behind the real login (the API also leaves the address out there).
function LaminarLink({ url, session }) {
  const realLogin = session.data?.auth === 'cognito' && !session.data?.dev;
  if (!url || realLogin) return null;
  return (
    <MantineNavLink component="a" href={url} target="_blank" rel="noreferrer"
      label="Laminar's free tier features" leftSection={<IconExternalLink size={ICON_SIZE} stroke={ICON_STROKE} />} />
  );
}

// The frame around every page of a project: header (product name and project picker), sidebar, and
// the "not connected yet" banner.
// Notifications (bell, page, sidebar link) come back with alerts: FEATURES.notifications, HIDDEN_CONTROLS.md.
export default function AppLayout() {
  const [opened, { toggle, close }] = useDisclosure();
  // Loaded once here and shared with the Settings page, so saving a key updates the banner at once.
  const settings = useSettings();
  const session = useSession();
  const loggedIn = session.data?.auth === 'cognito';
  const [creatingIn, setCreatingIn] = useState(null);       // the workspace "Create project" is for
  const [creatingWorkspace, setCreatingWorkspace] = useState(false);

  return (
    <AppShell header={{ height: 56 }} navbar={{ width: 220, breakpoint: 'sm', collapsed: { mobile: !opened } }} padding="lg">
      <AppShell.Header>
        <Group h="100%" px="md" justify="space-between">
          <Group gap="sm">
            <Burger opened={opened} onClick={toggle} hiddenFrom="sm" size="sm" />
            <Title order={4}>Tripwire</Title>
            <Text c="dimmed">/</Text>
            <ProjectPicker onCreateProject={setCreatingIn} onCreateWorkspace={() => setCreatingWorkspace(true)} />
          </Group>
        </Group>
      </AppShell.Header>

      <AppShell.Navbar p="sm">
        <SidebarLink to={homeUrl()} label="Home" icon={IconHome} end onClick={close} />
        <SidebarLink to={tracesUrl()} label="Traces" icon={IconMessages} onClick={close} />
        <SidebarLink to={tripwireListUrl()} label="Signals" icon={IconBroadcast} onClick={close} />
        {/* Members needs logins, which exist only on AWS */}
        {loggedIn && <SidebarLink to={membersUrl()} label="Members" icon={IconUsers} onClick={close} />}
        {/* Settings sits at the bottom, as in Laminar's sidebar */}
        <div style={{ marginTop: 'auto' }}><LaminarLink url={settings.data?.laminar.projectUrl} session={session} /></div>
        <SidebarLink to={settingsUrl()} label="Settings" icon={IconSettings} onClick={close} />
        {/* dev view: a dim link at the bottom of the sidebar, for the team. Remove with pages/Dev.jsx. */}
        <SidebarLink to={devUrl()} label="Developer" icon={IconTerminal2} dimmed onClick={close} />
      </AppShell.Navbar>

      <AppShell.Main>
        <NotConnectedBanner settings={settings.data} />
        <Outlet context={{ settings }} />
      </AppShell.Main>

      <CreateProjectDialog workspace={creatingIn} opened={Boolean(creatingIn)} onClose={() => setCreatingIn(null)} />
      <CreateWorkspaceDialog opened={creatingWorkspace} onClose={() => setCreatingWorkspace(false)} />
    </AppShell>
  );
}
