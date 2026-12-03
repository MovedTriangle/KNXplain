from knxplain.projects.changes import CreateGroupAddress, LinkObject
from knxplain.projects.model import ProjectModel, clean_text, dpt_label


def test_group_address_roles_and_groups(model: ProjectModel) -> None:
    ga = model.group_addresses["1/1/1"]
    assert (ga.main_group, ga.middle_group, ga.dpt) == ("Licht", "EG", "1.001")
    assert [p.device for p in ga.senders] == ["d956304dff2b56398d1da7d0929d43d1"]
    assert {p.device for p in ga.receivers} == {"2917dbd20f7b5633ba519ca8077600e1", "d956304dff2b56398d1da7d0929d43d1"}


def test_unknown_groups_fall_back_to_numbers(model: ProjectModel) -> None:
    ga = model.group_addresses["9/9/9"]
    assert (ga.main_group, ga.middle_group, ga.dpt, ga.participants) == ("9", "9/9", None, ())


def test_reactions_exclude_the_sender(model: ProjectModel) -> None:
    assert [r["device"] for r in model.reactions("1/1/1", exclude_device="d956304dff2b56398d1da7d0929d43d1")] == ["2917dbd20f7b5633ba519ca8077600e1"]
    assert model.reactions("0/0/0") == []


def test_device_detail_has_location_and_objects(model: ProjectModel) -> None:
    detail = model.device_detail("d956304dff2b56398d1da7d0929d43d1")
    assert detail["location"] == ["EG", "Küche"]
    assert detail["objects"][0]["group_addresses"] == ["1/1/1"]
    assert detail["objects"][0]["id"] == "d956304dff2b56398d1da7d0929d43d1/O-1"
    assert model.device_detail("8f295d1f5a00525082df5569a1486015") is None


def test_object_info_label_and_location(model: ProjectModel) -> None:
    obj = model.objects["2917dbd20f7b5633ba519ca8077600e1/O-1"]
    assert obj.label == "Channel – Switch (Objekt 1)"
    assert obj.location == ("EG", "Küche")
    assert obj.dpts == ("1.001",)


def test_tree_nests_spaces(model: ProjectModel) -> None:
    room = model.tree[0]["spaces"][0]["spaces"][0]
    assert room["name"] == "Küche" and room["devices"] == ["2917dbd20f7b5633ba519ca8077600e1", "d956304dff2b56398d1da7d0929d43d1"]


def test_dpt_mapping_skips_untyped(model: ProjectModel) -> None:
    assert model.dpt_mapping == {"1/1/1": {"main": 1, "sub": 1}, "1/1/7": {"main": 1, "sub": 1}}


def test_group_range_options(model: ProjectModel) -> None:
    assert {"key": "1/1", "label": "Licht › EG (1/1)"} in model.group_range_options()


def test_with_changes_returns_new_model_and_keeps_base(model: ProjectModel) -> None:
    changed = model.with_changes(
        [CreateGroupAddress("1/1/8", "Neu", {"main": 1, "sub": 1}), LinkObject("d956304dff2b56398d1da7d0929d43d1/O-2", "1/1/8")]
    )
    assert changed.objects["d956304dff2b56398d1da7d0929d43d1/O-2"].group_addresses == ("1/1/8",)
    assert [p.device for p in changed.group_addresses["1/1/8"].participants] == ["d956304dff2b56398d1da7d0929d43d1"]
    assert "1/1/8" not in model.group_addresses
    assert model.objects["d956304dff2b56398d1da7d0929d43d1/O-2"].group_addresses == ()


def test_project_application_version_is_read_from_the_application_id() -> None:
    from conftest import RAW
    import copy

    raw = copy.deepcopy(RAW)
    raw["devices"]["2917dbd20f7b5633ba519ca8077600e1"]["application"] = "M-0083_A-0137-20-7EB2"
    raw["devices"]["d956304dff2b56398d1da7d0929d43d1"]["application"] = "M-0008_A-20CD-11-67E4-O000A"
    raw["devices"]["f326daf25752541495052ba23403cbc4"] = {**raw["devices"]["d956304dff2b56398d1da7d0929d43d1"], "application": "garbage"}
    raw['devices']['f326daf25752541495052ba23403cbc4'].update(device_id='f326daf25752541495052ba23403cbc4', individual_address='1.1.3', profile_name='acme_fixture_f326daf25752541495052ba23403cbc4', communication_object_ids=[])
    model = ProjectModel(raw)
    assert model.project_application_version("2917dbd20f7b5633ba519ca8077600e1") == (311, 32)
    assert model.project_application_version("d956304dff2b56398d1da7d0929d43d1") == (0x20CD, 0x11)
    assert model.project_application_version("f326daf25752541495052ba23403cbc4") is None and model.project_application_version("8f295d1f5a00525082df5569a1486015") is None


def test_has_device_knows_the_devices_of_the_project(model: ProjectModel) -> None:
    assert model.has_device("2917dbd20f7b5633ba519ca8077600e1") and not model.has_device("8f295d1f5a00525082df5569a1486015")


def test_dpt_label() -> None:
    assert dpt_label({"main": 9, "sub": 1}) == "9.001"
    assert dpt_label({"main": 5, "sub": None}) == "5"
    assert dpt_label(None) is None


def test_clean_text() -> None:
    assert clean_text("Channel {{ChNo}}: ") == "Channel"
    assert clean_text("") == ""
