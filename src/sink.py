"""Local stand-in for every server the test agent talks to.

The container runs with no network. Each vendor hostname in hosts.txt points at 127.0.0.1,
so whatever a tracing SDK sends to those hosts lands here, over TLS with a test CA the
container trusts. The sink saves every request body, decompressed and then base64-encoded
in body_b64, and answers 200 with an empty reply ({} for JSON), with 2 exceptions. It plays
the model: /v1/responses on api.openai.com returns scripted replies, so every run sends the
same conversation. And on port 8126 it plays a local Datadog Agent, answering /info with a
stub, so ddtrace sends its own usage telemetry there.

Usage: python sink.py OUT_DIR
"""
import base64
import gzip
import json
import os
import ssl
import sys
import threading
import time
import zlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import workload

LOG = None  # requests.jsonl, opened in main()
LOCK = threading.Lock()


def save(rec):
    with LOCK:
        LOG.write(json.dumps(rec) + "\n")
        LOG.flush()


def decode(body, enc):
    enc = (enc or "").lower().strip()
    try:
        if enc == "gzip":
            return gzip.decompress(body)
        if enc == "deflate":
            return zlib.decompress(body)
        if enc == "br":
            import brotli
            return brotli.decompress(body)
        if enc == "zstd":
            import zstandard
            return zstandard.ZstdDecompressor().decompressobj().decompress(body)
    except Exception as e:  # keep the raw bytes and say why
        return body + f"\n[sink: could not decode {enc}: {e}]".encode()
    if body[:2] == b"\x1f\x8b":  # gzip without a header saying so
        try:
            return gzip.decompress(body)
        except Exception:
            pass
    return body


def model_reply(body):
    """Scripted model: ask for the customer record first, then answer with it."""
    done = "function_call_output" in body.decode("utf-8", "replace")
    if done:
        out = [{
            "type": "message", "id": "msg_1", "role": "assistant", "status": "completed",
            "content": [{"type": "output_text", "text": workload.FINAL_REPLY, "annotations": []}]
        }]
    else:
        out = [{
            "type": "function_call", "id": "fc_1", "call_id": "call_1",
            "name": "lookup_customer", "arguments": "{}", "status": "completed"
        }]
    return {
        "id": "resp_2" if done else "resp_1", "object": "response",
        "created_at": int(time.time()), "status": "completed", "model": "gpt-test",
        "output": out, "parallel_tool_calls": True, "tool_choice": "auto", "tools": [],
        "temperature": 1.0, "top_p": 1.0, "error": None, "incomplete_details": None,
        "instructions": None, "metadata": {}, "text": {"format": {"type": "text"}},
        "truncation": "disabled", "reasoning": None, "store": False,
        "usage": {
            "input_tokens": 120, "input_tokens_details": {"cached_tokens": 0},
            "output_tokens": 20, "output_tokens_details": {"reasoning_tokens": 0},
            "total_tokens": 140
        }
    }


DD_INFO = {
    "version": "7.60.0",
    "endpoints": [
        "/v0.4/traces", "/v0.5/traces", "/evp_proxy/v2/", "/evp_proxy/v4/",
        "/telemetry/proxy/", "/v0.7/config"
    ],
    "feature_flags": [], "client_drop_p0s": True
}


class H(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        pass

    def read_body(self):
        if self.headers.get("Transfer-Encoding", "").lower() == "chunked":
            chunks = []
            while True:
                size = int(self.rfile.readline().strip().split(b";")[0], 16)
                if size == 0:
                    self.rfile.readline()
                    break
                chunks.append(self.rfile.read(size))
                self.rfile.readline()
            return b"".join(chunks)
        n = int(self.headers.get("Content-Length") or 0)
        return self.rfile.read(n) if n else b""

    def handle_any(self):
        raw = self.read_body()
        body = decode(raw, self.headers.get("Content-Encoding"))
        host = (self.headers.get("Host") or "").split(":")[0]
        port = self.server.server_address[1]
        path = self.path
        is_model = host == "api.openai.com" and path.startswith("/v1/responses")
        save({
            "t": time.time(), "port": port, "host": host or f"localhost:{port}",
            "method": self.command, "path": path,
            "content_type": self.headers.get("Content-Type"),
            "content_encoding": self.headers.get("Content-Encoding"), "raw_len": len(raw),
            "kind": "model" if is_model else "telemetry",
            "body_b64": base64.b64encode(body).decode()
        })
        if is_model:
            out, ctype = json.dumps(model_reply(body)).encode(), "application/json"
        elif port == 8126 and path.startswith("/info"):
            out, ctype = json.dumps(DD_INFO).encode(), "application/json"
        elif "protobuf" in (self.headers.get("Content-Type") or ""):
            out, ctype = b"", "application/x-protobuf"
        else:
            out, ctype = b"{}", "application/json"
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(out)))
        self.end_headers()
        self.wfile.write(out)

    do_GET = do_POST = do_PUT = do_PATCH = do_DELETE = handle_any


def serve(port, tls):
    srv = ThreadingHTTPServer(("127.0.0.1", port), H)
    if tls:
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.load_cert_chain("/certs/leaf.pem", "/certs/leaf.key")
        srv.socket = ctx.wrap_socket(srv.socket, server_side=True)
    threading.Thread(target=srv.serve_forever, daemon=True).start()


def serve_grpc(port):
    """Accept any unary gRPC call (OTLP over gRPC), save the request bytes, answer empty."""
    from concurrent import futures

    import grpc

    def record(method):
        def handler(request, context):
            save({
                "t": time.time(), "port": port, "host": f"localhost:{port}",
                "method": "GRPC", "path": method, "content_type": "application/grpc",
                "content_encoding": None, "raw_len": len(request), "kind": "telemetry",
                "body_b64": base64.b64encode(request).decode()
            })
            return b""
        return handler

    class Any(grpc.GenericRpcHandler):
        def service(self, call_details):
            return grpc.unary_unary_rpc_method_handler(record(call_details.method))

    srv = grpc.server(futures.ThreadPoolExecutor(max_workers=4))
    srv.add_generic_rpc_handlers((Any(),))
    srv.add_insecure_port(f"127.0.0.1:{port}")
    srv.start()
    return srv


def main(out_dir):
    global LOG
    os.makedirs(out_dir, exist_ok=True)
    LOG = open(os.path.join(out_dir, "requests.jsonl"), "a")
    serve(443, True)
    for p in (80, 4318, 6006, 8126):
        serve(p, False)
    grpc_server = serve_grpc(4317)  # noqa: F841, kept alive for the life of the process
    open(os.path.join(out_dir, "sink.ready"), "w").close()
    while True:
        time.sleep(3600)


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit("usage: sink.py OUT_DIR")
    main(sys.argv[1])
