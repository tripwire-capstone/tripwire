import { BASE_PATH } from '../basePath';

// How a project's agent gets connected (signals/backend/tripwire/connect/):
//   1. the person copies the project's settings into the agent's .env themselves
//   2. the install command puts Tripwire's skills and MCP server in their coding agents
//   3. the setup prompt asks the coding agent to add tracing with the tripwire-setup skill
// The prompt carries no settings, so the key never lands in the coding agent's chat. The script
// and skill are served without a login (/api/connect/...): terminals and agents can't get past
// the Cognito login.

const tripwireUrl = () => `${window.location.origin}${BASE_PATH}`.replace(/\/$/, '');

export const installCommand = () => `curl -fsSL ${tripwireUrl()}/api/connect/install | bash`;

export const skillUrl = () => `${tripwireUrl()}/api/connect/skills/tripwire-setup.md`;

export function agentPrompt({ projectName }) {
  return [
    `Set up Tripwire tracing for "${projectName}" in this folder, using the `
      + 'tripwire-setup skill. If you don\'t have it, fetch and follow it end-to-end:',
    skillUrl(),
  ].join('\n');
}

// tripwire-sdk defaults to ports 443 and 8443 (AWS); only other ports (local: 8000, 8001) are listed.
const DEFAULT_HTTP_PORT = 443;
const DEFAULT_GRPC_PORT = 8443;

export const envBlock = (agent) => [
  `TRIPWIRE_INGEST_KEY=${agent.ingestKey ?? '<create an agent key first>'}`,
  `TRIPWIRE_URL=${agent.baseUrl}`,
  agent.httpPort !== DEFAULT_HTTP_PORT && `TRIPWIRE_HTTP_PORT=${agent.httpPort}`,
  agent.grpcPort !== DEFAULT_GRPC_PORT && `TRIPWIRE_GRPC_PORT=${agent.grpcPort}`,
].filter(Boolean).join('\n');
