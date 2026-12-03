"""Validation errors of pydantic reach the interface as short texts in the language of knxplain, never as pydantic's own English."""
import pytest
from fastapi.testclient import TestClient
from pydantic import BaseModel, Field, ValidationError, field_validator

from knxplain.i18n import set_language
from knxplain.i18n.validation import error_text, request_errors


class Sample(BaseModel):
    name: str = Field(min_length=1, max_length=5)
    count: int = Field(ge=1, le=3)
    entries: list[int] = Field(min_length=1)

    @field_validator("name")
    @classmethod
    def no_x(cls, value: str) -> str:
        if value == "x":
            raise ValueError("Own text of the validator.")
        return value


def invalid(**values) -> ValidationError:
    with pytest.raises(ValidationError) as caught:
        Sample(**{"name": "ok", "count": 1, "entries": [1], **values})
    return caught.value


def test_each_error_becomes_one_line_with_its_field():
    set_language("en")
    assert error_text(invalid(name="", count=9)) == "Field name: Please enter a value.; Field count: At most 3."


def test_the_text_follows_the_language():
    set_language("de")
    text = error_text(invalid(name="toolong"))
    assert text == "Feld name: Höchstens 5 Zeichen." and "pydantic" not in text and "should" not in text


@pytest.mark.parametrize("values,english", [({"count": 0}, "At least 1."), ({"count": "a"}, "A whole number is expected."),
                                            ({"entries": []}, "At least 1 entry."), ({"name": None}, "A text is expected.")])
def test_common_kinds_have_their_own_text(values, english):
    set_language("en")
    assert error_text(invalid(**values)).endswith(english)


def test_the_own_text_of_a_validator_stays_without_the_prefix_of_pydantic():
    set_language("en")
    assert error_text(invalid(name="x")) == "Field name: Own text of the validator."


def test_any_other_error_keeps_its_text():
    assert error_text(ValueError("Plain text.")) == "Plain text."


def test_a_missing_field_and_an_unknown_kind_have_a_text():
    set_language("en")
    with pytest.raises(ValidationError) as caught:
        Sample(count=1, entries=[1])
    assert error_text(caught.value) == "Field name: This field is required."
    assert request_errors([{"type": "something_new", "loc": ("body", "x"), "msg": "pydantic text"}]) == [
        {"type": "something_new", "loc": ["body", "x"], "msg": "The value is not valid."}]


def test_a_request_body_error_of_the_server_is_translated(tmp_path, model):
    from knxplain.web.app import create_app
    set_language("de")
    with TestClient(create_app(model=model, draft_path=tmp_path / "draft.json", products=[], bus=False)) as client:
        response = client.post("/api/function-groups", json={"main_group": 20, "entries": []}, headers={"Origin": "http://testserver"})
    assert response.status_code == 422
    detail = response.json()["detail"]
    assert isinstance(detail, list) and detail[0]["loc"][-1] == "name" and detail[0]["msg"] == "Diese Angabe fehlt."


def test_an_invalid_model_inside_a_change_is_translated(model):
    from knxplain.projects.editing import EditError
    from knxplain.projects.function_groups import create_group
    set_language("de")
    with pytest.raises(EditError) as refused:
        create_group(model.project_data(), name="", main_group=20, entries=[])
    assert str(refused.value) == "Feld name: Bitte einen Wert angeben."
