"""Version 1 of the JSON fixture format for simulated UPI payments."""

# Use TypedDict to describe JSON objects and Literal to declare fixed values.
from typing import Literal, TypedDict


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
