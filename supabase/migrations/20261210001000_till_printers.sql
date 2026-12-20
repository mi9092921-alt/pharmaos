-- 20261210001000_till_printers.sql
-- Which printer each till prints on (docs/multi-till-lan-design-ar.md §7.4).
--
-- printer_host was a device .env value with a per-request override, so a second
-- counter printed on the first till's printer unless every print call carried an
-- override — the till had no setting of its own, and nothing survived a restart.
-- A till in this product is a browser on the pharmacy LAN; the identity it has
-- today is the address the till gateway vouches for (security/client_identity.py),
-- so that address is the key here. When the till registry lands, this row gains
-- the registry id and the address becomes one of its attributes.
--
-- Not a secret: a printer host and port are LAN topology, the same class of value
-- the device .env already holds.

CREATE TABLE till_printers (
    id             UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    -- The address the gateway stamped (or the loopback peer for the machine's own
    -- till). 64 chars covers IPv6 with scope.
    client_address VARCHAR(64) NOT NULL,
    -- Human label shown in settings ("كاشير 2"); the till's own address is the key.
    label          VARCHAR(60),
    printer_host   VARCHAR(255) NOT NULL,
    printer_port   INTEGER NOT NULL DEFAULT 9100,

    is_deleted     BOOLEAN NOT NULL DEFAULT FALSE,
    sync_version   BIGINT NOT NULL DEFAULT 0,
    created_at     TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at     TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    created_by     UUID REFERENCES users(id),
    updated_by     UUID REFERENCES users(id),

    CONSTRAINT chk_till_printer_port CHECK (printer_port BETWEEN 1 AND 65535),
    CONSTRAINT chk_till_printer_host CHECK (BTRIM(printer_host) <> '')
);

-- One live printer per till address.
CREATE UNIQUE INDEX uq_till_printers_address
    ON till_printers (client_address) WHERE NOT is_deleted;

CREATE TRIGGER trg_till_printers_touch
    BEFORE UPDATE ON till_printers
    FOR EACH ROW EXECUTE FUNCTION touch_row();
