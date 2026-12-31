// GitHub App that plans and applies the Keycloak configuration.
//
//   push to main          -> tofu apply, reported as a commit status
//   "/plan" on a PR       -> tofu plan, reported as a comment
//
// Based on https://github.com/github/github-app-js-sample
//
// The repository is public: never send tofu output to GitHub or Discord.

import fs from 'node:fs'
import http from 'node:http'
import { createNodeMiddleware } from '@octokit/webhooks'
import { App, Octokit } from 'octokit'
import { parsePlanCommand, refusePlan } from './plan-command.js'
import { applyBranch, planPullRequest } from './tofu.js'

const {
  APP_ID,
  WEBHOOK_SECRET,
  PRIVATE_KEY_PATH,
  REPOSITORY,
  BRANCH,
  PLAN_USERS,
  DISCORD_WEBHOOK_URL,
  GITHUB_API_URL = 'https://api.github.com'
} = process.env
const [owner, repo] = REPOSITORY.split('/')
const planUsers = PLAN_USERS.split(' ')

const app = new App({
  appId: APP_ID,
  privateKey: fs.readFileSync(PRIVATE_KEY_PATH, 'utf8'),
  webhooks: { secret: WEBHOOK_SECRET },
  Octokit: Octokit.defaults({ baseUrl: GITHUB_API_URL })
})

// Run one job at a time. GitHub expects an answer to a webhook within 10
// seconds, so the webhook handlers do not wait for their job.
let lastJob = Promise.resolve()
function enqueue(job) {
  lastJob = lastJob.then(job).catch((error) => console.error(error))
}

async function apply(octokit) {
  const setStatus = async (sha, state, description) => {
    try {
      await octokit.rest.repos.createCommitStatus({
        owner, repo, sha, state, description, context: 'keycloak/apply'
      })
    } catch (error) {
      // Not being able to report must not prevent the apply.
      console.error(`Could not set the status of ${sha}: ${error.message}`)
    }
  }

  let sha
  try {
    await applyBranch(BRANCH, async (commit) => {
      sha = commit
      await setStatus(sha, 'pending', 'Applying to Keycloak')
    })
    await setStatus(sha, 'success', 'Applied to Keycloak')
  } catch (error) {
    console.error(`Apply failed: ${error.message}`)
    if (sha) await setStatus(sha, 'failure', error.message)
    await alertDiscord(`Keycloak apply failed: ${error.message}. See the container logs.`)
  }
}

async function plan(octokit, payload, requestedSha) {
  const number = payload.issue.number
  const reply = (body) =>
    octokit.rest.issues.createComment({ owner, repo, issue_number: number, body })

  const { data: pull } = await octokit.rest.pulls.get({ owner, repo, pull_number: number })
  const refusal = refusePlan(pull, requestedSha, BRANCH)
  if (refusal) {
    await reply(`⚠️ Not planned: ${refusal}`)
    return
  }

  const sha = pull.head.sha
  try {
    await reply(`✅ Plan for ${sha}: ${await planPullRequest(BRANCH, sha)}`)
  } catch (error) {
    console.error(`Plan failed: ${error.message}`)
    await reply(`❌ Plan for ${sha} failed: ${error.message}. See the container logs.`)
  }
}

async function alertDiscord(content) {
  if (!DISCORD_WEBHOOK_URL) return
  try {
    await fetch(DISCORD_WEBHOOK_URL, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ content })
    })
  } catch (error) {
    console.error(`Could not alert Discord: ${error.message}`)
  }
}

app.webhooks.on('push', ({ octokit, payload }) => {
  if (payload.repository.full_name !== REPOSITORY) return
  if (payload.ref !== `refs/heads/${BRANCH}`) return
  enqueue(() => apply(octokit))
})

app.webhooks.on('issue_comment.created', ({ octokit, payload }) => {
  if (payload.repository.full_name !== REPOSITORY) return
  if (!payload.issue.pull_request) return
  const command = parsePlanCommand(payload.comment.body)
  if (!command) return
  const user = payload.comment.user.login
  if (!planUsers.includes(user)) {
    console.log(`Ignoring /plan from ${user}`)
    return
  }
  console.log(`Plan of #${payload.issue.number} requested by ${user}`)
  enqueue(() => plan(octokit, payload, command.sha))
})

app.webhooks.onError((error) => console.error(`Webhook error: ${error.message}`))

const server = http.createServer(createNodeMiddleware(app.webhooks, { path: '/webhook' }))
server.listen(3000, () => console.log('Listening for GitHub webhooks on port 3000'))

// Let the running job finish, so that tofu releases the state lock.
process.on('SIGTERM', async () => {
  console.log('Stopping')
  server.close()
  await lastJob
  process.exit()
})

// Apply at startup, to catch up on what was merged while the app was down.
enqueue(async () => {
  const { data: installation } = await app.octokit.rest.apps.getRepoInstallation({ owner, repo })
  await apply(await app.getInstallationOctokit(installation.id))
})
