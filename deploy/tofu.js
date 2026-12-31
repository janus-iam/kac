// Runs git and tofu.

import { spawn } from 'node:child_process'
import fs from 'node:fs/promises'
import path from 'node:path'

const { REPO_URL, WORK_DIR } = process.env
const PLAN_TIMEOUT = 5 * 60 * 1000

// Runs a command, and returns its output if "capture" is set. Otherwise the
// output goes to the container logs.
function run(command, args, { cwd, timeout, capture = false } = {}) {
  return new Promise((resolve, reject) => {
    const child = spawn(command, args, {
      cwd,
      timeout,
      killSignal: 'SIGINT', // lets tofu release the state lock
      stdio: ['ignore', capture ? 'pipe' : 'inherit', 'inherit']
    })
    let output = ''
    child.stdout?.setEncoding('utf8').on('data', (data) => { output += data })
    child.on('error', reject)
    child.on('close', (code) => {
      if (code === 0) resolve(output)
      else reject(new Error(`${command} ${args[0]} failed`))
    })
  })
}

// Makes a fresh clone of the branch, and returns its directory.
async function clone(name, branch) {
  const cwd = path.join(WORK_DIR, name)
  await fs.rm(cwd, { recursive: true, force: true })
  await run('git', ['clone', '--quiet', '--branch', branch, REPO_URL, cwd])
  return cwd
}

// Applies the latest commit of the branch. Calls onCommit with its SHA first.
export async function applyBranch(branch, onCommit) {
  const cwd = await clone('apply', branch)
  const sha = await run('git', ['rev-parse', 'HEAD'], { cwd, capture: true })
  await onCommit(sha.trim())
  await run('tofu', ['init', '-no-color', '-lockfile=readonly'], { cwd })
  await run('tofu', ['apply', '-no-color', '-auto-approve'], { cwd })
}

// Plans the result of merging a commit into the branch. Planning the commit
// alone would show newer changes of the branch as changes to undo.
export async function planPullRequest(branch, sha) {
  const cwd = await clone('plan', branch)
  await run('git', ['fetch', '--quiet', 'origin', sha], { cwd })
  await run('git', ['config', 'user.name', 'janus-kac'], { cwd })
  await run('git', ['config', 'user.email', 'janus-kac@localhost'], { cwd })
  await run('git', ['merge', '--quiet', '--no-edit', sha], { cwd })

  const options = { cwd, timeout: PLAN_TIMEOUT }
  await run('tofu', ['init', '-no-color', '-lockfile=readonly'], options)
  await run('tofu', ['plan', '-no-color', '-out=pr.tfplan'], options)
  const json = await run('tofu', ['show', '-json', 'pr.tfplan'], { ...options, capture: true })
  return summarizePlan(JSON.parse(json))
}

// Only counts: the plan itself can contain sensitive values.
export function summarizePlan(plan) {
  const actions = (plan.resource_changes ?? []).flatMap(({ change }) => change.actions)
  const count = (name) => actions.filter((action) => action === name).length
  return `${count('create')} to add, ${count('update')} to change, ${count('delete')} to destroy`
}
