"""Shared test guards for Frappe-layer tests.

Rule for every test module inside a DocType folder: set
`IGNORE_TEST_RECORD_DEPENDENCIES = ERPNEXT_LINK_DEPENDENCIES`. IntegrationTestCase otherwise
builds test records for each linked DocType, and ERPNext's records bootstrap and commit `_Test`
masters (companies, fiscal years, System Settings precision) into the site. Frappe reads that
name from the DocType's own test module only, so it cannot live on a base class. Tests create
their own records with a `CQ-TEST` prefix and remove them.
"""

import frappe

ERPNEXT_LINK_DEPENDENCIES = (
	"BOM",
	"Company",
	"Cost Center",
	"Currency",
	"Customer",
	"Customer Group",
	"File",
	"Fiscal Year",
	"Item",
	"Item Group",
	"Operation",
	"Opportunity",
	"Price List",
	"Quotation",
	"Sales Taxes and Charges Template",
	"Territory",
	"UOM",
	"Warehouse",
	"Workstation",
)


def get_site_fingerprint() -> dict:
	"""Values ERPNext's test bootstrap changes; compare before and after a test class."""
	return {
		"fiscal_years": frappe.db.count("Fiscal Year"),
		"companies": frappe.db.count("Company"),
		"float_precision": frappe.db.get_single_value("System Settings", "float_precision"),
		"currency_precision": frappe.db.get_single_value("System Settings", "currency_precision"),
	}
