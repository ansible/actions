# Reusable Github Actions and settings

This repository aims to host Github Actions and settings that can easily
be reused by other repositories.

Please note that at this moment this is in "pre-alpha" development status,
so if you want to be an early adopter or have an active involvement with its
development, contact Ansible DevTools team.

## Reusable Workflows

### Naming Convention

Reusable workflows follow `<category>-<action>-<target>.yml` (e.g.,
`oasdiff-detect-breaking-changes.yml`).

### API contract workflows: the `api-contract-stable` tag

The five API contract workflows contributed by
[ANSTRAT-2346](https://redhat.atlassian.net/browse/ANSTRAT-2346) are consumed
through the `api-contract-stable` tag:

- `oasdiff-detect-breaking-changes.yml`
- `oasdiff-post-breaking-change-comment.yml`
- `openapi-changelog-fragment.yml`
- `openapi-post-changelog-comment.yml`
- `approval-label-authorization.yml`

```yaml
uses: ansible/actions/.github/workflows/oasdiff-detect-breaking-changes.yml@api-contract-stable
```

**Scope.** `api-contract-stable` is supported for these five workflows only.
A git tag points at a commit of the whole repository, but the tag is promoted
based on these workflows and their supporting files (for example,
`config/changelog-fragment-schema.json`) alone. Do not reference other actions
or workflows in this repository through `api-contract-stable`; use their own
versioning instead.

**Promotion.** Changes merge to `main`, run in a canary consumer repository,
and are then promoted by moving `api-contract-stable` to the validated commit.
Consumers pick up a promotion on their next workflow run, with no change in
their repository.

**Protection.** A repository ruleset restricts who can create, move, or delete
`api-contract-stable`. Tag moves are manual and follow the steps in
[Updating `api-contract-stable`](#updating-api-contract-stable).

**Auditability.** Each run records the exact commit it executed. The run
summary page lists it under "referenced workflows", and the Actions API returns
it in `referenced_workflows`.

**Pinning instead.** Repositories that prefer to review each update can pin a
full commit SHA instead of the tag. If you use Dependabot or Renovate to update
SHA pins, configure a cooldown so a new commit is not adopted before it has
been reviewed.

#### Updating `api-contract-stable`

Only people on the tag ruleset's bypass list can move the tag. Every move
changes what all consuming repositories run on their next workflow run, so
follow these steps each time.

1. **Merge the change to `main`.** Changes to the five workflows go through
   normal PR review. Note the full SHA of the merge commit; this is the
   candidate.

2. **Review everything the move will ship.** The tag points at a whole commit,
   so the move delivers every change between the current tag and the candidate.
   Check the API contract files:

   ```bash
   CANDIDATE=<full commit SHA on main>
   git fetch origin --tags
   git diff api-contract-stable "$CANDIDATE" -- \
     .github/workflows/oasdiff-detect-breaking-changes.yml \
     .github/workflows/oasdiff-post-breaking-change-comment.yml \
     .github/workflows/openapi-changelog-fragment.yml \
     .github/workflows/openapi-post-changelog-comment.yml \
     .github/workflows/approval-label-authorization.yml \
     config/changelog-fragment-schema.json \
     config/oasdiff-taxonomy-map.json \
     config/oasdiff-severity-levels.txt
   ```

   Confirm the diff contains only the changes you intend to ship.

3. **Validate in a canary.** In a fork of a consuming repository, point the
   caller workflows at the candidate SHA (`...yml@<candidate SHA>`) and open a
   pull request that exercises the changed workflow. For example, change the
   OpenAPI spec for oasdiff changes, or add a changelog fragment for changelog
   changes. Confirm the runs pass and behave as expected.

4. **Move the tag** to the candidate:

   ```bash
   gh api -X PATCH repos/ansible/actions/git/refs/tags/api-contract-stable \
     -f sha="$CANDIDATE"
   ```

   Don't create the tag or move it through a GitHub release. Publishing a
   release triggers this repository's release workflow and lists the tag as
   the latest release.

5. **Verify the move:**

   ```bash
   gh api repos/ansible/actions/git/refs/tags/api-contract-stable --jq .object.sha
   ```

   The next run in any consuming repository lists the new SHA under
   "referenced workflows".

6. **Record the move.** Add the previous SHA, the new SHA, and a link to the
   canary run to the PR that introduced the change.

**Rolling back.** Move the tag back to the previous SHA recorded in step 6.
Because this moves the tag backwards, add `-F force=true`:

```bash
gh api -X PATCH repos/ansible/actions/git/refs/tags/api-contract-stable \
  -f sha=<previous SHA> -F force=true
```

### oasdiff: Breaking Change Detection

Detects breaking API changes in PRs by comparing OpenAPI specs against
the target branch baseline using [oasdiff](https://github.com/Tufin/oasdiff).
Breaking changes are classified per the
[API Lifecycle Standards](https://github.com/ansible/handbook/pull/1628) taxonomy.

**Consumer setup — two workflow files in your repo:**

```yaml
# .github/workflows/breaking-change-check.yml
name: Breaking Change Detection
on:
  pull_request:
    types: [opened, synchronize, reopened, labeled, unlabeled]
    paths:
      - "openapi/**"     # adjust to your spec file paths
      - "schema.json"
jobs:
  detect:
    uses: ansible/actions/.github/workflows/oasdiff-detect-breaking-changes.yml@api-contract-stable
    with:
      spec-path: "schema.json"  # path to your OpenAPI spec
```

```yaml
# .github/workflows/breaking-change-comment.yml
name: Breaking Change PR Comment
on:
  workflow_run:
    workflows: ["Breaking Change Detection"]
    types: [completed]
permissions:
  actions: read
  pull-requests: write
jobs:
  comment:
    uses: ansible/actions/.github/workflows/oasdiff-post-breaking-change-comment.yml@api-contract-stable
```

**Inputs (`oasdiff-detect-breaking-changes.yml`):**

| Input | Required | Default | Description |
| --- | --- | --- | --- |
| `spec-path` | Yes | — | Path to the OpenAPI spec file |
| `override-label` | No | `breaking-change-approved` | Override label |
| `fail-on-breaking` | No | `true` | Set `false` for dry-run mode |

**Taxonomy reference:** `config/oasdiff-taxonomy-map.json` is the reference
copy of the oasdiff-to-category mapping, validated by CI tests against the
inline copy in the workflow.

**Override mechanism:** When a PR has the `breaking-change-approved` label
(applied by [`ansible-staff-eng-leads`](https://github.com/orgs/ansible/teams/ansible-staff-eng-leads)
team members after completing the
[API Change Approval Process](https://handbook.eng.ansible.com/proposals/AAP-53276-api-change-approval-process)),
breaking changes pass with a warning instead of blocking.

## Components
