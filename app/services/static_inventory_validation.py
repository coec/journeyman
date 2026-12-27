"""Validate static inventory YAML without invoking Ansible or external code."""

import yaml
from yaml.nodes import MappingNode, ScalarNode, SequenceNode


MAX_BYTES = 1024 * 1024
MAX_NODES = 100_000
MAX_DEPTH = 64


class StaticInventoryValidationError(ValueError):
    """A safe, operator-facing validation error."""

    def __init__(self, message, mark=None):
        self.line = mark.line + 1 if mark is not None else None
        self.column = mark.column + 1 if mark is not None else None
        if self.line is not None:
            message += f" (line {self.line}, column {self.column})."
        super().__init__(message)


class _BoundedSafeLoader(yaml.SafeLoader):
    """Limit composition before Python or the YAML parser exhausts its stack."""

    def __init__(self, text):
        super().__init__(text)
        self.depth = 0
        self.node_count = 0

    def compose_node(self, parent, index):
        self.depth += 1
        self.node_count += 1
        try:
            if self.depth > MAX_DEPTH or self.node_count > MAX_NODES:
                raise StaticInventoryValidationError(
                    "Static inventory YAML is too complex",
                    self.peek_event().start_mark,
                )
            return super().compose_node(parent, index)
        finally:
            self.depth -= 1


def _check_graph(loader, root):
    """Bound expanded aliases/merges and reject cycles and duplicate keys."""
    active = set()
    checked_mappings = set()
    count = 0

    def visit(node, depth):
        nonlocal count
        count += 1
        if depth > MAX_DEPTH or count > MAX_NODES or id(node) in active:
            raise StaticInventoryValidationError(
                "Static inventory YAML contains recursive or excessively complex aliases",
                node.start_mark,
            )
        active.add(id(node))
        try:
            if isinstance(node, MappingNode):
                if id(node) not in checked_mappings:
                    checked_mappings.add(id(node))
                    keys = set()
                    for key, _ in node.value:
                        # An explicit key may override a merged key, as YAML permits.
                        if key.tag == "tag:yaml.org,2002:merge":
                            value = ("merge",)
                        elif isinstance(key, ScalarNode):
                            value = loader.construct_object(key)
                        else:
                            raise StaticInventoryValidationError(
                                "Static inventory YAML mapping keys must be scalar",
                                key.start_mark,
                            )
                        if value in keys:
                            raise StaticInventoryValidationError(
                                "Static inventory YAML contains a duplicate mapping key",
                                key.start_mark,
                            )
                        keys.add(value)
                for key, value in node.value:
                    visit(key, depth + 1)
                    visit(value, depth + 1)
            elif isinstance(node, SequenceNode):
                for value in node.value:
                    visit(value, depth + 1)
        finally:
            active.remove(id(node))

    visit(root, 1)


def validate_static_inventory_yaml(content):
    """Check YAML syntax and a mapping root; do not resolve inventory plugins."""
    if not isinstance(content, str) or not content.strip():
        raise StaticInventoryValidationError("Static inventory YAML is required.")
    if len(content) > MAX_BYTES or len(content.encode("utf-8", errors="replace")) > MAX_BYTES:
        raise StaticInventoryValidationError("Static inventory YAML exceeds the 1 MiB limit.")

    loader = None
    try:
        loader = _BoundedSafeLoader(content)
        root = loader.get_single_node()
        if not isinstance(root, MappingNode):
            raise StaticInventoryValidationError(
                "Static inventory YAML must contain an inventory mapping.",
            )
        _check_graph(loader, root)
        parsed = loader.construct_document(root)
        if not isinstance(parsed, dict):
            raise StaticInventoryValidationError(
                "Static inventory YAML must contain an inventory mapping.",
            )
    except yaml.YAMLError as exc:
        # PyYAML's full error includes source excerpts, potentially credentials.
        raise StaticInventoryValidationError(
            "Static inventory YAML is invalid",
            getattr(exc, "problem_mark", None),
        ) from exc
    except StaticInventoryValidationError:
        raise
    except (ValueError, TypeError, OverflowError, RecursionError) as exc:
        raise StaticInventoryValidationError(
            "Static inventory YAML contains an invalid or excessively complex value."
        ) from exc
    finally:
        if loader is not None:
            loader.dispose()
