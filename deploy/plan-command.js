// Returns null when the comment has no "/plan" line, else { sha }, where sha is
// the reviewed commit, if given.
export function parsePlanCommand(body) {
  const match = body.match(/^\/plan(?:[ \t]+([0-9a-f]{40}))?[ \t]*\r?$/m)
  return match && { sha: match[1] }
}

// A plan runs the code of the pull request next to the Keycloak credentials.
// Returns why it must not run, or null.
export function refusePlan(pull, requestedSha, branch) {
  if (pull.state !== 'open') return 'this pull request is closed.'
  if (pull.base.ref !== branch) return `this pull request does not target \`${branch}\`.`

  // The author of a fork can push again right after the review.
  const isFork = pull.head.repo?.full_name !== pull.base.repo.full_name
  if (isFork && !requestedSha) {
    return 'this is a fork. Review it, then comment `/plan <full commit SHA>` with the commit that you reviewed.'
  }
  if (requestedSha && requestedSha !== pull.head.sha) {
    return `the latest commit is now ${pull.head.sha}. Review it, then ask again.`
  }
  return null
}
