import { useState } from 'react';
import {
  ActionIcon, Alert, Anchor, AppShell, Avatar, Burger, Group, Menu, Space, Text, Tooltip, UnstyledButton,
  NavLink as MantineNavLink, useComputedColorScheme, useMantineColorScheme,
} from '@mantine/core';
import { useDisclosure } from '@mantine/hooks';
import {
  IconAlertTriangle, IconArrowLeft, IconBroadcast, IconCheck, IconHome, IconSelector,
  IconLogout, IconMessages, IconMoon, IconPlus, IconRocket, IconSettings, IconSun, IconUserCircle, IconUsers,
} from '@tabler/icons-react';
import { Link, NavLink, Outlet, useLocation } from 'react-router-dom';
import { canCreateWorkspace, canManage, logOut, useSettings } from '../api';
import classes from './AppLayout.module.css';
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
          leftSection={<Icon size={ICON_SIZE} stroke={ICON_STROKE} />} className={classes.navLink} />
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

// Workspace badge colors: cool hues only (red, yellow and green mean severity or health).
const WORKSPACE_COLORS = ['blue', 'cyan', 'indigo', 'violet', 'grape', 'pink'];

// The project picker at the top of the sidebar: the project, its workspace under it, and a menu with
// the workspace's projects and "All workspaces" to switch workspace. Long names are cut, in full in
// the tooltip. The account owner creates workspaces; the owner and a workspace's admins create projects.
function ProjectPicker({ onCreateProject, onCreateWorkspace, onPick }) {
  const session = useSession();
  const { workspace, project } = useCurrentProject();
  const { workspaces = [] } = session.data ?? {};
  const [viewing, setViewing] = useState(workspace?.id ?? null);
  const [allWorkspaces, setAllWorkspaces] = useState(false);
  const [open, setOpen] = useState(false);
  const shown = workspaces.find((w) => w.id === viewing) ?? workspace;
  const name = project.name ?? 'Laminar project';
  const workspaceName = workspace ? `${workspace.name} workspace` : null;
  const badge = workspace?.name ?? name;

  const reset = () => { setViewing(workspace?.id ?? null); setAllWorkspaces(false); setOpen(true); };

  return (
    <Menu position="bottom-start" width={260} withinPortal onOpen={reset} onClose={() => setOpen(false)}>
      <Menu.Target>
        <Tooltip label={workspaceName ? `${name} · ${workspaceName}` : name} disabled={open} openDelay={500}>
          <UnstyledButton className={classes.switcher} aria-label={`Project: ${name}. Switch project`}>
            <Group gap="xs" wrap="nowrap">
              <Avatar name={badge} color="initials" allowedInitialsColors={WORKSPACE_COLORS} radius="sm" size="sm">
                {badge.charAt(0).toUpperCase()}
              </Avatar>
              <div style={{ flex: 1, minWidth: 0 }}>
                <Text size="sm" fw={600} lh={1.3} truncate="end">{name}</Text>
                {workspaceName && <Text fz="0.625rem" c="dimmed" lh={1.3} truncate="end">{workspaceName}</Text>}
              </div>
              <IconSelector size={16} stroke={ICON_STROKE} color="var(--mantine-color-dimmed)" style={{ flexShrink: 0 }} />
            </Group>
          </UnstyledButton>
        </Tooltip>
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
              <Menu.Item key={p.id} component={Link} to={projectUrl(p.id)} onClick={onPick}
                leftSection={p.id === project.id ? menuIcon(IconCheck) : <span style={{ width: 14 }} />}>
                {p.name}
              </Menu.Item>
            )) : (
              <Menu.Item leftSection={menuIcon(IconCheck)}>{name}</Menu.Item>
            )}
            {/* The current project's: only next to it, not while looking at another workspace */}
            {(!shown || shown.id === workspace?.id) && (
              <Menu.Item leftSection={menuIcon(IconRocket)} component={Link} to={projectSetupUrl()} onClick={onPick}>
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

// The frame around every page of a project: header (logo, theme and account), sidebar (project
// picker, then the pages), and the "not connected yet" banner.
// Notifications (bell, page, sidebar link) come back with alerts: FEATURES.notifications, HIDDEN_CONTROLS.md.
export default function AppLayout() {
  const [opened, { toggle, close }] = useDisclosure();
  // Loaded once here and shared with the Settings page, so saving a key updates the banner at once.
  const settings = useSettings();
  const session = useSession();
  const loggedIn = session.data?.auth === 'cognito';
  const [creatingIn, setCreatingIn] = useState(null);       // the workspace "Create project" is for
  const [creatingWorkspace, setCreatingWorkspace] = useState(false);
  const { project } = useCurrentProject();

  return (
    <AppShell header={{ height: 60 }} navbar={{ width: 220, breakpoint: 'sm', collapsed: { mobile: !opened } }} padding="lg">
      <AppShell.Header>
        <Group h="100%" px="md" justify="space-between">
          <Group gap="sm">
            <Burger opened={opened} onClick={toggle} hiddenFrom="sm" size="sm" />
            <Link to={homeUrl()} aria-label="Tripwire home"><Logo height={44} /></Link>
            {/* Phones: the sidebar is folded away, so the header names the project */}
            <Text hiddenFrom="sm" c="dimmed">/</Text>
            <Text hiddenFrom="sm" size="sm" fw={500} truncate="end" maw={140}>{project.name ?? 'Laminar project'}</Text>
          </Group>
          <Group gap={4}>
            <ColorSchemeToggle />
            <AccountMenu />
          </Group>
        </Group>
      </AppShell.Header>

      <AppShell.Navbar p="sm">
        <Text size="xs" c="dimmed" px="sm" mb={2}>Project</Text>
        <ProjectPicker onCreateProject={setCreatingIn} onCreateWorkspace={() => setCreatingWorkspace(true)} onPick={close} />
        <Space h="lg" />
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
