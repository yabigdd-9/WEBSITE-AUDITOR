"""Compatibility module for mm_operator commands.

Re-exports all functions from the original mm_operator.py and other modules
to provide a unified import interface for command modules.
"""

from __future__ import annotations

# Core functions from mm_operator.py
from mm_operator import (
    run_day,
    learn,
    doctor,
    assign_experiment,
    pricing,
    demo_qa,
    claim_job,
    finish_job,
    model_request,
    cmd_dead_letter_resolve,
    cmd_data_quarantine,
    backup,
    validate_environment,
    root,
    OperatorError,
    ValidationError,
    OperationalError,
    REPLY_ACTIONS,
    STAGES,
    CLAIM_TYPES,
    ONTOLOGY,
    OFFERS,
    atomic_write,
    public_url,
    sha,
    now as mm_now,
)

# Functions from mm_core
from mm_core import (
    business,
    eligible,
    latest_evidence,
    fresh,
    event,
    change_stage,
    create_draft,
    approve,
    record_sent,
    import_receipt,
    cash,
    refund,
    create_proposal,
    record_evidence,
    record_contact,
    connect,
)

# Functions from mm_intelligence
from mm_intelligence import (
    REPLY_ACTIONS,
    OFFERS,
    ONTOLOGY,
    score,
    save_score,
    human_reply_verified,
    record_reply,
    model_request,
    claim_job,
    finish_job,
    assign_experiment,
)
