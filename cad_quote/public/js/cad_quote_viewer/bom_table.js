const escape = (value) => frappe.utils.escape_html(value == null ? "" : String(value));

export class BomTable {
	/** BOM rows of one drawing with a colour swatch per matched row; hovering a row reports its solids. */
	constructor(container, bom, parts, { on_hover }) {
		this.container = container;
		this.on_hover = on_hover;
		this.table = $(`<table class="table table-sm cq-bom-table">
			<thead><tr>${get_header()}</tr></thead>
			<tbody>${bom.rows.map((row) => get_row(row, parts)).join("")}</tbody>
		</table>`).appendTo(container);
		this.table.on("mouseenter", "tr[data-solids]", (event) => {
			this.on_hover(event.currentTarget.dataset.solids.split(" ").map(Number));
		});
		this.table.on("mouseleave", "tbody", () => this.on_hover(null));
	}

	highlight(indexes) {
		const selected = new Set(indexes || []);
		this.table.find("tr[data-solids]").each((_, row) => {
			const solids = row.dataset.solids.split(" ").map(Number);
			row.classList.toggle(
				"cq-active",
				solids.some((index) => selected.has(index))
			);
		});
	}

	destroy() {
		this.table.remove();
	}
}

function get_header() {
	return [
		"",
		__("Item"),
		__("Part Number"),
		__("Rev"),
		__("Description"),
		__("Qty"),
		__("Thickness (mm)"),
		__("Net Weight (g)"),
		__("3D Solids"),
	]
		.map((label) => `<th>${escape(label)}</th>`)
		.join("");
}

function get_solid_text(row) {
	if (!row.solid_indexes.length) {
		return __("Not matched");
	}
	const how = row.match === "mass" ? __("by mass") : __("by elimination");
	return __("Solid {0} ({1})", [row.solid_indexes.join(", "), how]);
}

function get_row(row, parts) {
	const is_matched = row.solid_indexes.length > 0;
	const color = is_matched ? parts.get(row.solid_indexes[0]).color : "transparent";
	const attribute = is_matched ? `data-solids="${row.solid_indexes.map(Number).join(" ")}"` : "";
	return `<tr ${attribute}>
		<td><span class="cq-swatch" style="background:${color}"></span></td>
		<td>${escape(row.item_no)}</td>
		<td>${escape(row.part_number)}</td>
		<td>${escape(row.revision)}</td>
		<td>${escape(row.description)}</td>
		<td class="text-right">${escape(row.quantity)}</td>
		<td class="text-right">${escape(row.thickness_mm)}</td>
		<td class="text-right">${escape(row.net_weight_g ?? "–")}</td>
		<td class="${is_matched ? "" : "text-muted"}">${escape(get_solid_text(row))}</td>
	</tr>`;
}
