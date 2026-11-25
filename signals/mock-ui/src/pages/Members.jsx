import { useState } from 'react';
import {
  Alert, Badge, Button, Group, Modal, Select, Stack, Table, Text, TextInput, Title,
} from '@mantine/core';
import { IconPlus } from '@tabler/icons-react';
import { inviteMember, removeMember, revokeInvitation, setMemberRole, useMembers } from '../api';
import PageHeader from '../components/PageHeader';
import { formatTime } from '../components/format';
import { useCurrentProject } from '../components/Project';
import { useSession } from '../components/Session';

// Who can use this Tripwire, modelled on Laminar's workspace members page: members with roles, an
// invite button, and pending invitations. Inviting creates the teammate's login (AWS emails them a
// temporary password) and their place in the workspace; removing takes both away. Owners and admins
// manage; members see the list. Leaving and transferring ownership are still in Laminar's own page.
export default function Members() {
  const session = useSession();
  // The workspace of the project the page is on.
  const { workspace } = useCurrentProject();
  const members = useMembers(workspace?.id);
  const [inviting, setInviting] = useState(false);
  const [confirm, setConfirm] = useState(null); // { kind: 'remove' | 'revoke', target }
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
          <Button leftSection={<IconPlus size={14} />} onClick={() => setInviting(true)}>Invite member</Button>
        )} />
      <Stack gap="lg" maw={900}>
        {notice && <Alert color={notice.color} variant="light" withCloseButton onClose={() => setNotice(null)}>{notice.text}</Alert>}
        {members.error && <Alert color="red" title="Couldn't load members">{members.error.message}</Alert>}
        {!data && members.loading && <Text c="dimmed">Loading…</Text>}
        {data && (
          <>
            <Table withTableBorder verticalSpacing="sm" horizontalSpacing="md">
              <Table.Thead>
                <Table.Tr>
                  <Table.Th>Email</Table.Th>
                  <Table.Th>Role</Table.Th>
                  <Table.Th>Added</Table.Th>
                  <Table.Th w={120} />
                </Table.Tr>
              </Table.Thead>
              <Table.Tbody>
                {data.members.map((member) => (
                  <Table.Tr key={member.id}>
                    <Table.Td>
                      <Text size="sm">{member.email}</Text>
                      {member.email === data.me && <Text size="xs" c="dimmed">You</Text>}
                    </Table.Td>
                    <Table.Td>
                      <RoleCell member={member} data={data}
                        onChange={(role) => apply(setMemberRole(workspace.id, member.id, role), `${member.email} is now ${role === 'admin' ? 'an admin' : 'a member'}.`)} />
                    </Table.Td>
                    <Table.Td><Text size="sm" c="dimmed">{member.addedAt ? formatTime(member.addedAt) : '—'}</Text></Table.Td>
                    <Table.Td>
                      {canRemove(member, data) && (
                        <Button variant="light" color="gray" size="xs" onClick={() => setConfirm({ kind: 'remove', target: member })}>
                          Remove
                        </Button>
                      )}
                    </Table.Td>
                  </Table.Tr>
                ))}
              </Table.Tbody>
            </Table>

            {data.pending.length > 0 && (
              <Stack gap="xs">
                <Title order={4}>Pending invitations</Title>
                <Text size="sm" c="dimmed">They join the workspace the first time they log in.</Text>
                <Table withTableBorder verticalSpacing="sm" horizontalSpacing="md">
                  <Table.Thead>
                    <Table.Tr>
                      <Table.Th>Email</Table.Th>
                      <Table.Th>Invited</Table.Th>
                      <Table.Th>By</Table.Th>
                      <Table.Th w={120} />
                    </Table.Tr>
                  </Table.Thead>
                  <Table.Tbody>
                    {data.pending.map((invite) => (
                      <Table.Tr key={invite.email}>
                        <Table.Td><Text size="sm">{invite.email}</Text></Table.Td>
                        <Table.Td><Text size="sm" c="dimmed">{formatTime(invite.invitedAt)}</Text></Table.Td>
                        <Table.Td><Text size="sm" c="dimmed">{invite.invitedBy}</Text></Table.Td>
                        <Table.Td>
                          {canManage && (
                            <Button variant="light" color="gray" size="xs" onClick={() => setConfirm({ kind: 'revoke', target: invite })}>
                              Revoke
                            </Button>
                          )}
                        </Table.Td>
                      </Table.Tr>
                    ))}
                  </Table.Tbody>
                </Table>
              </Stack>
            )}
          </>
        )}
      </Stack>

      <InviteModal opened={inviting} onClose={() => setInviting(false)} workspaceId={workspace.id}
        onInvited={(email) => { setInviting(false); members.reload(); setNotice({ color: 'teal', text: `Invited ${email}. AWS emails them a temporary password.` }); }} />
      <ConfirmModal confirm={confirm} onClose={() => setConfirm(null)}
        onConfirm={async () => {
          const { kind, target } = confirm;
          setConfirm(null);
          if (kind === 'remove') await apply(removeMember(workspace.id, target.id), `Removed ${target.email}.`);
          else await apply(revokeInvitation(workspace.id, target.email), `Revoked the invitation for ${target.email}.`);
        }} />
    </>
  );
}

// Laminar's rules: owners and admins change roles; nobody changes the owner's or their own.
function RoleCell({ member, data, onChange }) {
  const editable = data.canManage && member.role !== 'owner' && member.email !== data.me;
  if (!editable) return <Badge variant="light" color={member.role === 'owner' ? 'orange' : 'gray'}>{member.role}</Badge>;
  return (
    <Select size="xs" w={120} value={member.role} allowDeselect={false} aria-label={`Role of ${member.email}`}
      data={[{ value: 'admin', label: 'admin' }, { value: 'member', label: 'member' }]}
      onChange={(role) => role && role !== member.role && onChange(role)} />
  );
}

// Owners remove anyone but themselves; admins remove members only.
function canRemove(member, data) {
  if (!data.canManage || member.email === data.me || member.role === 'owner') return false;
  return data.myRole === 'owner' || member.role === 'member';
}

function InviteModal({ opened, onClose, workspaceId, onInvited }) {
  const [email, setEmail] = useState('');
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState(null);

  const close = () => {
    setEmail('');
    setError(null);
    onClose();
  };
  const submit = async (event) => {
    event.preventDefault();
    setSaving(true);
    setError(null);
    try {
      await inviteMember(workspaceId, email);
      const invited = email.trim();
      setEmail('');
      onInvited(invited);
    } catch (failure) {
      setError(failure.message);
    } finally {
      setSaving(false);
    }
  };

  return (
    <Modal opened={opened} onClose={close} title="Invite member" centered>
      <form onSubmit={submit}>
        <Stack gap="md">
          <TextInput label="Email" placeholder="teammate@company.com" value={email} data-autofocus
            onChange={(event) => setEmail(event.currentTarget.value)} />
          <Text size="xs" c="dimmed">
            AWS emails them a temporary password. They join as a member the first time they log in; you can make
            them an admin afterwards.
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

function ConfirmModal({ confirm, onClose, onConfirm }) {
  const removing = confirm?.kind === 'remove';
  return (
    <Modal opened={Boolean(confirm)} onClose={onClose} title={removing ? 'Remove member' : 'Revoke invitation'} centered>
      <Stack gap="md">
        <Text size="sm">
          {removing
            ? `${confirm?.target.email} loses access to the workspace, and their login is deleted.`
            : `${confirm?.target.email} won't be able to log in. You can invite them again later.`}
        </Text>
        <Group justify="flex-end">
          <Button variant="subtle" color="gray" onClick={onClose}>Cancel</Button>
          <Button color="red" onClick={onConfirm}>{removing ? 'Remove' : 'Revoke'}</Button>
        </Group>
      </Stack>
    </Modal>
  );
}
