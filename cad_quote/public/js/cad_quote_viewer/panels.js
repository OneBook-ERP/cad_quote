import { get_preview } from "./api";
import { ImageViewer } from "./image_viewer";
import { MeshViewer } from "./mesh_viewer";

const escape = (value) => frappe.utils.escape_html(value == null ? "" : String(value));

class Panel {
	/** A titled card with a tool bar and a body that shows a skeleton, a message or a viewer. */
	constructor(parent, title, context) {
		this.context = context;
		this.card = $(`<div class="cq-panel">
			<div class="cq-panel-head">
				<span class="cq-panel-title">${escape(title)}</span>
				<span class="cq-panel-tools"></span>
			</div>
			<div class="cq-panel-body"></div>
		</div>`).appendTo(parent);
		this.tools = this.card.find(".cq-panel-tools");
		this.body = this.card.find(".cq-panel-body");
	}

	get file() {
		return this.context.assembly.files[this.kind];
	}

	async fetch(page = 0) {
		const { request } = this.context;
		const result = await get_preview(request, this.file.file_url, this.kind, page);
		if (this.is_destroyed) {
			return null;
		}
		if (result.error) {
			this.show_message(result.error, "red");
			return null;
		}
		return result;
	}

	async load() {
		if (!this.file) {
			this.show_message(__("No {0} file in this assembly", [this.kind]));
			return;
		}
		this.body.html(`<div class="es-skeleton cq-skeleton" aria-hidden="true"></div>`);
		try {
			await this.render();
		} catch (error) {
			this.show_message(error.message || String(error), "red");
		}
	}

	show_message(text, theme = null) {
		const theme_attribute = theme ? `data-theme="${theme}"` : "";
		this.body
			.html(`<div class="cq-message"><div class="es-alert" role="alert" ${theme_attribute}>
			<span class="es-alert__title">${escape(text)}</span></div></div>`);
	}

	add_tool(label, action) {
		return $(`<button class="es-button" data-variant="ghost" data-size="sm" type="button">
			${escape(label)}</button>`)
			.on("click", action)
			.appendTo(this.tools);
	}

	destroy() {
		this.is_destroyed = true;
		this.viewer?.destroy();
		this.card.remove();
	}
}

export class StepPanel extends Panel {
	kind = "STEP";

	constructor(parent, context) {
		super(parent, __("3D Model"), context);
	}

	async render() {
		const result = await this.fetch();
		if (!result) {
			return;
		}
		this.body.empty();
		this.viewer = new MeshViewer(this.body.get(0), { on_hover: this.context.on_hover });
		this.viewer.load(result.mesh, this.context.parts);
		let is_wireframe = false;
		this.add_tool(__("Wireframe"), () =>
			this.viewer.set_wireframe((is_wireframe = !is_wireframe))
		);
		this.add_tool(__("Fit"), () => this.viewer.fit());
		this.add_tool(__("Reset"), () => {
			is_wireframe = false;
			this.viewer.set_wireframe(false);
			this.context.on_hover(null);
			this.viewer.fit();
		});
	}

	highlight(index) {
		this.viewer?.highlight(index);
	}
}

export class DxfPanel extends Panel {
	kind = "DXF";

	constructor(parent, context) {
		super(parent, __("DXF Drawing"), context);
	}

	async render() {
		const result = await this.fetch();
		if (!result) {
			return;
		}
		this.body.empty();
		this.viewer = new ImageViewer(this.body.get(0));
		this.viewer.show(result.data_uri, this.file.file_name);
		add_zoom_tools(this);
	}
}

export class PdfPanel extends Panel {
	kind = "PDF";

	constructor(parent, context) {
		super(parent, __("Drawing PDF"), context);
		this.pages = new Map();
	}

	async render() {
		const count = this.context.assembly.pages || 1;
		this.body.empty();
		this.viewer = new ImageViewer(this.body.get(0));
		this.page_select = $(`<select class="form-control input-xs cq-page-select"></select>`)
			.append(
				[...Array(count).keys()].map(
					(page) =>
						`<option value="${page}">${escape(
							__("Sheet {0} of {1}", [page + 1, count])
						)}</option>`
				)
			)
			.on("change", () => this.show_page(Number(this.page_select.val())))
			.appendTo(this.tools);
		add_zoom_tools(this);
		await this.show_page(0);
	}

	async show_page(page) {
		if (!this.pages.has(page)) {
			const result = await this.fetch(page);
			if (!result) {
				return;
			}
			this.pages.set(page, result.data_uri);
		}
		this.viewer.show(this.pages.get(page), `${this.file.file_name} ${page + 1}`);
	}
}

function add_zoom_tools(panel) {
	panel.add_tool("+", () => panel.viewer.zoom_by(1.25)).attr("title", __("Zoom in"));
	panel.add_tool("−", () => panel.viewer.zoom_by(0.8)).attr("title", __("Zoom out"));
	panel.add_tool(__("Fit"), () => panel.viewer.fit());
}
