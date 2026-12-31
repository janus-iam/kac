import { expect, test } from 'bun:test'
import { parsePlanCommand, refusePlan, summarizePlan } from './plan.ts'

const SHA = 'a'.repeat(40)
const pull = {
  state: 'open',
  base: { ref: 'main', repo: { full_name: 'acme/kac' } },
  head: { sha: SHA, repo: { full_name: 'acme/kac' } }
}
const fork = { ...pull, head: { sha: SHA, repo: { full_name: 'eve/kac' } } }

test('finds the /plan command', () => {
  expect(parsePlanCommand('/plan')).toEqual({ sha: undefined })
  expect(parsePlanCommand('Looks good.\r\n/plan\r\nThanks')).toEqual({ sha: undefined })
  expect(parsePlanCommand(`/plan ${SHA}`)).toEqual({ sha: SHA })
})

test('ignores other comments', () => {
  for (const body of ['', 'please /plan', '> /plan', '/planning', '/plan abc123']) {
    expect(parsePlanCommand(body)).toBeNull()
  }
})

test('plans a branch of the repository', () => {
  expect(refusePlan(pull, undefined, 'main')).toBeNull()
  expect(refusePlan(pull, 'b'.repeat(40), 'main')).toMatch(/latest commit is now/)
})

test('plans a fork only with the reviewed commit', () => {
  expect(refusePlan(fork, undefined, 'main')).toMatch(/fork/)
  expect(refusePlan(fork, 'b'.repeat(40), 'main')).toMatch(/latest commit is now/)
  expect(refusePlan(fork, SHA, 'main')).toBeNull()
  const deletedFork = { ...fork, head: { sha: SHA, repo: null } }
  expect(refusePlan(deletedFork, undefined, 'main')).toMatch(/fork/)
})

test('refuses closed or retargeted pull requests', () => {
  expect(refusePlan({ ...pull, state: 'closed' }, undefined, 'main')).toMatch(/closed/)
  expect(refusePlan(pull, undefined, 'other')).toMatch(/does not target/)
})

test('summarizes a plan', () => {
  const plan = {
    resource_changes: [
      { change: { actions: ['create'] } },
      { change: { actions: ['delete', 'create'] } },
      { change: { actions: ['no-op'] } }
    ]
  }
  expect(summarizePlan(plan)).toBe('2 to add, 0 to change, 1 to destroy')
  expect(summarizePlan({})).toBe('0 to add, 0 to change, 0 to destroy')
})
