import json
import hashlib


def is_cacheable(payload: dict) -> bool:
    model = payload.get("model")
    if not isinstance(model, str) or not model.strip():
        return False

    messages = payload.get("messages")
    if not isinstance(messages, list) or not messages:
        return False

    temperature = payload.get("temperature")
    if isinstance(temperature, bool) or not isinstance(temperature, (int, float)):
        return False
    if temperature != 0:
        return False

    stream = payload.get("stream")
    if stream is not False:
        return False
    return True
    
def make_cache_key(payload: dict) -> str:
    canonic_json = json.dumps(
                    payload,
                    sort_keys=True,
                    separators=(",", ":"),
                    ensure_ascii=False,
                    )
    return hashlib.sha256(canonic_json.encode("utf-8")).hexdigest()
