import * as THREE from "three";
import { OrbitControls } from "three/examples/jsm/controls/OrbitControls.js";

const UNMATCHED_COLOR = "#9ca3af";
const HIGHLIGHT_COLOR = "#2563eb";
const EDGE_ANGLE_DEGREES = 30;
const VIEW_DIRECTION = new THREE.Vector3(1, -1.2, 0.9).normalize();

export class MeshViewer {
	/** three.js view of a STEP mesh: one mesh per solid, coloured by part, hover reports the solid. */
	constructor(container, { on_hover }) {
		this.container = container;
		this.on_hover = on_hover;
		this.solids = new Map();
		this.hovered = null;

		this.scene = new THREE.Scene();
		this.camera = new THREE.PerspectiveCamera(35, 1, 0.1, 100000);
		this.camera.up.set(0, 0, 1);
		this.camera.add(new THREE.DirectionalLight(0xffffff, 1.6));
		this.scene.add(this.camera, new THREE.HemisphereLight(0xffffff, 0x8a8a8a, 1.8));
		this.model = new THREE.Group();
		this.scene.add(this.model);

		this.renderer = new THREE.WebGLRenderer({
			antialias: true,
			alpha: true,
			preserveDrawingBuffer: true,
		});
		this.renderer.setPixelRatio(window.devicePixelRatio);
		this.canvas = this.renderer.domElement;
		this.canvas.setAttribute("role", "img");
		this.canvas.setAttribute(
			"aria-label",
			__("3D model; drag to rotate, scroll to zoom, right-drag to pan")
		);
		container.appendChild(this.canvas);
		this.label = $(`<div class="cq-hover-label" hidden></div>`).appendTo(container).get(0);

		this.controls = new OrbitControls(this.camera, this.canvas);
		this.controls.addEventListener("change", () => this.draw());
		this.canvas.addEventListener("pointermove", (event) => this.on_pointer_move(event));
		this.canvas.addEventListener("pointerleave", () => this.set_hovered(null));
		this.resize_observer = new ResizeObserver(() => this.resize());
		this.resize_observer.observe(container);
		this.theme_observer = new MutationObserver(() => this.set_edge_color());
		this.theme_observer.observe(document.documentElement, {
			attributes: true,
			attributeFilter: ["data-theme"],
		});
	}

	/** parts: Map of solid index to { label, color }; solids without a part are grey. */
	load(mesh, parts) {
		const edge_color = get_edge_color();
		for (const solid of mesh.solids) {
			const part = parts.get(solid.index);
			const color = new THREE.Color(part ? part.color : UNMATCHED_COLOR);
			const object = make_solid(solid, color, edge_color);
			object.userData = { index: solid.index, label: part?.label, color };
			this.model.add(object);
			this.solids.set(solid.index, object);
		}
		this.resize();
		this.fit();
	}

	set_edge_color() {
		const edge_color = get_edge_color();
		for (const object of this.solids.values()) {
			object.children.forEach((edges) => edges.material.color.copy(edge_color));
		}
		this.draw();
	}

	/** Highlight the given solid indexes and fade the others; null or [] clears. */
	highlight(indexes) {
		const highlight = new THREE.Color(HIGHLIGHT_COLOR);
		const selected_indexes = new Set(indexes || []);
		const has_selection = [...selected_indexes].some((index) => this.solids.has(index));
		for (const [solid_index, object] of this.solids) {
			const selected = selected_indexes.has(solid_index);
			const material = object.material;
			material.color.copy(selected ? highlight : object.userData.color);
			material.transparent = has_selection && !selected;
			material.opacity = has_selection && !selected ? 0.25 : 1;
		}
		this.draw();
	}

	set_wireframe(is_wireframe) {
		for (const object of this.solids.values()) {
			object.material.wireframe = is_wireframe;
		}
		this.draw();
	}

	fit() {
		const box = new THREE.Box3().setFromObject(this.model);
		if (box.isEmpty()) {
			return;
		}
		const sphere = box.getBoundingSphere(new THREE.Sphere());
		const distance = sphere.radius / Math.sin(THREE.MathUtils.degToRad(this.camera.fov / 2));
		this.camera.position.copy(sphere.center).addScaledVector(VIEW_DIRECTION, distance * 1.1);
		this.camera.near = Math.max(distance / 100, 0.01);
		this.camera.far = distance * 100;
		this.camera.updateProjectionMatrix();
		this.controls.target.copy(sphere.center);
		this.controls.update();
		this.draw();
	}

	on_pointer_move(event) {
		const bounds = this.canvas.getBoundingClientRect();
		const pointer = new THREE.Vector2(
			((event.clientX - bounds.left) / bounds.width) * 2 - 1,
			-((event.clientY - bounds.top) / bounds.height) * 2 + 1
		);
		const raycaster = new THREE.Raycaster();
		raycaster.setFromCamera(pointer, this.camera);
		const [hit] = raycaster.intersectObjects([...this.solids.values()], false);
		this.set_hovered(hit ? hit.object.userData : null);
		if (hit) {
			this.label.style.left = `${event.clientX - bounds.left + 12}px`;
			this.label.style.top = `${event.clientY - bounds.top + 12}px`;
		}
	}

	set_hovered(data) {
		const index = data ? data.index : null;
		this.label.hidden = !data;
		if (data) {
			this.label.textContent =
				data.label || __("Solid {0}: not matched to the BOM", [index]);
		}
		if (index !== this.hovered) {
			this.hovered = index;
			this.on_hover(index);
		}
	}

	resize() {
		const { clientWidth, clientHeight } = this.container;
		if (!clientWidth || !clientHeight) {
			return;
		}
		this.renderer.setSize(clientWidth, clientHeight);
		this.camera.aspect = clientWidth / clientHeight;
		this.camera.updateProjectionMatrix();
		this.draw();
	}

	draw() {
		if (this.frame) {
			return;
		}
		this.frame = requestAnimationFrame(() => {
			this.frame = null;
			this.renderer.render(this.scene, this.camera);
		});
	}

	destroy() {
		cancelAnimationFrame(this.frame);
		this.resize_observer.disconnect();
		this.theme_observer.disconnect();
		this.controls.dispose();
		this.model.traverse((object) => {
			object.geometry?.dispose();
			object.material?.dispose();
		});
		this.renderer.dispose();
		this.renderer.forceContextLoss();
		this.canvas.remove();
		this.label.remove();
	}
}

function make_solid(solid, color, edge_color) {
	const geometry = new THREE.BufferGeometry();
	geometry.setAttribute("position", new THREE.Float32BufferAttribute(solid.vertices, 3));
	geometry.setIndex(solid.indices);
	geometry.computeVertexNormals();
	const material = new THREE.MeshStandardMaterial({
		color,
		metalness: 0.15,
		roughness: 0.55,
		side: THREE.DoubleSide,
		polygonOffset: true,
		polygonOffsetFactor: 1,
		polygonOffsetUnits: 1,
	});
	const mesh = new THREE.Mesh(geometry, material);
	const edges = new THREE.EdgesGeometry(geometry, EDGE_ANGLE_DEGREES);
	mesh.add(new THREE.LineSegments(edges, new THREE.LineBasicMaterial({ color: edge_color })));
	return mesh;
}

function get_edge_color() {
	return new THREE.Color(get_css_color("--ink-gray-7", "#374151"));
}

export function get_css_color(name, fallback) {
	const value = getComputedStyle(document.documentElement).getPropertyValue(name).trim();
	return value || fallback;
}
