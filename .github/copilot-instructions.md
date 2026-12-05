# CI-first native validation

Prefer authoritative CI-produced canonical package artifacts; for example, reuse
a passing three-ABI PR package instead of requiring a duplicate full local ABI
matrix before opening the PR.
Use minimal targeted local validation for a concrete blocker or missing CI
coverage, and explain the reason before costly work rather than banning local tests.
Reuse artifacts only when their source/config/toolchain key matches the required
contract.
Permission to create a branch, PR or build is separate from permission to merge,
tag, release or deploy.

# Personal-information pre-push review

Before every push, review the exact outgoing commit range, commit metadata,
changed public files, and intended generated/shared artifacts for accidental
personal or sensitive data, not just the dirty diff. Check machine-specific
home/user/device/network identifiers, private logs, and credentials; use portable
placeholders or redaction and keep local handoffs private. Preserve intentional
public Git authorship and required license attribution. Never push unresolved
accidental findings; ask the user when uncertain. Run an existing scanner if
available, but do not install tooling or claim comprehensive detection. This is
a mandatory assistant workflow gate, not a tool-enforced guarantee.
