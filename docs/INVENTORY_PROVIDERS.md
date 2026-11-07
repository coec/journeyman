# Inventory providers

## NetBox

Create a URL / API credential whose base URL is the NetBox server and whose authentication mode is **Token**. Journeyman delegates discovery to the upstream `netbox.netbox.nb_inventory` Ansible inventory plugin and supplies `NETBOX_API` and `NETBOX_TOKEN` through the process environment so the token is not written to the temporary inventory source.

The controller executing inventory refreshes therefore requires the `netbox.netbox` collection (for example `ansible-galaxy collection install netbox.netbox`). Status, tag, site and role remain available as Journeyman query filters. Rich plugin hostvars are enabled by default for interfaces, services, config context, site data and virtual disks; these may be disabled individually when inventory size or NetBox API load warrants it.

Journeyman retains the complete canonical `ansible-inventory --list` result. This makes the upstream plugin's hostvars and groups available to Filtered and Composite Inventories and to Package inputs that consume host-variable data.

Filtered Inventory **Host variable path** fields provide an editable browser-native autocomplete populated from paths observed in the selected source inventory's currently resolved cache. Coverage is shown as `N / total hosts`. The suggestions are advisory: manually entered paths remain valid because compound inventories may be heterogeneous and cached data may not yet contain every legitimate path.

## Red Hat Lightspeed / Insights

Create a URL / API credential using OAuth 2 client credentials. The Inventory reads `/api/inventory/v1/hosts` and supports the Host Inventory API `tags` filter. The system FQDN is preferred as the canonical hostname, with display name used as a fallback. Returned provider data is available beneath `redhat_lightspeed`.

The service account must have permission to read inventory hosts. OAuth access tokens are obtained at refresh time and are not stored in the Journeyman database.


## oVirt / Red Hat Virtualization

The `ovirt` inventory type delegates VM discovery to the upstream
`ovirt.ovirt.ovirt` Ansible inventory plugin. The selected URL / API
credential must use Basic authentication and should point at the Engine API,
for example `https://engine.example.org/ovirt-engine/api`. Journeyman passes
the URL, username, and password through `OVIRT_URL`, `OVIRT_USERNAME`, and
`OVIRT_PASSWORD`; secrets are not written to the temporary inventory source.

The controller executing inventory refreshes requires the `ovirt.ovirt`
collection and `ovirt-engine-sdk-python >= 4.2.4`. Optional query-filter and
hostname-preference settings are passed to the upstream plugin. The complete
`ansible-inventory --list` result is cached, so plugin-provided host variables
and groups remain available to Filtered and Composite Inventories.

## Zabbix provider backend

Journeyman uses its **own Zabbix JSON-RPC client** in
`app/services/zabbix_inventory.py`, called by
`app/services/inventory_resolver.py`. It does **not** delegate discovery to
`community.zabbix.zabbix_inventory`, and the controller does not need the
`community.zabbix` Ansible collection for this provider.

Use a token-based URL / API credential (Bearer or Token authentication), or a
legacy Zabbix token credential. The service calls the Zabbix API over HTTPS,
authenticating with an HTTP Bearer token. A configured host-tag name and value
are required for the host query.

The resolved inventory contains canonical host names from the Zabbix `host`
field, an `ansible_host` host variable, a `zabbix` host-variable namespace,
and groups derived from Zabbix host groups. It does not expose upstream
plugin-specific `zbx_*` variables. The `zabbix` namespace includes:

- `zabbix.hostid`, `visible_name`, `enabled`, `description`, `inventory_mode`,
  `monitored_by`, `proxyid` and `assigned_proxyid`;
- `zabbix.interfaces`, `hostgroups`, `tags`, `tags_by_name`, `inventory` and
  `templates`;
- `zabbix.icmp` containing `configured`, `reachable`, latest item metadata,
  and matching ICMP items. ICMP enrichment is requested using `icmpping` rather
  than retrieving every item;
- `zabbix.network_interfaces` for reconstructed discovered `net.if.*`
  interface details;
- optional `zabbix.selected_items` for configured item-key patterns and
  low-level discovery (LLD) values. This is opt-in to limit API cost.

Inventory refreshes and inspection use this canonical result, which is also
available for Filtered and Composite Inventories and dynamic Package inputs.
The upstream Zabbix host identity is retained even where an interface prefers
an IP address; connection/interface details remain available in hostvars.

For an end-to-end example of selected items populating Package inputs, see
[Dynamic Package inputs](DYNAMIC_PACKAGE_INPUTS.md).
