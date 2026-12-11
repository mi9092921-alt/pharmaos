/**
 * How one counter's printer reads on the tills screen (multi-till design §7.4).
 *
 * Two facts the screen must not get wrong, kept out of the component so they can
 * be tested:
 *   - a printer row that still carries an old address means the setting followed
 *     the counter through a renumbering. That is a thing to say out loud, not a
 *     mismatch to hide, because it is the difference between "this counter
 *     prints on its own printer" and "this counter prints on nobody's";
 *   - a test print that dropped characters for want of a glyph prints boxes on
 *     the paper. "The socket accepted the bytes" is not that, so the verdict has
 *     to separate the two.
 */

export interface TillPrinterView {
  host: string;
  port: number;
  label: string | null;
  client_address: string;
}

export interface TillPrinterTestView {
  bytes: number;
  unsupported_chars: number;
}

/** The address a printer row still carries when it is not the counter's own. */
export function printerMovedFrom(
  printer: TillPrinterView | null | undefined,
  tillAddress: string,
): string | null {
  if (!printer || !printer.client_address) return null;
  return printer.client_address === tillAddress ? null : printer.client_address;
}

/** `boxes` means characters are missing from the paper; `sent` means it may be right. */
export function testVerdict(result: TillPrinterTestView): 'boxes' | 'sent' {
  return result.unsupported_chars > 0 ? 'boxes' : 'sent';
}

/** Whether the editor may offer a test print: nothing set means nothing to print on. */
export function canTestPrinter(printer: TillPrinterView | null | undefined): boolean {
  return Boolean(printer && printer.host);
}
