

def estimate_reservation_tokens(
    payload: dict,
) -> int:
    messages = payload["messages"][0]["content"]

    m = len(messages)
    byte_message = messages.encode("utf-8")

    total_bytes = len(byte_message) + 16 * m + 32

    return total_bytes
