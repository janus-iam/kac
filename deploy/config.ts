// Settings, from compose.yaml and secrets.env.

function required(name: string): string {
  const value = Bun.env[name]
  if (!value) throw new Error(`${name} is missing or empty`)
  return value
}

// Read by tofu itself: checked here to fail at startup, not at the first apply.
for (const name of [
  'AWS_ACCESS_KEY_ID',
  'AWS_SECRET_ACCESS_KEY',
  'TF_VAR_keycloak_url',
  'TF_VAR_automation_client_id',
  'TF_VAR_automation_client_secret',
  'TF_VAR_realm_viewer_username',
  'TF_VAR_realm_viewer_password',
  'TF_VAR_state_encryption_passphrase'
]) {
  required(name)
}

export const config = {
  appId: required('APP_ID'),
  privateKey: await Bun.file(required('PRIVATE_KEY_PATH')).text(),
  webhookSecret: required('WEBHOOK_SECRET'),
  githubApiUrl: Bun.env.GITHUB_API_URL ?? 'https://api.github.com',
  discordWebhookUrl: Bun.env.DISCORD_WEBHOOK_URL,
  repository: required('REPOSITORY'),
  repoUrl: required('REPO_URL'),
  branch: required('BRANCH'),
  planUsers: required('PLAN_USERS').split(' '),
  workDir: required('WORK_DIR')
}
