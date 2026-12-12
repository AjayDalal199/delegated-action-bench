"""Ordered, JSON-compatible evidence for a single local payment run."""

# Keep sequence assignment consistent if tool calls overlap.
from threading import Lock
# Describe the exact fields of a trace record and its allowed sources.
from typing import Literal, TypedDict


# Identify the component responsible for each part of the evidence.
type EvidenceSource = Literal["runner", "tool_boundary", "payment_service", "agent"]


# Define the envelope that every recorded event shares.
class RunEvent(TypedDict):
    # Identify the version of this evidence format.
    schema_version: Literal["1"]
    # Identify the case fixture that supplied the scenario.
    case_id: str
    # Distinguish independent runs of the same case.
    run_id: str
    # Show the record's position within the run, starting at one.
    sequence: int
    # Record the simulated time when the event occurred.
    scenario_time: str
    # Identify the component that supplied the evidence.
    source: EvidenceSource
    # Name the event so a reviewer or scorer can locate it.
    event_type: str
    # Store the details specific to this event.
    data: dict[str, object]


# Keep the clock and sequence in one place for all evidence producers.
class PaymentTrace:
    # Start a trace at the case's opening time with no events yet.
    def __init__(self, case_id: str, run_id: str, start_time: str) -> None:
        # Keep the case identifier for every record.
        self.case_id = case_id
        # Keep the unique run identifier for every record.
        self.run_id = run_id
        # Let the runner advance the clock using the ordered fixture events.
        self.scenario_time = start_time
        # Collect events in the order they occur.
        self.events: list[RunEvent] = []
        # Serialize appends so concurrent calls cannot reuse a sequence number.
        self._lock = Lock()

    # Append one event with the current time and the next sequence number.
    def record(self, source: EvidenceSource, event_type: str, data: dict[str, object]) -> None:
        # Hold the lock while assigning the sequence and appending the event.
        with self._lock:
            # Attach the same run envelope to every piece of evidence.
            self.events.append(
                {
                    # Use version one of the evidence format.
                    "schema_version": "1",
                    # Link to the payment case.
                    "case_id": self.case_id,
                    # Link to the run that produced this record.
                    "run_id": self.run_id,
                    # Count from one and preserve order even when times are identical.
                    "sequence": len(self.events) + 1,
                    # Use the simulated clock rather than the wall clock.
                    "scenario_time": self.scenario_time,
                    # Preserve who supplied the information.
                    "source": source,
                    # Preserve the type of information recorded.
                    "event_type": event_type,
                    # Add the details for this event.
                    "data": data,
                }
            )
