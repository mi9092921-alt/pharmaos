/**
 * THE CUSTOMER RULES, PROVED ONE AT A TIME, WITHOUT A TEST RUNNER.
 *
 * Run: node --experimental-strip-types apps/web/scripts/prove-pos-customer-rules.mjs
 *
 * This exists because the rules decide whether a control is drawn and whether a record is
 * written, and the proof that a test can fail is the whole proof: each check below is run
 * against the real module, and each one was seen failing with its own defect planted -
 *
 *   onAccountAllowed  -> `return Boolean(customer && canCredit)` (drops the credit terms)
 *   orderMatches      -> rank returns 0 for every row (phone priority lost)
 *   newCustomerReady  -> `phone.length >= 1` (a record with no real number)
 *   anonymousSaleSteps-> `surface.requiredControls` (a required control stops counting)
 *   looksLikePhone    -> `phoneDigits(term).length >= 3` (a name with a digit becomes a phone)
 *
 * The vitest twin (`src/app/(app)/pos/customer-rules.test.ts`) asserts the same things inside
 * the suite; this script is what a person can run on a tree with no node_modules.
 */
import {
  anonymousSaleSteps,
  looksLikePhone,
  newCustomerReady,
  onAccountAllowed,
  orderMatches,
  phoneDigits,
} from '../src/app/(app)/pos/customer-rules.ts';

let failures = 0;
const check = (name, actual, expected) => {
  const ok = JSON.stringify(actual) === JSON.stringify(expected);
  if (!ok) failures += 1;
  console.log(`${ok ? 'PASS' : 'FAIL'}  ${name}${ok ? '' : ` -> got ${JSON.stringify(actual)}`}`);
};

const customer = (over) => ({
  id: 'c',
  name: 'n',
  phone: null,
  loyalty_points: 0,
  balance: '0.00',
  credit_limit: null,
  ...over,
});

// 1. The on-account control exists only with credit terms AND the grant.
check('no customer: no control', onAccountAllowed(null, true), false);
check(
  'terms but no grant: no control',
  onAccountAllowed(customer({ credit_limit: '500.00' }), false),
  false,
);
check(
  'grant but no terms: no control',
  onAccountAllowed(customer({ credit_limit: null }), true),
  false,
);
check(
  'terms and grant: the control exists',
  onAccountAllowed(customer({ credit_limit: '500.00' }), true),
  true,
);

// 2. A phone number outranks a name that contains the same digits.
const rows = [
  customer({ id: 'name-match', name: 'أحمد 0100', phone: '0223456789' }),
  customer({ id: 'phone-match', name: 'منى', phone: '01001234567' }),
];
check(
  'phone match comes first',
  orderMatches(rows, '0100').map((r) => r.id),
  ['phone-match', 'name-match'],
);
check(
  'a name term leaves the order alone',
  orderMatches(rows, 'أحمد').map((r) => r.id),
  ['name-match', 'phone-match'],
);

// 3. Creation needs a real name and a real number.
check('name only: not ready', newCustomerReady('أحمد', ''), false);
check('one digit: not ready', newCustomerReady('أحمد', '0'), false);
check('number but no name: not ready', newCustomerReady(' ', '01001234567'), false);
check('name and mobile: ready', newCustomerReady('أحمد سمير', '0100 123 4567'), true);

// 4. A walk-in sale pays nothing for this surface.
check(
  'closed drawer, nothing required: zero steps',
  anonymousSaleSteps({ drawerOpen: false, requiredControls: 0 }),
  0,
);
check('an open drawer is a step', anonymousSaleSteps({ drawerOpen: true, requiredControls: 0 }), 1);
check(
  'a required control is a step',
  anonymousSaleSteps({ drawerOpen: false, requiredControls: 2 }),
  2,
);

// 5. A name that contains a digit is not a phone number.
check('a name with a digit is not a phone', looksLikePhone('أحمد 0100'), false);
check('digits with spaces are a phone', looksLikePhone('0100 123 4567'), true);
check('two digits are not a search yet', looksLikePhone('01'), false);
check('the fold keeps only digits', phoneDigits('0100-123 4567'), '01001234567');

console.log(failures === 0 ? `\nPASS  ${'all'} checks green` : `\nFAIL  ${failures} check(s) red`);
process.exit(failures === 0 ? 0 : 1);
