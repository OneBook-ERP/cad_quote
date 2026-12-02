import time
from pathlib import Path

MEGABYTE = 1024 * 1024
DEFAULT_MAX_BYTES = 50 * MEGABYTE


class PreviewError(ValueError):
	"""A file cannot be previewed: unreadable, too large or too slow; the message is shown to the user."""


class PreviewLimitError(PreviewError):
	"""A preview ran out of time or memory; it may succeed on another try, so it is never cached."""


def get_checked_path(path: Path, max_bytes: int = DEFAULT_MAX_BYTES) -> Path:
	"""The path of an existing file no larger than max_bytes."""
	path = Path(path)
	if not path.is_file():
		raise PreviewError(f"{path.name}: file not found")
	size = path.stat().st_size
	if size > max_bytes:
		raise PreviewError(f"{path.name}: {size / MEGABYTE:.1f} MB is larger than {max_bytes / MEGABYTE:.1f} MB")
	return path


def get_safe_message(message: str, path: Path) -> str:
	"""Message with the file's directory removed, so server paths never reach the user."""
	path = Path(path)
	return message.replace(str(path), path.name).replace(f"{path.parent}/", "").replace(str(path.parent), "")


class Deadline:
	"""Wall-clock budget for one preview, checked between steps."""

	def __init__(self, name: str, max_seconds: float):
		self.name = name
		self.max_seconds = max_seconds
		self.started = time.monotonic()

	def check(self):
		if time.monotonic() - self.started > self.max_seconds:
			raise PreviewLimitError(f"{self.name}: preview took longer than {self.max_seconds:g} s")
