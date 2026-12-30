/** @vitest-environment jsdom */

import { cleanup, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it } from 'vitest';

import { Modal } from './modal';

describe('Modal autofocus', () => {
  afterEach(cleanup);

  it('leaves focus on the field that asked for it', () => {
    render(
      <Modal open onClose={() => {}} title="t">
        <button type="button">first</button>
        <input aria-label="cash" autoFocus />
      </Modal>,
    );
    expect(document.activeElement).toBe(screen.getByLabelText('cash'));
  });

  it('falls back to the first focusable control', () => {
    render(
      <Modal open onClose={() => {}} title="t">
        <button type="button">first</button>
      </Modal>,
    );
    expect(document.activeElement?.textContent).toBe('first');
  });
});
