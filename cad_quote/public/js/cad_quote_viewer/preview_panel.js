import { get_assembly_summary, get_manifest } from "./api";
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

	/** Drawings load at once; the 3D model and BOM wait for the assembly summary (built once, cached). */
	async select(key) {
		const assembly = this.manifest.assemblies.find((row) => row.key === key);
		this.selected = key;
		this.mark_selected(key);
		this.clear();
		const context = { request: this.request, assembly, parts: new Map() };
		context.on_hover = (indexes) => this.highlight(indexes);
		const container = this.wrapper.find(".cq-panels");
		this.step_panel = new StepPanel(container, context);
		this.views = [
			this.step_panel,
			new DxfPanel(container, context),
			new PdfPanel(container, context),
		];
		this.views.slice(1).forEach((view) => view.load());
		this.step_panel.body.html(
			`<div class="es-skeleton cq-skeleton" aria-hidden="true"></div>`
		);
		const summary = await this.get_summary(assembly);
		if (this.selected !== key || !summary) {
			return;
		}
		this.render_notes(assembly, summary);
		context.parts = get_parts(summary.bom);
		this.step_panel.load();
		if (summary.bom) {
			this.bom_table = new BomTable(
				this.wrapper.find(".cq-bom"),
				summary.bom,
				context.parts,
				context
			);
			this.views.push(this.bom_table);
		}
	}

	async get_summary(assembly) {
		if (!assembly.summary || assembly.summary.retry) {
			try {
				assembly.summary = await get_assembly_summary(this.request, assembly.key);
			} catch (error) {
				this.wrapper.find(".cq-assembly-notes").html(get_badge(error.message, "red"));
				return null;
			}
		}
		return assembly.summary;
	}

	mark_selected(key) {
		this.wrapper.find(".cq-assemblies .es-pill").each((_, pill) => {
			const is_active = pill.dataset.key === key;
			pill.dataset.state = is_active ? "active" : "inactive";
			pill.setAttribute("aria-checked", String(is_active));
		});
		this.wrapper.find(".cq-assembly-notes").empty();
	}

	/** Highlight the solids of one BOM row (all copies of a quantity > 1 row); a solid index maps to its row. */
	highlight(indexes) {
		this.step_panel?.highlight(indexes);
		this.bom_table?.highlight(indexes);
	}

	render_notes(assembly, summary) {
		const notes = [];
		if (summary.bom) {
			const { drawing_number, revision, description } = summary.bom;
			const text = `${drawing_number} Rev ${revision} · ${description}`;
			notes.push(`<span class="cq-drawing">${escape(text)}</span>`);
		}
		for (const error of [assembly.error, summary.error].filter(Boolean)) {
			notes.push(get_badge(error, summary.retry ? "amber" : "red"));
		}
		for (const flag of summary.flags) {
			const title = [flag.part_number, flag.message].filter(Boolean).join(": ");
			notes.push(get_badge(flag.code, FLAG_THEMES[flag.severity] || "gray", title));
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
		this.selected = null;
		this.clear();
		this.wrapper.empty();
	}
}

function get_badge(text, theme, title = "") {
	return `<span class="es-badge" data-theme="${theme}" title="${escape(title)}">${escape(
		text
	)}</span>`;
}

/** Solid index to { label, color, indexes } for every BOM row matched to STEP solids. */
function get_parts(bom) {
	const parts = new Map();
	const rows = (bom?.rows || []).filter((row) => row.solid_indexes.length);
	rows.forEach((row, position) => {
		const part = {
			label: `${row.part_number} Rev ${row.revision} · ${row.description}`,
			color: PART_COLORS[position % PART_COLORS.length],
			indexes: row.solid_indexes,
		};
		row.solid_indexes.forEach((index) => parts.set(index, part));
	});
	return parts;
}
