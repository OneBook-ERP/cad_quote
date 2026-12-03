import math
from collections.abc import Callable, Sequence

from cad_quote.engine.models import AssemblyPrice, PartCost, PartInput, RateCard

AssemblyRequest = dict[str, tuple[list[PartInput], float]]


SCRAP_TOLERANCE_KG = 1e-9
QUOTIENT_DIGITS = 6


def _require_quantity(quantity: int) -> None:
	if not isinstance(quantity, int) or isinstance(quantity, bool) or quantity < 1:
		raise ValueError(f"quantity must be at least 1, got {quantity!r}")


def get_gross_kg(part: PartInput, card: RateCard) -> float:
	"""Weight of the rectangular blank, margin included."""
	return (
		(part.blank_length_mm + card.blank_margin_mm)
		* (part.blank_width_mm + card.blank_margin_mm)
		* part.thickness_mm
		* card.density_g_cc
		/ 1e6
	)


def cost_part(part: PartInput, card: RateCard, batch_quantity: int = 1, charge_setup: bool = True) -> PartCost:
	"""Cost one part; setup is spread over the batch or skipped when already paid."""
	_require_quantity(batch_quantity)
	gross_kg = get_gross_kg(part, card)
	net_kg = part.net_weight_g / 1000
	scrap_kg = gross_kg - net_kg
	if scrap_kg < -SCRAP_TOLERANCE_KG:
		raise ValueError(
			f"{part.part_number}: net weight {net_kg:.4f} kg exceeds gross blank {gross_kg:.4f} kg; "
			"check the blank size or the parsed weight"
		)
	material = gross_kg * card.material_rate - scrap_kg * card.scrap_rate
	laser_rate = card.laser_rate_thick if part.thickness_mm > card.thick_threshold_mm else card.laser_rate_thin
	laser = part.cut_length_mm / 1000 * laser_rate + part.pierces * card.pierce_charge
	bending = part.bends * card.bend_charge
	setup = card.setup_charge / batch_quantity if charge_setup else 0.0
	total = material + laser + bending + card.deburr_charge + setup
	return PartCost(part.part_number, material, laser, bending, card.deburr_charge, setup, total)


def apply_markup(factory_cost: float, card: RateCard) -> tuple[float, float, float, float]:
	"""Return packing, overhead, profit and unit price for a factory cost."""
	packing = factory_cost * card.packing_pct
	overhead = (factory_cost + packing) * card.overhead_pct
	base = factory_cost + packing + overhead
	if card.profit_basis == "on_price":
		unit_price = base / (1 - card.profit_pct)
		return packing, overhead, unit_price - base, unit_price
	profit = base * card.profit_pct
	return packing, overhead, profit, base + profit


def price_assembly(
	assembly: str,
	parts: list[PartInput],
	weld_length_mm: float,
	card: RateCard,
	quantity: int = 1,
	charge_setup: Callable[[PartInput], bool] | None = None,
) -> AssemblyPrice:
	"""Price one assembly unit; quantity is the batch setup is spread over.

	charge_setup=None charges setup for every part.
	"""
	_require_quantity(quantity)
	if not parts:
		raise ValueError(f"{assembly}: no parts")
	if weld_length_mm < 0:
		raise ValueError(f"{assembly}: weld length must not be negative")
	lines = [
		cost_part(part, card, quantity, charge_setup(part) if charge_setup else True) for part in parts
	]
	child_total = sum(line.total for line in lines)
	weld = weld_length_mm * card.weld_rate_per_mm
	factory_cost = child_total + weld + card.pickling_charge
	packing, overhead, profit, unit_price = apply_markup(factory_cost, card)
	quoted = round_up_price(unit_price, card.round_to)
	return AssemblyPrice(
		assembly, quantity, lines, child_total, weld, card.pickling_charge,
		factory_cost, packing, overhead, profit, unit_price, quoted,
	)


def round_up_price(unit_price: float, round_to: float) -> float:
	"""Next multiple of round_to; float noise in the quotient does not add a step."""
	return math.ceil(round(unit_price / round_to, QUOTIENT_DIGITS)) * round_to


def price_request(assemblies: AssemblyRequest, card: RateCard, quantity: int = 1) -> dict[str, AssemblyPrice]:
	"""Price all assemblies; a geometry hash pays setup once, in its first occurrence.

	Dict order decides which assembly bears a shared setup. The pre-ceil total across
	assemblies is order-invariant; only the per-assembly ceil can move the quoted total.
	"""
	_require_quantity(quantity)
	paid_hashes: set[str] = set()

	def charge_setup(part: PartInput) -> bool:
		if part.geometry_hash is None:
			return True
		if part.geometry_hash in paid_hashes:
			return False
		paid_hashes.add(part.geometry_hash)
		return True

	return {
		assembly: price_assembly(assembly, parts, weld_mm, card, quantity, charge_setup)
		for assembly, (parts, weld_mm) in assemblies.items()
	}


def price_tiers(
	assemblies: AssemblyRequest, card: RateCard, quantities: Sequence[int]
) -> dict[int, dict[str, AssemblyPrice]]:
	"""Price the request at each quantity break."""
	for quantity in quantities:
		_require_quantity(quantity)
	return {quantity: price_request(assemblies, card, quantity) for quantity in quantities}
