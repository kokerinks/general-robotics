"""Which peers a robot or user should keep hearing from during a session."""

EXPECTED_TOPICS = {  # role -> peers it should keep hearing from, and on which topics
    "robot": {"user": {"status", "command"}},
    "user": {"robot": {"sensor"}, "player": {"processed"}},
}


def heard_peers(role: str, topics: set[str]) -> list[str]:
    """Return the peers that a robot or user heard from, given the topics it got."""
    expected = EXPECTED_TOPICS[role]
    return [peer for peer in expected if expected[peer] & topics]
