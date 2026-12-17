# DVCS pull request checker

Checks whether the title, source branch, or any commit message contains a
case-sensitive `AAP-` followed by one or more ASCII digits. A match can appear
anywhere; different keys need not agree. Merge commits are included, preserving
the legacy implementation. This checks syntax, not whether Jira has linked a PR
or whether an issue exists. With `allow_no_jira: "true"`, the case-sensitive
substring `NO_JIRA` in any of those fields also passes.

```yaml
name: DVCS
on:
  pull_request:
    types: [opened, synchronize, reopened, edited]
permissions:
  contents: read
  pull-requests: read
jobs:
  check:
    runs-on: ubuntu-latest
    steps:
      - uses: ansible/actions/dvcs@<reviewed-commit-sha>
        with:
          allow_no_jira: "false"
```

The action uses the workflow token automatically and sets up Python 3.12. It
requires a pull request event and read access to pull requests. Use
`pull_request_target` only with appropriate precautions for untrusted PRs; the
checker does not execute PR code. The commits API exposes at most 250 commits;
requests use a 15-second timeout. An API failure fails the check if neither title
nor branch already matches. No third-party Python packages are installed.

## Migration and release

After this change is merged and CI passes, release an ansible/actions version
containing `dvcs/` and record its immutable commit SHA. Replace your existing
legacy reference (for example,
`ansible/dvcs-action@v5`) with `ansible/actions/dvcs@<reviewed-commit-sha>`;
retain `allow_no_jira` and the job/check name to avoid disrupting branch
protection. Remove obsolete `github_token` inputs. Test on representative PRs,
including forks, commit-only references, and exemptions, before making the new
check required. Keep the old action available during rollout and roll back by
restoring the previous pinned reference. Do not repoint legacy tags silently.

The old implementation accepts merge commits and matches anywhere, despite its
README claiming otherwise. Pagination can now find later matches; malformed
inputs and commit lookup failures have clear errors. Search all accessible
organization repositories and private repositories for `ansible/dvcs-action`
before rollout, record owners and references, and migrate them individually.
The old action's README identifies its own usage example; a complete consumer
inventory requires authenticated organization-wide code search and remains open.
