import assert from 'node:assert/strict'
import test from 'node:test'
import { parsePlanCommand, refusePlan } from './plan-command.js'
import { summarizePlan } from './tofu.js'

const SHA = 'a'.repeat(40)
const pull = {
  state: 'open',
  base: { ref: 'main', repo: { full_name: 'acme/kac' } },
  head: { sha: SHA, repo: { full_name: 'acme/kac' } }
}
const fork = { ...pull, head: { sha: SHA, repo: { full_name: 'eve/kac' } } }

test('finds the /plan command', () => {
  assert.deepEqual(parsePlanCommand('/plan'), { sha: undefined })
  assert.deepEqual(parsePlanCommand('Looks good.\r\n/plan\r\nThanks'), { sha: undefined })
  assert.deepEqual(parsePlanCommand(`/plan ${SHA}`), { sha: SHA })
})

test('ignores other comments', () => {
  for (const body of ['', 'please /plan', '> /plan', '/planning', '/plan abc123']) {
    assert.equal(parsePlanCommand(body), null, body)
  }
})

test('plans a branch of the repository', () => {
  assert.equal(refusePlan(pull, undefined, 'main'), null)
  assert.match(refusePlan(pull, 'b'.repeat(40), 'main'), /latest commit is now/)
})

test('plans a fork only with the reviewed commit', () => {
  assert.match(refusePlan(fork, undefined, 'main'), /fork/)
  assert.match(refusePlan(fork, 'b'.repeat(40), 'main'), /latest commit is now/)
  assert.equal(refusePlan(fork, SHA, 'main'), null)
  const deletedFork = { ...fork, head: { sha: SHA, repo: null } }
  assert.match(refusePlan(deletedFork, undefined, 'main'), /fork/)
})

test('refuses closed or retargeted pull requests', () => {
  assert.match(refusePlan({ ...pull, state: 'closed' }, undefined, 'main'), /closed/)
  assert.match(refusePlan(pull, undefined, 'other'), /does not target/)
})

test('summarizes a plan', () => {
  const plan = {
    resource_changes: [
      { change: { actions: ['create'] } },
      { change: { actions: ['delete', 'create'] } },
      { change: { actions: ['no-op'] } }
    ]
  }
  assert.equal(summarizePlan(plan), '2 to add, 0 to change, 1 to destroy')
  assert.equal(summarizePlan({}), '0 to add, 0 to change, 0 to destroy')
})
