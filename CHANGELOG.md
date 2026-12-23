# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.0.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Added
- `matrix_audit` module (read-only): compares the homeserver with the declared `matrix_humans`,
  `matrix_bots` and `matrix_rooms` — missing rooms or members, bots in rooms they aren't declared
  for, declared power levels the room doesn't have (`power_level`), undeclared rooms (rooms of
  declared humans only count as personal) and users, bots with
  more than `max_devices` devices. Logs in once and out at the end; a rate-limited admin login
  (429) waits what Synapse asks, up to `login_wait_max` seconds (360), and retries.
- `synapse` role (**untested**, parked 2026-12-23): `tasks/backup.yml` and `tasks/restore.yml` — PostgreSQL dump + local media +
  manifest to a controller directory (`synapse_backup_dest`; 0700/0600), Synapse stopped while it
  is taken; restore checks server name, Synapse version and checksums, leaves Synapse stopped if it
  fails part-way. `verify.yml` compares row counts with a manifest (`synapse_restore_manifest`)
- `playbooks/admin/audit.yml` and `matrix-manage.sh audit config`; `-e matrix_audit_report=<file>`
  writes the result as JSON for a wrapper (the play never fails on findings)

### Changed
- `scan-orphans.yml` fallback lists no longer expect matrix-watcher, `#solti-verify`, `#solti-ops`

## [2.0.0] - Unreleased

The collection now covers a homeserver's whole life: install (the `synapse` role, moved from
solti-builder) as well as day-1/2 management through the Admin API.

### Removed (breaking)

- `synapse_config` role (homeserver.yaml overlays; deprecated since 2026-05)
- `synapse_user` role (deprecated; use the `synapse_user` module or `matrix_config`).
  `playbooks/site.yml` now loops the `synapse_user` module over `synapse_users` directly
- molecule scenario `self-contained` (tested `synapse_config` only)

### Added

- `synapse` role: Synapse from the matrix.org Debian repository on PostgreSQL, localhost listener
  for a reverse proxy, `homeserver.yaml` 0640, admin account, `tasks/verify.yml`

- synapse_room: `room_version` for state=present (defaults to the server's default)

### Fixed

- synapse_room: state=present no longer fails with 400 when the creator is listed in `admins`
  on v12+ rooms (the creator is left out); on older room versions the creator is kept at 100,
  since the power-level override replaces the default users map
- synapse_room: state=join with `user_id` joins that user through the Synapse admin API
  (it used to join the token owner and ignore `user_id`)
- synapse_room: state=join is idempotent (a member already in the room reports changed=false)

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
