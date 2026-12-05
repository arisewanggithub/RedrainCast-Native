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
