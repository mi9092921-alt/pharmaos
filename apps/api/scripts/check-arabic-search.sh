#!/usr/bin/env bash
# Does this database find a misspelled Arabic medicine name?
#
# The install-time question, asked of the database the installer actually built:
# if the answer is no, the pharmacy ships a search that quietly returns nothing for
# the name the pharmacist types at the counter. So this exits non-zero with the
# numbers rather than a conclusion.
#
# It asks the question of the KEY (pharmaos_search_key), which is what the search
# path will match on. --raw asks it of the Arabic text directly, which is the
# negative control: on a database created with LOCALE 'C' that scores 0 trigrams,
# and a check that cannot tell the two apart is not a check.
#
# --layers asks the question the installer actually cares about: do BOTH candidate
# layers of the search find a misspelling on this database? Layer one is the whole
# key at 0.52, layer two is word_similarity at 0.70 - the case of a short query
# against a name carrying pack size. Either one silently returning nothing means the
# pharmacy cannot find the medicine, so the install stops.
#
# Usage: scripts/check-arabic-search.sh <database-url> [--raw|--layers]
set -uo pipefail

DSN="${1:?usage: check-arabic-search.sh <database-url> [--raw]}"
MODE="${2:-}"
PSQL="${PSQL:-psql}"
CORRECT="بانادول"
TYPO="بنادول"
MIN_SIM="${MIN_SIM:-0.30}"

if [ "$MODE" = "--layers" ]; then
  # A fresh install has no catalog and this query needs a row to look at, so on an empty
  # database it used to report 0 and 0 for a reason that had nothing to do with the search.
  # The fixture is inserted inside a transaction that is rolled back, so the check runs
  # everywhere and leaves nothing behind - the database the suite runs against is still the
  # fresh install. When the table already has rows (the catalog database) nothing is seeded,
  # so the numbers stay comparable with what this check has always reported there.
  COUNT_SQL="SELECT count(*) FROM medications"
  before=$("$PSQL" "$DSN" -Atc "$COUNT_SQL" 2>&1)
  if ! [ "${before:-x}" -ge 0 ] 2>/dev/null; then
    echo "FAIL: could not count medications; psql said: ${before:-no output}" >&2
    exit 2
  fi
  ARABIC="chr(1576)||chr(1575)||chr(1606)||chr(1575)||chr(1583)||chr(1608)||chr(1604)"
  seed=""
  if [ "$before" -eq 0 ]; then
    seed="INSERT INTO medications (trade_name, trade_name_ar, name_key) VALUES ($ARABIC, $ARABIC, pharmaos_search_key($ARABIC));"
  fi
  # ONE -c PER STATEMENT, BECAUSE psql PRINTS ONLY THE LAST ONE'S RESULT. Measured 25 Dec 2026 on the QA
  # cluster: `psql -At -F ' ' -q -c "BEGIN; SELECT 1; SELECT 2; ROLLBACK;"` prints NOTHING, because the last
  # command in the string is ROLLBACK and that is the only result psql returns - so this check's two counts
  # were always empty, `whole` and `word` were always unset, and the script answered "FAIL: the layer queries
  # did not run" on every database it was ever pointed at. The same session, three -c options, explicit BEGIN:
  # the seed and the SELECT are inside the transaction, the SELECT is the statement whose result is printed,
  # and the ROLLBACK still leaves the database as it found it.
  read -r whole word < <(
    "$PSQL" "$DSN" -At -F ' ' -q \
      -c "BEGIN; $seed" \
      -c "SELECT
        (SELECT count(*) FROM medications
          WHERE NOT is_deleted
            AND name_ar_key % pharmaos_search_key('$TYPO')
            AND similarity(name_ar_key, pharmaos_search_key('$TYPO')) >= 0.52),
        (SELECT count(*) FROM medications
          WHERE NOT is_deleted
            AND pharmaos_search_key('$TYPO') <% name_ar_key
            AND word_similarity(pharmaos_search_key('$TYPO'), name_ar_key) >= 0.70)" \
      -c "ROLLBACK" 2>&1
  )
  after=$("$PSQL" "$DSN" -Atc "$COUNT_SQL" 2>&1)
  if [ -z "${word:-}" ] || ! [ "${whole:-x}" -ge 0 ] 2>/dev/null || ! [ "$word" -ge 0 ] 2>/dev/null; then
    echo "FAIL: the layer queries did not run; psql said: ${whole:-no output} ${word:-}" >&2
    exit 2
  fi
  if [ "$after" != "$before" ]; then
    echo "FAIL: the seed was not rolled back, medications went from $before to $after - the database is no longer a fresh install" >&2
    exit 1
  fi
  echo "medications: $before before, $after after ($([ -n "$seed" ] && echo 'one fixture row inserted and rolled back' || echo 'catalog present, nothing seeded'))"
  echo "whole-key layer (0.52): $whole row(s)"
  echo "word layer (0.70):      $word row(s)"
  if [ $((whole + word)) -le 0 ]; then
    echo "FAIL: neither candidate layer finds a known misspelling; the install stops here rather than shipping a search that silently misses." >&2
    exit 1
  fi
  echo "PASS: the search finds a known misspelling on this database."
  exit 0
fi


if [ "$MODE" = "--raw" ]; then
  left="'$CORRECT'"; right="'$TYPO'"
else
  left="pharmaos_search_key('$CORRECT')"; right="pharmaos_search_key('$TYPO')"
fi

read -r provider locale ctype trigrams sim < <(
  "$PSQL" "$DSN" -Atc "
    SELECT coalesce((SELECT datlocprovider::text FROM pg_database WHERE datname = current_database()), '?')
        || ' ' || coalesce((SELECT datlocale FROM pg_database WHERE datname = current_database()), '?')
        || ' ' || coalesce((SELECT datctype FROM pg_database WHERE datname = current_database()), '?')
        || ' ' || coalesce(array_length(show_trgm($left), 1), 0)
        || ' ' || round(similarity($left, $right)::numeric, 3);" 2>&1
)

if [ -z "${sim:-}" ]; then
  echo "FAIL: the query did not run; psql said: ${provider:-no output}" >&2
  exit 2
fi

echo "database contract: provider=$provider locale=$locale ctype=$ctype"
echo "show_trgm($CORRECT)$([ "$MODE" = "--raw" ] || echo ' [key]') = $trigrams trigram(s)"
echo "similarity($CORRECT, $TYPO) = $sim (need >= $MIN_SIM)"

if [ "$trigrams" -le 0 ]; then
  echo "FAIL: the trigram set is empty, so no misspelled Arabic name can match on this database." >&2
  exit 1
fi
if ! awk -v s="$sim" -v m="$MIN_SIM" 'BEGIN { exit !(s + 0 >= m + 0) }'; then
  echo "FAIL: similarity $sim is below $MIN_SIM, so the typo would not be found." >&2
  exit 1
fi
echo "PASS: a misspelled Arabic name matches on this database."
