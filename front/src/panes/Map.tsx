import type cytoscapeFactory from "cytoscape";
import type { Core, ElementDefinition, NodeSingular, StylesheetJson } from "cytoscape";
import { useEffect, useRef, useState } from "preact/hooks";
import { useResource } from "../api/hooks";
import { usePaneShownAgain } from "../router";
import { errorText, hasString, t } from "../strings";
import { MapFrame, Pane } from "../ui";
import type { PaneProps } from "./types";

export interface MapZone {
  id: string;
  caption: string;
  subnet: string;
  owner?: string;
  box: [number, number, number, number];
  shift?: number;
}

export interface MapNode {
  id: string;
  kind: string;
  name?: string;
  zone?: string;
  x?: number;
  y?: number;
  label?: string;
  text?: string;
  more?: number;
}

export interface MapEdge {
  id: string;
  kind: string;
  source: string;
  target: string;
  route?: Array<[number, number]>;
  start?: [number, number];
  end?: [number, number];
}

export interface LearnerMap {
  zones: MapZone[];
  nodes: MapNode[];
  edges: MapEdge[];
}

const MARGIN = 24;
const ZOOM_IN = 1.25;
const ZOOM_OUT = 0.8;
const MAX_SCALE = 1.5;
const ZONE_CAPTIONS = ["internet", "dmz", "web", "database", "mgmt"];

export interface Tone {
  fill: string;
  ink: string;
}

export interface Palette {
  tones: Record<string, Tone>;
  outside: Tone;
  card: string;
  link: string;
  lit: string;
  ink: string;
  address: string;
  sans: string;
  text: number;
  zoneText: number;
  addressText: number;
  nameLine: number;
  addressLine: number;
  boxPadX: number;
  boxPadY: number;
  boxRadius: number;
  zoneRadius: number;
  zonePad: number;
  titleGap: number;
  routeRadius: number;
  switchSize: number;
  litOpacity: number;
  litPad: number;
  linkWidth: number;
  litWidth: number;
  measure: (text: string, size: number, weight: number) => number;
}

function token(style: CSSStyleDeclaration, name: string): string {
  return style.getPropertyValue(name).trim();
}

function amount(style: CSSStyleDeclaration, name: string): number {
  return Number.parseFloat(token(style, name));
}

function measurer(sans: string): Palette["measure"] {
  const context = document.createElement("canvas").getContext?.("2d") ?? null;
  return (text, size, weight) => {
    if (!context) return text.length * size * 0.6;
    context.font = `${weight} ${size}px ${sans}`;
    return context.measureText(text).width;
  };
}

function paletteOf(element: Element): Palette {
  const style = getComputedStyle(element);
  const sans = token(style, "--font-sans").replace(/'/g, "");
  const tone = (name: string): Tone => ({ fill: token(style, `--map-${name}-fill`), ink: token(style, `--map-${name}-ink`) });
  return {
    tones: Object.fromEntries(ZONE_CAPTIONS.map((caption) => [caption, tone(caption)])),
    outside: tone("outside"),
    card: token(style, "--map-card"),
    link: token(style, "--map-link"),
    lit: token(style, "--map-lit"),
    ink: token(style, "--map-ink"),
    address: token(style, "--map-address"),
    sans,
    text: amount(style, "--map-text"),
    zoneText: amount(style, "--map-zone-text"),
    addressText: amount(style, "--map-address-text"),
    nameLine: amount(style, "--map-name-line"),
    addressLine: amount(style, "--map-address-line"),
    boxPadX: amount(style, "--map-box-pad-x"),
    boxPadY: amount(style, "--map-box-pad-y"),
    boxRadius: amount(style, "--map-box-radius"),
    zoneRadius: amount(style, "--map-zone-radius"),
    zonePad: amount(style, "--map-zone-pad"),
    titleGap: amount(style, "--map-title-gap"),
    routeRadius: amount(style, "--map-route-radius"),
    switchSize: amount(style, "--map-switch-size"),
    litOpacity: amount(style, "--map-lit-opacity"),
    litPad: amount(style, "--map-lit-pad"),
    linkWidth: amount(style, "--map-link-width"),
    litWidth: amount(style, "--map-lit-width"),
    measure: measurer(sans),
  };
}

export function zoneTitle(zone: MapZone): string {
  const key = `topology.zone.${zone.caption}`;
  return hasString(key) ? t(key, { owner: zone.owner ?? "" }) : zone.caption;
}

export function zoneCaption(zone: MapZone): string {
  return [zoneTitle(zone), zone.subnet].filter(Boolean).join(" ");
}

export function nodeLabel(node: MapNode): string {
  if (node.kind === "address") return node.more ? t("topology.address_more", { address: node.text ?? "", more: node.more }) : node.text ?? "";
  const key = node.kind === "sensor" ? "topology.sensor" : `topology.name.${node.name ?? ""}`;
  return hasString(key) ? t(key) : node.name ?? "";
}

function bends(route: Array<[number, number]>, from: { x: number; y: number }, to: { x: number; y: number }) {
  const dx = to.x - from.x;
  const dy = to.y - from.y;
  const length = Math.hypot(dx, dy) || 1;
  return route.map(([x, y]) => ({
    weight: ((x - from.x) * dx + (y - from.y) * dy) / (length * length),
    distance: ((y - from.y) * dx - (x - from.x) * dy) / length,
  }));
}

type Box = [number, number, number, number];

interface Device {
  node: MapNode;
  name: string;
  addresses: string[];
  zone: MapZone | undefined;
  box: Box;
  nameY: number;
  addressY: number;
}

function inside(zone: MapZone, x: number, y: number): boolean {
  const [x1, y1, x2, y2] = zone.box;
  return x >= x1 && x <= x2 && y >= y1 && y <= y2;
}

function zoneOf(map: LearnerMap, node: MapNode): MapZone | undefined {
  return map.zones.find((zone) => zone.id === node.zone) ?? map.zones.find((zone) => inside(zone, node.x ?? 0, node.y ?? 0));
}

function devicesOf(map: LearnerMap, palette: Palette, scale: number): Device[] {
  const name = palette.text * scale;
  const small = palette.addressText * scale;
  const nameLine = palette.nameLine * scale;
  const addressLine = palette.addressLine * scale;
  return map.nodes.filter((node) => node.kind !== "switch" && node.kind !== "address").map((node) => {
    const addresses = map.nodes.filter((one) => one.kind === "address" && one.id.startsWith(`address:${node.id}:`)).map(nodeLabel);
    const label = nodeLabel(node);
    const wide = Math.max(palette.measure(label, name, 700), ...addresses.map((text) => palette.measure(text, small, 400)));
    const tall = nameLine + addresses.length * addressLine;
    const x = node.x ?? 0;
    const y = node.y ?? 0;
    const halfWidth = wide / 2 + palette.boxPadX * scale;
    const halfHeight = tall / 2 + palette.boxPadY * scale;
    return {
      node, name: label, addresses, zone: zoneOf(map, node),
      box: [x - halfWidth, y - halfHeight, x + halfWidth, y + halfHeight],
      nameY: y - tall / 2 + nameLine / 2,
      addressY: y - tall / 2 + nameLine + (addresses.length * addressLine) / 2,
    };
  });
}

interface Heading {
  title: string;
  subnet: string;
  titleWidth: number;
  subnetWidth: number;
  width: number;
}

function headingOf(zone: MapZone, palette: Palette, scale: number): Heading {
  const title = zoneTitle(zone);
  const titleWidth = palette.measure(title, palette.zoneText * scale, 700);
  const subnetWidth = zone.subnet ? palette.measure(zone.subnet, palette.addressText * scale, 400) : 0;
  return { title, subnet: zone.subnet, titleWidth, subnetWidth, width: titleWidth + (subnetWidth ? subnetWidth + palette.titleGap / 2 * scale : 0) };
}

function bandOf(palette: Palette, scale: number): number {
  return (palette.titleGap * 1.5 + palette.nameLine) * scale;
}

function zoneBoxes(map: LearnerMap, devices: Device[], palette: Palette, scale: number): Map<string, Box> {
  const pad = palette.zonePad * scale;
  const grown = new Map(map.zones.map((zone) => {
    const held = devices.filter((device) => device.zone === zone).map((device) => device.box);
    const heading = headingOf(zone, palette, scale);
    const [x1, y1, x2, y2] = zone.box;
    const middle = (x1 + x2) / 2 + (zone.shift ?? 0);
    const half = heading.width / 2 + palette.zonePad * 1.5 * scale;
    return [zone.id, [
      Math.min(x1, middle - half, ...held.map((box) => box[0] - pad)),
      Math.min(y1, ...held.map((box) => box[1] - pad - bandOf(palette, scale))),
      Math.max(x2, middle + half, ...held.map((box) => box[2] + pad)),
      Math.max(y2, ...held.map((box) => box[3] + pad)),
    ] as Box] as const;
  }));
  return new Map(map.zones.map((zone) => {
    const [x1, , x2, y2] = grown.get(zone.id) as Box;
    const row = map.zones.filter((other) => other.box[1] === zone.box[1]);
    return [zone.id, [x1, Math.min(...row.map((other) => (grown.get(other.id) as Box)[1])), x2, y2] as Box];
  }));
}

function toneOf(palette: Palette, zone: MapZone | undefined): Tone {
  return (zone && palette.tones[zone.caption]) || palette.outside;
}

export function stretched(map: LearnerMap, band: number): LearnerMap {
  const tops = [...new Set(map.zones.map((zone) => zone.box[1]))];
  const down = (y: number) => y + band * tops.filter((top) => top < y).length;
  return {
    zones: map.zones.map((zone) => ({ ...zone, box: [zone.box[0], down(zone.box[1]), zone.box[2], down(zone.box[3])] })),
    nodes: map.nodes.map((node) => (node.y === undefined ? node : { ...node, y: down(node.y) })),
    edges: map.edges.map((edge) => (edge.route ? { ...edge, route: edge.route.map(([x, y]) => [x, down(y)] as [number, number]) } : edge)),
  };
}

export function elementsOf(given: LearnerMap, palette: Palette, scale = 1): ElementDefinition[] {
  const map = stretched(given, bandOf(palette, scale));
  const at = Object.fromEntries(map.nodes.map((node) => [node.id, { x: node.x ?? 0, y: node.y ?? 0 }]));
  const kinds = Object.fromEntries(map.nodes.map((node) => [node.id, node.kind]));
  const devices = devicesOf(map, palette, scale);
  const boxes = zoneBoxes(map, devices, palette, scale);
  const zones: ElementDefinition[] = map.zones.flatMap((zone) => {
    const [x1, y1, x2, y2] = boxes.get(zone.id) as Box;
    const heading = headingOf(zone, palette, scale);
    const middle = (zone.box[0] + zone.box[2]) / 2 + (zone.shift ?? 0);
    const titleY = y1 + (palette.titleGap + palette.nameLine / 2) * scale;
    const shown: ElementDefinition[] = [
      { group: "nodes", classes: "zone", position: { x: (x1 + x2) / 2, y: (y1 + y2) / 2 }, data: { id: `zone:${zone.id}`, width: x2 - x1, height: y2 - y1 } },
      { group: "nodes", classes: "zone-title", position: { x: middle - heading.width / 2 + heading.titleWidth / 2, y: titleY },
        data: { id: `title:${zone.id}`, label: heading.title } },
    ];
    if (heading.subnet) {
      shown.push({ group: "nodes", classes: "zone-subnet", position: { x: middle + heading.width / 2 - heading.subnetWidth / 2, y: titleY },
        data: { id: `subnet:${zone.id}`, label: heading.subnet } });
    }
    return shown;
  });
  const boxed: ElementDefinition[] = devices.flatMap((device) => {
    const [x1, y1, x2, y2] = device.box;
    const tone = toneOf(palette, device.zone);
    const shown: ElementDefinition[] = [{
      group: "nodes", classes: "device", position: { x: (x1 + x2) / 2, y: (y1 + y2) / 2 },
      data: { id: device.node.id, label: device.name, fill: tone.fill, ink: tone.ink, width: x2 - x1, height: y2 - y1,
        lift: device.nameY - (y1 + y2) / 2 },
    }];
    if (device.addresses.length) {
      shown.push({
        group: "nodes", classes: "address", position: { x: (x1 + x2) / 2, y: device.addressY },
        data: { id: `addresses:${device.node.id}`, label: device.addresses.join("\n") },
      });
    }
    return shown;
  });
  const switches: ElementDefinition[] = map.nodes.filter((node) => node.kind === "switch").map((node) => ({
    group: "nodes", classes: "switch", position: at[node.id], data: { id: node.id },
  }));
  const endpoint = (id: string, offset: [number, number] | undefined) =>
    offset && kinds[id] !== "switch" ? `${offset[0] * scale}px ${offset[1] * scale}px` : "outside-to-node";
  const edges: ElementDefinition[] = map.edges.map((edge) => {
    const from = at[edge.source] ?? { x: 0, y: 0 };
    const to = at[edge.target] ?? { x: 0, y: 0 };
    const route = edge.route ? bends(edge.route, from, to) : [];
    return {
      group: "edges", classes: edge.route ? `${edge.kind} routed` : edge.kind,
      data: {
        id: edge.id, source: edge.source, target: edge.target,
        weights: route.map((bend) => bend.weight), distances: route.map((bend) => bend.distance),
        start: endpoint(edge.source, edge.start), end: endpoint(edge.target, edge.end),
      },
    };
  });
  return [...zones, ...boxed, ...switches, ...edges];
}

export function stylesOf(palette: Palette, scale = 1): StylesheetJson {
  return [
    { selector: "node", style: { "font-family": palette.sans, "font-size": palette.text * scale, color: palette.ink, events: "no" } },
    { selector: "node.zone", style: {
      shape: "round-rectangle", "corner-radius": palette.zoneRadius * scale, width: "data(width)", height: "data(height)",
      "background-color": palette.card, "background-opacity": 1, "border-width": 0, "z-compound-depth": "bottom", "z-index": 0 } },
    { selector: "node.zone-title, node.zone-subnet", style: {
      width: 1, height: 1, "background-opacity": 0, "border-width": 0, label: "data(label)", "text-valign": "center", "text-halign": "center", "z-index": 1 } },
    { selector: "node.zone-title", style: { "font-size": palette.zoneText * scale, "font-weight": 700, color: palette.ink } },
    { selector: "node.zone-subnet", style: { "font-size": palette.addressText * scale, color: palette.address } },
    { selector: "node.device", style: {
      shape: "round-rectangle", "corner-radius": palette.boxRadius * scale, width: "data(width)", height: "data(height)",
      "background-color": "data(fill)", "border-width": 0, label: "data(label)", color: "data(ink)", "font-weight": 700,
      "text-valign": "center", "text-halign": "center", "text-margin-y": "data(lift)", "z-index": 10, events: "yes",
      "underlay-color": palette.lit, "underlay-padding": palette.litPad * scale, "underlay-opacity": 0, "underlay-shape": "round-rectangle" } },
    { selector: "node.address", style: {
      width: 1, height: 1, "background-opacity": 0, "border-width": 0, label: "data(label)", "text-wrap": "wrap",
      "text-valign": "center", "text-halign": "center", color: palette.address, "font-size": palette.addressText * scale,
      "line-height": palette.addressLine / palette.addressText, "z-index": 11 } },
    { selector: "node.switch", style: {
      shape: "ellipse", width: palette.switchSize * scale, height: palette.switchSize * scale, "background-color": palette.link,
      "border-width": 0, "z-index": 6, events: "yes" } },
    { selector: "node.device.lit", style: { "underlay-opacity": palette.litOpacity } },
    { selector: "node.switch.lit", style: { "background-color": palette.lit } },
    { selector: "edge", style: { width: palette.linkWidth * scale, "curve-style": "straight", "line-color": palette.link,
      "z-index": 5, "source-endpoint": "data(start)", "target-endpoint": "data(end)", "line-cap": "round", events: "no" } },
    { selector: "edge.lit", style: { "line-color": palette.lit, width: palette.litWidth * scale, "z-index": 6 } },
    { selector: "edge.routed", style: {
      "curve-style": "segments", "edge-distances": "node-position", "segment-weights": "data(weights)",
      "segment-distances": "data(distances)", "segment-radii": palette.routeRadius * scale, "radius-type": "arc-radius" } },
  ] as unknown as StylesheetJson;
}

function asMap(said: unknown): LearnerMap | null {
  const map = said as Partial<LearnerMap> | undefined;
  if (!map || !Array.isArray(map.nodes) || !Array.isArray(map.zones) || !Array.isArray(map.edges) || !map.nodes.length) return null;
  return map as LearnerMap;
}

export function zonesApart(given: LearnerMap, palette: Palette, scale: number): boolean {
  const map = stretched(given, bandOf(palette, scale));
  const boxes = [...zoneBoxes(map, devicesOf(map, palette, scale), palette, scale).values()];
  const gap = palette.zonePad * scale;
  return boxes.every((one, at) => boxes.slice(at + 1).every((other) =>
    one[2] + gap <= other[0] || other[2] + gap <= one[0] || one[3] + gap <= other[1] || other[3] + gap <= one[1]));
}

export function fittingScale(map: LearnerMap, palette: Palette, wanted: number): number {
  let scale = wanted;
  while (scale > 1 && !zonesApart(map, palette, scale)) scale = Math.max(1, scale - 0.05);
  return scale;
}

export function readableScale(fitZoom: number): number {
  return Math.min(MAX_SCALE, Math.max(1, 1 / fitZoom));
}

function laidOut(cy: Core, map: LearnerMap, palette: Palette): void {
  const place = (scale: number) => {
    cy.batch(() => {
      cy.elements().remove();
      cy.add(elementsOf(map, palette, scale));
      cy.style(stylesOf(palette, scale));
    });
    cy.fit(undefined, MARGIN);
  };
  let scale = 1;
  place(scale);
  for (let step = 0; step < 3; step += 1) {
    const next = readableScale(cy.zoom() * scale) * scale;
    if (Math.abs(next - scale) < 0.02) break;
    const fitting = fittingScale(map, palette, Math.min(MAX_SCALE, next));
    if (Math.abs(fitting - scale) < 0.02) break;
    scale = fitting;
    place(scale);
  }
}

function drawn(cytoscape: typeof cytoscapeFactory, container: HTMLElement, map: LearnerMap): Core {
  const palette = paletteOf(container);
  const cy = cytoscape({
    container, elements: [], style: stylesOf(palette), layout: { name: "preset" },
    autoungrabify: true, autounselectify: true, boxSelectionEnabled: false, minZoom: 0.3, maxZoom: 2.5,
  });
  const lit = (node: NodeSingular, on: boolean) => {
    node.closedNeighborhood().toggleClass("lit", on);
  };
  cy.on("mouseover", "node.device, node.switch", (event) => lit(event.target as NodeSingular, true));
  cy.on("mouseout", "node.device, node.switch", (event) => lit(event.target as NodeSingular, false));
  laidOut(cy, map, palette);
  cy.scratch("relayout", () => laidOut(cy, map, palette));
  return cy;
}

function textOf(map: LearnerMap): string {
  return [...map.zones.flatMap((zone) => [zoneTitle(zone), zone.subnet]), ...map.nodes.map(nodeLabel)].join("");
}

async function fontsReady(element: Element, text: string): Promise<void> {
  const sans = getComputedStyle(element).getPropertyValue("--font-sans").trim();
  try {
    await Promise.all(["400", "700"].map((weight) => document.fonts.load(`${weight} 14px ${sans}`, text)));
  } catch {
    return;
  }
}

export function TopologyView({ map }: { map: LearnerMap }) {
  const canvas = useRef<HTMLDivElement>(null);
  const view = useRef<Core | null>(null);

  useEffect(() => {
    const container = canvas.current;
    if (!container) return undefined;
    let gone = false;
    let resized: ResizeObserver | undefined;
    void Promise.all([import("cytoscape"), fontsReady(container, textOf(map))]).then(([{ default: cytoscape }]) => {
      if (gone) return;
      const cy = drawn(cytoscape, container, map);
      view.current = cy;
      resized = new ResizeObserver(() => {
        if (container.clientWidth === 0) return;
        cy.resize();
        (cy.scratch("relayout") as () => void)();
      });
      resized.observe(container);
    });
    return () => {
      gone = true;
      resized?.disconnect();
      view.current?.destroy();
      view.current = null;
    };
  }, [map]);

  const zoom = (by: number) => {
    const cy = view.current;
    if (!cy) return;
    const level = Math.min(cy.maxZoom(), Math.max(cy.minZoom(), cy.zoom() * by));
    cy.zoom({ level, renderedPosition: { x: cy.width() / 2, y: cy.height() / 2 } });
  };

  return (
    <MapFrame canvasRef={canvas}
      zoomIn={{ label: t("topology.zoom_in"), onClick: () => zoom(ZOOM_IN) }}
      zoomOut={{ label: t("topology.zoom_out"), onClick: () => zoom(ZOOM_OUT) }} />
  );
}

export function MapPane({ round }: PaneProps) {
  const topology = useResource("/api/rounds/{round_id}/topology/", { params: { round_id: round } });
  usePaneShownAgain("map", topology.reload);
  const [map, setMap] = useState<LearnerMap | null>(null);
  useEffect(() => setMap(asMap(topology.data)), [topology.data]);
  return (
    <Pane scroll={false}>
      {map
        ? <TopologyView map={map} />
        : (
          <MapFrame message={topology.error ? t("topology.unread", { reason: errorText(topology.error) }) : topology.loading ? t("topology.loading") : t("topology.empty")} />
        )}
    </Pane>
  );
}
