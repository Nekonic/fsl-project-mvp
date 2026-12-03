import type { ComponentChildren } from "preact";
import { cx } from "./classes";

export type CellKind = "text" | "num" | "end" | "mono" | "key" | "strong" | "wrap" | "nowrap" | "cut" | "break";

export interface Column<Row> {
  key: string;
  label: ComponentChildren;
  kind?: CellKind;
  cell: (row: Row, index: number) => ComponentChildren;
  title?: (row: Row) => string | undefined;
  span?: (row: Row) => number;
}

export interface TableProps<Row> {
  columns: Column<Row>[];
  rows: Row[];
  rowKey: (row: Row, index: number) => string | number;
  variant?: "plain" | "grid" | "compact";
  empty?: ComponentChildren;
  foot?: ComponentChildren;
  onRow?: (row: Row) => void;
  selected?: (row: Row) => boolean;
  muted?: (row: Row) => boolean;
  scroll?: boolean;
}

const VARIANT = { plain: "table", grid: "table-grid", compact: "table-compact" } as const;

function cellClass(kind: CellKind | undefined): string | undefined {
  return kind && kind !== "text" ? `cell-${kind}` : undefined;
}

function Cell<Row>({ column, row, index }: { column: Column<Row>; row: Row; index: number }) {
  const span = column.span?.(row) ?? 1;
  return <td class={cellClass(column.kind)} title={column.title?.(row)} colSpan={span > 1 ? span : undefined}>{column.cell(row, index)}</td>;
}

function shownColumns<Row>(columns: Column<Row>[], row: Row): Column<Row>[] {
  const shown: Column<Row>[] = [];
  let covered = 0;
  for (const column of columns) {
    if (covered > 0) {
      covered -= 1;
      continue;
    }
    shown.push(column);
    covered = Math.max(1, column.span?.(row) ?? 1) - 1;
  }
  return shown;
}

export function Table<Row>({ columns, rows, rowKey, variant = "plain", empty, foot, onRow, selected, muted, scroll = true }: TableProps<Row>) {
  if (!rows.length && empty !== undefined) return <p class="empty">{empty}</p>;
  const table = (
    <table class={VARIANT[variant]}>
      <thead>
        <tr>{columns.map((column) => <th key={column.key} class={column.kind === "num" || column.kind === "end" ? "cell-end" : undefined}>{column.label}</th>)}</tr>
      </thead>
      <tbody>
        {rows.map((row, index) => (
          <tr key={rowKey(row, index)} data-link={onRow ? "" : undefined} aria-selected={selected ? selected(row) : undefined}
            class={muted?.(row) ? "is-muted" : undefined} onClick={onRow ? () => onRow(row) : undefined}>
            {shownColumns(columns, row).map((column) => <Cell key={column.key} column={column} row={row} index={index} />)}
          </tr>
        ))}
      </tbody>
      {foot && <tfoot>{foot}</tfoot>}
    </table>
  );
  return scroll ? <div class={cx("table-scroll")}>{table}</div> : table;
}
