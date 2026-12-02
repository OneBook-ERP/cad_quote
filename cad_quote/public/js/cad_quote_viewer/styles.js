const STYLE_ID = "cad-quote-viewer-styles";
const STYLES = `
.cq-preview { display: flex; flex-direction: column; gap: var(--padding-md, 12px); padding: 4px 0; }
.cq-assemblies { align-self: flex-start; }
.cq-assembly-notes { display: flex; flex-wrap: wrap; gap: 6px; align-items: center; }
.cq-drawing { color: var(--ink-gray-7); font-weight: 500; margin-right: 6px; }
.cq-panels { display: grid; gap: var(--padding-md, 12px); grid-template-columns: repeat(auto-fit, minmax(320px, 1fr)); }
.cq-panel { border: 1px solid var(--outline-gray-2); border-radius: var(--border-radius-md, 8px);
	background: var(--surface-base); display: flex; flex-direction: column; min-width: 0; }
.cq-panel-head { display: flex; align-items: center; justify-content: space-between; gap: 6px;
	padding: 6px 8px 6px 12px; border-bottom: 1px solid var(--outline-gray-1); min-height: 40px; }
.cq-panel-title { font-weight: 600; color: var(--ink-gray-8); }
.cq-panel-tools { display: flex; align-items: center; gap: 2px; flex-wrap: wrap; }
.cq-panel-body { position: relative; height: 420px; overflow: hidden; background: var(--surface-gray-1);
	border-radius: 0 0 var(--border-radius-md, 8px) var(--border-radius-md, 8px); }
.cq-panel-body > canvas { display: block; }
.cq-skeleton { width: 100%; height: 100%; min-height: 120px; }
.cq-message { padding: 12px; }
.cq-hover-label { position: absolute; pointer-events: none; padding: 2px 8px; border-radius: 6px;
	background: var(--surface-gray-10); color: var(--ink-base, #fff); font-size: 12px; white-space: nowrap; }
.cq-image-viewport { position: absolute; inset: 0; overflow: hidden; cursor: grab; touch-action: none;
	background: #ffffff; }
.cq-image-viewport:active { cursor: grabbing; }
.cq-image { position: absolute; left: 0; top: 0; max-width: none; transform-origin: 0 0; user-select: none; }
.cq-page-select { width: auto; height: 28px; margin-right: 4px; }
.cq-bom { overflow-x: auto; }
.cq-bom-table { margin: 0; }
.cq-bom-table tr[data-solid] { cursor: default; }
.cq-bom-table tr.cq-active > td { background: var(--surface-blue-2); }
.cq-swatch { display: inline-block; width: 12px; height: 12px; border-radius: 3px;
	border: 1px solid var(--outline-gray-3); vertical-align: middle; }
`;

export function add_styles() {
	if (document.getElementById(STYLE_ID)) {
		return;
	}
	$(`<style id="${STYLE_ID}">${STYLES}</style>`).appendTo(document.head);
}
