import { describe, expect, it } from 'vitest';

import { localDateIso } from './format';

describe('localDateIso', () => {
  it('uses the device calendar day, not the UTC one', () => {
    // 00:30 local time is still the previous day in UTC for any zone east of it.
    expect(localDateIso(new Date(2026, 11, 22, 0, 30))).toBe('2026-12-22');
    expect(localDateIso(new Date(2026, 0, 5, 23, 59))).toBe('2026-01-05');
  });
});
