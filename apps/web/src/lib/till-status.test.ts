/**
 * The till screen's decisions, pinned.
 *
 * These are the cases that used to have a plausible wrong answer: a gateway
 * that is off looking healthy, a config nobody could read looking healthy, a
 * helper that exists but cannot run looking ready, and a deactivation that the
 * API will refuse looking like any other.
 */
import { describe, expect, it } from 'vitest';

import type { TillGatewayStatus, TillStatusRow } from './api';
import {
  admittedCount,
  configStateOf,
  deactivationOf,
  divergenceOf,
  edgeStateOf,
  helperStateOf,
  reasonOf,
  registryStateOf,
  secretStateOf,
  stateOf,
  toneOf,
} from './till-status';

function till(overrides: Partial<TillStatusRow> = {}): TillStatusRow {
  return {
    id: 'till-1',
    branch_id: 'branch-1',
    code: 'T01',
    label: 'كاشير 1',
    client_address: '192.168.1.50',
    is_active: true,
    created_at: '2026-12-11T00:00:00+00:00',
    printer: null,
    last_activity: null,
    ...overrides,
  };
}

function status(overrides: Partial<TillGatewayStatus> = {}): TillGatewayStatus {
  const base: TillGatewayStatus = {
    gateway: {
      enabled: true,
      listen: '0.0.0.0:9443',
      web_upstream: '127.0.0.1:3000',
      lan_access: 'on',
      lan_access_updated_at: null,
    },
    helper: {
      path: 'C:/ProgramData/PharmaOS/till-gateway/pharmaos-till-gateway.cmd',
      installed: true,
      executable: true,
      timeout_seconds: 30,
    },
    config: {
      path: 'C:/ProgramData/PharmaOS/caddy/Caddyfile.tills',
      exists: true,
      written_at: '2026-12-11T00:00:00+00:00',
      mode: 'allowlist',
      admits: ['192.168.1.50'],
    },
    registry: { admits: ['192.168.1.50'], invalid: [] },
    secret: {
      state: 'ok',
      detail: 'the secret is handed to Caddy through the environment',
      path: 'C:/ProgramData/PharmaOS/caddy/Caddyfile.tills',
    },
    divergence: {
      state: 'in_sync',
      admitted_not_in_registry: [],
      in_registry_not_admitted: [],
    },
    last_apply: {
      action: 'till.gateway_applied',
      at: '2026-12-11T00:00:00+00:00',
      actor: 'owner',
      addresses: ['192.168.1.50'],
      reloaded: true,
      lan_access: null,
    },
    process: {
      known: true,
      problem: null,
      phase: 'running',
      pid: 4242,
      started_at: '2026-12-11T00:00:00+00:00',
      config_sha256: 'a'.repeat(64),
      observed_at: '2026-12-11T00:00:00+00:00',
      last_validation: { at: '2026-12-11T00:00:00+00:00', ok: true, detail: null },
      last_apply: { at: '2026-12-11T00:00:00+00:00', outcome: 'restarted', detail: null },
    },
    state: { name: 'RUNNING', reason: null },
    change_blocked: null,
    tills: [till()],
    counts: { total: 1, active: 1 },
    device_default: { printer_host: null, printer_port: 9100 },
  };
  return { ...base, ...overrides };
}

describe('the four states', () => {
  it('reads the state the API derived, and gives only RUNNING a green tone', () => {
    expect(stateOf(status())).toBe('RUNNING');
    expect(toneOf('RUNNING')).toBe('ok');
    expect(toneOf('DEGRADED')).toBe('danger');
    expect(toneOf('STOPPED')).toBe('muted');
    expect(toneOf('UNKNOWN')).toBe('warn');
  });

  it('carries the reason through instead of inventing one', () => {
    expect(reasonOf(status())).toBeNull();
    const degraded = status({
      state: { name: 'DEGRADED', reason: 'config_changed_since_start' },
    });
    expect(stateOf(degraded)).toBe('DEGRADED');
    expect(reasonOf(degraded)).toBe('config_changed_since_start');
  });

  it('never turns an unknown into a pass', () => {
    const unknown = status({ state: { name: 'UNKNOWN', reason: 'state_unreadable' } });
    expect(toneOf(stateOf(unknown))).not.toBe('ok');
  });
});

describe('the helper row', () => {
  it('distinguishes missing from not executable', () => {
    expect(helperStateOf(status())).toBe('installed');
    expect(
      helperStateOf(
        status({ helper: { ...status().helper, installed: false, executable: false } }),
      ),
    ).toBe('missing');
    expect(helperStateOf(status({ helper: { ...status().helper, executable: false } }))).toBe(
      'not_executable',
    );
  });
});

describe('the config and registry rows', () => {
  it('passes the file mode through, including the two unknown ones', () => {
    expect(configStateOf(status())).toBe('allowlist');
    for (const mode of ['serve_nobody', 'missing', 'unreadable'] as const) {
      expect(configStateOf(status({ config: { ...status().config, mode, admits: null } }))).toBe(
        mode,
      );
    }
  });

  it('counts the addresses the file admits', () => {
    expect(admittedCount(status())).toBe(1);
    expect(
      admittedCount(status({ config: { ...status().config, mode: 'serve_nobody', admits: null } })),
    ).toBe(0);
  });

  it('flags a till address the gateway cannot match', () => {
    expect(registryStateOf(status())).toBe('ok');
    expect(
      registryStateOf(
        status({ registry: { admits: [], invalid: [{ code: 'T01', address: 'front-desk' }] } }),
      ),
    ).toBe('invalid');
  });
});

describe('per-row edge state', () => {
  it('says whether this till is admitted right now', () => {
    expect(edgeStateOf(status(), till())).toBe('admitted');
    expect(edgeStateOf(status(), till({ client_address: '192.168.1.51' }))).toBe('not_admitted');
  });

  it('is unknown, not "not admitted", when the file could not be read', () => {
    const unreadable = status({
      config: { ...status().config, mode: 'unreadable', admits: null },
    });
    expect(edgeStateOf(unreadable, till())).toBe('unknown');
  });

  it('is not admitted when the file serves nobody', () => {
    const lanOff = status({ config: { ...status().config, mode: 'serve_nobody', admits: null } });
    expect(edgeStateOf(lanOff, till())).toBe('not_admitted');
  });
});

describe('deactivating a till', () => {
  it('is refused by the API when it is the last active till', () => {
    expect(deactivationOf(status(), till())).toBe('last_active');
  });

  it('is allowed when another till stays active', () => {
    const two = status({
      tills: [till(), till({ id: 'till-2', code: 'T02', client_address: '192.168.1.51' })],
      counts: { total: 2, active: 2 },
    });
    expect(deactivationOf(two, till())).toBe('allowed');
  });

  it('offers reactivation instead when the till is already inactive', () => {
    const two = status({ counts: { total: 2, active: 1 } });
    expect(deactivationOf(two, till({ is_active: false }))).toBe('already_inactive');
  });
});

describe('a divergence', () => {
  it('names both directions', () => {
    const diverged = status({
      divergence: {
        state: 'diverged',
        admitted_not_in_registry: ['10.0.0.9'],
        in_registry_not_admitted: ['192.168.1.50'],
      },
    });
    expect(divergenceOf(diverged)).toEqual({
      stray: ['10.0.0.9'],
      missing: ['192.168.1.50'],
    });
  });

  it('is null when the two sides agree, so nothing extra is rendered', () => {
    expect(divergenceOf(status())).toBeNull();
    expect(
      divergenceOf(status({ divergence: { ...status().divergence, state: 'unknown' } })),
    ).toBeNull();
  });
});

describe('where the gateway secret lives', () => {
  it('is ok when nothing on disk carries it', () => {
    expect(secretStateOf(status())).toBe('ok');
  });

  it('is too_open when a literal secret sits in a readable file', () => {
    expect(
      secretStateOf(
        status({
          secret: { state: 'too_open', detail: 'mode 0644', path: 'Caddyfile.tills' },
        }),
      ),
    ).toBe('too_open');
  });

  it('is unknown, never ok, when the answer is missing or unreadable', () => {
    // an older API, a field that did not arrive, or a device that cannot tell
    expect(
      secretStateOf({ ...status(), secret: undefined as unknown as TillGatewayStatus['secret'] }),
    ).toBe('unknown');
    expect(
      secretStateOf(
        status({ secret: { state: 'unknown', detail: 'not written yet', path: null } }),
      ),
    ).toBe('unknown');
  });
});
