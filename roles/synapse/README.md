# synapse

Matrix Synapse from the matrix.org Debian repository, using PostgreSQL, listening on localhost
for a reverse proxy in front. Debian (trixie) only for now.

| Variable | Default | Purpose |
| --- | --- | --- |
| `synapse_server_name` | **required** | Matrix domain; user IDs are `@name:<this>` |
| `synapse_public_baseurl` | `https://<server_name>/` | client-facing URL (also makes Synapse serve `/.well-known/matrix/client`) |
| `synapse_serve_server_wellknown` | `true` | Synapse answers `/.well-known/matrix/server` itself |
| `synapse_bind_addresses`, `synapse_port` | `::1`, `127.0.0.1`; `8008` | listener (x_forwarded on) |
| `synapse_db_*` | `127.0.0.1:5432`, `synapse`/`synapse` | PostgreSQL; `synapse_db_password` **required** |
| `synapse_registration_shared_secret`, `synapse_macaroon_secret_key`, `synapse_form_secret` | **required** | from your secret store; never regenerated |
| `synapse_signing_key` | `""` | the server's identity: empty on a first build (Synapse creates it; save it), set to rebuild the same server |
| `synapse_admin_user`, `synapse_admin_password` | `admin`, **required** | admin created with `register_new_matrix_user --exists-ok` |
| `synapse_enable_registration`, `synapse_report_stats` | `false`, `false` | |
| `synapse_package_state` | `present` | `latest` upgrades |

`homeserver.yaml` is written `0640 root:matrix-synapse` (it holds secrets). Logging stays the
package's `log.yaml` (`/var/log/matrix-synapse/homeserver.log`). The database (UTF8, C collation)
comes first, e.g. from `jackaltx.solti_ensemble.postgresql`.

`tasks/verify.yml`: health, client API, server well-known, admin login (and logout). With
`synapse_restore_manifest` set (a backup's `manifest.json`) it also checks the row counts of
`rooms`, `events`, `users` and `local_media_repository` are at least the backup's.

## Backup and restore

Standalone task files (`tasks_from`), not states:

| Variable | Default | Purpose |
| --- | --- | --- |
| `synapse_backup_dest` | `""` | controller directory the backup goes to; must exist (an NFS share, say) |
| `synapse_backup_remote_tmp` | `/var/tmp/synapse-backup` | work directory on the host (0700, removed after) |
| `synapse_restore_from` | `""` | restore: a backup directory made by `backup.yml` |
| `synapse_restore_manifest` | `""` | verify: a `manifest.json` to compare row counts with |

- **`backup.yml`** stops Synapse, takes `pg_dump -Fc` and a tar of the local media
  (`local_content`, `local_thumbnails`; remote media is a cache and is left out), starts Synapse
  again (always), and copies both with a `manifest.json` (server name, Synapse version, row counts,
  sha256) to `<synapse_backup_dest>/<server_name>-<UTC timestamp>/`: directory `0700`, files `0600`.
  The dump holds access tokens: treat a backup like a secret. Sets `synapse_backup_last`.
- **`restore.yml`** refuses a backup of another server name, one from a newer Synapse, or a file
  whose checksum doesn't match. It stops Synapse, drops and recreates the database (UTF8, C,
  owner `synapse_db_user`), runs `pg_restore --no-owner --role=<db user>`, replaces the local media
  and starts Synapse. If anything fails part-way, Synapse is left **stopped**.
- Not in a backup: the signing key, macaroon key, form secret and registration secret. Restore
  onto a server built with the same ones (your secret store) and the server keeps its identity and
  its users' logins.

```yaml
- ansible.builtin.include_role:
    name: jackaltx.solti_matrix_mgr.synapse
    tasks_from: backup        # or: restore, with synapse_restore_from: /opt/backup/<dir>
  vars:
    synapse_backup_dest: /opt/backup/matrix2
```
