import json
import subprocess
import xml.etree.ElementTree as ElementTree

import pytest

from cad_quote.engine.preview import sandbox
from cad_quote.engine.preview.bom import get_bom_preview, get_drawing_summary
from cad_quote.engine.preview.checks import PreviewError, PreviewLimitError, get_safe_message
from cad_quote.engine.preview.dxf_svg import dxf_to_svg
from cad_quote.engine.preview.pdf_png import get_pdf_page_count, pdf_page_to_png
from cad_quote.engine.preview.step_mesh import step_to_mesh


def completed(returncode: int, stdout: bytes = b"") -> subprocess.CompletedProcess:
	return subprocess.CompletedProcess([], returncode, stdout, b"")


def test_public_functions_run_in_the_sandbox(pdf_path, step_path, dxf_path):
	assert ElementTree.fromstring(dxf_to_svg(dxf_path("031"))).get("viewBox") == "0 0 1000000 944444"
	assert len(step_to_mesh(step_path("041"))["solids"]) == 4
	assert pdf_page_to_png(pdf_path("031"), 1, 0.5)[:4] == b"\x89PNG"
	assert get_pdf_page_count(pdf_path("041")) == 5
	assert len(get_bom_preview(pdf_path("041"), step_path("041"))["rows"]) == 4


def test_drawing_summary_has_pages_and_matched_bom(pdf_path, step_path):
	summary = get_drawing_summary(pdf_path("031"), step_path("031"))
	assert summary["pages"] == 4
	assert summary["error"] is None
	assert sorted(row["solid_index"] for row in summary["bom"]["rows"]) == [0, 1, 2]


def test_content_errors_come_back_without_the_directory(tmp_path):
	path = tmp_path / "broken.dxf"
	path.write_text("0\nSECTION\n2\nNOPE\n")
	with pytest.raises(PreviewError, match=r"broken\.dxf") as raised:
		dxf_to_svg(path)
	assert not isinstance(raised.value, PreviewLimitError)
	assert str(tmp_path) not in str(raised.value)


def test_a_slow_child_is_killed_at_the_wall_timeout(step_path):
	with pytest.raises(PreviewLimitError, match=r"longer than 0\.01 s and was stopped"):
		sandbox.run_in_sandbox("step_mesh", step_path("031"), timeout=0.01)


@pytest.mark.parametrize("signal_number", [9, 24])
def test_a_child_killed_by_a_cpu_or_memory_limit_is_a_limit_error(tmp_path, signal_number):
	with pytest.raises(PreviewLimitError, match="ran out of time or memory"):
		sandbox.read_child_output(tmp_path / "part.step", completed(-signal_number))


def test_a_child_that_dies_without_output_is_a_limit_error(tmp_path):
	with pytest.raises(PreviewLimitError, match="stopped unexpectedly"):
		sandbox.read_child_output(tmp_path / "part.step", completed(1, b"Traceback"))


def test_a_limit_reported_by_the_child_stays_a_limit_error(tmp_path):
	payload = json.dumps({"error": f"{tmp_path}/part.step: out of memory", "is_limit": True}).encode()
	with pytest.raises(PreviewLimitError, match=r"^part\.step: out of memory$"):
		sandbox.read_child_output(tmp_path / "part.step", completed(0, payload))


def test_oversized_output_is_refused(tmp_path, monkeypatch):
	monkeypatch.setattr(sandbox, "MAX_OUTPUT_BYTES", 10)
	with pytest.raises(PreviewError, match="too large to send"):
		sandbox.read_child_output(tmp_path / "a.dxf", completed(0, b'{"result": "0123456789"}'))


def test_safe_message_drops_the_directory(tmp_path):
	path = tmp_path / "files" / "part.dxf"
	message = f"cannot open {path} in {path.parent}"
	assert get_safe_message(message, path) == "cannot open part.dxf in "
