/**
 * Which setup step to show — pure logic, so it can be tested without a DOM.
 *
 * The screen never decides the order itself: the device's readiness report names
 * the ONE action still missing, and this maps it to the step that owns it. That
 * keeps the wizard and the finish gate reading the same truth (a wizard that
 * invents its own order drifts from the server the first time a step changes).
 */

export const SETUP_STEP_KEYS = ['license', 'till', 'printer', 'catalog', 'ready'] as const;
export type SetupStepKey = (typeof SETUP_STEP_KEYS)[number];

/** Which step an outstanding action belongs to. */
export const ACTION_STEP: Record<string, SetupStepKey> = {
  activate_license: 'license',
  // A first install has no branch and no counter: naming the counter creates the
  // pharmacy's one branch at the same time, so both actions are this one screen.
  create_branch: 'till',
  create_owner: 'till',
  create_till: 'till',
  set_printer: 'printer',
  test_print: 'printer',
  import_catalog: 'catalog',
  // The recovery key is shown once, during the desktop wizard; if it is still
  // missing at the end, the final screen is where the owner is told.
  export_backup_key: 'ready',
  // Credentials the vendor supplies: a warning on the final screen, not a step.
  contact_supplier: 'ready',
};

/** The step to show for a readiness report's `next_action` (null = all clear). */
export function stepForNextAction(nextAction: string | null | undefined): SetupStepKey {
  if (!nextAction) return 'ready';
  return ACTION_STEP[nextAction] ?? 'ready';
}

export function stepIndex(step: SetupStepKey): number {
  return SETUP_STEP_KEYS.indexOf(step);
}
