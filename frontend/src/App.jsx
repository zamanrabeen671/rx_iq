import ChatWindow from "./components/ChatWindow.jsx";

export default function App() {
  return (
    <div className="app">
      <h1>RxIQ</h1>
      <p className="app-subtitle">
        Ask questions about the prescription dataset — each answer is routed to SQL, note
        search, or both, and shown below.
      </p>
      <ChatWindow />
    </div>
  );
}
