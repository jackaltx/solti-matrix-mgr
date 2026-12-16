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

`tasks/verify.yml`: health, client API, server well-known, admin login (and logout).
