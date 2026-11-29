import { useCallback, useEffect, useRef, useState } from "react";

type Transcription = {
  id: number;
  title: string;
  content: string;
  language_detected: string | null;
  created_at: string;
  updated_at: string;
};

const API_URL = (import.meta.env.VITE_API_URL || "http://127.0.0.1:8000").replace(
  /\/$/,
  "",
);
const WS_URL = (import.meta.env.VITE_WS_URL || "ws://127.0.0.1:8000").replace(
  /\/$/,
  "",
);

const workletCode = `
class PCMProcessor extends AudioWorkletProcessor {
  constructor() {
    super();
    this.samples = [];
  }
  process(inputs) {
    const channel = inputs[0] && inputs[0][0];
    if (channel) {
      for (let i = 0; i < channel.length; i++) this.samples.push(channel[i]);
      if (this.samples.length >= 3200) {
        const pcm = new Int16Array(this.samples.length);
        for (let i = 0; i < this.samples.length; i++) {
          const sample = Math.max(-1, Math.min(1, this.samples[i]));
          pcm[i] = sample < 0 ? sample * 0x8000 : sample * 0x7fff;
        }
        this.port.postMessage(pcm.buffer, [pcm.buffer]);
        this.samples = [];
      }
    }
    return true;
  }
}
registerProcessor("pcm-processor", PCMProcessor);`;

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(`${API_URL}${path}`, init);
  if (!response.ok) {
    const detail = await response.text();
    throw new Error(detail || `Request failed (${response.status})`);
  }
  if (response.status === 204) return undefined as T;
  return (await response.json()) as T;
}

export default function App() {
  const [transcript, setTranscript] = useState("");
  const [title, setTitle] = useState("");
  const [rows, setRows] = useState<Transcription[]>([]);
  const [status, setStatus] = useState("Ready");
  const [error, setError] = useState("");
  const [recording, setRecording] = useState(false);
  const [saving, setSaving] = useState(false);
  const [editing, setEditing] = useState<number | null>(null);
  const [editTitle, setEditTitle] = useState("");
  const [editContent, setEditContent] = useState("");
  const streamRef = useRef<MediaStream | null>(null);
  const contextRef = useRef<AudioContext | null>(null);
  const nodeRef = useRef<AudioWorkletNode | null>(null);
  const socketRef = useRef<WebSocket | null>(null);
  const reconnectTimerRef = useRef<number | null>(null);
  const recordingRef = useRef(false);
  const outboundRef = useRef<ArrayBuffer[]>([]);

  const loadTranscriptions = useCallback(async () => {
    try {
      setRows(await request<Transcription[]>("/api/transcriptions"));
      setError("");
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Could not load history");
    }
  }, []);

  useEffect(() => {
    void loadTranscriptions();
    return () => {
      recordingRef.current = false;
      if (reconnectTimerRef.current !== null) {
        window.clearTimeout(reconnectTimerRef.current);
      }
      socketRef.current?.close();
      nodeRef.current?.disconnect();
      streamRef.current?.getTracks().forEach((track) => track.stop());
      void contextRef.current?.close();
    };
  }, [loadTranscriptions]);

  const connectSocket = useCallback(() => {
    if (!recordingRef.current) return;
    const socket = new WebSocket(`${WS_URL}/ws/transcribe`);
    socket.binaryType = "arraybuffer";
    socketRef.current = socket;
    socket.onopen = () => {
      setError("");
      setStatus("Listening");
      const queued = outboundRef.current;
      outboundRef.current = [];
      queued.forEach((chunk) => socket.send(chunk));
    };
    socket.onmessage = (event: MessageEvent<string>) => {
      const message = JSON.parse(event.data) as {
        text?: string;
        error?: string;
        status?: string;
      };
      if (message.text) setTranscript((current) => current + message.text);
      if (message.error) {
        setError(message.error);
        if (message.status === "reconnecting") {
          setStatus("Reconnecting");
        } else {
          setStatus("Connection issue");
          stopRecording();
        }
      }
    };
    socket.onerror = () => {
      setError(`Cannot reach the transcription backend at ${WS_URL}. Check that it is running.`);
      setStatus("Reconnecting");
    };
    socket.onclose = () => {
      if (recordingRef.current) {
        setStatus("Reconnecting");
        reconnectTimerRef.current = window.setTimeout(connectSocket, 1000);
      }
    };
  }, []);

  const startRecording = async () => {
    setError("");
    setTranscript("");
    outboundRef.current = [];
    try {
      const stream = await navigator.mediaDevices.getUserMedia({
        audio: { channelCount: 1, echoCancellation: true },
      });
      streamRef.current = stream;
      const context = new AudioContext({ sampleRate: 16000 });
      contextRef.current = context;
      await context.resume();
      const moduleUrl = URL.createObjectURL(
        new Blob([workletCode], { type: "application/javascript" }),
      );
      await context.audioWorklet.addModule(moduleUrl);
      URL.revokeObjectURL(moduleUrl);
      const source = context.createMediaStreamSource(stream);
      const node = new AudioWorkletNode(context, "pcm-processor");
      const muteOutput = context.createGain();
      muteOutput.gain.value = 0;
      nodeRef.current = node;
      node.port.onmessage = (event: MessageEvent<ArrayBuffer>) => {
        const socket = socketRef.current;
        if (socket?.readyState === WebSocket.OPEN) socket.send(event.data);
        else outboundRef.current.push(event.data);
      };
      source.connect(node);
      node.connect(muteOutput);
      muteOutput.connect(context.destination);
      recordingRef.current = true;
      setRecording(true);
      connectSocket();
      setStatus("Connecting");
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Could not start microphone");
      setStatus("Ready");
      stopRecording();
    }
  };

  const stopRecording = () => {
    recordingRef.current = false;
    if (reconnectTimerRef.current !== null) {
      window.clearTimeout(reconnectTimerRef.current);
      reconnectTimerRef.current = null;
    }
    socketRef.current?.close();
    socketRef.current = null;
    outboundRef.current = [];
    nodeRef.current?.disconnect();
    nodeRef.current = null;
    streamRef.current?.getTracks().forEach((track) => track.stop());
    streamRef.current = null;
    if (contextRef.current) void contextRef.current.close();
    contextRef.current = null;
    setRecording(false);
    setStatus("Stopped");
  };

  const saveTranscript = async () => {
    if (!transcript.trim()) return;
    setSaving(true);
    try {
      await request<Transcription>("/api/transcriptions", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          title: title.trim() || "Untitled",
          content: transcript,
          language_detected: null,
        }),
      });
      setTranscript("");
      setTitle("");
      await loadTranscriptions();
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Could not save transcript");
    } finally {
      setSaving(false);
    }
  };

  const beginEdit = (item: Transcription) => {
    setEditing(item.id);
    setEditTitle(item.title);
    setEditContent(item.content);
  };

  const saveEdit = async (id: number) => {
    try {
      await request<Transcription>(`/api/transcriptions/${id}`, {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          title: editTitle.trim() || "Untitled",
          content: editContent,
          language_detected: null,
        }),
      });
      setEditing(null);
      await loadTranscriptions();
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Could not update transcript");
    }
  };

  const deleteTranscription = async (id: number) => {
    if (!window.confirm("Delete this saved transcription?")) return;
    try {
      await request<void>(`/api/transcriptions/${id}`, { method: "DELETE" });
      await loadTranscriptions();
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Could not delete transcript");
    }
  };

  return (
    <main className="shell">
      <header className="topbar">
        <div className="brand-mark">व</div>
        <div>
          <p className="eyebrow">LIVE TRANSCRIPTION STUDIO</p>
          <h1>Speech to Text</h1>
        </div>
        <span className={`status ${recording ? "active" : ""}`}>
          <i /> {status}
        </span>
      </header>

      <section className="hero">
        <div>
          <p className="eyebrow">SPEAK NATURALLY</p>
          <h2>Every language. One conversation.</h2>
          <p className="subheading">
            Speak naturally in your language or switch between languages as you go.
          </p>
        </div>
        <div className="language-chips">
          <span>Any language</span><span>Auto-detect</span>
        </div>
      </section>

      {error && <div className="alert" role="alert">{error}</div>}

      <section className="panel live-panel">
        <div className="panel-heading">
          <div>
            <p className="eyebrow">LIVE SESSION</p>
            <h2>Your words, as they happen</h2>
          </div>
          <span className="live-indicator"><i /> {recording ? "LIVE" : "READY"}</span>
        </div>
        <div className="transcript" aria-live="polite">
          {transcript || (
            <span className="placeholder">
              Start a session and speak in any language. You can switch languages naturally…
            </span>
          )}
        </div>
        <div className="session-controls">
          <button className="button primary" onClick={startRecording} disabled={recording}>
            <span>●</span> Start recording
          </button>
          <button className="button secondary" onClick={stopRecording} disabled={!recording}>
            Stop
          </button>
          <input
            className="title-input"
            value={title}
            onChange={(event) => setTitle(event.target.value)}
            placeholder="Name this transcription (optional)"
            aria-label="Transcription title"
          />
          <button
            className="button save"
            onClick={saveTranscript}
            disabled={!transcript.trim() || saving}
          >
            {saving ? "Saving…" : "Save transcript"}
          </button>
          <span className="session-hint">{transcript.length.toLocaleString()} characters</span>
        </div>
      </section>

      <section className="history-section">
        <div className="history-heading">
          <div>
            <p className="eyebrow">YOUR LIBRARY</p>
            <h2>Saved transcriptions <span className="count">{rows.length}</span></h2>
          </div>
          <button className="button text-button" onClick={() => void loadTranscriptions()}>
            Refresh
          </button>
        </div>
        {rows.length === 0 ? (
          <div className="empty-state">Your saved transcriptions will appear here.</div>
        ) : (
          <div className="transcription-list">
            {rows.map((item) => (
              <article className="panel saved-card" key={item.id}>
                {editing === item.id ? (
                  <div className="edit-form">
                    <input
                      className="title-input full"
                      value={editTitle}
                      onChange={(event) => setEditTitle(event.target.value)}
                      aria-label="Edit title"
                    />
                    <textarea
                      className="edit-content"
                      value={editContent}
                      onChange={(event) => setEditContent(event.target.value)}
                      aria-label="Edit transcription"
                    />
                    <div className="card-actions">
                      <button className="button primary" onClick={() => void saveEdit(item.id)}>
                        Save changes
                      </button>
                      <button className="button secondary" onClick={() => setEditing(null)}>
                        Cancel
                      </button>
                    </div>
                  </div>
                ) : (
                  <>
                    <div className="saved-top">
                      <div>
                        <h3>{item.title}</h3>
                        <p className="metadata">
                          {new Date(item.created_at).toLocaleString()}
                          {item.language_detected && ` · ${item.language_detected}`}
                        </p>
                      </div>
                      <div className="card-actions">
                        <button className="button secondary small" onClick={() => beginEdit(item)}>
                          Edit
                        </button>
                        <button
                          className="button danger small"
                          onClick={() => void deleteTranscription(item.id)}
                        >
                          Delete
                        </button>
                      </div>
                    </div>
                    <p className="saved-content">{item.content}</p>
                  </>
                )}
              </article>
            ))}
          </div>
        )}
      </section>
      <footer>Built for every language you speak.</footer>
    </main>
  );
}
