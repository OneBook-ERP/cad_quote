const escape = (value) => frappe.utils.escape_html(value == null ? "" : String(value));

export class BomTable {
	/** BOM rows of one drawing with a colour swatch per matched solid; hovering a row reports its solid. */
	constructor(container, bom, parts, { on_hover }) {
		this.container = container;
		this.on_hover = on_hover;
		this.table = $(`<table class="table table-sm cq-bom-table">
			<thead><tr>${get_header()}</tr></thead>
			<tbody>${bom.rows.map((row) => get_row(row, parts)).join("")}</tbody>
		</table>`).appendTo(container);
		this.table.on("mouseenter", "tr[data-solid]", (event) => {
			this.on_hover(Number(event.currentTarget.dataset.solid));
		});
		this.table.on("mouseleave", "tbody", () => this.on_hover(null));
	}

	highlight(index) {
		this.table.find("tr.cq-active").removeClass("cq-active");
		if (index != null) {
			this.table.find(`tr[data-solid="${Number(index)}"]`).addClass("cq-active");
		}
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
		__("3D Solid"),
	]
		.map((label) => `<th>${escape(label)}</th>`)
		.join("");
}

function get_row(row, parts) {
	const is_matched = row.solid_index != null;
	const color = is_matched ? parts.get(row.solid_index).color : "transparent";
	const solid = is_matched
		? __("Solid {0} ({1})", [
				row.solid_index,
				row.match === "mass" ? __("by mass") : __(row.match),
		  ])
		: __("Not matched");
	const attribute = is_matched ? `data-solid="${Number(row.solid_index)}"` : "";
	return `<tr ${attribute}>
		<td><span class="cq-swatch" style="background:${color}"></span></td>
		<td>${escape(row.item_no)}</td>
		<td>${escape(row.part_number)}</td>
		<td>${escape(row.revision)}</td>
		<td>${escape(row.description)}</td>
		<td class="text-right">${escape(row.quantity)}</td>
		<td class="text-right">${escape(row.thickness_mm)}</td>
		<td class="text-right">${escape(row.net_weight_g ?? "–")}</td>
		<td class="${is_matched ? "" : "text-muted"}">${escape(solid)}</td>
	</tr>`;
}
