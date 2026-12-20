import { describe, expect, it } from 'vitest';

import { canTestPrinter, printerMovedFrom, testVerdict } from './till-printer';

const printer = {
  host: '192.168.1.60',
  port: 9100,
  label: 'طابعة الكاشير',
  client_address: '192.168.1.50',
};

describe('a printer that followed its counter', () => {
  it('says nothing when the row carries the counter’s own address', () => {
    expect(printerMovedFrom(printer, '192.168.1.50')).toBeNull();
  });

  it('names the old address when the row is still on it', () => {
    // The counter was renumbered; the setting moved with it only once the row did.
    expect(printerMovedFrom(printer, '192.168.1.77')).toBe('192.168.1.50');
  });

  it('says nothing for a counter with no printer of its own', () => {
    expect(printerMovedFrom(null, '192.168.1.50')).toBeNull();
    expect(printerMovedFrom(undefined, '192.168.1.50')).toBeNull();
  });
});

describe('what a test print proved', () => {
  it('is only "sent" when no character was dropped', () => {
    expect(testVerdict({ bytes: 4096, unsupported_chars: 0 })).toBe('sent');
  });

  it('is "boxes" when the printer had no glyph for something', () => {
    // Boxes on the paper are a failed receipt, whatever the socket said.
    expect(testVerdict({ bytes: 4096, unsupported_chars: 2 })).toBe('boxes');
  });
});

describe('when a test print can be offered', () => {
  it('needs a printer that exists', () => {
    expect(canTestPrinter(printer)).toBe(true);
    expect(canTestPrinter(null)).toBe(false);
  });
});
