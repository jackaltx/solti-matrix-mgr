# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.0.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

## [1.1.0] - 2026-12-15

### Added

- matrix_config: `admin_user` + `admin_password` as an alternative to `access_token`; the module
  logs in once and logs out at the end
- matrix_config: `generate_tokens` (`created` | `always` | `never`)
- matrix_config: members on other servers (`@user:other.server`) get a client invite
- matrix_config: check mode is honoured (reads only, reports what would change)
- Release workflow: pushing a `v<version>` tag publishes to Galaxy and creates a GitHub release

### Changed

- matrix_config: tokens are returned only for users created by the run (default
  `generate_tokens: created`). Before, every user with a password was logged in on every run,
  leaving a new device each time and risking Synapse's login rate limit. Use
  `generate_tokens: always` for the old behaviour
- matrix_config: membership and room state are read through the Synapse admin API, so rooms the
  caller is not in are handled
- matrix_config: `ratelimit_override` is reconciled on existing users, not only at creation
- matrix_config: user IDs may be given as `@a`, `a` or `@a:domain`
- The published tarball leaves out dev-only files (`build_ignore`)

### Fixed

- matrix_config: room creators are left out of `m.room.power_levels` users on room versions
  where they already hold full power (v12+); Synapse rejected the event with 400
- matrix_config: a failed room creation or power-level read now fails the task instead of
  reporting the room as unchanged
- 1.0.0's tarball included `tmp/`, `logs/` and `.claude/` (no secrets)

## [1.0.0] - 2026-11-25

First release on Galaxy.
