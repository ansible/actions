# Severity overrides: aligning the gate with the handbook

`oasdiff-detect-breaking-changes.yml` and the skeleton generator in
`openapi-changelog-fragment.yml` both pass `--severity-levels` with
inline overrides that adjust four oasdiff 1.18.5 rules to match the
[API lifecycle policy](https://handbook.eng.ansible.com/Processes_Guidelines/api-lifecycle-policy):

```text
response-property-enum-value-added info
response-property-one-of-added info
response-body-one-of-added info
response-property-enum-value-removed warn
```

Why each override exists (all verified against the pinned 1.18.5):

* **enum-value-added → info**: adding a genuinely-new response enum
  value is non-breaking per the policy's Additive Schema Changes table,
  backed by the client-side Rule 2 requirement (clients tolerate unknown
  enum values). oasdiff's default treats it as WARN, which would block
  PRs the policy explicitly calls safe.
* **one-of-added → info (both property and body rules)**: adding a new
  `oneOf`/`anyOf` alternative to a response union is non-breaking per
  the Category 4 exception, backed by client-side Rule 5. Applies at any
  level of a response schema, per
  [ansible/handbook#1832](https://github.com/ansible/handbook/pull/1832).
  `anyOf` additions already pass by default — oasdiff 1.18.5 has no
  anyOf-addition rule — which is why there is no override for one.
* **enum-value-removed → warn**: the policy's Category 5 detection
  column says enum spec removal is flagged. At oasdiff's default info
  level the finding never appears in `breaking` output at any
  `--fail-on` setting, so a removal passed every gate silently.

The overrides are inline (heredoc) in both workflows rather than a repo
path because reusable workflows run against the *consuming* repo's
checkout, where a `config/` file in this repo does not exist. The
`config/oasdiff-severity-levels.txt` copy in this repo is the reference
version; `tests/oasdiff/test_severity_levels.py` fails if the inline
copies drift from it, and the integration tests there run the workflow's
exact command line so a future oasdiff bump that changes a rule's
default level is caught here rather than in a consuming repo's CI.

## What the gate still cannot check

The policy's union and enum criteria — a genuinely new condition (not a
split or reclassification of an existing value or variant), existing
variants unchanged, and `oneOf` non-overlap — are human-review
judgments. The gate passes all additions; reviewers own the criteria,
per the
[API Change Approval Process](https://handbook.eng.ansible.com/proposals/AAP-53276-api-change-approval-process).
