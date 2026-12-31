export type StreamState = {
  status: "connecting" | "connected" | "disconnected";
  lastSequence: number;
  retries?: number;
};

export type StreamEvent = {
  z_uav_m?: number;
  dem_z_m?: number;
  simulated?: boolean;
  location?: [number,number];
  delta_t_c?: number;
  smoke_conf?: number;
  sequence?: number;
  event_id?: number;
  total?: number;
  message?: string;
  type?: string;
  [key: string]: unknown;
};

export function startTeachingStream(
  onEvent: (event: StreamEvent) => void,
  onState: (state: StreamState) => void,
  streamUrl = "/api/v1/sim/stream/unknown",
  expected?: {missionId:string; total:number},
): () => void {
  let stopped = false, lastSequence = 0, attempts = 0, retries = 0;
  let source: EventSource | undefined;
  let timer: ReturnType<typeof setTimeout>;
  const state = (status: StreamState["status"]) =>
    onState({ status, lastSequence, retries });
  function close() {
    clearTimeout(timer);
    source?.close();
    source = undefined;
  }
  function stop() {
    if (stopped) return;
    stopped = true;
    globalThis.removeEventListener?.("offline", offline);
    globalThis.removeEventListener?.("online", online);
    close();
    state("disconnected");
  }
  function warn() {
    stop();
    onEvent({ simulated: false, type: "warning", message: "SSE 连接中断，已保留最后位置，可重新回放。" });
  }
  function retry() {
    if (stopped) return;
    close();
    if (attempts >= 8) return warn();
    retries++;
    state("connecting");
    timer = setTimeout(connect, Math.min(200 * 2 ** attempts++, 1600));
  }
  function watchdog() {
    clearTimeout(timer);
    timer = setTimeout(retry, 2400);
  }
  function connect() {
    if (stopped) return;
    const url = new URL(streamUrl, globalThis.location?.href ?? "http://localhost/");
    if (lastSequence) url.searchParams.set("after", String(lastSequence));
    const current = new EventSource(url.href);
    source = current;
    const active = () => !stopped && current === source;
    watchdog();
    current.onopen = () => {
      if (active()) { watchdog(); state("connected"); }
    };
    current.onerror = (e) => {
      if (active() && !("data" in (e ?? {}))) retry();
    };
    current.addEventListener("ping", () => { if (active()) watchdog(); });
    for (const type of ["telemetry", "incident", "warning", "complete", "error"]) {
      current.addEventListener(type, (raw) => {
        const event = raw as MessageEvent<string>;
        if (!active() || !event.data) return;
        let parsed: StreamEvent;
        try {
          parsed = JSON.parse(event.data);
          if (!parsed || typeof parsed !== "object") throw Error();
        } catch {
          retry();
          return;
        }
        // A sequence is local to one aircraft. Only the SSE id orders the fleet.
        const id = Number(event.lastEventId || parsed.event_id || parsed.sequence);
        if (!Number.isSafeInteger(id) || id > lastSequence + 1) return retry();
        if (id <= lastSequence) return;
        if (expected && (parsed.simulated !== true || parsed.mission_id !== expected.missionId ||
            parsed.event_id !== id || parsed.total !== expected.total ||
            (type === "complete" ? id !== expected.total + 1 : id > expected.total))) return retry();
        lastSequence = id;
        attempts = 0;
        watchdog();
        onEvent({ ...parsed, type, event_id: id });
        if (type === "complete" || type === "error") stop();
        else state("connected");
      });
    }
  }
  function offline() {
    if (source) retry();
  }
  function online() {
    if (stopped || source) return;
    clearTimeout(timer);
    connect();
  }
  if (typeof EventSource !== "undefined") {
    globalThis.addEventListener?.("offline", offline);
    globalThis.addEventListener?.("online", online);
  }
  state("connecting");
  if (typeof EventSource === "undefined") timer = setTimeout(warn, 700);
  else connect();
  return stop;
}
