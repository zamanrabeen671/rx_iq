// Step 6: chat question/answer flow — calls POST /api/query and renders
// QueryPathBadge + SourceCitations per answer.
import { useState } from "react";
import QueryPathBadge from "./QueryPathBadge.jsx";
import SourceCitations from "./SourceCitations.jsx";

async function askQuestion(question) {
  const res = await fetch("/api/query", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ question }),
  });
  const body = await res.json().catch(() => null);
  if (!res.ok) {
    throw new Error(body?.detail ?? `Request failed (${res.status})`);
  }
  return body;
}

function Exchange({ exchange }) {
  return (
    <div className="exchange">
      <div className="exchange-question">{exchange.question}</div>

      {exchange.status === "loading" && <div className="exchange-loading">Thinking…</div>}

      {exchange.status === "error" && (
        <div className="exchange-error">Couldn't answer that: {exchange.error}</div>
      )}

      {exchange.status === "done" && (
        <div className="exchange-answer">
          <QueryPathBadge path={exchange.response.path} />
          <p>{exchange.response.answer}</p>
          <SourceCitations sql={exchange.response.sql} sources={exchange.response.sources} />
        </div>
      )}
    </div>
  );
}

export default function ChatWindow() {
  const [input, setInput] = useState("");
  const [exchanges, setExchanges] = useState([]);
  const [pending, setPending] = useState(false);

  async function handleSubmit(event) {
    event.preventDefault();
    const question = input.trim();
    if (!question || pending) return;

    const id = crypto.randomUUID();
    setInput("");
    setPending(true);
    setExchanges((prev) => [...prev, { id, question, status: "loading" }]);

    try {
      const response = await askQuestion(question);
      setExchanges((prev) =>
        prev.map((ex) => (ex.id === id ? { ...ex, status: "done", response } : ex)),
      );
    } catch (err) {
      setExchanges((prev) =>
        prev.map((ex) => (ex.id === id ? { ...ex, status: "error", error: err.message } : ex)),
      );
    } finally {
      setPending(false);
    }
  }

  return (
    <div className="chat-window">
      <div className="chat-log">
        {exchanges.length === 0 && (
          <p className="chat-empty">
            Ask about the prescription data, e.g. "How many patients were prescribed Metformin?"
          </p>
        )}
        {exchanges.map((exchange) => (
          <Exchange key={exchange.id} exchange={exchange} />
        ))}
      </div>

      <form className="chat-input" onSubmit={handleSubmit}>
        <input
          type="text"
          value={input}
          onChange={(event) => setInput(event.target.value)}
          placeholder="Ask a question…"
          disabled={pending}
        />
        <button type="submit" disabled={pending || !input.trim()}>
          {pending ? "Asking…" : "Ask"}
        </button>
      </form>
    </div>
  );
}
