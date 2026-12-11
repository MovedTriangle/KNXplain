import json
import subprocess
import sys
from pathlib import Path

import pytest

pytestmark = pytest.mark.research  # offline review tool, run with -m research

ROOT = Path(__file__).resolve().parents[2]
SOURCE = ROOT / "src/knxplain/devices/data/datapoint_types.pdf"
SCRIPT = ROOT / "scripts/offline/review_datapoint_pdf.py"


@pytest.fixture(scope="module")
def inventory(tmp_path_factory):
    pytest.importorskip("pymupdf")
    pytest.importorskip("pdfplumber")
    output = tmp_path_factory.mktemp("review") / "bundle"
    run = subprocess.run([sys.executable, str(SCRIPT), "--source", str(SOURCE), "--output", str(output)],
                         capture_output=True, text=True, timeout=900)
    assert run.returncode == 0, run.stderr[-2000:]
    return {entry["id"]: entry for entry in json.loads((output / "inventory.json").read_text())["entries"]}


def test_every_overview_entry_has_a_definition_table_row(inventory):
    assert len(inventory) == 453
    assert [key for key, entry in inventory.items() if not entry["definitions"]] == []


def test_definition_rows_keep_the_name_with_its_identifier(inventory):
    switch = inventory["1.001"]["definitions"][0]["cells"]
    count = inventory["8.001"]["definitions"][0]["cells"]
    assert switch[0] == "1.001" and any("DPT" in (cell or "") and "Switch" in cell for cell in switch[1:])
    assert count[0] == "8.001" and any("DPT" in (cell or "") and "Count" in cell for cell in count[1:])
