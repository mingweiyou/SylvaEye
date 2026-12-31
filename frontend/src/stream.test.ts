import { afterEach, describe, expect, it, vi } from 'vitest'
import { startTeachingStream } from './stream'

class MockEventSource {
  onopen: (() => void) | null = null
  onerror: (() => void) | null = null
  closed = false
  listeners = new Map<string, (event: MessageEvent<string>) => void>()
  constructor(public url: string) {}
  addEventListener(type: string, listener: (event: MessageEvent<string>) => void): void { this.listeners.set(type, listener) }
  close(): void { this.closed = true }
  emit(type: string, data: object, lastEventId: string): void {
    this.listeners.get(type)?.({ data: JSON.stringify(data), lastEventId } as MessageEvent<string>)
  }
}

describe('named SSE events', () => {
  afterEach(() => vi.unstubAllGlobals())

  it('reads named events, removes duplicates and closes on completion', () => {
    let source: MockEventSource | undefined
    vi.stubGlobal('EventSource', class extends MockEventSource {
      constructor(url: string) { super(url); source = this }
    })
    const events: Array<Record<string, unknown>> = []
    const states: Array<{ status: string; lastSequence: number }> = []
    startTeachingStream(event => events.push(event), state => states.push(state), '/stream/test')
    source?.onopen?.()
    source?.emit('telemetry', { sequence: 1, battery_wh: 500 }, '1')
    source?.emit('incident', { sequence: 2, verdict: 'RECHECK_NEEDED' }, '2')
    source?.emit('complete', { mission_id: 'test' }, '3')
    expect(events).toHaveLength(3)
    expect(events[0]).toMatchObject({ type: 'telemetry', battery_wh: 500 })
    expect(events[2]).toMatchObject({ type: 'complete' })
    expect(source?.closed).toBe(true)
    expect(states.some(state => state.status === 'connected' && state.lastSequence === 2)).toBe(true)
  })

  it('uses global SSE event ids across simultaneous aircraft',()=>{
    let source:MockEventSource|undefined
    vi.stubGlobal('EventSource',class extends MockEventSource{constructor(url:string){super(url);source=this}})
    const seen:string[]=[]
    const stop = startTeachingStream(e=>seen.push(String(e.uav_id)),()=>{})
    source?.emit('telemetry',{sequence:0,uav_id:'a'},'1')
    source?.emit('telemetry',{sequence:0,uav_id:'b'},'2')
    source?.emit('telemetry',{sequence:0,uav_id:'b'},'2')
    expect(seen).toEqual(['a','b'])
    stop()
  })

  it('shows an honest interruption warning instead of fabricating telemetry', async () => {
    vi.stubGlobal('EventSource', undefined)
    vi.useFakeTimers()
    const events: Array<Record<string, unknown>> = []
    startTeachingStream(event => events.push(event), () => undefined, '/stream/offline')
    await vi.advanceTimersByTimeAsync(700)
    expect(events).toHaveLength(1)
    expect(events[0]).toMatchObject({ type: 'warning', simulated: false })
    expect(events[0].message).toContain('连接中断')
    vi.useRealTimers()
  })
})

it("retries silence and gaps, ignores old sockets, and stops once", async () => {
  vi.useFakeTimers()
  const sockets: MockEventSource[] = []
  vi.stubGlobal("EventSource", class extends MockEventSource {
    constructor(url: string) { super(url); sockets.push(this) }
  })
  try {
    const ids: number[] = []
    const stop = startTeachingStream(e => ids.push(e.event_id!), () => {}, "/stream?pace_ms=40")
    sockets[0].emit("telemetry", { sequence: 0 }, "1")
    await vi.advanceTimersByTimeAsync(2000)
    sockets[0].emit("ping", {}, "")
    await vi.advanceTimersByTimeAsync(2200)
    expect(sockets).toHaveLength(1)
    await vi.advanceTimersByTimeAsync(500)
    expect(sockets[1].url).toContain("pace_ms=40&after=1")
    sockets[0].emit("complete", {}, "2")
    sockets[1].emit("telemetry", {}, "3")
    await vi.advanceTimersByTimeAsync(410)
    sockets[2].emit("telemetry", {}, "2")
    sockets[2].emit("complete", {}, "3")
    sockets[2].onerror?.()
    stop()
    await vi.advanceTimersByTimeAsync(9000)
    expect(ids).toEqual([1, 2, 3])
    expect(sockets).toHaveLength(3)
    expect(sockets.every(s => s.closed)).toBe(true)
  } finally { vi.unstubAllGlobals(); vi.useRealTimers() }
})

it("closes on a simulated terminal error without accepting a later complete", () => {
  const sources:MockEventSource[] = [];
  vi.stubGlobal("EventSource",class extends MockEventSource{constructor(url:string){super(url);sources.push(this)}});
  try {
    const events:unknown[] = [];
    startTeachingStream(e=>events.push(e),()=>{});
    sources[0].emit("error",{simulated:true,message:"仿真回放终止"},"1");
    sources[0].emit("complete",{simulated:true},"2");
    expect(sources[0].closed).toBe(true);
    expect(events).toEqual([{type:"error",simulated:true,message:"仿真回放终止",event_id:1}]);
  } finally { vi.unstubAllGlobals(); }
});

it("rejects wrong mission, non-simulated data and premature completion before a single valid end", async () => {
  vi.useFakeTimers()
  const sources:MockEventSource[]=[]
  vi.stubGlobal("EventSource",class extends MockEventSource{constructor(url:string){super(url);sources.push(this)}})
  try {
    const received:string[]=[]
    startTeachingStream(e=>received.push(String(e.type)),()=>{},"/stream",{missionId:"a",total:1})
    const frame={mission_id:"a",event_id:1,total:1,simulated:true}
    sources[0].emit("complete",frame,"1")
    await vi.advanceTimersByTimeAsync(200)
    sources[1].emit("telemetry",{...frame,mission_id:"b"},"1")
    await vi.advanceTimersByTimeAsync(400)
    sources[2].emit("telemetry",{...frame,simulated:false},"1")
    await vi.advanceTimersByTimeAsync(800)
    expect(received).toEqual([])
    sources[3].emit("telemetry",frame,"1")
    sources[3].onerror?.()
    await vi.advanceTimersByTimeAsync(200)
    expect(sources[4].url).toContain("after=1")
    sources[4].emit("telemetry",frame,"1")
    sources[4].emit("complete",{...frame,event_id:2},"2")
    sources[4].emit("complete",{...frame,event_id:2},"2")
    expect(received).toEqual(["telemetry","complete"])
    expect(sources.every(s=>s.closed)).toBe(true)
  } finally {vi.unstubAllGlobals();vi.useRealTimers()}
})
