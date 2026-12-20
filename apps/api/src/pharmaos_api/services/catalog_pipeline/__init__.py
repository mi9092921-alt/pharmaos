"""Catalog batch pipeline — one module per stage, in the order they run.

  source    -> the rows as they arrived, with a checksum
  normalize -> facts, with provenance and folded values
  dedupe    -> which fact describes which existing product, and what is a duplicate
  validate  -> what cannot be true, and what cannot be trusted
  review    -> a person decides per fact what the value is worth
  approve   -> the second signature (its own permission)
  release   -> apply the approved facts, recording the state they overwrote
  rollback  -> restore that state, and audit the undo

Each stage owns its rules; `support` owns the bookkeeping that must look the same
everywhere (batch lookup, legal transitions, the event row).
"""

from pharmaos_api.services.catalog_pipeline.approve import stage_approve
from pharmaos_api.services.catalog_pipeline.dedupe import stage_dedupe
from pharmaos_api.services.catalog_pipeline.normalize import stage_normalize
from pharmaos_api.services.catalog_pipeline.release import stage_release
from pharmaos_api.services.catalog_pipeline.review import ReviewDecision, stage_review
from pharmaos_api.services.catalog_pipeline.rollback import stage_rollback
from pharmaos_api.services.catalog_pipeline.source import stage_source
from pharmaos_api.services.catalog_pipeline.validate import stage_validate

__all__ = [
    "ReviewDecision",
    "stage_approve",
    "stage_dedupe",
    "stage_normalize",
    "stage_release",
    "stage_review",
    "stage_rollback",
    "stage_source",
    "stage_validate",
]
