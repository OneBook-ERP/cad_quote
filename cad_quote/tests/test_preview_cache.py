import hashlib
import threading
import time
from unittest.mock import patch

import frappe
from frappe.tests import UnitTestCase

from cad_quote.engine.preview import dxf_svg
from cad_quote.engine.preview.checks import PreviewLimitError
from cad_quote.quote_request import preview, preview_cache
from cad_quote.quote_request.preview_cache import get_cache_key, get_cached, get_file_hash
from cad_quote.tests.base import ERPNEXT_LINK_DEPENDENCIES
from cad_quote.tests.request_case import FIXTURES

IGNORE_TEST_RECORD_DEPENDENCIES = ERPNEXT_LINK_DEPENDENCIES
REJECTION_CHUTE_DXF = FIXTURES / "CA147-180-031-000B.DXF"


class TestPreviewCache(UnitTestCase):
	def setUp(self):
		self.key = get_cache_key("CQTEST", frappe.generate_hash(length=12))
		self.addCleanup(frappe.cache.delete_value, self.key)

	def test_cache_key_hashes_the_bytes_on_disk(self):
		expected = hashlib.sha256(REJECTION_CHUTE_DXF.read_bytes()).hexdigest()
		self.assertEqual(get_file_hash(REJECTION_CHUTE_DXF), expected)

	def test_second_request_is_served_from_cache(self):
		with patch.object(preview, "dxf_to_svg", wraps=dxf_svg.dxf_to_svg) as render:
			first = get_cached(self.key, lambda: preview.build_preview("DXF", REJECTION_CHUTE_DXF, 0, None))
			second = get_cached(self.key, lambda: preview.build_preview("DXF", REJECTION_CHUTE_DXF, 0, None))
		self.assertEqual(render.call_count, 1)
		self.assertEqual(first, second)

	def test_time_or_memory_limit_is_not_cached(self):
		limit = PreviewLimitError("part.dxf: preview ran out of time or memory and was stopped")
		with patch.object(preview, "dxf_to_svg", side_effect=limit) as render:
			first = get_cached(self.key, lambda: preview.build_preview("DXF", REJECTION_CHUTE_DXF, 0, None))
			get_cached(self.key, lambda: preview.build_preview("DXF", REJECTION_CHUTE_DXF, 0, None))
		self.assertEqual(render.call_count, 2)
		self.assertTrue(first["retry"])
		self.assertIn("ran out of time or memory", first["error"])

	def test_concurrent_identical_requests_build_once(self):
		calls, results = [], []
		site, sites_path = frappe.local.site, frappe.local.sites_path

		def build():
			calls.append(1)
			time.sleep(0.5)
			return {"value": 1}

		def request():
			frappe.init(site, sites_path=sites_path)
			try:
				results.append(get_cached(self.key, build))
			finally:
				frappe.destroy()

		threads = [threading.Thread(target=request) for _ in range(4)]
		for thread in threads:
			thread.start()
		for thread in threads:
			thread.join()
		self.assertEqual(len(calls), 1)
		self.assertEqual(results, [{"value": 1}] * 4)

	def test_a_busy_lock_returns_a_retry_without_building(self):
		lock = frappe.cache.lock(frappe.cache.make_key(f"{self.key}:lock"), timeout=10)
		lock.acquire()
		self.addCleanup(lock.release)
		with patch.object(preview_cache, "LOCK_WAIT_SECONDS", 0.1):
			result = get_cached(self.key, lambda: self.fail("built while another request held the lock"))
		self.assertTrue(result["retry"])
