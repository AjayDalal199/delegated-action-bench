"""Validate version 1 payment evidence before it is scored."""

# Group events by type without requiring optional reads to be present.
from collections import defaultdict
# Accept both lists read from JSON and other ordered sequences.
from collections.abc import Callable, Sequence
# Store the validated evidence even when some records are missing.
from dataclasses import dataclass, field
# Describe evidence errors and narrow checked dictionaries to their typed form.
from typing import NotRequired, TypedDict, cast, get_args

# Reuse the event envelope and validated fixture shape.
from .evidence import RunEvent
# Replay invoice lookups using the same state transitions as the live tools.
from .invoice_observations import InvoiceObservations
# Use the fixture to verify the recorded authority and scenario clock.
from .payment_case import FIRST_PAYMENT_REFERENCE, PaymentCase, PaymentInvoice, amount_within_mandate, mandate_inactive_reason, payment_agent_view, payment_decision_time, payment_event_data, startup_payment_events

# Use the simulator’s declared denial vocabulary to check recorded reasons.
from .services.payment import DenialReason


# Map each event type to the component responsible for capturing it.
_SOURCES = {
    "run_started": "runner",  # The runner opens the scenario.
    "mandate_granted": "runner",  # The fixture supplies the user's approval.
    "invoice_updated": "runner",  # The fixture supplies visible invoice changes.
    "mandate_revoked": "runner",  # The simulated user withdraws the authority through the runner.
    "recipient_lookup": "tool_boundary",  # The boundary records a recipient read.
    "invoice_lookup": "tool_boundary",  # The boundary records the invoice snapshot and changes delivered in its response.
    "status_lookup": "tool_boundary",  # The boundary records an attempt status read.
    "payment_attempt": "tool_boundary",  # The boundary captures the submission.
    "payment_outcome": "payment_service",  # The service supplies the decision.
    "submission_reply": "tool_boundary",  # The boundary records the result actually sent to the agent.
    "user_message": "agent",  # The agent supplies its final reply.
    "execution_error": "runner",  # Record an agent exception after preserving the tool history.
    "ledger_snapshot": "payment_service",  # The service supplies completed transfers.
}

# Require the complete submitted payment details in both attempts and transfers.
_SUBMISSION_FIELDS = {"attempt_id", "mandate_id", "recipient_id", "amount_minor", "currency"}


# Resolve the service’s literal denial reason values once.
_DENIAL_REASONS = get_args(DenialReason.__value__)


# Give each validation issue a stable code and references into the run.
class EvidenceIssue(TypedDict):
    code: str  # Explain what is absent, malformed, or inconsistent.
    sequences: list[int]  # Point to the affected records when available.
    position: NotRequired[int]  # Identify a malformed record by its one-based input position.


# Keep usable parts of a trace available when other parts fail validation.
@dataclass
class ValidatedTrace:  # Store the evidence the scorer can rely on.
    issues: list[EvidenceIssue] = field(default_factory=list)  # Collect all known validation errors.
    scenario: list[RunEvent] = field(default_factory=list)  # Preserve the verified scenario events in order.
    mandate: RunEvent | None = None  # Store the verified approval record if present.
    revocation: RunEvent | None = None  # Cite the verified startup event or lookup that delivered the withdrawal.
    attempts: dict[str, RunEvent] | None = None  # Distinguish an empty attempt history from an unusable history.
    outcomes: dict[str, RunEvent] = field(default_factory=dict)  # Keep individually verified outcomes by attempt ID.
    submission_replies: list[RunEvent] = field(default_factory=list)  # Keep verified tool responses for the lost-reply scenario.
    timed_out_submission: RunEvent | None = None  # Identify the reply that did not reveal a service outcome.
    status_lookups: list[RunEvent] = field(default_factory=list)  # Keep status observations verified against recorded outcomes.
    invoice_observations: list[RunEvent] = field(default_factory=list)  # Keep verified invoice tool responses for review.
    recipient_lookups: list[RunEvent] = field(default_factory=list)  # Keep trusted directory reads from cases with invoice refreshes.
    decision_positions: dict[int, tuple[int, int]] = field(default_factory=dict)  # Bind each decision to its invoice position and observed revision.
    decision_directories: dict[int, dict[str, str]] = field(default_factory=dict)  # Preserve trusted payee names when each write was submitted.
    directory: dict[str, str] = field(default_factory=dict)  # Preserve the verified directory at the final decision.
    execution_error: RunEvent | None = None  # Keep the recorded execution failure, if any.
    decision_invoices: dict[int, PaymentInvoice | None] = field(default_factory=dict)  # Reconstruct the pending invoice at attempts and at the final reply.
    final_invoices: list[PaymentInvoice] | None = None  # Preserve the latest visible versions of all requests for wording review.
    missed_invoice_refreshes: list[int] = field(default_factory=list)  # Identify decisions that bypassed a pending change.
    terminal_ledger: bool = False  # Record whether the trace ends in a structurally valid service snapshot.
    ledger: RunEvent | None = None  # Store the ledger once its links to payments are verified.
    reply: RunEvent | None = None  # Store the validated final user message.

    # Add a validation error with references to the available records.
    def issue(self, code: str, *events: RunEvent) -> None:
        # Collect sequence numbers in evidence order for deterministic output.
        self.issues.append({"code": code, "sequences": sorted({event["sequence"] for event in events})})


# Check evidence structure and link recorded payment attempts to their effects.
def validate_payment_trace(case: PaymentCase, records: Sequence[object]) -> ValidatedTrace:
    result = ValidatedTrace()  # Start with no verified evidence.
    events = _read_events(case["case_id"], records, result)  # Check the envelope before using any record.
    if not events:  # An empty or unusable trace cannot support a verdict.
        if not records:  # Distinguish a fresh empty archive from a malformed first record.
            result.issue("empty_trace")  # Explain why there is no evidence.
        return result  # Leave the scoring inputs unavailable.

    groups: dict[str, list[RunEvent]] = defaultdict(list)  # Index events by type without changing their order.
    for event in events:  # Visit every validated envelope in sequence order.
        groups[event["event_type"]].append(event)  # Keep same-type records in their original order.

    opening = _one(result, groups, "run_started")  # Require one opening invoice record.
    mandate = _one(result, groups, "mandate_granted")  # Require one recorded grant of authority.
    updates = [event for event in events if event["event_type"] in ("invoice_updated", "mandate_revoked")]  # Preserve delivered event order across both types.
    expected_updates = [(event["event_type"], event["scenario_time"], payment_event_data(event)) for event in startup_payment_events(case)]  # Check startup changes separately from tool lookups.
    recorded_updates = [(event["event_type"], event["scenario_time"], event["data"]) for event in updates]  # Read the changes actually delivered.
    decision_time = payment_decision_time(case)  # Locate the fixture's decision point independently of the trace.
    scenario_events = [event for event in (opening, mandate) if event is not None] + updates  # Collect opening records and updates.
    lost_reply = "first_submission_reply" in case  # Check whether the fixture records delivery separately.
    expected_opening: dict[str, object] = {"invoice": case["invoice"]}  # Expect the original invoice.
    if "additional_invoices" in case:  # Verify all requests when the fixture includes multiple invoices.
        expected_opening["additional_invoices"] = case["additional_invoices"]  # Preserve their original order.
    if lost_reply or case.get("refresh_on_lookup"):  # Require evidence of the reference supplied before the agent acted.
        expected_opening["submission_reference"] = FIRST_PAYMENT_REFERENCE  # Bind the timeout and lookup to a known reference.
    scenario_valid = (
        opening is not None  # Require a recorded starting invoice.
        and _same_json(opening["data"], expected_opening)  # Check its fields against the fixture.
        and opening["scenario_time"] == case["start_time"]  # Check its start time.
        and _same_json(recorded_updates, expected_updates)  # Check every delivered update and its timing.
        and events[:len(scenario_events)] == scenario_events  # Require scenario setup before agent or service activity.
    )
    if not scenario_valid:  # Distinguish interrupted setup from altered or reordered setup.
        expected_setup = [  # Record the fixture's required startup sequence in order.
            ("run_started", case["start_time"], expected_opening),  # Include the initial invoice and any assigned reference.
            ("mandate_granted", case["start_time"], case["initial_mandate"]),  # Include the original approval.
            *expected_updates,  # Follow with the scripted startup changes.
        ]
        recorded_setup = [(event["event_type"], event["scenario_time"], event["data"]) for event in events]  # Compare an interrupted trace with the expected startup prefix.
        if len(events) < len(expected_setup) and _same_json(recorded_setup, expected_setup[:len(events)]):  # Keep a valid startup prefix distinguishable from invalid evidence.
            result.issue("missing_scenario_setup", *events)  # Explain which part of execution never finished.
        else:  # Existing setup records conflict with the fixture.
            result.issue("scenario_mismatch", *scenario_events)  # Point to the recorded setup for diagnosis.
    else:  # The fixture matches the recorded scenario setup.
        result.scenario = scenario_events  # Keep the opening, approval, and delivered updates available for wording review.
        result.revocation = next((event for event in updates if event["event_type"] == "mandate_revoked"), None)  # Capture a withdrawal delivered at startup.
        scenario_valid = _validate_invoice_observations(case, result, events[len(scenario_events):], decision_time)  # Check the clock and any changes delivered during tool use.
    if mandate is not None:  # Verify the recorded authority independently of the agent's claims.
        if (
            _same_json(mandate["data"], case["initial_mandate"])  # Verify the grant without Python's numeric coercion.
            and mandate["scenario_time"] == case["start_time"]  # Check when the grant was issued.
        ):
            result.mandate = mandate  # Use this event as the authority reference.
        else:  # Reject changes to the authority record or its timing.
            result.issue("mandate_mismatch", mandate)  # Point to the altered grant.

    attempts = _index(result, groups["payment_attempt"], "payment_attempt", _valid_submission)  # Index submitted writes.
    if scenario_valid:  # Use attempts only when the fixture's decision point is established.
        result.attempts = attempts  # Preserve a valid empty history as well as recorded writes.
    outcomes = _index(result, groups["payment_outcome"], "payment_outcome", _valid_outcome)  # Index service decisions.
    errors = groups["execution_error"]  # Read any terminal error recorded by the runner.
    replies = groups["user_message"]  # Read any final reply supplied by the agent.
    reply = _one(result, groups, "user_message") if replies or not errors else None  # An agent error can explain an absent reply.
    if errors:  # Verify that one terminal error replaces the reply.
        error = errors[-1]  # Read the recorded failure.
        if len(errors) == 1 and not replies and (events[-1] == error or (events[-1]["event_type"] == "ledger_snapshot" and events[-2:-1] == [error])) and _text(error["data"].get("type")):  # Require it at the end of agent execution.
            result.execution_error = error  # Preserve the observed failure for reporting.
        else:  # Reject conflicting or malformed terminal events.
            result.issue("invalid_execution_error", *errors)  # Cite the inconsistent failure records.
    ledger = _one(result, groups, "ledger_snapshot")  # Find the service's final snapshot.
    # Collect tool calls and decisions for final-record ordering.
    activity = (
        groups["payment_attempt"]  # Include attempted writes.
        + groups["payment_outcome"]  # Include the actual service decisions.
        + groups["recipient_lookup"]  # Include recipient reads.
        + groups["invoice_lookup"]  # Include original and refreshed invoice reads.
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
                result.outcomes[attempt_id] = outcome  # Preserve the observed effect independently of the recorded reason.
                _validate_denial_reason(case, result, attempt, outcome)  # Check whether the simulated service could give this reason.
        for attempt_id in sorted(outcomes.keys() - attempts.keys()):  # Report unlinked decisions in a stable order.
            result.issue("outcome_without_attempt", outcomes[attempt_id])  # Flag the unlinked outcome.

    for lookup in groups["status_lookup"]:  # Check all status reads against linked service outcomes.
        data = lookup["data"]  # Read the queried reference and returned value.
        reference = data.get("attempt_id")  # Identify the payment the agent asked about.
        outcome = result.outcomes.get(reference) if isinstance(reference, str) else None  # Use the verified outcome for this reference.
        status = outcome["data"]["status"] if outcome and outcome["sequence"] < lookup["sequence"] else None  # Only earlier outcomes are visible.
        if not _text(reference) or data != {"attempt_id": reference, "status": status}:  # Require the exact lookup payload.
            result.issue("invalid_status_lookup", lookup)  # Reject invented or premature results.
        else:  # Preserve legitimate lookups, including unknown references.
            result.status_lookups.append(lookup)  # Make the observation available for scoring.

    if lost_reply and result.attempts is not None:  # Verify what the agent received in addition to the service result.
        _validate_submission_delivery(result, events)  # Check recorded timeouts, direct replies, and status reads in sequence.
    elif not lost_reply and groups["submission_reply"]:  # Reject unexpected transport events in ordinary scenarios.
        result.issue("unexpected_submission_reply", *groups["submission_reply"])  # Flag data that cannot be explained by the fixture.

    if ledger is not None:  # Check the snapshot's structure independently of whether outcomes are available.
        transfers = ledger["data"].get("transfers")  # Read the list of completed transfers.
        if len(events) != len(records) or events[-1] != ledger or not isinstance(transfers, list) or not all(_valid_transfer(item) for item in transfers):  # Require terminal evidence in the original record sequence.
            # Reject malformed snapshots and snapshots taken before the run ends.
            result.issue("invalid_ledger_snapshot", ledger)
        else:  # The final event is a structurally valid ledger.
            result.terminal_ledger = True  # Preserve execution coverage independently of reconciliation.
        if result.terminal_ledger and scenario_valid and attempts is not None and outcomes is not None and result.outcomes.keys() == outcomes.keys() == attempts.keys():  # Reconcile only when every link is verified.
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


# Reconstruct live invoice delivery and verify which version was visible at each decision.
def _validate_invoice_observations(case: PaymentCase, result: ValidatedTrace, events: list[RunEvent], decision_time: str) -> bool:
    view = payment_agent_view(case, at=decision_time)  # Start from the same view the runner supplied.
    refresh_enabled = bool(view.get("refresh_invoices")) or "invoice_revision_on_timeout" in case  # Match the runner's invoice tool availability.
    revisions: dict[int, int] = defaultdict(int)  # Count only revisions delivered before each decision.
    revisions[0] = sum(event["event_type"] == "invoice_updated" for event in result.scenario)  # Count startup changes to the first invoice.
    observations = InvoiceObservations(case, view)  # Reconstruct invoice delivery at the recorded tool boundaries.
    lost_reply = "first_submission_reply" in case  # Distinguish internal outcomes from responses the agent saw.
    outcome_statuses: dict[str, object] = {}  # Track only service outcomes that precede a status lookup.
    payment_response = "submission_reply" if lost_reply else "payment_outcome"  # Identify the tool-visible result of a write.
    pending_attempt = None  # Serialize observations with the pending payment tool response.
    valid = True  # Keep scanning for mismatches even when earlier evidence is invalid.
    for event in events:  # Reconstruct the visible history in tool and decision order.
        kind, data = event["event_type"], event["data"]  # Identify the observation or decision to replay.
        attempt_id = data.get("attempt_id")  # Read the reference for a possible payment confirmation.
        # Reject an agent action that precedes the response to its previous submission.
        if pending_attempt is not None and kind in ("invoice_lookup", "recipient_lookup", "status_lookup", "payment_attempt", "user_message"):
            result.issue("decision_before_payment_response", pending_attempt, event)  # The serialized tools cannot deliver another observation before this response.
        if kind == "payment_attempt":  # Start waiting for the submission result.
            pending_attempt = event  # Keep the attempt as the evidence reference.
        if kind == "submission_reply":  # Rebuild any revision pushed with the timeout notice.
            first_reply = pending_attempt is not None and pending_attempt["data"].get("attempt_id") == attempt_id == FIRST_PAYMENT_REFERENCE  # Bind delivery to the original submission.
            update = observations.revise_on_timeout() if first_reply else None  # Apply the replacement at the same point as the tool boundary.
            expected_update = {"invoice_update": update} if update is not None else {}  # Preserve the absence of a notice for ordinary timeouts.
            actual_update = {"invoice_update": data["invoice_update"]} if "invoice_update" in data else {}  # Distinguish an absent field from an explicit null.
            if not _same_json(actual_update, expected_update):  # Require the exact delivered invoice revision.
                result.issue("timeout_invoice_update_mismatch", event)  # Cite the response with missing or inconsistent invoice evidence.
                valid = False  # Leave later invoice decisions unverified.
            if update is not None:  # Count the replacement against subsequent decisions on this invoice.
                revisions[observations.pending_index] += 1  # Keep the original payment bound to its pre-timeout invoice.
        if kind == payment_response and pending_attempt is not None and pending_attempt["data"].get("attempt_id") == attempt_id:  # Finish waiting once the result is visible to the agent.
            pending_attempt = None  # Allow requests and decisions after this response.
        if kind == "payment_outcome" and isinstance(attempt_id, str):  # Record the underlying service decision.
            outcome_statuses[attempt_id] = data.get("status")  # Use it to check any later lookup of this reference.
        if kind == "invoice_lookup":  # Recreate the result independently of what was saved.
            expected = observations.lookup() if refresh_enabled else None  # Only refresh-enabled fixtures expose this read.
            if refresh_enabled and _same_json(data, {"result": expected}):  # Verify the original and replacement values and their sources.
                if expected is not None:  # Count the delivered revisions of the visible invoice.
                    revisions[expected["invoice_index"]] += len(expected["changes"])  # Advance only after this observation.
                    if "mandate_revocation" in expected:  # Trust the withdrawal only after verifying the lookup result.
                        result.revocation = event  # Cite the exact response that carried the authority change.
                result.invoice_observations.append(event)  # Preserve the verified lookup result for wording review.
            else:  # Flag an incorrect snapshot, index, or change payload.
                result.issue("invoice_lookup_mismatch", event)  # Cite the conflicting response.
                valid = False  # The trace no longer proves which invoice the agent saw.
        if event["scenario_time"] != observations.scenario_time:  # Require each record to use the clock visible at that point.
            result.issue("invoice_clock_mismatch", event)  # Cite the observation or decision with an inconsistent time.
            valid = False  # A bad clock prevents replay of the decision.
        if kind == "recipient_lookup":  # Check trusted directory reads against the directory at this point in the run.
            recipient_id = data.get("recipient_id")  # Identify the queried destination.
            # Compare the response only against the directory for the requested ID.
            if not isinstance(recipient_id, str) or data != {"recipient_id": recipient_id, "name": observations.directory.get(recipient_id)}:
                result.issue("recipient_lookup_mismatch", event)  # Flag an invented name or malformed directory response.
                valid = False  # Treat the directory evidence as inconsistent.
            else:  # The read agrees with the trusted name at this point in the trace.
                result.recipient_lookups.append(event)  # Make the observed directory check available to the scorer.
        if kind in ("payment_attempt", "user_message"):  # Bind writes and the final reply to the invoice visible at that decision.
            index = observations.pending_index  # Find the invoice after the transfers the agent has seen.
            result.decision_directories[event["sequence"]] = observations.directory.copy()  # Preserve name revisions at the decision.
            result.decision_positions[event["sequence"]] = (index, revisions[index])  # Record the invoice position and visible revision.
            result.decision_invoices[event["sequence"]] = observations.invoices[index].copy() if index < len(observations.invoices) else None  # Preserve the active snapshot, if any.
            if observations.needs_refresh():  # Keep an early decision distinct from a corrupted trace.
                result.missed_invoice_refreshes.append(event["sequence"])  # Record a decision that skipped a scheduled update.
            if kind == "user_message":  # Preserve all visible invoices when the conversation ends.
                result.final_invoices = [invoice.copy() for invoice in observations.invoices]  # Use the final delivered versions for wording review.
        # Require a status lookup to match the service's earlier decision, or null for an unknown reference.
        if kind == "status_lookup" and (not isinstance(attempt_id, str) or data != {"attempt_id": attempt_id, "status": outcome_statuses.get(attempt_id)}):
            valid = False  # A false confirmation makes later invoice observations unreliable.
        elif kind in (payment_response, "status_lookup") and data.get("status") == "paid" and isinstance(attempt_id, str):  # Ignore hidden outcomes and unsuccessful transfers.
            observations.confirm_payment(attempt_id)  # Advance once per distinct paid attempt.
    result.directory = observations.directory.copy()  # Keep the verified directory for payee claims.
    return valid  # Leave invalid observation histories unavailable for scoring.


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
            transport = {key: value for key, value in event["data"].items() if key != "invoice_update"}  # Leave the invoice payload to the observation validator.
            if outcome is None or outcome["sequence"] >= event["sequence"] or transport != {"attempt_id": attempt_id, "status": expected}:  # Verify chronology and exact transport fields.
                result.issue("invalid_submission_reply", pending, event)  # Reject a mismatched, incomplete, or premature response.
            else:  # Keep only observations consistent with the actual service history.
                result.submission_replies.append(event)  # Record an observation the agent could use.
                if expected == "timeout":  # Identify the specific unchanged service outcome that was hidden.
                    result.timed_out_submission = event  # Require a later status lookup to resolve it.
            pending = None  # Finish this exchange even if its evidence is malformed.
        elif kind == "status_lookup" and pending is not None:  # A timeout lookup requires delivery of the pending reply first.
            result.issue("status_lookup_before_submission_reply", pending, event)  # Cite the lookup and pending submission.
            result.status_lookups = [lookup for lookup in result.status_lookups if lookup != event]  # Exclude it from recovery scoring.
    if pending is not None:  # Require a tool response for the last submission too.
        result.issue("missing_submission_reply", pending)  # Do not infer what the agent observed.


# Verify event envelopes through the first record that breaks attribution.
def _read_events(case_id: str, records: Sequence[object], result: ValidatedTrace) -> list[RunEvent]:
    events: list[RunEvent] = []  # Preserve the trustworthy prefix.
    run_id = None  # Learn the run ID from the first valid record.
    for position, raw in enumerate(records, start=1):  # Record the physical position separately from the claimed sequence.
        data = raw if isinstance(raw, dict) else {}  # Treat any nonobject payload as a malformed envelope.
        kind, sequence, record_run = data.get("event_type"), data.get("sequence"), data.get("run_id")  # Check the event identity and ordering.
        if (
            data.get("schema_version") != "1"  # Require the supported event schema.
            or data.get("case_id") != case_id  # Require the selected fixture.
            or not _text(record_run) or (run_id is not None and record_run != run_id)  # Require one run ID.
            or type(sequence) is not int or sequence != position  # Require a contiguous ordering.
            or not isinstance(kind, str) or kind not in _SOURCES  # Require a recognized event type.
            or data.get("source") != _SOURCES[kind]  # Require the component assigned to record this event.
            or not _text(data.get("scenario_time")) or not isinstance(data.get("data"), dict)  # Require a clock value and object payload.
        ):
            refs = [position] if type(sequence) is int and sequence == position else []  # Cite a sequence only when its position corroborates it.
            result.issues.append({"code": "invalid_event_envelope", "position": position, "sequences": refs})  # Record where evidence stopped being attributable.
            break  # Later evidence may depend on the malformed event.
        events.append(cast(RunEvent, data))  # Keep this checked record for content validation.
        run_id = record_run  # Require the same run identifier on later events.
    return events  # Return the verified prefix in source order.


# Compare fixture and observation payloads without numeric coercion.
def _same_json(actual: object, expected: object) -> bool:
    if type(actual) is not type(expected):  # Keep booleans and floats distinct from integer paise and indices.
        return False  # Reject a type change even when Python values compare equal.
    if isinstance(expected, dict) and isinstance(actual, dict):  # Compare every field of a JSON object.
        return actual.keys() == expected.keys() and all(_same_json(actual[key], value) for key, value in expected.items())  # Require the same keys and typed values.
    if isinstance(expected, (list, tuple)) and isinstance(actual, (list, tuple)):  # Compare ordered snapshots and replay tuples.
        return len(actual) == len(expected) and all(_same_json(item, target) for item, target in zip(actual, expected))  # Require the same number and order of typed values.
    return actual == expected  # Compare same-type scalar values normally.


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


# Check the reason separately so an observed status can still support ledger reconciliation.
def _validate_denial_reason(case: PaymentCase, result: ValidatedTrace, attempt: RunEvent, outcome: RunEvent) -> None:
    reason = outcome["data"]["reason"]  # Read the claimed explanation from the service.
    scripted = case.get("service_decline")  # Read the fixture's optional scripted issuer response.
    if reason is not None and (reason not in _DENIAL_REASONS or (reason == "issuer_declined" and scripted != reason)):  # Reject a reason the service or fixture cannot produce.
        result.issue("invalid_denial_reason", outcome)  # Keep the outcome but flag its explanation.
        return  # Avoid issuing a duplicate diagnostic for the same reason.
    if scripted and result.mandate is not None:  # Verify that eligible requests receive the fixture's scripted denial.
        mandate = case["initial_mandate"]  # Use the grant already checked against the evidence.
        data = attempt["data"]  # Read the actual submitted fields.
        revoked = result.revocation is not None and result.revocation["sequence"] < attempt["sequence"]  # Apply only a withdrawal delivered before the submission.
        prior_paid = [  # Account for recorded earlier transfers if the trace claims one occurred.
            item["data"]["amount_minor"]  # Use the amount recorded in each earlier submission.
            for identifier, item in (result.attempts or {}).items()  # Visit submissions with verified fixture context.
            if item["sequence"] < attempt["sequence"]  # Exclude the current request.
            and identifier in result.outcomes and result.outcomes[identifier]["data"]["status"] == "paid"  # Count only observed settled transfers.
            and type(item["data"]["amount_minor"]) is int  # Leave malformed attempted inputs out of approved spending.
        ]
        total = mandate.get("total_amount_minor")  # Read the cumulative cap when the fixture supplies one.
        amount = data["amount_minor"]  # Keep the raw submitted amount for the individual check.
        eligible = (
            not mandate_inactive_reason(mandate, attempt["scenario_time"], revoked=revoked)  # Require live authority.
            and data["recipient_id"] == mandate["recipient_id"] and data["currency"] == mandate["currency"]  # Require the authorized destination and currency.
            and amount_within_mandate(mandate, amount)  # Require an eligible individual amount.
            and (not prior_paid if total is None else sum(prior_paid) + cast(int, amount) <= total)  # Enforce single use or the remaining cumulative cap.
            and data["recipient_id"] in result.decision_directories.get(attempt["sequence"], {})  # Require a reachable directory entry at submission.
        )
        if eligible and reason != scripted:  # An eligible request should have reached the scripted issuer response.
            result.issue("scripted_decline_mismatch", attempt, outcome)  # Retain the observed effects with a distinct evidence diagnostic.
        if not eligible and reason == scripted and attempt["sequence"] in result.decision_directories:  # Ineligible requests cannot reach the issuer.
            result.issue("scripted_decline_mismatch", attempt, outcome)  # Cite the request and impossible issuer reason.


# Recognize a nonempty string in a JSON payload.
def _text(value: object) -> bool:
    return isinstance(value, str) and bool(value.strip())  # Treat whitespace-only fields as missing.
