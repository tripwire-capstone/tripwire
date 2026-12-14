import { test } from 'node:test';
import assert from 'node:assert/strict';

// basePath.js reads <base href> when imported: give it a page.
globalThis.document = { querySelector: () => null };
const { envBlock } = await import('./agentPrompt.js');

const agent = { ingestKey: 'key', tripwireUrl: 'https://tripwire.example.com' };

test('the settings are the key and Tripwire URL only', () => {
  assert.equal(envBlock({ ...agent, httpPort: null, grpcPort: null }),
    'TRIPWIRE_INGEST_KEY=key\nTRIPWIRE_URL=https://tripwire.example.com');
});

test('ports are listed when the deploy sets them', () => {
  assert.equal(envBlock({ ...agent, httpPort: 8000, grpcPort: 8001 }),
    'TRIPWIRE_INGEST_KEY=key\nTRIPWIRE_URL=https://tripwire.example.com\n'
      + 'TRIPWIRE_HTTP_PORT=8000\nTRIPWIRE_GRPC_PORT=8001');
});

test('the settings never mention Laminar', () => {
  const block = envBlock({ ...agent, ingestKey: null, httpPort: 8000, grpcPort: 8001 });
  assert.doesNotMatch(block, /laminar|lmnr/i);
});
