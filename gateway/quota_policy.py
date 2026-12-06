DEFAULT_MAX_TOKENS = 128


def estimate_reservation_tokens(payload: dict) -> int:
    messages = payload["messages"]
    input_bytes = sum(
        len(message["content"].encode("utf-8"))
        for message in messages
    )

    max_tokens = payload.get("max_tokens", DEFAULT_MAX_TOKENS)
    return input_bytes + 16 * len(messages) + 32 + max_tokens
