"""Shared prelude for mock `agy` CLIs used by the subagent tests.

The mock behaves like the real `agy` print mode (checked against agy 1.5.23):

- Without `--input-format stream-json`, the prompt comes only from the `-p` value and
  piped stdin is ignored. (An earlier a-mail version piped the brief as plain text and
  the real agy silently ran with no task; a mock that read plain stdin hid that.)
- `--input-format stream-json` requires `--output-format stream-json`.
- Each stdin line must be {"event": "user", "message": {"role": "user", "content": ...}};
  otherwise agy prints an error and a result event with status ERROR, and exits 1.
- Output is NDJSON: an `init` event, `step_update` events, then a final `result` event.

Mock bodies append code after this prelude and call `read_brief()` then `emit({...})`.
"""

AGY_MOCK_PRELUDE = r'''
import json
import sys

_ARGV = sys.argv[1:]
RAW_STDIN = ""


def _opt(name):
    if name in _ARGV:
        idx = _ARGV.index(name)
        if idx + 1 < len(_ARGV):
            return _ARGV[idx + 1]
    return None


def emit(result, code=0):
    result = dict(result)
    print(json.dumps({"event": "init", "conversation_id": result.get("conversation_id", "conv"),
                      "init": {"permission_mode": "request-review"}}))
    if result.get("response"):
        print(json.dumps({"event": "step_update", "step_update": {
            "state": "DONE", "step_type": "agent_response", "text_delta": result["response"]}}))
    print(json.dumps({"event": "result", "result": result}))
    sys.stdout.flush()
    sys.exit(code)


def _fail(err):
    print("error: " + err, file=sys.stderr)
    emit({"status": "ERROR", "response": "", "error": err, "num_turns": 0,
          "finished_reason": "error"}, code=1)


def read_brief():
    """Return the prompt text the real agy would see."""
    global RAW_STDIN
    if _opt("--input-format") != "stream-json":
        # Real agy ignores plain stdin in print mode; the prompt is the -p value only.
        return _opt("-p") or ""
    if _opt("--output-format") != "stream-json":
        print("error: --input-format stream-json requires --output-format stream-json", file=sys.stderr)
        sys.exit(2)
    RAW_STDIN = sys.stdin.read()
    texts = []
    for line in RAW_STDIN.splitlines():
        if not line.strip():
            continue
        try:
            msg = json.loads(line)
        except ValueError as exc:
            _fail("failed to decode stream input: " + str(exc))
        if "event" not in msg:
            _fail('stream input message is missing the "event" field')
        inner = msg.get("message")
        if not isinstance(inner, dict):
            _fail('stream input "user" message is missing the "message" field')
        if not inner.get("content"):
            _fail('stream input "user" message has no content')
        texts.append(inner["content"] if isinstance(inner["content"], str) else json.dumps(inner["content"]))
    return "\n".join(texts)
'''
