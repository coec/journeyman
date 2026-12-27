"""The static inventory editor validates unsaved text without execution."""

import json

import pytest

from app import db
from app.models import Inventory
from app.services.static_inventory_validation import (
    MAX_BYTES,
    StaticInventoryValidationError,
    validate_static_inventory_yaml,
)

ADMIN = {"X-Test-Username": "admin"}
URL = "/inventories/validate-yaml"
VALID = """---
all:
  children:
    linux:
      hosts:
        ben01:
          vars:
            enabled: true
            items: [one, two]
        ben02:
      vars:
        ansible_user: automation
"""


@pytest.mark.parametrize("content", [VALID, "all: {}", "all:\n  hosts:\n    ben01:", """
all:
  vars: &defaults
    port: 22
  hosts:
    ben01:
      <<: *defaults
      port: 2222
""", "\n  all:\n    hosts:\n      host1:\n"])
def test_valid_static_inventory_yaml(content):
    validate_static_inventory_yaml(content)


@pytest.mark.security
@pytest.mark.parametrize("content", [
    "", "  ", "[]", "hello", "all: [", "all: {}\n---\nall: {}",
    "all:\n  hosts:\n    ben01: {}\n    ben01: {}",
    "all: !!python/object/apply:os.system ['do not execute']",
    "all: &cycle [*cycle]",
    "all: " + "[" * 70 + "0" + "]" * 70,
    "all: " + "a" * MAX_BYTES,
    "all: {date: 2026-99-99}",
])
def test_invalid_static_inventory_yaml(content):
    with pytest.raises(StaticInventoryValidationError):
        validate_static_inventory_yaml(content)


def test_alias_expansion_limited():
    content = "all:\n  vars:\n    a: &a [1, 2, 3, 4, 5, 6, 7, 8, 9, 10]\n"
    previous = "a"
    for name in "bcdef":
        content += f"    {name}: &{name} [" + ", ".join(["*" + previous] * 10) + "]\n"
        previous = name
    with pytest.raises(StaticInventoryValidationError, match="complex"):
        validate_static_inventory_yaml(content)


def test_error_has_location_and_does_not_echo_yaml():
    with pytest.raises(StaticInventoryValidationError) as error:
        validate_static_inventory_yaml("all:\n  secret: [sensitive-value\n")
    assert error.value.line == 3
    assert error.value.column == 1
    assert "sensitive-value" not in str(error.value)


def test_validate_endpoint_checks_unsaved_input(client, app):
    with app.app_context():
        before = Inventory.query.count()
    result = client.post(URL, data={"static_content": VALID}, headers=ADMIN)
    assert result.status_code == 200
    assert result.json == {"valid": True}
    with app.app_context():
        assert Inventory.query.count() == before


@pytest.mark.security
def test_endpoint_returns_safe_location_and_requires_resource_admin(client):
    result = client.post(URL, data={"static_content": "all: [sensitive-value"}, headers=ADMIN)
    assert result.status_code == 422
    assert result.json["valid"] is False
    assert result.json["line"] == 1
    assert "sensitive-value" not in result.get_data(as_text=True)
    assert client.post(URL, data={"static_content": VALID}, headers={"X-Test-Username": "alice"}).status_code == 403
    assert client.get(URL, headers=ADMIN).status_code == 405


@pytest.mark.security
def test_validation_requires_csrf(app, client):
    from tests.test_csrf import extract_csrf_token

    app.config["WTF_CSRF_ENABLED"] = True
    assert client.post(URL, data={"static_content": VALID}, headers=ADMIN).status_code == 400
    form = client.get("/inventories/new", headers=ADMIN)
    assert form.status_code == 200
    token = extract_csrf_token(form)
    assert client.post(URL, data={"static_content": VALID, "csrf_token": token}, headers=ADMIN).status_code == 200


def test_create_and_edit_share_validation(client, app):
    form = client.get("/inventories/new", headers=ADMIN)
    assert b'id="validate-inventory-yaml"' in form.data
    fields = {"name": "validation-test", "inventory_type": "static", "enabled": "on"}
    invalid = client.post("/inventories/new", data={**fields, "static_content": "all: ["}, headers=ADMIN)
    assert b"Static inventory YAML is invalid" in invalid.data
    with app.app_context():
        assert Inventory.query.filter_by(name=fields["name"]).first() is None

    created = client.post("/inventories/new", data={**fields, "static_content": VALID}, headers=ADMIN)
    assert created.status_code == 302
    with app.app_context():
        inventory = Inventory.query.filter_by(name=fields["name"]).one()
        inventory_id = inventory.id
        prior_config = json.loads(inventory.config_json)
    edit_url = f"/inventories/{inventory_id}/edit"
    assert b'id="validate-inventory-yaml"' in client.get(edit_url, headers=ADMIN).data
    invalid = client.post(edit_url, data={**fields, "static_content": "all: ["}, headers=ADMIN)
    assert b"Static inventory YAML is invalid" in invalid.data
    with app.app_context():
        assert json.loads(db.session.get(Inventory, inventory_id).config_json) == prior_config


def test_api_configuration_shares_validation(app):
    from app.services.inventory_configuration import InventoryConfigurationError, _normalise
    with app.app_context():
        with pytest.raises(InventoryConfigurationError, match="duplicate"):
            _normalise(None, {"name": "static", "inventory_type": "static",
                              "content": "all: {}\nall: {}"})
