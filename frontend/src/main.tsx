import React from "react";
import ReactDOM from "react-dom/client";
import App from "./App";
import { ConsolePage } from "./components/VncConsole";
import "./index.css";

// A detached console window opens the app as ?console=<vm>&host=<host>.
const q = new URLSearchParams(window.location.search);
const consoleParams = q.get("console") && q.get("host") ? { vm: q.get("console")!, host: q.get("host")! } : null;

ReactDOM.createRoot(document.getElementById("root")!).render(
  <React.StrictMode>
    {consoleParams ? <ConsolePage host={consoleParams.host} vm={consoleParams.vm} /> : <App />}
  </React.StrictMode>
);
