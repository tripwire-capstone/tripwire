import { useState } from 'react';
import {
  Alert, Badge, Button, Group, Modal, SegmentedControl, Select, Stack, Table, Text, TextInput,
} from '@mantine/core';
import { IconPlus } from '@tabler/icons-react';
import { inviteMember, removeMember, setMemberRole, useMembers } from '../api';
import PageHeader from '../components/PageHeader';
import { formatTime } from '../components/format';
import { useCurrentProject } from '../components/Project';
import { useSession } from '../components/Session';

// Who is in the workspace and what they can do. The account owner is in every workspace; everyone
// else is an admin or a member. Inviting creates the person's login (AWS emails them a temporary
// password) and their place in the workspace at once. The owner and admins manage; admins only
// invite, change and remove members, and only the owner makes admins. Members see the list.
export default function Members() {
  const session = useSession();
  // The workspace of the project the page is on.
  const { workspace } = useCurrentProject();
  const members = useMembers(session.data?.auth === 'cognito' ? workspace?.id : null);
  const [inviting, setInviting] = useState(false);
  const [removing, setRemoving] = useState(null);
  const [notice, setNotice] = useState(null);

  if (session.data?.auth !== 'cognito') {
    return (
      <>
        <PageHeader title="Members" />
        <Text c="dimmed">Members are managed on the AWS deploy, where everyone logs in with Cognito.</Text>
      </>
    );
  }

  const data = members.data;
  const canManage = data?.canManage;

  // Each action returns the new list; show it without a reload.
  const apply = async (promise, message) => {
    try {
      await promise;
      members.reload();
      setNotice({ color: 'teal', text: message });
    } catch (failure) {
      setNotice({ color: 'red', text: failure.message });
    }
  };

  return (
    <>
      <PageHeader title="Members" description={`People in ${workspace.name} and what they can do.`}
        actions={canManage && (
          <Button leftSection={<IconPlus size={14} />} onClick={() => setInviting(true)}>Invite</Button>
        )} />
      <Stack gap="lg" maw={900}>
        {notice && <Alert color={notice.color} variant="light" withCloseButton onClose={() => setNotice(null)}>{notice.text}</Alert>}
        {members.error && <Alert color="red" title="Couldn't load members">{members.error.message}</Alert>}
        {!data && members.loading && <Text c="dimmed">Loading…</Text>}
        {data && (
          <Table withTableBorder verticalSpacing="sm" horizontalSpacing="md">
            <Table.Thead>
              <Table.Tr>
                <Table.Th>Email</Table.Th>
                <Table.Th>Role</Table.Th>
                <Table.Th>Invited</Table.Th>
                <Table.Th w={120} />
              </Table.Tr>
            </Table.Thead>
            <Table.Tbody>
              {data.members.map((member) => (
                <Table.Tr key={member.email}>
                  <Table.Td>
                    <Text size="sm">{member.email}</Text>
                    <Text size="xs" c="dimmed">
                      {member.email === data.me ? 'You' : !member.loggedIn ? "Hasn't logged in yet" : null}
                    </Text>
                  </Table.Td>
                  <Table.Td>
                    <RoleCell member={member} data={data}
                      onChange={(role) => apply(setMemberRole(workspace.id, member.email, role),
                        `${member.email} is now ${role === 'admin' ? 'an admin' : 'a member'}.`)} />
                  </Table.Td>
                  <Table.Td>
                    <Text size="sm" c="dimmed">
                      {member.invitedAt ? `${formatTime(member.invitedAt)} by ${member.invitedBy}` : '—'}
                    </Text>
                  </Table.Td>
                  <Table.Td>
                    {canChange(member, data) && (
                      <Button variant="light" color="gray" size="xs" onClick={() => setRemoving(member)}>Remove</Button>
                    )}
                  </Table.Td>
                </Table.Tr>
              ))}
            </Table.Tbody>
          </Table>
        )}
      </Stack>

      <InviteModal opened={inviting} onClose={() => setInviting(false)} workspaceId={workspace.id}
        canMakeAdmins={data?.myRole === 'owner'}
        onInvited={(email) => {
          setInviting(false);
          members.reload();
          setNotice({ color: 'teal', text: `Invited ${email}. AWS emails them a temporary password.` });
        }} />
      <Modal opened={Boolean(removing)} onClose={() => setRemoving(null)} title="Remove from workspace" centered>
        <Stack gap="md">
          <Text size="sm">
            {removing?.email} loses access to {workspace.name}. If it&apos;s their last workspace, their login is
            deleted too.
          </Text>
          <Group justify="flex-end">
            <Button variant="subtle" color="gray" onClick={() => setRemoving(null)}>Cancel</Button>
            <Button color="red" onClick={async () => {
              const member = removing;
              setRemoving(null);
              await apply(removeMember(workspace.id, member.email), `Removed ${member.email}.`);
            }}>Remove</Button>
          </Group>
        </Stack>
      </Modal>
    </>
  );
}

// The owner changes anyone but themselves; admins change members only.
function canChange(member, data) {
  if (!data.canManage || member.email === data.me || member.role === 'owner') return false;
  return data.myRole === 'owner' || member.role === 'member';
}

// Only the owner makes or unmakes admins, so only they get the menu.
function RoleCell({ member, data, onChange }) {
  const editable = data.myRole === 'owner' && canChange(member, data);
  if (!editable) return <Badge variant="light" color={member.role === 'owner' ? 'orange' : 'gray'}>{member.role}</Badge>;
  return (
    <Select size="xs" w={120} value={member.role} allowDeselect={false} aria-label={`Role of ${member.email}`}
      data={[{ value: 'admin', label: 'admin' }, { value: 'member', label: 'member' }]}
      onChange={(role) => role && role !== member.role && onChange(role)} />
  );
}

function InviteModal({ opened, onClose, workspaceId, canMakeAdmins, onInvited }) {
  const [email, setEmail] = useState('');
  const [role, setRole] = useState('member');
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState(null);

  const close = () => {
    setEmail('');
    setRole('member');
    setError(null);
    onClose();
  };
  const submit = async (event) => {
    event.preventDefault();
    setSaving(true);
    setError(null);
    try {
      await inviteMember(workspaceId, email, role);
      const invited = email.trim();
      setEmail('');
      setRole('member');
      onInvited(invited);
    } catch (failure) {
      setError(failure.message);
    } finally {
      setSaving(false);
    }
  };

  return (
    <Modal opened={opened} onClose={close} title="Invite to workspace" centered>
      <form onSubmit={submit}>
        <Stack gap="md">
          <TextInput label="Email" placeholder="teammate@company.com" value={email} data-autofocus
            onChange={(event) => setEmail(event.currentTarget.value)} />
          {canMakeAdmins && (
            <SegmentedControl value={role} onChange={setRole}
              data={[{ value: 'member', label: 'Member' }, { value: 'admin', label: 'Admin' }]} />
          )}
          <Text size="xs" c="dimmed">
            AWS emails them a temporary password; they can use this workspace once they log in.
            {canMakeAdmins && ' Admins create projects and manage members.'}
          </Text>
          {error && <Alert color="red" variant="light">{error}</Alert>}
          <Group justify="flex-end">
            <Button variant="subtle" color="gray" onClick={close}>Cancel</Button>
            <Button type="submit" loading={saving} disabled={!email.trim()}>Invite</Button>
          </Group>
        </Stack>
      </form>
    </Modal>
  );
}
