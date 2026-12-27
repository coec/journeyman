import json
import shutil

import pytest

from app import db
from app.services import static_inventory
from app.models import Inventory
from app.services.inventory_cache import (
    delete_inventory_cache,
    inventory_host_count,
)
from app.services.inventory_resolver import (
    resolve_inventory,
)


@pytest.fixture(autouse=True)
def static_inventory_command(monkeypatch):
    """Use the installed Ansible executable, including test virtualenvs."""
    command = shutil.which("ansible-inventory")
    if command:
        monkeypatch.setattr(static_inventory, "ANSIBLE_INVENTORY_COMMAND", command)


STATIC_CONTENT = """---
all:
  hosts:
    localhost:
      ansible_connection: local
"""


def test_static_inventory_resolves_without_refresh(app):
    with app.app_context():
        inventory = Inventory(
            name="inv-localhost",
            inventory_type="static",
            enabled=True,
            config_json=json.dumps(
                {
                    "content": STATIC_CONTENT,
                }
            ),
            status="never_synced",
        )
        db.session.add(inventory)
        db.session.commit()

        delete_inventory_cache(inventory)

        resolved = resolve_inventory(inventory)

        assert "localhost" in resolved["_meta"]["hostvars"]
        assert (
            resolved["_meta"]["hostvars"]["localhost"][
                "ansible_connection"
            ]
            == "local"
        )


def test_static_inventory_edit_is_immediately_visible_without_refresh(
    app,
):
    with app.app_context():
        inventory = Inventory(
            name="editable-static",
            inventory_type="static",
            enabled=True,
            config_json=json.dumps(
                {
                    "content": STATIC_CONTENT,
                }
            ),
            status="never_synced",
        )
        db.session.add(inventory)
        db.session.commit()

        delete_inventory_cache(inventory)

        inventory.config_json = json.dumps(
            {
                "content": """---
all:
  hosts:
    newhost:
      ansible_host: 192.0.2.10
""",
            }
        )
        db.session.commit()

        resolved = resolve_inventory(inventory)

        assert "newhost" in resolved["_meta"]["hostvars"]
        assert (
            resolved["_meta"]["hostvars"]["newhost"]["ansible_host"]
            == "192.0.2.10"
        )


def test_static_inventory_flattens_host_vars_mapping(app):
    with app.app_context():
        inventory = Inventory(
            name="nested-host-vars",
            inventory_type="static",
            enabled=True,
            config_json=json.dumps(
                {
                    "content": """---
all:
  hosts:
    kunmon02:
      vars:
        journeyman_runner: kunrun01
        foo: bar
        test: true
        mylist:
          - item1
          - item2
""",
                }
            ),
            status="never_synced",
        )
        db.session.add(inventory)
        db.session.commit()

        delete_inventory_cache(inventory)

        resolved = resolve_inventory(inventory)
        hostvars = resolved["_meta"]["hostvars"]["kunmon02"]

        assert hostvars["journeyman_runner"] == "kunrun01"
        assert hostvars["foo"] == "bar"
        assert hostvars["test"] is True
        assert hostvars["mylist"] == ["item1", "item2"]
        assert "vars" not in hostvars


def test_static_inventory_direct_host_var_wins_over_nested_vars(app):
    with app.app_context():
        inventory = Inventory(
            name="host-var-precedence",
            inventory_type="static",
            enabled=True,
            config_json=json.dumps(
                {
                    "content": """---
all:
  hosts:
    kunmon02:
      journeyman_runner: kunrun02
      vars:
        journeyman_runner: kunrun01
""",
                }
            ),
            status="never_synced",
        )
        db.session.add(inventory)
        db.session.commit()

        delete_inventory_cache(inventory)

        resolved = resolve_inventory(inventory)
        hostvars = resolved["_meta"]["hostvars"]["kunmon02"]

        assert hostvars["journeyman_runner"] == "kunrun02"
        assert "vars" not in hostvars


def test_static_inventory_includes_hosts_without_variables(app):
    """Ansible omits variable-free hosts from its JSON hostvars mapping."""
    content = """all:
  hosts:
       bensrv19:
       bensrv18:
"""
    with app.app_context():
        inventory = Inventory(
            name="variable-free-static",
            inventory_type="static",
            enabled=True,
            config_json=json.dumps({"content": content}),
            status="never_synced",
        )
        db.session.add(inventory)
        db.session.commit()
        resolved = resolve_inventory(inventory)

        assert resolved["_meta"]["hostvars"] == {
            "bensrv19": {},
            "bensrv18": {},
        }
        assert inventory_host_count(resolved) == 2


def test_static_inventory_preserves_group_membership_and_existing_variables():
    resolved = static_inventory.resolve_static_inventory(content="""all:
  children:
    group_a:
      hosts:
        host_a:
        host_b:
          ansible_host: 192.0.2.10
    group_b:
      hosts:
        host_a:
        host_c: {}
""")
    assert resolved["_meta"]["hostvars"] == {
        "host_a": {},
        "host_b": {"ansible_host": "192.0.2.10"},
        "host_c": {},
    }
    assert set(resolved["group_a"]["hosts"]) == {"host_a", "host_b"}
    assert set(resolved["group_b"]["hosts"]) == {"host_a", "host_c"}


def test_empty_static_inventory_does_not_invent_implicit_localhost():
    resolved = static_inventory.resolve_static_inventory(content="all: {}")
    assert resolved["_meta"]["hostvars"] == {}
