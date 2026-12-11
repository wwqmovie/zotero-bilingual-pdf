"""Local Chat Completions fixture for the original, synthetic layout test."""

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import sys


def translated(text):
    for fragment, result in (
        ("Water reflects light", "水会反射光。"),
        ("reading layout test", "阅读<b89>排版</b89>测试"),
        ("Observation", "观察记录"),
        ("Method", "实验方法"),
        ("glass of water", "学生把一杯水放在窗边，阳光照到杯子时，桌上的影子移动了。"),
        ("ten minutes", "学生每隔十分钟记录影子的位置，中午时三个标记连成一条短线。"),
        ("second page", "第二页用于检查页序和译文。"),
    ):
        if fragment.lower() in text.lower():
            return result
    return "这是一段本地接口测试译文。"


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        if self.path != "/v1/chat/completions" or self.headers.get("Authorization") != "Bearer local-test-only":
            self.send_error(401)
            return
        query = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if not query["model"].startswith("layout-fixture"):
            self.send_error(404)
            return
        text = query["messages"][-1]["content"]
        reply = None
        for n, character in enumerate(text):
            if character != "[":
                continue
            try:
                rows, _ = json.JSONDecoder().raw_decode(text[n:])
            except ValueError:
                continue
            if isinstance(rows, list) and rows and all(isinstance(row, dict) and "id" in row for row in rows):
                reply = json.dumps([{"id": row["id"], "output": translated(str(row.get("input", row.get("text", ""))))} for row in rows], ensure_ascii=False)
        body = json.dumps({
            "id": "test", "object": "chat.completion", "created": 1, "model": query["model"],
            "choices": [{"index": 0, "finish_reason": "stop", "message": {"role": "assistant", "content": reply or translated(text)}}],
        }).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


if __name__ == "__main__":
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    Path(sys.argv[1]).write_text(str(server.server_port), encoding="ascii")
    server.serve_forever()
