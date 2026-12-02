from dataclasses import replace

import pytest

from cad_quote.engine.costing import cost_part, price_assembly, price_request, price_tiers, round_up_price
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


def _kwargs(**overrides):
	base = dict(
		part_number="P1", thickness_mm=1.6, blank_length_mm=100.0, blank_width_mm=50.0,
		net_weight_g=50.0, cut_length_mm=100.0, pierces=1, bends=1,
	)
	return {**base, **overrides}


def test_net_weight_above_gross_blank_raises_naming_part():
	part = PartInput(**_kwargs(net_weight_g=9999.0))
	with pytest.raises(ValueError, match="P1"):
		cost_part(part, CARD)


def test_exactly_equal_blank_does_not_raise():
	gross_g = 110 * 60 * 1.6 * CARD.density_g_cc / 1000
	part = PartInput(**_kwargs(net_weight_g=gross_g))
	assert cost_part(part, CARD).material > 0


@pytest.mark.parametrize("thickness", [0, -1])
def test_non_positive_thickness_raises(thickness):
	with pytest.raises(ValueError):
		PartInput(**_kwargs(thickness_mm=thickness))


def test_invalid_part_counts_raise():
	for override in ({"bends": -1}, {"pierces": 1.5}, {"cut_length_mm": -1.0}, {"part_number": ""}):
		with pytest.raises(ValueError):
			PartInput(**_kwargs(**override))


def test_negative_weld_raises():
	with pytest.raises(ValueError):
		price_assembly("A", [PartInput(**_kwargs())], -500.0, CARD)


def test_empty_parts_raises():
	with pytest.raises(ValueError, match="no parts"):
		price_assembly("A", [], 0.0, CARD)


@pytest.mark.parametrize("round_to", [0, -5])
def test_invalid_round_to_raises(round_to):
	with pytest.raises(ValueError):
		RateCard(round_to=round_to)


@pytest.mark.parametrize("profit_pct", [1.0, 1.5])
def test_on_price_profit_must_be_below_one(profit_pct):
	with pytest.raises(ValueError):
		RateCard(profit_basis="on_price", profit_pct=profit_pct)


def test_on_cost_allows_profit_above_one():
	assert RateCard(profit_pct=1.5).profit_pct == 1.5


def test_bogus_profit_basis_and_negative_rate_raise():
	with pytest.raises(ValueError):
		RateCard(profit_basis="bogus")
	with pytest.raises(ValueError):
		RateCard(bend_charge=-1)


@pytest.mark.parametrize("quantity", [2.5, True, 0])
def test_invalid_quantity_raises(quantity):
	with pytest.raises(ValueError):
		price_request(_request(), CARD, quantity=quantity)
	with pytest.raises(ValueError):
		cost_part(PartInput(**_kwargs()), CARD, batch_quantity=quantity)


def test_price_tiers_validates_every_quantity():
	with pytest.raises(ValueError):
		price_tiers(_request(), CARD, [1, 2.5])
	assert price_tiers(_request(), CARD, []) == {}


@pytest.mark.parametrize(
	("unit_price", "round_to", "expected"),
	[(1.1, 0.1, 1.1), (2460.0000000000005, 5, 2460), (2460.01, 5, 2465), (2455, 5, 2455)],
)
def test_round_up_price_ignores_float_noise(unit_price, round_to, expected):
	assert round_up_price(unit_price, round_to) == pytest.approx(expected)
