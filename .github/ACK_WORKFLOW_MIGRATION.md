# ACK workflow migration

`ansible/actions` was audited for AAP-103650. Its ACK event entry
point is `.github/workflows/ack.yml`. The migration removes the privileged
PR trigger rather than requesting an event-policy exception.

## Checks and automation

- `ack.yml` runs on `pull_request` with read-only contents and PR permissions.
  It does not receive inherited secrets, check out code, or write labels.
  Existing merge-group triggers are retained and complete without PR metadata.
- As in the Portal migration, an existing `breaking`, `chore`, `feat`, or `fix`
  label passes the check. A matching conventional title or breaking-change body
  also passes while the trusted follow-up applies its labels. This deliberately
  avoids waiting for a label-write event that GitHub's token does not retrigger.
- `ack-update.yml` listens for completed ACK runs. The shared implementation
  fetches the run and current PR through GitHub's API and matches repository,
  source workflow, branch, and head SHA. Closed, stale, and ambiguous PRs are
  skipped. Canceled or unrelated source runs cannot authorize writes. The caller
  explicitly passes `source-workflow: .github/workflows/ack.yml`.
- Only the trusted follow-up gets PR write permissions. It never checks out PR
  code, restores a PR cache, or reads PR artifacts. Labels use current API data.
- The optional `BOT_PAT` or `ANSIBUDDY_BOT_PAT` enables DevTools project enrollment
  and auto-merge for Dependabot, pre-commit.ci, and Renovate bot authors. Auto-merge
  requires the validated head SHA. Missing bot credentials skip those optional
  operations; label writes use the repository token.
- Existing push workflows remain responsible for release drafts. The previous
  ACK release-update step was unreachable with its configured PR event types.

## Coverage analysis boundary

The Sonar follow-up validates the completed source run through GitHub's API and
resolves PR identity by exact repository, branch, and SHA. It no longer accepts
a PR number from an artifact or runs a PR checkout helper from downloaded data.
Coverage artifacts come only from that run and are downloaded outside the source
checkout. The scanner reads allowlisted settings staged from the default branch,
uses pinned actions, and disables dependency/SCA execution for untrusted sources.
Checkout credentials are not persisted. Only analysis runs against PR source;
no PR build, dependency install, or script executes with the scanner token.
`finalize.yml` is the sole Sonar owner for PRs (including forks) and pushes to
`main`, matching its existing event scope. `post.yml` explicitly excludes every
PR and every main push; it retains the scheduled, manual, release, merge-group,
and other push events accepted by the shared workflow. The two paths cannot
analyze the same completed source run. No additional fork analysis path is
introduced through `post.yml`. The required `SonarCloud Code Analysis` context
continues to come from the scanner; the custom `sonar` context remains on the
other-event path.
The active main ruleset requires `SonarCloud Code Analysis` from the Sonar
integration; it does not require the optional custom `sonar` check. No required
context is being renamed or removed by this split.

## Rollout and verification

Track live results in
[the rollout checklist](https://github.com/ansible/actions/issues/176).
Keep AAP-103650 open
until production evidence is linked. Default-branch-only follower behavior is
not established by legacy or PR-branch green checks.

1. [team-devtools PR #551](https://github.com/ansible/team-devtools/pull/551)
   is merged. All four shared calls now pin reviewed merge commit
   `5c301590627b226ba341527cecedaefb00f23bf4`. A migrated PR-event ACK must
   run real jobs and succeed before merge. The required SonarCloud analysis
   must also succeed; neither gate is waived by local checks.
2. Smoke-test a same-repository PR and a fork PR. Verify conventional title edits,
   label additions/removals, and new commits rerun ACK, and labels are applied
   without 403 errors. Unclassified PRs must fail until classified.
3. Confirm the existing ACK required-check name and merge-queue behavior where
   configured. Verify stale runs cannot label or auto-merge a newer PR revision.
4. The pinned shared execution job declares `environment: ack`. GitHub does
   not support that keyword on the caller job that uses a reusable workflow.
   Keep the named secret mappings. Secret-name metadata confirms `BOT_PAT`
   exists in this repository's `ack` environment; no repository-level secrets
   are listed. This confirms configuration presence, not token validity or
   scopes. Verify project enrollment and auto-merge for an eligible bot PR.
   Ordinary contributors must never become eligible through PR content.
5. Where Sonar is configured, verify source-commit analysis and coverage on a
   fork PR and a push to the default branch. Preserve required check names.
6. Production smoke evidence is a rollout gate, not satisfied by local mocks or
   green runs of default-branch workflows from before this migration. Record
   fork/same-repository label writes, optional bot operations, Sonar analysis,
   and stale-head rejection against the new shared implementation. Trusted
   follow-up definitions must exist on the default branch before they can run;
   validate them in a controlled staging repository first if evidence is needed
   before the production caller merge. Keep this gate open until results exist.
7. Record workflow-focused checks, CI results, and post-merge smoke results in
   AAP-103650. Local mocks do not establish that production permissions, secrets,
   or required-check settings are configured correctly.

Portal migrated independently in ansible-backstage-plugins PRs #971 and #1146.
It no longer calls the shared ACK workflow in that implementation.

[GitHub workflow-run security](https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows#workflow_run)

[GitHub reusable workflow environment secrets](https://docs.github.com/en/actions/how-tos/reuse-automations/reuse-workflows#using-inputs-and-secrets-in-a-reusable-workflow)

## Environment-secret precedence

GitHub documents that the environment secret takes precedence over a passed
repository/organization secret with the same name. The execution job in the
shared updater selects the caller repository's `ack` environment. Keep the
named mappings: GitHub also documents that omitting the secret from the caller
can leave it empty in a reusable workflow. Do not add unsupported `environment`
to the caller job or duplicate token values merely to work around precedence.
Live token validity/scopes and bot operations remain rollout acceptance checks.

[GitHub environment-secret precedence](https://docs.github.com/en/actions/how-tos/reuse-automations/reuse-workflows#using-inputs-and-secrets-in-a-reusable-workflow)
