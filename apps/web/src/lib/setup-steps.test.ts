import { describe, expect, it } from 'vitest';

import { SETUP_STEP_KEYS, stepForNextAction, stepIndex } from './setup-steps';

/**
 * The setup screen shows the step the DEVICE says is next, never a fixed order of
 * its own — these tests pin that mapping, because a wizard that drifts from the
 * server is how a person ends up on a green screen with an unfinished install.
 */
describe('setup steps', () => {
  it('opens on the licence when that is what the device is missing', () => {
    expect(stepForNextAction('activate_license')).toBe('license');
  });

  it('maps every readiness action to the step that fixes it', () => {
    expect(stepForNextAction('create_till')).toBe('till');
    // A fresh install has no branch either; the counter screen makes both.
    expect(stepForNextAction('create_branch')).toBe('till');
    expect(stepForNextAction('create_owner')).toBe('till');
    expect(stepForNextAction('set_printer')).toBe('printer');
    expect(stepForNextAction('test_print')).toBe('printer');
    expect(stepForNextAction('import_catalog')).toBe('catalog');
  });

  it('ends on the verdict when nothing is left, including for vendor warnings', () => {
    expect(stepForNextAction(null)).toBe('ready');
    expect(stepForNextAction(undefined)).toBe('ready');
    expect(stepForNextAction('contact_supplier')).toBe('ready');
    expect(stepForNextAction('export_backup_key')).toBe('ready');
  });

  it('never hides the screen on an action it does not know', () => {
    // A new server-side action must land on the final screen, where the owner
    // sees the open checks — not on step 1 of 5 that they already finished.
    expect(stepForNextAction('something_new')).toBe('ready');
  });

  it('numbers the steps in the order they are shown', () => {
    expect(SETUP_STEP_KEYS.map(stepIndex)).toEqual([0, 1, 2, 3, 4]);
  });
});
