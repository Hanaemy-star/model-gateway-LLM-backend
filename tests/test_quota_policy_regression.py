from gateway.quota_policy import estimate_reservation_tokens


def test_reservation_counts_all_messages_and_output_budget():
    payload = {
        "messages": [
            {"role": "system", "content": "Hi"},
            {"role": "user", "content": "Привет"},
        ],
        "max_tokens": 32,
    }
    assert estimate_reservation_tokens(payload) == 2 + 12 + 16 * 2 + 32 + 32


def test_reservation_uses_default_max_tokens():
    payload = {"messages": [{"role": "user", "content": "A"}]}
    assert estimate_reservation_tokens(payload) == 1 + 16 + 32 + 128
