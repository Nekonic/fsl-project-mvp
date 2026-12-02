import type { ComponentChildren } from "preact";
import { cx } from "./classes";

export type CellKind = "text" | "num" | "end" | "mono" | "key" | "strong" | "wrap" | "nowrap" | "cut" | "break";

export interface Column<Row> {
  key: string;
  label: ComponentChildren;
  kind?: CellKind;
  cell: (row: Row, index: number) => ComponentChildren;
  title?: (row: Row) => string | undefined;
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
  stack?: boolean;
}

export const STACK_FROM_COLUMNS = 3;

function labelText(label: ComponentChildren): string | undefined {
  return typeof label === "string" && label ? label : undefined;
}

const VARIANT = { plain: "table", grid: "table-grid", compact: "table-compact" } as const;

function cellClass(kind: CellKind | undefined, shown: ComponentChildren): string | undefined {
  const blank = shown === null || shown === undefined || shown === false || shown === "";
  return cx(kind && kind !== "text" && `cell-${kind}`, blank && "is-blank") || undefined;
}

function Cell<Row>({ column, row, index }: { column: Column<Row>; row: Row; index: number }) {
  const shown = column.cell(row, index);
  return <td class={cellClass(column.kind, shown)} title={column.title?.(row)} data-label={labelText(column.label)}>{shown}</td>;
}

export function Table<Row>({ columns, rows, rowKey, variant = "plain", empty, foot, onRow, selected, muted, scroll = true, stack }: TableProps<Row>) {
  if (!rows.length && empty !== undefined) return <p class="empty">{empty}</p>;
  const table = (
    <table class={cx(VARIANT[variant], (stack ?? columns.length >= STACK_FROM_COLUMNS) && "table-stack")}>
      <thead>
        <tr>{columns.map((column) => <th key={column.key} class={column.kind === "num" || column.kind === "end" ? "cell-end" : undefined}>{column.label}</th>)}</tr>
      </thead>
      <tbody>
        {rows.map((row, index) => (
          <tr key={rowKey(row, index)} data-link={onRow ? "" : undefined} aria-selected={selected ? selected(row) : undefined}
            class={muted?.(row) ? "is-muted" : undefined} onClick={onRow ? () => onRow(row) : undefined}>
            {columns.map((column) => <Cell key={column.key} column={column} row={row} index={index} />)}
          </tr>
        ))}
      </tbody>
      {foot && <tfoot>{foot}</tfoot>}
    </table>
  );
  return scroll ? <div class={cx("table-scroll")}>{table}</div> : table;
}
