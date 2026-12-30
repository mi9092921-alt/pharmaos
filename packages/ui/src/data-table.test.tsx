import { render, screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';

import { DataTable } from './data-table';

describe('DataTable', () => {
  it('renders semantic headers and cells', () => {
    render(
      <DataTable
        columns={[{ key: 'name', header: 'Name', cell: (row: { name: string }) => row.name }]}
        rows={[{ name: 'Paracetamol' }]}
        getRowKey={(row) => row.name}
      />,
    );
    expect(screen.getByRole('columnheader', { name: 'Name' })).toBeInTheDocument();
    expect(screen.getByRole('cell', { name: 'Paracetamol' })).toBeInTheDocument();
  });

  it('renders the empty state inside the table body', () => {
    render(
      <DataTable
        columns={[{ key: 'name', header: 'Name', cell: (row: { name: string }) => row.name }]}
        rows={[]}
        getRowKey={(row) => row.name}
        empty="No medicines"
      />,
    );
    expect(screen.getByText('No medicines')).toBeInTheDocument();
  });
});
