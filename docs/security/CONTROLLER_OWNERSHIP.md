# Controller privilege boundary (JM-01)

This is a controller-only deployment change. Remote runners keep their existing
installation and execution protocol. The coordinator still performs systemd
operations and session signing key lifecycle operations as root; the web,
scheduler, local runner and environment builder still run as journeyman.

The root service now starts an independent verifier using the operating-system
Python in isolated mode, **before** loading the application venv or code. It
checks ownership and group/other write bits in the protected tree, refuses
unsafe symlink chains, and requires the configuration to be root-controlled.
The coordinator's root invocation also refuses unsafe signing-key paths.
This is a permissions check, not a cryptographic release integrity check.

## Existing installation: transition in a maintenance window

Do not merely chown the old checkout or venv to root. They were writable by
the service account. If a compromise is suspected, stop and follow incident
response, rebuild the controller from trusted media and rotate exposed secrets.

For an otherwise trusted installation, prefer the dedicated [controller hardening playbook](HARDEN_CONTROLLER.md) for an existing PostgreSQL controller. It preserves database and web settings and avoids the full installer. The following is the manual migration outline:

1. Pause new job launches; drain active local and remote work before controller
   downtime. Back up PostgreSQL, /etc/journeyman (including keyring and PKI),
   /var/lib/journeyman, and application-tree runtime directories. If SQLite is
   used, back it up consistently while stopped. Check the configured environment
   root and any custom paths.
2. Stop the parent and verify all child units have stopped:
   `systemctl stop journeyman.service`. On older separately enabled installations
   stop the web, runner, scheduler and environment builder explicitly as well.
3. As root, stage a fresh copy of the reviewed release in a root-only staging
   location, using a trusted repository/release. Verify its revision/signature
   according to your release process. Do not execute scripts from the old tree.
   Retain /opt/journeyman as a backup by renaming it out of the way, then install
   the trusted release at /opt/journeyman. Do not transplant .git, application
   code, Python caches, venv, or shell startup files from the old tree.
   Use root:root ownership on the newly staged source and remove group/other
   write bits. Preserve executable bits. The top-level directory must be real,
   not a symlink.
4. Restore reviewed runtime data only, from the backup. The directories
   environments, instance and .ssh may contain managed environments, SQLite
   data and SSH configuration/known_hosts respectively. Retain their canonical
   paths (venv shebangs and stored environment paths may be absolute).
   The other permitted runtime directories (.ansible, .cache, .config, .local)
   can normally be recreated; review any required collection/configuration data
   before restoring it. Never restore the old application venv. All runtime
   directories at the application root must be real directories, not links.
   Do not change the keyring/PKI or the database during this ownership migration.
5. Run the updated controller deployment playbook from the trusted Ansible
   controller with existing inventory variables. It installs the verifier
   from the control-side release and checks the staged target before creating
   the root-owned application venv from the release lock. For manual installs,
   follow INSTALL.md and install the verifier before any root application command.
   Complete configuration, migration and service installation using the normal
   upgrade process; only the parent service is enabled.
6. Verify the installed boundary and services:

```bash
/usr/bin/python3 -I /usr/local/sbin/journeyman-verify-controller-installation
systemctl cat journeyman.service
systemctl status journeyman.service journeyman-web.service
runuser -u journeyman -- test ! -w /opt/journeyman
runuser -u journeyman -- test ! -w /opt/journeyman/venv
runuser -u journeyman -- test ! -w /opt/journeyman/bin/journeyman-service-coordinator
runuser -u journeyman -- test -w /opt/journeyman/environments
runuser -u journeyman -- test -w /var/lib/journeyman/jobs
```

Verify UI login, session signing key status, a harmless test job, inventory
resolution and an environment build on non-prod. Root-operated signing key
rotation must continue to reload the child services. Run the ownership verifier
before administrative root commands that invoke the application directly.

## Boundaries and limitations

- Root controls the application's executable files and primary venv (including
  dependency files). Application administrators must use a privileged deployment
  account for releases and dependency upgrades, not the runtime service user.
- Managed Ansible execution environments, state, SSH configuration and caches
  remain service-account-writable for compatibility. They are explicitly
  excluded from the ownership scan and must never supply privileged Python
  modules or executables.
- The shared controller runtime account still has access to the credential
  keyring and job data. Isolation of service identities/secret access is a
  separate architectural change (JM-03). This does not remediate every possible
  privilege boundary or prove the host was not previously compromised.
