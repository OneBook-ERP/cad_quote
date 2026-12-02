import importlib
import json
import os
import resource
import signal
import subprocess
import sys
import tempfile
from pathlib import Path

from cad_quote.engine.preview.checks import MEGABYTE, PreviewError, PreviewLimitError, get_safe_message

APP_ROOT = str(Path(__file__).resolve().parents[3])
# -I drops the working directory and PYTHONPATH from sys.path; the app root is put back explicitly.
BOOTSTRAP = "import sys; sys.path.insert(0, sys.argv[1]); from cad_quote.engine.preview.sandbox import main; main(sys.argv[1:])"
TIMEOUT_SECONDS = 25.0
MAX_OUTPUT_BYTES = 64 * MEGABYTE
MEMORY_BYTES = 3 * 1024 * MEGABYTE
CPU_SECONDS = 20
FILE_BYTES = 1 * MEGABYTE
OPEN_FILES = 256
LIMIT_SIGNALS = {signal.SIGKILL, signal.SIGXCPU, signal.SIGSEGV, signal.SIGBUS, signal.SIGABRT}


def run_in_sandbox(operation: str, path: Path, arguments: dict | None = None, timeout: float = TIMEOUT_SECONDS):
	"""Run one preview operation on an untrusted file in a resource-limited child process.

	The child starts isolated (-I -B), in an empty temporary directory, with a minimal environment;
	errors come back with the file's basename only.
	"""
	path = Path(path).resolve()
	command = [sys.executable, "-I", "-B", "-c", BOOTSTRAP, APP_ROOT, operation, str(path), json.dumps(arguments or {})]
	with tempfile.TemporaryDirectory(prefix="cad_quote_preview_") as workdir:
		environment = {"PATH": os.defpath, "HOME": workdir, "TMPDIR": workdir, "LANG": "C.UTF-8"}
		try:
			completed = subprocess.run(
				command, cwd=workdir, env=environment, capture_output=True, timeout=timeout, check=False
			)
		except subprocess.TimeoutExpired:
			raise PreviewLimitError(f"{path.name}: preview took longer than {timeout:g} s and was stopped")
	return read_child_output(path, completed)


def read_child_output(path: Path, completed: subprocess.CompletedProcess):
	"""The child's result, or the matching PreviewError; a killed child is a PreviewLimitError."""
	if -completed.returncode in LIMIT_SIGNALS:
		raise PreviewLimitError(f"{path.name}: preview ran out of time or memory and was stopped")
	if len(completed.stdout) > MAX_OUTPUT_BYTES:
		raise PreviewError(f"{path.name}: preview is too large to send")
	try:
		payload = json.loads(completed.stdout)
	except ValueError:
		raise PreviewLimitError(f"{path.name}: preview stopped unexpectedly (exit code {completed.returncode})")
	if "error" in payload:
		error_class = PreviewLimitError if payload.get("is_limit") else PreviewError
		raise error_class(get_safe_message(payload["error"], path))
	return payload["result"]


def apply_limits():
	"""Address space (where the OS enforces it; not on macOS), CPU time, written file size and open files."""
	limits = [
		(resource.RLIMIT_CPU, CPU_SECONDS),
		(resource.RLIMIT_FSIZE, FILE_BYTES),
		(resource.RLIMIT_NOFILE, OPEN_FILES),
	]
	if sys.platform != "darwin":
		limits.append((resource.RLIMIT_AS, MEMORY_BYTES))
	for kind, value in limits:
		hard = resource.getrlimit(kind)[1]
		value = value if hard == resource.RLIM_INFINITY else min(value, hard)
		resource.setrlimit(kind, (value, hard))


OPERATIONS = {
	"dxf_svg": ("dxf_svg", "render_dxf_svg"),
	"step_mesh": ("step_mesh", "build_step_mesh"),
	"pdf_png": ("pdf_png", "render_pdf_page_base64"),
	"pdf_pages": ("pdf_png", "count_pdf_pages"),
	"bom": ("bom", "build_bom_preview"),
	"drawing_summary": ("bom", "build_drawing_summary"),
}


def run_operation(operation: str, path: Path, arguments: dict):
	"""Import only the module the operation needs (OCP, ezdxf and pdfium are slow to load)."""
	module_name, function_name = OPERATIONS[operation]
	module = importlib.import_module(f"cad_quote.engine.preview.{module_name}")
	return getattr(module, function_name)(path, **arguments)


def get_payload(operation: str, path: Path, arguments: dict) -> dict:
	try:
		return {"result": run_operation(operation, path, arguments)}
	except PreviewLimitError as error:
		return {"error": str(error), "is_limit": True}
	except MemoryError:
		return {"error": f"{path.name}: preview ran out of memory", "is_limit": True}
	except ValueError as error:
		return {"error": str(error), "is_limit": False}


def main(argv: list[str]):
	"""Child entry point; argv is [app root, operation, path, JSON keyword arguments]."""
	apply_limits()
	# Native libraries print to fd 1; keep it for the result and send their output to stderr.
	result_stream = os.fdopen(os.dup(1), "w")
	os.dup2(2, 1)
	operation, path, arguments = argv[1], Path(argv[2]), json.loads(argv[3])
	result_stream.write(json.dumps(get_payload(operation, path, arguments)))
	result_stream.flush()
