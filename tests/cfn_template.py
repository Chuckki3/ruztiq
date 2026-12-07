"""
Minimal CloudFormation template reader for tests.

Loads infrastructure/template.yaml keeping short-form intrinsic tags
(!Ref, !Sub, !If, ...) and resolves the subset this template uses for
physical names and flags: parameters, Conditions built from !Equals/!Not/!And/!Or,
!Ref to parameters and pseudo parameters, !Sub with ${Name} references,
and !If. Anything else (e.g. !GetAtt) is returned unresolved.
"""

import re
from dataclasses import dataclass
from pathlib import Path

import yaml

TEMPLATE_PATH = Path(__file__).resolve().parents[1] / "infrastructure" / "template.yaml"


@dataclass(frozen=True)
class Intrinsic:
    tag: str
    value: object


class _Loader(yaml.SafeLoader):
    pass


def _construct(loader, suffix, node):
    if isinstance(node, yaml.ScalarNode):
        value = loader.construct_scalar(node)
    elif isinstance(node, yaml.SequenceNode):
        value = loader.construct_sequence(node, deep=True)
    else:
        value = loader.construct_mapping(node, deep=True)
    return Intrinsic(suffix, value)


_Loader.add_multi_constructor("!", _construct)


def load_template(text=None):
    return yaml.load(text if text is not None else TEMPLATE_PATH.read_text(), Loader=_Loader)


class Resolver:
    def __init__(self, template, parameters=None, stack_name="test-stack", region="eu-west-1"):
        self.template = template
        self.values = {
            name: spec.get("Default")
            for name, spec in (template.get("Parameters") or {}).items()
        }
        self.values.update(parameters or {})
        self.values.update({"AWS::StackName": stack_name, "AWS::Region": region})
        # Evaluated in order, so a condition may refer to an earlier one.
        self.conditions = {}
        for name, expression in (template.get("Conditions") or {}).items():
            self.conditions[name] = bool(self.resolve(expression))

    def resolve(self, value):
        if isinstance(value, Intrinsic):
            if value.tag == "Ref" and value.value in self.values:
                return self.values[value.value]
            if value.tag == "Sub" and isinstance(value.value, str):
                def substitute(match):
                    name = match.group(1)
                    if name not in self.values:
                        return match.group(0)
                    return str(self.values[name])

                return re.sub(r"\$\{([^}]+)\}", substitute, value.value)
            if value.tag == "Equals":
                left, right = (self.resolve(item) for item in value.value)
                return left == right
            if value.tag == "Not":
                (inner,) = value.value
                return not self.resolve(inner)
            if value.tag == "And":
                return all(self.resolve(item) for item in value.value)
            if value.tag == "Or":
                return any(self.resolve(item) for item in value.value)
            if value.tag == "Condition":
                return self.conditions[value.value]
            if value.tag == "If":
                condition, if_true, if_false = value.value
                return self.resolve(if_true if self.conditions[condition] else if_false)
            return value
        if isinstance(value, dict):
            return {key: self.resolve(item) for key, item in value.items()}
        if isinstance(value, list):
            return [self.resolve(item) for item in value]
        return value

    def resources(self, resource_type=None):
        for logical_id, resource in self.template["Resources"].items():
            if resource_type is None or resource.get("Type") == resource_type:
                yield logical_id, self.resolve(resource.get("Properties") or {})

    def table_definitions(self):
        for _, properties in self.resources("AWS::DynamoDB::Table"):
            yield {
                "TableName": properties["TableName"],
                "AttributeDefinitions": properties["AttributeDefinitions"],
                "KeySchema": properties["KeySchema"],
                "BillingMode": "PAY_PER_REQUEST",
            }
