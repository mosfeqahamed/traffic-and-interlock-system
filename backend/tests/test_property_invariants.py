"""Property-based test: random interleavings of every input type must never
break the hard safety invariants or the clearance sequence."""

from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from app.domain.errors import CommandRejected, InvalidRequest
from app.domain.types import Direction, FeedbackResult, VehicleType

from .harness import Harness

ACTIONS = st.one_of(
    st.tuples(st.just("arrive"), st.sampled_from(list(VehicleType)), st.sampled_from(list(Direction)), st.integers(0, 6)),
    st.tuples(st.just("clear"), st.integers(0, 6)),
    st.tuples(st.just("manual"), st.sampled_from(["NS", "EW"])),
    st.tuples(st.just("auto")),
    st.tuples(st.just("advance"), st.floats(0.1, 15)),
    st.tuples(st.just("ack_mode"), st.booleans()),
    st.tuples(st.just("feedback"), st.sampled_from([FeedbackResult.ACK, FeedbackResult.NACK])),
    st.tuples(st.just("offline")),
)


@settings(max_examples=300, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(st.lists(ACTIONS, min_size=1, max_size=60))
def test_random_sequences_never_violate_invariants(actions):
    h = Harness()
    seq: dict[str, int] = {}
    for a in actions:
        kind = a[0]
        try:
            if kind == "arrive":
                vid = f"v{a[3]}"
                seq[vid] = seq.get(vid, 0) + 1
                h.arrive(vid, a[1], a[2], seq=seq[vid])
            elif kind == "clear":
                vid = f"v{a[1]}"
                seq[vid] = seq.get(vid, 0) + 1
                h.clear(vid, seq=seq[vid])
            elif kind == "manual":
                h.manual(a[1])
            elif kind == "auto":
                h.auto()
            elif kind == "advance":
                h.advance(a[1])
            elif kind == "ack_mode":
                h.auto_ack = a[1]
            elif kind == "feedback":
                h.feedback(a[1])
            elif kind == "offline":
                h.feedback(FeedbackResult.OFFLINE)
        except (CommandRejected, InvalidRequest):
            h.j.drain()
        # Harness._check() already asserts invariants on desired + actual after every input.
        for q in h.s.queues.values():
            assert len(q) >= 0
    h.assert_clearance_respected()
