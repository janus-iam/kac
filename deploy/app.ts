// GitHub App that plans and applies the Keycloak configuration.
//
//   push to main          -> tofu apply, reported as a commit status
//   "/plan <sha>" on a PR -> tofu plan, reported as a comment
//
// Based on https://github.com/github/github-app-js-sample
//
// The repository is public: never send tofu output to GitHub or Discord.

import 'varlock/auto-load' // first: checks the settings, and hides secrets in logs
import { createWebMiddleware } from '@octokit/webhooks'
import { App, Octokit } from 'octokit'
import { ENV } from 'varlock/env'
import { parsePlanCommand, refusePlan } from './plan.ts'
import { applyBranch, planCommit } from './tofu.ts'

const [owner = '', repo = ''] = ENV.REPOSITORY.split('/')

const app = new App({
  appId: ENV.APP_ID,
  privateKey: await Bun.file(ENV.PRIVATE_KEY_PATH).text(),
  webhooks: { secret: ENV.WEBHOOK_SECRET },
  Octokit: Octokit.defaults({ baseUrl: ENV.GITHUB_API_URL })
})

// Run one job at a time. GitHub expects an answer to a webhook within 10
// seconds, so the webhook handlers do not wait for their job.
let lastJob: Promise<void> = Promise.resolve()
function enqueue(job: () => Promise<void>): void {
  lastJob = lastJob.then(job).catch((error) => console.error(error))
}

function messageOf(error: unknown): string {
  return error instanceof Error ? error.message : String(error)
}

async function apply(octokit: Octokit): Promise<void> {
  const setStatus = async (
    sha: string,
    state: 'pending' | 'success' | 'failure',
    description: string
  ) => {
    try {
      await octokit.rest.repos.createCommitStatus({
        owner,
        repo,
        sha,
        state,
        description,
        context: 'keycloak/apply'
      })
    } catch (error) {
      // Not being able to report must not prevent the apply.
      console.error(`Could not set the status of ${sha}: ${messageOf(error)}`)
    }
  }

  let sha = ''
  try {
    await applyBranch(async (commit) => {
      sha = commit
      await setStatus(sha, 'pending', 'Applying to Keycloak')
    })
    await setStatus(sha, 'success', 'Applied to Keycloak')
  } catch (error) {
    const message = messageOf(error)
    console.error(`Apply failed: ${message}`)
    if (sha) await setStatus(sha, 'failure', message)
    await alertDiscord(`Keycloak apply failed: ${message}. See the container logs.`)
  }
}

async function plan(octokit: Octokit, number: number, requestedSha?: string): Promise<void> {
  const reply = (body: string) =>
    octokit.rest.issues.createComment({ owner, repo, issue_number: number, body })

  const { data: pull } = await octokit.rest.pulls.get({ owner, repo, pull_number: number })
  const refusal = refusePlan(pull, requestedSha, ENV.BRANCH)
  if (refusal) {
    await reply(`⚠️ Not planned: ${refusal}`)
    return
  }

  const sha = pull.head.sha
  let result: string
  try {
    result = `✅ Plan for ${sha}: ${await planCommit(sha)}`
  } catch (error) {
    console.error(`Plan failed: ${messageOf(error)}`)
    result = `❌ Plan for ${sha} failed: ${messageOf(error)}. See the container logs.`
  }
  await reply(result)
}

async function alertDiscord(content: string): Promise<void> {
  if (!ENV.DISCORD_WEBHOOK_URL) return
  try {
    await fetch(ENV.DISCORD_WEBHOOK_URL, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ content })
    })
  } catch (error) {
    console.error(`Could not alert Discord: ${messageOf(error)}`)
  }
}

app.webhooks.on('push', ({ octokit, payload }) => {
  if (payload.repository.full_name !== ENV.REPOSITORY) return
  if (payload.ref !== `refs/heads/${ENV.BRANCH}`) return
  enqueue(() => apply(octokit))
})

app.webhooks.on('issue_comment.created', ({ octokit, payload }) => {
  if (payload.repository.full_name !== ENV.REPOSITORY) return
  if (!payload.issue.pull_request) return
  const command = parsePlanCommand(payload.comment.body)
  if (!command) return
  const user = payload.comment.user?.login ?? ''
  if (!ENV.PLAN_USERS.split(' ').includes(user)) {
    console.log(`Ignoring /plan from ${user}`)
    return
  }
  const number = payload.issue.number
  console.log(`Plan of #${number} requested by ${user}`)
  enqueue(() => plan(octokit, number, command.sha))
})

app.webhooks.onError((error) => console.error(`Webhook error: ${error.message}`))

const server = Bun.serve({
  port: 3000,
  routes: { '/webhook': createWebMiddleware(app.webhooks, { path: '/webhook' }) },
  fetch: () => new Response('Not found', { status: 404 })
})
console.log(`Listening for GitHub webhooks on port ${server.port}`)

// Let the running job finish, so that tofu releases the state lock.
process.on('SIGTERM', async () => {
  console.log('Stopping')
  server.stop()
  await lastJob
  process.exit()
})

// Apply at startup, to catch up on what was merged while the app was down.
enqueue(async () => {
  const { data: installation } = await app.octokit.rest.apps.getRepoInstallation({ owner, repo })
  await apply(await app.getInstallationOctokit(installation.id))
})
