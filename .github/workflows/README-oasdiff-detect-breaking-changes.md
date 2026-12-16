# Severity overrides: aligning the gate with the handbook

`oasdiff-detect-breaking-changes.yml` and the skeleton generator in
`openapi-changelog-fragment.yml` both pass `--severity-levels` with
inline overrides that adjust two oasdiff 1.18.5 rules to match the
[API lifecycle policy](https://handbook.eng.ansible.com/Processes_Guidelines/api-lifecycle-policy):

```text
response-property-enum-value-added info
response-property-enum-value-removed warn
```

Why each override exists (all verified against the pinned 1.18.5):

* **enum-value-added → info**: adding a genuinely-new response enum
  value is non-breaking per the policy's Additive Schema Changes table,
  backed by the client-side Rule 2 requirement (clients tolerate unknown
  enum values). oasdiff's default treats it as WARN, which would block
  PRs the policy explicitly calls safe.
* **enum-value-removed → warn**: the policy's Category 5 detection
  column says enum spec removal is flagged. At oasdiff's default info
  level the finding never appears in `breaking` output at any
  `--fail-on` setting, so a removal passed every gate silently.

`response-property-one-of-added` and `response-body-one-of-added` are
deliberately **not** overridden and keep oasdiff's default ERR level.
The Category 4 exception for extensible response unions applies only
when the new alternative meets the Additive Schema Changes criteria,
including that it "does not make previously valid responses invalid or
ambiguous under `oneOf` semantics (exactly one alternative must match)".
An overlapping alternative breaks that, and oasdiff cannot tell an
overlapping alternative from a non-overlapping one. Lowering these
rules would let overlapping additions skip the approval label, so every
`oneOf` addition still needs `breaking-change-approved`; the approver
confirms non-overlap. `anyOf` additions pass by default (oasdiff 1.18.5
has no anyOf-addition rule), which is consistent with the policy:
`anyOf` allows several alternatives to match, so overlap cannot
invalidate an existing response.

The overrides are inline (heredoc) in both workflows rather than a repo
path because reusable workflows run against the *consuming* repo's
checkout, where a `config/` file in this repo does not exist. The
`config/oasdiff-severity-levels.txt` copy in this repo is the reference
version; `tests/oasdiff/test_severity_levels.py` fails if the inline
copies drift from it, and the integration tests there run the workflow's
exact command line so a future oasdiff bump that changes a rule's
default level is caught here rather than in a consuming repo's CI.

## What the gate still cannot check

The policy's "genuinely new condition" criteria — a new enum value or
`anyOf` alternative that is not a split or reclassification of an
existing value or variant, with existing variants unchanged — are
human-review judgments. The gate passes those additions; reviewers own
the criteria, per the
[API Change Approval Process](https://handbook.eng.ansible.com/proposals/AAP-53276-api-change-approval-process).
