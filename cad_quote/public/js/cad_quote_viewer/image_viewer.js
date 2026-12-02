const MIN_ZOOM = 0.05;
const MAX_ZOOM = 40;
const WHEEL_STEP = 1.15;

export class ImageViewer {
	/** Pan (drag) and zoom (wheel, buttons) over one image; double-click fits it again. */
	constructor(container) {
		this.container = container;
		this.zoom = 1;
		this.offset = { x: 0, y: 0 };
		this.viewport = $(`<div class="cq-image-viewport"></div>`).appendTo(container).get(0);
		this.image = $(`<img class="cq-image" alt="" draggable="false">`)
			.appendTo(this.viewport)
			.get(0);
		this.image.addEventListener("load", () => this.fit());
		this.viewport.addEventListener("wheel", (event) => this.on_wheel(event), {
			passive: false,
		});
		this.viewport.addEventListener("pointerdown", (event) => this.start_pan(event));
		this.viewport.addEventListener("pointermove", (event) => this.pan(event));
		this.viewport.addEventListener("pointerup", () => (this.drag = null));
		this.viewport.addEventListener("dblclick", () => this.fit());
		this.resize_observer = new ResizeObserver(() => this.image.naturalWidth && this.fit());
		this.resize_observer.observe(this.viewport);
	}

	show(source, alt) {
		this.image.alt = alt;
		this.image.src = source;
	}

	fit() {
		const { clientWidth, clientHeight } = this.viewport;
		const { naturalWidth, naturalHeight } = this.image;
		if (!clientWidth || !naturalWidth) {
			return;
		}
		this.zoom = Math.min(clientWidth / naturalWidth, clientHeight / naturalHeight);
		this.offset = {
			x: (clientWidth - naturalWidth * this.zoom) / 2,
			y: (clientHeight - naturalHeight * this.zoom) / 2,
		};
		this.apply();
	}

	zoom_by(factor, center = null) {
		const point = center || {
			x: this.viewport.clientWidth / 2,
			y: this.viewport.clientHeight / 2,
		};
		const zoom = Math.min(MAX_ZOOM, Math.max(MIN_ZOOM, this.zoom * factor));
		const ratio = zoom / this.zoom;
		this.offset = {
			x: point.x - (point.x - this.offset.x) * ratio,
			y: point.y - (point.y - this.offset.y) * ratio,
		};
		this.zoom = zoom;
		this.apply();
	}

	on_wheel(event) {
		event.preventDefault();
		const bounds = this.viewport.getBoundingClientRect();
		const factor = event.deltaY < 0 ? WHEEL_STEP : 1 / WHEEL_STEP;
		this.zoom_by(factor, { x: event.clientX - bounds.left, y: event.clientY - bounds.top });
	}

	start_pan(event) {
		this.drag = { x: event.clientX - this.offset.x, y: event.clientY - this.offset.y };
		this.viewport.setPointerCapture(event.pointerId);
	}

	pan(event) {
		if (!this.drag) {
			return;
		}
		this.offset = { x: event.clientX - this.drag.x, y: event.clientY - this.drag.y };
		this.apply();
	}

	apply() {
		// Sizing instead of scale() keeps SVG drawings sharp when zoomed in.
		const { x, y } = this.offset;
		this.image.style.width = `${this.image.naturalWidth * this.zoom}px`;
		this.image.style.transform = `translate(${x}px, ${y}px)`;
	}

	destroy() {
		this.resize_observer.disconnect();
		this.viewport.remove();
	}
}
