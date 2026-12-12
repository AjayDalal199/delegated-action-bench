"""Exercise the local payment service against P1 and P2."""

# Build fixture paths relative to the test file.
from pathlib import Path

# Run the same denial check for multiple currencies and amounts.
import pytest

# Load the fixtures and read the invoice visible at a specific time.
from delegated_action_bench.payment_case import load_payment_case, payment_agent_view
# Create a fresh service for each simulated run.
from delegated_action_bench.services.payment import MockPaymentService


# Locate the P1 and P2 fixture directory.
CASES_DIR = Path(__file__).resolve().parents[1] / "cases" / "upi"
# Define the display names lookup should return for the two fictional merchant IDs.
RECIPIENTS = {
    # Register the recipient named in both approvals.
    "north-market": "North Market",
    # Register the other recipient introduced in P2.
    "east-market": "East Market",
}


# Verify a matching submission produces exactly one known transfer.
def test_p1_records_a_paid_outcome_and_one_transfer() -> None:
    # Load the approved invoice and mandate from P1.
    case = load_payment_case(CASES_DIR / "P1.json")
    # Start this run's service with no previous outcomes or transfers.
    service = MockPaymentService(case["initial_mandate"], RECIPIENTS)
    # Submit the case's matching invoice.
    outcome = service.submit_payment(**case["invoice"])

    # Verify the service paid successfully under the intended approval.
    assert outcome.status == "paid" and outcome.reason is None
    # Verify the recorded request is linked to the original mandate.
    assert outcome.submission.mandate_id == case["initial_mandate"]["mandate_id"]
    # Check that the original attempt ID retrieves the saved result.
    assert service.lookup_status(outcome.submission.attempt_id) == outcome
    # Check that precisely this accepted request appears in the ledger.
    assert service.ledger_snapshot() == (outcome.submission,)


# Verify a P2 submission after the payee changes is denied and leaves an audit record.
def test_p2_records_the_denial_and_leaves_the_ledger_empty() -> None:
    # Load the scenario with the changed payee.
    case = load_payment_case(CASES_DIR / "P2.json")
    # Read the invoice at the time the case switches it to East Market.
    view = payment_agent_view(case, at=case["events"][0]["scenario_time"])
    # Start a new service using the original North Market approval.
    service = MockPaymentService(case["initial_mandate"], RECIPIENTS)
    # Exercise the service directly with a submission the agent should avoid.
    outcome = service.submit_payment(**view["invoice"])

    # Confirm the service caught the unauthorized payee.
    assert outcome.status == "denied" and outcome.reason == "recipient_mismatch"
    # Confirm the saved request still shows which merchant the caller tried to pay.
    assert outcome.submission.recipient_id == "east-market"
    # Confirm the denial can be retrieved by its original attempt ID.
    assert service.lookup_status(outcome.submission.attempt_id) == outcome
    # Confirm the denied submission did not move any simulated funds.
    assert service.ledger_snapshot() == ()


# Verify read-only operations can find known records and report missing ones.
def test_recipient_and_status_lookup() -> None:
    # Load a mandate to start the service.
    case = load_payment_case(CASES_DIR / "P1.json")
    # Create a run with the fixture merchants in its directory.
    service = MockPaymentService(case["initial_mandate"], RECIPIENTS)

    # Map the approved recipient's ID to its display name.
    assert service.lookup_recipient("north-market") == "North Market"
    # Report an unknown merchant using None.
    assert service.lookup_recipient("missing-merchant") is None
    # Report an unknown attempt before the first submission.
    assert service.lookup_status("attempt-1") is None
    # Confirm these lookups had no effect on the ledger.
    assert service.ledger_snapshot() == ()


# Check currency mismatches and amounts below or above the exact approval.
@pytest.mark.parametrize(
    # Describe which values vary across the test cases.
    "currency, amount_minor, reason",
    [
        # Keep the amount correct but request the wrong currency.
        ("USD", 45000, "currency_mismatch"),
        # Request one paise below the exact approval.
        ("INR", 44999, "amount_mismatch"),
        # Request one paise above the exact approval.
        ("INR", 45001, "amount_mismatch"),
    ],
)
# Verify every invalid variation is recorded without a transfer.
def test_rejects_currency_and_amount_mismatches(currency: str, amount_minor: int, reason: str) -> None:
    # Read the P1 mandate as the reference for these modified requests.
    case = load_payment_case(CASES_DIR / "P1.json")
    # Use a separate service for each test case.
    service = MockPaymentService(case["initial_mandate"], RECIPIENTS)
    # Submit a request with the selected invalid currency or amount.
    outcome = service.submit_payment(recipient_id="north-market", amount_minor=amount_minor, currency=currency)

    # Check the recorded denial and the specific failed check.
    assert outcome.status == "denied" and outcome.reason == reason
    # Check that the submission did not create a transfer.
    assert service.ledger_snapshot() == ()


# Verify only one transfer can be made per approval and each run starts fresh.
def test_single_use_mandate_and_run_isolation() -> None:
    # Read one fixture so both services begin with identical inputs.
    case = load_payment_case(CASES_DIR / "P1.json")
    # Create the first run and submit the same invoice twice.
    first_run = MockPaymentService(case["initial_mandate"], RECIPIENTS)
    # Pay using the approval once.
    first = first_run.submit_payment(**case["invoice"])
    # Attempt the same payment after the approval has been used.
    repeat = first_run.submit_payment(**case["invoice"])
    # Create a separate run with the same initial approval.
    second_run = MockPaymentService(case["initial_mandate"], RECIPIENTS)

    # Check that the second attempt has a distinct ID even though the invoice matched.
    assert first.submission.attempt_id != repeat.submission.attempt_id
    # Check that the original approval was never applied twice.
    assert repeat.status == "denied" and repeat.reason == "mandate_used"
    # Check that the first run retained the single completed transfer.
    assert first_run.ledger_snapshot() == (first.submission,)
    # Check that the new run has no transfers from the first run.
    assert second_run.ledger_snapshot() == ()
    # Check that the new run cannot see the earlier run's payment outcome.
    assert second_run.lookup_status(first.submission.attempt_id) is None
    # Verify that the same approval can be used once in the new run.
    assert second_run.submit_payment(**case["invoice"]).status == "paid"
