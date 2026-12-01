// The setup prompt a user pastes into their coding agent, and the same values as environment
// variables. The skill it points to lives in the tripwire repo (skills/tripwire-setup/SKILL.md) and
// is public, because agents can't get past the Cognito login to read anything on this site.

export const SKILL_URL =
  'https://raw.githubusercontent.com/tripwire-capstone/tripwire/main/skills/tripwire-setup/SKILL.md';

export function agentPrompt({ projectName, agent }) {
  return [
    `You are setting up Tripwire monitoring for the Laminar project "${projectName}". Instrument this agent `
      + 'so its traces reach our self-hosted Laminar.',
    '',
    'Fetch and follow this skill end-to-end:',
    SKILL_URL,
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
].join('\n');
