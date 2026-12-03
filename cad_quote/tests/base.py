import frappe

# Set as IGNORE_TEST_RECORD_DEPENDENCIES in every DocType-folder test module; otherwise ERPNext
# commits `_Test` companies, fiscal years and precision settings into the site.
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
