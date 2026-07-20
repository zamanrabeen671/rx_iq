import ChatWindow from "./components/ChatWindow.jsx";

// Step 6: wires ChatWindow up to POST /query once the API layer (Step 5)
// exists. For now this just renders the placeholder shell.
export default function App() {
  return (
    <div>
      <h1>RxIQ</h1>
      <ChatWindow />
    </div>
  );
}
