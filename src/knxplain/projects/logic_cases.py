"""Test cases of the logic simulation, stored in the optional project field `test_cases`.

A case says: when this object sends this value, these objects react with these values. Objects are referenced by their permanent
object id and are not checked against the project here: a case whose object is gone stays stored and deviates when it runs, with the
reason (see `simulation.logic.run_test_case`). See docs/developer/projects/project-format.md.
"""
from __future__ import annotations

import copy
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from knxplain.i18n import t
from knxplain.projects.editing import EditError, NotFound

HEX = r"^[0-9a-f]{32}$"
MAX_CASES, MAX_NAME, MAX_EXPECT, MAX_VALUE, MAX_OBJECT_ID = 200, 80, 50, 40, 200


class _Record(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class Stimulus(_Record):
    sender_object_id: str = Field(min_length=1, max_length=MAX_OBJECT_ID)
    value: str = Field(min_length=1, max_length=MAX_VALUE)


class Expectation(_Record):
    object_id: str = Field(min_length=1, max_length=MAX_OBJECT_ID)
    value: str = Field(min_length=1, max_length=MAX_VALUE)


class LogicCase(_Record):
    id: str = Field(pattern=HEX)
    name: str = Field(min_length=1, max_length=MAX_NAME)
    stimulus: Stimulus
    expect: list[Expectation] = Field(min_length=1, max_length=MAX_EXPECT)


def validate_test_cases(raw: dict) -> None:
    configured = raw.get("test_cases")
    if configured is None:
        return
    if not isinstance(configured, dict) or len(configured) > MAX_CASES:
        raise ValueError(t("Test cases must be saved as a separate project definition (at most {count}).", count=MAX_CASES))
    for key, value in configured.items():
        if LogicCase.model_validate(value).id != key:
            raise ValueError(t("Test cases are saved under their id."))


def case_list(raw: dict) -> list[dict[str, Any]]:
    """The stored cases sorted by name (then id). A project without the field has none."""
    return sorted(copy.deepcopy(list((raw.get("test_cases") or {}).values())), key=lambda case: (case["name"].casefold(), case["id"]))


def _invalid_field(invalid: ValidationError) -> str:
    error = invalid.errors()[0]
    return t("Invalid value in the test case ({field}).", field=".".join(str(part) for part in error["loc"]))


def put_case(raw: dict, case_id: str, *, name: str, stimulus: dict, expect: list[dict]) -> tuple[dict, list[str], dict]:
    """Creates or replaces one case. EditError for an invalid case or too many cases."""
    try:
        case = LogicCase.model_validate({"id": case_id, "name": " ".join(str(name).split()), "stimulus": stimulus, "expect": expect}).model_dump()
    except ValidationError as invalid:
        raise EditError(_invalid_field(invalid)) from invalid
    cases = copy.deepcopy(raw.get("test_cases") or {})
    if case_id not in cases and len(cases) >= MAX_CASES:
        raise EditError(t("At most {count} test cases are possible.", count=MAX_CASES))
    existed = case_id in cases
    cases[case_id] = case
    result = copy.deepcopy(raw)
    result["test_cases"] = cases
    message = t("Test case “{name}” saved", name=case["name"]) if existed else t("Test case “{name}” created", name=case["name"])
    return result, [message], case


def delete_case(raw: dict, case_id: str) -> tuple[dict, list[str]]:
    cases = copy.deepcopy(raw.get("test_cases") or {})
    if case_id not in cases:
        raise NotFound(t("Test case not found."))
    name = cases.pop(case_id)["name"]
    result = copy.deepcopy(raw)
    if cases:
        result["test_cases"] = cases
    else:
        result.pop("test_cases", None)  # a project without cases keeps its file as it was
    return result, [t("Test case “{name}” removed", name=name)]
