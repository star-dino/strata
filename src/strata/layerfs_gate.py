"""PreToolUse in the author's private namespace. Only the host releases a write."""
import json
import sys
import time


def enter(event, ticket):
    if event["tool_name"] not in ("Bash", "apply_patch"):
        return
    parent = event.get("parent_tool_use_id")
    until = time.monotonic() + 10
    while True:
        try:
            with open(ticket, "x") as handle:
                handle.write(event["tool_use_id"])
            return
        except FileExistsError:
            # Codex also emits a nested apply_patch hook for a Bash heredoc.
            if parent and event["tool_name"] == "apply_patch":
                with open(ticket) as handle:
                    if handle.read() == parent:
                        return
            if time.monotonic() >= until:
                raise TimeoutError("Wait for the previous command to finish.")
            time.sleep(0.01)


if __name__ == "__main__":
    try:
        enter(json.load(sys.stdin), "/run/strata-gate/busy")
    except Exception as exc:
        print(exc, file=sys.stderr)
        sys.exit(2)
