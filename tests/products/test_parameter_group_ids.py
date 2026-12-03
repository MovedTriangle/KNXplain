"""Every parameter knows the ids of the channel and blocks it stands in (spec 2026-11-30-i18n-design, step 1): the API keys its tree
by them, the text is only shown. The ids follow exactly the steps of the text path."""
from xml.etree import ElementTree

from application_fixtures import A as MA, app_from
from cross_cutting.test_application import MODULE_DEFS
from cross_cutting.test_configuration import ENABLE, LIMIT, XML

from knxplain.products.application import Application
from knxplain.products.parameters import describe_parameters


def rows(xml: str, values: dict | None = None) -> dict:
    return {row["id"]: row for row in describe_parameters(Application(ElementTree.fromstring(xml)), values)}


def test_a_channel_with_an_id_gives_its_id() -> None:
    row = rows(XML.replace('<Channel Text="Kanal A">', '<Channel Id="CH-1" Text="Kanal A">'))[ENABLE]
    assert (row["group"], row["group_ids"], row["group_labels"]) == ("Kanal A", ["CH-1"], ["Kanal A"])


def test_a_node_without_an_id_gets_its_position_in_the_document() -> None:
    [key] = rows(XML)[ENABLE]["group_ids"]
    assert key.startswith("pos:general/") and key == rows(XML, {ENABLE: "1"})[ENABLE]["group_ids"][0]  # values do not move it


def test_nodes_without_an_id_in_two_branches_stay_apart() -> None:
    first = f'<choose ParamRefId="{ENABLE}"><when test="0"><Channel Text="Eins"><ParameterRefRef RefId="{ENABLE}"/></Channel></when></choose>'
    second = f'<choose ParamRefId="{ENABLE}"><when test="0"><Channel Text="Zwei"><ParameterRefRef RefId="{LIMIT}"/></Channel></when></choose>'
    dynamic = XML[XML.index("<Dynamic>"):XML.index("</Dynamic>") + len("</Dynamic>")]
    found = rows(XML.replace(dynamic, f"<Dynamic>{first}{second}</Dynamic>"))
    assert found[ENABLE]["group_ids"] != found[LIMIT]["group_ids"]


def test_two_blocks_with_the_same_text_stay_apart() -> None:
    blocks = (f'<ParameterBlock Id="PB-1" Text="Zeiten"><ParameterRefRef RefId="{ENABLE}"/></ParameterBlock>'
              f'<ParameterBlock Id="PB-2" Text="Zeiten"><ParameterRefRef RefId="{LIMIT}"/></ParameterBlock>')
    dynamic = XML[XML.index("<Dynamic>"):XML.index("</Dynamic>") + len("</Dynamic>")]
    found = rows(XML.replace(dynamic, f"<Dynamic>{blocks}</Dynamic>"))
    assert found[ENABLE]["group"] == found[LIMIT]["group"] == "Zeiten"
    assert (found[ENABLE]["group_ids"], found[LIMIT]["group_ids"]) == (["PB-1"], ["PB-2"])


def test_a_block_with_the_parent_text_adds_no_step() -> None:
    xml = XML.replace('<Channel Text="Kanal A">', '<Channel Id="CH-1" Text="Kanal A"><ParameterBlock Id="PB-1" Text="Kanal A">')
    xml = xml.replace("</Channel>", "</ParameterBlock></Channel>")
    row = rows(xml)[ENABLE]
    assert (row["group"], row["group_ids"]) == ("Kanal A", ["CH-1"])


def test_module_instances_have_their_own_ids() -> None:
    block = f'<ParameterBlock Id="{MA}_MD-1_PB-1" Text="Kanal"><ParameterRefRef RefId="{MA}_MD-1_P-1_R-1"/></ParameterBlock>'
    defs = MODULE_DEFS.replace("<Dynamic>", f"<Dynamic>{block}")
    modules = "".join(f'<Module Id="{MA}_MD-1_M-{n}" RefId="{MA}_MD-1" Name="Ch"><NumericArg RefId="{MA}_MD-1_A-1" Value="{base}"/></Module>'
                      for n, base in ((1, 12), (4, 24)))
    found = {row["id"]: row for row in describe_parameters(app_from(modules, module_defs=defs))}
    first, second = found[f"{MA}_MD-1_M-1_MI-1_P-1_R-1"], found[f"{MA}_MD-1_M-4_MI-1_P-1_R-1"]
    assert first["group"] == second["group"] == "Ch › Kanal"
    assert first["group_ids"] == [f"{MA}_MD-1_M-1", f"{MA}_MD-1_M-1_MI-1_PB-1"]
    assert second["group_ids"] == [f"{MA}_MD-1_M-4", f"{MA}_MD-1_M-4_MI-1_PB-1"]
