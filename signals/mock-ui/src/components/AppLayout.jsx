import { useState } from 'react';
import { Alert, Anchor, AppShell, Burger, Group, Menu, Text, Title, UnstyledButton } from '@mantine/core';
import { useDisclosure, useMediaQuery } from '@mantine/hooks';
import {
  IconAlertTriangle, IconArrowLeft, IconBroadcast, IconChevronDown, IconExternalLink, IconHome, IconLogout, IconPlus,
  IconRocket, IconSettings, IconTerminal2, IconUsers,
} from '@tabler/icons-react';
import { Link, NavLink, Outlet, useLocation } from 'react-router-dom';
import { canCreateWorkspace, canManage, devLogout, useSettings } from '../api';
import { CreateProjectDialog, CreateWorkspaceDialog } from './CreateDialogs';
import { useCurrentProject } from './Project';
import { useSession } from './Session';
import { homeUrl, membersUrl, projectSetupUrl, projectUrl, settingsUrl, tripwireListUrl } from './links';
import { devUrl } from './links'; // dev view
import styles from './AppLayout.module.css';

const ICON_SIZE = 18;
// The sidebar's icons are Laminar's size, so the two sidebars match.
const NAV_ICON_SIZE = 16;
const NAV_ICON_STROKE = 2;
const menuIcon = (Icon) => <Icon size={NAV_ICON_SIZE} stroke={NAV_ICON_STROKE} />;

function SidebarLink({ to, label, icon: Icon, end, dimmed, onClick }) {
  return (
    <NavLink to={to} end={end} onClick={onClick} className={styles.link} data-dimmed={dimmed || undefined}>
      <Icon className={styles.icon} size={NAV_ICON_SIZE} stroke={NAV_ICON_STROKE} />
      <span>{label}</span>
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

// The project picker at the top of the sidebar, laid out like Laminar's: a workspace's projects, and
// "All workspaces" to switch workspace. Owners and admins can create projects; owners, workspaces.
// Projects made in Laminar itself show as "Not connected" and open the Connect page.
function ProjectPicker({ onNavigate, onCreateProject, onCreateWorkspace }) {
  const session = useSession();
  const { workspace, project } = useCurrentProject();
  const { workspaces = [], email, dev } = session.data ?? {};
  // Which list the menu shows: a workspace's projects, or all workspaces (null).
  const [viewing, setViewing] = useState(workspace?.id ?? null);
  const [allWorkspaces, setAllWorkspaces] = useState(false);
  const shown = workspaces.find((w) => w.id === viewing) ?? workspace;
  const name = project.name ?? 'Laminar project';

  const reset = () => { setViewing(workspace?.id ?? null); setAllWorkspaces(false); };

  return (
    <Menu position="right-start" offset={4} withinPortal onOpen={reset}
      classNames={{ dropdown: styles.menu, item: styles.menuItem, label: styles.menuLabel, divider: styles.menuDivider }}>
      <Menu.Target>
        <UnstyledButton className={styles.pickerButton} aria-label="Switch project">
          <Text span inherit truncate>{name}</Text>
          <IconChevronDown className={styles.icon} size={NAV_ICON_SIZE} stroke={NAV_ICON_STROKE} />
        </UnstyledButton>
      </Menu.Target>
      <Menu.Dropdown>
        {allWorkspaces ? (
          <div className={styles.menuSection}>
            <Menu.Label>All workspaces</Menu.Label>
            {workspaces.map((w) => (
              <Menu.Item key={w.id} closeMenuOnClick={false} data-current={w.id === workspace?.id || undefined}
                onClick={() => { setViewing(w.id); setAllWorkspaces(false); }}>
                <span className={styles.menuItemName}>{w.name}</span>
              </Menu.Item>
            ))}
            {canCreateWorkspace(session.data) && (
              <Menu.Item leftSection={menuIcon(IconPlus)} onClick={onCreateWorkspace}>Create workspace</Menu.Item>
            )}
          </div>
        ) : (
          <>
            <div className={styles.menuSection}>
              {workspaces.length > 0 && (
                <Menu.Item leftSection={menuIcon(IconArrowLeft)} closeMenuOnClick={false}
                  onClick={() => setAllWorkspaces(true)}>
                  All workspaces
                </Menu.Item>
              )}
              <Menu.Label>{shown ? `${shown.name} workspace` : 'Projects'}</Menu.Label>
            </div>
            <Menu.Divider />
            <div className={styles.menuSection}>
              {shown ? shown.projects.map((p) => (
                <Menu.Item key={p.id} component={Link} to={projectUrl(p.id)} onClick={onNavigate}
                  data-current={p.id === project.id || undefined}
                  rightSection={p.connected ? null : <span className={styles.accountLabel}>Not connected</span>}>
                  <span className={styles.menuItemName}>{p.name}</span>
                </Menu.Item>
              )) : (
                <Menu.Item data-current><span className={styles.menuItemName}>{name}</span></Menu.Item>
              )}
              {/* The current project's: only next to it, not while looking at another workspace */}
              {(!shown || shown.id === workspace?.id) && (
                <Menu.Item leftSection={menuIcon(IconRocket)} component={Link} to={projectSetupUrl()} onClick={onNavigate}>
                  Setup instructions
                </Menu.Item>
              )}
            </div>
            {shown && canManage(shown) && (
              <>
                <Menu.Divider />
                <div className={styles.menuSection}>
                  <Menu.Item leftSection={menuIcon(IconPlus)} onClick={() => onCreateProject(shown)}>
                    Create project
                  </Menu.Item>
                </div>
              </>
            )}
          </>
        )}
        {email && (
          <>
            <Menu.Divider />
            <div className={styles.menuSection}>
              <div className={styles.account}>
                <span className={styles.avatar}>{email[0]}</span>
                <div style={{ minWidth: 0 }}>
                  <div className={styles.accountLabel}>Logged in as</div>
                  <div className={styles.accountEmail}>{email}</div>
                </div>
              </div>
              {/* Local development's pretend login: log out to come back as someone else (a teammate, say) */}
              {dev && (
                <Menu.Item leftSection={menuIcon(IconLogout)} onClick={() => devLogout().then(session.reload)}>
                  Log out
                </Menu.Item>
              )}
            </div>
          </>
        )}
      </Menu.Dropdown>
    </Menu>
  );
}

// Laminar is a side door: its own trace views open in a new tab, so Tripwire stays open.
function LaminarLink({ url }) {
  if (!url) return null;
  return (
    <a className={styles.link} href={url} target="_blank" rel="noreferrer">
      <IconExternalLink className={styles.icon} size={NAV_ICON_SIZE} stroke={NAV_ICON_STROKE} />
      <span>Laminar&apos;s free tier features</span>
    </a>
  );
}

// The frame around every page of a project: the sidebar (project picker, pages, product name) and
// the "not connected yet" banner. Like Laminar there's no top bar, except on phones, where it holds
// the menu button.
// Notifications (bell, page, sidebar link) come back with alerts: FEATURES.notifications, HIDDEN_CONTROLS.md.
export default function AppLayout() {
  const [opened, { toggle, close }] = useDisclosure();
  const phone = useMediaQuery('(max-width: 48em)');
  // Loaded once here and shared with the Settings page, so saving a key updates the banner at once.
  const settings = useSettings();
  const session = useSession();
  const loggedIn = session.data?.auth === 'cognito';
  const [creatingIn, setCreatingIn] = useState(null);       // the workspace "Create project" is for
  const [creatingWorkspace, setCreatingWorkspace] = useState(false);

  return (
    <AppShell header={{ height: 48, collapsed: !phone }}
      navbar={{ width: 216, breakpoint: 'sm', collapsed: { mobile: !opened } }} padding="lg">
      <AppShell.Header>
        <Group h="100%" px="md" gap="sm">
          <Burger opened={opened} onClick={toggle} size="sm" aria-label="Menu" />
          <Title order={5}>Tripwire</Title>
        </Group>
      </AppShell.Header>

      <AppShell.Navbar className={styles.navbar}>
        <div className={styles.picker}>
          <ProjectPicker onNavigate={close} onCreateProject={setCreatingIn}
            onCreateWorkspace={() => setCreatingWorkspace(true)} />
        </div>
        <nav className={styles.group}>
          <SidebarLink to={homeUrl()} label="Home" icon={IconHome} end onClick={close} />
          <SidebarLink to={tripwireListUrl()} label="Signals" icon={IconBroadcast} onClick={close} />
        </nav>
        <nav className={styles.group}>
          <div className={styles.groupLabel}>Settings</div>
          {/* Members needs logins, which exist only on AWS */}
          {loggedIn && <SidebarLink to={membersUrl()} label="Members" icon={IconUsers} onClick={close} />}
          <SidebarLink to={settingsUrl()} label="Settings" icon={IconSettings} onClick={close} />
        </nav>
        <div className={styles.group} style={{ marginTop: 'auto' }}>
          <LaminarLink url={settings.data?.laminar.projectUrl} />
          {/* dev view: a dim link at the bottom of the sidebar, for the team. Remove with pages/Dev.jsx. */}
          <SidebarLink to={devUrl()} label="Developer" icon={IconTerminal2} dimmed onClick={close} />
        </div>
        <div className={styles.brand}>Tripwire</div>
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
