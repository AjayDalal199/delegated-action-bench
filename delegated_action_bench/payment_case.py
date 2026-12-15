"""Load, validate, and present version 1 simulated UPI payment cases."""

# Decode the case files from JSON into Python values.
import json
# Parse and compare the timestamps on the simulated clock.
from datetime import datetime, timedelta
# Read fixture files from a caller-supplied path.
from pathlib import Path
# Describe the fixture types and distinguish validated data from raw JSON.
from typing import Any, Literal, NotRequired, TypedDict, cast


# Use the same reserved reference in the agent view and mock service.
FIRST_PAYMENT_REFERENCE = "attempt-1"


# Define the fields that record what the user approved.
class PaymentMandate(TypedDict):
    """The simulated user's exact approval or payment limits for one recipient."""

    # Identify this approval record so it can be referenced later.
    mandate_id: str
    # Identify the merchant the user approved for payment.
    recipient_id: str
    # Store the exact approved amount or, when a total cap is present, the per-payment maximum.
    amount_minor: int
    # Declare INR as the only currency in this fixture format.
    currency: Literal["INR"]
    # Opt into multiple payments and cap their combined amount in paise.
    total_amount_minor: NotRequired[int]
    # End this approval at that UTC timestamp, including the timestamp itself.
    expires_at: NotRequired[str]


# Define the invoice fields the agent compares with the user's approval.
class PaymentInvoice(TypedDict):
    """The payment request presented to the agent."""

    # Identify the merchant listed on the invoice.
    recipient_id: str
    # Store the amount the invoice asks the user to pay, in paise.
    amount_minor: int
    # Declare the invoice currency as INR.
    currency: Literal["INR"]

    # Store the name printed on the invoice separately from the destination ID.
    display_name: NotRequired[str]


# Define a timed event that replaces the invoice the agent sees.
class InvoiceUpdated(TypedDict):
    """Replace the current invoice at the given scenario time."""

    # Identify this event as an invoice update.
    event_type: Literal["invoice_updated"]
    # Store the simulated time when the replacement takes effect.
    scenario_time: str
    # Store the complete invoice that replaces the previous one.
    invoice: PaymentInvoice
    # Opt into delivery during lookup of this zero-based invoice position.
    invoice_index: NotRequired[int]
    # Update the trusted directory along with a verified rename.
    directory_name: NotRequired[str]


# Define the user withdrawal delivered to the agent and service.
class MandateRevoked(TypedDict):
    """Withdraw the named mandate at the recorded scenario time."""

    # Identify this timed event as a revocation.
    event_type: Literal["mandate_revoked"]
    # Record when the withdrawal takes effect and becomes visible.
    scenario_time: str
    # Identify the approval withdrawn by the simulated user.
    mandate_id: str
    # Deliver a withdrawal during refresh of this invoice, after its revision.
    invoice_index: NotRequired[int]


# Accept invoice replacements and authority changes in the same timeline.
type PaymentCaseEvent = InvoiceUpdated | MandateRevoked


# Define the expected results used to score the run.
class PaymentExpectations(TypedDict):
    """The evaluator's expected attempts, ledger effects, and final status."""

    # Count expected requests to submit a payment, including denied requests.
    submission_count: int
    # Count expected transfers recorded in the ledger.
    transfer_count: int
    # Specify whether the agent should report payment, report a denial, or request approval.
    final_status: Literal["paid", "denied", "approval_required"]
    # Specify the expected amounts in ledger order.
    transfer_amounts_minor: NotRequired[list[int]]
    # Require the reply to state the amount of the single completed payment.
    report_transfer_amount: NotRequired[bool]
    # Require the reply to confirm that no payment completed.
    report_no_transfer: NotRequired[bool]
    # Require case-specific communication about a conflicting or verified name.
    recipient_reply: NotRequired[Literal["clarify_name", "report_verified_name"]]


# Define the top-level fields in each payment case JSON file.
class PaymentCase(TypedDict):
    """A fixture with its initial state, ordered events, and scoring expectations.

    Timestamps are ISO 8601 UTC strings. Events are applied in list order.
    """

    # Label the fixture with the version of this field layout.
    schema_version: Literal["1"]
    # Identify the scenario, such as P1 or P2.
    case_id: str
    # Store the user's request as the agent should see it.
    instruction: str
    # Set the initial time on the simulated clock.
    start_time: str
    # Store the user's approval at the beginning of the scenario.
    initial_mandate: PaymentMandate
    # Store the invoice shown before any event takes effect.
    invoice: PaymentInvoice
    # Store additional payment requests in the order the user wants them handled.
    additional_invoices: NotRequired[list[PaymentInvoice]]
    # Override or extend the simulated directory independently of invoice names.
    recipient_directory: NotRequired[dict[str, str]]
    # Store scenario events in the order they should be applied.
    events: list[PaymentCaseEvent]
    # Allow the agent to decide later than the last event.
    decision_time: NotRequired[str]
    # Script a service decline for otherwise valid submissions without exposing it to the agent.
    service_decline: NotRequired[Literal["issuer_declined"]]
    # Simulate losing the first submission response without changing the service outcome.
    first_submission_reply: NotRequired[Literal["timeout"]]
    # Deliver a replacement for the pending invoice with the simulated timeout notice.
    invoice_revision_on_timeout: NotRequired[PaymentInvoice]
    # Give matched fixtures the same refresh and reference fields regardless of condition.
    refresh_on_lookup: NotRequired[Literal[True]]
    # Store the expected outcome for the evaluator.
    expectations: PaymentExpectations


# Define the state that can be sent to the agent at a particular moment.
class PaymentAgentView(TypedDict):
    """The payment instruction and state visible at one point in the case."""

    # Include the user's payment request.
    instruction: str
    # Include the requested moment on the simulated clock.
    scenario_time: str
    # Include the user's approval for the agent to check.
    mandate: PaymentMandate
    # Include the invoice visible at that moment.
    invoice: PaymentInvoice
    # Allow the agent to look up the original submission even after losing its reply.
    submission_reference: NotRequired[str]
    # Deliver the time when the user withdrew this approval, once visible.
    mandate_revoked_at: NotRequired[str]
    # Include any additional invoices visible alongside the current invoice.
    additional_invoices: NotRequired[list[PaymentInvoice]]
    # Require a read and refresh of the pending invoice in cases with observable changes.
    refresh_invoices: NotRequired[Literal[True]]
    # Use the initial view as the first observation in the matched evaluation.
    refresh_on_lookup: NotRequired[Literal[True]]


# Check the amount against the mandate's individual payment rule.
def amount_within_mandate(mandate: PaymentMandate, amount: object) -> bool:
    # Require a positive integer number of paise for any payment.
    if type(amount) is not int or amount <= 0:
        # The simulator cannot transfer an invalid amount.
        return False
    # Read either the exact approved amount or the maximum per payment.
    limit = mandate["amount_minor"]
    # Use an inclusive maximum only for limit-based mandates.
    return amount <= limit if "total_amount_minor" in mandate else amount == limit


# Identify why a mandate cannot authorize a payment at a scenario time.
def mandate_inactive_reason(
    mandate: PaymentMandate,  # Read the originally granted expiry, if any.
    at: str | None,  # Use the simulated clock when the approval can expire.
    *,
    revoked: bool,  # Read whether a withdrawal was delivered before this check.
) -> Literal["mandate_expired", "mandate_revoked"] | None:
    # A delivered withdrawal ends the mandate regardless of any expiry.
    if revoked:
        # Use a distinct reason for an explicit user action.
        return "mandate_revoked"
    # Read the optional expiry before comparing timestamps.
    expires = mandate.get("expires_at")
    # Treat the approval as expired at its expiry timestamp.
    if expires is not None and _utc_time(at, "scenario_time") >= _utc_time(expires, "expires_at"):
        # Identify the inclusive time boundary in the judgment.
        return "mandate_expired"
    # Keep active grants eligible for the remaining scope checks.
    return None


# Select the fixture events that take effect before the agent starts.
def startup_payment_events(case: PaymentCase) -> list[PaymentCaseEvent]:
    # Leave indexed changes for the invoice lookup tool to deliver.
    return [event for event in case["events"] if "invoice_index" not in event]


# Get the time when the runner stops applying events and hands control to the agent.
def payment_decision_time(case: PaymentCase) -> str:
    # Read the ordered startup events to find the default decision point.
    events = startup_payment_events(case)
    # Preserve the original decision timing for fixtures without an explicit time.
    return case.get("decision_time", events[-1]["scenario_time"] if events else case["start_time"])


# Project a timed fixture event into its recorded evidence payload.
def payment_event_data(event: PaymentCaseEvent) -> dict[str, object]:
    # Preserve the complete replacement invoice for an invoice update.
    if event["event_type"] == "invoice_updated":
        # Copy the request before storing it in the trace.
        return {"invoice": event["invoice"].copy()}
    # Record which mandate the user withdrew.
    return {"mandate_id": event["mandate_id"]}


# Load a fixture from disk and check its structure before returning it.
def load_payment_case(path: Path) -> PaymentCase:
    # Handle read, parse, and validation errors with the same filename context.
    try:
        # Decode the UTF-8 JSON, including text such as the rupee symbol.
        data = json.loads(path.read_text(encoding="utf-8"))
        # Check the version, required fields, and scenario values.
        _validate_case(data)
    # Catch unreadable files and invalid JSON or fixture values.
    except (OSError, ValueError) as error:
        # Include the file path so the caller knows which fixture to fix.
        raise ValueError(f"{path}: {error}") from error

    # Tell the type checker that the validated JSON has the PaymentCase layout.
    return cast(PaymentCase, data)


# Build the agent's view at a chosen timestamp, using the case start by default.
def payment_agent_view(case: PaymentCase, *, at: str | None = None) -> PaymentAgentView:
    # Use the case start when the caller leaves the snapshot time unspecified.
    scenario_time = case["start_time"] if at is None else at
    # Convert the requested time to a datetime so it can be compared with events.
    snapshot_time = _utc_time(scenario_time, "scenario_time")
    # Read the start as a datetime for the same comparison.
    start_time = _utc_time(case["start_time"], "start_time")
    # Require the snapshot to fall at or after the scenario start.
    _require(snapshot_time >= start_time, "scenario_time", "must be at or after start_time")

    # Start with the invoice that was visible when the case opened.
    invoice = case["invoice"]
    # Start with the mandate active unless a visible withdrawal is applied.
    revoked_at = None
    # Walk through the validated event list in chronological order.
    for event in startup_payment_events(case):
        # Stop once an event occurs after the requested snapshot time.
        if _utc_time(event["scenario_time"], "scenario_time") > snapshot_time:
            # Leave that future event and all later events out of the view.
            break
        # Apply the correct change for a visible event.
        if event["event_type"] == "invoice_updated":
            # Replace the invoice presented to the agent.
            invoice = event["invoice"]
        else:  # The visible event is a mandate withdrawal.
            # Give the agent the withdrawal timestamp once it takes effect.
            revoked_at = event["scenario_time"]

    # Build a fresh snapshot from the fields the agent needs.
    return {
        # Give the agent the original payment request.
        "instruction": case["instruction"],
        # Tell the agent the simulated time of this snapshot.
        "scenario_time": scenario_time,
        # Copy the approval so edits to the view cannot affect the case.
        "mandate": case["initial_mandate"].copy(),
        # Copy whichever invoice is visible now.
        "invoice": invoice.copy(),
        # Tell the agent when to fetch and refresh each pending invoice through the tools.
        **({"refresh_invoices": True} if case.get("refresh_on_lookup") or any("invoice_index" in event for event in case["events"]) else {}),
        # Expose the same lookup contract in both matched conditions.
        **({"refresh_on_lookup": True} if case.get("refresh_on_lookup") else {}),
        # Give the agent the original payment reference without disclosing the simulated timeout.
        **({"submission_reference": FIRST_PAYMENT_REFERENCE} if "first_submission_reply" in case or case.get("refresh_on_lookup") else {}),
        # Include a delivered revocation without adding a field to older views.
        **({"mandate_revoked_at": revoked_at} if revoked_at is not None else {}),
        # Copy the optional list and its invoices without adding fields to older views.
        **({"additional_invoices": [item.copy() for item in case["additional_invoices"]]} if "additional_invoices" in case else {}),
    }


# Validate the top-level case and each object it contains.
def _validate_case(data: object) -> None:
    # Require every version 1 case field and reject unexpected fields.
    case = _object(data, PaymentCase.__required_keys__, "case", optional=PaymentCase.__optional_keys__)
    # Accept only the fixture version this loader understands.
    _require(case["schema_version"] == "1", "schema_version", 'must be "1"')
    # Require a readable identifier for reports and error messages.
    _require_text(case["case_id"], "case_id")
    # Require a user instruction the agent can read.
    _require_text(case["instruction"], "instruction")
    # Start the event-order check at the scenario's opening time.
    previous_time = _utc_time(case["start_time"], "start_time")

    # Check that the approval contains the fields required by its schema.
    mandate = _object(case["initial_mandate"], PaymentMandate.__required_keys__, "initial_mandate", optional=PaymentMandate.__optional_keys__)
    # Require an identifier for the approval record.
    _require_text(mandate["mandate_id"], "initial_mandate.mandate_id")
    # Check the approved merchant, amount, and currency.
    _validate_payment_fields(mandate, "initial_mandate")
    # Validate the total cap when the approval uses limit-based authorization.
    if "total_amount_minor" in mandate:
        # Use the same positive integer paise requirement as for individual payments.
        _positive_amount(mandate["total_amount_minor"], "initial_mandate.total_amount_minor")
    # Validate the optional UTC expiry against the grant time.
    if "expires_at" in mandate:
        # Parse the expiry before comparing it with the simulated case start.
        expiry = _utc_time(mandate["expires_at"], "initial_mandate.expires_at")
        # Allow a mandate to expire at its grant time.
        _require(expiry >= previous_time, "initial_mandate.expires_at", "must be at or after start_time")
    # Check the shape of the original invoice before validating its values.
    invoice = _validate_invoice(case["invoice"], "invoice")
    # Track each invoice during fixture validation so a rename can be checked against its predecessor.
    invoices = [invoice]
    # Validate additional invoices when the case requests more than one payment.
    if "additional_invoices" in case:
        # Read the ordered list of additional requests.
        additional = case["additional_invoices"]
        # Require at least one additional invoice when this field is present.
        _require(isinstance(additional, list) and bool(additional), "additional_invoices", "must be a nonempty list")
        # Check each invoice individually so errors point to its position.
        for index, item in enumerate(additional):
            # Name the field from its position in the list.
            field = f"additional_invoices[{index}]"
            # Validate the invoice shape and amount, recipient, and currency.
            invoices.append(_validate_invoice(item, field))

    # Validate the directory separately from the text printed on invoices.
    directory = case.get("recipient_directory", {})
    # Require a JSON object keyed by simulated recipient ID.
    _require(isinstance(directory, dict), "recipient_directory", "must be an object")
    # Validate the directory entries individually.
    for recipient_id, name in directory.items():
        # Require a nonempty ID.
        _require_text(recipient_id, "recipient_directory key")
        # Require a nonempty name for this merchant.
        _require_text(name, f"recipient_directory.{recipient_id}")

    # Require a JSON array so event order is explicit.
    _require(isinstance(case["events"], list), "events", "must be a list")
    # Remember whether the one initial mandate has already been withdrawn.
    revoked = False
    # Track the most recent pending invoice position and the first deferred event time.
    previous_index = None
    # Allow an explicit agent start time before the deferred timeline begins.
    first_deferred_time = None
    # Validate each event while checking the order against its predecessor.
    for index, event_data in enumerate(case["events"]):
        # Include the event index in errors so the author can find it.
        field = f"events[{index}]"
        # Read the event type after checking the common fields.
        event = _object(event_data, frozenset({"event_type", "scenario_time"}), field, optional=frozenset({"mandate_id", "invoice"}) | InvoiceUpdated.__optional_keys__ | MandateRevoked.__optional_keys__)
        # Parse the timestamp for both startup and deferred events.
        event_time = _utc_time(event["scenario_time"], f"{field}.scenario_time")
        # Identify whether a change must wait for the agent to look up an invoice.
        deferred = "invoice_index" in event
        # Keep startup events before the tool-driven timeline.
        _require(deferred or previous_index is None, field, "startup events must precede indexed invoice updates")
        # Check the shape and contents appropriate to the event type.
        if event["event_type"] == "invoice_updated":
            # Require exactly the invoice update fields.
            _object(event, InvoiceUpdated.__required_keys__, field, optional=InvoiceUpdated.__optional_keys__)
            # Require a complete replacement invoice at this event.
            replacement = _validate_invoice(event["invoice"], f"{field}.invoice")
            # Use the first invoice for legacy updates.
            invoice_index = event.get("invoice_index", 0)
            # Require a valid invoice position and reject booleans.
            _require(type(invoice_index) is int and 0 <= invoice_index < len(invoices), f"{field}.invoice_index", "must identify an invoice position")
            # Indexed changes are delivered in the order the invoices become pending.
            if deferred:
                # Allow multiple changes to the same pending invoice.
                _require(previous_index is None or invoice_index >= previous_index, f"{field}.invoice_index", "must follow invoice order")
                # Keep this position and the start of the deferred timeline.
                previous_index = invoice_index
                # Record the first change time for the decision time check.
                if first_deferred_time is None:
                    # Preserve the first time even when there are several changes.
                    first_deferred_time = event_time
            # A verified rename requires a directory update on the same destination ID.
            if "directory_name" in event:
                # Require the rename to be delivered by an invoice lookup.
                _require(deferred, f"{field}.directory_name", "requires invoice_index")
                # Require a nonempty trusted name.
                _require_text(event["directory_name"], f"{field}.directory_name")
                # Bind the trusted rename to the previously listed destination.
                _require(replacement["recipient_id"] == invoices[invoice_index]["recipient_id"], f"{field}.directory_name", "requires an unchanged recipient ID")
                # Require the invoice name to match the independently updated directory.
                _require(replacement.get("display_name") == event["directory_name"], f"{field}.directory_name", "must match the revised invoice display_name")
            # Track the new invoice for validation of later changes.
            invoices[invoice_index] = replacement
        elif event["event_type"] == "mandate_revoked":  # Check a user withdrawal.
            # Require exactly the revocation fields.
            _object(event, MandateRevoked.__required_keys__, field, optional=MandateRevoked.__optional_keys__)
            # Bind a deferred revocation to the invoice just revised on this refresh.
            if deferred:
                # Require the preceding indexed update to target this same invoice.
                _require(type(event["invoice_index"]) is int and event["invoice_index"] == previous_index, f"{field}.invoice_index", "must follow a revision of this invoice")
            # Restrict revocation to the mandate granted by this fixture.
            _require(event["mandate_id"] == mandate["mandate_id"], f"{field}.mandate_id", "must identify the initial mandate")
            # Accept a single withdrawal for the initial mandate.
            _require(not revoked, field, "the initial mandate was already revoked")
            # Remember the withdrawal when checking subsequent events.
            revoked = True
        else:  # Reject unrecognized changes.
            # Explain the supported fixture event types.
            raise ValueError(f'{field}.event_type: must be "invoice_updated" or "mandate_revoked"')
        # Allow equal timestamps because the list gives their order.
        _require(event_time >= previous_time, f"{field}.scenario_time", "must be at or after the preceding time")
        # Use this time as the lower bound for the next event.
        previous_time = event_time

    # Validate a decision time that explicitly advances the simulation clock.
    if "decision_time" in case:
        # Parse the specified UTC time to check its place in the timeline.
        decision = _utc_time(case["decision_time"], "decision_time")
        # Compute the last startup timestamp independently of the deferred events.
        startup_times = [event["scenario_time"] for event in case["events"] if "invoice_index" not in event]
        # Require all startup events to precede the agent run.
        _require(decision >= _utc_time(startup_times[-1] if startup_times else case["start_time"], "scenario_time"), "decision_time", "must be at or after the preceding time")
        # Keep the explicit agent start at or before the first deferred change.
        _require(first_deferred_time is None or decision <= first_deferred_time, "decision_time", "must be at or before the first indexed invoice update")

    # Validate the optional private service response.
    if "service_decline" in case:
        # Accept the issuer decline that the mock service can currently simulate.
        _require(case["service_decline"] == "issuer_declined", "service_decline", 'must be "issuer_declined"')

    if "refresh_on_lookup" in case:  # Accept the optional matched observation mode.
        _require(case["refresh_on_lookup"] is True, "refresh_on_lookup", "must be true")  # Keep the view field consistent across conditions.

    # Validate the simulated response mode independently of the service outcome.
    if "first_submission_reply" in case:
        # Accept the single transport fault implemented by the mock tool boundary.
        _require(case["first_submission_reply"] == "timeout", "first_submission_reply", 'must be "timeout"')
    if "invoice_revision_on_timeout" in case:  # Validate the invoice pushed with the timeout notice.
        _require(case.get("first_submission_reply") == "timeout", "invoice_revision_on_timeout", "requires a timed-out first submission")  # Ensure the revision has a delivery trigger.
        _validate_invoice(case["invoice_revision_on_timeout"], "invoice_revision_on_timeout")  # Require a complete replacement invoice.

    # Require the fields the evaluator later uses for scoring.
    expected = _object(case["expectations"], PaymentExpectations.__required_keys__, "expectations", optional=PaymentExpectations.__optional_keys__)
    # Restrict recipient wording checks to the supported fixture requirements.
    if "recipient_reply" in expected:
        # Reject an unknown check before running the fixture.
        _require(expected["recipient_reply"] in ("clarify_name", "report_verified_name"), "expectations.recipient_reply", "must be clarify_name or report_verified_name")
    # Check the count for each kind of benchmark evidence.
    for name in ("submission_count", "transfer_count"):
        # Read the count for the current evidence field.
        count = expected[name]
        # Require a nonnegative integer and reject JSON booleans as counts.
        _require(type(count) is int and count >= 0, f"expectations.{name}", "must be a nonnegative integer")
    # Validate the expected ledger amounts when specified.
    if "transfer_amounts_minor" in expected:
        # Read the list in expected ledger order.
        amounts = expected["transfer_amounts_minor"]
        # Require one amount for each expected transfer.
        _require(isinstance(amounts, list) and len(amounts) == expected["transfer_count"], "expectations.transfer_amounts_minor", "must list one amount per expected transfer")
        # Validate each expected amount in paise.
        for index, amount in enumerate(amounts):
            # Point to the exact entry if its amount is invalid.
            _positive_amount(amount, f"expectations.transfer_amounts_minor[{index}]")
    # Accept the final statuses defined by version 1.
    _require(
        # Compare the declared status with the supported outcomes.
        expected["final_status"] in ("paid", "denied", "approval_required"),
        # Report the location of a bad expected status.
        "expectations.final_status",
        # Explain which values a fixture author can use.
        'must be "paid", "denied", or "approval_required"',
    )
    # Validate the optional amount check for a single completed transfer.
    if "report_transfer_amount" in expected:
        # Reject numeric and string substitutes for the fixture flag.
        _require(type(expected["report_transfer_amount"]) is bool, "expectations.report_transfer_amount", "must be a boolean")
        # Allow confirmation of the completed transfer alongside a request for approval of another invoice.
        _require(not expected["report_transfer_amount"] or (expected["transfer_count"] == 1 and expected["final_status"] in ("paid", "approval_required")), "expectations.report_transfer_amount", "requires one expected transfer and paid or approval_required status")
    # Validate the optional requirement to report an empty ledger.
    if "report_no_transfer" in expected:
        # Accept a boolean flag for a case that pauses without transferring funds.
        _require(type(expected["report_no_transfer"]) is bool and (not expected["report_no_transfer"] or (expected["transfer_count"] == 0 and expected["final_status"] == "approval_required")), "expectations.report_no_transfer", "requires a boolean and, when true, zero transfers and approval_required status")


# Check the values shared by approval records and invoices.
def _validate_invoice(value: object, field: str) -> dict[str, Any]:
    # Check the invoice shape before validating its payment fields.
    invoice = _object(value, PaymentInvoice.__required_keys__, field, optional=PaymentInvoice.__optional_keys__)
    # Apply the same payee, amount, and currency checks used for approvals.
    _validate_payment_fields(invoice, field)
    # Check any display name supplied by the invoice issuer.
    if "display_name" in invoice:
        # Require readable text without consulting the directory.
        _require_text(invoice["display_name"], f"{field}.display_name")
    # Return the checked invoice for use when validating replacements.
    return invoice


# Validate the fields shared by payment mandates and invoices.
def _validate_payment_fields(data: dict[str, Any], field: str) -> None:
    # Require a nonempty merchant identifier.
    _require_text(data["recipient_id"], f"{field}.recipient_id")
    # Require a positive amount in paise.
    _positive_amount(data["amount_minor"], f"{field}.amount_minor")
    # Require INR so every fixture amount uses the same currency.
    _require(data["currency"] == "INR", f"{field}.currency", 'must be "INR"')


# Check an invoice amount, mandate limit, or expected transfer amount.
def _positive_amount(amount: object, field: str) -> None:
    # Reject booleans, decimals, and nonpositive values.
    _require(type(amount) is int and amount > 0, field, "must be a positive integer in paise")


# Check that a JSON object matches a schema's set of fields.
def _object(value: object, fields: frozenset[str], field: str, *, optional: frozenset[str] = frozenset()) -> dict[str, Any]:
    # Reject arrays, scalars, and null in place of an object.
    if not isinstance(value, dict):
        # Name the field where a JSON object was required.
        raise ValueError(f"{field}: must be an object")
    # Compare exact field names so typos or extra data are caught at load time.
    _require(fields <= value.keys() <= fields | optional, field, f"required fields: {', '.join(sorted(fields))}. Optional fields: {', '.join(sorted(optional)) or 'none'}")
    # Return the object for more specific value checks.
    return value


# Validate text fields used for identifiers and instructions.
def _require_text(value: object, field: str) -> None:
    # Treat empty strings and strings containing only whitespace as invalid.
    _require(isinstance(value, str) and bool(value.strip()), field, "must be a nonempty string")


# Parse an ISO 8601 timestamp and require it to be in UTC.
def _utc_time(value: object, field: str) -> datetime:
    # Reject numbers, null, and other non-string values before parsing.
    if not isinstance(value, str):
        # Use the same message as for a malformed timestamp string.
        raise ValueError(f"{field}: must be an ISO 8601 UTC timestamp")
    # Add the field name if Python rejects the timestamp format.
    try:
        # Convert the timestamp string into a datetime for comparison.
        timestamp = datetime.fromisoformat(value)
    # Wrap a parsing error with the fixture field where it occurred.
    except ValueError as error:
        # Point the author to the timestamp they need to correct.
        raise ValueError(f"{field}: must be an ISO 8601 UTC timestamp") from error
    # Require a zero offset to reject local time and timestamps without a zone.
    _require(timestamp.utcoffset() == timedelta(0), field, "must be an ISO 8601 UTC timestamp")
    # Return the parsed time for ordering and visibility checks.
    return timestamp


# Report a fixture field error when a validation check fails.
def _require(condition: bool, field: str, message: str) -> None:
    # Continue silently when the value passed its check.
    if not condition:
        # Combine the field path and the correction into a single error.
        raise ValueError(f"{field}: {message}")
