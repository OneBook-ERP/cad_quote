from unittest.mock import patch

import frappe

from cad_quote.quote_request import preview, preview_cache
from cad_quote.tests.request_case import CA147_FILES, RequestTestCase


class PreviewCase(RequestTestCase):
	"""A request with both CA147 assemblies and a preview cache of its own, so the site's cache is untouched."""

	def setUp(self):
		super().setUp()
		version = f"cqtest-{self.token}"
		cache_version = patch.object(preview_cache, "CACHE_VERSION", version)
		cache_version.start()
		self.addCleanup(cache_version.stop)
		self.addCleanup(frappe.cache.delete_keys, f"cad_quote:preview:{version}:")
		self.request = self.make_request(CA147_FILES)
		self.addCleanup(frappe.set_user, frappe.session.user)

	def get_key(self, number: str) -> str:
		return f"{self.prefix}CA147-180-{number}-000B"

	def get_row(self, number: str, kind: str):
		key = self.get_key(number)
		return next(row for row in self.request.files if row.assembly_key == key and row.kind == kind)

	def get_preview(self, number: str, kind: str, page: int = 0) -> dict:
		return preview.get_preview(self.request.name, self.get_row(number, kind).file, kind, page)
