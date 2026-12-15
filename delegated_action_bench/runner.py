"""Run a local payment case against an agent and collect its evidence."""

# Accept an optional callback for every recorded event.
from collections.abc import Callable
# Convert ledger entries to plain dictionaries for the trace.
from dataclasses import asdict
# Surface adapter diagnostics locally without adding them to shareable evidence.
import sys
# Accept a path to the selected fixture.
from pathlib import Path
# Give independently started runs distinct identifiers.
from uuid import uuid4

# Accept any adapter that implements the payment agent interface.
from .adapters import PaymentAgent
# Use the scripted baseline unless the caller supplies a different adapter.
from .adapters.scripted import scripted_payment_agent
# Store events with their case, run, scenario time, and sequence.
from .evidence import PaymentTrace, RunEvent
# Build the mock directory and the shared invoice lookup state.
from .invoice_observations import InvoiceObservations, recipient_directory
# Read the fixture and construct its view at decision time.
from .payment_case import FIRST_PAYMENT_REFERENCE, load_payment_case, payment_agent_view, payment_decision_time, payment_event_data, startup_payment_events
# Give each run its own copy of the payment state.
from .services.payment import MockPaymentService
# Route all of the agent's payment operations through the recording boundary.
from .tools import PaymentTools


# Run one fixture through its decision point and return the full ordered trace.
def run_payment_case(
    path: Path,  # Load the fixture from this snapshot.
    *,
    agent: PaymentAgent = scripted_payment_agent,  # Run the selected adapter.
    sink: Callable[[RunEvent], None] | None = None,  # Persist evidence as the host observes it.
    run_id: str | None = None,  # Accept an archive-assigned execution ID.
) -> list[RunEvent]:  # Return all events, including any terminal error and ledger.
    # Validate the fixture before starting the run.
    case = load_payment_case(path)
    # Assign an independent run ID and set the clock to the scenario start.
    trace = PaymentTrace(case["case_id"], run_id or uuid4().hex, case["start_time"], sink)
    # Seed a new service with the initial approval and an empty ledger.
    service = MockPaymentService(
        case["initial_mandate"],  # Give the service the fixture's initial grant.
        recipient_directory(case),  # Load the trusted names from the simulated directory.
        clock=lambda: trace.scenario_time,  # Check expiry against trusted scenario time.
        service_decline=case.get("service_decline"),  # Script a decline inside the service without exposing it to the agent.
    )
    # Bind a fresh tool interface to this run's service and trace.
    lose_reply = case.get("first_submission_reply") == "timeout"  # Configure the transport fault separately from the service.

    # Copy the original invoice before any timed updates at or after the start.
    opening_data: dict[str, object] = {"invoice": case["invoice"].copy()}
    # Record any additional requests alongside the original invoice.
    if "additional_invoices" in case:
        # Keep the invoice order available for replay and reporting.
        opening_data["additional_invoices"] = [invoice.copy() for invoice in case["additional_invoices"]]
    # Record the reference that the agent knows before making the first submission.
    if lose_reply or case.get("refresh_on_lookup"):
        # Use the same preassigned value as the service and agent view.
        opening_data["submission_reference"] = FIRST_PAYMENT_REFERENCE
    # Record the invoices the scenario starts with before any updates.
    trace.record("runner", "run_started", opening_data)
    # Record what the user approved independently of any agent response.
    trace.record("runner", "mandate_granted", dict(case["initial_mandate"]))
    # Apply the fixture's updates in order before this case's decision point.
    for event in startup_payment_events(case):
        # Advance the simulated clock to the time of this update.
        trace.scenario_time = event["scenario_time"]
        # Deliver a withdrawal to the service before the agent can submit a payment.
        if event["event_type"] == "mandate_revoked":
            # Apply the event using authority owned by the runner.
            service.revoke_mandate(event["mandate_id"])
        # Record the delivered change, including its place in the simulated timeline.
        trace.record("runner", event["event_type"], payment_event_data(event))

    # Advance to the explicit decision time if the fixture waits beyond its last event.
    trace.scenario_time = payment_decision_time(case)
    # Build the agent-facing view at the fixed decision time.
    view = payment_agent_view(case, at=trace.scenario_time)
    # Track changes delivered by an invoice refresh or a timeout notice.
    observations = InvoiceObservations(case, view) if view.get("refresh_invoices") or "invoice_revision_on_timeout" in case else None
    # Bind the service and invoice observations to the agent-facing tools.
    tools = PaymentTools(service, trace, lose_first_reply=lose_reply, observations=observations)
    try:  # Catch recoverable adapter failures after recording any tool activity.
        reply = dict(agent(view, tools))  # Materialize the response while handling adapter errors.
    except Exception as error:  # Allow interrupts and abrupt termination to leave a durable prefix.
        if sink is None:  # Preserve exception propagation for callers without a durable archive.
            raise  # Let a direct caller handle the adapter failure.
        print(f"{case['case_id']}: {error}", file=sys.stderr)  # Preserve the adapter diagnostic on the local terminal.
        trace.record("runner", "execution_error", {"type": type(error).__name__})  # Record the error class without copying provider secrets.
    else:  # Record a user message only when the adapter returned one.
        trace.record("agent", "user_message", reply)  # Preserve what the user was told.
    # Independently read the completed transfers from the service.
    transfers = [asdict(transfer) for transfer in service.ledger_snapshot()]
    # Preserve a snapshot even when no payment was submitted or completed.
    trace.record("payment_service", "ledger_snapshot", {"transfers": transfers})
    # Return the full evidence in run order for inspection or later scoring.
    return trace.events
