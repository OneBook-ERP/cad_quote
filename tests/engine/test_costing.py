from dataclasses import replace

import pytest

from cad_quote.engine.costing import cost_part, price_assembly, price_request, price_tiers
from cad_quote.engine.models import PartInput, RateCard
from tests.engine.golden import ASSEMBLIES, PARTS

CARD = RateCard()
MEMBERS = {
	"041": ["040-003", "040-009", "040-008", "040-007"],
	"031": ["030-003", "030-005", "030-006"],
}
DUPLICATE_HASHES = {"030-005": "h1", "040-009": "h1", "030-006": "h2", "040-008": "h2"}


def _part_input(short, geometry_hash=None):
	golden = PARTS[short]
	return PartInput(
		part_number=short,
		thickness_mm=golden.thickness,
		blank_length_mm=golden.flat_length,
		blank_width_mm=golden.flat_width,
		net_weight_g=golden.net_weight_g,
		cut_length_mm=golden.cut_length_mm,
		pierces=golden.pierces,
		bends=golden.bends,
		geometry_hash=geometry_hash,
	)


def _request(hashes=None):
	hashes = hashes or {}
	return {
		assembly: ([_part_input(short, hashes.get(short)) for short in shorts], ASSEMBLIES[assembly]["weld_mm"])
		for assembly, shorts in MEMBERS.items()
	}


def test_part_costs_match_workbook():
	for short, golden in PARTS.items():
		assert cost_part(_part_input(short), CARD).total == pytest.approx(golden.part_cost, abs=0.01)


def test_assembly_unit_prices():
	priced = price_request(_request(), CARD)
	for assembly, expected in ASSEMBLIES.items():
		assert priced[assembly].unit_price == pytest.approx(expected["unit_price"], abs=0.01)
		assert priced[assembly].quoted_unit_price == expected["quoted"]
	assert sum(price.quoted_unit_price for price in priced.values()) == 4190
	assert len(priced["041"].parts) == 4


TIERS = {
	1: (2459.12, 1726.98),
	5: (1552.72, 1047.18),
	10: (1439.42, 962.20),
	25: (1371.44, 911.22),
	50: (1348.78, 894.22),
}


def test_quantity_tiers():
	tiers = price_tiers(_request(), CARD, list(TIERS))
	for quantity, (price_041, price_031) in TIERS.items():
		assert tiers[quantity]["041"].unit_price == pytest.approx(price_041, abs=0.01)
		assert tiers[quantity]["031"].unit_price == pytest.approx(price_031, abs=0.01)


def test_shared_setup_across_assemblies():
	priced = price_request(_request(DUPLICATE_HASHES), CARD)
	assert priced["041"].unit_price == pytest.approx(2459.12, abs=0.01)
	assert priced["031"].unit_price == pytest.approx(1160.48, abs=0.01)


def test_same_assembly_duplicate_charges_setup_once():
	part = _part_input("040-009", "h1")
	twin = replace(part, part_number="040-009-copy")
	priced = price_request({"A": ([part, twin], 0.0)}, CARD)
	assert [line.setup for line in priced["A"].parts] == [CARD.setup_charge, 0.0]


def test_profit_on_price_basis():
	card = replace(CARD, profit_basis="on_price")
	price = price_request(_request(), card)["041"]
	base = price.factory_cost + price.packing + price.overhead
	assert price.unit_price == pytest.approx(base / (1 - card.profit_pct))
	assert price.quoted_unit_price % card.round_to == 0


def test_quantity_zero_raises():
	with pytest.raises(ValueError):
		price_request(_request(), CARD, quantity=0)
	with pytest.raises(ValueError):
		price_assembly("041", [], 0.0, CARD, quantity=0)
