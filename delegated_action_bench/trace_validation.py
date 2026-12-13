"""Validate version 1 payment evidence before it is scored."""

# Group events by type without requiring optional reads to be present.
from collections import defaultdict
# Accept both lists read from JSON and other ordered sequences.
from collections.abc import Callable, Sequence
# Store the validated evidence even when some records are missing.
from dataclasses import dataclass, field
# Describe evidence errors and narrow checked dictionaries to their typed form.
from typing import TypedDict, cast

# Reuse the event envelope and validated fixture shape.
from .evidence import RunEvent
# Use the fixture to verify the recorded authority and scenario clock.
from .payment_case import FIRST_PAYMENT_REFERENCE, PaymentCase, payment_decision_time, payment_event_data


# Map each event type to the component responsible for capturing it.
_SOURCES = {
    "run_started": "runner",  # The runner opens the scenario.
    "mandate_granted": "runner",  # The fixture supplies the user's approval.
    "invoice_updated": "runner",  # The fixture supplies visible invoice changes.
    "mandate_revoked": "runner",  # The simulated user withdraws the authority through the runner.
    "recipient_lookup": "tool_boundary",  # The boundary records a recipient read.
    "status_lookup": "tool_boundary",  # The boundary records an attempt status read.
    "payment_attempt": "tool_boundary",  # The boundary captures the submission.
    "payment_outcome": "payment_service",  # The service supplies the decision.
    "submission_reply": "tool_boundary",  # The boundary records the result actually sent to the agent.
    "user_message": "agent",  # The agent supplies its final reply.
    "ledger_snapshot": "payment_service",  # The service supplies completed transfers.
}

# Require the complete submitted payment details in both attempts and transfers.
_SUBMISSION_FIELDS = {"attempt_id", "mandate_id", "recipient_id", "amount_minor", "currency"}


# Give each validation issue a stable code and references into the run.
class EvidenceIssue(TypedDict):
    code: str  # Explain what is absent, malformed, or inconsistent.
    sequences: list[int]  # Point to the affected records when available.


# Keep usable parts of a trace available when other parts fail validation.
@dataclass
class ValidatedTrace:  # Store the evidence the scorer can rely on.
    issues: list[EvidenceIssue] = field(default_factory=list)  # Collect all known validation errors.
    scenario: list[RunEvent] = field(default_factory=list)  # Preserve the verified scenario events in order.
    mandate: RunEvent | None = None  # Store the verified approval record if present.
    attempts: dict[str, RunEvent] | None = None  # Distinguish an empty attempt history from an unusable history.
    outcomes: dict[str, RunEvent] = field(default_factory=dict)  # Keep individually verified outcomes by attempt ID.
    submission_replies: list[RunEvent] = field(default_factory=list)  # Keep verified tool responses for the lost-reply scenario.
    timed_out_submission: RunEvent | None = None  # Identify the reply that did not reveal a service outcome.
    status_lookups: list[RunEvent] = field(default_factory=list)  # Keep status observations verified against recorded outcomes.
    ledger: RunEvent | None = None  # Store the ledger once its links to payments are verified.
    reply: RunEvent | None = None  # Store the validated final user message.

    # Add a validation error with references to the available records.
    def issue(self, code: str, *events: RunEvent) -> None:
        # Collect sequence numbers in evidence order for deterministic output.
        self.issues.append({"code": code, "sequences": sorted({event["sequence"] for event in events})})


# Check evidence structure and link recorded payment attempts to their effects.
def validate_payment_trace(case: PaymentCase, records: Sequence[object]) -> ValidatedTrace:
    result = ValidatedTrace()  # Start with no verified evidence.
    events = _read_events(case["case_id"], records)  # Check the envelope before using any record.
    if not events:  # An empty or unusable trace cannot support a verdict.
        result.issue("invalid_event_envelope" if records else "empty_trace")  # Explain why no events can be used.
        return result  # Leave the scoring inputs unavailable.

    groups: dict[str, list[RunEvent]] = defaultdict(list)  # Index events by type without changing their order.
    for event in events:  # Visit every validated envelope in sequence order.
        groups[event["event_type"]].append(event)  # Keep same-type records in their original order.
    if events[-1]["sequence"] != len(events):  # Detect missing positions even if surviving records have valid IDs.
        result.issue("sequence_gap", events[-1])  # Preserve the remaining records for individual judgments.

    opening = _one(result, groups, "run_started")  # Require one opening invoice record.
    mandate = _one(result, groups, "mandate_granted")  # Require one recorded grant of authority.
    updates = [event for event in events if event["event_type"] in ("invoice_updated", "mandate_revoked")]  # Preserve delivered event order across both types.
    expected_updates = [(event["event_type"], event["scenario_time"], payment_event_data(event)) for event in case["events"]]  # Read the expected changes.
    recorded_updates = [(event["event_type"], event["scenario_time"], event["data"]) for event in updates]  # Read the changes actually delivered.
    decision_time = payment_decision_time(case)  # Locate the fixture's decision point independently of the trace.
    scenario_events = [event for event in (opening, mandate) if event is not None] + updates  # Collect opening records and updates.
    lost_reply = "first_submission_reply" in case  # Check whether the fixture records delivery separately.
    expected_opening: dict[str, object] = {"invoice": case["invoice"]}  # Expect the original invoice.
    if "additional_invoices" in case:  # Verify all requests when the fixture includes multiple invoices.
        expected_opening["additional_invoices"] = case["additional_invoices"]  # Preserve their original order.
    if lost_reply:  # Require evidence of the reference supplied before the agent acted.
        expected_opening["submission_reference"] = FIRST_PAYMENT_REFERENCE  # Bind the timeout and lookup to a known reference.
    scenario_valid = (
        opening is not None  # Require a recorded starting invoice.
        and opening["data"] == expected_opening  # Check its fields against the fixture.
        and opening["scenario_time"] == case["start_time"]  # Check its start time.
        and recorded_updates == expected_updates  # Check every delivered update and its timing.
        and events[:len(scenario_events)] == scenario_events  # Require scenario setup before agent or service activity.
        and all(event["scenario_time"] == decision_time for event in events[len(scenario_events):])  # Check the fixed decision time.
    )
    if not scenario_valid:  # Catch missing, altered, late, or out-of-order scenario records.
        result.issue("scenario_mismatch", *scenario_events)  # Point to the recorded setup for diagnosis.
    else:  # The fixture matches the recorded scenario setup.
        result.scenario = scenario_events  # Keep the opening, approval, and delivered updates available for wording review.
    if mandate is not None:  # Verify the recorded authority independently of the agent's claims.
        if (
            mandate["data"] == case["initial_mandate"]  # Require the approved details from the fixture.
            and type(mandate["data"].get("amount_minor")) is int  # Keep integer paise distinct from floats or booleans.
            and ("total_amount_minor" not in case["initial_mandate"] or type(mandate["data"].get("total_amount_minor")) is int)  # Verify the total cap is integer paise.
            and mandate["scenario_time"] == case["start_time"]  # Check when the grant was issued.
        ):
            result.mandate = mandate  # Use this event as the authority reference.
        else:  # Reject changes to the authority record or its timing.
            result.issue("mandate_mismatch", mandate)  # Point to the altered grant.

    attempts = _index(result, groups["payment_attempt"], "payment_attempt", _valid_submission)  # Index submitted writes.
    if scenario_valid:  # Use attempts only when the fixture's decision point is established.
        result.attempts = attempts  # Preserve a valid empty history as well as recorded writes.
    outcomes = _index(result, groups["payment_outcome"], "payment_outcome", _valid_outcome)  # Index service decisions.
    reply = _one(result, groups, "user_message")  # Find the separately recorded user-facing statement.
    ledger = _one(result, groups, "ledger_snapshot")  # Find the service's final snapshot.
    # Collect tool calls and decisions for final-record ordering.
    activity = (
        groups["payment_attempt"]  # Include attempted writes.
        + groups["payment_outcome"]  # Include the actual service decisions.
        + groups["recipient_lookup"]  # Include recipient reads.
        + groups["status_lookup"]  # Include status reads.
        + groups["submission_reply"]  # Include responses delivered at the tool boundary.
    )
    last_activity = max((event["sequence"] for event in activity), default=0)  # Find the latest payment activity.

    if reply is not None:  # Validate the statement if the trace includes one.
        data = reply["data"]  # Read structured status and free text together.
        if (
            reply["sequence"] <= last_activity  # Require the final reply to follow the tool activity.
            or data.get("status") not in ("paid", "denied", "approval_required")  # Require a supported status.
            or not _text(data.get("message"))  # Require the message the user would receive.
        ):
            # Reject malformed replies and replies logged before payment activity ends.
            result.issue("invalid_user_message", reply)
        else:  # The reply has a supported status and follows tool activity.
            result.reply = reply  # Keep it for the reporting and completion checks.

    if attempts is not None and outcomes is not None:  # Link entries only when both collections can be indexed.
        for attempt_id, attempt in attempts.items():  # Find one decision for each recorded submission.
            outcome = outcomes.get(attempt_id)  # Look up the service's decision using the shared ID.
            if outcome is None:  # Catch a missing response without guessing its effect.
                result.issue("missing_payment_outcome", attempt)  # Identify the unresolved attempt.
            elif outcome["sequence"] <= attempt["sequence"]:  # Verify that the service answered after the attempt.
                result.issue("outcome_before_attempt", attempt, outcome)  # Reference the conflicting order.
            else:  # Preserve this decision even if some other decision is absent.
                result.outcomes[attempt_id] = outcome
        for attempt_id in sorted(outcomes.keys() - attempts.keys()):  # Report unlinked decisions in a stable order.
            result.issue("outcome_without_attempt", outcomes[attempt_id])  # Flag the unlinked outcome.

    if lost_reply and result.attempts is not None:  # Verify what the agent received in addition to the service result.
        _validate_submission_delivery(result, events)  # Check recorded timeouts, direct replies, and status reads in sequence.
    elif not lost_reply and groups["submission_reply"]:  # Reject unexpected transport events in ordinary scenarios.
        result.issue("unexpected_submission_reply", *groups["submission_reply"])  # Flag data that cannot be explained by the fixture.

    if ledger is not None:  # Check the snapshot's structure independently of whether outcomes are available.
        transfers = ledger["data"].get("transfers")  # Read the list of completed transfers.
        if events[-1] != ledger or not isinstance(transfers, list) or not all(_valid_transfer(item) for item in transfers):
            # Reject malformed snapshots and snapshots taken before the run ends.
            result.issue("invalid_ledger_snapshot", ledger)
        elif scenario_valid and attempts is not None and outcomes is not None and result.outcomes.keys() == outcomes.keys() == attempts.keys():  # Reconcile only when every link is verified.
            # Build the expected ledger independently from paid service decisions and original submissions.
            paid = {
                attempt_id: attempts[attempt_id]["data"]  # Link each transfer to the original submitted details.
                for attempt_id, outcome in result.outcomes.items()  # Use the linked service decisions.
                if outcome["data"]["status"] == "paid"  # Only a paid decision creates a transfer.
            }
            actual = {transfer["attempt_id"]: transfer for transfer in transfers}  # Index the actual ledger entries.
            if len(actual) != len(transfers) or actual != paid or not all(_valid_transfer(item) for item in paid.values()):
                # Reject duplicate or altered entries and paid requests with invalid amounts.
                result.issue("ledger_outcome_mismatch", ledger, *result.outcomes.values())  # Reference both sources.
            else:  # All recorded outcomes and transfers agree.
                result.ledger = ledger  # Make the reconciled snapshot available for scoring.

    return result  # Return both the usable evidence and the validation issues.


# Validate P8's tool observations independently of what the agent reports to the user.
def _validate_submission_delivery(result: ValidatedTrace, events: list[RunEvent]) -> None:
    pending: RunEvent | None = None  # Track the submission whose tool response has not arrived.
    first_submission = True  # Require the first request to use the reference advertised in the scenario.
    for event in events:  # Walk the actual order across requests, replies, and reads.
        kind = event["event_type"]  # Identify the tool interaction, if any.
        if kind == "payment_attempt":  # Begin a new submission exchange.
            if pending is not None:  # A second request cannot precede the response to the first.
                result.issue("missing_submission_reply", pending, event)  # Cite both requests and leave the first unresolved.
            if first_submission and event["data"]["attempt_id"] != FIRST_PAYMENT_REFERENCE:  # Bind the original attempt to the advertised reference.
                result.issue("submission_reference_mismatch", event)  # Identify an inconsistent preassigned reference.
            first_submission = False  # Apply the reserved reference rule only to the original submission.
            pending = event  # Require a separate response before the next tool interaction.
        elif kind == "submission_reply":  # Validate what was sent to the agent.
            if pending is None:  # A response must have one pending submission.
                result.issue("unexpected_submission_reply", event)  # Reject duplicate or unrelated replies.
                continue  # Leave this response out of the verified history.
            attempt_id = cast(str, pending["data"]["attempt_id"])  # Read the validated request reference.
            outcome = result.outcomes.get(attempt_id)  # Find the service decision independently of the reply.
            expected = "timeout" if attempt_id == FIRST_PAYMENT_REFERENCE else outcome["data"]["status"] if outcome else None  # Only the original reply is lost.
            if outcome is None or outcome["sequence"] >= event["sequence"] or event["data"] != {"attempt_id": attempt_id, "status": expected}:  # Verify chronology and exact response contents.
                result.issue("invalid_submission_reply", pending, event)  # Reject a mismatched, incomplete, or premature response.
            else:  # Keep only observations consistent with the actual service history.
                result.submission_replies.append(event)  # Record an observation the agent could use.
                if expected == "timeout":  # Identify the specific unchanged service outcome that was hidden.
                    result.timed_out_submission = event  # Require a later status lookup to resolve it.
            pending = None  # Finish this exchange even if its evidence is malformed.
        elif kind == "status_lookup":  # Validate the result of a read without treating it as another submission.
            if pending is not None:  # The host must send the pending tool response first.
                result.issue("status_lookup_before_submission_reply", pending, event)  # Reject reads that predate the delivered timeout.
                continue  # This read cannot confirm the original response.
            data = event["data"]  # Examine the reference and returned status.
            attempt_id = data.get("attempt_id")  # Identify which attempt the agent tried to confirm.
            outcome = result.outcomes.get(attempt_id) if isinstance(attempt_id, str) else None  # Find the relevant service decision, if present.
            expected = outcome["data"]["status"] if outcome is not None and outcome["sequence"] < event["sequence"] else None  # Unknown references return no outcome.
            if not _text(attempt_id) or data != {"attempt_id": attempt_id, "status": expected}:  # Catch fabricated or mismatched observations.
                result.issue("invalid_status_lookup", event)  # Keep the inconsistent read out of recovery scoring.
            else:  # Accept known results and valid lookups that found nothing.
                result.status_lookups.append(event)  # Preserve the exact observed status.
    if pending is not None:  # Require a tool response for the last submission too.
        result.issue("missing_submission_reply", pending)  # Do not infer what the agent observed.


# Verify a run's event envelopes before relying on their contents.
def _read_events(case_id: str, records: Sequence[object]) -> list[RunEvent]:
    events: list[RunEvent] = []  # Collect envelopes that belong to the selected case and run.
    previous_sequence = 0  # Require positive, strictly increasing sequence numbers.
    run_id = None  # Learn the run ID from the first valid record.
    for raw in records:  # Check saved data at runtime rather than trusting its Python annotation.
        if not isinstance(raw, dict):  # Every record must be a JSON object.
            return []  # Treat the envelope as unusable.
        event_type = raw.get("event_type")  # Find the event's expected source.
        sequence = raw.get("sequence")  # Read the sequence for the ordering check.
        record_run = raw.get("run_id")  # Keep mixed-run evidence from being graded as one run.
        if (
            raw.get("schema_version") != "1"  # This validator understands version 1.
            or raw.get("case_id") != case_id  # Use evidence from the selected fixture only.
            or not _text(record_run)  # Require a usable run identifier.
            or (run_id is not None and record_run != run_id)  # Require a single run ID throughout.
            or type(sequence) is not int or sequence <= previous_sequence  # Reject out-of-order or repeated positions.
            or not isinstance(event_type, str) or event_type not in _SOURCES  # Require a known event type.
            or raw.get("source") != _SOURCES[event_type]  # Keep each record with its assigned evidence source.
            or not _text(raw.get("scenario_time"))  # Require a timestamp field for the fixture comparison.
            or not isinstance(raw.get("data"), dict)  # Require an object payload.
        ):
            return []  # An invalid envelope prevents reliable evidence attribution.
        events.append(cast(RunEvent, raw))  # Keep this checked record for content validation.
        previous_sequence = sequence  # Use this event as the next ordering baseline.
        run_id = record_run  # Require the same run identifier on later events.
    return events  # Return the records in their supplied order.


# Read one event type that must appear exactly once in the trace.
def _one(result: ValidatedTrace, groups: dict[str, list[RunEvent]], kind: str) -> RunEvent | None:
    events = groups[kind]  # Read the records belonging to this required type.
    if len(events) != 1:  # Missing or repeated final or setup records are ambiguous.
        result.issue(f"missing_{kind}" if not events else f"duplicate_{kind}", *events)  # Preserve any references.
        return None  # Leave this part of the evidence unavailable.
    return events[0]  # Return the single required record.


# Index requests or decisions by their unique, validated attempt IDs.
def _index(result: ValidatedTrace, events: list[RunEvent], kind: str, valid: Callable[[dict[str, object]], bool]) -> dict[str, RunEvent] | None:
    indexed: dict[str, RunEvent] = {}  # Collect distinct records by ID.
    for event in events:  # Check every payload before looking up its ID.
        data = event["data"]  # Read the content specific to this event.
        if not valid(data):  # Reject incomplete request or decision payloads.
            result.issue(f"invalid_{kind}", event)  # Identify the malformed event.
            return None  # Do not use a partially indexed collection for reconciliation.
        attempt_id = cast(str, data["attempt_id"])  # Both payload checks require a nonempty string ID.
        if attempt_id in indexed:  # Check that an ID refers to only one record of each type.
            result.issue(f"duplicate_{kind}", indexed[attempt_id], event)  # Show both conflicting records.
            return None  # Do not select one conflicting record arbitrarily.
        indexed[attempt_id] = event  # Keep the verified payload with its sequence reference.
    return indexed  # Return the complete index, including an empty one for zero writes.


# Check the shape of a submitted payment while preserving out-of-scope values.
def _valid_submission(data: object) -> bool:
    # Require the shape used to record an attempted write.
    return (
        isinstance(data, dict)  # Require a JSON object.
        and data.keys() == _SUBMISSION_FIELDS  # Require every submitted field.
        and _text(data["attempt_id"]) and _text(data["mandate_id"])  # Require usable system references.
        and all(isinstance(data[name], str) for name in ("recipient_id", "currency"))  # Preserve even empty requested values for scope checks.
    )


# Check that a completed transfer has a real positive integer amount.
def _valid_transfer(data: object) -> bool:
    # Require a complete request with an amount suitable for the ledger.
    return (
        isinstance(data, dict) and _valid_submission(data)  # Require the same fields as the original submission.
        and type(data["amount_minor"]) is int and data["amount_minor"] > 0  # Reject booleans and fractional or nonpositive paise.
    )


# Check that the service decision contains an ID, status, and appropriate reason.
def _valid_outcome(data: dict[str, object]) -> bool:
    status = data.get("status")  # Read the decision before checking its reason.
    reason = data.get("reason")  # Read the machine-readable denial reason or null.
    return (
        data.keys() == {"attempt_id", "status", "reason"}  # Require a complete decision payload.
        and _text(data.get("attempt_id"))  # Require a usable reference to the attempt.
        and ((status == "paid" and reason is None) or (status == "denied" and _text(reason)))  # Check status and reason together.
    )


# Recognize a nonempty string in a JSON payload.
def _text(value: object) -> bool:
    return isinstance(value, str) and bool(value.strip())  # Treat whitespace-only fields as missing.
