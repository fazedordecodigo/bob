from __future__ import annotations

import yaml
from yaml.composer import ComposerError
from yaml.constructor import ConstructorError

_MERGE_TAG = "tag:yaml.org,2002:merge"


class _UniqueKeyLoader(yaml.SafeLoader):
    def compose_mapping_node(self, anchor: str | None) -> yaml.MappingNode:
        # Checked at compose time, before SafeConstructor.flatten_mapping merges << entries.
        node = super().compose_mapping_node(anchor)
        own = [
            key
            for key, _value in node.value
            if isinstance(key, yaml.ScalarNode) and key.tag != _MERGE_TAG
        ]
        identities = [(key.tag, key.value) for key in own]
        repeated = [
            key
            for index, key in enumerate(own)
            if (key.tag, key.value) in identities[:index]
        ]
        if repeated:
            key = repeated[0]
            line = key.start_mark.line + 1
            raise ComposerError(problem=f"found duplicate key {key.value!r} on line {line}")
        return node

    def flatten_mapping(self, node: yaml.MappingNode) -> None:
        direct = []
        sources = []
        for key, value in node.value:
            if key.tag == _MERGE_TAG:
                sources.extend(reversed(_merge_sources(value, node)))
            else:
                direct.append((key, value))
        node.value = direct
        super().flatten_mapping(node)
        if not sources:
            return

        # Visit higher-priority pairs first and keep each alias key node once.
        inherited: dict[yaml.Node, yaml.Node] = {}
        for source in reversed(sources):
            self.flatten_mapping(source)
            for key, value in reversed(source.value):
                inherited.setdefault(key, value)
        node.value = list(reversed(inherited.items())) + node.value


def _merge_sources(value: yaml.Node, owner: yaml.MappingNode) -> list[yaml.MappingNode]:
    if isinstance(value, yaml.MappingNode):
        return [value]
    if isinstance(value, yaml.SequenceNode):
        sources = []
        for source in value.value:
            if not isinstance(source, yaml.MappingNode):
                raise ConstructorError(
                    "while constructing a mapping",
                    owner.start_mark,
                    f"expected a mapping for merging, but found {source.id}",
                    source.start_mark,
                )
            sources.append(source)
        return sources
    raise ConstructorError(
        "while constructing a mapping",
        owner.start_mark,
        f"expected a mapping or list of mappings for merging, but found {value.id}",
        value.start_mark,
    )


def parse_yaml(text: str) -> object:
    return yaml.load(text, Loader=_UniqueKeyLoader)
