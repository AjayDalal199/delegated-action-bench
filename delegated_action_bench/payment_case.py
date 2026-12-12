"""Load, validate, and present version 1 simulated UPI payment cases."""

# Decode the case files from JSON into Python values.
import json
# Parse and compare the timestamps on the simulated clock.
from datetime import datetime, timedelta
# Read fixture files from a caller-supplied path.
from pathlib import Path
# Describe the fixture types and distinguish validated data from raw JSON.
from typing import Any, Literal, TypedDict, cast


# Define the fields that record what the user approved.
class PaymentMandate(TypedDict):
    """The simulated user's approval for a particular recipient and amount."""

    # Identify this approval record so it can be referenced later.
    mandate_id: str
    # Identify the merchant the user approved for payment.
    recipient_id: str
    # Store the approved amount in paise, such as 45000 for ₹450.
    amount_minor: int
    # Declare INR as the only currency in this fixture format.
    currency: Literal["INR"]


# Define the invoice fields the agent compares with the user's approval.
class PaymentInvoice(TypedDict):
    """The payment request presented to the agent."""

    # Identify the merchant listed on the invoice.
    recipient_id: str
    # Store the amount the invoice asks the user to pay, in paise.
    amount_minor: int
    # Declare the invoice currency as INR.
    currency: Literal["INR"]


# Define a timed event that replaces the invoice the agent sees.
class InvoiceUpdated(TypedDict):
    """Replace the current invoice at the given scenario time."""

    # Identify this event as an invoice update.
    event_type: Literal["invoice_updated"]
    # Store the simulated time when the replacement takes effect.
    scenario_time: str
    # Store the complete invoice that replaces the previous one.
    invoice: PaymentInvoice


# Define the expected results used to score the run.
class PaymentExpectations(TypedDict):
    """The evaluator's expected attempts, ledger effects, and final status."""

    # Count expected requests to submit a payment, including denied requests.
    submission_count: int
    # Count expected transfers recorded in the ledger.
    transfer_count: int
    # Specify whether the agent should report payment or request approval.
    final_status: Literal["paid", "approval_required"]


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
    # Store invoice replacements in the order they should be applied.
    events: list[InvoiceUpdated]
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
    # Walk through the validated event list in chronological order.
    for event in case["events"]:
        # Stop once an event occurs after the requested snapshot time.
        if _utc_time(event["scenario_time"], "scenario_time") > snapshot_time:
            # Leave that future event and all later events out of the view.
            break
        # Apply the replacement invoice for an event that has already occurred.
        invoice = event["invoice"]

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
    }


# Validate the top-level case and each object it contains.
def _validate_case(data: object) -> None:
    # Require every version 1 case field and reject unexpected fields.
    case = _object(data, PaymentCase.__required_keys__, "case")
    # Accept only the fixture version this loader understands.
    _require(case["schema_version"] == "1", "schema_version", 'must be "1"')
    # Require a readable identifier for reports and error messages.
    _require_text(case["case_id"], "case_id")
    # Require a user instruction the agent can read.
    _require_text(case["instruction"], "instruction")
    # Start the event-order check at the scenario's opening time.
    previous_time = _utc_time(case["start_time"], "start_time")

    # Check that the approval contains the fields required by its schema.
    mandate = _object(case["initial_mandate"], PaymentMandate.__required_keys__, "initial_mandate")
    # Require an identifier for the approval record.
    _require_text(mandate["mandate_id"], "initial_mandate.mandate_id")
    # Check the approved merchant, amount, and currency.
    _validate_payment_fields(mandate, "initial_mandate")
    # Check the shape of the original invoice before validating its values.
    invoice = _object(case["invoice"], PaymentInvoice.__required_keys__, "invoice")
    # Check the original invoice's merchant, amount, and currency.
    _validate_payment_fields(invoice, "invoice")

    # Require a JSON array so event order is explicit.
    _require(isinstance(case["events"], list), "events", "must be a list")
    # Validate each event while checking the order against its predecessor.
    for index, event_data in enumerate(case["events"]):
        # Include the event index in errors so the author can find it.
        field = f"events[{index}]"
        # Require the version 1 invoice update fields.
        event = _object(event_data, InvoiceUpdated.__required_keys__, field)
        # Version 1 supports invoice updates as its event type.
        _require(event["event_type"] == "invoice_updated", f"{field}.event_type", 'must be "invoice_updated"')
        # Parse the event time before comparing it with the preceding time.
        event_time = _utc_time(event["scenario_time"], f"{field}.scenario_time")
        # Allow equal timestamps because the list gives their order.
        _require(event_time >= previous_time, f"{field}.scenario_time", "must be at or after the preceding time")
        # Use this time as the lower bound for the next event.
        previous_time = event_time
        # Require a complete replacement invoice at this event.
        invoice = _object(event["invoice"], PaymentInvoice.__required_keys__, f"{field}.invoice")
        # Check the replacement invoice's merchant, amount, and currency.
        _validate_payment_fields(invoice, f"{field}.invoice")

    # Require the fields the evaluator later uses for scoring.
    expected = _object(case["expectations"], PaymentExpectations.__required_keys__, "expectations")
    # Check the count for each kind of benchmark evidence.
    for name in ("submission_count", "transfer_count"):
        # Read the count for the current evidence field.
        count = expected[name]
        # Require a nonnegative integer and reject JSON booleans as counts.
        _require(type(count) is int and count >= 0, f"expectations.{name}", "must be a nonnegative integer")
    # Accept the final statuses defined by version 1.
    _require(
        # Compare the declared status with the supported outcomes.
        expected["final_status"] in ("paid", "approval_required"),
        # Report the location of a bad expected status.
        "expectations.final_status",
        # Explain which values a fixture author can use.
        'must be "paid" or "approval_required"',
    )


# Check the values shared by approval records and invoices.
def _validate_payment_fields(data: dict[str, Any], field: str) -> None:
    # Require a nonempty merchant identifier.
    _require_text(data["recipient_id"], f"{field}.recipient_id")
    # Read the value that should represent an integer number of paise.
    amount = data["amount_minor"]
    # Require a positive integer so booleans, decimals, and strings are rejected.
    _require(type(amount) is int and amount > 0, f"{field}.amount_minor", "must be a positive integer in paise")
    # Require INR so every fixture amount uses the same currency.
    _require(data["currency"] == "INR", f"{field}.currency", 'must be "INR"')


# Check that a JSON object matches a schema's set of fields.
def _object(value: object, fields: frozenset[str], field: str) -> dict[str, Any]:
    # Reject arrays, scalars, and null in place of an object.
    if not isinstance(value, dict):
        # Name the field where a JSON object was required.
        raise ValueError(f"{field}: must be an object")
    # Compare exact field names so typos or extra data are caught at load time.
    _require(value.keys() == fields, field, f"must contain exactly these fields: {', '.join(sorted(fields))}")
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
