#!/usr/bin/env python3
"""Record the messages Studio sends the entity-status agent for one item (STU-2368/2383).

Runs the real ``entity-status-verdicts`` fan-out over a one-item input, with the
SMART tier pointed at a local OpenAI-compatible stub that records each chat
request and answers a fixed verdict: no model is called. Writes ``captured.json``
next to this file: the fan-out ``item`` as the pre stage emits it, and the
``user_message`` Studio built from it, and the ``system_message`` it served
(JSON, so the bytes survive editors). The repo files Studio inlines in the system
message are recorded as placeholders, so editing them needs no re-capture.
Re-run after a Studio upgrade:

    PYTHONPATH=. python tests/fixtures/trio_user_turn/capture.py
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import yaml

from wiki_creator import studio_io
from wiki_creator.book_search import select_passages
from wiki_creator.lang import load_lang_config

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
AGENT = ROOT / ".studio" / "agents" / "entity-status.agent.yaml"
INVARIANTS = ROOT / ".studio" / "invariants.md"
CHAPTERS = {
    "c1": "Toto barked at the scarecrow.\n\n"
    "Dorothy stared as the Wicked Witch melted away into a brown shapeless mass.",
    "c2": "Dorothy picked up the silver shoes and ran home. \"Home,\" said Dorothy, smiling.",
}
REPLY = json.dumps({"status": "alive", "quote": "Dorothy picked up the silver shoes and ran home."})


def inlined_sources() -> dict[str, str]:
    """Placeholder in the recorded system message -> the repo text Studio serves there."""
    return {
        "{{agent.system_prompt}}": yaml.safe_load(AGENT.read_text(encoding="utf-8"))["system_prompt"],
        "{{invariants.md}}": INVARIANTS.read_text(encoding="utf-8"),
    }


def _stub(requests: list[dict]) -> HTTPServer:
    class Handler(BaseHTTPRequestHandler):
        def _send(self, body: str, ctype: str = "application/json") -> None:
            data = body.encode()
            self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self) -> None:
            self._send(json.dumps({"data": []}))

        def do_POST(self) -> None:
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            requests.append(body)
            if body.get("stream"):
                delta = {"role": "assistant", "content": REPLY}
                chunk = {"choices": [{"index": 0, "delta": delta, "finish_reason": "stop"}], "model": body["model"]}
                self._send(f"data: {json.dumps(chunk)}\n\ndata: [DONE]\n\n", "text/event-stream")
            else:
                message = {"role": "assistant", "content": REPLY}
                self._send(json.dumps({"choices": [{"index": 0, "message": message, "finish_reason": "stop"}],
                                       "model": body["model"]}))

        def log_message(self, *_args: object) -> None:
            pass

    return HTTPServer(("127.0.0.1", 0), Handler)


def main() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        project = Path(tmp)
        shutil.copytree(ROOT / ".studio", project / ".studio", ignore=shutil.ignore_patterns("runs", "config.yaml"))
        chapters = project / "chapters.json"
        chapters.write_text(json.dumps({"chapters": CHAPTERS}, ensure_ascii=False), encoding="utf-8")
        markers = load_lang_config("en").get("status_markers", [])
        item = {
            "book_title": "The Wonderful Wizard of Oz (édition française)",
            "name": "Dorothy",
            "aliases": ["Dorothy"],
            "passages": select_passages(CHAPTERS, {}, "Dorothy", ["Dorothy"], markers),
            "prompt_fingerprint": studio_io.prompt_fingerprint([AGENT, chapters], {}),
        }
        run_input = {
            "book_title": item["book_title"],
            "entities": [{k: item[k] for k in ("name", "aliases", "passages")}],
            "prompt_fingerprint": item["prompt_fingerprint"],
        }
        (project / "input.yaml").write_text(yaml.safe_dump(run_input, allow_unicode=True), encoding="utf-8")

        requests: list[dict] = []
        server = _stub(requests)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        base = f"http://127.0.0.1:{server.server_address[1]}"
        shutil.copy(project / ".studio" / "config.example.yaml", project / ".studio" / "config.yaml")
        env = {**os.environ, "OLLAMA_BASE_URL": base, "STUDIO_SMART_PROVIDER": "ollama", "STUDIO_SMART_MODEL": "stub"}
        subprocess.run(
            ["studio", "run", "entity-status-verdicts", "--input-file", "input.yaml"],
            cwd=project, env=env, check=True,
        )
        server.shutdown()
        studio_version = subprocess.run(["studio", "--version"], capture_output=True, text=True, check=True).stdout.strip()

    if len(requests) != 1:
        raise SystemExit(f"expected one chat request, got {len(requests)}")
    content = {m["role"]: m["content"] for m in requests[0]["messages"]}
    system = content["system"]
    for placeholder, text in inlined_sources().items():
        if system.count(text) != 1:
            raise SystemExit(f"{placeholder} is not served verbatim exactly once")
        system = system.replace(text, placeholder)
    captured = {"studio": studio_version, "item": item,
                "system_message": system, "user_message": content["user"]}
    (HERE / "captured.json").write_text(json.dumps(captured, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"captured {len(system)} + {len(content['user'])} chars from {requests[0]['model']}")


if __name__ == "__main__":
    main()
