import { get_manifest } from "./api";
import { BomTable } from "./bom_table";
import { DxfPanel, PdfPanel, StepPanel } from "./panels";
import { add_styles } from "./styles";

const PART_COLORS = ["#4c8bf5", "#f59e0b", "#10b981", "#ef4444", "#8b5cf6", "#06b6d4", "#ec4899"];
const FLAG_THEMES = { error: "red", warn: "amber", info: "gray" };
const escape = (value) => frappe.utils.escape_html(value == null ? "" : String(value));

export class PreviewPanel {
	/** Preview tab of a CAD Quote Request: assembly picker, 3D model, DXF, PDF and the matched BOM. */
	constructor(wrapper, request) {
		add_styles();
		this.wrapper = $(wrapper);
		this.request = request;
		this.views = [];
	}

	async load() {
		this.wrapper.html(
			`<div class="cq-preview"><div class="es-skeleton cq-skeleton"></div></div>`
		);
		try {
			this.manifest = await get_manifest(this.request);
		} catch (error) {
			this.show_message(error.message, "red");
			return;
		}
		const assemblies = this.manifest.assemblies;
		if (!assemblies.length) {
			this.show_message(__("Upload PDF, STEP and DXF files to preview them here."));
			return;
		}
		this.render(assemblies);
		this.select(assemblies[0].key);
	}

	render(assemblies) {
		const pills = assemblies
			.map(
				(assembly) => `<button class="es-pill" role="radio" type="button" data-size="md"
					data-key="${escape(assembly.key)}">${escape(assembly.key)}</button>`
			)
			.join("");
		this.wrapper.html(`<div class="cq-preview">
			<div class="es-tab-buttons cq-assemblies" role="radiogroup">${pills}</div>
			<div class="cq-assembly-notes"></div>
			<div class="cq-panels"></div>
			<div class="cq-bom"></div>
		</div>`);
		this.wrapper.find(".cq-assemblies").on("click", ".es-pill", (event) => {
			this.select(event.currentTarget.dataset.key);
		});
	}

	select(key) {
		const assembly = this.manifest.assemblies.find((row) => row.key === key);
		this.wrapper.find(".cq-assemblies .es-pill").each((_, pill) => {
			const is_active = pill.dataset.key === key;
			pill.dataset.state = is_active ? "active" : "inactive";
			pill.setAttribute("aria-checked", String(is_active));
		});
		this.clear();
		this.render_notes(assembly);
		const parts = get_parts(assembly.bom);
		const context = {
			request: this.request,
			assembly,
			parts,
			on_hover: (index) => this.highlight(index),
		};
		const container = this.wrapper.find(".cq-panels");
		this.step_panel = new StepPanel(container, context);
		this.views = [
			this.step_panel,
			new DxfPanel(container, context),
			new PdfPanel(container, context),
		];
		if (assembly.bom) {
			this.bom_table = new BomTable(
				this.wrapper.find(".cq-bom"),
				assembly.bom,
				parts,
				context
			);
			this.views.push(this.bom_table);
		}
		this.views.filter((view) => view.load).forEach((view) => view.load());
	}

	highlight(index) {
		this.step_panel?.highlight(index);
		this.bom_table?.highlight(index);
	}

	render_notes(assembly) {
		const notes = [];
		if (assembly.bom) {
			const { drawing_number, revision, description } = assembly.bom;
			notes.push(
				`<span class="cq-drawing">${escape(
					`${drawing_number} Rev ${revision} · ${description}`
				)}</span>`
			);
		}
		if (assembly.error) {
			notes.push(`<span class="es-badge" data-theme="red">${escape(assembly.error)}</span>`);
		}
		for (const flag of assembly.flags) {
			const theme = FLAG_THEMES[flag.severity] || "gray";
			const title = [flag.part_number, flag.message].filter(Boolean).join(": ");
			notes.push(`<span class="es-badge" data-theme="${theme}" title="${escape(title)}">
				${escape(flag.code)}</span>`);
		}
		this.wrapper.find(".cq-assembly-notes").html(notes.join(""));
	}

	show_message(text, theme = null) {
		const theme_attribute = theme ? `data-theme="${theme}"` : "";
		this.wrapper
			.html(`<div class="cq-preview"><div class="es-alert" role="alert" ${theme_attribute}>
			<span class="es-alert__title">${escape(text)}</span></div></div>`);
	}

	clear() {
		this.views.forEach((view) => view.destroy());
		this.views = [];
		this.step_panel = null;
		this.bom_table = null;
	}

	destroy() {
		this.clear();
		this.wrapper.empty();
	}
}

/** Solid index to { label, color } for every BOM row matched to a STEP solid. */
function get_parts(bom) {
	const parts = new Map();
	const rows = (bom?.rows || []).filter((row) => row.solid_index != null);
	rows.forEach((row, position) => {
		parts.set(row.solid_index, {
			label: `${row.part_number} Rev ${row.revision} · ${row.description}`,
			color: PART_COLORS[position % PART_COLORS.length],
		});
	});
	return parts;
}
