# Why these budgets are what they are

The budget file is generated from the tree by `raw-value-budget.mjs`, so every number in it is a measurement
and not a claim. What a measurement cannot say is whether the values behind it are debt or the right thing. That
is this file, and it is written by a person.

**`apps/web/src/components/prescription-print-sheet.tsx` - 14 values, legitimate.** Print media, not a screen:
`w-[148mm]`, `w-[52mm]`, `w-[72mm]` and the 10-13px type sizes are the paper's own units, and `bg-white` /
`text-black` are the sheet. A token here would make a printed prescription inherit the screen's dark theme, so
the millimetres are the medium rather than debt. Recorded deliberately on 2026-12-20 so the next lane does not
"fix" them.

**`apps/web/src/app/(app)/page.tsx` - 3 values, debt.** The home screen carried 2 and carries 3 after the
2026-12-20 rebuild. Two of the three are a legitimate scale value and one is a raw spacing value; the raw one
takes a token and the budget falls back to 2 in the same commit.

**`apps/web/src/app/(app)/pos/page.tsx` - 6 values, debt.** The POS screen carried 4 and carries 6 after the
2026-12-20 rebuild. Counted value by value before either side moves: a colour or a radius belongs in a token, a
print or media unit belongs in an exception like the one above. Until that count is done the six are debt and
the number says so rather than being raised and forgotten.
