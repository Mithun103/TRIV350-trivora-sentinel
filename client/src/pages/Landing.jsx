import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { motion, AnimatePresence, MotionConfig } from "framer-motion";
import { RotateCcw, Pause, Play } from "lucide-react";
import { SentinelBrand } from "../components/Brand";

const EASE = [0.16, 1, 0.3, 1];

const SESSIONS = [
  {
    id: "pods",
    label: "Pods & top",
    entries: [
      {
        type: "cmd",
        text: "kubectl get pods -n production -o wide",
      },
      {
        type: "out",
        tone: "muted",
        text: "NAME                         READY   STATUS             RESTARTS   AGE   NODE",
      },
      {
        type: "out",
        tone: "ok",
        text: "api-gateway-7f9b9c8-x4k2p    1/1     Running            0          4d    node-a",
      },
      {
        type: "out",
        tone: "bad",
        text: "checkout-api-5c8d4f-m9q1z    0/1     CrashLoopBackOff   4          12m   node-b",
      },
      {
        type: "cmd",
        text: "kubectl top pods -n production --sort-by=cpu",
      },
      {
        type: "out",
        tone: "cool",
        text: "checkout-api-5c8d4f-m9q1z    890m    504Mi",
      },
      {
        type: "out",
        tone: "ink",
        text: "api-gateway-7f9b9c8-x4k2p    145m    212Mi",
      },
    ],
  },
  {
    id: "logs",
    label: "Crash logs",
    entries: [
      {
        type: "cmd",
        text: "kubectl logs checkout-api-5c8d4f-m9q1z -n production --previous --tail=3",
      },
      {
        type: "out",
        tone: "warn",
        text: "2026-12-05T16:48:11Z WARN  db_pool wait=412ms active=96/100",
      },
      {
        type: "out",
        tone: "bad",
        text: "2026-12-05T16:48:14Z ERROR pool exhausted: 503 Service Unavailable /v1/orders",
      },
      {
        type: "out",
        tone: "bad",
        text: "2026-12-05T16:48:16Z FATAL process terminated (exit code 137)",
      },
      {
        type: "cmd",
        text: "kubectl describe pod checkout-api-5c8d4f-m9q1z -n production | grep -A 2 \"Last State\"",
      },
      {
        type: "out",
        tone: "warn",
        text: "Last State:   Terminated (Reason: OOMKilled, Exit Code: 137)",
      },
    ],
  },
  {
    id: "rollout",
    label: "Events & rollout",
    entries: [
      {
        type: "cmd",
        text: "kubectl get events -n production --field-selector type=Warning",
      },
      {
        type: "out",
        tone: "warn",
        text: "Warning  BackOff   pod/checkout-api-5c8d4f-m9q1z   Back-off restarting failed container",
      },
      {
        type: "cmd",
        text: "kubectl rollout restart deployment/checkout-api -n production",
      },
      {
        type: "out",
        tone: "cool",
        text: "deployment.apps/checkout-api restarted",
      },
      {
        type: "cmd",
        text: "kubectl rollout status deployment/checkout-api -n production",
      },
      {
        type: "out",
        tone: "ok",
        text: "deployment \"checkout-api\" successfully rolled out",
      },
    ],
  },
];

const OUT_TONE = {
  muted: "text-muted",
  ok: "text-cool",
  bad: "text-bad",
  warn: "text-warn",
  cool: "text-cool",
  ink: "text-ink-2",
};

const PIPELINE = [
  {
    step: "01",
    name: "Observe cluster state",
    cmd: "kubectl get pods,nodes,events",
    desc: "Streams Kubernetes pod readiness, node CPU and memory allocations, HTTP probe latency, and per-pod /metrics.",
  },
  {
    step: "02",
    name: "Run read-only diagnostics",
    cmd: "kubectl describe pod / kubectl logs --previous",
    desc: "Tests competing hypotheses against live container logs, restart reasons, and database connection pressure.",
  },
  {
    step: "03",
    name: "Execute under policy lock",
    cmd: "kubectl rollout restart / scale",
    desc: "Isolates the failing workload behind a monitor lock, runs policy-approved actions, and records the undo path.",
  },
];

function prefersReducedMotion() {
  return (
    typeof window !== "undefined" &&
    window.matchMedia &&
    window.matchMedia("(prefers-reduced-motion: reduce)").matches
  );
}

export default function Landing() {
  const [sessionId, setSessionId] = useState(SESSIONS[0].id);
  const [paused, setPaused] = useState(false);
  const [runKey, setRunKey] = useState(0);
  const [entryIdx, setEntryIdx] = useState(() => (prefersReducedMotion() ? 99 : 0));
  const [charCount, setCharCount] = useState(() => (prefersReducedMotion() ? 999 : 0));

  const session = SESSIONS.find((s) => s.id === sessionId) || SESSIONS[0];
  const entries = session.entries;
  const done = entryIdx >= entries.length;
  const progress = Math.min(1, entries.length ? entryIdx / entries.length : 1);

  useEffect(() => {
    if (prefersReducedMotion() || paused || done) return;

    const current = entries[entryIdx];
    if (!current) return;

    if (current.type === "cmd" && charCount < current.text.length) {
      const id = setTimeout(() => setCharCount((c) => c + 2), 26);
      return () => clearTimeout(id);
    }

    const delay = current.type === "cmd" ? 220 : 170;
    const id = setTimeout(() => {
      setEntryIdx((i) => i + 1);
      setCharCount(0);
    }, delay);
    return () => clearTimeout(id);
  }, [entries, entryIdx, charCount, paused, done, runKey]);

  const selectSession = (id) => {
    setSessionId(id);
    setPaused(false);
    if (prefersReducedMotion()) {
      const next = SESSIONS.find((s) => s.id === id) || SESSIONS[0];
      setEntryIdx(next.entries.length);
      setCharCount(999);
    } else {
      setEntryIdx(0);
      setCharCount(0);
      setRunKey((k) => k + 1);
    }
  };

  const replay = () => {
    setPaused(false);
    setEntryIdx(0);
    setCharCount(0);
    setRunKey((k) => k + 1);
  };

  return (
    <MotionConfig reducedMotion="user">
      <div className="min-h-dvh bg-paper text-ink">
        <a href="#main" className="skip-link">
          Skip to content
        </a>

        <header className="border-b border-rule">
          <div className="container-page flex h-16 items-center justify-between gap-4">
            <Link to="/" className="no-underline" aria-label="Sentinel home">
              <SentinelBrand size="md" />
            </Link>
            <nav aria-label="Primary" className="flex items-center gap-6">
              <a
                href="#pipeline"
                className="text-sm font-medium text-ink-2 transition-colors duration-[var(--dur-short)] hover:text-accent"
              >
                Pipeline
              </a>
              <Link to="/dashboard" className="app-btn">
                Open console
              </Link>
            </nav>
          </div>
        </header>

        <main id="main">
          {/* Stage Hero */}
          <section className="py-10 lg:flex lg:min-h-[calc(100dvh-65px)] lg:items-center lg:py-14">
            <div className="container-page grid items-center gap-10 lg:grid-cols-12 lg:gap-12">
              <div className="min-w-0 lg:col-span-5">
                <motion.div
                  initial={{ opacity: 0, y: 10 }}
                  animate={{ opacity: 1, y: 0 }}
                  transition={{ duration: 0.4, ease: EASE }}
                  className="mb-6 border-l-2 border-accent pl-4"
                >
                  <SentinelBrand size="lg" />
                </motion.div>

                <motion.h1
                  initial={{ opacity: 0, y: 12 }}
                  animate={{ opacity: 1, y: 0 }}
                  transition={{ duration: 0.45, delay: 0.06, ease: EASE }}
                  className="max-w-[15ch] text-[length:var(--text-display)] leading-[1.06] tracking-[var(--tracking-display)] text-ink"
                >
                  Kubernetes triage on live streams.
                </motion.h1>

                <motion.p
                  initial={{ opacity: 0, y: 10 }}
                  animate={{ opacity: 1, y: 0 }}
                  transition={{ duration: 0.45, delay: 0.12, ease: EASE }}
                  className="mt-5 max-w-[38ch] text-[length:var(--text-lead)] leading-[1.5] text-ink-2"
                >
                  Watch pods, inspect real kubectl output, and gate automated fixes behind cluster policy.
                </motion.p>

                <motion.div
                  initial={{ opacity: 0, y: 10 }}
                  animate={{ opacity: 1, y: 0 }}
                  transition={{ duration: 0.45, delay: 0.18, ease: EASE }}
                  className="mt-8 flex flex-wrap items-center gap-3"
                >
                  <Link to="/dashboard" className="btn-primary">
                    Enter Console
                  </Link>
                  <a href="#pipeline" className="btn-secondary">
                    Read pipeline
                  </a>
                </motion.div>
              </div>

              {/* Animated Real kubectl Terminal */}
              <motion.div
                initial={{ opacity: 0, y: 14 }}
                animate={{ opacity: 1, y: 0 }}
                transition={{ duration: 0.5, delay: 0.14, ease: EASE }}
                className="min-w-0 lg:col-span-7"
              >
                <figure className="seam-panel ticks" aria-label="Animated Kubernetes terminal session">
                  <div className="relative border-b border-rule bg-paper-2 px-4 py-2.5">
                    <div
                      className="pointer-events-none absolute inset-x-0 top-0 h-px origin-left bg-accent transition-transform duration-300 ease-[var(--ease-out)]"
                      style={{ transform: `scaleX(${progress})` }}
                      aria-hidden="true"
                    />
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <div className="flex flex-wrap items-center gap-1.5" role="tablist" aria-label="Kubernetes inspection scenarios">
                        {SESSIONS.map((s) => (
                          <button
                            key={s.id}
                            type="button"
                            role="tab"
                            aria-selected={s.id === session.id}
                            onClick={() => selectSession(s.id)}
                            className={`app-btn min-h-[30px] px-2.5 text-xs ${
                              s.id === session.id ? "app-btn--active" : ""
                            }`}
                          >
                            {s.label}
                          </button>
                        ))}
                      </div>

                      <div className="flex items-center gap-1.5">
                        {!done && (
                          <button
                            type="button"
                            onClick={() => setPaused((p) => !p)}
                            className="app-btn min-h-[30px] px-2.5 text-xs"
                            aria-label={paused ? "Resume terminal output" : "Pause terminal output"}
                          >
                            {paused ? (
                              <Play className="h-3 w-3 shrink-0" aria-hidden="true" />
                            ) : (
                              <Pause className="h-3 w-3 shrink-0" aria-hidden="true" />
                            )}
                            <span>{paused ? "Play" : "Pause"}</span>
                          </button>
                        )}
                        <button
                          type="button"
                          onClick={replay}
                          className="app-btn min-h-[30px] px-2.5 text-xs"
                        >
                          <RotateCcw className="h-3 w-3 shrink-0" aria-hidden="true" />
                          <span>Replay</span>
                        </button>
                      </div>
                    </div>
                  </div>

                  <div className="seam-well min-h-[300px] overflow-x-auto p-5 text-xs leading-relaxed sm:text-[13px]">
                    <AnimatePresence mode="wait">
                      <motion.div
                        key={session.id}
                        initial={{ opacity: 0, y: 4 }}
                        animate={{ opacity: 1, y: 0 }}
                        exit={{ opacity: 0, y: -4 }}
                        transition={{ duration: 0.18, ease: EASE }}
                        className="space-y-1.5 whitespace-pre"
                      >
                        {entries.map((entry, idx) => {
                          if (idx > entryIdx) return null;
                          const isCurrent = idx === entryIdx;
                          const shownText =
                            isCurrent && entry.type === "cmd"
                              ? entry.text.slice(0, charCount)
                              : entry.text;

                          if (entry.type === "cmd") {
                            return (
                              <div key={`${session.id}-${idx}`} className={idx > 0 ? "pt-3 text-ink" : "text-ink"}>
                                <span className="text-accent">prod$ </span>
                                <span>{shownText}</span>
                                {isCurrent && <span className="term-cursor ml-1" aria-hidden="true" />}
                              </div>
                            );
                          }

                          return (
                            <motion.div
                              key={`${session.id}-${idx}`}
                              initial={{ opacity: 0, y: 3 }}
                              animate={{ opacity: 1, y: 0 }}
                              transition={{ duration: 0.18, ease: EASE }}
                              className={OUT_TONE[entry.tone]}
                            >
                              {shownText}
                            </motion.div>
                          );
                        })}
                        {done && (
                          <div className="pt-3 text-ink">
                            <span className="text-accent">prod$ </span>
                            <span className="term-cursor" aria-hidden="true" />
                          </div>
                        )}
                      </motion.div>
                    </AnimatePresence>
                  </div>

                  <figcaption className="flex flex-wrap items-center justify-between gap-2 border-t border-rule bg-paper-2 px-4 py-2.5 text-xs text-muted">
                    <span>Sample kubectl trace. Live cluster output streams inside the console.</span>
                    <span className="text-cool">SSE /api/v1/telemetry/stream</span>
                  </figcaption>
                </figure>
              </motion.div>
            </div>
          </section>

          {/* Terminal Pipeline Diagram + Rows */}
          <section id="pipeline" className="border-t border-rule py-[var(--section-gap-s)]">
            <div className="container-page">
              <motion.div
                initial={{ opacity: 0, y: 12 }}
                whileInView={{ opacity: 1, y: 0 }}
                viewport={{ once: true, amount: 0.3 }}
                transition={{ duration: 0.42, ease: EASE }}
                className="flex flex-col justify-between gap-6 border-b border-rule pb-8 lg:flex-row lg:items-end"
              >
                <div className="max-w-2xl">
                  <h2 className="text-[length:var(--text-section)] leading-[1.06] tracking-[var(--tracking-display)] text-ink">
                    Three steps from telemetry to verified fix.
                  </h2>
                  <p className="mt-4 text-[length:var(--text-lead)] text-ink-2">
                    Every incident moves through real Kubernetes read checks before a single cluster mutation runs.
                  </p>
                </div>
                <pre
                  aria-hidden="true"
                  className="ticks border border-rule bg-paper-3 px-4 py-3 text-xs leading-snug text-accent"
                >
{`+---------+    +-----------+    +-------------+
| observe | -> |  inspect  | -> | policy gate |
+---------+    +-----------+    +-------------+`}
                </pre>
              </motion.div>

              <div className="divide-y divide-rule border-b border-rule">
                {PIPELINE.map((item, idx) => (
                  <motion.div
                    key={item.step}
                    initial={{ opacity: 0, y: 10 }}
                    whileInView={{ opacity: 1, y: 0 }}
                    viewport={{ once: true, amount: 0.25 }}
                    transition={{ duration: 0.38, delay: idx * 0.06, ease: EASE }}
                    className="grid gap-4 py-7 md:grid-cols-12 md:items-baseline md:gap-8"
                  >
                    <div className="md:col-span-5">
                      <div className="flex items-baseline gap-3">
                        <span className="text-xs text-accent">[{item.step}]</span>
                        <h3 className="text-[length:var(--text-title)] leading-snug text-ink">
                          {item.name}
                        </h3>
                      </div>
                      <div className="mt-2 text-xs text-cool">$ {item.cmd}</div>
                    </div>
                    <p className="text-base leading-relaxed text-ink-2 md:col-span-7">
                      {item.desc}
                    </p>
                  </motion.div>
                ))}
              </div>
            </div>
          </section>

          {/* Closing Band */}
          <section className="border-b border-rule bg-paper-2 py-[var(--section-gap-s)]">
            <motion.div
              initial={{ opacity: 0, y: 10 }}
              whileInView={{ opacity: 1, y: 0 }}
              viewport={{ once: true, amount: 0.3 }}
              transition={{ duration: 0.4, ease: EASE }}
              className="container-page flex flex-col justify-between gap-6 md:flex-row md:items-center"
            >
              <div className="min-w-0">
                <h2 className="text-[length:var(--text-section)] leading-[1.06] tracking-[var(--tracking-display)] text-ink">
                  Open the live console.
                </h2>
                <p className="mt-3 max-w-[46ch] text-[length:var(--text-lead)] text-ink-2">
                  Minimal workload status, essential latency and 5xx KPIs, and live SRE loop inspection.
                </p>
              </div>
              <Link to="/dashboard" className="btn-secondary shrink-0">
                Enter Console
              </Link>
            </motion.div>
          </section>
        </main>

        <footer className="py-14">
          <div className="container-page flex flex-col justify-between gap-6 sm:flex-row sm:items-end">
            <div>
              <SentinelBrand size="md" />
              <p className="mt-3 text-sm text-muted">
                Kubernetes telemetry and autonomous SRE console.
              </p>
            </div>
            <nav aria-label="Footer" className="flex items-center gap-6 text-sm font-medium text-ink-2">
              <Link to="/" className="hover:text-accent">
                Home
              </Link>
              <Link to="/dashboard" className="hover:text-accent">
                Console
              </Link>
            </nav>
          </div>
        </footer>
      </div>
    </MotionConfig>
  );
}
