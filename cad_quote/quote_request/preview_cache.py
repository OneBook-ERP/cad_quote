import hashlib
from pathlib import Path

import frappe
from frappe import _
from redis.exceptions import LockError

# Bump when a preview's content or shape changes, so old cached results are not served.
CACHE_VERSION = "v2"
CACHE_SECONDS = 7 * 24 * 3600
LOCK_SECONDS = 90
LOCK_WAIT_SECONDS = 45
HASH_CHUNK_BYTES = 1024 * 1024


def get_file_hash(path: Path) -> str:
	"""SHA-256 of the bytes on disk; the stored File content_hash is not trusted for cache keys."""
	digest = hashlib.sha256()
	with open(path, "rb") as stream:  # nosemgrep: frappe-security-file-traversal - path is File.get_full_path(), checked by is_safe_path
		while chunk := stream.read(HASH_CHUNK_BYTES):
			digest.update(chunk)
	return digest.hexdigest()


def get_cache_key(kind: str, content_hash: str, page: int = 0) -> str:
	return f"cad_quote:preview:{CACHE_VERSION}:{kind}:{content_hash}:{page}"


def get_cached_value(key: str):
	return frappe.cache.get_value(key, use_local_cache=False)


def get_cached(key: str, build) -> dict:
	"""Cached result, else build it once under a lock so concurrent identical requests share one build.

	Results flagged `retry` (time or memory limits, a busy lock) are returned but never cached.
	"""
	result = get_cached_value(key)
	if result is not None:
		return result
	lock = frappe.cache.lock(frappe.cache.make_key(f"{key}:lock"), timeout=LOCK_SECONDS)
	try:
		if not lock.acquire(blocking_timeout=LOCK_WAIT_SECONDS):
			return {"error": _("This preview is still being prepared; try again shortly"), "retry": True}
		result = get_cached_value(key)
		if result is None:
			result = build()
			if not result.get("retry"):
				frappe.cache.set_value(key, result, expires_in_sec=CACHE_SECONDS)
		return result
	finally:
		try:
			lock.release()
		except LockError:
			pass


def is_not_modified(key: str) -> bool:
	"""Set private no-cache headers with an ETag; True (and status 304) when the browser has this version."""
	etag = f'"{hashlib.sha256(key.encode()).hexdigest()[:32]}"'
	frappe.local.response_headers["Cache-Control"] = "private, no-cache"
	frappe.local.response_headers["ETag"] = etag
	request = getattr(frappe.local, "request", None)
	if request is None or etag not in (request.headers.get("If-None-Match") or ""):
		return False
	frappe.local.response["http_status_code"] = 304
	return True
