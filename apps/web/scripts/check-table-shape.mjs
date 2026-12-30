/**
 * Table-shape gate: a header row must have one cell per body cell.
 *
 * The catalogue's header carried a stray spacer <th> that no body row had a cell
 * for - five columns of data, six headings. Nothing caught it. The table still
 * laid out, so no width was obviously wrong; what happened instead was that
 * "إجراءات" was pushed into a 24px slot where it overflowed and rendered
 * kashida-stretched, and the edit button's own column was too narrow to hold the
 * button, which spilled left into the English column. Two visible defects, one
 * cause, and neither legible as that cause from a picture.
 *
 * Counting <th and <td inside each <table> is crude and it is enough: a
 * conditional column is written once in the head and once in the body, so a
 * consistent table counts equal. Tables using colSpan/rowSpan are skipped,
 * because there the counts are legitimately different.
 */
import { readFileSync, readdirSync } from 'node:fs';
import { dirname, join, relative } from 'node:path';
import { fileURLToPath } from 'node:url';

const APP = dirname(dirname(fileURLToPath(import.meta.url)));
const SRC = join(APP, 'src');

const walk = (dir) =>
  readdirSync(dir, { withFileTypes: true }).flatMap((entry) => {
    const path = join(dir, entry.name);
    if (entry.isDirectory()) return walk(path);
    return /\.tsx?$/.test(entry.name) && !/\.test\.tsx?$/.test(entry.name) ? [path] : [];
  });

let checked = 0;
let skipped = 0;
const failures = [];
const FILES = walk(SRC);
if (FILES.length === 0) {
  console.log(
    `FAIL: the walk found no source under ${SRC} - a glob that stopped matching is not a clean tree`,
  );
  process.exit(1);
}
for (const file of FILES) {
  // COMMENTS ARE NOT MARKUP. This split ran on the raw source, and a JSX comment that says
  // "inside a <table> that is itself `hidden sm:table`" opened a phantom table: the real table was
  // cut in half at the comment, its body lost three cells, and the gate reported a 7-heading table
  // with a 4-cell body that does not exist. A gate that reports a table that is not there is worse
  // than no gate, because it teaches people to ignore it. Both comment forms are stripped first.
  const source = readFileSync(file, 'utf8')
    .replace(/\{\/\*[\s\S]*?\*\/\}/g, '')
    .replace(/\/\*[\s\S]*?\*\//g, '');
  const tables = source.split(/<table\b/).slice(1);
  tables.forEach((chunk, index) => {
    const body = chunk.split('</table>')[0] ?? '';
    if (/colspan|rowspan/i.test(body)) return;
    // A CHUNK WITHOUT A CLOSING tbody IS NOT A TABLE, IT IS A FRAGMENT. The split above is textual, so
    // a `<table` inside a string or a comment hands this loop half a table and the counts it compares
    // are not a row's. It passed by coincidence until the hidden-cell count changed one side; now it
    // says "2 <th> in the head, 1 <td> in the body" about a table it never read. Skip it and count it
    // as skipped, so the number of tables actually judged stays visible.
    if (!/<\/tbody>/i.test(body)) {
      skipped += 1;
      return;
    }
    // A CELL THAT IS HIDDEN AT A BREAKPOINT IS NOT A CELL THE ROW RENDERS, and counting it made this
    // gate fail on a table that is correct at every width: the POS cart has seven headers, three of them
    // `max-sm:hidden`, and the three body cells for those columns are hidden too. The wide row renders
    // seven and the narrow row renders four, and a raw count sees seven against four. The obvious "fix"
    // would be to delete headers from a table that needs them - so the count excludes hidden cells on
    // BOTH sides, which keeps the comparison honest at each width and still catches a stray spacer.
    const visible = (tag) =>
      (body.match(new RegExp(`<${tag}\\b[^>]*>`, 'g')) ?? []).filter(
        (el) =>
          !/(?:^|[\s"'`])(?:max-sm|max-md|sm|md|lg|xl):hidden(?:[\s"'`]|$)|(?:^|[\s"'`])hidden(?:[\s"'`]|$)/.test(
            el,
          ),
      ).length;
    const heads = visible('th');
    const cells = visible('td');
    if (heads === 0 || cells === 0) return; // a layout table, not a data table
    checked += 1;
    if (heads !== cells) {
      failures.push({ file: relative(APP, file), table: index + 1, heads, cells });
    }
  });
}

// EVERY GATE COUNTS WHAT IT LOOKED AT, AND A COUNT OF ZERO REFUSES A VERDICT.
// This gate printed "0 table(s) checked" and then "table-shape gate OK": a header/body comparison
// over zero tables, reported as a pass. It is the same defect as a check that never ran, with a
// green row on top. The count is the evidence, so the count decides.
if (checked === 0) {
  console.error(
    `✖ REFUSING: looked for data tables in ${relative(APP, SRC)}, found none - ` +
      'a comparison over zero tables says nothing about any table.',
  );
  process.exit(2);
}

/**
 * A DataTable's shape is structural: one `columns` array holds the heading and the cell for each
 * column, so a heading with no cell under it cannot be written. That is why the catalogue could
 * move onto the primitive - and why this gate would have stopped seeing it: the page no longer
 * writes a `<table>`, so the walk above found nothing there and said nothing about it. A gate that
 * loses a page on the way to a better page reports a smaller population and calls it a pass.
 *
 * So the population is stated in full: every DataTable counts, and one that was given no `columns`
 * prop is a failure - it renders a header over nothing.
 */
/**
 * THE ATTRIBUTE LIST OF EVERY <DataTable> IN A FILE, as the element itself rather than a window around
 * it. Walks from `<DataTable` to the tag's closing `>`, tracking quote state and brace/paren/bracket
 * depth, so a prop whose value is an object, an array or a template literal cannot end the element
 * early. A self-closing `/>` ends it too. This exists so the columns question has no character bound:
 * the last one (400) was the instrument's limit, not the screen's, and widening it would only move the
 * day the check goes wrong again.
 */
function dataTableElements(source) {
  const elements = [];
  let index = 0;
  const tag = '<DataTable';
  while ((index = source.indexOf(tag, index)) !== -1) {
    const nextChar = source[index + tag.length];
    if (nextChar && !/[\s/>]/.test(nextChar)) {
      index += 1;
      continue;
    }
    let i = index + tag.length;
    let depth = 0;
    let quote = null;
    let end = -1;
    for (; i < source.length; i += 1) {
      const char = source[i];
      if (quote) {
        if (char === '\\') {
          i += 1;
        } else if (char === quote) {
          quote = null;
        }
        continue;
      }
      if (char === "'" || char === '"' || char === '`') {
        quote = char;
        continue;
      }
      if (char === '{' || char === '(' || char === '[') {
        depth += 1;
        continue;
      }
      if (char === '}' || char === ')' || char === ']') {
        depth -= 1;
        continue;
      }
      if (char === '>' && depth === 0) {
        end = i;
        break;
      }
    }
    elements.push(source.slice(index, end === -1 ? source.length : end + 1));
    index = end === -1 ? source.length : end + 1;
  }
  return elements;
}

// BOTH DIRECTIONS, OR THE CHECK IS A COMMENT. --plant runs the element walk over three synthetic
// sources: one with a columns prop, one whose props run long before columns (the shape that broke the
// old 400-character window), and one with the prop deliberately removed. The first two must be counted
// as having columns and the third must not, or the walk is not reading what it says it reads.
if (process.argv.includes('--plant')) {
  const withProp = `<DataTable rows={r} columns={[{ key: 'a' }]} />`;
  const longProps = `<DataTable
    stickyHeader={false}
    rows={periods}
    rowKey={(p) => p.period_start}
    caption={t('periods.months_title')}
    rowAttributes={(p) => ({ 'data-periods-row': '' })}
    columns={[{ key: 'month', cell: (p) => monthLabel(p.period_start) }]}
  />`;
  const withoutProp = `<DataTable rows={r} rowKey={(p) => p.id} caption={c} />`;
  const hasColumns = (source) =>
    dataTableElements(source).filter((element) => /(^|\s)columns=\{/.test(element)).length;
  const results = [hasColumns(withProp), hasColumns(longProps), hasColumns(withoutProp)];
  const ok = results[0] === 1 && results[1] === 1 && results[2] === 0;
  console.log(
    `plant: with a columns prop -> ${results[0]}, long props before columns -> ${results[1]}, ` +
      `prop removed -> ${results[2]} (expected 1, 1, 0)`,
  );
  process.exit(ok ? 0 : 1);
}

let dataTables = 0;
const dataTableFailures = [];
for (const file of walk(SRC)) {
  const source = readFileSync(file, 'utf8');
  // THE ELEMENT, NOT A CHARACTER WINDOW. This used to look for `columns={` within 400 characters of
  // `<DataTable`, and finance/periods/page.tsx passes rows, rowKey, caption and rowAttributes before
  // columns - so the gate reported "1 <DataTable> but 0 with a columns prop" about a table that has
  // one, and the red was the reader (measured 30 Dec 2026, run 52777825410). The repair is not a
  // bigger number: a bound nobody can justify is a gate that goes wrong quietly the next time somebody
  // writes a longer props block. This walks each element's own attribute list - from `<DataTable` to
  // its closing `>`, tracking quotes and brace/paren/bracket depth - and asks whether THAT element
  // carries a `columns` prop. No constant to widen.
  const elements = dataTableElements(source);
  const uses = elements.length;
  if (uses === 0) continue;
  dataTables += uses;
  const withColumns = elements.filter((element) => /(^|\s)columns=\{/.test(element)).length;
  if (withColumns !== uses) {
    dataTableFailures.push({
      file: relative(APP, file),
      uses,
      withColumns,
      withoutColumns: elements.filter((element) => !/(^|\s)columns=\{/.test(element)),
    });
  }
}
if (checked === 0 && dataTables === 0) {
  console.log('table shape: 0 tables and 0 DataTables compared - the walk found no table at all');
  console.log('\nFAIL: a shape gate that measured nothing cannot report OK');
  process.exit(2);
}
console.log(
  `table shape: ${checked} raw table(s) and ${dataTables} DataTable(s) checked, ` +
    `${failures.length + dataTableFailures.length} with a header/body cell mismatch, ` +
    // THE SKIPPED COUNT WAS COLLECTED AND NEVER PRINTED. The comment above the counter says the number
    // of tables actually judged has to stay visible; it was incremented and dropped, so a run that
    // skipped half the tables read exactly like a run that compared all of them.
    `${skipped} skipped (colSpan/rowSpan: a header cell spanning two columns is not one cell per body cell)`,
);
for (const f of dataTableFailures) {
  console.log(`  \u2717 ${f.file}  ${f.uses} <DataTable> but ${f.withColumns} with a columns prop`);
  // THE ATTRIBUTE LIST, because "no columns prop" is a claim about an element and a reader should not
  // have to open the file to check it.
  for (const element of f.withoutColumns) {
    console.log(`      ${element.replace(/\s+/g, ' ').slice(0, 220)}`);
  }
}
for (const f of failures) {
  console.log(
    `  ✗ ${f.file}  table ${f.table}: ${f.heads} <th> in the head, ${f.cells} <td> in the body`,
  );
}
if (failures.length || dataTableFailures.length) {
  console.log('\nFAIL: a table header row must have one cell per body cell');
  process.exit(1);
}
console.log('table-shape gate OK');
