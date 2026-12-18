
import { useState, useEffect } from "react";
import "./App.css";

import { ToastContainer, toast } from "react-toastify";
import "react-toastify/dist/ReactToastify.css";

import {
  BarChart,
  Bar,
  LineChart,
  Line,
  XAxis,
  YAxis,
  CartesianGrid,
  Tooltip,
  Legend,
  ResponsiveContainer,
} from "recharts";

// =====================================================
// TYPES
// =====================================================

type EventData = {
  type: string;

  id?: number;

  title?: string;

  hostname?: string;

  ip_address?: string;

  severity?: string;

  status?: string;

  message?: string;

  description?: string;

  asset_id?: number;

  assigned_to?: string;

  recommended_action?: string | null;

  rule_id?: string;

  category?: string;

  detection_category?: string;

  mitre_tactic?: string;

  mitre_technique_id?: string;

  mitre_technique_name?: string;

  time?: string;
};

type ConnectionStatus =
  | "connecting"
  | "connected"
  | "disconnected";

type EventFilter =
  | "all"
  | "alert"
  | "incident"
  | "log";

// =====================================================
// APP
// =====================================================

function App() {
  // =====================================================
  // STATE
  // =====================================================

  const [events, setEvents] = useState<EventData[]>([]);

  // Login states
  const [isLoggedIn, setIsLoggedIn] = useState(
    !!localStorage.getItem("access_token")
  );

  const [loginEmail, setLoginEmail] = useState("");
  const [loginPassword, setLoginPassword] = useState("");
  const [loginLoading, setLoginLoading] = useState(false);

  // Resolve incident
  const [resolvingIncidentId, setResolvingIncidentId] =
    useState<number | null>(null);

  const [connectionStatus, setConnectionStatus] =
    useState<ConnectionStatus>("connecting");

  const [eventFilter, setEventFilter] =
    useState<EventFilter>("all");

  const [summary, setSummary] = useState({
    total_alerts: 0,
    high_alerts: 0,
    critical_alerts: 0,
    total_incidents: 0,
    open_incidents: 0,
    resolved_incidents: 0,
    total_iocs: 0,
  });

  const [securityTrends, setSecurityTrends] = useState<
  {
    date: string;
    alerts: number;
    incidents: number;
  }[]
>([]);

  // =====================================================
// LOGIN
// =====================================================

const login = async () => {
  if (!loginEmail || !loginPassword) {
    toast.error("❌ Please enter email and password");
    return;
  }

  try {
    setLoginLoading(true);

    const formData = new URLSearchParams();

    formData.append("username", loginEmail);
    formData.append("password", loginPassword);

    const response = await fetch(
      "http://127.0.0.1:8000/auth/login",
      {
        method: "POST",
        headers: {
          "Content-Type":
            "application/x-www-form-urlencoded",
        },
        body: formData.toString(),
      }
    );

    const data = await response.json();

    console.log("Login response:", data);

    if (!response.ok) {
      throw new Error(
        data.detail || "Login failed"
      );
    }

    localStorage.setItem(
      "access_token",
      data.access_token
    );

    toast.success("✅ Login successful");

    setIsLoggedIn(true);

    setLoginPassword("");

  } catch (error) {
    console.error("Login error:", error);

    toast.error(
      `❌ ${
        error instanceof Error
          ? error.message
          : "Login failed"
      }`
    );

  } finally {
    setLoginLoading(false);
  }
};

  // =====================================================
  // LOAD DATABASE ANALYTICS
  // =====================================================

  const loadSummary = async () => {
    try {
      const response = await fetch(
        "http://127.0.0.1:8000/analytics/summary"
      );

      if (!response.ok) {
        throw new Error("Failed to load analytics");
      }

      const data = await response.json();

      console.log("Analytics:", data);

      setSummary(data);
    } catch (error) {
      console.error("Analytics error:", error);
    }
  };

  // =====================================================
// LOAD SECURITY TRENDS
// =====================================================

const loadSecurityTrends = async () => {
  try {
    const response = await fetch(
      "http://127.0.0.1:8000/analytics/trends"
    );

    if (!response.ok) {
      throw new Error(
        "Failed to load security trends"
      );
    }

    const data = await response.json();

    console.log(
      "Security Trends:",
      data
    );

    setSecurityTrends(data);

  } catch (error) {
    console.error(
      "Security trends error:",
      error
    );
  }
};

  // =====================================================
  // LOAD ANALYTICS WHEN DASHBOARD OPENS
  // =====================================================

  useEffect(() => {
    loadSummary();
    loadSecurityTrends();
  }, []);

  // =====================================================
  // RESOLVE INCIDENT
  // =====================================================

  const resolveIncident = async (incident: EventData) => {
    // ---------------------------------------------------
    // Check incident ID
    // ---------------------------------------------------

    if (!incident.id) {
      toast.error("❌ Incident ID not found");
      return;
    }

    const reason = window.prompt(
      "Enter the resolution reason:"
    );

    if (reason === null) {
      return;
    }

    if (!reason.trim()) {
      toast.error("❌ A resolution reason is required");
      return;
    }

    if (!window.confirm(
      "Resolve this incident with the provided reason?"
    )) {
      return;
    }

    try {
      // -------------------------------------------------
      // Show resolving state
      // -------------------------------------------------

      setResolvingIncidentId(incident.id);

      // -------------------------------------------------
      // Get JWT token
      // -------------------------------------------------

      const token =
        localStorage.getItem("access_token") ||
        localStorage.getItem("token") ||
        localStorage.getItem("accessToken");

      if (!token) {
        console.error(
          "JWT token not found in localStorage"
        );

        console.log(
          "Available localStorage keys:",
          Object.keys(localStorage)
        );

        toast.error("❌ Login token not found");

        return;
      }

      console.log(
        "Resolving incident:",
        incident.id
      );

      // -------------------------------------------------
      // Send dedicated resolution request
      // -------------------------------------------------

      const response = await fetch(
        `http://127.0.0.1:8000/incidents/${incident.id}/resolve`,
        {
          method: "POST",

          headers: {
            "Content-Type": "application/json",
            Authorization: `Bearer ${token}`,
          },

          body: JSON.stringify({
            reason: reason.trim(),
          }),
        }
      );

      // -------------------------------------------------
      // Read backend response
      // -------------------------------------------------

      const data = await response.json();

      console.log(
        "Resolve response:",
        data
      );

      // -------------------------------------------------
      // Handle backend error
      // -------------------------------------------------

      if (!response.ok) {
        throw new Error(
          data.detail ||
            "Failed to resolve incident"
        );
      }

      // -------------------------------------------------
      // Success
      // -------------------------------------------------

      toast.success(
        "✅ Incident resolved successfully"
      );

      // -------------------------------------------------
      // Immediately update frontend
      // -------------------------------------------------

      setEvents((previousEvents) =>
        previousEvents.map((event) =>
          event.type === "incident" &&
          event.id === incident.id
            ? {
                ...event,
                status: "Resolved",
              }
            : event
        )
      );

      // -------------------------------------------------
      // Refresh analytics
      // -------------------------------------------------

      await loadSummary();
      await loadSecurityTrends();
    } catch (error) {
      console.error(
        "Resolve incident error:",
        error
      );

      toast.error(
        `❌ ${
          error instanceof Error
            ? error.message
            : "Failed to resolve incident"
        }`
      );
    } finally {
      // -------------------------------------------------
      // Remove loading state
      // -------------------------------------------------

      setResolvingIncidentId(null);
    }
  };

  // =====================================================
  // WEBSOCKET - LIVE SOC EVENTS
  // =====================================================

  useEffect(() => {
    let socket: WebSocket | null = null;

    let reconnectTimer:
      ReturnType<typeof setTimeout> | null = null;

    let shouldReconnect = true;

    // ===================================================
    // CONNECT WEBSOCKET
    // ===================================================

    const connectWebSocket = () => {
      if (!shouldReconnect) {
        return;
      }

      setConnectionStatus("connecting");

      console.log(
        "Connecting to WebSocket..."
      );

      const token =
        localStorage.getItem("access_token") ||
        localStorage.getItem("token") ||
        localStorage.getItem("accessToken");

      if (!token) {
        setConnectionStatus("disconnected");
        return;
      }

      socket = new WebSocket(
        "ws://127.0.0.1:8000/ws/dashboard",
        ["bearer", token]
      );

      // =================================================
      // WEBSOCKET CONNECTED
      // =================================================

      socket.onopen = () => {
        console.log(
          "Connected to WebSocket"
        );

        setConnectionStatus("connected");
      };

      // =================================================
      // RECEIVE EVENT
      // =================================================

      socket.onmessage = (event) => {
        try {
          const data: EventData =
            JSON.parse(event.data);

          console.log(
            "Received:",
            data
          );

          // ------------------------------------------------
          // Add frontend timestamp
          // ------------------------------------------------

          const eventWithTime: EventData = {
            ...data,
            time:
              new Date().toLocaleTimeString(),
          };

          // =================================================
          // ALERT
          // =================================================

          if (data.type === "alert") {
            toast.error(
              `🚨 ${
                data.title ||
                "Security Alert"
              }\nSeverity: ${
                data.severity ||
                "Unknown"
              }`
            );
          }

          // =================================================
          // INCIDENT
          // =================================================

          if (data.type === "incident") {
            toast.warning(
              `🔥 ${
                data.title ||
                "Security Incident"
              }\nStatus: ${
                data.status ||
                "Unknown"
              }`
            );
          }

          // =================================================
          // LOG
          // =================================================

          if (data.type === "log") {
            toast.info(
              `🖥️ ${
                data.hostname ||
                "Unknown Host"
              }\n${
                data.message ||
                "Security log received"
              }`
            );
          }

          // =================================================
          // UPDATE LIVE EVENTS
          // =================================================

          setEvents((previousEvents) => {
            // ------------------------------------------------
            // If incident already exists,
            // update that incident instead of duplicating it.
            // ------------------------------------------------

            if (
              data.type === "incident" &&
              data.id
            ) {
              const existingIncident =
                previousEvents.some(
                  (event) =>
                    event.type ===
                      "incident" &&
                    event.id === data.id
                );

              if (existingIncident) {
                return previousEvents.map(
                  (event) =>
                    event.type ===
                      "incident" &&
                    event.id === data.id
                      ? eventWithTime
                      : event
                );
              }
            }

            // ------------------------------------------------
            // New event
            // ------------------------------------------------

            const updatedEvents = [
              eventWithTime,
              ...previousEvents,
            ];

            // Keep latest 50 events
            return updatedEvents.slice(
              0,
              50
            );
          });

          // =================================================
          // REFRESH DATABASE ANALYTICS
          // =================================================

          if (
            data.type === "alert" ||
            data.type === "incident"
          ) {
            loadSummary();
            loadSecurityTrends();
          }
        } catch (error) {
          console.error(
            "Failed to process WebSocket message:",
            error
          );
        }
      };

      // =================================================
      // WEBSOCKET ERROR
      // =================================================

      socket.onerror = (error) => {
        console.error(
          "WebSocket error:",
          error
        );

        setConnectionStatus(
          "disconnected"
        );
      };

      // =================================================
      // WEBSOCKET CLOSED
      // =================================================

      socket.onclose = () => {
        console.log(
          "Disconnected from WebSocket"
        );

        setConnectionStatus(
          "disconnected"
        );

        if (!shouldReconnect) {
          return;
        }

        console.log(
          "Reconnecting in 3 seconds..."
        );

        reconnectTimer =
          setTimeout(() => {
            connectWebSocket();
          }, 3000);
      };
    };

    // ===================================================
    // START CONNECTION
    // ===================================================

    connectWebSocket();

    // ===================================================
    // CLEANUP
    // ===================================================

    return () => {
      shouldReconnect = false;

      if (reconnectTimer) {
        clearTimeout(
          reconnectTimer
        );
      }

      if (socket) {
        socket.onclose = null;

        if (
          socket.readyState ===
            WebSocket.OPEN ||
          socket.readyState ===
            WebSocket.CONNECTING
        ) {
          socket.close();
        }
      }
    };
  }, [isLoggedIn]);

  // =====================================================
  // LIVE EVENT COUNTERS
  // =====================================================

  const alertCount =
    events.filter(
      (event) =>
        event.type === "alert"
    ).length;

  const incidentCount =
    events.filter(
      (event) =>
        event.type === "incident"
    ).length;

  const logCount =
    events.filter(
      (event) =>
        event.type === "log"
    ).length;

  // =====================================================
  // FILTER EVENTS
  // =====================================================

  const filteredEvents =
    eventFilter === "all"
      ? events
      : events.filter(
          (event) =>
            event.type ===
            eventFilter
        );

  // =====================================================
  // CHART DATA
  // =====================================================

  const alertChartData = [
    {
      name: "High",
      count:
        summary.high_alerts,
    },
    {
      name: "Critical",
      count:
        summary.critical_alerts,
    },
  ];

  const incidentChartData = [
    {
      name: "Open",
      count:
        summary.open_incidents,
    },
    {
      name: "Resolved",
      count:
        summary.resolved_incidents,
    },
  ];

  const iocChartData = [
    {
      name: "Total IOCs",
      count:
        summary.total_iocs,
    },
  ];

  // =====================================================
  // EVENT ICON
  // =====================================================

  const getEventIcon = (
    type: string
  ) => {
    if (type === "alert") {
      return "🚨";
    }

    if (type === "incident") {
      return "🔥";
    }

    if (type === "log") {
      return "🖥️";
    }

    return "📌";
  };

  // =====================================================
  // EVENT TITLE
  // =====================================================

  const getEventTitle = (
    event: EventData
  ) => {
    if (event.type === "alert") {
      return (
        event.title ||
        "Security Alert"
      );
    }

    if (
      event.type === "incident"
    ) {
      return (
        event.title ||
        "Security Incident"
      );
    }

    if (event.type === "log") {
      return (
        event.message ||
        "Security Log"
      );
    }

    return (
      event.title ||
      "Security Event"
    );
  };

  // =====================================================
  // CONNECTION TEXT
  // =====================================================

  const getConnectionText = () => {
    if (
      connectionStatus ===
      "connected"
    ) {
      return "Connected";
    }

    if (
      connectionStatus ===
      "connecting"
    ) {
      return "Connecting...";
    }

    return "Disconnected";
  };
  
  // =====================================================
// UI
// =====================================================

// =====================================================
// LOGIN SCREEN
// =====================================================

if (!isLoggedIn) {
  return (
    <div className="login-container">

      <div className="login-card">

        <h1>🛡 CyberShield-XDR</h1>

        <h2>SOC Login</h2>

        <input
          type="email"
          placeholder="Email"
          value={loginEmail}
          onChange={(e) =>
            setLoginEmail(e.target.value)
          }
        />

        <input
          type="password"
          placeholder="Password"
          value={loginPassword}
          onChange={(e) =>
            setLoginPassword(e.target.value)
          }
        />

        <button
          onClick={login}
          disabled={loginLoading}
        >
          {loginLoading
            ? "⏳ Logging in..."
            : "🔐 Login"}
        </button>

      </div>

      <ToastContainer
        position="top-right"
        autoClose={4000}
        newestOnTop
        closeOnClick
        pauseOnHover
      />

    </div>
  );
}

// =====================================================
// DASHBOARD
// =====================================================

return (
  <div className="container">

      {/* =================================================
          HEADER
      ================================================= */}

      <div className="dashboard-header">

        <div>
          <h1>
            🛡 CyberShield-XDR
          </h1>

          <h2>
            Live SOC Notification Panel
          </h2>
        </div>

        <div
          className={`connection-status ${connectionStatus}`}
        >
          <span className="status-dot"></span>

          {getConnectionText()}
        </div>

      </div>

      {/* =================================================
          LIVE COUNTERS
      ================================================= */}

      <div className="summary">

        <div className="card live-alert-card">

          <h3>
            🚨 Live Alerts
          </h3>

          <h1>
            {alertCount}
          </h1>

          <p>
            Real-time events
          </p>

        </div>

        <div className="card live-incident-card">

          <h3>
            🔥 Live Incidents
          </h3>

          <h1>
            {incidentCount}
          </h1>

          <p>
            Real-time events
          </p>

        </div>

        <div className="card live-log-card">

          <h3>
            🖥️ Live Logs
          </h3>

          <h1>
            {logCount}
          </h1>

          <p>
            Real-time events
          </p>

        </div>

      </div>

      {/* =================================================
          DATABASE ANALYTICS
      ================================================= */}

      <div className="section-header">

        <h2>
          Security Analytics
        </h2>

        <button
          className="refresh-button"
          onClick={loadSummary}
        >
          🔄 Refresh Analytics
        </button>

      </div>

      <div className="analytics-grid">

        <div className="analytics-card total-alert-card">

          <h3>
            Total Alerts
          </h3>

          <h1>
            {summary.total_alerts}
          </h1>

        </div>

        <div className="analytics-card high-alert-card">

          <h3>
            High Alerts
          </h3>

          <h1>
            {summary.high_alerts}
          </h1>

        </div>

        <div className="analytics-card critical-alert-card">

          <h3>
            Critical Alerts
          </h3>

          <h1>
            {summary.critical_alerts}
          </h1>

        </div>

        <div className="analytics-card incident-card">

          <h3>
            Total Incidents
          </h3>

          <h1>
            {summary.total_incidents}
          </h1>

        </div>

        <div className="analytics-card open-card">

          <h3>
            Open Incidents
          </h3>

          <h1>
            {summary.open_incidents}
          </h1>

        </div>

        <div className="analytics-card resolved-card">

          <h3>
            Resolved Incidents
          </h3>

          <h1>
            {summary.resolved_incidents}
          </h1>

        </div>

        <div className="analytics-card ioc-card">

          <h3>
            Total IOCs
          </h3>

          <h1>
            {summary.total_iocs}
          </h1>

        </div>

      </div>

      {/* =================================================
          ALERT CHART
      ================================================= */}

      <h2>
        Alert Severity Analytics
      </h2>

      <div className="chart-card">

        <ResponsiveContainer
          width="100%"
          height={300}
        >

          <BarChart
            data={alertChartData}
          >

            <CartesianGrid
              strokeDasharray="3 3"
            />

            <XAxis
              dataKey="name"
            />

            <YAxis />

            <Tooltip />

            <Bar
              dataKey="count"
              fill="#dc2626"
              radius={[
                6,
                6,
                0,
                0,
              ]}
            />

          </BarChart>

        </ResponsiveContainer>

      </div>

      {/* =================================================
          INCIDENT CHART
      ================================================= */}

      <h2>
        Incident Status Analytics
      </h2>

      <div className="chart-card">

        <ResponsiveContainer
          width="100%"
          height={300}
        >

          <BarChart
            data={incidentChartData}
          >

            <CartesianGrid
              strokeDasharray="3 3"
            />

            <XAxis
              dataKey="name"
            />

            <YAxis />

            <Tooltip />

            <Bar
              dataKey="count"
              fill="#f59e0b"
              radius={[
                6,
                6,
                0,
                0,
              ]}
            />

          </BarChart>

        </ResponsiveContainer>

      </div>

      {/* =================================================
          IOC CHART
      ================================================= */}

      <h2>
        IOC Analytics
      </h2>

      <div className="chart-card">

        <ResponsiveContainer
          width="100%"
          height={300}
        >

          <BarChart
            data={iocChartData}
          >

            <CartesianGrid
              strokeDasharray="3 3"
            />

            <XAxis
              dataKey="name"
            />

            <YAxis />

            <Tooltip />

            <Bar
              dataKey="count"
              fill="#8b5cf6"
              radius={[
                6,
                6,
                0,
                0,
              ]}
            />

          </BarChart>

        </ResponsiveContainer>

      </div>

    <h2>7-Day Security Trend</h2>

<div className="chart-card">
  <ResponsiveContainer width="100%" height={350}>
    <LineChart
      data={securityTrends}
      margin={{
        top: 10,
        right: 30,
        left: 0,
        bottom: 10,
      }}
    >
      <CartesianGrid strokeDasharray="3 3" />

      <XAxis dataKey="date" />

      <YAxis />

      <Tooltip />

      <Legend />

      <Line
        type="monotone"
        dataKey="alerts"
        name="Alerts"
        stroke="#dc2626"
        strokeWidth={3}
        dot={{ r: 5 }}
        activeDot={{ r: 7 }}
      />

      <Line
        type="monotone"
        dataKey="incidents"
        name="Incidents"
        stroke="#f59e0b"
        strokeWidth={3}
        dot={{ r: 5 }}
        activeDot={{ r: 7 }}
      />
    </LineChart>
  </ResponsiveContainer>
</div>


      {/* =================================================
          LIVE EVENTS HEADER
      ================================================= */}

      <div className="live-events-header">

        <div>

          <h2>
            Live SOC Events
          </h2>

          <p>
            Real-time security events
            received from backend
          </p>

        </div>

        <div className="event-actions">

          <span className="event-count">
            {filteredEvents.length} Events
          </span>

          {events.length > 0 && (
            <button
              className="clear-button"
              onClick={() =>
                setEvents([])
              }
            >
              🗑 Clear
            </button>
          )}

        </div>

      </div>

      {/* =================================================
          EVENT FILTERS
      ================================================= */}

      <div className="event-filters">

        <button
          className={
            eventFilter === "all"
              ? "filter-button active"
              : "filter-button"
          }
          onClick={() =>
            setEventFilter("all")
          }
        >
          📋 All
        </button>

        <button
          className={
            eventFilter === "alert"
              ? "filter-button active alert-filter"
              : "filter-button"
          }
          onClick={() =>
            setEventFilter("alert")
          }
        >
          🚨 Alerts
        </button>

        <button
          className={
            eventFilter ===
            "incident"
              ? "filter-button active incident-filter"
              : "filter-button"
          }
          onClick={() =>
            setEventFilter(
              "incident"
            )
          }
        >
          🔥 Incidents
        </button>

        <button
          className={
            eventFilter === "log"
              ? "filter-button active log-filter"
              : "filter-button"
          }
          onClick={() =>
            setEventFilter("log")
          }
        >
          🖥️ Logs
        </button>

      </div>

      {/* =================================================
          EMPTY EVENT STATE
      ================================================= */}

      {events.length === 0 && (
        <div className="empty-events">

          <div className="empty-icon">
            📡
          </div>

          <h3>
            No Live Events
          </h3>

          <p>
            Waiting for security
            events from the backend...
          </p>

        </div>
      )}

      {events.length > 0 &&
        filteredEvents.length ===
          0 && (
          <div className="empty-events">

            <div className="empty-icon">
              🔎
            </div>

            <h3>
              No Matching Events
            </h3>

            <p>
              There are no events for
              the selected filter.
            </p>

          </div>
        )}

      {/* =================================================
          EVENT FEED
      ================================================= */}

      <div className="events-container">

        {filteredEvents.map(
          (event, index) => {

            const eventType =
              event.type?.toLowerCase() ||
              "unknown";

            const severity =
              event.severity?.toLowerCase() ||
              "";

            return (
              <div
                key={`${event.type}-${event.id ?? "no-id"}-${event.time}-${index}`}
                className={`event ${eventType} ${severity}`}
              >

                {/* =======================================
                    EVENT HEADER
                ======================================= */}

                <div className="event-top">

                  <div className="event-type">

                    <span className="event-icon">

                      {getEventIcon(
                        eventType
                      )}

                    </span>

                    <span>
                      {eventType.toUpperCase()}
                    </span>

                  </div>

                  <div className="event-time">
                    {event.time}
                  </div>

                </div>

                {/* =======================================
                    EVENT TITLE
                ======================================= */}

                <div className="event-title">

                  {getEventTitle(
                    event
                  )}

                </div>

                {/* =======================================
                    SEVERITY / STATUS
                ======================================= */}

                <div className="event-tags">

                  {event.severity && (
                    <span
                      className={`severity-badge ${severity}`}
                    >
                      Severity:{" "}
                      {event.severity}
                    </span>
                  )}

                  {event.status && (
                    <span className="status-badge">
                      Status:{" "}
                      {event.status}
                    </span>
                  )}

                </div>

                {/* =======================================
                    EVENT DETAILS
                ======================================= */}

                <div className="event-details">

                  {event.hostname && (
                    <div className="detail-item">

                      <span className="detail-label">
                        Host
                      </span>

                      <span className="detail-value">
                        {event.hostname}
                      </span>

                    </div>
                  )}

                  {event.ip_address && (
                    <div className="detail-item">

                      <span className="detail-label">
                        IP Address
                      </span>

                      <span className="detail-value">
                        {event.ip_address}
                      </span>

                    </div>
                  )}

                  {event.asset_id && (
                    <div className="detail-item">

                      <span className="detail-label">
                        Asset ID
                      </span>

                      <span className="detail-value">
                        {event.asset_id}
                      </span>

                    </div>
                  )}

                  {event.assigned_to && (
                    <div className="detail-item">

                      <span className="detail-label">
                        Assigned To
                      </span>

                      <span className="detail-value">
                        {event.assigned_to}
                      </span>

                    </div>
                  )}

                  {event.rule_id && (
                    <div className="detail-item">

                      <span className="detail-label">
                        Detection Rule
                      </span>

                      <span className="detail-value">
                        {event.rule_id}
                      </span>

                    </div>
                  )}

                  {(event.detection_category ||
                    event.category) && (
                    <div className="detail-item">

                      <span className="detail-label">
                        Detection Category
                      </span>

                      <span className="detail-value">
                        {event.detection_category ||
                          event.category}
                      </span>

                    </div>
                  )}

                  {(event.mitre_technique_id ||
                    event.mitre_technique_name) && (
                    <div className="detail-item">

                      <span className="detail-label">
                        MITRE Technique
                      </span>

                      <span className="detail-value">
                        {event.mitre_technique_id &&
                        event.mitre_technique_name
                          ? `${event.mitre_technique_id} - ${event.mitre_technique_name}`
                          : event.mitre_technique_id ||
                            event.mitre_technique_name}
                      </span>

                    </div>
                  )}

                  {event.mitre_tactic && (
                    <div className="detail-item">

                      <span className="detail-label">
                        MITRE Tactic
                      </span>

                      <span className="detail-value">
                        {event.mitre_tactic}
                      </span>

                    </div>
                  )}

                </div>

                {/* =======================================
                    DESCRIPTION
                ======================================= */}

                {event.description && (
                  <div className="event-message">

                    {event.description}

                  </div>
                )}

                {/* =======================================
                    MESSAGE
                ======================================= */}

                {event.message && (
                  <div className="event-message">

                    {event.message}

                  </div>
                )}

                {/* =======================================
                    RECOMMENDED ACTION
                ======================================= */}

                {event.recommended_action && (
                  <div className="event-message">

                    <strong>
                      Recommended Action:
                    </strong>{" "}

                    {
                      event.recommended_action
                    }

                  </div>
                )}

                {/* =======================================
                    RESOLVE INCIDENT BUTTON
                ======================================= */}

                {event.type ===
                  "incident" &&
                  event.status !==
                    "Resolved" && (
                    <button
                      className="resolve-button"
                      onClick={() =>
                        resolveIncident(
                          event
                        )
                      }
                      disabled={
                        resolvingIncidentId ===
                        event.id
                      }
                    >
                      {resolvingIncidentId ===
                      event.id
                        ? "⏳ Resolving..."
                        : "✅ Resolve Incident"}
                    </button>
                  )}

              </div>
            );
          }
        )}

      </div>

      {/* =================================================
          TOAST NOTIFICATIONS
      ================================================= */}

      <ToastContainer
        position="top-right"
        autoClose={4000}
        newestOnTop
        closeOnClick
        pauseOnHover
      />

    </div>
  );
}

export default App;