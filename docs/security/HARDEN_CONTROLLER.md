# Harden an existing Journeyman 2.1.0 controller

This migration is for an already installed PostgreSQL-backed controller running
the **same release version**. It does not run the full installer, change
database configuration or data, generate credentials, rewrite Nginx/TLS, run
schema migrations, or deploy remote runners. Apply the controller-security
patch (JM-01/JM-07) and this migration patch to a clean, reviewed Git checkout.

**Run from a trusted checkout outside /opt/journeyman**, on the Ansible control
host. If running on the controller itself, use a root-controlled directory
such as /root/journeyman-release. Do not use the old service-writable checkout
as the source of privileged code, and do not pass its Python venv to Ansible.
Commit the reviewed changes before archiving (git archive excludes uncommitted
changes). Verify the revision/signature through your normal release process.

## Prepare and preflight

From the trusted, committed checkout:

```bash
git archive --format=tar HEAD > /root/journeyman-controller-release.tar
sha256sum /root/journeyman-controller-release.tar

ansible-playbook -i /path/to/inventory/hosts.ini \
  deploy/ansible/harden-journeyman-controller.yml \
  --limit jm.local \
  -e journeyman_release_archive=/root/journeyman-controller-release.tar \
  -e journeyman_release_sha256="$(sha256sum /root/journeyman-controller-release.tar | cut -d' ' -f1)"
```

Use your existing inventory with a journeyman_servers group. The archive is
a control-side file; the checksum protects transport/content selection but
does not authenticate the release. Supply a trusted archive. The default is
preflight only (not Ansible --check). It stages a private release and builds
a temporary Python venv and wheel cache; allow time, space and approved
package-index access. Optional existing installer variables:
journeyman_python (default /usr/bin/python3.14), journeyman_pip_proxy.
No database passwords or certificate paths are required. Keep proxy credentials
out of command-line history; use protected inventory variables if needed.

The script checks the current DB revision against the release heads, checks
for active/queued jobs, assigned/running slices and environment builds/syncs,
and refuses paths in the environment definitions or YAML config that would
not survive the swap. It checks local systemd units for references to the
legacy venvs, and symlinks in managed environments. These checks are not an
exhaustive audit of arbitrary playbooks, job scripts, external configuration
or custom mounts; review them separately. It does not run user-supplied code
or the existing application venv as root. A custom parent systemd unit path or
drop-in, nonstandard root Python, unsupported database/schema, or unusual
runtime ownership may require manual review.

## Apply during a maintenance window

Back up the database, /etc/journeyman, persistent state and runtime directories
first. Pause schedules, reactions and new job launches; drain all current
work on the controller and remote runners. Verify preflight on non-prod first.
There is no global maintenance lock in Journeyman: the operator must prevent
new work during the migration, including via API or remote runner callbacks.

Repeat the same command with:

```bash
-e journeyman_hardening_apply=true -e journeyman_hardening_drained=true
```

The playbook builds/downloads the locked wheels before stopping services,
rechecks the DB after stopping the controller, saves the original application
tree under a root-only /opt/journeyman-rollback-* directory, moves the
reviewed runtime directories to their original canonical paths within the
new tree, and builds /opt/journeyman/venv as root. It installs the verifier
and new parent unit, verifies the entire protected tree, reloads systemd,
starts the parent and checks all five controller units and the local login
endpoint. No remote systemd units are touched. Default managed runtime
directories (environments, instance, .ssh, .ansible, .cache, .config, .local)
are kept; other local files, inventory files and legacy venvs stay in the
protected backup. Review any custom files needed by your workflows before
reopening job launches. No old application code or venv is reused.

The same archive on an already healthy, verified controller is a no-op.
A changed archive is a new migration. The checksum is an identity marker,
not a cryptographic integrity scan of the installed contents.

## Rollback and validation

If failure occurs after stopping but before attempting to start the new
application, the script attempts to restore the original tree and unit,
including runtime directory moves. It intentionally leaves the services
stopped rather than automatically executing the old potentially unsafe
venv as root. Review the output and backup; if a rollback action fails,
inspect the preserved paths before doing anything else.

After a startup attempt, it never automatically downgrades: the new
application might have already written state or launched work. Keep new
launches paused, inspect journalctl, review the backup and decide whether
to repair forward or perform an explicitly approved rollback. The old
tree is retained, but the runtime directories are in the current tree;
the backup is not a standalone complete data backup. To reverse a
successful swap, stop/drain all five units, move the current runtime
directories back into the old application tree, rename the hardened tree
out of the canonical path, restore the original tree and unit/verifier
from the stated backup, daemon-reload, and restart only if you accept
restoring the original root privilege risk. Do not restore an old DB
snapshot over newer data without a separate recovery decision.

After success:

```bash
/usr/bin/python3 -I /usr/local/sbin/journeyman-verify-controller-installation
systemctl status journeyman.service journeyman-web.service
runuser -u journeyman -- test ! -w /opt/journeyman/venv
runuser -u journeyman -- test -w /opt/journeyman/environments
```

Verify UI login, environment validation/build and a harmless local job, then
resume schedules and reactions. The migration was designed for the existing
RHEL deployment layout but must be exercised on a disposable test controller
before production use.
