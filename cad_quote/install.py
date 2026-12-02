from cad_quote.setup import seed
from cad_quote.setup.custom_fields import create_cad_quote_custom_fields


def after_install():
	create_cad_quote_custom_fields()
	seed.execute()


def after_migrate():
	create_cad_quote_custom_fields()
	seed.fill_tax_templates()
