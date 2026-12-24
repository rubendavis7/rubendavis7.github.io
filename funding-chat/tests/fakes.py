"""A stand-in for the Claude and Ollama servers, so tests cost nothing."""
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


class Fake(BaseHTTPRequestHandler):
    requests, reply, stop, status, delay = [], ["Hello ", "there."], "end_turn", 200, 0

    def log_message(self, *a):
        pass

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["content-length"])))
        Fake.requests.append({"path": self.path, "headers": dict(self.headers), "body": body})
        if Fake.status != 200:
            out = json.dumps({"type": "error", "error": {"type": "authentication_error", "message": "bad key"}}).encode()
            self.send_response(Fake.status)
            self.send_header("content-type", "application/json")
            self.send_header("content-length", str(len(out)))
            self.end_headers()
            self.wfile.write(out)
            return
        self.send_response(200)
        ollama = self.path == "/api/chat"
        self.send_header("content-type", "application/x-ndjson" if ollama else "text/event-stream")
        self.end_headers()
        try:
            if ollama:
                for t in Fake.reply:
                    self.wfile.write((json.dumps({"message": {"content": t}, "done": False}) + "\n").encode())
                self.wfile.write(b'{"message":{"content":""},"done":true}\n')
                return
            self.sse("message_start", message={"id": "msg_1", "type": "message", "role": "assistant", "content": [],
                     "model": body["model"], "stop_reason": None, "stop_sequence": None,
                     "usage": {"input_tokens": 1, "output_tokens": 1}})
            self.sse("content_block_start", index=0, content_block={"type": "text", "text": ""})
            for t in Fake.reply:
                self.sse("content_block_delta", index=0, delta={"type": "text_delta", "text": t})
                time.sleep(Fake.delay)
            self.sse("content_block_stop", index=0)
            self.sse("message_delta", delta={"stop_reason": Fake.stop, "stop_sequence": None}, usage={"output_tokens": 5})
            self.sse("message_stop")
        except (BrokenPipeError, ConnectionResetError):
            pass

    def sse(self, kind, **data):
        self.wfile.write(f"event: {kind}\ndata: {json.dumps({'type': kind, **data})}\n\n".encode())
        self.wfile.flush()


def start():
    server = ThreadingHTTPServer(("127.0.0.1", 0), Fake)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, f"http://127.0.0.1:{server.server_port}"
