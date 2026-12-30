import { render, screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';

import { EmptyState, Field, Ltr, PageHeader, Stat } from './index';

describe('design-system primitives', () => {
  it('associates field labels and exposes validation errors', () => {
    render(
      <Field label="Medicine" htmlFor="medicine" error="Required">
        <input id="medicine" />
      </Field>,
    );
    expect(screen.getByLabelText('Medicine')).toBeInTheDocument();
    expect(screen.getByRole('alert')).toHaveTextContent('Required');
  });

  it('renders numeric stats and an RTL-safe LTR island', () => {
    render(
      <>
        <Stat label="Stock" value="۱۲" />
        <Ltr>EGP 12.50</Ltr>
      </>,
    );
    expect(screen.getByText('۱۲')).toHaveAttribute('data-numeric');
    expect(screen.getByText('EGP 12.50')).toHaveAttribute('dir', 'ltr');
  });

  it('renders page headers and empty states as semantic content', () => {
    render(
      <>
        <PageHeader title="Inventory" description="Branch stock" />
        <EmptyState title="Nothing here" description="Try another filter" />
      </>,
    );
    expect(screen.getByRole('heading', { name: 'Inventory' })).toBeInTheDocument();
    expect(screen.getByRole('heading', { name: 'Nothing here' })).toBeInTheDocument();
  });
});
