from tests.engine import golden


def test_dependencies_and_fixtures(fixtures_dir, pdf_path, step_path, dxf_path):
	import ezdxf
	import OCP
	import pdfplumber

	for assembly in ("031", "041"):
		assert pdf_path(assembly).exists()
		assert step_path(assembly).exists()
		assert dxf_path(assembly).exists()
	assert (fixtures_dir / "costing.xlsx").exists()
	assert golden.PARTS["040-003"].part_cost == 466.25
