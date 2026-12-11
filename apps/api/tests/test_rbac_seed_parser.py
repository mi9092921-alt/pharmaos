"""The RBAC matrix reader must evaluate the source the way the generator does.

Regression guard: the reader used to walk permissions.ts line by line and skip
any line that did not start with a quote, so a computed key
(`[FINANCIAL_PERMISSION]: [...]`) vanished from the code side of the matrix and
`test_full_matrix_matches_code` blamed a stale seed for a reader bug. These
tests need no database: they feed the reader source text directly.
"""

import pytest

from tests.rbac_seed_support import (
    PermissionMatrixParseError,
    code_permission_matrix,
    matrix_from_source,
    seeded_permission_codes,
)

_SOURCE = """
import type { SystemRoleCode } from './roles';

export const SystemRole = {
  SUPER_ADMIN: 'super_admin',
  BRANCH_MANAGER: 'branch_manager',
  CASHIER: 'cashier',
} as const;

export const ALL_ROLES: readonly SystemRoleCode[] = [
  SystemRole.SUPER_ADMIN,
  SystemRole.BRANCH_MANAGER,
  SystemRole.CASHIER,
];

const FINANCIAL_PERMISSION = 'reports.financial';
const MANAGERS: readonly SystemRoleCode[] = [SystemRole.SUPER_ADMIN, SystemRole.BRANCH_MANAGER];

export const PERMISSIONS: Record<string, readonly SystemRoleCode[]> = {
  'inventory.view': ALL_ROLES,
  // تعليق عربي بين سطرين
  /* block comment */
  [FINANCIAL_PERMISSION]: ['super_admin', 'branch_manager'],
  'reports.export': MANAGERS,
};
"""


def test_computed_key_is_read_not_skipped() -> None:
    pairs = matrix_from_source(_SOURCE, label="synthetic")
    assert pairs == {
        ("super_admin", "inventory.view"),
        ("branch_manager", "inventory.view"),
        ("cashier", "inventory.view"),
        ("super_admin", "reports.financial"),
        ("branch_manager", "reports.financial"),
        ("super_admin", "reports.export"),
        ("branch_manager", "reports.export"),
    }


def test_entry_without_value_raises_instead_of_being_skipped() -> None:
    broken = _SOURCE.replace("  'reports.export': MANAGERS,", "  'reports.export' MANAGERS,")
    with pytest.raises(PermissionMatrixParseError) as err:
        matrix_from_source(broken, label="synthetic")
    assert "reports.export" in str(err.value)


def test_unresolvable_computed_key_raises() -> None:
    broken = _SOURCE.replace("[FINANCIAL_PERMISSION]", "[NOT_DEFINED_ANYWHERE]")
    with pytest.raises(PermissionMatrixParseError) as err:
        matrix_from_source(broken, label="synthetic")
    assert "NOT_DEFINED_ANYWHERE" in str(err.value)


def test_unresolvable_role_list_raises() -> None:
    broken = _SOURCE.replace("'reports.export': MANAGERS", "'reports.export': NO_SUCH_LIST")
    with pytest.raises(PermissionMatrixParseError) as err:
        matrix_from_source(broken, label="synthetic")
    assert "NO_SUCH_LIST" in str(err.value)


def test_real_permissions_file_parses_and_covers_every_seeded_code() -> None:
    pairs = code_permission_matrix()
    codes = {code for _, code in pairs}
    assert codes == seeded_permission_codes()
    assert pairs, "the real matrix parsed to nothing"
