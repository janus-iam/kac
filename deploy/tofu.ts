// Runs git and tofu.

import { rm } from 'node:fs/promises'
import { join } from 'node:path'
import { ENV } from 'varlock/env'
import { summarizePlan } from './plan.ts'

const PLAN_TIMEOUT = 5 * 60 * 1000

interface RunOptions {
  cwd?: string
  timeout?: number
}

// Runs a command. Its output goes to the container logs.
async function run(command: string[], options: RunOptions = {}): Promise<void> {
  const process = Bun.spawn(command, {
    ...options,
    killSignal: 'SIGINT', // on timeout: lets tofu release the state lock
    stdout: 'inherit',
    stderr: 'inherit'
  })
  await check(command, process.exited)
}

// Runs a command, and returns its output.
async function capture(command: string[], options: RunOptions = {}): Promise<string> {
  const process = Bun.spawn(command, {
    ...options,
    killSignal: 'SIGINT',
    stdout: 'pipe',
    stderr: 'inherit'
  })
  // Not with Response: varlock scans it, and the JSON of a plan contains secrets.
  const output = await Bun.readableStreamToText(process.stdout)
  await check(command, process.exited)
  return output
}

async function check(command: string[], exited: Promise<number>): Promise<void> {
  if ((await exited) !== 0) throw new Error(`${command[0]} ${command[1]} failed`)
}

// Makes a fresh clone of the branch, and returns its directory.
async function clone(name: string): Promise<string> {
  const cwd = join(ENV.WORK_DIR, name)
  await rm(cwd, { recursive: true, force: true })
  await run(['git', 'clone', '--quiet', '--branch', ENV.BRANCH, ENV.REPO_URL, cwd])
  return cwd
}

// Applies the latest commit of the branch. Calls onCommit with its SHA first.
export async function applyBranch(onCommit: (sha: string) => Promise<void>): Promise<void> {
  const cwd = await clone('apply')
  const sha = await capture(['git', 'rev-parse', 'HEAD'], { cwd })
  await onCommit(sha.trim())
  await run(['tofu', 'init', '-no-color', '-lockfile=readonly'], { cwd })
  await run(['tofu', 'apply', '-no-color', '-auto-approve'], { cwd })
}

// Plans the result of merging a commit into the branch. Planning the commit
// alone would show newer changes of the branch as changes to undo.
export async function planCommit(sha: string): Promise<string> {
  const cwd = await clone('plan')
  await run(['git', 'fetch', '--quiet', 'origin', sha], { cwd })
  await run(['git', 'config', 'user.name', 'janus-kac'], { cwd })
  await run(['git', 'config', 'user.email', 'janus-kac@localhost'], { cwd })
  await run(['git', 'merge', '--quiet', '--no-edit', sha], { cwd })

  const options = { cwd, timeout: PLAN_TIMEOUT }
  await run(['tofu', 'init', '-no-color', '-lockfile=readonly'], options)
  await run(['tofu', 'plan', '-no-color', '-out=pr.tfplan'], options)
  const json = await capture(['tofu', 'show', '-json', 'pr.tfplan'], options)
  return summarizePlan(JSON.parse(json))
}
