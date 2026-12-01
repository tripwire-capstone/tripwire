import { useRef, useState } from 'react';
import { Alert, Anchor, Button, Group, Modal, PasswordInput, Stack, Text } from '@mantine/core';
import { saveOpenAIKey } from '../api';

// Signals need an OpenAI key to judge traces, so it's asked for the moment one is turned on (or
// created, which turns it on), not during setup.
//
//   const { requireOpenAI, modal } = useOpenAIKeyGate(settings);
//   await requireOpenAI(() => createSignal(values));   // runs at once when a key is saved
//   return <>{...}{modal}</>;
//
// With no key, the dialog asks for one; the action runs after it's saved. Cancelling skips the
// action and rejects with { cancelled: true }, so the caller leaves the signal off.
export function useOpenAIKeyGate(settings) {
  const [opened, setOpened] = useState(false);
  const pending = useRef(null);

  const missing = settings?.data && settings.data.openai.source === 'missing';

  const requireOpenAI = (action) => {
    if (!missing) return action();
    return new Promise((resolve, reject) => {
      pending.current = { action, resolve, reject };
      setOpened(true);
    });
  };

  const close = () => {
    setOpened(false);
    pending.current?.reject(Object.assign(new Error('An OpenAI key is needed to turn signals on.'), { cancelled: true }));
    pending.current = null;
  };

  const saved = async () => {
    setOpened(false);
    const { action, resolve, reject } = pending.current;
    pending.current = null;
    settings.reload();
    try {
      resolve(await action());
    } catch (error) {
      reject(error);
    }
  };

  return { requireOpenAI, modal: <OpenAIKeyModal opened={opened} onClose={close} onSaved={saved} /> };
}

function OpenAIKeyModal({ opened, onClose, onSaved }) {
  const [value, setValue] = useState('');
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState(null);

  const cancel = () => {
    setValue('');
    setError(null);
    onClose();
  };
  const save = async (event) => {
    event.preventDefault();
    setSaving(true);
    setError(null);
    try {
      await saveOpenAIKey(value);
      setValue('');
      onSaved();
    } catch (failure) {
      setError(failure.message);
    } finally {
      setSaving(false);
    }
  };

  return (
    <Modal opened={opened} onClose={cancel} title="Add your OpenAI key" centered>
      <form onSubmit={save}>
        <Stack gap="md">
          <Text size="sm">
            Signals use OpenAI to judge traces and to group what they find into clusters. Add a key to turn this
            signal on. Create one in{' '}
            <Anchor href="https://platform.openai.com/api-keys" target="_blank" rel="noreferrer" inherit>
              OpenAI&apos;s API keys page
            </Anchor>.
          </Text>
          <PasswordInput label="OpenAI API key" placeholder="sk-…" value={value} autoComplete="off" data-autofocus
            onChange={(event) => setValue(event.currentTarget.value)} />
          <Text size="xs" c="dimmed">
            The key is checked with OpenAI before it&apos;s saved, then stored encrypted. You can replace it in Settings.
          </Text>
          {error && <Alert color="red" variant="light">{error}</Alert>}
          <Group justify="flex-end">
            <Button variant="subtle" color="gray" onClick={cancel}>Cancel</Button>
            <Button type="submit" loading={saving} disabled={!value.trim()}>Save and turn on</Button>
          </Group>
        </Stack>
      </form>
    </Modal>
  );
}
