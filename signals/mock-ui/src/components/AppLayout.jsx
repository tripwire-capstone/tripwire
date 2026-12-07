import { useState } from 'react';
import {
  ActionIcon, Alert, Anchor, AppShell, Burger, Group, Menu, Text, Tooltip, UnstyledButton, NavLink as MantineNavLink,
  useComputedColorScheme, useMantineColorScheme,
} from '@mantine/core';
import { useDisclosure } from '@mantine/hooks';
import {
  IconAlertTriangle, IconArrowLeft, IconBroadcast, IconCheck, IconChevronDown, IconHome,
  IconLogout, IconMessages, IconMoon, IconPlus, IconRocket, IconSettings, IconSun, IconUserCircle, IconUsers,
} from '@tabler/icons-react';
import { Link, NavLink, Outlet, useLocation } from 'react-router-dom';
import { canCreateWorkspace, canManage, logOut, useSettings } from '../api';
import { CreateProjectDialog, CreateWorkspaceDialog } from './CreateDialogs';
import Logo from './Logo';
import { useCurrentProject } from './Project';
import { useSession } from './Session';
import { homeUrl, membersUrl, projectSetupUrl, projectUrl, settingsUrl, tracesUrl, tripwireListUrl } from './links';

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
  const { workspaces = [] } = session.data ?? {};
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
      </Menu.Dropdown>
    </Menu>
  );
}

// Who is logged in, and "Log out", at the right of the header. Nothing without a login (local).
// Locally the pretend login's log out comes back to its login page; on AWS, to Cognito's.
function AccountMenu() {
  const session = useSession();
  const { email, logout } = session.data ?? {};
  if (!email) return null;
  return (
    <Menu position="bottom-end" width={240} withinPortal>
      <Menu.Target>
        <Tooltip label={email}>
          <ActionIcon variant="subtle" color="gray" size="lg" aria-label="Account">
            <IconUserCircle size={ICON_SIZE + 2} stroke={ICON_STROKE} />
          </ActionIcon>
        </Tooltip>
      </Menu.Target>
      <Menu.Dropdown>
        <Menu.Label>Logged in as</Menu.Label>
        <Text size="sm" px="sm" pb={6} truncate="end">{email}</Text>
        {logout && (
          <>
            <Menu.Divider />
            <Menu.Item leftSection={menuIcon(IconLogout)} onClick={() => logOut(session.data).then(session.reload)}>
              Log out
            </Menu.Item>
          </>
        )}
      </Menu.Dropdown>
    </Menu>
  );
}

// Light/dark switch in the header. Until it's clicked the app follows the computer's setting; a click
// picks one, which this browser remembers (and from then on no longer follows the computer).
function ColorSchemeToggle() {
  const { setColorScheme } = useMantineColorScheme();
  const scheme = useComputedColorScheme('dark');
  const next = scheme === 'dark' ? 'light' : 'dark';
  return (
    <Tooltip label={`Switch to ${next} mode`}>
      <ActionIcon variant="subtle" color="gray" size="lg" onClick={() => setColorScheme(next)} aria-label={`Switch to ${next} mode`}>
        {scheme === 'dark' ? <IconSun size={ICON_SIZE} stroke={ICON_STROKE} /> : <IconMoon size={ICON_SIZE} stroke={ICON_STROKE} />}
      </ActionIcon>
    </Tooltip>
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
    <AppShell header={{ height: 60 }} navbar={{ width: 220, breakpoint: 'sm', collapsed: { mobile: !opened } }} padding="lg">
      <AppShell.Header>
        <Group h="100%" px="md" justify="space-between">
          <Group gap="sm">
            <Burger opened={opened} onClick={toggle} hiddenFrom="sm" size="sm" />
            <Link to={homeUrl()} aria-label="Tripwire home"><Logo height={44} /></Link>
            <Text c="dimmed">/</Text>
            <ProjectPicker onCreateProject={setCreatingIn} onCreateWorkspace={() => setCreatingWorkspace(true)} />
          </Group>
          <Group gap={4}>
            <ColorSchemeToggle />
            <AccountMenu />
          </Group>
        </Group>
      </AppShell.Header>

      <AppShell.Navbar p="sm">
        <SidebarLink to={homeUrl()} label="Home" icon={IconHome} end onClick={close} />
        <SidebarLink to={tripwireListUrl()} label="Signals" icon={IconBroadcast} onClick={close} />
        <SidebarLink to={tracesUrl()} label="Traces" icon={IconMessages} onClick={close} />
        {/* Members needs logins, which exist only on AWS */}
        {loggedIn && <SidebarLink to={membersUrl()} label="Members" icon={IconUsers} onClick={close} />}
        {/* Settings sits at the bottom, as in Laminar's sidebar */}
        <div style={{ marginTop: 'auto' }} />
        <SidebarLink to={settingsUrl()} label="Settings" icon={IconSettings} onClick={close} />
        {/* The Developer page has no link: open it at <project>/dev (devUrl in links.js). */}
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
