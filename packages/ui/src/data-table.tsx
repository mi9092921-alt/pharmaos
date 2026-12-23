import * as React from 'react';

import { cn } from './cn';

export interface DataTableColumn<T> {
  key: string;
  header: React.ReactNode;
  cell: (row: T) => React.ReactNode;
  className?: string;
}

export interface DataTableProps<T> extends React.TableHTMLAttributes<HTMLTableElement> {
  columns: readonly DataTableColumn<T>[];
  rows: readonly T[];
  getRowKey: (row: T, index: number) => React.Key;
  empty?: React.ReactNode;
  /** Compact spreadsheet mode for operational tables with many columns. */
  dense?: boolean;
  containerClassName?: string;
}

export function DataTable<T>({
  columns,
  rows,
  getRowKey,
  empty,
  dense = false,
  containerClassName,
  className,
  ...props
}: DataTableProps<T>) {
  return (
    <div
      className={cn(
        'overflow-x-auto rounded-[var(--radius-md)] border border-border',
        dense && 'data-grid-container',
        containerClassName,
      )}
    >
      <table
        className={cn('w-full text-sm', dense && 'data-grid-spreadsheet', className)}
        {...props}
      >
        <thead>
          <tr className="border-b border-border bg-surface text-xs text-muted-text">
            {columns.map((column) => (
              <th
                key={column.key}
                scope="col"
                className={cn(
                  'whitespace-nowrap text-start font-semibold',
                  dense ? 'px-2 py-1.5' : 'p-3',
                  column.className,
                )}
              >
                {column.header}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.length === 0 ? (
            <tr>
              <td colSpan={columns.length} className="p-8 text-center text-sm text-muted-text">
                {empty}
              </td>
            </tr>
          ) : (
            rows.map((row, index) => (
              <tr
                key={getRowKey(row, index)}
                className="border-b border-border/60 last:border-0 hover:bg-surface/60"
              >
                {columns.map((column) => (
                  <td
                    key={column.key}
                    className={cn(dense ? 'px-2 py-1.5' : 'p-3', 'align-middle', column.className)}
                  >
                    {column.cell(row)}
                  </td>
                ))}
              </tr>
            ))
          )}
        </tbody>
      </table>
    </div>
  );
}
