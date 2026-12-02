import { BASE_PATH } from '../basePath';

// How a project's agent gets connected. First choice: the install script, which signs in through
// the browser, writes the settings to .env and installs Tripwire's skills into the coding agent
// (signals/backend/tripwire/connect/). Fallback: a prompt to paste into a coding agent, with the
// settings in it. Both use files this Tripwire serves without a login (/api/connect/...), since
// terminals and agents can't get past the Cognito login.

const tripwireUrl = () => `${window.location.origin}${BASE_PATH}`.replace(/\/$/, '');

export const installCommand = () => `curl -fsSL ${tripwireUrl()}/api/connect/install | bash`;

export const skillUrl = () => `${tripwireUrl()}/api/connect/skills/tripwire-setup.md`;

export function agentPrompt({ projectName, agent }) {
  return [
    `You are setting up Tripwire monitoring for the Laminar project "${projectName}". Instrument this agent `
      + 'so its traces reach our self-hosted Laminar.',
    '',
    'Fetch and follow this skill end-to-end:',
    skillUrl(),
    '',
    'Use these values:',
    envBlock(agent),
  ].join('\n');
}

export const envBlock = (agent) => [
  `LMNR_PROJECT_API_KEY=${agent.ingestKey ?? '<create an agent key first>'}`,
  `LMNR_BASE_URL=${agent.baseUrl}`,
  `LMNR_HTTP_PORT=${agent.httpPort}`,
  `LMNR_GRPC_PORT=${agent.grpcPort}`,
  `TRIPWIRE_URL=${tripwireUrl()}`,
].join('\n');
