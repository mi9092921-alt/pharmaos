/**
 * What the till screen decides, kept out of the component so it can be tested.
 *
 * The screen's whole job is to say something true about a device it cannot see:
 * is the gateway on, does the file it reads match the tills in the registry, is
 * a change possible at all, and what happens if this operator deactivates the
 * till in front of them. Every one of those is a decision over the status
 * payload, and every one of them has a wrong-but-plausible answer that would
 * make a manager relax when they should not (a green badge over a file nobody
 * could read). So the decisions live here, as functions of the payload only,
 * and the page just renders them.
 *
 * Design: docs/multi-till-lan-design-ar.md §6-§7.
 */
import type { TillGatewayStatus, TillStatusRow } from './api';

/** The one word at the top of the screen. Derived by the API, never guessed here. */
export type GatewayState = 'RUNNING' | 'DEGRADED' | 'STOPPED' | 'UNKNOWN';

export type Tone = 'ok' | 'warn' | 'danger' | 'muted';

/** Only RUNNING is green. Everything else says so, with its reason. */
export function toneOf(state: GatewayState): Tone {
  switch (state) {
    case 'RUNNING':
      return 'ok';
    case 'DEGRADED':
      return 'danger';
    case 'STOPPED':
      return 'muted';
    case 'UNKNOWN':
      return 'warn';
  }
}

/** The state the API derived for this request. */
export function stateOf(status: TillGatewayStatus): GatewayState {
  return status.state.name;
}

/** Why it is not RUNNING, or null when it is. */
export function reasonOf(status: TillGatewayStatus): string | null {
  return status.state.reason;
}

export type HelperState = 'installed' | 'missing' | 'not_executable';
export type ConfigState = 'allowlist' | 'serve_nobody' | 'missing' | 'unreadable';
export type RegistryState = 'ok' | 'invalid';
export type EdgeState = 'admitted' | 'not_admitted' | 'unknown';
export type DeactivationKind = 'allowed' | 'already_inactive' | 'last_active';

/** The helper row: installed is not the same as runnable. */
export function helperStateOf(status: TillGatewayStatus): HelperState {
  if (!status.helper.installed) return 'missing';
  return status.helper.executable ? 'installed' : 'not_executable';
}

/**
 * The config row, from the mode the API read off disk.
 *
 * `serve_nobody` is a decision (LAN access off), not a fault; `missing` and
 * `unreadable` are the two states where the screen must not claim to know who
 * is admitted.
 */
export function configStateOf(status: TillGatewayStatus): ConfigState {
  return status.config.mode;
}

export function registryStateOf(status: TillGatewayStatus): RegistryState {
  return status.registry.invalid.length > 0 ? 'invalid' : 'ok';
}

/**
 * Whether this till's address is admitted by the file the gateway reads *now*.
 *
 * Per row, so the operator can see which counter the divergence is about instead
 * of a list of addresses they have to map back by hand.
 */
export function edgeStateOf(status: TillGatewayStatus, till: TillStatusRow): EdgeState {
  const mode = status.config.mode;
  if (mode === 'missing' || mode === 'unreadable') return 'unknown';
  const admits = status.config.admits ?? [];
  return admits.includes(till.client_address) ? 'admitted' : 'not_admitted';
}

/**
 * What deactivating this till would do.
 *
 * `last_active` is the 409 the API enforces: a till edit can never leave the
 * gateway serving nobody. The screen says so before the click, and points at the
 * LAN-access switch, which is the supported way to serve nobody.
 */
export function deactivationOf(status: TillGatewayStatus, till: TillStatusRow): DeactivationKind {
  if (!till.is_active) return 'already_inactive';
  if (status.counts.active <= 1) return 'last_active';
  return 'allowed';
}

/** The two directions of a divergence, with counts, or null when in sync. */
export function divergenceOf(
  status: TillGatewayStatus,
): { stray: string[]; missing: string[] } | null {
  if (status.divergence.state !== 'diverged') return null;
  return {
    stray: status.divergence.admitted_not_in_registry,
    missing: status.divergence.in_registry_not_admitted,
  };
}

/** How many addresses the file admits, for the config line. */
export function admittedCount(status: TillGatewayStatus): number {
  return status.config.admits?.length ?? 0;
}

/**
 * Where the gateway secret lives. The API checks this on every status request;
 * the screen only has to name the answer. `unknown` is never a pass: a device
 * that cannot say where its secret is has not shown that it is safe.
 */
export function secretStateOf(status: TillGatewayStatus): 'ok' | 'too_open' | 'unknown' {
  const state = status.secret?.state;
  if (state === 'ok' || state === 'too_open') return state;
  return 'unknown';
}
